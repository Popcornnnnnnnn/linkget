package main

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"net/url"
	"path"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"linkget-pan/internal/engine"
	"linkget-pan/internal/provider/baidu"
	"linkget-pan/internal/provider/mega"
	"linkget-pan/internal/provider/pan123"
	"linkget-pan/internal/provider/pikpak"
	"linkget-pan/internal/provider/quark"
	"linkget-pan/internal/provider/telegram"
	"linkget-pan/internal/provider/torrent"
	"linkget-pan/internal/queue"
	"linkget-pan/internal/share"
)

type activeTGSession struct {
	transport telegram.MTProtoTransport
	client    *telegram.Client
	store     *telegram.MemorySessionStore
	closeFn   func()
	qrToken   *telegram.QRLoginToken
	challenge *telegram.PhoneCodeChallenge
	createdAt time.Time
}

func defaultTGTransportFactory(cfg telegram.GotdConfig) (telegram.MTProtoTransport, func(), error) {
	gt, err := telegram.NewGotdTransport(cfg)
	if err != nil {
		return nil, nil, err
	}
	return gt, func() { _ = gt.Close() }, nil
}

func (s *server) closeTGSessions() {
	s.tgMu.Lock()
	sessions := s.tgSessions
	s.tgSessions = make(map[string]*activeTGSession)
	s.tgMu.Unlock()
	for _, sess := range sessions {
		if sess != nil && sess.closeFn != nil {
			sess.closeFn()
		}
	}
}

func newSessionToken(prefix string) string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return prefix + "_" + hex.EncodeToString(b)
}

func normalizeCloudProvider(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "baidu", "baidupan", "bd":
		return "baidu"
	case "quark", "quarkpan":
		return "quark"
	case "pan123", "123pan", "123":
		return "pan123"
	case "pikpak":
		return "pikpak"
	case "mega":
		return "mega"
	default:
		return strings.ToLower(strings.TrimSpace(raw))
	}
}

func filenameFromURL(rawURL, fallback string) string {
	u, err := url.Parse(strings.TrimSpace(rawURL))
	if err != nil {
		return fallback
	}
	rawPath := strings.TrimSpace(u.Path)
	if rawPath == "" || rawPath == "/" {
		return fallback
	}
	return sanitizeLocalName(path.Base(rawPath), fallback)
}

func sanitizeLocalName(name, fallback string) string {
	cleaned := strings.ReplaceAll(strings.TrimSpace(name), "\\", "/")
	base := path.Base(cleaned)
	base = strings.Map(func(r rune) rune {
		if r < 32 || r == 127 || r == '/' {
			return -1
		}
		return r
	}, base)
	base = strings.TrimSpace(base)
	if base == "" || base == "." || base == ".." {
		return fallback
	}
	return base
}

func selectFileIndices(total int, selected []int) ([]int, error) {
	if total <= 0 {
		return nil, errors.New("no downloadable files available")
	}
	if len(selected) == 0 {
		out := make([]int, total)
		for i := 0; i < total; i++ {
			out[i] = i
		}
		return out, nil
	}
	seen := make(map[int]bool, len(selected))
	out := make([]int, 0, len(selected))
	for _, idx := range selected {
		if idx < 0 || idx >= total {
			return nil, fmt.Errorf("selected file index %d out of range [0,%d)", idx, total)
		}
		if !seen[idx] {
			seen[idx] = true
			out = append(out, idx)
		}
	}
	return out, nil
}

// transferTimeout only bounds a transfer that never ends. The engine itself drops stalled
// connections, and a large file from a throttled free account can take many hours.
const transferTimeout = 24 * time.Hour

// batchProgress places one file within all the files a command downloads.
type batchProgress struct {
	sizes []int64
	file  int
}

func newBatch(indices []int, size func(int) int64) *batchProgress {
	b := &batchProgress{file: -1}
	for _, idx := range indices {
		b.sizes = append(b.sizes, size(idx))
	}
	return b
}

// metadata describes the current file for progress events. bytes_total is 0 if a size is unknown.
func (b *batchProgress) metadata() map[string]any {
	if b == nil {
		return nil
	}
	var before, total int64
	known := true
	for i, n := range b.sizes {
		known = known && n > 0
		total += n
		if i < b.file {
			before += n
		}
	}
	if !known {
		before, total = 0, 0
	}
	return map[string]any{"file": b.file, "files": len(b.sizes), "bytes_before": before, "bytes_total": total}
}

// cleanupContext outlives a cancelled transfer long enough to delete its temporary cloud copy.
func cleanupContext() (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.Background(), 20*time.Second)
}

func (s *server) emitProgress(kind string, t queue.Task) {
	t.State = queue.StateRunning
	if t.Percent == 0 && t.Total > 0 {
		t.Percent = float64(t.Downloaded) * 100 / float64(t.Total)
	}
	s.onQueueEvent(queue.Event{Type: kind, TaskID: t.ID, State: t.State, Task: &t, Timestamp: time.Now().UTC()})
}

func (s *server) waitForQueueTask(ctx context.Context, taskID string) (*queue.Task, error) {
	ticker := time.NewTicker(40 * time.Millisecond)
	defer ticker.Stop()
	for {
		t, ok := s.queueMgr.Get(taskID)
		if !ok {
			return nil, queue.ErrTaskNotFound
		}
		switch t.State {
		case queue.StateCompleted:
			return t, nil
		case queue.StateFailed:
			if t.Error != "" {
				return t, errors.New(t.Error)
			}
			return t, errors.New("download task failed")
		case queue.StateCancelled:
			return t, errors.New("download task cancelled")
		}
		select {
		case <-ctx.Done():
			_, _ = s.queueMgr.Cancel(taskID)
			return t, ctx.Err()
		case <-ticker.C:
		}
	}
}

// ---------------------------------------------------------------------------
// Cloud Drive Auth RPCs: pan_login_qr, pan_login_poll, pan_account_check
// ---------------------------------------------------------------------------

func (s *server) handlePanLoginQR(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		Provider    string `json:"provider"`
		BaseURL     string `json:"base_url"`
		PassportURL string `json:"passport_url"`
		AuthBaseURL string `json:"auth_base_url"`
		ClientID    string `json:"client_id"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	provName := normalizeCloudProvider(p.Provider)
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	switch provName {
	case "baidu":
		prov := baidu.New(baidu.Config{BaseURL: p.BaseURL, PassportURL: p.PassportURL})
		sess, err := prov.RequestQR(ctx)
		if err != nil {
			resp.Error = mapProviderErr("baidu", err)
			return resp
		}
		s.baiduQRMu.Lock()
		s.baiduQRSessions[sess.Sign] = prov
		s.baiduQRMu.Unlock()
		resp.Result = map[string]any{
			"provider":   "baidu",
			"session_id": sess.Sign,
			"qr_url":     sess.ImageURL,
			"image_url":  sess.ImageURL,
			"poll_url":   sess.PollURL,
			"expires_in": 180,
			"created_at": sess.CreatedAt,
		}
		return resp

	case "quark":
		prov := quark.New(quark.Config{BaseURL: p.BaseURL, PassportURL: p.PassportURL})
		sess, err := prov.RequestQR(ctx)
		if err != nil {
			resp.Error = mapProviderErr("quark", err)
			return resp
		}
		resp.Result = map[string]any{
			"provider":   "quark",
			"session_id": sess.Token,
			"qr_url":     sess.QRURL,
			"expires_in": 180,
			"created_at": sess.CreatedAt,
		}
		return resp

	case "pan123":
		prov := pan123.New(pan123.Config{BaseURL: p.BaseURL})
		sess, err := prov.RequestQR(ctx)
		if err != nil {
			resp.Error = mapProviderErr("pan123", err)
			return resp
		}
		resp.Result = map[string]any{
			"provider":   "pan123",
			"session_id": sess.UUID,
			"qr_url":     sess.QRURL,
			"expires_in": 180,
			"created_at": sess.CreatedAt,
		}
		return resp

	case "pikpak":
		client := pikpak.NewClient(nil)
		if p.BaseURL != "" {
			client.APIBaseURL = p.BaseURL
		}
		if p.AuthBaseURL != "" {
			client.AuthBaseURL = p.AuthBaseURL
		}
		if p.ClientID != "" {
			client.ClientID = p.ClientID
		}
		sess, err := client.StartDeviceAuth(ctx)
		if err != nil {
			resp.Error = mapProviderErr("pikpak", err)
			return resp
		}
		expiresIn := int(time.Until(sess.ExpiresAt).Seconds())
		if expiresIn <= 0 {
			expiresIn = 600
		}
		resp.Result = map[string]any{
			"provider":         "pikpak",
			"session_id":       sess.DeviceCode,
			"qr_url":           sess.VerificationURI,
			"verification_uri": sess.VerificationURI,
			"user_code":        sess.UserCode,
			"interval_seconds": sess.IntervalSeconds,
			"expires_in":       expiresIn,
			"expires_at":       sess.ExpiresAt,
		}
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: fmt.Sprintf("QR login unsupported for provider %q (supported: baidu, quark, pan123, pikpak)", p.Provider)}
		return resp
	}
}

func (s *server) handlePanLoginPoll(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		Provider    string `json:"provider"`
		SessionID   string `json:"session_id"`
		BaseURL     string `json:"base_url"`
		PassportURL string `json:"passport_url"`
		AuthBaseURL string `json:"auth_base_url"`
		ClientID    string `json:"client_id"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	if strings.TrimSpace(p.SessionID) == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "session_id is required"}
		return resp
	}
	provName := normalizeCloudProvider(p.Provider)
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()

	switch provName {
	case "baidu":
		// Same visitor that asked for the code; a fresh one only if this process did not issue it.
		s.baiduQRMu.Lock()
		prov := s.baiduQRSessions[p.SessionID]
		s.baiduQRMu.Unlock()
		if prov == nil {
			prov = baidu.New(baidu.Config{BaseURL: p.BaseURL, PassportURL: p.PassportURL})
		}
		res, err := prov.PollQR(ctx, baidu.QRSession{Sign: p.SessionID})
		if err != nil || (res.Status != baidu.QRStatusWaiting && res.Status != baidu.QRStatusScanned) {
			s.baiduQRMu.Lock()
			delete(s.baiduQRSessions, p.SessionID)
			s.baiduQRMu.Unlock()
		}
		if err != nil {
			resp.Error = mapProviderErr("baidu", err)
			return resp
		}
		out := map[string]any{
			"provider": "baidu",
			"status":   string(res.Status),
			"message":  res.Message,
		}
		if res.Status == baidu.QRStatusConfirmed {
			creds := map[string]any{}
			if res.BDUSS != "" {
				creds["bduss"] = res.BDUSS
			}
			if res.SToken != "" {
				creds["stoken"] = res.SToken
			}
			if res.Cookie != "" {
				creds["cookie"] = res.Cookie
			}
			out["credentials"] = creds
		}
		resp.Result = out
		return resp

	case "quark":
		prov := quark.New(quark.Config{BaseURL: p.BaseURL, PassportURL: p.PassportURL})
		res, err := prov.PollQR(ctx, quark.QRSession{Token: p.SessionID})
		if err != nil {
			resp.Error = mapProviderErr("quark", err)
			return resp
		}
		out := map[string]any{
			"provider": "quark",
			"status":   string(res.Status),
			"message":  res.Message,
		}
		if res.Status == quark.QRStatusConfirmed && res.Cookie != "" {
			out["credentials"] = map[string]any{"cookie": res.Cookie}
		}
		resp.Result = out
		return resp

	case "pan123":
		prov := pan123.New(pan123.Config{BaseURL: p.BaseURL})
		res, err := prov.PollQR(ctx, pan123.QRSession{UUID: p.SessionID})
		if err != nil {
			resp.Error = mapProviderErr("pan123", err)
			return resp
		}
		out := map[string]any{
			"provider": "pan123",
			"status":   string(res.Status),
			"message":  res.Message,
		}
		if res.Status == pan123.QRStatusConfirmed && res.AccessToken != "" {
			out["credentials"] = map[string]any{"access_token": res.AccessToken}
		}
		resp.Result = out
		return resp

	case "pikpak":
		client := pikpak.NewClient(nil)
		if p.BaseURL != "" {
			client.APIBaseURL = p.BaseURL
		}
		if p.AuthBaseURL != "" {
			client.AuthBaseURL = p.AuthBaseURL
		}
		if p.ClientID != "" {
			client.ClientID = p.ClientID
		}
		res, err := client.PollDeviceAuth(ctx, p.SessionID)
		if err != nil {
			resp.Error = mapProviderErr("pikpak", err)
			return resp
		}
		statusNorm := res.Status
		if statusNorm == "pending" {
			statusNorm = "waiting"
		} else if statusNorm == "authorized" {
			statusNorm = "confirmed"
		} else if statusNorm == "denied" {
			statusNorm = "failed"
		}
		out := map[string]any{
			"provider": "pikpak",
			"status":   statusNorm,
		}
		if res.Token != nil {
			out["credentials"] = map[string]any{
				"access_token":  res.Token.AccessToken,
				"refresh_token": res.Token.RefreshToken,
				"token_type":    res.Token.TokenType,
				"account_id":    res.Token.AccountID,
				"expires_at":    res.Token.ExpiresAt,
			}
		}
		resp.Result = out
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: fmt.Sprintf("QR poll unsupported for provider %q", p.Provider)}
		return resp
	}
}

func (s *server) handlePanAccountCheck(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		Provider    string `json:"provider"`
		BaseURL     string `json:"base_url"`
		Cookie      string `json:"cookie"`
		BDUSS       string `json:"bduss"`
		SToken      string `json:"stoken"`
		AccessToken string `json:"access_token"`
		AccountID   string `json:"account_id"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	provName := normalizeCloudProvider(p.Provider)
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	switch provName {
	case "baidu":
		if p.Cookie == "" && p.BDUSS == "" {
			resp.Error = &rpcError{Code: errCodeAuthRequired, Message: baidu.ErrAuthRequired.Error()}
			return resp
		}
		prov := baidu.New(baidu.Config{
			BaseURL:   p.BaseURL,
			Cookie:    p.Cookie,
			BDUSS:     p.BDUSS,
			SToken:    p.SToken,
			AccountID: p.AccountID,
		})
		info, err := prov.CheckAccount(ctx)
		if err != nil {
			resp.Error = mapProviderErr("baidu", err)
			return resp
		}
		resp.Result = map[string]any{
			"provider":      "baidu",
			"authenticated": true,
			"account":       info,
		}
		return resp

	case "quark":
		if p.Cookie == "" {
			resp.Error = &rpcError{Code: errCodeAuthRequired, Message: quark.ErrAuthRequired.Error()}
			return resp
		}
		prov := quark.New(quark.Config{
			BaseURL:   p.BaseURL,
			Cookie:    p.Cookie,
			AccountID: p.AccountID,
		})
		info, err := prov.CheckAccount(ctx)
		if err != nil {
			resp.Error = mapProviderErr("quark", err)
			return resp
		}
		resp.Result = map[string]any{
			"provider":      "quark",
			"authenticated": true,
			"account":       info,
		}
		return resp

	case "pan123":
		if p.AccessToken == "" {
			resp.Error = &rpcError{Code: errCodeAuthRequired, Message: pan123.ErrAuthRequired.Error()}
			return resp
		}
		prov := pan123.New(pan123.Config{
			BaseURL:     p.BaseURL,
			AccessToken: p.AccessToken,
			AccountID:   p.AccountID,
		})
		info, err := prov.CheckAccount(ctx)
		if err != nil {
			resp.Error = mapProviderErr("pan123", err)
			return resp
		}
		resp.Result = map[string]any{
			"provider":      "pan123",
			"authenticated": true,
			"account":       info,
		}
		return resp

	case "pikpak":
		if strings.TrimSpace(p.AccessToken) == "" {
			resp.Error = &rpcError{Code: errCodeAuthRequired, Message: pikpak.ErrAuthRequired.Error()}
			return resp
		}
		resp.Result = map[string]any{
			"provider":      "pikpak",
			"authenticated": true,
			"account": map[string]any{
				"account_id": p.AccountID,
				"has_token":  true,
			},
		}
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: fmt.Sprintf("account check unsupported for provider %q", p.Provider)}
		return resp
	}
}

// ---------------------------------------------------------------------------
// Cloud Drive File Listing, Search & Real Download RPCs
// ---------------------------------------------------------------------------

type normalizedPanItem struct {
	Index        int    `json:"index"`
	ID           string `json:"id"`
	Name         string `json:"name"`
	Path         string `json:"path"`
	Size         int64  `json:"size"`
	IsDir        bool   `json:"is_dir"`
	ChecksumType string `json:"checksum_type,omitempty"`
	Checksum     string `json:"checksum,omitempty"`
	AccessMode   string `json:"access_mode,omitempty"`
}

type panShareRequest struct {
	URL           string `json:"url"`
	Input         string `json:"input"`
	Passcode      string `json:"passcode"`
	Keyword       string `json:"keyword"`
	DirPath       string `json:"dir_path"`
	ParentID      string `json:"parent_id"`
	DestDir       string `json:"dest_dir"`
	Folder        string `json:"folder"`
	SelectedFiles []int  `json:"selected_files"`
	Connections   int    `json:"connections"`
	SpeedLimit    int64  `json:"speed_limit"`
	BaseURL       string `json:"base_url"`
	Cookie        string `json:"cookie"`
	BDUSS         string `json:"bduss"`
	SToken        string `json:"stoken"`
	AccessToken   string `json:"access_token"`
	AccountID     string `json:"account_id"`
	IsSVIP        bool   `json:"is_svip"`
}

func (s *server) handlePanListFiles(req rpcRequest) rpcResponse {
	return s.handlePanBrowse(req, false)
}

func (s *server) handlePanSearchFiles(req rpcRequest) rpcResponse {
	return s.handlePanBrowse(req, true)
}

func (s *server) handlePanBrowse(req rpcRequest, isSearch bool) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p panShareRequest
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	rawInput := strings.TrimSpace(p.URL)
	if rawInput == "" {
		rawInput = strings.TrimSpace(p.Input)
	}
	if rawInput == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "url is required"}
		return resp
	}
	det, err := share.Detect(rawInput)
	if err != nil {
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
		return resp
	}
	if p.Passcode != "" {
		det.Passcode = p.Passcode
	}

	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()

	switch det.Provider {
	case share.ProviderBaidu:
		prov := baidu.New(baidu.Config{
			BaseURL:      p.BaseURL,
			Cookie:       p.Cookie,
			BDUSS:        p.BDUSS,
			SToken:       p.SToken,
			AccountID:    p.AccountID,
			StagingStore: s.stagingStore,
		})
		sess, err := prov.VerifyPasscode(ctx, det.ShareID, det.Passcode)
		if err != nil {
			resp.Error = mapProviderErr("baidu", err)
			return resp
		}
		dir := p.DirPath
		if dir == "" {
			dir = "/"
		}
		var rawItems []baidu.ShareItem
		if isSearch {
			rawItems, err = prov.SearchFiles(ctx, sess, dir, p.Keyword)
		} else {
			rawItems, err = prov.ListFilesWithSession(ctx, &sess, dir)
		}
		if err != nil {
			resp.Error = mapProviderErr("baidu", err)
			return resp
		}
		items := make([]normalizedPanItem, 0, len(rawItems))
		for i, it := range rawItems {
			ckType := ""
			ckVal := ""
			if baidu.IsValidHexChecksum(it.MD5) {
				ckType = engine.AlgoMD5
				ckVal = it.MD5
			}
			items = append(items, normalizedPanItem{
				Index:        i,
				ID:           strconv.FormatInt(it.FSID, 10),
				Name:         it.Name,
				Path:         it.Path,
				Size:         it.Size,
				IsDir:        it.IsDir,
				ChecksumType: ckType,
				Checksum:     ckVal,
			})
		}
		resp.Result = map[string]any{
			"provider": "baidu",
			"share_id": det.ShareID,
			"keyword":  p.Keyword,
			"count":    len(items),
			"items":    items,
		}
		return resp

	case share.ProviderQuark:
		if p.Cookie == "" {
			resp.Error = &rpcError{Code: errCodeAuthRequired, Message: quark.ErrAuthRequired.Error()}
			return resp
		}
		prov := quark.New(quark.Config{
			BaseURL:      p.BaseURL,
			Cookie:       p.Cookie,
			AccountID:    p.AccountID,
			StagingStore: s.stagingStore,
		})
		sess, err := prov.VerifyPasscode(ctx, det.ShareID, det.Passcode)
		if err != nil {
			resp.Error = mapProviderErr("quark", err)
			return resp
		}
		parent := p.ParentID
		if parent == "" {
			parent = "0"
		}
		var rawItems []quark.ShareItem
		if isSearch {
			rawItems, err = prov.SearchFiles(ctx, sess, parent, p.Keyword)
		} else {
			rawItems, err = prov.ListAllFiles(ctx, sess, parent)
		}
		if err != nil {
			resp.Error = mapProviderErr("quark", err)
			return resp
		}
		items := make([]normalizedPanItem, 0, len(rawItems))
		for i, it := range rawItems {
			items = append(items, normalizedPanItem{
				Index:        i,
				ID:           it.FID,
				Name:         it.Name,
				Path:         it.Path,
				Size:         it.Size,
				IsDir:        it.IsDir,
				ChecksumType: engine.AlgoCRC64ECMA,
				Checksum:     it.CRC64,
			})
		}
		resp.Result = map[string]any{
			"provider": "quark",
			"share_id": det.ShareID,
			"keyword":  p.Keyword,
			"count":    len(items),
			"items":    items,
		}
		return resp

	case share.Provider123Pan:
		prov := pan123.New(pan123.Config{
			BaseURL:      p.BaseURL,
			AccessToken:  p.AccessToken,
			AccountID:    p.AccountID,
			StagingStore: s.stagingStore,
		})
		sess, err := prov.GetShareInfo(ctx, det.ShareID, det.Passcode)
		if err != nil {
			resp.Error = mapProviderErr("pan123", err)
			return resp
		}
		var parentID int64
		if p.ParentID != "" {
			parentID, _ = strconv.ParseInt(p.ParentID, 10, 64)
		}
		var rawItems []pan123.ShareItem
		if isSearch {
			rawItems, err = prov.SearchFiles(ctx, sess, parentID, p.Keyword)
		} else {
			rawItems, err = prov.ListFiles(ctx, sess, parentID)
		}
		if err != nil {
			resp.Error = mapProviderErr("pan123", err)
			return resp
		}
		items := make([]normalizedPanItem, 0, len(rawItems))
		for i, it := range rawItems {
			items = append(items, normalizedPanItem{
				Index:        i,
				ID:           strconv.FormatInt(it.FileID, 10),
				Name:         it.Name,
				Path:         it.Path,
				Size:         it.Size,
				IsDir:        it.IsDir,
				ChecksumType: engine.AlgoMD5,
				Checksum:     it.MD5,
			})
		}
		resp.Result = map[string]any{
			"provider": "pan123",
			"share_id": det.ShareID,
			"keyword":  p.Keyword,
			"count":    len(items),
			"items":    items,
		}
		return resp

	case share.ProviderMega:
		ref, err := mega.ParseShareURL(det.URL)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
			return resp
		}
		client := mega.NewClient(nil)
		if p.BaseURL != "" {
			client.BaseURL = p.BaseURL
		}
		var rawItems []mega.NodeItem
		if ref.Kind == "folder" {
			if isSearch {
				rawItems, err = client.SearchFolder(ctx, ref, p.Keyword)
			} else {
				rawItems, err = client.ListFolder(ctx, ref)
			}
		} else {
			one, gerr := client.GetFileInfo(ctx, ref)
			if gerr != nil {
				err = gerr
			} else if !isSearch || p.Keyword == "" || strings.Contains(strings.ToLower(one.Name), strings.ToLower(p.Keyword)) {
				rawItems = []mega.NodeItem{one}
			}
		}
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInternal, Message: err.Error()}
			return resp
		}
		items := make([]normalizedPanItem, 0, len(rawItems))
		for i, it := range rawItems {
			items = append(items, normalizedPanItem{
				Index:        i,
				ID:           it.ID,
				Name:         it.Name,
				Path:         it.Path,
				Size:         it.Size,
				IsDir:        it.IsDir,
				ChecksumType: engine.AlgoMegaAESCTMAC,
			})
		}
		resp.Result = map[string]any{
			"provider": "mega",
			"share_id": ref.ID,
			"keyword":  p.Keyword,
			"count":    len(items),
			"items":    items,
		}
		return resp

	case share.ProviderPikPak:
		parseInput := rawInput
		if det.DecodedFrom == "thunder" && det.URL != "" {
			parseInput = det.URL
		}
		ref, err := pikpak.ParseShareURL(parseInput)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
			return resp
		}
		passcode := det.Passcode
		if passcode == "" {
			passcode = ref.PassCode
		}
		client := pikpak.NewClient(nil)
		if p.BaseURL != "" {
			client.APIBaseURL = p.BaseURL
		}
		if p.AccessToken != "" {
			client.AccessToken = p.AccessToken
		}
		parent := p.ParentID
		if parent == "" {
			parent = ref.ParentID
		}
		var rawItems []pikpak.ShareItem
		if isSearch {
			rawItems, err = client.SearchShare(ctx, ref.ShareID, passcode, p.Keyword)
		} else {
			rawItems, err = client.ListShare(ctx, ref.ShareID, passcode, parent)
		}
		if err != nil {
			resp.Error = mapProviderErr("pikpak", err)
			return resp
		}
		items := make([]normalizedPanItem, 0, len(rawItems))
		for i, it := range rawItems {
			items = append(items, normalizedPanItem{
				Index:        i,
				ID:           it.ID,
				Name:         it.Name,
				Path:         it.Path,
				Size:         it.Size,
				IsDir:        it.IsDir,
				ChecksumType: engine.AlgoGCID,
				Checksum:     it.GCID,
				AccessMode:   string(it.AccessMode),
			})
		}
		resp.Result = map[string]any{
			"provider": "pikpak",
			"share_id": ref.ShareID,
			"keyword":  p.Keyword,
			"count":    len(items),
			"items":    items,
		}
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: fmt.Sprintf("pan file listing unsupported for provider %q", det.Provider)}
		return resp
	}
}

func (s *server) handlePanDownload(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p panShareRequest
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	rawInput := strings.TrimSpace(p.URL)
	if rawInput == "" {
		rawInput = strings.TrimSpace(p.Input)
	}
	if rawInput == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "url is required"}
		return resp
	}
	destDir := strings.TrimSpace(p.DestDir)
	if destDir == "" {
		destDir = strings.TrimSpace(p.Folder)
	}
	if destDir == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "dest_dir (or folder) is required"}
		return resp
	}

	det, err := share.Detect(rawInput)
	if err != nil {
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
		return resp
	}
	if p.Passcode != "" {
		det.Passcode = p.Passcode
	}

	ctx, cancel := context.WithTimeout(s.ctx, transferTimeout)
	defer cancel()

	type dlEntry struct {
		Index        int    `json:"index"`
		Name         string `json:"name"`
		DestPath     string `json:"dest_path"`
		Size         int64  `json:"size"`
		TaskID       string `json:"task_id,omitempty"`
		UsedStaging  bool   `json:"used_staging"`
		CleanedUp    bool   `json:"cleaned_up"`
		ChecksumType string `json:"checksum_type,omitempty"`
		QuotaWarning string `json:"quota_warning,omitempty"`
	}

	var batch *batchProgress
	enqueueAndWait := func(provider, fileURL, destPath, filename string, headers map[string]string, checksum *engine.ChecksumSpec) (*queue.Task, error) {
		task, err := s.queueMgr.Add(queue.AddTaskRequest{
			URL:         fileURL,
			Provider:    provider,
			DestPath:    destPath,
			Filename:    filename,
			Headers:     headers,
			Checksum:    checksum,
			Connections: p.Connections,
			SpeedLimit:  p.SpeedLimit,
			Metadata:    batch.metadata(),
			Ephemeral:   true,
		})
		if err != nil {
			return nil, err
		}
		return s.waitForQueueTask(ctx, task.ID)
	}

	switch det.Provider {
	case share.ProviderHTTP, share.ProviderThunder:
		targetURL := det.URL
		if targetURL == "" {
			targetURL = rawInput
		}
		fn := filenameFromURL(targetURL, "download.bin")
		destPath := filepath.Join(destDir, fn)
		doneTask, err := enqueueAndWait("direct", targetURL, destPath, fn, nil, nil)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInternal, Message: err.Error()}
			return resp
		}
		resp.Result = map[string]any{
			"provider": "direct",
			"dest_dir": destDir,
			"count":    1,
			"downloaded": []dlEntry{{
				Index:    0,
				Name:     fn,
				DestPath: destPath,
				Size:     doneTask.Total,
				TaskID:   doneTask.ID,
			}},
		}
		return resp

	case share.ProviderMega:
		ref, err := mega.ParseShareURL(det.URL)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
			return resp
		}
		client := mega.NewClient(nil)
		if p.BaseURL != "" {
			client.BaseURL = p.BaseURL
		}
		var files []mega.NodeItem
		if ref.Kind == "folder" {
			all, err := client.ListFolder(ctx, ref)
			if err != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: err.Error()}
				return resp
			}
			for _, it := range all {
				if !it.IsDir {
					files = append(files, it)
				}
			}
		} else {
			one, err := client.GetFileInfo(ctx, ref)
			if err != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: err.Error()}
				return resp
			}
			files = []mega.NodeItem{one}
		}
		indices, err := selectFileIndices(len(files), p.SelectedFiles)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		batch = newBatch(indices, func(i int) int64 { return files[i].Size })
		results := make([]dlEntry, 0, len(indices))
		for _, idx := range indices {
			batch.file++
			item := files[idx]
			if ref.Kind == "folder" && item.DownloadURL == "" {
				resolved, err := client.ResolveFolderFileDownload(ctx, ref.ID, item)
				if err != nil {
					resp.Error = &rpcError{Code: errCodeInternal, Message: err.Error()}
					return resp
				}
				item = resolved
			}
			fn := sanitizeLocalName(item.Name, item.ID)
			dst := filepath.Join(destDir, fn)
			report := func(done int64) {
				s.emitProgress("task_progress", queue.Task{ID: item.ID, Provider: "mega", Filename: fn, DestPath: dst,
					Downloaded: done, Total: item.Size, Metadata: batch.metadata()})
			}
			if _, err := client.DownloadAndDecrypt(ctx, item, dst, report); err != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: err.Error()}
				return resp
			}
			results = append(results, dlEntry{
				Index:        idx,
				Name:         fn,
				DestPath:     dst,
				Size:         item.Size,
				ChecksumType: engine.AlgoMegaAESCTMAC,
			})
		}
		resp.Result = map[string]any{
			"provider":   "mega",
			"share_id":   ref.ID,
			"dest_dir":   destDir,
			"count":      len(results),
			"downloaded": results,
		}
		return resp

	case share.ProviderBaidu:
		if p.Cookie == "" && p.BDUSS == "" {
			resp.Error = &rpcError{Code: errCodeAuthRequired, Message: baidu.ErrAuthRequired.Error()}
			return resp
		}
		prov := baidu.New(baidu.Config{
			BaseURL:      p.BaseURL,
			Cookie:       p.Cookie,
			BDUSS:        p.BDUSS,
			SToken:       p.SToken,
			AccountID:    p.AccountID,
			StagingStore: s.stagingStore,
		})
		isSVIP := p.IsSVIP
		if p.AccountID == "" || !isSVIP {
			acct, aerr := prov.CheckAccount(ctx)
			if aerr != nil {
				if errors.Is(aerr, baidu.ErrAuthRequired) {
					resp.Error = mapProviderErr("baidu", fmt.Errorf("%w: session expired or invalid; run `linkget pan login baidu`", baidu.ErrAuthRequired))
					return resp
				}
			} else if acct.IsSVIP {
				isSVIP = true
			}
		}
		sess, err := prov.VerifyPasscode(ctx, det.ShareID, det.Passcode)
		if err != nil {
			resp.Error = mapProviderErr("baidu", err)
			return resp
		}
		dir := p.DirPath
		if dir == "" {
			dir = "/"
		}
		all, err := prov.ListFilesWithSession(ctx, &sess, dir)
		if err != nil {
			resp.Error = mapProviderErr("baidu", err)
			return resp
		}
		var files []baidu.ShareItem
		for _, it := range all {
			if !it.IsDir {
				files = append(files, it)
			}
		}
		indices, err := selectFileIndices(len(files), p.SelectedFiles)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		batch = newBatch(indices, func(i int) int64 { return files[i].Size })
		results := make([]dlEntry, 0, len(indices))
		effectiveConns := p.Connections
		if effectiveConns <= 0 && !isSVIP {
			// Non-SVIP Baidu free tier aggressively drops/stalls excess parallel connections;
			// cap default concurrency to 2 so downloads proceed steadily without watchdog aborts.
			effectiveConns = 2
		}
		for _, idx := range indices {
			batch.file++
			item := files[idx]
			taskKey := newSessionToken("bd")
			spec, err := prov.ResolveDirectDownload(ctx, sess, item, isSVIP)
			if errors.Is(err, baidu.ErrDirectDownloadUnavailable) {
				staged, serr := prov.StageTransfer(ctx, sess, item, taskKey)
				if serr != nil {
					resp.Error = mapProviderErr("baidu", serr)
					return resp
				}
				spec, err = prov.DownloadStaged(ctx, staged, item)
				if err != nil {
					cctx, done := cleanupContext()
					_ = prov.CleanupStaged(cctx, staged.Receipt, taskKey)
					done()
				}
			}
			if err != nil {
				resp.Error = mapProviderErr("baidu", err)
				return resp
			}
			var ck *engine.ChecksumSpec
			if spec.Checksum != "" && spec.ChecksumType != "" && baidu.IsValidHexChecksum(spec.Checksum) {
				ck = &engine.ChecksumSpec{Algorithm: spec.ChecksumType, Expected: spec.Checksum}
			}
			fn := sanitizeLocalName(spec.Filename, fmt.Sprintf("baidu_%d", item.FSID))
			dst := filepath.Join(destDir, fn)
			origConns := p.Connections
			p.Connections = effectiveConns
			doneTask, derr := enqueueAndWait("baidu", spec.URL, dst, fn, spec.Headers, ck)
			p.Connections = origConns
			cleaned := false
			if spec.UsedStaging && spec.Receipt != nil {
				cctx, done := cleanupContext()
				if cerr := prov.CleanupStaged(cctx, *spec.Receipt, taskKey); cerr == nil {
					cleaned = true
				}
				done()
			}
			if derr != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: derr.Error()}
				return resp
			}
			results = append(results, dlEntry{
				Index:        idx,
				Name:         fn,
				DestPath:     dst,
				Size:         doneTask.Total,
				TaskID:       doneTask.ID,
				UsedStaging:  spec.UsedStaging,
				CleanedUp:    cleaned,
				ChecksumType: spec.ChecksumType,
			})
		}
		resp.Result = map[string]any{
			"provider":   "baidu",
			"share_id":   det.ShareID,
			"dest_dir":   destDir,
			"count":      len(results),
			"downloaded": results,
		}
		return resp

	case share.ProviderQuark:
		if p.Cookie == "" {
			resp.Error = &rpcError{Code: errCodeAuthRequired, Message: quark.ErrAuthRequired.Error()}
			return resp
		}
		prov := quark.New(quark.Config{
			BaseURL:      p.BaseURL,
			Cookie:       p.Cookie,
			AccountID:    p.AccountID,
			StagingStore: s.stagingStore,
		})
		sess, err := prov.VerifyPasscode(ctx, det.ShareID, det.Passcode)
		if err != nil {
			resp.Error = mapProviderErr("quark", err)
			return resp
		}
		parent := p.ParentID
		if parent == "" {
			parent = "0"
		}
		all, err := prov.ListAllFiles(ctx, sess, parent)
		if err != nil {
			resp.Error = mapProviderErr("quark", err)
			return resp
		}
		var files []quark.ShareItem
		for _, it := range all {
			if !it.IsDir {
				files = append(files, it)
			}
		}
		indices, err := selectFileIndices(len(files), p.SelectedFiles)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		batch = newBatch(indices, func(i int) int64 { return files[i].Size })
		results := make([]dlEntry, 0, len(indices))
		for _, idx := range indices {
			batch.file++
			item := files[idx]
			taskKey := newSessionToken("qk")
			spec, err := prov.ResolveDownload(ctx, sess, item, taskKey)
			if err != nil {
				resp.Error = mapProviderErr("quark", err)
				return resp
			}
			var ck *engine.ChecksumSpec
			if spec.Checksum != "" && spec.ChecksumType != "" {
				ck = &engine.ChecksumSpec{Algorithm: spec.ChecksumType, Expected: spec.Checksum}
			}
			fn := sanitizeLocalName(spec.Filename, item.FID)
			dst := filepath.Join(destDir, fn)
			doneTask, derr := enqueueAndWait("quark", spec.URL, dst, fn, spec.Headers, ck)
			cleaned := false
			if spec.UsedStaging && spec.Receipt != nil {
				cctx, done := cleanupContext()
				if cerr := prov.CleanupStaged(cctx, *spec.Receipt, taskKey); cerr == nil {
					cleaned = true
				}
				done()
			}
			if derr != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: derr.Error()}
				return resp
			}
			results = append(results, dlEntry{
				Index:        idx,
				Name:         fn,
				DestPath:     dst,
				Size:         doneTask.Total,
				TaskID:       doneTask.ID,
				UsedStaging:  spec.UsedStaging,
				CleanedUp:    cleaned,
				ChecksumType: spec.ChecksumType,
			})
		}
		resp.Result = map[string]any{
			"provider":   "quark",
			"share_id":   det.ShareID,
			"dest_dir":   destDir,
			"count":      len(results),
			"downloaded": results,
		}
		return resp

	case share.Provider123Pan:
		prov := pan123.New(pan123.Config{
			BaseURL:      p.BaseURL,
			AccessToken:  p.AccessToken,
			AccountID:    p.AccountID,
			StagingStore: s.stagingStore,
		})
		sess, err := prov.GetShareInfo(ctx, det.ShareID, det.Passcode)
		if err != nil {
			resp.Error = mapProviderErr("pan123", err)
			return resp
		}
		var parentID int64
		if p.ParentID != "" {
			parentID, _ = strconv.ParseInt(p.ParentID, 10, 64)
		}
		all, err := prov.ListFiles(ctx, sess, parentID)
		if err != nil {
			resp.Error = mapProviderErr("pan123", err)
			return resp
		}
		var files []pan123.ShareItem
		for _, it := range all {
			if !it.IsDir {
				files = append(files, it)
			}
		}
		indices, err := selectFileIndices(len(files), p.SelectedFiles)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		batch = newBatch(indices, func(i int) int64 { return files[i].Size })
		results := make([]dlEntry, 0, len(indices))
		for _, idx := range indices {
			batch.file++
			item := files[idx]
			taskKey := newSessionToken("p123")
			spec, err := prov.ResolveDownload(ctx, sess, item, taskKey)
			if err != nil {
				resp.Error = mapProviderErr("pan123", err)
				return resp
			}
			var ck *engine.ChecksumSpec
			if spec.Checksum != "" && spec.ChecksumType != "" {
				ck = &engine.ChecksumSpec{Algorithm: spec.ChecksumType, Expected: spec.Checksum}
			}
			fn := sanitizeLocalName(spec.Filename, strconv.FormatInt(item.FileID, 10))
			dst := filepath.Join(destDir, fn)
			doneTask, derr := enqueueAndWait("pan123", spec.URL, dst, fn, spec.Headers, ck)
			cleaned := false
			if spec.UsedStaging && spec.Receipt != nil {
				cctx, done := cleanupContext()
				if cerr := prov.CleanupStaged(cctx, *spec.Receipt, taskKey); cerr == nil {
					cleaned = true
				}
				done()
			}
			if derr != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: derr.Error()}
				return resp
			}
			results = append(results, dlEntry{
				Index:        idx,
				Name:         fn,
				DestPath:     dst,
				Size:         doneTask.Total,
				TaskID:       doneTask.ID,
				UsedStaging:  spec.UsedStaging,
				CleanedUp:    cleaned,
				ChecksumType: spec.ChecksumType,
			})
		}
		resp.Result = map[string]any{
			"provider":   "pan123",
			"share_id":   det.ShareID,
			"dest_dir":   destDir,
			"count":      len(results),
			"downloaded": results,
		}
		return resp

	case share.ProviderPikPak:
		parseInput := rawInput
		if det.DecodedFrom == "thunder" && det.URL != "" {
			parseInput = det.URL
		}
		ref, err := pikpak.ParseShareURL(parseInput)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
			return resp
		}
		passcode := det.Passcode
		if passcode == "" {
			passcode = ref.PassCode
		}
		client := pikpak.NewClient(nil)
		if p.BaseURL != "" {
			client.APIBaseURL = p.BaseURL
		}
		if p.AccessToken != "" {
			client.AccessToken = p.AccessToken
		}
		parent := p.ParentID
		if parent == "" {
			parent = ref.ParentID
		}
		all, err := client.ListShare(ctx, ref.ShareID, passcode, parent)
		if err != nil {
			resp.Error = mapProviderErr("pikpak", err)
			return resp
		}
		var files []pikpak.ShareItem
		for _, it := range all {
			if !it.IsDir {
				files = append(files, it)
			}
		}
		indices, err := selectFileIndices(len(files), p.SelectedFiles)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		batch = newBatch(indices, func(i int) int64 { return files[i].Size })
		results := make([]dlEntry, 0, len(indices))
		for _, idx := range indices {
			batch.file++
			item := files[idx]
			taskKey := newSessionToken("pp")
			dlURL := item.DirectURL
			usedStaging := false
			var staged *pikpak.StagedTransfer
			var ck *engine.ChecksumSpec
			if item.GCID != "" {
				ck = &engine.ChecksumSpec{Algorithm: engine.AlgoGCID, Expected: item.GCID}
			}
			if item.AccessMode == pikpak.AccessRequiresOAuth || dlURL == "" {
				acctID := p.AccountID
				if acctID == "" {
					acctID = "pikpak-default"
				}
				st, serr := client.StageTransfer(ctx, acctID, taskKey, ref.ShareID, passcode, item, s.stagingStore)
				if serr != nil {
					resp.Error = mapProviderErr("pikpak", serr)
					return resp
				}
				staged = &st
				dlURL = st.DownloadURL
				usedStaging = true
				if st.GCID != "" {
					ck = &engine.ChecksumSpec{Algorithm: engine.AlgoGCID, Expected: st.GCID}
				}
			}
			fn := sanitizeLocalName(item.Name, item.ID)
			dst := filepath.Join(destDir, fn)
			doneTask, derr := enqueueAndWait("pikpak", dlURL, dst, fn, nil, ck)
			cleaned := false
			quotaWarn := ""
			if usedStaging && staged != nil {
				acctID := p.AccountID
				if acctID == "" {
					acctID = "pikpak-default"
				}
				cctx, done := cleanupContext()
				if warn, cerr := client.CleanupStagedTransfer(cctx, staged.Receipt, acctID, taskKey, s.stagingStore); cerr == nil {
					cleaned = true
					quotaWarn = warn
				}
				done()
			}
			if derr != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: derr.Error()}
				return resp
			}
			results = append(results, dlEntry{
				Index:        idx,
				Name:         fn,
				DestPath:     dst,
				Size:         doneTask.Total,
				TaskID:       doneTask.ID,
				UsedStaging:  usedStaging,
				CleanedUp:    cleaned,
				ChecksumType: engine.AlgoGCID,
				QuotaWarning: quotaWarn,
			})
		}
		resp.Result = map[string]any{
			"provider":   "pikpak",
			"share_id":   ref.ShareID,
			"dest_dir":   destDir,
			"count":      len(results),
			"downloaded": results,
		}
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: fmt.Sprintf("pan_download unsupported for provider %q", det.Provider)}
		return resp
	}
}

// ---------------------------------------------------------------------------
// Real BitTorrent / Magnet Download RPC: bt_download
// ---------------------------------------------------------------------------

func (s *server) handleBTDownload(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		Target                      string             `json:"target"`
		URL                         string             `json:"url"`
		DestDir                     string             `json:"dest_dir"`
		Folder                      string             `json:"folder"`
		SelectedFiles               []int              `json:"selected_files"`
		EnableHTTPTrackerSupplement bool               `json:"enable_http_tracker_supplement"`
		UDPBlocked                  bool               `json:"udp_blocked"`
		SupplementTrackers          []string           `json:"supplement_trackers"`
		Peers                       []torrent.PeerAddr `json:"peers"`
		SpeedLimit                  int64              `json:"speed_limit"`
		DisableTrackers             bool               `json:"disable_trackers"`
		DisableDHT                  bool               `json:"disable_dht"`
		MetadataTimeoutSeconds      int                `json:"metadata_timeout_seconds"`
		FetchMetadataOnly           bool               `json:"fetch_metadata_only"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	target := strings.TrimSpace(p.Target)
	if target == "" {
		target = strings.TrimSpace(p.URL)
	}
	if target == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "target is required"}
		return resp
	}
	destDir := strings.TrimSpace(p.DestDir)
	if destDir == "" {
		destDir = strings.TrimSpace(p.Folder)
	}
	if !p.FetchMetadataOnly && destDir == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "dest_dir (or folder) is required"}
		return resp
	}

	metaTimeout := time.Duration(p.MetadataTimeoutSeconds) * time.Second
	opts := torrent.LiveDownloadOptions{
		DestDir:       destDir,
		SelectedFiles: p.SelectedFiles,
		PolicyOptions: torrent.PolicyOptions{
			EnableHTTPTrackerSupplement: p.EnableHTTPTrackerSupplement,
			UDPBlocked:                  p.UDPBlocked,
			SupplementTrackers:          p.SupplementTrackers,
		},
		Peers:           p.Peers,
		SpeedLimit:      p.SpeedLimit,
		DisableTrackers: p.DisableTrackers,
		DisableDHT:      p.DisableDHT,
		MetadataTimeout: metaTimeout,
	}

	ctx, cancel := context.WithTimeout(s.ctx, transferTimeout)
	defer cancel()

	if p.FetchMetadataOnly {
		meta, err := torrent.FetchMagnetMetadata(ctx, target, opts)
		if err != nil {
			code := errCodeInternal
			if errors.Is(err, torrent.ErrPrivateTorrentIsolationViolation) {
				code = errCodePolicyRefused
			}
			resp.Error = &rpcError{Code: code, Message: err.Error()}
			return resp
		}
		pol := torrent.BuildSessionPolicy(meta, opts.PolicyOptions)
		resp.Result = map[string]any{
			"provider": "torrent",
			"torrent":  meta,
			"policy":   pol,
		}
		return resp
	}

	taskID := newSessionToken("bt")
	opts.OnProgress = func(prog engine.Progress) {
		s.emitProgress("bt_progress", queue.Task{ID: taskID, URL: target, Provider: "torrent", DestPath: destDir,
			Downloaded: prog.Downloaded, Total: prog.Total, Speed: prog.SpeedBytesPerSc, Percent: prog.Percent})
	}

	report, err := torrent.DownloadLive(ctx, target, opts)
	if err != nil {
		code := errCodeInternal
		if errors.Is(err, torrent.ErrPrivateTorrentIsolationViolation) {
			code = errCodePolicyRefused
		} else if errors.Is(err, torrent.ErrNoFilesSelected) {
			code = errCodeInvalidParams
		}
		resp.Error = &rpcError{Code: code, Message: err.Error()}
		return resp
	}
	resp.Result = map[string]any{
		"provider": "torrent",
		"task_id":  taskID,
		"dest_dir": destDir,
		"report":   report,
	}
	return resp
}

// ---------------------------------------------------------------------------
// Real Telegram MTProto RPCs: tg_login_qr, tg_login_phone, tg_dialogs, tg_scan, tg_download
// ---------------------------------------------------------------------------

type tgCommonParams struct {
	APIID      int    `json:"api_id"`
	APIHash    string `json:"api_hash"`
	ProxyURL   string `json:"proxy_url"`
	SessionB64 string `json:"session_b64"`
	SessionID  string `json:"session_id"`
}

func (s *server) createTGSession(p tgCommonParams) (*activeTGSession, error) {
	creds, err := telegram.ResolveAPICredentials(telegram.APICredentials{
		APIID:   p.APIID,
		APIHash: p.APIHash,
	})
	if err != nil {
		return nil, err
	}
	store := &telegram.MemorySessionStore{}
	if strings.TrimSpace(p.SessionB64) != "" {
		raw, err := base64.StdEncoding.DecodeString(strings.TrimSpace(p.SessionB64))
		if err != nil {
			return nil, fmt.Errorf("telegram: invalid session_b64: %w", err)
		}
		_ = store.Save(context.Background(), raw)
	}
	dialer := telegram.NewIPv4Dialer(telegram.DialConfig{ProxyURL: p.ProxyURL})
	factory := s.tgTransportFactory
	if factory == nil {
		factory = defaultTGTransportFactory
	}
	transport, closeFn, err := factory(telegram.GotdConfig{
		Creds:    creds,
		Sessions: store,
		Dialer:   dialer,
	})
	if err != nil {
		return nil, err
	}
	client, err := telegram.NewClient(creds, transport, store, dialer)
	if err != nil {
		if closeFn != nil {
			closeFn()
		}
		return nil, err
	}
	return &activeTGSession{
		transport: transport,
		client:    client,
		store:     store,
		closeFn:   closeFn,
		createdAt: time.Now().UTC(),
	}, nil
}

func (s *server) handleTGLoginQR(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		tgCommonParams
		Action string `json:"action"` // "start" or "poll"
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	action := strings.ToLower(strings.TrimSpace(p.Action))
	if action == "" {
		action = "start"
	}

	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	switch action {
	case "start":
		sess, err := s.createTGSession(p.tgCommonParams)
		if err != nil {
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		tok, err := sess.client.StartQRLogin(ctx)
		if err != nil {
			if sess.closeFn != nil {
				sess.closeFn()
			}
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		sess.qrToken = &tok
		sid := newSessionToken("tgqr")
		s.tgMu.Lock()
		s.tgSessions[sid] = sess
		s.tgMu.Unlock()

		expiresIn := int(time.Until(tok.ExpiresAt).Seconds())
		if expiresIn <= 0 {
			expiresIn = 30
		}
		resp.Result = map[string]any{
			"provider":   "telegram",
			"session_id": sid,
			"status":     string(telegram.AuthWaiting),
			"login_url":  tok.LoginURL,
			"qr_url":     tok.LoginURL,
			"expires_at": tok.ExpiresAt,
			"expires_in": expiresIn,
		}
		return resp

	case "poll":
		if strings.TrimSpace(p.SessionID) == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "session_id is required to poll Telegram QR login"}
			return resp
		}
		s.tgMu.Lock()
		sess := s.tgSessions[p.SessionID]
		s.tgMu.Unlock()
		if sess == nil || sess.qrToken == nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "unknown or expired Telegram QR login session_id"}
			return resp
		}
		st, err := sess.client.PollQRLogin(ctx, *sess.qrToken)
		if err != nil {
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		out := map[string]any{
			"provider":   "telegram",
			"session_id": p.SessionID,
			"status":     string(st),
		}
		if st == telegram.AuthAuthorized {
			blob, _ := sess.store.Load(ctx)
			out["session_b64"] = base64.StdEncoding.EncodeToString(blob)
			s.tgMu.Lock()
			delete(s.tgSessions, p.SessionID)
			s.tgMu.Unlock()
			if sess.closeFn != nil {
				sess.closeFn()
			}
		} else if st == telegram.AuthExpired {
			s.tgMu.Lock()
			delete(s.tgSessions, p.SessionID)
			s.tgMu.Unlock()
			if sess.closeFn != nil {
				sess.closeFn()
			}
		}
		resp.Result = out
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: fmt.Sprintf("unsupported tg_login_qr action %q (expected start or poll)", action)}
		return resp
	}
}

func (s *server) handleTGLoginPhone(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		tgCommonParams
		Step          string `json:"step"` // "send_code", "verify_code", "verify_2fa"
		Phone         string `json:"phone"`
		Code          string `json:"code"`
		Password      string `json:"password"`
		PhoneCodeHash string `json:"phone_code_hash"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	step := strings.ToLower(strings.TrimSpace(p.Step))
	if step == "" {
		step = "send_code"
	}

	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	switch step {
	case "send_code":
		if strings.TrimSpace(p.Phone) == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "phone is required"}
			return resp
		}
		sess, err := s.createTGSession(p.tgCommonParams)
		if err != nil {
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		ch, err := sess.client.StartPhoneLogin(ctx, p.Phone)
		if err != nil {
			if sess.closeFn != nil {
				sess.closeFn()
			}
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		sess.challenge = &ch
		sid := newSessionToken("tgph")
		s.tgMu.Lock()
		s.tgSessions[sid] = sess
		s.tgMu.Unlock()
		resp.Result = map[string]any{
			"provider":        "telegram",
			"session_id":      sid,
			"status":          string(telegram.AuthNeedsCode),
			"phone_code_hash": ch.PhoneCodeHash,
		}
		return resp

	case "verify_code":
		if strings.TrimSpace(p.SessionID) == "" || strings.TrimSpace(p.Code) == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "session_id and code are required"}
			return resp
		}
		s.tgMu.Lock()
		sess := s.tgSessions[p.SessionID]
		s.tgMu.Unlock()
		if sess == nil || sess.challenge == nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "unknown Telegram phone login session_id"}
			return resp
		}
		ch := *sess.challenge
		if p.PhoneCodeHash != "" {
			ch.PhoneCodeHash = p.PhoneCodeHash
		}
		st, err := sess.client.SubmitPhoneCode(ctx, ch, p.Code)
		if err != nil {
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		out := map[string]any{
			"provider":   "telegram",
			"session_id": p.SessionID,
			"status":     string(st),
		}
		if st == telegram.AuthAuthorized {
			blob, _ := sess.store.Load(ctx)
			out["session_b64"] = base64.StdEncoding.EncodeToString(blob)
			s.tgMu.Lock()
			delete(s.tgSessions, p.SessionID)
			s.tgMu.Unlock()
			if sess.closeFn != nil {
				sess.closeFn()
			}
		}
		resp.Result = out
		return resp

	case "verify_2fa":
		if strings.TrimSpace(p.SessionID) == "" || p.Password == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "session_id and password are required"}
			return resp
		}
		s.tgMu.Lock()
		sess := s.tgSessions[p.SessionID]
		s.tgMu.Unlock()
		if sess == nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "unknown Telegram login session_id"}
			return resp
		}
		st, err := sess.client.Submit2FAPassword(ctx, p.Password)
		if err != nil {
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		out := map[string]any{
			"provider":   "telegram",
			"session_id": p.SessionID,
			"status":     string(st),
		}
		if st == telegram.AuthAuthorized {
			blob, _ := sess.store.Load(ctx)
			out["session_b64"] = base64.StdEncoding.EncodeToString(blob)
			s.tgMu.Lock()
			delete(s.tgSessions, p.SessionID)
			s.tgMu.Unlock()
			if sess.closeFn != nil {
				sess.closeFn()
			}
		}
		resp.Result = out
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: fmt.Sprintf("unsupported tg_login_phone step %q", step)}
		return resp
	}
}

func (s *server) handleTGDialogs(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		tgCommonParams
		Limit int `json:"limit"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	sess, err := s.createTGSession(p.tgCommonParams)
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}
	defer func() {
		if sess.closeFn != nil {
			sess.closeFn()
		}
	}()

	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	dialogs, err := sess.client.ListDialogs(ctx, p.Limit)
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}
	resp.Result = map[string]any{
		"provider":           "telegram",
		"private_dm_refused": true,
		"count":              len(dialogs),
		"dialogs":            dialogs,
	}
	return resp
}

func parseTGMediaKinds(rawType string) []telegram.MediaKind {
	switch strings.ToLower(strings.TrimSpace(rawType)) {
	case "", "all":
		return nil
	case "video":
		return []telegram.MediaKind{telegram.MediaKindVideo, telegram.MediaKindVideoNote}
	case "audio":
		return []telegram.MediaKind{telegram.MediaKindAudio, telegram.MediaKindVoice}
	case "voice":
		return []telegram.MediaKind{telegram.MediaKindVoice}
	case "video_note":
		return []telegram.MediaKind{telegram.MediaKindVideoNote}
	case "document":
		return []telegram.MediaKind{telegram.MediaKindDocument}
	default:
		return nil
	}
}

func (s *server) handleTGScan(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		tgCommonParams
		Target     string `json:"target"`
		URL        string `json:"url"`
		DialogKind string `json:"dialog_kind"`
		MediaType  string `json:"media_type"`
		Keyword    string `json:"keyword"`
		Limit      int    `json:"limit"`
		MaxPages   int    `json:"max_pages"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	target := strings.TrimSpace(p.Target)
	if target == "" {
		target = strings.TrimSpace(p.URL)
	}
	if target == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "target is required"}
		return resp
	}
	if isTelegramPrivateDMTarget(target, p.DialogKind) {
		resp.Error = &rpcError{Code: errCodePolicyRefused, Message: telegram.ErrPrivateDMRefused.Error()}
		return resp
	}

	ref, err := telegram.ParseLink(target)
	if err != nil {
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
		return resp
	}

	sess, err := s.createTGSession(p.tgCommonParams)
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}
	defer func() {
		if sess.closeFn != nil {
			sess.closeFn()
		}
	}()

	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()

	dialog, err := sess.client.ResolveDialog(ctx, ref)
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}
	maxPages := p.MaxPages
	if maxPages <= 0 && p.Limit > 0 {
		maxPages = (p.Limit + telegram.DefaultPageSize - 1) / telegram.DefaultPageSize
		if maxPages < 1 {
			maxPages = 1
		}
	}
	items, err := sess.client.ScanMedia(ctx, dialog, telegram.ScanOptions{
		PageSize: telegram.DefaultPageSize,
		MaxPages: maxPages,
		Keyword:  p.Keyword,
		Kinds:    parseTGMediaKinds(p.MediaType),
	})
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}
	if ref.MessageID > 0 {
		filtered := make([]telegram.MediaItem, 0, 1)
		for _, it := range items {
			if it.MessageID == ref.MessageID {
				filtered = append(filtered, it)
			}
		}
		if len(filtered) > 0 {
			items = filtered
		}
	}
	if p.Limit > 0 && len(items) > p.Limit {
		items = items[:p.Limit]
	}

	resp.Result = map[string]any{
		"provider": "telegram",
		"dialog":   dialog,
		"count":    len(items),
		"items":    items,
	}
	return resp
}

func (s *server) handleTGDownload(req rpcRequest) rpcResponse {
	resp := rpcResponse{JSONRPC: "2.0", ID: req.ID}
	var p struct {
		tgCommonParams
		Target        string  `json:"target"`
		URL           string  `json:"url"`
		DialogKind    string  `json:"dialog_kind"`
		DestDir       string  `json:"dest_dir"`
		Folder        string  `json:"folder"`
		SelectedFiles []int   `json:"selected_files"`
		MessageIDs    []int64 `json:"message_ids"`
		MediaType     string  `json:"media_type"`
		Keyword       string  `json:"keyword"`
		Limit         int     `json:"limit"`
		MaxPages      int     `json:"max_pages"`
		Lanes         int     `json:"lanes"`
	}
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	target := strings.TrimSpace(p.Target)
	if target == "" {
		target = strings.TrimSpace(p.URL)
	}
	if target == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "target is required"}
		return resp
	}
	destDir := strings.TrimSpace(p.DestDir)
	if destDir == "" {
		destDir = strings.TrimSpace(p.Folder)
	}
	if destDir == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "dest_dir (or folder) is required"}
		return resp
	}
	if isTelegramPrivateDMTarget(target, p.DialogKind) {
		resp.Error = &rpcError{Code: errCodePolicyRefused, Message: telegram.ErrPrivateDMRefused.Error()}
		return resp
	}

	ref, err := telegram.ParseLink(target)
	if err != nil {
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
		return resp
	}

	sess, err := s.createTGSession(p.tgCommonParams)
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}
	defer func() {
		if sess.closeFn != nil {
			sess.closeFn()
		}
	}()

	ctx, cancel := context.WithTimeout(s.ctx, transferTimeout)
	defer cancel()

	dialog, err := sess.client.ResolveDialog(ctx, ref)
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}

	maxPages := p.MaxPages
	if maxPages <= 0 && p.Limit > 0 && len(p.MessageIDs) == 0 && ref.MessageID == 0 {
		maxPages = (p.Limit + telegram.DefaultPageSize - 1) / telegram.DefaultPageSize
		if maxPages < 1 {
			maxPages = 1
		}
	}

	items, err := sess.client.ScanMedia(ctx, dialog, telegram.ScanOptions{
		PageSize: telegram.DefaultPageSize,
		MaxPages: maxPages,
		Keyword:  p.Keyword,
		Kinds:    parseTGMediaKinds(p.MediaType),
	})
	if err != nil {
		resp.Error = mapProviderErr("telegram", err)
		return resp
	}

	// Filter by explicit message_ids or ref.MessageID if present.
	if len(p.MessageIDs) > 0 {
		want := make(map[int64]bool, len(p.MessageIDs))
		for _, id := range p.MessageIDs {
			want[id] = true
		}
		var matched []telegram.MediaItem
		for _, it := range items {
			if want[it.MessageID] {
				matched = append(matched, it)
			}
		}
		items = matched
	} else if ref.MessageID > 0 {
		var matched []telegram.MediaItem
		for _, it := range items {
			if it.MessageID == ref.MessageID {
				matched = append(matched, it)
			}
		}
		items = matched
	}
	if p.Limit > 0 && len(items) > p.Limit {
		items = items[:p.Limit]
	}

	indices, err := selectFileIndices(len(items), p.SelectedFiles)
	if err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}

	type tgDLEntry struct {
		MessageID     int64  `json:"message_id"`
		FileName      string `json:"file_name"`
		OutputPath    string `json:"output_path"`
		BytesWritten  int64  `json:"bytes_written"`
		SHA256        string `json:"sha256"`
		ResumedChunks int    `json:"resumed_chunks"`
		TotalChunks   int    `json:"total_chunks"`
	}
	downloaded := make([]tgDLEntry, 0, len(indices))
	batch := newBatch(indices, func(i int) int64 { return items[i].Size })
	for _, idx := range indices {
		batch.file++
		it := items[idx]
		fn := sanitizeLocalName(it.FileName, fmt.Sprintf("tg_%d.bin", it.MessageID))
		dst := filepath.Join(destDir, fn)
		res, err := sess.client.DownloadMedia(ctx, it, dst, telegram.DownloadOptions{
			Lanes: p.Lanes,
			OnProgress: func(done, total int64) {
				s.emitProgress("tg_progress", queue.Task{ID: fmt.Sprintf("tg_%d", it.MessageID), Provider: "telegram",
					Filename: fn, DestPath: dst, Downloaded: done, Total: total, Metadata: batch.metadata()})
			},
		})
		if err != nil {
			resp.Error = mapProviderErr("telegram", err)
			return resp
		}
		downloaded = append(downloaded, tgDLEntry{
			MessageID:     it.MessageID,
			FileName:      fn,
			OutputPath:    res.OutputPath,
			BytesWritten:  res.BytesWritten,
			SHA256:        res.SHA256,
			ResumedChunks: res.ResumedChunks,
			TotalChunks:   res.TotalChunks,
		})
	}

	resp.Result = map[string]any{
		"provider":   "telegram",
		"dialog":     dialog,
		"dest_dir":   destDir,
		"count":      len(downloaded),
		"downloaded": downloaded,
	}
	return resp
}
