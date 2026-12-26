// Package quark implements a clean-room MIT Quark Drive share and transfer provider.
package quark

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"path"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"linkget-pan/internal/engine"
	"linkget-pan/internal/staging"
)

const (
	ProviderName       = "quark"
	DefaultBaseURL     = "https://drive-pc.quark.cn"
	DefaultPassportURL = "https://uop.quark.cn"
	DefaultUserAgent   = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
	maxJSONResponse    = 8 << 20
	maxSearchNodes     = 5000
)

var (
	ErrPasscodeInvalid       = errors.New("quark: invalid share passcode")
	ErrShareExpired          = errors.New("quark: share expired or deleted")
	ErrAuthRequired          = errors.New("quark: authentication required")
	ErrRateLimited           = errors.New("quark: rate limited")
	ErrDirectDownloadRefused = errors.New("quark: direct download refused; staging fallback required")
	ErrStagingNotConfigured  = errors.New("quark: staging store and account_id required for staging fallback")
)

// Config configures a Quark Drive Provider instance.
type Config struct {
	BaseURL       string
	PassportURL   string
	HTTPClient    *http.Client
	Cookie        string
	AccountID     string
	StagingStore  *staging.Store
	StagingPrefix string
	UserAgent     string
}

// ShareSession holds verified Quark share access state (stoken kept out of logs/JSON).
type ShareSession struct {
	PwdID    string `json:"pwd_id"`
	Passcode string `json:"-"`
	SToken   string `json:"-"`
	Title    string `json:"title,omitempty"`
	Verified bool   `json:"verified"`
}

// ShareItem describes a Quark share file or folder.
type ShareItem struct {
	FID           string `json:"fid"`
	ShareFIDToken string `json:"-"`
	ParentFID     string `json:"parent_fid,omitempty"`
	Name          string `json:"name"`
	Path          string `json:"path"`
	Size          int64  `json:"size"`
	IsDir         bool   `json:"is_dir"`
	CRC64         string `json:"crc64,omitempty"`
	MD5           string `json:"md5,omitempty"`
	ModifiedAt    int64  `json:"modified_at,omitempty"`
}

// DownloadSpec describes a resolved Quark download target and CRC64 checksum metadata.
type DownloadSpec struct {
	URL          string                  `json:"url"`
	Headers      map[string]string       `json:"headers,omitempty"`
	Filename     string                  `json:"filename"`
	Size         int64                   `json:"size"`
	ChecksumType string                  `json:"checksum_type,omitempty"`
	Checksum     string                  `json:"checksum,omitempty"`
	UsedStaging  bool                    `json:"used_staging"`
	Receipt      *staging.StagingReceipt `json:"receipt,omitempty"`
	RetryHint    string                  `json:"retry_hint,omitempty"`
}

// StageResult holds a temporary staged Quark copy and its immutable ownership receipt.
type StageResult struct {
	RemoteID   string                 `json:"remote_id"`
	RemotePath string                 `json:"remote_path"`
	Receipt    staging.StagingReceipt `json:"receipt"`
	Note       string                 `json:"note"`
}

// QRStatus represents Quark QR login poll state.
type QRStatus string

const (
	QRStatusWaiting   QRStatus = "waiting"
	QRStatusScanned   QRStatus = "scanned"
	QRStatusConfirmed QRStatus = "confirmed"
	QRStatusExpired   QRStatus = "expired"
	QRStatusFailed    QRStatus = "failed"
)

// QRSession holds a pending Quark QR login token.
type QRSession struct {
	Token     string    `json:"token"`
	QRURL     string    `json:"qr_url"`
	CreatedAt time.Time `json:"created_at"`
}

// QRPollResult holds one Quark QR poll outcome.
type QRPollResult struct {
	Status  QRStatus `json:"status"`
	Cookie  string   `json:"-"`
	Message string   `json:"message,omitempty"`
}

// AccountInfo describes authenticated Quark account state.
type AccountInfo struct {
	AccountID  string `json:"account_id"`
	Nickname   string `json:"nickname"`
	IsVIP      bool   `json:"is_vip"`
	TotalQuota int64  `json:"total_quota"`
	UsedQuota  int64  `json:"used_quota"`
}

var (
	quarkSecretKVRe = regexp.MustCompile(`(?i)\b(stoken|kps|sign|vcode|cookie|token|auth_key|passcode|__pus|__puus)\s*=\s*([^;\s&"']+)`)
	quarkURLRe      = regexp.MustCompile(`(?i)https?://[^\s"'<>]+`)
)

// RedactSecrets masks Quark session cookies, stoken, and signed URL parameters.
func RedactSecrets(s string) string {
	if s == "" {
		return ""
	}
	redacted := quarkURLRe.ReplaceAllStringFunc(s, redactURL)
	return quarkSecretKVRe.ReplaceAllString(redacted, "$1=REDACTED")
}

func redactURL(raw string) string {
	u, err := url.Parse(raw)
	if err != nil {
		return "<invalid-url>"
	}
	if u.User != nil {
		u.User = url.User("***")
	}
	if u.RawQuery != "" {
		q := u.Query()
		for k := range q {
			lk := strings.ToLower(k)
			if strings.Contains(lk, "token") ||
				strings.Contains(lk, "sign") ||
				strings.Contains(lk, "kps") ||
				strings.Contains(lk, "vcode") ||
				strings.Contains(lk, "auth") ||
				strings.Contains(lk, "key") ||
				strings.Contains(lk, "cookie") ||
				strings.Contains(lk, "pwd") {
				q.Set(k, "REDACTED")
			}
		}
		u.RawQuery = q.Encode()
	}
	return u.String()
}

// ClassifyTransportError classifies Quark EOF, TLS, reset, and timeout errors into retry hints.
func ClassifyTransportError(err error) (retryable bool, hint string) {
	if err == nil {
		return false, ""
	}
	if errors.Is(err, context.Canceled) {
		return false, "cancelled"
	}
	if errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) {
		return true, "eof_reconnect"
	}
	if errors.Is(err, syscall.ECONNRESET) || errors.Is(err, syscall.EPIPE) {
		return true, "conn_reset"
	}
	var recordErr tls.RecordHeaderError
	if errors.As(err, &recordErr) {
		return true, "tls_retry"
	}
	var netErr net.Error
	if errors.As(err, &netErr) && netErr.Timeout() {
		return true, "timeout_retry"
	}
	msg := strings.ToLower(err.Error())
	switch {
	case strings.Contains(msg, "unexpected eof") || strings.Contains(msg, "eof"):
		return true, "eof_reconnect"
	case strings.Contains(msg, "tls") || strings.Contains(msg, "handshake") || strings.Contains(msg, "remote error:"):
		return true, "tls_retry"
	case strings.Contains(msg, "connection reset") || strings.Contains(msg, "broken pipe"):
		return true, "conn_reset"
	case strings.Contains(msg, "timeout"):
		return true, "timeout_retry"
	default:
		return false, ""
	}
}

func sanitizeRemoteFilename(name string) string {
	cleaned := strings.ReplaceAll(name, "\\", "/")
	base := path.Base(cleaned)
	base = strings.Map(func(r rune) rune {
		if r < 32 || r == 127 || r == '/' {
			return -1
		}
		return r
	}, base)
	base = strings.TrimSpace(base)
	if base == "" || base == "." || base == ".." {
		return "file.bin"
	}
	return base
}

func sanitizeTaskSegment(taskID string) string {
	var b strings.Builder
	for _, r := range strings.TrimSpace(taskID) {
		if (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') || r == '-' || r == '_' {
			b.WriteRune(r)
		}
	}
	if b.Len() == 0 {
		return "task"
	}
	return b.String()
}

// Provider implements Quark Drive share inspection, direct-first download resolution, and QR login.
type Provider struct {
	mu            sync.RWMutex
	baseURL       string
	passportURL   string
	client        *http.Client
	cookie        string
	accountID     string
	stagingStore  *staging.Store
	stagingPrefix string
	userAgent     string
}

// New constructs a Quark Drive Provider.
func New(cfg Config) *Provider {
	base := strings.TrimRight(strings.TrimSpace(cfg.BaseURL), "/")
	if base == "" {
		base = DefaultBaseURL
	}
	passport := strings.TrimRight(strings.TrimSpace(cfg.PassportURL), "/")
	if passport == "" {
		passport = DefaultPassportURL
	}
	client := cfg.HTTPClient
	if client == nil {
		client = &http.Client{Timeout: 30 * time.Second}
	}
	ua := strings.TrimSpace(cfg.UserAgent)
	if ua == "" {
		ua = DefaultUserAgent
	}
	prefix := strings.TrimSpace(cfg.StagingPrefix)
	if prefix == "" {
		prefix = staging.DefaultStagingPrefix
	}
	prefix = path.Clean("/"+prefix) + "/"

	return &Provider{
		baseURL:       base,
		passportURL:   passport,
		client:        client,
		cookie:        strings.TrimSpace(cfg.Cookie),
		accountID:     strings.TrimSpace(cfg.AccountID),
		stagingStore:  cfg.StagingStore,
		stagingPrefix: prefix,
		userAgent:     ua,
	}
}

func (p *Provider) currentCookie() string {
	p.mu.RLock()
	defer p.mu.RUnlock()
	return p.cookie
}

func (p *Provider) doJSON(ctx context.Context, method, fullURL string, payload any, out any) error {
	var body io.Reader
	if payload != nil {
		raw, err := json.Marshal(payload)
		if err != nil {
			return fmt.Errorf("quark: marshal request: %w", err)
		}
		body = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, method, fullURL, body)
	if err != nil {
		return fmt.Errorf("quark: build request: %s", RedactSecrets(err.Error()))
	}
	req.Header.Set("User-Agent", p.userAgent)
	req.Header.Set("Referer", "https://pan.quark.cn/")
	req.Header.Set("Origin", "https://pan.quark.cn")
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if ck := p.currentCookie(); ck != "" {
		req.Header.Set("Cookie", ck)
	}

	resp, err := p.client.Do(req)
	if err != nil {
		retryable, hint := ClassifyTransportError(err)
		if retryable {
			return fmt.Errorf("quark: transport error (%s, retry_hint=%s): %s", RedactSecrets(fullURL), hint, RedactSecrets(err.Error()))
		}
		return fmt.Errorf("quark: request failed (%s): %s", RedactSecrets(fullURL), RedactSecrets(err.Error()))
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusTooManyRequests {
		return ErrRateLimited
	}
	if resp.StatusCode == http.StatusUnauthorized {
		return ErrAuthRequired
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("quark: HTTP %d from %s", resp.StatusCode, RedactSecrets(fullURL))
	}

	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxJSONResponse))
	if err != nil {
		return fmt.Errorf("quark: read body: %s", RedactSecrets(err.Error()))
	}
	if err := json.Unmarshal(raw, out); err != nil {
		return fmt.Errorf("quark: decode json from %s: %w", RedactSecrets(fullURL), err)
	}
	return nil
}

// VerifyPasscode verifies a Quark share passcode and returns a ShareSession carrying stoken.
func (p *Provider) VerifyPasscode(ctx context.Context, pwdID, passcode string) (ShareSession, error) {
	id := strings.TrimSpace(pwdID)
	if id == "" {
		return ShareSession{}, errors.New("quark: pwd_id is required")
	}
	endpoint := fmt.Sprintf("%s/1/clouddrive/share/sharepage/token?pr=ucpro&fr=pc", p.baseURL)
	reqBody := map[string]string{
		"pwd_id":   id,
		"passcode": strings.TrimSpace(passcode),
	}
	var resp struct {
		Status  int    `json:"status"`
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			SToken string `json:"stoken"`
			Title  string `json:"title"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
		return ShareSession{}, err
	}

	switch resp.Code {
	case 0:
		if strings.TrimSpace(resp.Data.SToken) == "" {
			return ShareSession{}, errors.New("quark: share token response missing stoken")
		}
		return ShareSession{
			PwdID:    id,
			Passcode: strings.TrimSpace(passcode),
			SToken:   resp.Data.SToken,
			Title:    resp.Data.Title,
			Verified: true,
		}, nil
	case 41008:
		return ShareSession{}, ErrPasscodeInvalid
	case 41004, 41005, 41010, 41011:
		return ShareSession{}, ErrShareExpired
	case 42900:
		return ShareSession{}, ErrRateLimited
	default:
		return ShareSession{}, fmt.Errorf("quark: verify failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
}

// ListFiles fetches a single page of items inside a Quark share folder.
func (p *Provider) ListFiles(ctx context.Context, sess ShareSession, parentFID string, page, pageSize int) ([]ShareItem, bool, error) {
	if strings.TrimSpace(sess.PwdID) == "" || strings.TrimSpace(sess.SToken) == "" {
		return nil, false, errors.New("quark: verified share session required")
	}
	if page <= 0 {
		page = 1
	}
	if pageSize <= 0 || pageSize > 200 {
		pageSize = 50
	}
	if parentFID == "" {
		parentFID = "0"
	}

	q := url.Values{}
	q.Set("pr", "ucpro")
	q.Set("fr", "pc")
	q.Set("pwd_id", sess.PwdID)
	q.Set("stoken", sess.SToken)
	q.Set("pdir_fid", parentFID)
	q.Set("_page", strconv.Itoa(page))
	q.Set("_size", strconv.Itoa(pageSize))

	endpoint := fmt.Sprintf("%s/1/clouddrive/share/sharepage/detail?%s", p.baseURL, q.Encode())
	var resp struct {
		Code     int    `json:"code"`
		Message  string `json:"message"`
		Metadata struct {
			Total int `json:"_total"`
			Count int `json:"_count"`
			Page  int `json:"_page"`
			Size  int `json:"_size"`
		} `json:"metadata"`
		Data struct {
			List []struct {
				FID           string `json:"fid"`
				FileName      string `json:"file_name"`
				Size          int64  `json:"size"`
				Dir           bool   `json:"dir"`
				ShareFIDToken string `json:"share_fid_token"`
				CRC64         string `json:"crc64"`
				MD5           string `json:"md5"`
				UpdatedAt     int64  `json:"updated_at"`
			} `json:"list"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
		return nil, false, err
	}

	switch resp.Code {
	case 0:
	case 41004, 41005, 41010:
		return nil, false, ErrShareExpired
	case 41008:
		return nil, false, ErrPasscodeInvalid
	case 42900:
		return nil, false, ErrRateLimited
	default:
		return nil, false, fmt.Errorf("quark: list failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}

	items := make([]ShareItem, 0, len(resp.Data.List))
	for _, row := range resp.Data.List {
		items = append(items, ShareItem{
			FID:           row.FID,
			ShareFIDToken: row.ShareFIDToken,
			ParentFID:     parentFID,
			Name:          row.FileName,
			Path:          "/" + strings.TrimLeft(row.FileName, "/"),
			Size:          row.Size,
			IsDir:         row.Dir,
			CRC64:         strings.TrimSpace(row.CRC64),
			MD5:           strings.ToLower(strings.TrimSpace(row.MD5)),
			ModifiedAt:    row.UpdatedAt,
		})
	}

	hasMore := false
	if resp.Metadata.Total > 0 {
		hasMore = page*pageSize < resp.Metadata.Total
	} else if len(items) == pageSize {
		hasMore = true
	}
	return items, hasMore, nil
}

// ListAllFiles automatically paginates through every page in parentFID.
func (p *Provider) ListAllFiles(ctx context.Context, sess ShareSession, parentFID string) ([]ShareItem, error) {
	var all []ShareItem
	for page := 1; page <= 100; page++ {
		batch, hasMore, err := p.ListFiles(ctx, sess, parentFID, page, 50)
		if err != nil {
			return nil, err
		}
		all = append(all, batch...)
		if !hasMore || len(batch) == 0 {
			break
		}
	}
	return all, nil
}

// SearchFiles recursively traverses subfolders under rootFID and matches keyword case-insensitively.
func (p *Provider) SearchFiles(ctx context.Context, sess ShareSession, rootFID, keyword string) ([]ShareItem, error) {
	if rootFID == "" {
		rootFID = "0"
	}
	needle := strings.ToLower(strings.TrimSpace(keyword))
	type node struct {
		fid    string
		prefix string
	}
	queue := []node{{fid: rootFID, prefix: ""}}
	visited := map[string]bool{}
	var matches []ShareItem
	seenNodes := 0

	for len(queue) > 0 {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		cur := queue[0]
		queue = queue[1:]
		if visited[cur.fid] {
			continue
		}
		visited[cur.fid] = true

		entries, err := p.ListAllFiles(ctx, sess, cur.fid)
		if err != nil {
			return nil, err
		}
		for _, item := range entries {
			seenNodes++
			if seenNodes > maxSearchNodes {
				return matches, nil
			}
			fullPath := path.Clean("/" + cur.prefix + "/" + item.Name)
			item.Path = fullPath
			if needle == "" || strings.Contains(strings.ToLower(item.Name), needle) || strings.Contains(strings.ToLower(fullPath), needle) {
				matches = append(matches, item)
			}
			if item.IsDir && item.FID != "" && !visited[item.FID] {
				queue = append(queue, node{fid: item.FID, prefix: fullPath})
			}
		}
	}
	return matches, nil
}

// ResolveDirectDownload requests a direct Quark download URL without saving to the user's cloud drive.
func (p *Provider) ResolveDirectDownload(ctx context.Context, sess ShareSession, item ShareItem) (DownloadSpec, error) {
	if item.IsDir {
		return DownloadSpec{}, errors.New("quark: cannot resolve download link for a directory")
	}
	endpoint := fmt.Sprintf("%s/1/clouddrive/file/download?pr=ucpro&fr=pc", p.baseURL)
	reqBody := map[string]any{
		"fids":            []string{item.FID},
		"pwd_id":          sess.PwdID,
		"stoken":          sess.SToken,
		"share_fid_token": item.ShareFIDToken,
	}
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    []struct {
			FID         string `json:"fid"`
			DownloadURL string `json:"download_url"`
			Size        int64  `json:"size"`
			CRC64       string `json:"crc64"`
			MD5         string `json:"md5"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
		return DownloadSpec{}, err
	}

	switch resp.Code {
	case 0:
		if len(resp.Data) == 0 || strings.TrimSpace(resp.Data[0].DownloadURL) == "" {
			return DownloadSpec{}, ErrDirectDownloadRefused
		}
		crc := strings.TrimSpace(resp.Data[0].CRC64)
		if crc == "" {
			crc = item.CRC64
		}
		size := resp.Data[0].Size
		if size <= 0 {
			size = item.Size
		}
		headers := map[string]string{
			"User-Agent": p.userAgent,
			"Referer":    "https://pan.quark.cn/",
		}
		if ck := p.currentCookie(); ck != "" {
			headers["Cookie"] = ck
		}
		return DownloadSpec{
			URL:          resp.Data[0].DownloadURL,
			Headers:      headers,
			Filename:     item.Name,
			Size:         size,
			ChecksumType: engine.AlgoCRC64ECMA,
			Checksum:     crc,
			UsedStaging:  false,
		}, nil
	case 41013, 41020, 41022, 40301:
		return DownloadSpec{}, ErrDirectDownloadRefused
	case 41004, 41005, 41010:
		return DownloadSpec{}, ErrShareExpired
	case 42900:
		return DownloadSpec{}, ErrRateLimited
	default:
		return DownloadSpec{}, fmt.Errorf("quark: direct download failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
}

// ResolveDownload prioritizes direct download without occupying cloud quota, falling back to
// StageTransfer ONLY when Quark explicitly refuses direct download.
func (p *Provider) ResolveDownload(ctx context.Context, sess ShareSession, item ShareItem, taskID string) (DownloadSpec, error) {
	spec, err := p.ResolveDirectDownload(ctx, sess, item)
	if err == nil {
		return spec, nil
	}
	if !errors.Is(err, ErrDirectDownloadRefused) {
		return DownloadSpec{}, err
	}

	staged, err := p.StageTransfer(ctx, sess, item, taskID)
	if err != nil {
		return DownloadSpec{}, err
	}
	stagedItem := item
	stagedItem.FID = staged.RemoteID
	stagedItem.ShareFIDToken = ""
	stagedSpec, err := p.ResolveDirectDownload(ctx, ShareSession{}, stagedItem)
	if err != nil {
		cctx, done := staging.CleanupContext()
		defer done()
		if cerr := p.CleanupStaged(cctx, staged.Receipt, taskID); cerr != nil {
			return DownloadSpec{}, fmt.Errorf("quark: no download link for the temporary copy, which is still at %s: %w", staged.RemotePath, err)
		}
		return DownloadSpec{}, fmt.Errorf("quark: no download link for the temporary copy: %w", err)
	}
	rcpt := staged.Receipt
	stagedSpec.UsedStaging = true
	stagedSpec.Receipt = &rcpt
	return stagedSpec, nil
}

// StageTransfer saves a shared Quark item into /.linkget-staging/<taskID>/ and issues an
// immutable StagingReceipt.
func (p *Provider) StageTransfer(ctx context.Context, sess ShareSession, item ShareItem, taskID string) (StageResult, error) {
	p.mu.RLock()
	store := p.stagingStore
	accountID := p.accountID
	prefix := p.stagingPrefix
	p.mu.RUnlock()

	if store == nil || accountID == "" {
		return StageResult{}, ErrStagingNotConfigured
	}
	if strings.TrimSpace(taskID) == "" {
		return StageResult{}, errors.New("quark: task_id is required for staging fallback")
	}

	targetDir := path.Clean(prefix + sanitizeTaskSegment(taskID))
	targetPath := path.Clean(targetDir + "/" + sanitizeRemoteFilename(item.Name))

	ctx, cancel, err := staging.CopyContext(ctx)
	if err != nil {
		return StageResult{}, err
	}
	defer cancel()
	endpoint := fmt.Sprintf("%s/1/clouddrive/share/sharepage/save?pr=ucpro&fr=pc", p.baseURL)
	reqBody := map[string]any{
		"fid_list":       []string{item.FID},
		"fid_token_list": []string{item.ShareFIDToken},
		"to_pdir_path":   targetDir,
		"pwd_id":         sess.PwdID,
		"stoken":         sess.SToken,
		"pdir_fid":       "0",
		"scene":          "link",
	}
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			SavedFIDs  []string `json:"save_as_top_fids"`
			RemotePath string   `json:"remote_path"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
		return StageResult{}, err
	}
	if resp.Code != 0 {
		if resp.Code == 41004 || resp.Code == 41005 {
			return StageResult{}, ErrShareExpired
		}
		return StageResult{}, fmt.Errorf("quark: stage save failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}

	// Deletion goes by this ID, so it must be the one Quark gave the copy.
	if len(resp.Data.SavedFIDs) != 1 || strings.TrimSpace(resp.Data.SavedFIDs[0]) == "" {
		return StageResult{}, fmt.Errorf("quark: Quark did not say which file is the temporary copy, so it stays in %s", targetDir)
	}
	remoteID := resp.Data.SavedFIDs[0]
	remotePath := targetPath
	if resp.Data.RemotePath != "" {
		remotePath = path.Clean("/" + resp.Data.RemotePath)
	}

	receipt, err := store.Issue(staging.IssueRequest{
		Provider:   ProviderName,
		AccountID:  accountID,
		TaskID:     taskID,
		RemoteID:   remoteID,
		RemotePath: remotePath,
		SourceID:   item.FID,
		TaskDir:    targetDir,
	})
	if err != nil {
		return StageResult{}, fmt.Errorf("quark: staged file at %s kept for safety (receipt error): %w", remotePath, err)
	}
	return StageResult{
		RemoteID:   remoteID,
		RemotePath: remotePath,
		Receipt:    receipt,
		Note:       fmt.Sprintf("Staged Quark fallback copy at %s (receipt=%s).", remotePath, receipt.ReceiptID),
	}, nil
}

// CleanupStaged deletes a staged Quark copy ONLY after cryptographic receipt verification.
func (p *Provider) CleanupStaged(ctx context.Context, receipt staging.StagingReceipt, taskID string) error {
	p.mu.RLock()
	store := p.stagingStore
	accountID := p.accountID
	p.mu.RUnlock()

	if store == nil || accountID == "" {
		return staging.ErrUnverifiedOwner
	}

	deleter := staging.RemoteDeleterFunc(func(ctx context.Context, provider, acctID, remoteID, remotePath string) error {
		endpoint := fmt.Sprintf("%s/1/clouddrive/file/delete?pr=ucpro&fr=pc", p.baseURL)
		reqBody := map[string]any{
			"action_type":  2,
			"filelist":     []string{remoteID},
			"exclude_fids": []string{},
		}
		var resp struct {
			Code    int    `json:"code"`
			Message string `json:"message"`
		}
		if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
			return err
		}
		if resp.Code != 0 {
			return fmt.Errorf("quark: remote delete failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
		}
		return nil
	})
	return store.SafeDelete(ctx, receipt, accountID, taskID, deleter)
}

// RequestQR starts a Quark QR login session.
func (p *Provider) RequestQR(ctx context.Context) (QRSession, error) {
	endpoint := fmt.Sprintf("%s/cas/ajax/getTokenForQrcodeLogin?client_id=532&v=1.2", p.passportURL)
	var resp struct {
		Status  int    `json:"status"`
		Message string `json:"message"`
		Data    struct {
			Members struct {
				Token string `json:"token"`
			} `json:"members"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
		return QRSession{}, err
	}
	token := strings.TrimSpace(resp.Data.Members.Token)
	if resp.Status != 2000000 || token == "" {
		return QRSession{}, fmt.Errorf("quark: request QR failed (status=%d): %s", resp.Status, RedactSecrets(resp.Message))
	}
	return QRSession{
		Token:     token,
		QRURL:     fmt.Sprintf("https://su.quark.cn/4_eMHBJ?token=%s&client_id=532", url.QueryEscape(token)),
		CreatedAt: time.Now().UTC(),
	}, nil
}

// PollQR checks the status of a Quark QR login session.
func (p *Provider) PollQR(ctx context.Context, sess QRSession) (QRPollResult, error) {
	if strings.TrimSpace(sess.Token) == "" {
		return QRPollResult{Status: QRStatusFailed}, errors.New("quark: QR session missing token")
	}
	endpoint := fmt.Sprintf("%s/cas/ajax/getServiceTicketByQrcodeToken?client_id=532&v=1.2&token=%s", p.passportURL, url.QueryEscape(sess.Token))
	var resp struct {
		Status  int    `json:"status"`
		Message string `json:"message"`
		Data    struct {
			Members struct {
				ServiceTicket string `json:"service_ticket"`
				Cookie        string `json:"cookie"`
			} `json:"members"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
		return QRPollResult{Status: QRStatusFailed}, err
	}

	switch resp.Status {
	case 50004001:
		return QRPollResult{Status: QRStatusWaiting, Message: "waiting for scan"}, nil
	case 50004003:
		return QRPollResult{Status: QRStatusScanned, Message: "scanned"}, nil
	case 50004002:
		return QRPollResult{Status: QRStatusExpired, Message: "qr expired"}, nil
	case 2000000:
		ck := strings.TrimSpace(resp.Data.Members.Cookie)
		if ck == "" && resp.Data.Members.ServiceTicket != "" {
			ck = "__pus=" + resp.Data.Members.ServiceTicket
		}
		if ck != "" {
			p.mu.Lock()
			p.cookie = ck
			p.mu.Unlock()
		}
		return QRPollResult{Status: QRStatusConfirmed, Cookie: ck, Message: "confirmed"}, nil
	default:
		return QRPollResult{Status: QRStatusFailed, Message: fmt.Sprintf("status=%d", resp.Status)}, nil
	}
}

// CheckAccount verifies the active Quark session and returns account info.
func (p *Provider) CheckAccount(ctx context.Context) (AccountInfo, error) {
	endpoint := fmt.Sprintf("%s/1/clouddrive/member?pr=ucpro&fr=pc", p.baseURL)
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			MemberID    string `json:"member_id"`
			Nickname    string `json:"nickname"`
			MemberType  string `json:"member_type"`
			TotalCap    int64  `json:"total_capacity"`
			UsedCap     int64  `json:"use_capacity"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
		return AccountInfo{}, err
	}
	if resp.Code != 0 {
		if resp.Code == 40100 || resp.Code == 40101 {
			return AccountInfo{}, ErrAuthRequired
		}
		return AccountInfo{}, fmt.Errorf("quark: account check failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
	if resp.Data.MemberID != "" {
		p.mu.Lock()
		if p.accountID == "" {
			p.accountID = resp.Data.MemberID
		}
		p.mu.Unlock()
	}
	vip := strings.Contains(strings.ToUpper(resp.Data.MemberType), "VIP")
	return AccountInfo{
		AccountID:  resp.Data.MemberID,
		Nickname:   resp.Data.Nickname,
		IsVIP:      vip,
		TotalQuota: resp.Data.TotalCap,
		UsedQuota:  resp.Data.UsedCap,
	}, nil
}
