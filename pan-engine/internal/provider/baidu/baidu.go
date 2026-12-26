// Package baidu implements a clean-room MIT Baidu Netdisk share and transfer provider.
package baidu

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/cookiejar"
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
	ProviderName        = "baidu"
	DefaultBaseURL      = "https://pan.baidu.com"
	DefaultPassportURL  = "https://passport.baidu.com"
	DefaultUserAgent    = "netdisk;linkget-pan/1.0"
	DefaultWebUserAgent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
	maxJSONResponse     = 8 << 20
	maxSearchNodes      = 5000
)

var (
	ErrPasscodeInvalid           = errors.New("baidu: invalid share passcode")
	ErrShareExpired              = errors.New("baidu: share link expired or removed")
	ErrAuthRequired              = errors.New("baidu: authentication required")
	ErrRateLimited               = errors.New("baidu: rate limited")
	ErrDirectDownloadUnavailable = errors.New("baidu: direct download unavailable; staging transfer required")
	ErrDriveFull                 = errors.New("baidu: your Baidu Netdisk is out of space, so the shared file cannot be copied to it")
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
	ShortURL string            `json:"short_url"`
	ShareID  int64             `json:"share_id"`
	UK       int64             `json:"uk"`
	Randsk   string            `json:"-"`
	SeKey    string            `json:"-"`
	Cookies  map[string]string `json:"-"`
	Verified bool              `json:"verified"`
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
	SToken  string   `json:"-"`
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
	sensitiveKVRe = regexp.MustCompile(`(?i)\b([\w-]*(?:BDUSS|TOKEN|BDCLND|randsk|sekey|cookie|sign|pwd|password)\s*=\s*)[^;\s&"']+`)
	secretJSONRe  = regexp.MustCompile(`(?i)("[\w-]*(?:BDUSS|TOKEN|BDCLND|randsk|sekey|cookie|sign|pwd|password)"\s*:\s*")[^"]*`)
	urlInTextRe   = regexp.MustCompile(`(?i)https?://[^\s"'<>]+`)
)

// RedactSecrets masks BDUSS, cookies, and sensitive query parameters in strings/URLs.
func RedactSecrets(s string) string {
	if s == "" {
		return ""
	}
	redacted := urlInTextRe.ReplaceAllStringFunc(s, redactURL)
	redacted = secretJSONRe.ReplaceAllString(redacted, "${1}REDACTED")
	return sensitiveKVRe.ReplaceAllString(redacted, "${1}REDACTED")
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
				lk == "channel_id" ||
				lk == "gid" ||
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

// flexInt64 unmarshals JSON integers encoded as either numbers (e.g. 123) or strings (e.g. "123").
// Real Baidu /share/list responses encode fs_id, size, isdir, and timestamps as JSON strings.
type flexInt64 int64

func (f *flexInt64) UnmarshalJSON(data []byte) error {
	trimmed := bytes.TrimSpace(data)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		*f = 0
		return nil
	}
	if trimmed[0] == '"' {
		var s string
		if err := json.Unmarshal(trimmed, &s); err != nil {
			return err
		}
		s = strings.TrimSpace(s)
		if s == "" {
			*f = 0
			return nil
		}
		n, err := strconv.ParseInt(s, 10, 64)
		if err != nil {
			return err
		}
		*f = flexInt64(n)
		return nil
	}
	var n int64
	if err := json.Unmarshal(trimmed, &n); err == nil {
		*f = flexInt64(n)
		return nil
	}
	var fl float64
	if err := json.Unmarshal(trimmed, &fl); err != nil {
		return err
	}
	*f = flexInt64(fl)
	return nil
}

// NormalizeShortURL strips the leading "1" from Baidu /s/1<surl> share codes so they match
// the surl / shorturl parameter required by Baidu /share/verify and /share/list APIs.
func NormalizeShortURL(raw string) string {
	s := strings.TrimSpace(raw)
	if s == "" {
		return ""
	}
	if strings.Contains(s, "://") {
		if u, err := url.Parse(s); err == nil {
			if strings.HasPrefix(u.Path, "/s/") {
				s = strings.Trim(strings.TrimPrefix(u.Path, "/s/"), "/")
			} else if strings.HasPrefix(u.Path, "/share/init") {
				s = strings.TrimSpace(u.Query().Get("surl"))
			}
		}
	}
	if idx := strings.IndexAny(s, "?#/"); idx >= 0 {
		s = s[:idx]
	}
	s = strings.TrimSpace(s)
	if len(s) > 1 && s[0] == '1' {
		return s[1:]
	}
	return s
}

// IsValidHexChecksum reports whether s is a non-empty hexadecimal checksum string.
// Baidu /share/list often returns obfuscated non-hex md5 strings (containing letters like 'q'),
// which must not be passed to strict MD5 download verifiers.
func IsValidHexChecksum(s string) bool {
	s = strings.TrimSpace(s)
	if s == "" {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if !((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')) {
			return false
		}
	}
	return true
}

func formatBDCLND(randsk string) string {
	val := strings.TrimSpace(randsk)
	if val == "" {
		return ""
	}
	// Real Baidu /share/verify returns randsk already percent-encoded (e.g. %2F, %3D).
	// Re-encoding turns %2F into %252F and causes errno=-9 on /share/list.
	if unescaped, err := url.QueryUnescape(val); err == nil && unescaped != val {
		return val
	}
	return url.QueryEscape(val)
}

func unescapeRandsk(randsk string) string {
	val := strings.TrimSpace(randsk)
	if val == "" {
		return ""
	}
	if unescaped, err := url.QueryUnescape(val); err == nil {
		return unescaped
	}
	return val
}

func pickErrMsg(msgs ...string) string {
	for _, m := range msgs {
		if trimmed := strings.TrimSpace(m); trimmed != "" {
			return trimmed
		}
	}
	return ""
}

type httpStatusError struct {
	Code int
	URL  string
}

func (e *httpStatusError) Error() string {
	return fmt.Sprintf("baidu: HTTP %d from %s", e.Code, RedactSecrets(e.URL))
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
	webUserAgent  string
	qrPollTimeout time.Duration
	qrClient      *http.Client
	qrVisitorID   string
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
	webUA := ua
	if ua == "" {
		ua = DefaultUserAgent
		webUA = DefaultWebUserAgent
	}
	prefix := strings.TrimSpace(cfg.StagingPrefix)
	if prefix == "" {
		prefix = staging.DefaultStagingPrefix
	}
	prefix = path.Clean("/"+prefix) + "/"

	// Baidu ties a QR code to the visitor that requested it, so one cookie jar and
	// visitor id serve the request, every poll and the final exchange.
	jar, _ := cookiejar.New(nil)

	return &Provider{
		qrClient:      &http.Client{Transport: client.Transport, Jar: jar},
		qrVisitorID:   newQRVisitorID(),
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
		webUserAgent:  webUA,
	}
}

// newQRVisitorID matches the `gid` Baidu's own sign-in page makes up once per visit.
func newQRVisitorID() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	h := fmt.Sprintf("%X", b[:])
	return h[:7] + "-" + h[8:12] + "-4" + h[13:16] + "-A" + h[17:20] + "-" + h[20:]
}

func (p *Provider) cookieHeader(extraRandsk string, extraCookies ...map[string]string) string {
	p.mu.RLock()
	cookie := p.cookie
	bduss := p.bduss
	stoken := p.stoken
	p.mu.RUnlock()

	var parts []string
	seen := map[string]bool{}
	addPair := func(k, v string) {
		k = strings.TrimSpace(k)
		if k == "" || v == "" || seen[strings.ToUpper(k)] {
			return
		}
		seen[strings.ToUpper(k)] = true
		parts = append(parts, k+"="+v)
	}
	if cookie != "" {
		for _, seg := range strings.Split(cookie, ";") {
			seg = strings.TrimSpace(seg)
			if seg == "" {
				continue
			}
			if idx := strings.IndexByte(seg, '='); idx > 0 {
				name := strings.TrimSpace(seg[:idx])
				val := strings.TrimSpace(seg[idx+1:])
				if strings.EqualFold(name, "BDCLND") && extraRandsk != "" {
					continue
				}
				addPair(name, val)
			}
		}
	}
	if bduss != "" {
		addPair("BDUSS", bduss)
	}
	if stoken != "" {
		addPair("STOKEN", stoken)
	}
	for _, m := range extraCookies {
		for k, v := range m {
			if strings.EqualFold(k, "BDCLND") && extraRandsk != "" {
				continue
			}
			addPair(k, v)
		}
	}
	if bdclnd := formatBDCLND(extraRandsk); bdclnd != "" {
		addPair("BDCLND", bdclnd)
	}
	return strings.Join(parts, "; ")
}

type reqOptions struct {
	Referer      string
	UserAgent    string
	ExtraRandsk  string
	ExtraCookies map[string]string
	Client       *http.Client
}

func (p *Provider) doJSONOpts(ctx context.Context, method, fullURL string, form url.Values, opts reqOptions, out any) (map[string]string, error) {
	var body io.Reader
	if form != nil {
		body = strings.NewReader(form.Encode())
	}
	req, err := http.NewRequestWithContext(ctx, method, fullURL, body)
	if err != nil {
		return nil, fmt.Errorf("baidu: build request: %s", RedactSecrets(err.Error()))
	}
	ua := opts.UserAgent
	if ua == "" {
		ua = p.webUserAgent
	}
	req.Header.Set("User-Agent", ua)
	referer := opts.Referer
	if referer == "" {
		referer = p.baseURL + "/"
	}
	req.Header.Set("Referer", referer)
	if form != nil {
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	}
	if ch := p.cookieHeader(opts.ExtraRandsk, opts.ExtraCookies); ch != "" {
		req.Header.Set("Cookie", ch)
	}

	client := p.client
	if opts.Client != nil {
		client = opts.Client
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("baidu: request failed (%s): %s", RedactSecrets(fullURL), RedactSecrets(err.Error()))
	}
	defer resp.Body.Close()

	setCookies := make(map[string]string)
	for _, c := range resp.Cookies() {
		if c != nil && c.Name != "" && c.Value != "" {
			setCookies[c.Name] = c.Value
		}
	}

	if resp.StatusCode == http.StatusTooManyRequests {
		return setCookies, ErrRateLimited
	}
	if resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden {
		return setCookies, ErrAuthRequired
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return setCookies, &httpStatusError{Code: resp.StatusCode, URL: fullURL}
	}

	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxJSONResponse))
	if err != nil {
		return setCookies, fmt.Errorf("baidu: read body: %s", RedactSecrets(err.Error()))
	}
	if err := json.Unmarshal(raw, out); err != nil {
		return setCookies, fmt.Errorf("baidu: decode json from %s: %w", RedactSecrets(fullURL), err)
	}
	return setCookies, nil
}

func (p *Provider) doJSON(ctx context.Context, method, fullURL string, form url.Values, extraRandsk string, out any) error {
	_, err := p.doJSONOpts(ctx, method, fullURL, form, reqOptions{ExtraRandsk: extraRandsk}, out)
	return err
}

func classifyShareErrno(errno int, msg, captchaID, imgURL, op string) error {
	switch errno {
	case 0:
		return nil
	case -6:
		return ErrAuthRequired
	case -9, -12, 9019:
		return ErrPasscodeInvalid
	case -7, -8, 105, -130, 140:
		return ErrShareExpired
	case -62, -20:
		return &CaptchaError{
			CaptchaID: captchaID,
			ImageURL:  imgURL,
			Message:   msg,
		}
	case 31034:
		return ErrRateLimited
	default:
		return fmt.Errorf("baidu: %s failed (errno=%d): %s", op, errno, RedactSecrets(msg))
	}
}

func (p *Provider) verifyPasscodeAttempt(ctx context.Context, surl, passcode string) (ShareSession, int, error) {
	endpoint := fmt.Sprintf(
		"%s/share/verify?surl=%s&t=%d&channel=chunlei&web=1&app_id=250528&clienttype=0",
		p.baseURL,
		url.QueryEscape(surl),
		time.Now().UnixMilli(),
	)
	form := url.Values{}
	form.Set("pwd", strings.TrimSpace(passcode))
	form.Set("vcode", "")
	form.Set("vcode_str", "")

	var resp struct {
		Errno     int       `json:"errno"`
		ErrMsg    string    `json:"err_msg"`
		ErrMsgAlt string    `json:"errmsg"`
		ShowMsg   string    `json:"show_msg"`
		Randsk    string    `json:"randsk"`
		ShareID   flexInt64 `json:"share_id"`
		UK        flexInt64 `json:"uk"`
		CaptchaID string    `json:"vcode_str"`
		ImageURL  string    `json:"img"`
	}
	setCookies, err := p.doJSONOpts(ctx, http.MethodPost, endpoint, form, reqOptions{
		Referer: fmt.Sprintf("%s/share/init?surl=%s", p.baseURL, url.QueryEscape(surl)),
	}, &resp)
	if err != nil {
		return ShareSession{}, 0, err
	}

	if resp.Errno != 0 {
		msg := pickErrMsg(resp.ErrMsg, resp.ErrMsgAlt, resp.ShowMsg)
		return ShareSession{}, resp.Errno, classifyShareErrno(resp.Errno, msg, resp.CaptchaID, resp.ImageURL, "verify")
	}

	randsk := strings.TrimSpace(resp.Randsk)
	if randsk == "" && setCookies["BDCLND"] != "" {
		randsk = setCookies["BDCLND"]
	}
	return ShareSession{
		ShortURL: surl,
		ShareID:  int64(resp.ShareID),
		UK:       int64(resp.UK),
		Randsk:   randsk,
		SeKey:    unescapeRandsk(randsk),
		Cookies:  setCookies,
		Verified: true,
	}, 0, nil
}

// VerifyPasscode exchanges a share short code and optional passcode for a verified ShareSession.
func (p *Provider) VerifyPasscode(ctx context.Context, shortURL, passcode string) (ShareSession, error) {
	raw := strings.TrimSpace(shortURL)
	surl := NormalizeShortURL(raw)
	if surl == "" {
		return ShareSession{}, errors.New("baidu: short_url is required")
	}

	sess, errno, err := p.verifyPasscodeAttempt(ctx, surl, passcode)
	if err == nil {
		return sess, nil
	}
	// If the caller supplied a /share/init?surl=1... code whose real surl starts with '1',
	// retry once with the raw code on share-not-found errors.
	if (errno == -7 || errno == 105 || errno == 140) && raw != "" && raw != surl && !strings.Contains(raw, "://") {
		if retrySess, _, retryErr := p.verifyPasscodeAttempt(ctx, raw, passcode); retryErr == nil {
			return retrySess, nil
		}
	}
	// For passcode-less public shares, /share/verify with empty pwd may return -9/-12 while /share/list works directly.
	if strings.TrimSpace(passcode) == "" && errors.Is(err, ErrPasscodeInvalid) {
		probe := ShareSession{ShortURL: surl, Verified: true}
		if _, listErr := p.ListFilesWithSession(ctx, &probe, "/"); listErr == nil {
			return probe, nil
		}
	}
	return ShareSession{}, err
}

// ListFiles lists files and folders in a Baidu share directory with pagination.
func (p *Provider) ListFiles(ctx context.Context, sess ShareSession, dirPath string) ([]ShareItem, error) {
	return p.ListFilesWithSession(ctx, &sess, dirPath)
}

// ListFilesWithSession lists files and folders in a Baidu share directory and populates
// ShareID and UK on sess when returned by Baidu's /share/list response.
func (p *Provider) ListFilesWithSession(ctx context.Context, sess *ShareSession, dirPath string) ([]ShareItem, error) {
	if sess == nil || strings.TrimSpace(sess.ShortURL) == "" {
		return nil, errors.New("baidu: share session missing short_url")
	}
	surl := NormalizeShortURL(sess.ShortURL)
	if surl == "" {
		surl = strings.TrimSpace(sess.ShortURL)
	}
	rootMode := strings.TrimSpace(dirPath) == "" || dirPath == "/"
	var items []ShareItem

	for page := 1; page <= 100; page++ {
		q := url.Values{}
		q.Set("shorturl", surl)
		q.Set("page", strconv.Itoa(page))
		q.Set("num", "100")
		q.Set("web", "5")
		q.Set("clienttype", "0")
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
			Errno     int       `json:"errno"`
			ErrMsg    string    `json:"err_msg"`
			ErrMsgAlt string    `json:"errmsg"`
			ShowMsg   string    `json:"show_msg"`
			HasMore   flexInt64 `json:"has_more"`
			ShareID   flexInt64 `json:"share_id"`
			UK        flexInt64 `json:"uk"`
			List      []struct {
				FSID           flexInt64 `json:"fs_id"`
				Path           string    `json:"path"`
				ServerFilename string    `json:"server_filename"`
				Size           flexInt64 `json:"size"`
				IsDir          flexInt64 `json:"isdir"`
				MD5            string    `json:"md5"`
				ServerMtime    flexInt64 `json:"server_mtime"`
			} `json:"list"`
		}
		_, err := p.doJSONOpts(ctx, http.MethodGet, endpoint, nil, reqOptions{
			Referer:      fmt.Sprintf("%s/s/1%s", p.baseURL, url.PathEscape(surl)),
			ExtraRandsk:  sess.Randsk,
			ExtraCookies: sess.Cookies,
		}, &resp)
		if err != nil {
			return nil, err
		}
		if resp.Errno != 0 {
			msg := pickErrMsg(resp.ErrMsg, resp.ErrMsgAlt, resp.ShowMsg)
			return nil, classifyShareErrno(resp.Errno, msg, "", "", "list")
		}
		if resp.ShareID > 0 && sess.ShareID == 0 {
			sess.ShareID = int64(resp.ShareID)
		}
		if resp.UK > 0 && sess.UK == 0 {
			sess.UK = int64(resp.UK)
		}

		for _, row := range resp.List {
			name := row.ServerFilename
			if name == "" {
				name = path.Base(row.Path)
			}
			items = append(items, ShareItem{
				FSID:       int64(row.FSID),
				Path:       row.Path,
				Name:       name,
				Size:       int64(row.Size),
				IsDir:      row.IsDir != 0,
				MD5:        strings.ToLower(strings.TrimSpace(row.MD5)),
				ModifiedAt: int64(row.ServerMtime),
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

func (p *Provider) fetchShareSign(ctx context.Context, sess ShareSession) (string, int64) {
	surl := NormalizeShortURL(sess.ShortURL)
	var endpoint string
	if surl != "" {
		endpoint = fmt.Sprintf(
			"%s/share/tplconfig?surl=1%s&fields=sign,timestamp&channel=chunlei&web=1&app_id=250528&clienttype=0",
			p.baseURL,
			url.QueryEscape(surl),
		)
	} else if sess.ShareID > 0 && sess.UK > 0 {
		endpoint = fmt.Sprintf(
			"%s/share/tplconfig?shareid=%d&uk=%d&fields=sign,timestamp&channel=chunlei&web=1&app_id=250528&clienttype=0",
			p.baseURL,
			sess.ShareID,
			sess.UK,
		)
	} else {
		return "", 0
	}
	var resp struct {
		Errno int `json:"errno"`
		Data  struct {
			Sign      string    `json:"sign"`
			Timestamp flexInt64 `json:"timestamp"`
		} `json:"data"`
	}
	referer := p.baseURL + "/"
	if surl != "" {
		referer = fmt.Sprintf("%s/s/1%s", p.baseURL, url.PathEscape(surl))
	}
	if _, err := p.doJSONOpts(ctx, http.MethodGet, endpoint, nil, reqOptions{
		Referer:      referer,
		ExtraRandsk:  sess.Randsk,
		ExtraCookies: sess.Cookies,
	}, &resp); err != nil || resp.Errno != 0 {
		return "", 0
	}
	return strings.TrimSpace(resp.Data.Sign), int64(resp.Data.Timestamp)
}

func (p *Provider) fetchBDSToken(ctx context.Context) string {
	// 1. Primary: /api/loginStatus returns login_info.bdstoken reliably with BDUSS+STOKEN.
	loginEndpoint := fmt.Sprintf(
		"%s/api/loginStatus?clienttype=0&app_id=250528&web=1",
		p.baseURL,
	)
	var loginResp struct {
		Errno     int `json:"errno"`
		LoginInfo struct {
			BDSToken string `json:"bdstoken"`
		} `json:"login_info"`
	}
	if _, err := p.doJSONOpts(ctx, http.MethodGet, loginEndpoint, nil, reqOptions{
		Referer: p.baseURL + "/disk/home",
	}, &loginResp); err == nil && loginResp.Errno == 0 {
		if tok := strings.TrimSpace(loginResp.LoginInfo.BDSToken); tok != "" {
			return tok
		}
	}

	// 2. Fallback: /api/gettemplatevariable
	endpoint := fmt.Sprintf(
		"%s/api/gettemplatevariable?fields=%s&channel=chunlei&web=1&app_id=250528&clienttype=0",
		p.baseURL,
		url.QueryEscape(`["bdstoken"]`),
	)
	var resp struct {
		Errno  int `json:"errno"`
		Result struct {
			BDSToken string `json:"bdstoken"`
		} `json:"result"`
	}
	if _, err := p.doJSONOpts(ctx, http.MethodGet, endpoint, nil, reqOptions{
		Referer: p.baseURL + "/disk/home",
	}, &resp); err != nil || resp.Errno != 0 {
		return ""
	}
	return strings.TrimSpace(resp.Result.BDSToken)
}

func (p *Provider) ensureRemoteDir(ctx context.Context, dirPath, bdstoken string) {
	// On live Baidu Netdisk, PCS mkdir (app_id=266719) works directly with BDUSS without pan.baidu.com STOKEN.
	if p.baseURL == DefaultBaseURL {
		pcsEndpoint := fmt.Sprintf(
			"https://pcs.baidu.com/rest/2.0/pcs/file?method=mkdir&app_id=266719&path=%s",
			url.QueryEscape(dirPath),
		)
		var pcsResp struct {
			ErrorCode int `json:"error_code"`
			FSID      int64 `json:"fs_id"`
		}
		if _, err := p.doJSONOpts(ctx, http.MethodPost, pcsEndpoint, nil, reqOptions{
			UserAgent: p.userAgent,
			Referer:   p.baseURL + "/disk/home",
		}, &pcsResp); err == nil && pcsResp.ErrorCode == 0 {
			return
		}
	}

	q := url.Values{}
	q.Set("a", "commit")
	q.Set("channel", "chunlei")
	q.Set("web", "1")
	q.Set("app_id", "250528")
	q.Set("clienttype", "0")
	if bdstoken != "" {
		q.Set("bdstoken", bdstoken)
	}
	endpoint := fmt.Sprintf("%s/api/create?%s", p.baseURL, q.Encode())
	form := url.Values{}
	form.Set("path", dirPath)
	form.Set("isdir", "1")
	form.Set("block_list", "[]")
	var resp struct {
		Errno int `json:"errno"`
	}
	_, _ = p.doJSONOpts(ctx, http.MethodPost, endpoint, form, reqOptions{
		Referer: p.baseURL + "/disk/home",
	}, &resp)
}

func (p *Provider) resolveOwnedPathDirect(ctx context.Context, remotePath string, item ShareItem) (DownloadSpec, bool) {
	type fileMetaEntry struct {
		FSID  flexInt64 `json:"fs_id"`
		DLink string    `json:"dlink"`
		MD5   string    `json:"md5"`
		Size  flexInt64 `json:"size"`
	}
	cleanPath := path.Clean("/" + strings.TrimLeft(strings.TrimSpace(remotePath), "/"))
	if cleanPath == "/" {
		return DownloadSpec{}, false
	}

	var resolvedURL string
	var md5Val string
	var size int64

	// 1. Try /api/filemetas?dlink=1&target=[cleanPath]
	targetJSON, _ := json.Marshal([]string{cleanPath})
	webEndpoint := fmt.Sprintf(
		"%s/api/filemetas?dlink=1&blocks=0&target=%s&channel=chunlei&web=1&app_id=250528&clienttype=0",
		p.baseURL,
		url.QueryEscape(string(targetJSON)),
	)
	var webResp struct {
		Errno int             `json:"errno"`
		Info  []fileMetaEntry `json:"info"`
		List  []fileMetaEntry `json:"list"`
	}
	if _, err := p.doJSONOpts(ctx, http.MethodGet, webEndpoint, nil, reqOptions{
		UserAgent: p.userAgent,
		Referer:   p.baseURL + "/disk/home",
	}, &webResp); err == nil && webResp.Errno == 0 {
		rows := webResp.Info
		if len(rows) == 0 {
			rows = webResp.List
		}
		if len(rows) > 0 && strings.TrimSpace(rows[0].DLink) != "" {
			resolvedURL = strings.TrimSpace(rows[0].DLink)
			md5Val = strings.ToLower(strings.TrimSpace(rows[0].MD5))
			size = int64(rows[0].Size)
		}
	}

	// 2. On live Baidu Netdisk, fall back to PCS locatedownload (app_id=266719) if filemetas had no dlink.
	if resolvedURL == "" && p.baseURL == DefaultBaseURL {
		locEndpoint := fmt.Sprintf(
			"https://pcs.baidu.com/rest/2.0/pcs/file?method=locatedownload&app_id=266719&ver=4.0&path=%s",
			url.QueryEscape(cleanPath),
		)
		var locResp struct {
			URLs []struct {
				URL string `json:"url"`
			} `json:"urls"`
		}
		if _, err := p.doJSONOpts(ctx, http.MethodGet, locEndpoint, nil, reqOptions{
			UserAgent: p.userAgent,
			Referer:   p.baseURL + "/disk/home",
		}, &locResp); err == nil {
			for _, u := range locResp.URLs {
				if strings.TrimSpace(u.URL) != "" {
					resolvedURL = strings.TrimSpace(u.URL)
					break
				}
			}
		}
	}

	if resolvedURL == "" {
		return DownloadSpec{}, false
	}

	if md5Val == "" {
		md5Val = item.MD5
	}
	checksumType := ""
	if IsValidHexChecksum(md5Val) {
		checksumType = engine.AlgoMD5
	} else {
		md5Val = ""
	}
	if size <= 0 {
		size = item.Size
	}
	headers := map[string]string{"User-Agent": p.userAgent}
	if ch := p.cookieHeader(""); ch != "" {
		headers["Cookie"] = ch
	}
	return DownloadSpec{
		URL:          resolvedURL,
		Headers:      headers,
		Filename:     item.Name,
		Size:         size,
		ChecksumType: checksumType,
		Checksum:     md5Val,
		UsedStaging:  false,
		Receipt:      nil,
	}, true
}

// ResolveDirectDownload resolves a direct share download link without occupying cloud storage.
func (p *Provider) ResolveDirectDownload(ctx context.Context, sess ShareSession, item ShareItem, isSVIP bool) (DownloadSpec, error) {
	if item.IsDir {
		return DownloadSpec{}, errors.New("baidu: cannot resolve download link for a directory")
	}

	// If the shared file already belongs to the signed-in account (self-share), resolve directly
	// from the user's own path with UsedStaging=false (never stage-copy or risk deleting originals).
	p.mu.RLock()
	acctID := strings.TrimSpace(p.accountID)
	p.mu.RUnlock()
	if sess.UK > 0 && acctID != "" && strconv.FormatInt(sess.UK, 10) == acctID && strings.TrimSpace(item.Path) != "" {
		if spec, ok := p.resolveOwnedPathDirect(ctx, item.Path, item); ok {
			return spec, nil
		}
	}

	if !isSVIP {
		return DownloadSpec{}, ErrDirectDownloadUnavailable
	}

	q := url.Values{}
	q.Set("shareid", strconv.FormatInt(sess.ShareID, 10))
	q.Set("uk", strconv.FormatInt(sess.UK, 10))
	q.Set("channel", "chunlei")
	q.Set("web", "1")
	q.Set("app_id", "250528")
	q.Set("clienttype", "0")
	if sign, ts := p.fetchShareSign(ctx, sess); sign != "" && ts > 0 {
		q.Set("sign", sign)
		q.Set("timestamp", strconv.FormatInt(ts, 10))
	}

	endpoint := fmt.Sprintf("%s/api/sharedownload?%s", p.baseURL, q.Encode())
	form := url.Values{}
	form.Set("encrypt", "0")
	form.Set("product", "share")
	form.Set("fid_list", fmt.Sprintf("[%d]", item.FSID))
	form.Set("primaryid", strconv.FormatInt(sess.ShareID, 10))
	form.Set("uk", strconv.FormatInt(sess.UK, 10))
	sekey := sess.SeKey
	if sekey == "" && sess.Randsk != "" {
		sekey = unescapeRandsk(sess.Randsk)
	}
	if sekey != "" {
		extra, _ := json.Marshal(map[string]string{"sekey": sekey})
		form.Set("extra", string(extra))
	}

	var resp struct {
		Errno     int             `json:"errno"`
		ErrMsg    string          `json:"err_msg"`
		ErrMsgAlt string          `json:"errmsg"`
		ShowMsg   string          `json:"show_msg"`
		CaptchaID string          `json:"vcode_str"`
		ImageURL  string          `json:"img"`
		List      json.RawMessage `json:"list"`
	}
	referer := p.baseURL + "/"
	if surl := NormalizeShortURL(sess.ShortURL); surl != "" {
		referer = fmt.Sprintf("%s/s/1%s", p.baseURL, url.PathEscape(surl))
	}
	if _, err := p.doJSONOpts(ctx, http.MethodPost, endpoint, form, reqOptions{
		Referer:      referer,
		ExtraRandsk:  sess.Randsk,
		ExtraCookies: sess.Cookies,
	}, &resp); err != nil {
		return DownloadSpec{}, err
	}

	msg := pickErrMsg(resp.ErrMsg, resp.ErrMsgAlt, resp.ShowMsg)
	switch resp.Errno {
	case 0:
		var list []struct {
			FSID  flexInt64 `json:"fs_id"`
			DLink string    `json:"dlink"`
			MD5   string    `json:"md5"`
			Size  flexInt64 `json:"size"`
		}
		trimmedList := bytes.TrimSpace(resp.List)
		if len(trimmedList) == 0 || trimmedList[0] != '[' {
			return DownloadSpec{}, ErrDirectDownloadUnavailable
		}
		if err := json.Unmarshal(trimmedList, &list); err != nil {
			return DownloadSpec{}, ErrDirectDownloadUnavailable
		}
		if len(list) == 0 || strings.TrimSpace(list[0].DLink) == "" {
			return DownloadSpec{}, ErrDirectDownloadUnavailable
		}
		md5Val := strings.ToLower(strings.TrimSpace(list[0].MD5))
		if md5Val == "" {
			md5Val = item.MD5
		}
		checksumType := ""
		if IsValidHexChecksum(md5Val) {
			checksumType = engine.AlgoMD5
		} else {
			md5Val = ""
		}
		size := int64(list[0].Size)
		if size <= 0 {
			size = item.Size
		}
		headers := map[string]string{"User-Agent": p.userAgent}
		if ch := p.cookieHeader(sess.Randsk, sess.Cookies); ch != "" {
			headers["Cookie"] = ch
		}
		return DownloadSpec{
			URL:          list[0].DLink,
			Headers:      headers,
			Filename:     item.Name,
			Size:         size,
			ChecksumType: checksumType,
			Checksum:     md5Val,
			UsedStaging:  false,
		}, nil
	case -6:
		return DownloadSpec{}, ErrAuthRequired
	case -20, -62:
		return DownloadSpec{}, &CaptchaError{
			CaptchaID: resp.CaptchaID,
			ImageURL:  resp.ImageURL,
			Message:   msg,
		}
	case -1, 2, 113, 118, 31066:
		return DownloadSpec{}, ErrDirectDownloadUnavailable
	case -7, -8, 105, 140:
		return DownloadSpec{}, ErrShareExpired
	case 31034:
		return DownloadSpec{}, ErrRateLimited
	default:
		return DownloadSpec{}, fmt.Errorf("baidu: direct download failed (errno=%d): %s", resp.Errno, RedactSecrets(msg))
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

	bdstoken := p.fetchBDSToken(ctx)
	p.ensureRemoteDir(ctx, path.Clean(prefix), bdstoken)
	p.ensureRemoteDir(ctx, targetDir, bdstoken)

	ctx, cancel, err := staging.CopyContext(ctx)
	if err != nil {
		return StageResult{}, err
	}
	defer cancel()
	q := url.Values{}
	q.Set("shareid", strconv.FormatInt(sess.ShareID, 10))
	q.Set("from", strconv.FormatInt(sess.UK, 10))
	q.Set("ondup", "newcopy")
	q.Set("async", "1")
	q.Set("channel", "chunlei")
	q.Set("web", "1")
	q.Set("app_id", "250528")
	q.Set("clienttype", "0")
	if bdstoken != "" {
		q.Set("bdstoken", bdstoken)
	}
	endpoint := fmt.Sprintf("%s/share/transfer?%s", p.baseURL, q.Encode())
	form := url.Values{}
	form.Set("fsidlist", fmt.Sprintf("[%d]", item.FSID))
	form.Set("path", targetDir)

	var resp struct {
		Errno     int    `json:"errno"`
		ErrMsg    string `json:"err_msg"`
		ErrMsgAlt string `json:"errmsg"`
		ShowMsg   string `json:"show_msg"`
		Info      []struct {
			Errno int `json:"errno"`
		} `json:"info"`
		Extra struct {
			List []struct {
				From     string    `json:"from"`
				To       string    `json:"to"`
				ToFSID   flexInt64 `json:"to_fs_id"`
				RemoteID string    `json:"remote_id"`
			} `json:"list"`
		} `json:"extra"`
	}
	referer := p.baseURL + "/"
	if surl := NormalizeShortURL(sess.ShortURL); surl != "" {
		referer = fmt.Sprintf("%s/s/1%s", p.baseURL, url.PathEscape(surl))
	}
	if _, err := p.doJSONOpts(ctx, http.MethodPost, endpoint, form, reqOptions{
		Referer:      referer,
		ExtraRandsk:  sess.Randsk,
		ExtraCookies: sess.Cookies,
	}, &resp); err != nil {
		return StageResult{}, err
	}

	code := resp.Errno
	if (code == 0 || code == 12) && len(resp.Info) > 0 && resp.Info[0].Errno != 0 {
		// 12 only says that some file failed; the file's own entry has the reason.
		code = resp.Info[0].Errno
	}
	switch code {
	case 0:
	case -6:
		return StageResult{}, ErrAuthRequired
	case -10, 20:
		return StageResult{}, ErrDriveFull
	case 105, 140:
		return StageResult{}, ErrShareExpired
	case 31034:
		return StageResult{}, ErrRateLimited
	default:
		// show_msg is the sentence Baidu's own page shows.
		msg := pickErrMsg(resp.ShowMsg, resp.ErrMsg, resp.ErrMsgAlt)
		return StageResult{}, fmt.Errorf("baidu: Baidu refused to copy the shared file to your drive (code %d) %s", code, RedactSecrets(msg))
	}

	remoteID := strconv.FormatInt(item.FSID, 10)
	remotePath := targetPath
	if len(resp.Extra.List) > 0 {
		entry := resp.Extra.List[0]
		if entry.ToFSID > 0 {
			remoteID = strconv.FormatInt(int64(entry.ToFSID), 10)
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
		TaskDir:    targetDir,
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
	type fileMetaEntry struct {
		FSID  flexInt64 `json:"fs_id"`
		DLink string    `json:"dlink"`
		MD5   string    `json:"md5"`
		Size  flexInt64 `json:"size"`
	}
	var entry *fileMetaEntry

	// 1. Real Baidu web-cookie endpoint: /api/filemetas?dlink=1&target=["/path"]
	if strings.TrimSpace(staged.RemotePath) != "" {
		targetJSON, _ := json.Marshal([]string{staged.RemotePath})
		webEndpoint := fmt.Sprintf(
			"%s/api/filemetas?dlink=1&blocks=0&target=%s&channel=chunlei&web=1&app_id=250528&clienttype=0",
			p.baseURL,
			url.QueryEscape(string(targetJSON)),
		)
		var webResp struct {
			Errno     int             `json:"errno"`
			ErrMsg    string          `json:"err_msg"`
			ErrMsgAlt string          `json:"errmsg"`
			ShowMsg   string          `json:"show_msg"`
			Info      []fileMetaEntry `json:"info"`
			List      []fileMetaEntry `json:"list"`
		}
		_, err := p.doJSONOpts(ctx, http.MethodGet, webEndpoint, nil, reqOptions{
			Referer: p.baseURL + "/disk/home",
		}, &webResp)
		if err == nil {
			if webResp.Errno == -6 {
				return DownloadSpec{}, ErrAuthRequired
			}
			if webResp.Errno == 0 {
				rows := webResp.Info
				if len(rows) == 0 {
					rows = webResp.List
				}
				if len(rows) > 0 && strings.TrimSpace(rows[0].DLink) != "" {
					e := rows[0]
					entry = &e
				}
			}
		} else {
			var statusErr *httpStatusError
			if !errors.As(err, &statusErr) || (statusErr.Code != http.StatusNotFound && statusErr.Code != http.StatusBadRequest) {
				return DownloadSpec{}, err
			}
		}
	}

	// 2. Fallback to xpan multimedia endpoint (OAuth / mock servers).
	if entry == nil {
		endpoint := fmt.Sprintf("%s/rest/2.0/xpan/multimedia?method=filemetas&dlink=1&fsids=[%s]", p.baseURL, url.QueryEscape(staged.RemoteID))
		var resp struct {
			Errno     int             `json:"errno"`
			ErrMsg    string          `json:"errmsg"`
			ErrMsgAlt string          `json:"err_msg"`
			ShowMsg   string          `json:"show_msg"`
			List      []fileMetaEntry `json:"list"`
		}
		if err := p.doJSON(ctx, http.MethodGet, endpoint, nil, "", &resp); err != nil {
			return DownloadSpec{}, err
		}
		if resp.Errno == -6 {
			return DownloadSpec{}, ErrAuthRequired
		}
		if resp.Errno != 0 || len(resp.List) == 0 || strings.TrimSpace(resp.List[0].DLink) == "" {
			msg := pickErrMsg(resp.ErrMsg, resp.ErrMsgAlt, resp.ShowMsg)
			return DownloadSpec{}, fmt.Errorf("baidu: resolve staged download failed (errno=%d): %s", resp.Errno, RedactSecrets(msg))
		}
		e := resp.List[0]
		entry = &e
	}

	md5Val := strings.ToLower(strings.TrimSpace(entry.MD5))
	if md5Val == "" {
		md5Val = item.MD5
	}
	checksumType := ""
	if IsValidHexChecksum(md5Val) {
		checksumType = engine.AlgoMD5
	} else {
		md5Val = ""
	}
	size := int64(entry.Size)
	if size <= 0 {
		size = item.Size
	}
	rcpt := staged.Receipt
	headers := map[string]string{"User-Agent": p.userAgent}
	if ch := p.cookieHeader(""); ch != "" {
		headers["Cookie"] = ch
	}
	return DownloadSpec{
		URL:          entry.DLink,
		Headers:      headers,
		Filename:     item.Name,
		Size:         size,
		ChecksumType: checksumType,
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
		q := url.Values{}
		q.Set("opera", "delete")
		q.Set("async", "2")
		q.Set("onnest", "fail")
		q.Set("channel", "chunlei")
		q.Set("web", "1")
		q.Set("app_id", "250528")
		q.Set("clienttype", "0")
		if bdstoken := p.fetchBDSToken(ctx); bdstoken != "" {
			q.Set("bdstoken", bdstoken)
		}
		endpoint := fmt.Sprintf("%s/api/filemanager?%s", p.baseURL, q.Encode())
		filelist, _ := json.Marshal([]string{remotePath})
		form := url.Values{}
		form.Set("filelist", string(filelist))
		var resp struct {
			Errno     int    `json:"errno"`
			ErrMsg    string `json:"err_msg"`
			ErrMsgAlt string `json:"errmsg"`
			ShowMsg   string `json:"show_msg"`
		}
		if _, err := p.doJSONOpts(ctx, http.MethodPost, endpoint, form, reqOptions{
			Referer: p.baseURL + "/disk/home",
		}, &resp); err != nil {
			return err
		}
		if resp.Errno != 0 {
			// On live Baidu Netdisk, fall back to PCS delete (app_id=266719) when /api/filemanager rejects BDUSS-only auth.
			if resp.Errno == -6 && p.baseURL == DefaultBaseURL {
				pcsDel := fmt.Sprintf(
					"https://pcs.baidu.com/rest/2.0/pcs/file?method=delete&app_id=266719&path=%s",
					url.QueryEscape(remotePath),
				)
				var pcsResp struct {
					ErrorCode int    `json:"error_code"`
					ErrorMsg  string `json:"error_msg"`
				}
				if _, derr := p.doJSONOpts(ctx, http.MethodPost, pcsDel, nil, reqOptions{
					UserAgent: p.userAgent,
					Referer:   p.baseURL + "/disk/home",
				}, &pcsResp); derr == nil && pcsResp.ErrorCode == 0 {
					return nil
				}
			}
			msg := pickErrMsg(resp.ErrMsg, resp.ErrMsgAlt, resp.ShowMsg)
			return fmt.Errorf("baidu: remote delete failed (errno=%d): %s", resp.Errno, RedactSecrets(msg))
		}
		return nil
	})
	return store.SafeDelete(ctx, receipt, accountID, taskID, deleter)
}

// RequestQR initiates a Baidu QR login session.
func (p *Provider) RequestQR(ctx context.Context) (QRSession, error) {
	endpoint := fmt.Sprintf("%s/v2/api/getqrcode?lp=pc&qrloginfrom=pc&apiver=v3&tt=%d&tpl=netdisk&gid=%s", p.passportURL, time.Now().UnixMilli(), p.qrVisitorID)
	var resp struct {
		Errno  int    `json:"errno"`
		Sign   string `json:"sign"`
		ImgURL string `json:"imgurl"`
	}
	if _, err := p.doJSONOpts(ctx, http.MethodGet, endpoint, nil, reqOptions{Client: p.qrClient}, &resp); err != nil {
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

// exchangeQRToken exchanges Baidu's one-time QR confirmation token (`v`) from /channel/unicast
// for a real BDUSS (+ STOKEN when available) session via /v3/login/main/qrbdusslogin.
func (p *Provider) exchangeQRToken(ctx context.Context, vToken string) (bduss, stoken, cookie string, err error) {
	client, jar := p.qrClient, p.qrClient.Jar

	nowMs := time.Now().UnixMilli()
	q := url.Values{}
	q.Set("v", strconv.FormatInt(nowMs, 10))
	q.Set("bduss", vToken)
	q.Set("u", p.baseURL+"/disk/home")
	q.Set("loginVersion", "v4")
	q.Set("qrcode", "1")
	q.Set("tpl", "netdisk")
	q.Set("apiver", "v3")
	q.Set("tt", strconv.FormatInt(nowMs, 10))
	q.Set("traceid", "")
	q.Set("alg", "v1")
	q.Set("time", strconv.FormatInt(time.Now().Unix(), 10))

	endpoint := fmt.Sprintf("%s/v3/login/main/qrbdusslogin?%s", p.passportURL, q.Encode())
	req, reqErr := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if reqErr != nil {
		return "", "", "", fmt.Errorf("baidu: build qrbdusslogin request: %s", RedactSecrets(reqErr.Error()))
	}
	req.Header.Set("User-Agent", p.webUserAgent)
	req.Header.Set("Referer", p.baseURL+"/")

	resp, doErr := client.Do(req)
	if doErr != nil {
		return "", "", "", fmt.Errorf("baidu: qrbdusslogin failed: %s", RedactSecrets(doErr.Error()))
	}
	defer resp.Body.Close()

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return "", "", "", &httpStatusError{Code: resp.StatusCode, URL: endpoint}
	}
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, maxJSONResponse))
	if readErr != nil {
		return "", "", "", fmt.Errorf("baidu: read qrbdusslogin body: %s", RedactSecrets(readErr.Error()))
	}

	cookieMap := map[string]string{}
	for _, c := range resp.Cookies() {
		if c != nil && c.Name != "" && c.Value != "" {
			cookieMap[c.Name] = c.Value
		}
	}
	if u, perr := url.Parse(endpoint); perr == nil {
		for _, c := range jar.Cookies(u) {
			if c != nil && c.Name != "" && c.Value != "" {
				cookieMap[c.Name] = c.Value
			}
		}
	}
	bduss = cookieMap["BDUSS"]
	stoken = cookieMap["STOKEN"]

	// Baidu qrbdusslogin may return single-quoted JS object notation or standard JSON.
	normalizedBody := bytes.ReplaceAll(raw, []byte("'"), []byte(`"`))
	var parsed struct {
		Code    json.RawMessage `json:"code"`
		ErrInfo struct {
			No  string `json:"no"`
			Msg string `json:"msg"`
		} `json:"errInfo"`
		Data struct {
			Session struct {
				BDUSS  string `json:"bduss"`
				SToken string `json:"stoken"`
			} `json:"session"`
		} `json:"data"`
	}
	if json.Unmarshal(normalizedBody, &parsed) == nil {
		if bduss == "" && parsed.Data.Session.BDUSS != "" {
			bduss = parsed.Data.Session.BDUSS
		}
		if stoken == "" && parsed.Data.Session.SToken != "" {
			stoken = parsed.Data.Session.SToken
		}
	}

	if bduss == "" {
		errMsg := pickErrMsg(parsed.ErrInfo.Msg)
		if parsed.ErrInfo.No != "" && parsed.ErrInfo.No != "0" {
			return "", "", "", fmt.Errorf("baidu: sign-in rejected (code=%s): %s", parsed.ErrInfo.No, RedactSecrets(errMsg))
		}
		return "", "", "", errors.New("baidu: qrbdusslogin did not return BDUSS cookie")
	}

	// Best-effort fetch of pan.baidu.com/disk/home to populate STOKEN cookie if not yet set.
	if stoken == "" {
		if baseU, perr := url.Parse(p.baseURL); perr == nil {
			jar.SetCookies(baseU, []*http.Cookie{{Name: "BDUSS", Value: bduss, Path: "/"}})
			homeReq, herr := http.NewRequestWithContext(ctx, http.MethodGet, p.baseURL+"/disk/home", nil)
			if herr == nil {
				homeReq.Header.Set("User-Agent", p.webUserAgent)
				homeReq.Header.Set("Referer", p.baseURL+"/")
				if homeResp, hdoErr := client.Do(homeReq); hdoErr == nil {
					_, _ = io.Copy(io.Discard, io.LimitReader(homeResp.Body, 4096))
					_ = homeResp.Body.Close()
					for _, c := range jar.Cookies(baseU) {
						if c != nil && c.Name != "" && c.Value != "" {
							cookieMap[c.Name] = c.Value
						}
					}
					if cookieMap["STOKEN"] != "" {
						stoken = cookieMap["STOKEN"]
					}
				}
			}
		}
	}

	cookieMap["BDUSS"] = bduss
	if stoken != "" {
		cookieMap["STOKEN"] = stoken
	}
	var parts []string
	parts = append(parts, "BDUSS="+bduss)
	if stoken != "" {
		parts = append(parts, "STOKEN="+stoken)
	}
	cookie = strings.Join(parts, "; ")
	return bduss, stoken, cookie, nil
}

// PollQR checks the status of a Baidu QR login session.
func (p *Provider) PollQR(ctx context.Context, sess QRSession) (QRPollResult, error) {
	if strings.TrimSpace(sess.Sign) == "" {
		return QRPollResult{Status: QRStatusFailed}, errors.New("baidu: QR session missing sign")
	}
	endpoint := fmt.Sprintf("%s/channel/unicast?channel_id=%s&gid=%s&tpl=netdisk&apiver=v3&tt=%d", p.passportURL, url.QueryEscape(sess.Sign), p.qrVisitorID, time.Now().UnixMilli())
	var resp struct {
		Errno       int    `json:"errno"`
		ChannelV    string `json:"channel_v"`
		Status      int    `json:"status"`
		BDUSS       string `json:"bduss"`
		Cookie      string `json:"cookie"`
		Description string `json:"msg"`
	}
	pollTimeout := p.qrPollTimeout
	if pollTimeout <= 0 {
		// Baidu answers a quiet poll after 30 seconds. Hanging up earlier can lose the
		// confirmation, which it sends only once.
		pollTimeout = 35 * time.Second
	}
	pollCtx, cancel := context.WithTimeout(ctx, pollTimeout)
	defer cancel()
	if _, err := p.doJSONOpts(pollCtx, http.MethodGet, endpoint, nil, reqOptions{Client: p.qrClient}, &resp); err != nil {
		if ctx.Err() == nil {
			var netErr net.Error
			lowerErr := strings.ToLower(err.Error())
			if errors.Is(pollCtx.Err(), context.DeadlineExceeded) ||
				errors.Is(err, context.DeadlineExceeded) ||
				(errors.As(err, &netErr) && netErr.Timeout()) ||
				strings.Contains(lowerErr, "context deadline exceeded") ||
				strings.Contains(lowerErr, "client.timeout") {
				return QRPollResult{Status: QRStatusWaiting, Message: "waiting for scan"}, nil
			}
		}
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
	stoken := ""
	cookie := resp.Cookie
	qrVToken := ""
	if resp.ChannelV != "" {
		var inner struct {
			Status int    `json:"status"`
			V      string `json:"v"`
			BDUSS  string `json:"bduss"`
			SToken string `json:"stoken"`
			Cookie string `json:"cookie"`
		}
		if err := json.Unmarshal([]byte(resp.ChannelV), &inner); err == nil {
			status = inner.Status
			if inner.BDUSS != "" {
				bduss = inner.BDUSS
			}
			if inner.SToken != "" {
				stoken = inner.SToken
			}
			if inner.V != "" {
				qrVToken = inner.V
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
		if bduss == "" && qrVToken != "" {
			exBDUSS, exSToken, exCookie, exErr := p.exchangeQRToken(ctx, qrVToken)
			if exErr != nil {
				return QRPollResult{Status: QRStatusFailed, Message: RedactSecrets(exErr.Error())}, exErr
			}
			bduss = exBDUSS
			stoken = exSToken
			if cookie == "" {
				cookie = exCookie
			}
		}
		if bduss != "" || cookie != "" {
			p.mu.Lock()
			if bduss != "" {
				p.bduss = bduss
			}
			if stoken != "" {
				p.stoken = stoken
			}
			if cookie != "" {
				p.cookie = cookie
			}
			p.mu.Unlock()
			return QRPollResult{Status: QRStatusConfirmed, BDUSS: bduss, SToken: stoken, Cookie: cookie, Message: "confirmed"}, nil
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
	// 1. Try real Baidu web-cookie loginStatus endpoint first.
	webEndpoint := fmt.Sprintf("%s/api/loginStatus?clienttype=0&app_id=250528&web=1", p.baseURL)
	var webResp struct {
		Errno     int    `json:"errno"`
		ShowMsg   string `json:"show_msg"`
		LoginInfo struct {
			UK          flexInt64 `json:"uk"`
			Username    string    `json:"username"`
			BaiduName   string    `json:"baidu_name"`
			VIPType     flexInt64 `json:"vip_type"`
			VIPIdentity flexInt64 `json:"vip_identity"`
		} `json:"login_info"`
	}
	_, webErr := p.doJSONOpts(ctx, http.MethodGet, webEndpoint, nil, reqOptions{
		Referer: p.baseURL + "/disk/home",
	}, &webResp)
	if webErr == nil {
		if webResp.Errno == -6 {
			return AccountInfo{}, ErrAuthRequired
		}
		if webResp.Errno == 0 {
			uk := int64(webResp.LoginInfo.UK)
			acctID := ""
			if uk > 0 {
				acctID = strconv.FormatInt(uk, 10)
				p.mu.Lock()
				if p.accountID == "" {
					p.accountID = acctID
				}
				p.mu.Unlock()
			} else {
				p.mu.RLock()
				acctID = p.accountID
				p.mu.RUnlock()
			}
			name := pickErrMsg(webResp.LoginInfo.Username, webResp.LoginInfo.BaiduName)
			vipType := int(webResp.LoginInfo.VIPType)
			if vipType == 0 && webResp.LoginInfo.VIPIdentity > 0 {
				vipType = int(webResp.LoginInfo.VIPIdentity)
			}
			return AccountInfo{
				AccountID: acctID,
				Username:  name,
				VIPType:   vipType,
				IsVIP:     vipType >= 1,
				IsSVIP:    vipType >= 2,
			}, nil
		}
		return AccountInfo{}, fmt.Errorf("baidu: account check failed (errno=%d): %s", webResp.Errno, RedactSecrets(webResp.ShowMsg))
	}
	var statusErr *httpStatusError
	if !errors.As(webErr, &statusErr) || (statusErr.Code != http.StatusNotFound && statusErr.Code != http.StatusBadRequest) {
		return AccountInfo{}, webErr
	}

	// 2. Fallback to xpan uinfo endpoint (OAuth / mock servers).
	endpoint := fmt.Sprintf("%s/rest/2.0/xpan/nas?method=uinfo", p.baseURL)
	var resp struct {
		Errno      int       `json:"errno"`
		UK         flexInt64 `json:"uk"`
		BaiduName  string    `json:"baidu_name"`
		NetdiskID  string    `json:"netdisk_name"`
		VIPType    flexInt64 `json:"vip_type"`
		TotalQuota flexInt64 `json:"total"`
		UsedQuota  flexInt64 `json:"used"`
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
	uk := int64(resp.UK)
	acctID := strconv.FormatInt(uk, 10)
	if uk == 0 {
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
	vipType := int(resp.VIPType)
	return AccountInfo{
		AccountID:  acctID,
		Username:   name,
		VIPType:    vipType,
		IsVIP:      vipType >= 1,
		IsSVIP:     vipType >= 2,
		TotalQuota: int64(resp.TotalQuota),
		UsedQuota:  int64(resp.UsedQuota),
	}, nil
}
