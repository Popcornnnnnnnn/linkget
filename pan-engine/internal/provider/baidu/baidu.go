// Package baidu implements a clean-room MIT Baidu Netdisk share and transfer provider.
package baidu

import (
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
	ProviderName       = "baidu"
	DefaultBaseURL     = "https://pan.baidu.com"
	DefaultPassportURL = "https://passport.baidu.com"
	DefaultUserAgent   = "netdisk;linkget-pan/1.0"
	maxJSONResponse    = 8 << 20
	maxSearchNodes     = 5000
)

var (
	ErrPasscodeInvalid           = errors.New("baidu: invalid share passcode")
	ErrShareExpired              = errors.New("baidu: share link expired or removed")
	ErrAuthRequired              = errors.New("baidu: authentication required")
	ErrRateLimited               = errors.New("baidu: rate limited")
	ErrDirectDownloadUnavailable = errors.New("baidu: direct download unavailable; staging transfer required")
	ErrStagingNotConfigured      = errors.New("baidu: staging store and account_id required for temporary cloud staging")
)

// CaptchaError is returned when Baidu requires a human captcha challenge.
type CaptchaError struct {
	CaptchaID string
	ImageURL  string
	Message   string
}

func (e *CaptchaError) Error() string {
	msg := strings.TrimSpace(e.Message)
	if msg == "" {
		msg = "captcha challenge required"
	}
	return fmt.Sprintf("baidu: %s (captcha_id=%s, image=%s)", msg, e.CaptchaID, RedactSecrets(e.ImageURL))
}

// IsCaptchaRequired reports whether err is or wraps a *CaptchaError.
func IsCaptchaRequired(err error) (*CaptchaError, bool) {
	var ce *CaptchaError
	if errors.As(err, &ce) {
		return ce, true
	}
	return nil, false
}

// Config configures a Baidu Netdisk Provider instance.
type Config struct {
	BaseURL       string
	PassportURL   string
	HTTPClient    *http.Client
	Cookie        string
	BDUSS         string
	SToken        string
	AccountID     string
	StagingStore  *staging.Store
	StagingPrefix string
	UserAgent     string
}

// ShareSession holds verified share access credentials (never serialized raw in logs).
type ShareSession struct {
	ShortURL string `json:"short_url"`
	ShareID  int64  `json:"share_id"`
	UK       int64  `json:"uk"`
	Randsk   string `json:"-"`
	SeKey    string `json:"-"`
	Verified bool   `json:"verified"`
}

// ShareItem describes a file or folder inside a Baidu share.
type ShareItem struct {
	FSID       int64  `json:"fs_id"`
	Path       string `json:"path"`
	Name       string `json:"name"`
	Size       int64  `json:"size"`
	IsDir      bool   `json:"is_dir"`
	MD5        string `json:"md5,omitempty"`
	ModifiedAt int64  `json:"modified_at,omitempty"`
}

// DownloadSpec describes a resolved HTTP download target and verification metadata.
type DownloadSpec struct {
	URL          string                  `json:"url"`
	Headers      map[string]string       `json:"headers,omitempty"`
	Filename     string                  `json:"filename"`
	Size         int64                   `json:"size"`
	ChecksumType string                  `json:"checksum_type,omitempty"`
	Checksum     string                  `json:"checksum,omitempty"`
	UsedStaging  bool                    `json:"used_staging"`
	Receipt      *staging.StagingReceipt `json:"receipt,omitempty"`
}

// StageResult holds the newly created temporary cloud staging copy and immutable ownership receipt.
type StageResult struct {
	RemoteID   string                 `json:"remote_id"`
	RemotePath string                 `json:"remote_path"`
	Receipt    staging.StagingReceipt `json:"receipt"`
	Note       string                 `json:"note"`
}

// QRStatus represents a QR login poll state.
type QRStatus string

const (
	QRStatusWaiting   QRStatus = "waiting"
	QRStatusScanned   QRStatus = "scanned"
	QRStatusConfirmed QRStatus = "confirmed"
	QRStatusExpired   QRStatus = "expired"
	QRStatusFailed    QRStatus = "failed"
)

// QRSession holds a pending QR login session.
type QRSession struct {
	Sign      string    `json:"sign"`
	ImageURL  string    `json:"image_url"`
	PollURL   string    `json:"poll_url,omitempty"`
	CreatedAt time.Time `json:"created_at"`
}

// QRPollResult holds the status of one QR login poll.
type QRPollResult struct {
	Status  QRStatus `json:"status"`
	BDUSS   string   `json:"-"`
	Cookie  string   `json:"-"`
	Message string   `json:"message,omitempty"`
}

// AccountInfo describes authenticated Baidu account membership and quota.
type AccountInfo struct {
	AccountID  string `json:"account_id"`
	Username   string `json:"username"`
	VIPType    int    `json:"vip_type"`
	IsVIP      bool   `json:"is_vip"`
	IsSVIP     bool   `json:"is_svip"`
	TotalQuota int64  `json:"total_quota"`
	UsedQuota  int64  `json:"used_quota"`
}

var (
	sensitiveKVRe = regexp.MustCompile(`(?i)\b(BDUSS|STOKEN|BDCLND|randsk|sekey|access_token|cookie|sign|token|pwd|password)\s*=\s*([^;\s&"']+)`)
	urlInTextRe   = regexp.MustCompile(`(?i)https?://[^\s"'<>]+`)
)

// RedactSecrets masks BDUSS, cookies, and sensitive query parameters in strings/URLs.
func RedactSecrets(s string) string {
	if s == "" {
		return ""
	}
	redacted := urlInTextRe.ReplaceAllStringFunc(s, redactURL)
	return sensitiveKVRe.ReplaceAllString(redacted, "$1=REDACTED")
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
				strings.Contains(lk, "bduss") ||
				strings.Contains(lk, "randsk") ||
				strings.Contains(lk, "sekey") ||
				strings.Contains(lk, "sign") ||
				strings.Contains(lk, "pwd") ||
				strings.Contains(lk, "auth") ||
				strings.Contains(lk, "key") ||
				strings.Contains(lk, "cookie") {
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

// Provider implements Baidu Netdisk share inspection, direct/staged download resolution, and QR login.
type Provider struct {
	mu            sync.RWMutex
	baseURL       string
	passportURL   string
	client        *http.Client
	cookie        string
	bduss         string
	stoken        string
	accountID     string
	stagingStore  *staging.Store
	stagingPrefix string
	userAgent     string
}

// New constructs a Baidu Netdisk Provider with defaults suitable for production or httptest injection.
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
		bduss:         strings.TrimSpace(cfg.BDUSS),
		stoken:        strings.TrimSpace(cfg.SToken),
		accountID:     strings.TrimSpace(cfg.AccountID),
		stagingStore:  cfg.StagingStore,
		stagingPrefix: prefix,
		userAgent:     ua,
	}
}

func (p *Provider) cookieHeader(extraRandsk string) string {
	p.mu.RLock()
	cookie := p.cookie
	bduss := p.bduss
	stoken := p.stoken
	p.mu.RUnlock()

	var parts []string
	if cookie != "" {
		parts = append(parts, cookie)
	}
	if bduss != "" && !strings.Contains(cookie, "BDUSS=") {
		parts = append(parts, "BDUSS="+bduss)
	}
	if stoken != "" && !strings.Contains(cookie, "STOKEN=") {
		parts = append(parts, "STOKEN="+stoken)
	}
	if extraRandsk != "" {
		parts = append(parts, "BDCLND="+url.QueryEscape(extraRandsk))
	}
	return strings.Join(parts, "; ")
}

func (p *Provider) doJSON(ctx context.Context, method, fullURL string, form url.Values, extraRandsk string, out any) error {
	var body io.Reader
	if form != nil {
		body = strings.NewReader(form.Encode())
	}
	req, err := http.NewRequestWithContext(ctx, method, fullURL, body)
	if err != nil {
		return fmt.Errorf("baidu: build request: %s", RedactSecrets(err.Error()))
	}
	req.Header.Set("User-Agent", p.userAgent)
	req.Header.Set("Referer", p.baseURL+"/")
	if form != nil {
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	}
	if ch := p.cookieHeader(extraRandsk); ch != "" {
		req.Header.Set("Cookie", ch)
	}

	resp, err := p.client.Do(req)
	if err != nil {
		return fmt.Errorf("baidu: request failed (%s): %s", RedactSecrets(fullURL), RedactSecrets(err.Error()))
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusTooManyRequests {
		return ErrRateLimited
	}
	if resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden {
		return ErrAuthRequired
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("baidu: HTTP %d from %s", resp.StatusCode, RedactSecrets(fullURL))
	}

	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxJSONResponse))
	if err != nil {
		return fmt.Errorf("baidu: read body: %s", RedactSecrets(err.Error()))
	}
	if err := json.Unmarshal(raw, out); err != nil {
		return fmt.Errorf("baidu: decode json from %s: %w", RedactSecrets(fullURL), err)
	}
	return nil
}

// VerifyPasscode exchanges a share short code and optional passcode for a verified ShareSession.
func (p *Provider) VerifyPasscode(ctx context.Context, shortURL, passcode string) (ShareSession, error) {
	surl := strings.TrimSpace(shortURL)
	if surl == "" {
		return ShareSession{}, errors.New("baidu: short_url is required")
	}

	endpoint := fmt.Sprintf("%s/share/verify?surl=%s&t=%d", p.baseURL, url.QueryEscape(surl), time.Now().UnixMilli())
	form := url.Values{}
	form.Set("pwd", strings.TrimSpace(passcode))
	form.Set("vcode", "")
	form.Set("vcode_str", "")

	var resp struct {
		Errno     int    `json:"errno"`
		ErrMsg    string `json:"err_msg"`
		Randsk    string `json:"randsk"`
		ShareID   int64  `json:"share_id"`
		UK        int64  `json:"uk"`
		CaptchaID string `json:"vcode_str"`
		ImageURL  string `json:"img"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, form, "", &resp); err != nil {
		return ShareSession{}, err
	}

	switch resp.Errno {
	case 0:
		return ShareSession{
			ShortURL: surl,
			ShareID:  resp.ShareID,
			UK:       resp.UK,
			Randsk:   resp.Randsk,
			SeKey:    resp.Randsk,
			Verified: true,
		}, nil
	case -9, -12:
		return ShareSession{}, ErrPasscodeInvalid
	case -7, -8, 105, -130:
		return ShareSession{}, ErrShareExpired
	case -62, -20:
		return ShareSession{}, &CaptchaError{
			CaptchaID: resp.CaptchaID,
			ImageURL:  resp.ImageURL,
			Message:   resp.ErrMsg,
		}
	case 31034:
		return ShareSession{}, ErrRateLimited
	default:
		return ShareSession{}, fmt.Errorf("baidu: verify failed (errno=%d): %s", resp.Errno, RedactSecrets(resp.ErrMsg))
	}
}

// ListFiles lists files and folders in a Baidu share directory with pagination.
func (p *Provider) ListFiles(ctx context.Context, sess ShareSession, dirPath string) ([]ShareItem, error) {
	if strings.TrimSpace(sess.ShortURL) == "" {
		return nil, errors.New("baidu: share session missing short_url")
	}
	rootMode := strings.TrimSpace(dirPath) == "" || dirPath == "/"
	var items []ShareItem

	for page := 1; page <= 100; page++ {
		q := url.Values{}
		q.Set("shorturl", sess.ShortURL)
		q.Set("page", strconv.Itoa(page))
		q.Set("num", "100")
		if rootMode {
			q.Set("root", "1")
		} else {
			q.Set("dir", dirPath)
		}
		if sess.ShareID > 0 {
			q.Set("shareid", strconv.FormatInt(sess.ShareID, 10))
		}
		if sess.UK > 0 {
			q.Set("uk", strconv.FormatInt(sess.UK, 10))
		}

		endpoint := fmt.Sprintf("%s/share/list?%s", p.baseURL, q.Encode())
		var resp struct {
			Errno   int    `json:"errno"`
			ErrMsg  string `json:"err_msg"`
			HasMore int    `json:"has_more"`
			List    []struct {
				FSID           int64  `json:"fs_id"`
				Path           string `json:"path"`
				ServerFilename string `json:"server_filename"`
				Size           int64  `json:"size"`
				IsDir          int    `json:"isdir"`
				MD5            string `json:"md5"`
				ServerMtime    int64  `json:"server_mtime"`
			} `json:"list"`
		}
		if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, sess.Randsk, &resp); err != nil {
			return nil, err
		}
		switch resp.Errno {
		case 0:
		case -7, -8, 105:
			return nil, ErrShareExpired
		case -9, -12:
			return nil, ErrPasscodeInvalid
		case 31034:
			return nil, ErrRateLimited
		default:
			return nil, fmt.Errorf("baidu: list failed (errno=%d): %s", resp.Errno, RedactSecrets(resp.ErrMsg))
		}

		for _, row := range resp.List {
			name := row.ServerFilename
			if name == "" {
				name = path.Base(row.Path)
			}
			items = append(items, ShareItem{
				FSID:       row.FSID,
				Path:       row.Path,
				Name:       name,
				Size:       row.Size,
				IsDir:      row.IsDir != 0,
				MD5:        strings.ToLower(strings.TrimSpace(row.MD5)),
				ModifiedAt: row.ServerMtime,
			})
		}

		if resp.HasMore == 0 || len(resp.List) == 0 {
			break
		}
	}
	return items, nil
}

// SearchFiles recursively traverses directories under rootDir and returns matching ShareItems.
func (p *Provider) SearchFiles(ctx context.Context, sess ShareSession, rootDir, keyword string) ([]ShareItem, error) {
	needle := strings.ToLower(strings.TrimSpace(keyword))
	queue := []string{rootDir}
	visited := map[string]bool{}
	var matches []ShareItem
	seenNodes := 0

	for len(queue) > 0 {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		cur := queue[0]
		queue = queue[1:]
		norm := cur
		if norm == "" {
			norm = "/"
		}
		if visited[norm] {
			continue
		}
		visited[norm] = true

		entries, err := p.ListFiles(ctx, sess, cur)
		if err != nil {
			return nil, err
		}
		for _, item := range entries {
			seenNodes++
			if seenNodes > maxSearchNodes {
				return matches, nil
			}
			if needle == "" || strings.Contains(strings.ToLower(item.Name), needle) || strings.Contains(strings.ToLower(item.Path), needle) {
				matches = append(matches, item)
			}
			if item.IsDir && item.Path != "" && !visited[item.Path] {
				queue = append(queue, item.Path)
			}
		}
	}
	return matches, nil
}

// ResolveDirectDownload resolves an SVIP direct share download link without occupying cloud storage.
func (p *Provider) ResolveDirectDownload(ctx context.Context, sess ShareSession, item ShareItem, isSVIP bool) (DownloadSpec, error) {
	if item.IsDir {
		return DownloadSpec{}, errors.New("baidu: cannot resolve download link for a directory")
	}
	if !isSVIP {
		return DownloadSpec{}, ErrDirectDownloadUnavailable
	}

	endpoint := fmt.Sprintf("%s/api/sharedownload?shareid=%d&uk=%d", p.baseURL, sess.ShareID, sess.UK)
	form := url.Values{}
	form.Set("fid_list", fmt.Sprintf("[%d]", item.FSID))
	form.Set("primaryid", strconv.FormatInt(sess.ShareID, 10))
	form.Set("uk", strconv.FormatInt(sess.UK, 10))
	if sess.SeKey != "" {
		extra, _ := json.Marshal(map[string]string{"sekey": sess.SeKey})
		form.Set("extra", string(extra))
	}

	var resp struct {
		Errno     int    `json:"errno"`
		ErrMsg    string `json:"err_msg"`
		CaptchaID string `json:"vcode_str"`
		ImageURL  string `json:"img"`
		List      []struct {
			FSID  int64  `json:"fs_id"`
			DLink string `json:"dlink"`
			MD5   string `json:"md5"`
			Size  int64  `json:"size"`
		} `json:"list"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, form, sess.Randsk, &resp); err != nil {
		return DownloadSpec{}, err
	}

	switch resp.Errno {
	case 0:
		if len(resp.List) == 0 || strings.TrimSpace(resp.List[0].DLink) == "" {
			return DownloadSpec{}, ErrDirectDownloadUnavailable
		}
		md5Val := strings.ToLower(strings.TrimSpace(resp.List[0].MD5))
		if md5Val == "" {
			md5Val = item.MD5
		}
		size := resp.List[0].Size
		if size <= 0 {
			size = item.Size
		}
		headers := map[string]string{"User-Agent": p.userAgent}
		if ch := p.cookieHeader(sess.Randsk); ch != "" {
			headers["Cookie"] = ch
		}
		return DownloadSpec{
			URL:          resp.List[0].DLink,
			Headers:      headers,
			Filename:     item.Name,
			Size:         size,
			ChecksumType: engine.AlgoMD5,
			Checksum:     md5Val,
			UsedStaging:  false,
		}, nil
	case -20, -62:
		return DownloadSpec{}, &CaptchaError{
			CaptchaID: resp.CaptchaID,
			ImageURL:  resp.ImageURL,
			Message:   resp.ErrMsg,
		}
	case -1, 118, 31066:
		return DownloadSpec{}, ErrDirectDownloadUnavailable
	case -7, -8, 105:
		return DownloadSpec{}, ErrShareExpired
	case 31034:
		return DownloadSpec{}, ErrRateLimited
	default:
		return DownloadSpec{}, fmt.Errorf("baidu: direct download failed (errno=%d): %s", resp.Errno, RedactSecrets(resp.ErrMsg))
	}
}

// StageTransfer copies a shared item into an isolated /.linkget-staging/<taskID>/ directory
// and mints a cryptographically signed staging.StagingReceipt before returning.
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
		return StageResult{}, errors.New("baidu: task_id is required for staging transfer")
	}

	targetDir := path.Clean(prefix + sanitizeTaskSegment(taskID))
	targetPath := path.Clean(targetDir + "/" + sanitizeRemoteFilename(item.Name))

	endpoint := fmt.Sprintf("%s/share/transfer?shareid=%d&from=%d", p.baseURL, sess.ShareID, sess.UK)
	form := url.Values{}
	form.Set("fsidlist", fmt.Sprintf("[%d]", item.FSID))
	form.Set("path", targetDir)

	var resp struct {
		Errno  int    `json:"errno"`
		ErrMsg string `json:"err_msg"`
		Extra  struct {
			List []struct {
				From     string `json:"from"`
				To       string `json:"to"`
				ToFSID   int64  `json:"to_fs_id"`
				RemoteID string `json:"remote_id"`
			} `json:"list"`
		} `json:"extra"`
	}
	if err := p.doJSON(ctx, http.MethodPost, endpoint, form, sess.Randsk, &resp); err != nil {
		return StageResult{}, err
	}

	switch resp.Errno {
	case 0:
	case -6:
		return StageResult{}, ErrAuthRequired
	case -7, -8, 105:
		return StageResult{}, ErrShareExpired
	case 31034:
		return StageResult{}, ErrRateLimited
	default:
		return StageResult{}, fmt.Errorf("baidu: stage transfer failed (errno=%d): %s", resp.Errno, RedactSecrets(resp.ErrMsg))
	}

	remoteID := strconv.FormatInt(item.FSID, 10)
	remotePath := targetPath
	if len(resp.Extra.List) > 0 {
		entry := resp.Extra.List[0]
		if entry.ToFSID > 0 {
			remoteID = strconv.FormatInt(entry.ToFSID, 10)
		} else if entry.RemoteID != "" {
			remoteID = entry.RemoteID
		}
		if entry.To != "" {
			remotePath = path.Clean("/" + entry.To)
		}
	}

	receipt, err := store.Issue(staging.IssueRequest{
		Provider:   ProviderName,
		AccountID:  accountID,
		TaskID:     taskID,
		RemoteID:   remoteID,
		RemotePath: remotePath,
	})
	if err != nil {
		return StageResult{}, fmt.Errorf("baidu: remote file staged at %s but receipt issuance failed (kept for safety): %w", remotePath, err)
	}

	return StageResult{
		RemoteID:   remoteID,
		RemotePath: remotePath,
		Receipt:    receipt,
		Note:       fmt.Sprintf("Staged temporary copy at %s (receipt=%s); cleanup requires cryptographic ownership verification.", remotePath, receipt.ReceiptID),
	}, nil
}

// DownloadStaged resolves the dlink for a previously staged cloud copy.
func (p *Provider) DownloadStaged(ctx context.Context, staged StageResult, item ShareItem) (DownloadSpec, error) {
	endpoint := fmt.Sprintf("%s/rest/2.0/xpan/multimedia?method=filemetas&dlink=1&fsids=[%s]", p.baseURL, url.QueryEscape(staged.RemoteID))
	var resp struct {
		Errno  int    `json:"errno"`
		ErrMsg string `json:"errmsg"`
		List   []struct {
			FSID  int64  `json:"fs_id"`
			DLink string `json:"dlink"`
			MD5   string `json:"md5"`
			Size  int64  `json:"size"`
		} `json:"list"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, "", &resp); err != nil {
		return DownloadSpec{}, err
	}
	if resp.Errno != 0 || len(resp.List) == 0 || strings.TrimSpace(resp.List[0].DLink) == "" {
		return DownloadSpec{}, fmt.Errorf("baidu: resolve staged download failed (errno=%d): %s", resp.Errno, RedactSecrets(resp.ErrMsg))
	}

	md5Val := strings.ToLower(strings.TrimSpace(resp.List[0].MD5))
	if md5Val == "" {
		md5Val = item.MD5
	}
	size := resp.List[0].Size
	if size <= 0 {
		size = item.Size
	}
	rcpt := staged.Receipt
	headers := map[string]string{"User-Agent": p.userAgent}
	if ch := p.cookieHeader(""); ch != "" {
		headers["Cookie"] = ch
	}
	return DownloadSpec{
		URL:          resp.List[0].DLink,
		Headers:      headers,
		Filename:     item.Name,
		Size:         size,
		ChecksumType: engine.AlgoMD5,
		Checksum:     md5Val,
		UsedStaging:  true,
		Receipt:      &rcpt,
	}, nil
}

// CleanupStaged deletes a staged cloud copy ONLY if its StagingReceipt passes
// cryptographic ownership verification against the current account and task.
func (p *Provider) CleanupStaged(ctx context.Context, receipt staging.StagingReceipt, taskID string) error {
	p.mu.RLock()
	store := p.stagingStore
	accountID := p.accountID
	p.mu.RUnlock()

	if store == nil || accountID == "" {
		return staging.ErrUnverifiedOwner
	}

	deleter := staging.RemoteDeleterFunc(func(ctx context.Context, provider, acctID, remoteID, remotePath string) error {
		endpoint := fmt.Sprintf("%s/api/filemanager?opera=delete", p.baseURL)
		filelist, _ := json.Marshal([]string{remotePath})
		form := url.Values{}
		form.Set("filelist", string(filelist))
		var resp struct {
			Errno  int    `json:"errno"`
			ErrMsg string `json:"err_msg"`
		}
		if err := p.doJSON(ctx, http.MethodPost, endpoint, form, "", &resp); err != nil {
			return err
		}
		if resp.Errno != 0 {
			return fmt.Errorf("baidu: remote delete failed (errno=%d): %s", resp.Errno, RedactSecrets(resp.ErrMsg))
		}
		return nil
	})
	return store.SafeDelete(ctx, receipt, accountID, taskID, deleter)
}

// RequestQR initiates a Baidu QR login session.
func (p *Provider) RequestQR(ctx context.Context) (QRSession, error) {
	endpoint := fmt.Sprintf("%s/v2/api/getqrcode?lp=pc&qrloginfrom=pc", p.passportURL)
	var resp struct {
		Errno  int    `json:"errno"`
		Sign   string `json:"sign"`
		ImgURL string `json:"imgurl"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, "", &resp); err != nil {
		return QRSession{}, err
	}
	if resp.Errno != 0 || strings.TrimSpace(resp.Sign) == "" {
		return QRSession{}, fmt.Errorf("baidu: request QR failed (errno=%d)", resp.Errno)
	}
	img := resp.ImgURL
	if img != "" && !strings.HasPrefix(img, "http://") && !strings.HasPrefix(img, "https://") {
		img = "https://" + strings.TrimLeft(img, "/")
	}
	return QRSession{
		Sign:      resp.Sign,
		ImageURL:  img,
		PollURL:   fmt.Sprintf("%s/channel/unicast?channel_id=%s", p.passportURL, url.QueryEscape(resp.Sign)),
		CreatedAt: time.Now().UTC(),
	}, nil
}

// PollQR checks the status of a Baidu QR login session.
func (p *Provider) PollQR(ctx context.Context, sess QRSession) (QRPollResult, error) {
	if strings.TrimSpace(sess.Sign) == "" {
		return QRPollResult{Status: QRStatusFailed}, errors.New("baidu: QR session missing sign")
	}
	endpoint := fmt.Sprintf("%s/channel/unicast?channel_id=%s&tpl=netdisk", p.passportURL, url.QueryEscape(sess.Sign))
	var resp struct {
		Errno       int    `json:"errno"`
		ChannelV    string `json:"channel_v"`
		Status      int    `json:"status"`
		BDUSS       string `json:"bduss"`
		Cookie      string `json:"cookie"`
		Description string `json:"msg"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, "", &resp); err != nil {
		return QRPollResult{Status: QRStatusFailed}, err
	}

	if resp.Errno == 1 {
		return QRPollResult{Status: QRStatusWaiting, Message: "waiting for scan"}, nil
	}
	if resp.Errno == 2 {
		return QRPollResult{Status: QRStatusExpired, Message: "qr expired"}, nil
	}
	if resp.Errno != 0 {
		return QRPollResult{Status: QRStatusFailed, Message: fmt.Sprintf("errno=%d", resp.Errno)}, nil
	}

	status := resp.Status
	bduss := resp.BDUSS
	cookie := resp.Cookie
	if resp.ChannelV != "" {
		var inner struct {
			Status int    `json:"status"`
			V      string `json:"v"`
			BDUSS  string `json:"bduss"`
			Cookie string `json:"cookie"`
		}
		if err := json.Unmarshal([]byte(resp.ChannelV), &inner); err == nil {
			status = inner.Status
			if inner.BDUSS != "" {
				bduss = inner.BDUSS
			} else if inner.V != "" && bduss == "" {
				bduss = inner.V
			}
			if inner.Cookie != "" {
				cookie = inner.Cookie
			}
		}
	}

	switch status {
	case 1:
		return QRPollResult{Status: QRStatusScanned, Message: "scanned; awaiting confirmation"}, nil
	case 0:
		if bduss != "" || cookie != "" {
			p.mu.Lock()
			if bduss != "" {
				p.bduss = bduss
			}
			if cookie != "" {
				p.cookie = cookie
			}
			p.mu.Unlock()
			return QRPollResult{Status: QRStatusConfirmed, BDUSS: bduss, Cookie: cookie, Message: "confirmed"}, nil
		}
		return QRPollResult{Status: QRStatusWaiting, Message: "waiting"}, nil
	case 2:
		return QRPollResult{Status: QRStatusExpired, Message: "qr expired"}, nil
	default:
		return QRPollResult{Status: QRStatusFailed, Message: RedactSecrets(resp.Description)}, nil
	}
}

// CheckAccount verifies current credentials and returns VIP/SVIP membership info.
func (p *Provider) CheckAccount(ctx context.Context) (AccountInfo, error) {
	endpoint := fmt.Sprintf("%s/rest/2.0/xpan/nas?method=uinfo", p.baseURL)
	var resp struct {
		Errno      int    `json:"errno"`
		UK         int64  `json:"uk"`
		BaiduName  string `json:"baidu_name"`
		NetdiskID  string `json:"netdisk_name"`
		VIPType    int    `json:"vip_type"`
		TotalQuota int64  `json:"total"`
		UsedQuota  int64  `json:"used"`
	}
	if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, "", &resp); err != nil {
		return AccountInfo{}, err
	}
	if resp.Errno == -6 {
		return AccountInfo{}, ErrAuthRequired
	}
	if resp.Errno != 0 {
		return AccountInfo{}, fmt.Errorf("baidu: account check failed (errno=%d)", resp.Errno)
	}
	acctID := strconv.FormatInt(resp.UK, 10)
	if resp.UK == 0 {
		p.mu.RLock()
		acctID = p.accountID
		p.mu.RUnlock()
	} else {
		p.mu.Lock()
		if p.accountID == "" {
			p.accountID = acctID
		}
		p.mu.Unlock()
	}
	name := resp.BaiduName
	if name == "" {
		name = resp.NetdiskID
	}
	return AccountInfo{
		AccountID:  acctID,
		Username:   name,
		VIPType:    resp.VIPType,
		IsVIP:      resp.VIPType >= 1,
		IsSVIP:     resp.VIPType >= 2,
		TotalQuota: resp.TotalQuota,
		UsedQuota:  resp.UsedQuota,
	}, nil
}
