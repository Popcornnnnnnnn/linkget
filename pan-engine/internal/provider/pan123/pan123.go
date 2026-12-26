// Package pan123 implements a clean-room MIT 123Pan share and transfer provider.
package pan123

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"path"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"linkget-pan/internal/engine"
	"linkget-pan/internal/staging"
)

const (
	ProviderName     = "123pan"
	DefaultBaseURL   = "https://yun.123pan.com" // www.123pan.com answers API paths with its home page
	DefaultLoginURL  = "https://login.123pan.com"
	DefaultUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
	maxJSONResponse  = 8 << 20
	maxSearchNodes   = 5000
)

var (
	ErrPasscodeInvalid        = errors.New("123pan: invalid share passcode")
	ErrShareExpired           = errors.New("123pan: share link expired or cancelled")
	ErrSharerTrafficExhausted = errors.New("123pan: sharer free traffic exhausted; staging transfer required")
	ErrAuthRequired           = errors.New("123pan: authentication required")
	ErrRateLimited            = errors.New("123pan: rate limited")
	ErrStagingNotConfigured   = errors.New("123pan: staging store and account_id required for staging fallback")
)

// Config configures a 123Pan Provider instance.
type Config struct {
	BaseURL       string
	LoginURL      string
	HTTPClient    *http.Client
	AccessToken   string
	AccountID     string
	StagingStore  *staging.Store
	StagingPrefix string
	UserAgent     string
}

// ShareSession holds validated 123Pan share access metadata.
type ShareSession struct {
	ShareKey  string `json:"share_key"`
	Passcode  string `json:"-"`
	ShareName string `json:"share_name,omitempty"`
	Expired   bool   `json:"expired"`
	Verified  bool   `json:"verified"`
}

// ShareItem describes a 123Pan file or folder.
type ShareItem struct {
	FileID       int64  `json:"file_id"`
	ParentFileID int64  `json:"parent_file_id"`
	Name         string `json:"name"`
	Path         string `json:"path"`
	Size         int64  `json:"size"`
	IsDir        bool   `json:"is_dir"`
	MD5          string `json:"md5,omitempty"`
	Etag         string `json:"etag,omitempty"`
	S3KeyFlag    string `json:"s3_key_flag,omitempty"`
	ModifiedAt   string `json:"modified_at,omitempty"`
}

// DownloadSpec describes a resolved 123Pan HTTP download target and MD5 metadata.
type DownloadSpec struct {
	URL               string                  `json:"url"`
	Headers           map[string]string       `json:"headers,omitempty"`
	Filename          string                  `json:"filename"`
	Size              int64                   `json:"size"`
	ChecksumType      string                  `json:"checksum_type,omitempty"`
	Checksum          string                  `json:"checksum,omitempty"`
	UsedStaging       bool                    `json:"used_staging"`
	UsedSharerTraffic bool                    `json:"used_sharer_traffic"`
	Receipt           *staging.StagingReceipt `json:"receipt,omitempty"`
}

// StageResult holds a temporary staged 123Pan copy and its immutable ownership receipt.
type StageResult struct {
	RemoteID   string                 `json:"remote_id"`
	RemotePath string                 `json:"remote_path"`
	Receipt    staging.StagingReceipt `json:"receipt"`
	Note       string                 `json:"note"`
}

// codeNotSignedIn is the body code 123Pan uses next to 401 for a missing or rejected token.
const codeNotSignedIn = 20101

func isAuthCode(code int) bool { return code == 401 || code == codeNotSignedIn }

// QRStatus represents 123Pan QR login poll status.
type QRStatus string

const (
	QRStatusWaiting   QRStatus = "waiting"
	QRStatusScanned   QRStatus = "scanned"
	QRStatusConfirmed QRStatus = "confirmed"
	QRStatusExpired   QRStatus = "expired"
	QRStatusFailed    QRStatus = "failed"
)

// QRSession holds a pending 123Pan QR login session.
type QRSession struct {
	UUID      string    `json:"uuid"`
	QRURL     string    `json:"qr_url"`
	CreatedAt time.Time `json:"created_at"`
}

// QRPollResult holds one 123Pan QR poll result.
type QRPollResult struct {
	Status      QRStatus `json:"status"`
	AccessToken string   `json:"-"`
	Message     string   `json:"message,omitempty"`
}

// AccountInfo describes authenticated 123Pan user state.
type AccountInfo struct {
	AccountID  string `json:"account_id"`
	Nickname   string `json:"nickname"`
	IsVIP      bool   `json:"is_vip"`
	TotalQuota int64  `json:"total_quota"`
	UsedQuota  int64  `json:"used_quota"`
}

var (
	pan123BearerRe   = regexp.MustCompile(`(?i)\bBearer\s+[^\s;&"']+`)
	pan123SecretKVRe = regexp.MustCompile(`(?i)\b(authorization|access_token|token|auth_key|sign|SharePwd|pwd)\s*[:=]\s*([^\s;&"']+)`)
	pan123URLRe      = regexp.MustCompile(`(?i)https?://[^\s"'<>]+`)
)

// RedactSecrets masks bearer tokens, auth keys, passcodes, and signed URL parameters.
func RedactSecrets(s string) string {
	if s == "" {
		return ""
	}
	redacted := pan123URLRe.ReplaceAllStringFunc(s, redactURL)
	redacted = pan123BearerRe.ReplaceAllString(redacted, "Bearer REDACTED")
	return pan123SecretKVRe.ReplaceAllString(redacted, "$1=REDACTED")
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
				strings.Contains(lk, "auth") ||
				strings.Contains(lk, "sign") ||
				strings.Contains(lk, "key") ||
				strings.Contains(lk, "pwd") ||
				strings.Contains(lk, "secret") {
				q.Set(k, "REDACTED")
			}
		}
		u.RawQuery = q.Encode()
	}
	return u.String()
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

// Provider implements 123Pan share listing, sharer-traffic-first downloads, staging fallback, and auth.
type Provider struct {
	mu            sync.RWMutex
	baseURL       string
	loginURL      string
	client        *http.Client
	accessToken   string
	accountID     string
	stagingStore  *staging.Store
	stagingPrefix string
	userAgent     string
}

// New constructs a 123Pan Provider.
func New(cfg Config) *Provider {
	base := strings.TrimRight(strings.TrimSpace(cfg.BaseURL), "/")
	if base == "" {
		base = DefaultBaseURL
	}
	loginBase := strings.TrimRight(strings.TrimSpace(cfg.LoginURL), "/")
	if loginBase == "" {
		if base == DefaultBaseURL {
			loginBase = DefaultLoginURL
		} else {
			loginBase = base
		}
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
		loginURL:      loginBase,
		client:        client,
		accessToken:   strings.TrimSpace(cfg.AccessToken),
		accountID:     strings.TrimSpace(cfg.AccountID),
		stagingStore:  cfg.StagingStore,
		stagingPrefix: prefix,
		userAgent:     ua,
	}
}

// LoginWithToken updates the active bearer access token on the Provider.
func (p *Provider) LoginWithToken(token string) error {
	trimmed := strings.TrimSpace(token)
	if trimmed == "" {
		return errors.New("123pan: access token cannot be empty")
	}
	p.mu.Lock()
	p.accessToken = trimmed
	p.mu.Unlock()
	return nil
}

func (p *Provider) currentToken() string {
	p.mu.RLock()
	defer p.mu.RUnlock()
	return p.accessToken
}

func (p *Provider) doJSON(ctx context.Context, method, fullURL string, payload any, out any) error {
	var body io.Reader
	if payload != nil {
		raw, err := json.Marshal(payload)
		if err != nil {
			return fmt.Errorf("123pan: marshal request: %w", err)
		}
		body = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, method, fullURL, body)
	if err != nil {
		return fmt.Errorf("123pan: build request: %s", RedactSecrets(err.Error()))
	}
	req.Header.Set("User-Agent", p.userAgent)
	req.Header.Set("App-Version", "3")
	req.Header.Set("Platform", "web")
	if strings.Contains(fullURL, "/api/user/qr-code/") || strings.Contains(fullURL, "/api/user/sign_in") {
		req.Header.Set("Origin", "https://user.123pan.cn")
		req.Header.Set("Referer", "https://user.123pan.cn/")
	}
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if tok := p.currentToken(); tok != "" {
		req.Header.Set("Authorization", "Bearer "+tok)
	}

	resp, err := p.client.Do(req)
	if err != nil {
		return fmt.Errorf("123pan: request failed (%s): %s", RedactSecrets(fullURL), RedactSecrets(err.Error()))
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusTooManyRequests {
		return ErrRateLimited
	}
	if resp.StatusCode == http.StatusUnauthorized {
		return ErrAuthRequired
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("123pan: HTTP %d from %s", resp.StatusCode, RedactSecrets(fullURL))
	}

	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxJSONResponse))
	if err != nil {
		return fmt.Errorf("123pan: read body: %s", RedactSecrets(err.Error()))
	}
	if err := json.Unmarshal(raw, out); err != nil {
		return fmt.Errorf("123pan: decode json from %s: %w", RedactSecrets(fullURL), err)
	}
	return nil
}

// GetShareInfo validates a 123Pan share key & optional passcode and detects expired shares.
func (p *Provider) GetShareInfo(ctx context.Context, shareKey, passcode string) (ShareSession, error) {
	key := strings.TrimSpace(shareKey)
	if key == "" {
		return ShareSession{}, errors.New("123pan: share_key is required")
	}

	q := url.Values{}
	q.Set("shareKey", key)
	q.Set("SharePwd", strings.TrimSpace(passcode))
	q.Set("ParentFileId", "0")
	q.Set("limit", "1")
	q.Set("Page", "1")
	endpoint := fmt.Sprintf("%s/b/api/share/get?%s", p.baseURL, q.Encode())

	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			ShareName string `json:"ShareName"`
			Expired   bool   `json:"Expired"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
		return ShareSession{}, err
	}

	switch resp.Code {
	case 0:
		if resp.Data.Expired {
			return ShareSession{}, ErrShareExpired
		}
		return ShareSession{
			ShareKey:  key,
			Passcode:  strings.TrimSpace(passcode),
			ShareName: resp.Data.ShareName,
			Expired:   false,
			Verified:  true,
		}, nil
	case 5103, 5113:
		return ShareSession{}, ErrShareExpired
	case 5104:
		return ShareSession{}, ErrPasscodeInvalid
	case 401, codeNotSignedIn:
		return ShareSession{}, ErrAuthRequired
	case 429:
		return ShareSession{}, ErrRateLimited
	default:
		return ShareSession{}, fmt.Errorf("123pan: share info failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
}

// ListFiles lists all files and folders in parentFileID inside a 123Pan share.
func (p *Provider) ListFiles(ctx context.Context, sess ShareSession, parentFileID int64) ([]ShareItem, error) {
	if strings.TrimSpace(sess.ShareKey) == "" {
		return nil, errors.New("123pan: share session missing share_key")
	}

	var all []ShareItem
	next := "0"
	for page := 1; page <= 100; page++ {
		q := url.Values{}
		q.Set("shareKey", sess.ShareKey)
		q.Set("SharePwd", sess.Passcode)
		q.Set("ParentFileId", strconv.FormatInt(parentFileID, 10))
		q.Set("limit", "100")
		q.Set("Page", strconv.Itoa(page))
		q.Set("next", next)

		endpoint := fmt.Sprintf("%s/b/api/share/get?%s", p.baseURL, q.Encode())
		var resp struct {
			Code    int    `json:"code"`
			Message string `json:"message"`
			Data    struct {
				Next     string `json:"Next"`
				Expired  bool   `json:"Expired"`
				InfoList []struct {
					FileID       int64  `json:"FileId"`
					ParentFileID int64  `json:"ParentFileId"`
					FileName     string `json:"FileName"`
					Type         int    `json:"Type"` // 1 = dir, 0 = file
					Size         int64  `json:"Size"`
					Etag         string `json:"Etag"`
					S3KeyFlag    string `json:"S3KeyFlag"`
					UpdateAt     string `json:"UpdateAt"`
				} `json:"InfoList"`
			} `json:"data"`
		}
		if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
			return nil, err
		}

		switch resp.Code {
		case 0:
			if resp.Data.Expired {
				return nil, ErrShareExpired
			}
		case 5103, 5113:
			return nil, ErrShareExpired
		case 5104:
			return nil, ErrPasscodeInvalid
		case 429:
			return nil, ErrRateLimited
		default:
			return nil, fmt.Errorf("123pan: list failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
		}

		for _, row := range resp.Data.InfoList {
			etag := strings.ToLower(strings.TrimSpace(row.Etag))
			all = append(all, ShareItem{
				FileID:       row.FileID,
				ParentFileID: row.ParentFileID,
				Name:         row.FileName,
				Path:         "/" + strings.TrimLeft(row.FileName, "/"),
				Size:         row.Size,
				IsDir:        row.Type == 1,
				MD5:          etag,
				Etag:         etag,
				S3KeyFlag:    row.S3KeyFlag,
				ModifiedAt:   row.UpdateAt,
			})
		}

		if resp.Data.Next == "" || resp.Data.Next == "-1" || len(resp.Data.InfoList) == 0 {
			break
		}
		next = resp.Data.Next
	}
	return all, nil
}

// SearchFiles recursively traverses subfolders under rootFileID and matches keyword case-insensitively.
func (p *Provider) SearchFiles(ctx context.Context, sess ShareSession, rootFileID int64, keyword string) ([]ShareItem, error) {
	needle := strings.ToLower(strings.TrimSpace(keyword))
	type node struct {
		id     int64
		prefix string
	}
	queue := []node{{id: rootFileID, prefix: ""}}
	visited := map[int64]bool{}
	var matches []ShareItem
	seenNodes := 0

	for len(queue) > 0 {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		cur := queue[0]
		queue = queue[1:]
		if visited[cur.id] {
			continue
		}
		visited[cur.id] = true

		entries, err := p.ListFiles(ctx, sess, cur.id)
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
			if item.IsDir && !visited[item.FileID] {
				queue = append(queue, node{id: item.FileID, prefix: fullPath})
			}
		}
	}
	return matches, nil
}

// ResolveDirectDownload obtains a direct download link using the sharer's traffic quota.
func (p *Provider) ResolveDirectDownload(ctx context.Context, sess ShareSession, item ShareItem) (DownloadSpec, error) {
	if item.IsDir {
		return DownloadSpec{}, errors.New("123pan: cannot resolve download link for a directory")
	}
	endpoint := fmt.Sprintf("%s/b/api/share/download/info", p.baseURL)
	reqBody := map[string]any{
		"ShareKey":  sess.ShareKey,
		"FileID":    item.FileID,
		"S3KeyFlag": item.S3KeyFlag,
		"Size":      item.Size,
		"Etag":      item.Etag,
	}
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			DownloadURL string `json:"DownloadURL"`
			Etag        string `json:"Etag"`
			Size        int64  `json:"Size"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
		return DownloadSpec{}, err
	}

	switch resp.Code {
	case 0:
		if strings.TrimSpace(resp.Data.DownloadURL) == "" {
			return DownloadSpec{}, ErrSharerTrafficExhausted
		}
		md5Val := strings.ToLower(strings.TrimSpace(resp.Data.Etag))
		if md5Val == "" {
			md5Val = item.MD5
		}
		size := resp.Data.Size
		if size <= 0 {
			size = item.Size
		}
		return DownloadSpec{
			URL:               resp.Data.DownloadURL,
			Headers:           map[string]string{"User-Agent": p.userAgent},
			Filename:          item.Name,
			Size:              size,
			ChecksumType:      engine.AlgoMD5,
			Checksum:          md5Val,
			UsedStaging:       false,
			UsedSharerTraffic: true,
		}, nil
	case 5110, 5111, 5112, 4031:
		return DownloadSpec{}, ErrSharerTrafficExhausted
	case 5103, 5113:
		return DownloadSpec{}, ErrShareExpired
	case 401, codeNotSignedIn:
		return DownloadSpec{}, ErrAuthRequired
	case 429:
		return DownloadSpec{}, ErrRateLimited
	default:
		return DownloadSpec{}, fmt.Errorf("123pan: direct download failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
}

// ResolveDownload tries direct download using sharer's traffic first, falling back to
// StageTransfer (using internal/staging.Store) automatically when sharer traffic is exhausted.
func (p *Provider) ResolveDownload(ctx context.Context, sess ShareSession, item ShareItem, taskID string) (DownloadSpec, error) {
	spec, err := p.ResolveDirectDownload(ctx, sess, item)
	if err == nil {
		return spec, nil
	}
	if !errors.Is(err, ErrSharerTrafficExhausted) {
		return DownloadSpec{}, err
	}

	staged, err := p.StageTransfer(ctx, sess, item, taskID)
	if err != nil {
		return DownloadSpec{}, err
	}

	downloadURL, err := p.stagedURL(ctx, staged, item)
	if err != nil {
		cctx, done := staging.CleanupContext()
		defer done()
		if cerr := p.CleanupStaged(cctx, staged.Receipt, taskID); cerr != nil {
			return DownloadSpec{}, fmt.Errorf("123pan: no download link for the temporary copy, which is still at %s: %w", staged.RemotePath, err)
		}
		return DownloadSpec{}, fmt.Errorf("123pan: no download link for the temporary copy: %w", err)
	}

	rcpt := staged.Receipt
	headers := map[string]string{"User-Agent": p.userAgent}
	if tok := p.currentToken(); tok != "" {
		headers["Authorization"] = "Bearer " + tok
	}
	return DownloadSpec{
		URL:               downloadURL,
		Headers:           headers,
		Filename:          item.Name,
		Size:              item.Size,
		ChecksumType:      engine.AlgoMD5,
		Checksum:          item.MD5,
		UsedStaging:       true,
		UsedSharerTraffic: false,
		Receipt:           &rcpt,
	}, nil
}

func (p *Provider) stagedURL(ctx context.Context, staged StageResult, item ShareItem) (string, error) {
	endpoint := fmt.Sprintf("%s/b/api/file/download_info", p.baseURL)
	reqBody := map[string]any{
		"fileId":    staged.RemoteID,
		"etag":      item.Etag,
		"s3keyFlag": item.S3KeyFlag,
		"size":      item.Size,
	}
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			DownloadURL string `json:"DownloadUrl"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
		return "", err
	}
	if resp.Code != 0 || strings.TrimSpace(resp.Data.DownloadURL) == "" {
		return "", fmt.Errorf("123pan: staged download URL resolution failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
	return resp.Data.DownloadURL, nil
}

// StageTransfer copies a shared file into /.linkget-staging/<taskID>/ and issues an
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
		return StageResult{}, errors.New("123pan: task_id is required for staging fallback")
	}

	targetDir := path.Clean(prefix + sanitizeTaskSegment(taskID))
	targetPath := path.Clean(targetDir + "/" + sanitizeRemoteFilename(item.Name))

	ctx, cancel, err := staging.CopyContext(ctx)
	if err != nil {
		return StageResult{}, err
	}
	defer cancel()
	endpoint := fmt.Sprintf("%s/b/api/file/copy", p.baseURL)
	reqBody := map[string]any{
		"shareKey":   sess.ShareKey,
		"sharePwd":   sess.Passcode,
		"fileIdList": []int64{item.FileID},
		"targetPath": targetDir,
	}
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			FileID     int64  `json:"fileId"`
			RemoteID   string `json:"remoteId"`
			RemotePath string `json:"remotePath"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
		return StageResult{}, err
	}
	if resp.Code != 0 {
		if isAuthCode(resp.Code) {
			return StageResult{}, ErrAuthRequired
		}
		if resp.Code == 5103 || resp.Code == 5113 {
			return StageResult{}, ErrShareExpired
		}
		return StageResult{}, fmt.Errorf("123pan: stage copy failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}

	// Deletion goes by this ID, so it must be the one 123Pan gave the copy.
	remoteID := strings.TrimSpace(resp.Data.RemoteID)
	if resp.Data.FileID > 0 {
		remoteID = strconv.FormatInt(resp.Data.FileID, 10)
	}
	if remoteID == "" {
		return StageResult{}, fmt.Errorf("123pan: 123Pan did not say which file is the temporary copy, so it stays in %s", targetDir)
	}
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
		SourceID:   strconv.FormatInt(item.FileID, 10),
		TaskDir:    targetDir,
	})
	if err != nil {
		return StageResult{}, fmt.Errorf("123pan: staged copy at %s kept for safety (receipt error): %w", remotePath, err)
	}
	return StageResult{
		RemoteID:   remoteID,
		RemotePath: remotePath,
		Receipt:    receipt,
		Note:       fmt.Sprintf("Staged 123Pan fallback copy at %s (receipt=%s).", remotePath, receipt.ReceiptID),
	}, nil
}

// CleanupStaged deletes a staged 123Pan copy ONLY after cryptographic receipt verification.
func (p *Provider) CleanupStaged(ctx context.Context, receipt staging.StagingReceipt, taskID string) error {
	p.mu.RLock()
	store := p.stagingStore
	accountID := p.accountID
	p.mu.RUnlock()

	if store == nil || accountID == "" {
		return staging.ErrUnverifiedOwner
	}

	deleter := staging.RemoteDeleterFunc(func(ctx context.Context, provider, acctID, remoteID, remotePath string) error {
		endpoint := fmt.Sprintf("%s/b/api/file/trash", p.baseURL)
		reqBody := map[string]any{
			"driveId":    0,
			"fileTrashInfoList": []map[string]string{{"fileId": remoteID}},
			"operation":  true,
		}
		var resp struct {
			Code    int    `json:"code"`
			Message string `json:"message"`
		}
		if err := p.doJSON(ctx, http.MethodPost, endpoint, reqBody, &resp); err != nil {
			return err
		}
		if resp.Code != 0 {
			return fmt.Errorf("123pan: remote delete failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
		}
		return nil
	})
	return store.SafeDelete(ctx, receipt, accountID, taskID, deleter)
}

// RequestQR initiates a 123Pan QR login session via login.123pan.com/api/user/qr-code/generate,
// falling back to the legacy /b/api/user/qrcode/create path on custom mock base URLs.
func (p *Provider) RequestQR(ctx context.Context) (QRSession, error) {
	genEndpoint := fmt.Sprintf("%s/api/user/qr-code/generate", p.loginURL)
	var genResp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			UniID string `json:"uniID"`
			URL   string `json:"url"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, genEndpoint, nil, &genResp); err == nil {
		uniID := strings.TrimSpace(genResp.Data.UniID)
		if genResp.Code != 0 || uniID == "" {
			return QRSession{}, fmt.Errorf("123pan: request QR failed (code=%d): %s", genResp.Code, RedactSecrets(genResp.Message))
		}
		qrBase := strings.TrimSpace(genResp.Data.URL)
		if qrBase == "" {
			qrBase = "https://yun.123pan.cn/wx-app-login.html"
		}
		qrURL := qrBase
		if !strings.Contains(qrURL, "uniID=") {
			sep := "?"
			if strings.Contains(qrURL, "?") {
				sep = "&"
			}
			qrURL = fmt.Sprintf("%s%suniID=%s", qrURL, sep, url.QueryEscape(uniID))
		}
		return QRSession{
			UUID:      uniID,
			QRURL:     qrURL,
			CreatedAt: time.Now().UTC(),
		}, nil
	} else if p.baseURL == DefaultBaseURL || !strings.Contains(err.Error(), "HTTP 404") {
		return QRSession{}, err
	}

	// Legacy fallback for offline mock servers implementing /b/api/user/qrcode/create.
	endpoint := fmt.Sprintf("%s/b/api/user/qrcode/create", p.baseURL)
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			UUID  string `json:"uuid"`
			QRURL string `json:"qrUrl"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, map[string]any{}, &resp); err != nil {
		return QRSession{}, err
	}
	if resp.Code != 0 || strings.TrimSpace(resp.Data.UUID) == "" {
		return QRSession{}, fmt.Errorf("123pan: request QR failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
	return QRSession{
		UUID:      resp.Data.UUID,
		QRURL:     resp.Data.QRURL,
		CreatedAt: time.Now().UTC(),
	}, nil
}

func (p *Provider) exchangeQRWeChatCode(ctx context.Context, uniID string) (string, bool, error) {
	wxEndpoint := fmt.Sprintf("%s/api/user/qr-code/wx_code", p.loginURL)
	var wxResp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			WxCode string `json:"wxCode"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, wxEndpoint, map[string]any{"uniID": uniID}, &wxResp); err != nil {
		return "", false, err
	}
	if wxResp.Code != 0 {
		return "", false, fmt.Errorf("123pan: qr wx_code failed (code=%d): %s", wxResp.Code, RedactSecrets(wxResp.Message))
	}
	wxCode := strings.TrimSpace(wxResp.Data.WxCode)
	if wxCode == "" {
		return "", false, nil
	}

	signInEndpoint := fmt.Sprintf("%s/api/user/sign_in", p.loginURL)
	var signInResp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			Token string `json:"token"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodPost, signInEndpoint, map[string]any{
		"type":        4,
		"wechat_code": wxCode,
		"remember":    true,
	}, &signInResp); err != nil {
		return "", false, err
	}
	tok := strings.TrimSpace(signInResp.Data.Token)
	if signInResp.Code != 0 || tok == "" {
		return "", false, fmt.Errorf("123pan: QR sign_in failed (code=%d): %s", signInResp.Code, RedactSecrets(signInResp.Message))
	}
	return tok, true, nil
}

// PollQR checks the state of a 123Pan QR login session via login.123pan.com/api/user/qr-code/result,
// falling back to /b/api/user/qrcode/check on custom mock base URLs.
func (p *Provider) PollQR(ctx context.Context, sess QRSession) (QRPollResult, error) {
	uniID := strings.TrimSpace(sess.UUID)
	if uniID == "" {
		return QRPollResult{Status: QRStatusFailed}, errors.New("123pan: QR session missing uuid")
	}

	resEndpoint := fmt.Sprintf("%s/api/user/qr-code/result?uniID=%s", p.loginURL, url.QueryEscape(uniID))
	var resResp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			LoginStatus int `json:"loginStatus"` // 0=waiting, 1=scanned, 2=confirmed, 3=expired, 4=no_session
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, resEndpoint, nil, &resResp); err == nil {
		if resResp.Code != 0 {
			return QRPollResult{Status: QRStatusFailed, Message: RedactSecrets(resResp.Message)}, nil
		}
		switch resResp.Data.LoginStatus {
		case 0:
			return QRPollResult{Status: QRStatusWaiting, Message: "waiting for scan"}, nil
		case 1:
			tok, ok, exErr := p.exchangeQRWeChatCode(ctx, uniID)
			if exErr != nil {
				return QRPollResult{Status: QRStatusFailed, Message: RedactSecrets(exErr.Error())}, exErr
			}
			if ok {
				p.mu.Lock()
				p.accessToken = tok
				p.mu.Unlock()
				return QRPollResult{Status: QRStatusConfirmed, AccessToken: tok, Message: "confirmed"}, nil
			}
			return QRPollResult{Status: QRStatusScanned, Message: "scanned"}, nil
		case 2:
			tok, ok, exErr := p.exchangeQRWeChatCode(ctx, uniID)
			if exErr != nil {
				return QRPollResult{Status: QRStatusFailed, Message: RedactSecrets(exErr.Error())}, exErr
			}
			if !ok {
				return QRPollResult{Status: QRStatusScanned, Message: "awaiting token exchange"}, nil
			}
			p.mu.Lock()
			p.accessToken = tok
			p.mu.Unlock()
			return QRPollResult{Status: QRStatusConfirmed, AccessToken: tok, Message: "confirmed"}, nil
		case 3, 4:
			return QRPollResult{Status: QRStatusExpired, Message: "qr expired"}, nil
		default:
			return QRPollResult{Status: QRStatusFailed, Message: fmt.Sprintf("loginStatus=%d", resResp.Data.LoginStatus)}, nil
		}
	} else if p.baseURL == DefaultBaseURL || !strings.Contains(err.Error(), "HTTP 404") {
		return QRPollResult{Status: QRStatusFailed}, err
	}

	// Legacy fallback for offline mock servers implementing /b/api/user/qrcode/check.
	endpoint := fmt.Sprintf("%s/b/api/user/qrcode/check?uuid=%s", p.baseURL, url.QueryEscape(uniID))
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			State       int    `json:"state"` // 0=waiting, 1=scanned, 2=confirmed, 3=expired
			AccessToken string `json:"token"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
		return QRPollResult{Status: QRStatusFailed}, err
	}
	if resp.Code != 0 {
		return QRPollResult{Status: QRStatusFailed, Message: RedactSecrets(resp.Message)}, nil
	}

	switch resp.Data.State {
	case 0:
		return QRPollResult{Status: QRStatusWaiting, Message: "waiting for scan"}, nil
	case 1:
		return QRPollResult{Status: QRStatusScanned, Message: "scanned"}, nil
	case 2:
		tok := strings.TrimSpace(resp.Data.AccessToken)
		if tok != "" {
			p.mu.Lock()
			p.accessToken = tok
			p.mu.Unlock()
		}
		return QRPollResult{Status: QRStatusConfirmed, AccessToken: tok, Message: "confirmed"}, nil
	case 3:
		return QRPollResult{Status: QRStatusExpired, Message: "qr expired"}, nil
	default:
		return QRPollResult{Status: QRStatusFailed, Message: fmt.Sprintf("state=%d", resp.Data.State)}, nil
	}
}

// CheckAccount verifies current token authentication and returns quota/VIP info.
func (p *Provider) CheckAccount(ctx context.Context) (AccountInfo, error) {
	endpoint := fmt.Sprintf("%s/b/api/user/info", p.baseURL)
	var resp struct {
		Code    int    `json:"code"`
		Message string `json:"message"`
		Data    struct {
			UID        int64  `json:"UID"`
			Nickname   string `json:"Nickname"`
			Vip        bool   `json:"Vip"`
			SpacePerm  int64  `json:"SpacePermanent"`
			SpaceUsed  int64  `json:"SpaceUsed"`
		} `json:"data"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, &resp); err != nil {
		return AccountInfo{}, err
	}
	if isAuthCode(resp.Code) {
		return AccountInfo{}, ErrAuthRequired
	}
	if resp.Code != 0 {
		return AccountInfo{}, fmt.Errorf("123pan: account check failed (code=%d): %s", resp.Code, RedactSecrets(resp.Message))
	}
	acctID := strconv.FormatInt(resp.Data.UID, 10)
	if resp.Data.UID > 0 {
		p.mu.Lock()
		if p.accountID == "" {
			p.accountID = acctID
		}
		p.mu.Unlock()
	}
	return AccountInfo{
		AccountID:  acctID,
		Nickname:   resp.Data.Nickname,
		IsVIP:      resp.Data.Vip,
		TotalQuota: resp.Data.SpacePerm,
		UsedQuota:  resp.Data.SpaceUsed,
	}, nil
}
