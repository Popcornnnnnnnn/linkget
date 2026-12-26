// Package pikpak implements a Clean-Room MIT PikPak share provider with
// anonymous-vs-OAuth eligibility classification, OAuth device/browser authorization,
// cryptographic staging transfer ownership via internal/staging, and GCID metadata.
package pikpak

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
	"strings"
	"time"

	"linkget-pan/internal/engine"
	"linkget-pan/internal/staging"
)

const (
	ProviderName             = "pikpak"
	DefaultAPIBaseURL        = "https://api-drive.mypikpak.com"
	DefaultAuthBaseURL       = "https://user.mypikpak.com"
	MaxAnonymousVideoSeconds = 120
	TrashQuotaWarning        = "Notice: moving a staged copy to PikPak cloud trash still consumes your account storage quota until cloud trash is emptied."
	maxAPIResponse           = 16 * 1024 * 1024
)

var (
	ErrInvalidShareURL = errors.New("pikpak: invalid share URL")
	ErrAuthRequired    = errors.New("pikpak: OAuth authorization required for this file")
	ErrAPIError        = errors.New("pikpak: API error")
)

type AccessMode string

const (
	AccessAnonymousDirect AccessMode = "anonymous_direct"
	AccessRequiresOAuth   AccessMode = "requires_oauth"
)

// ShareRef describes a parsed PikPak share link and optional passcode.
type ShareRef struct {
	ShareID  string `json:"share_id"`
	ParentID string `json:"parent_id,omitempty"`
	PassCode string `json:"-"`
}

// ShareItem represents a file or folder inside a PikPak share.
type ShareItem struct {
	ID              string              `json:"id"`
	ParentID        string              `json:"parent_id,omitempty"`
	Name            string              `json:"name"`
	Path            string              `json:"path"`
	IsDir           bool                `json:"is_dir"`
	Kind            string              `json:"kind"` // "image", "audio", "video", "file", "folder"
	MimeType        string              `json:"mime_type,omitempty"`
	Size            int64               `json:"size"`
	DurationSeconds int                 `json:"duration_seconds,omitempty"`
	GCID            string              `json:"gcid,omitempty"`
	DirectURL       string              `json:"direct_url,omitempty"`
	AccessMode      AccessMode          `json:"access_mode"`
	ChecksumSpec    engine.ChecksumSpec `json:"checksum_spec,omitempty"`
}

// DeviceAuthSession holds an OAuth device/browser authorization challenge (never stores passwords).
type DeviceAuthSession struct {
	DeviceCode      string    `json:"device_code"`
	UserCode        string    `json:"user_code"`
	VerificationURI string    `json:"verification_uri"`
	ExpiresAt       time.Time `json:"expires_at"`
	IntervalSeconds int       `json:"interval_seconds"`
}

// OAuthToken stores PikPak OAuth tokens without ever storing user passwords.
type OAuthToken struct {
	AccessToken  string    `json:"access_token"`
	RefreshToken string    `json:"refresh_token"`
	TokenType    string    `json:"token_type"`
	AccountID    string    `json:"account_id"`
	ExpiresAt    time.Time `json:"expires_at"`
}

// String redacts OAuth secrets so tokens never leak in logs.
func (t OAuthToken) String() string {
	return fmt.Sprintf("OAuthToken{account=%q, expires=%s, access=REDACTED, refresh=REDACTED}",
		t.AccountID, t.ExpiresAt.UTC().Format(time.RFC3339))
}

// OAuthPollResult describes a single poll of an OAuth device authorization flow.
type OAuthPollResult struct {
	Status string      `json:"status"` // "pending", "authorized", "expired", "denied"
	Token  *OAuthToken `json:"token,omitempty"`
}

// StagedTransfer describes a temporary cloud staging copy protected by a signed StagingReceipt.
type StagedTransfer struct {
	RemoteID     string                 `json:"remote_id"`
	RemotePath   string                 `json:"remote_path"`
	DownloadURL  string                 `json:"download_url"`
	GCID         string                 `json:"gcid,omitempty"`
	ChecksumSpec engine.ChecksumSpec    `json:"checksum_spec,omitempty"`
	Receipt      staging.StagingReceipt `json:"receipt"`
	QuotaWarning string                 `json:"quota_warning"`
}

// Client interacts with PikPak public share, OAuth device auth, and staging endpoints.
type Client struct {
	HTTPClient  *http.Client
	APIBaseURL  string
	AuthBaseURL string
	AccessToken string
	ClientID    string
}

// NewClient constructs a PikPak provider client.
func NewClient(httpClient *http.Client) *Client {
	if httpClient == nil {
		httpClient = &http.Client{Timeout: 30 * time.Second}
	}
	return &Client{
		HTTPClient:  httpClient,
		APIBaseURL:  DefaultAPIBaseURL,
		AuthBaseURL: DefaultAuthBaseURL,
	}
}

var (
	pikpakPasscodeRe = regexp.MustCompile(`(?i)(?:提取码|访问码|密码|pass_code|pwd|code)\s*[:：=]?\s*([A-Za-z0-9]{4,8})\b`)
	pikpakURLRe      = regexp.MustCompile(`https?://[^\s<>"']+`)
)

// ParseShareURL parses a PikPak share URL or share blurb with optional passcode.
func ParseShareURL(raw string) (ShareRef, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return ShareRef{}, fmt.Errorf("%w: empty input", ErrInvalidShareURL)
	}
	urlStr := trimmed
	if m := pikpakURLRe.FindString(trimmed); m != "" {
		urlStr = strings.TrimRight(m, ".,;!?。，；！？)")
	}
	u, err := url.Parse(urlStr)
	if err != nil {
		return ShareRef{}, fmt.Errorf("%w: %v", ErrInvalidShareURL, err)
	}
	host := strings.ToLower(strings.TrimPrefix(u.Hostname(), "www."))
	if host != "mypikpak.com" && !strings.HasSuffix(host, ".mypikpak.com") {
		return ShareRef{}, fmt.Errorf("%w: unsupported host %q", ErrInvalidShareURL, u.Hostname())
	}
	parts := strings.Split(strings.Trim(u.Path, "/"), "/")
	if len(parts) < 2 || parts[0] != "s" || parts[1] == "" {
		return ShareRef{}, fmt.Errorf("%w: expected /s/<share_id>", ErrInvalidShareURL)
	}
	ref := ShareRef{
		ShareID: parts[1],
	}
	if len(parts) >= 3 && parts[2] != "" {
		ref.ParentID = parts[2]
	}
	q := u.Query()
	for _, k := range []string{"pass_code", "pwd", "code"} {
		if v := strings.TrimSpace(q.Get(k)); v != "" {
			ref.PassCode = v
			break
		}
	}
	if ref.PassCode == "" {
		if m := pikpakPasscodeRe.FindStringSubmatch(trimmed); len(m) == 2 {
			ref.PassCode = m[1]
		}
	}
	return ref, nil
}

var (
	imageExts = map[string]bool{".jpg": true, ".jpeg": true, ".png": true, ".webp": true, ".gif": true, ".heic": true, ".avif": true}
	audioExts = map[string]bool{".mp3": true, ".m4a": true, ".aac": true, ".flac": true, ".wav": true, ".ogg": true, ".opus": true}
	videoExts = map[string]bool{".mp4": true, ".mkv": true, ".mov": true, ".webm": true, ".m4v": true, ".avi": true, ".ts": true}
)

func classifyKind(name, mimeType string, isDir bool) string {
	if isDir {
		return "folder"
	}
	m := strings.ToLower(strings.TrimSpace(mimeType))
	if strings.HasPrefix(m, "image/") {
		return "image"
	}
	if strings.HasPrefix(m, "audio/") {
		return "audio"
	}
	if strings.HasPrefix(m, "video/") {
		return "video"
	}
	ext := strings.ToLower(path.Ext(name))
	switch {
	case imageExts[ext]:
		return "image"
	case audioExts[ext]:
		return "audio"
	case videoExts[ext]:
		return "video"
	default:
		return "file"
	}
}

// ClassifyAccess determines whether an item can be downloaded directly without login
// (images, audio, or videos <= 120s) or requires OAuth authorization.
func ClassifyAccess(item ShareItem) AccessMode {
	if item.IsDir {
		return AccessAnonymousDirect
	}
	kind := item.Kind
	if kind == "" {
		kind = classifyKind(item.Name, item.MimeType, item.IsDir)
	}
	switch kind {
	case "image", "audio":
		return AccessAnonymousDirect
	case "video":
		if item.DurationSeconds > 0 && item.DurationSeconds <= MaxAnonymousVideoSeconds {
			return AccessAnonymousDirect
		}
		return AccessRequiresOAuth
	default:
		return AccessRequiresOAuth
	}
}

func (c *Client) doJSON(ctx context.Context, method, fullURL string, reqBody any, out any, requireAuth bool) error {
	if requireAuth && strings.TrimSpace(c.AccessToken) == "" {
		return ErrAuthRequired
	}
	var body io.Reader
	if reqBody != nil {
		raw, err := json.Marshal(reqBody)
		if err != nil {
			return err
		}
		body = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, method, fullURL, body)
	if err != nil {
		return err
	}
	if reqBody != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if tok := strings.TrimSpace(c.AccessToken); tok != "" {
		req.Header.Set("Authorization", "Bearer "+tok)
	}
	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return fmt.Errorf("pikpak: request failed: %w", err)
	}
	defer resp.Body.Close()

	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxAPIResponse+1))
	if err != nil {
		return fmt.Errorf("pikpak: read response: %w", err)
	}
	if len(raw) > maxAPIResponse {
		return fmt.Errorf("%w: response exceeded %d bytes", ErrAPIError, maxAPIResponse)
	}
	if resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden {
		return fmt.Errorf("%w: HTTP %d", ErrAuthRequired, resp.StatusCode)
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("%w: HTTP %d", ErrAPIError, resp.StatusCode)
	}
	if out != nil && len(raw) > 0 {
		if err := json.Unmarshal(raw, out); err != nil {
			return fmt.Errorf("%w: decode response: %v", ErrAPIError, err)
		}
	}
	return nil
}

type apiShareFile struct {
	ID              string `json:"id"`
	ParentID        string `json:"parent_id"`
	Name            string `json:"name"`
	Kind            string `json:"kind"` // "drive#folder" or "drive#file"
	MimeType        string `json:"mime_type"`
	Size            int64  `json:"size,string"`
	DurationSeconds int    `json:"duration_seconds"`
	Hash            string `json:"hash"` // PikPak GCID
	WebContentLink  string `json:"web_content_link"`
}

type apiShareListResponse struct {
	Files         []apiShareFile `json:"files"`
	NextPageToken string         `json:"next_page_token"`
}

// ListShare retrieves all paginated entries under parentID in a PikPak share.
func (c *Client) ListShare(ctx context.Context, shareID, passCode, parentID string) ([]ShareItem, error) {
	if strings.TrimSpace(shareID) == "" {
		return nil, fmt.Errorf("%w: empty share_id", ErrInvalidShareURL)
	}
	base := strings.TrimRight(c.APIBaseURL, "/")
	if base == "" {
		base = DefaultAPIBaseURL
	}

	items := make([]ShareItem, 0)
	pageToken := ""
	for page := 0; page < 100; page++ {
		q := url.Values{}
		q.Set("share_id", shareID)
		if passCode != "" {
			q.Set("pass_code_token", passCode)
		}
		if parentID != "" {
			q.Set("parent_id", parentID)
		}
		if pageToken != "" {
			q.Set("page_token", pageToken)
		}
		endpoint := base + "/drive/v1/share/detail?" + q.Encode()
		var resp apiShareListResponse
		if err := c.doJSON(ctx, http.MethodGet, endpoint, nil, &resp, false); err != nil {
			return nil, err
		}
		for _, f := range resp.Files {
			isDir := strings.EqualFold(f.Kind, "drive#folder")
			kind := classifyKind(f.Name, f.MimeType, isDir)
			item := ShareItem{
				ID:              f.ID,
				ParentID:        f.ParentID,
				Name:            f.Name,
				Path:            f.Name,
				IsDir:           isDir,
				Kind:            kind,
				MimeType:        f.MimeType,
				Size:            f.Size,
				DurationSeconds: f.DurationSeconds,
				GCID:            strings.ToLower(strings.TrimSpace(f.Hash)),
				DirectURL:       f.WebContentLink,
			}
			item.AccessMode = ClassifyAccess(item)
			if item.GCID != "" && !item.IsDir {
				item.ChecksumSpec = engine.ChecksumSpec{
					Algorithm: engine.AlgoGCID,
					Expected:  item.GCID,
				}
			}
			items = append(items, item)
		}
		if resp.NextPageToken == "" || resp.NextPageToken == pageToken {
			break
		}
		pageToken = resp.NextPageToken
	}
	return items, nil
}

// SearchShare recursively walks folders in a PikPak share and returns items matching keyword.
func (c *Client) SearchShare(ctx context.Context, shareID, passCode, keyword string) ([]ShareItem, error) {
	kw := strings.ToLower(strings.TrimSpace(keyword))
	visited := make(map[string]bool)
	results := make([]ShareItem, 0)

	var walk func(parentID, prefix string, depth int) error
	walk = func(parentID, prefix string, depth int) error {
		if depth > 16 {
			return nil
		}
		key := parentID
		if visited[key] {
			return nil
		}
		visited[key] = true

		entries, err := c.ListShare(ctx, shareID, passCode, parentID)
		if err != nil {
			return err
		}
		for _, item := range entries {
			if prefix != "" {
				item.Path = path.Clean(prefix + "/" + item.Name)
			}
			if kw == "" || strings.Contains(strings.ToLower(item.Name), kw) || strings.Contains(strings.ToLower(item.Path), kw) {
				results = append(results, item)
			}
			if item.IsDir {
				if err := walk(item.ID, item.Path, depth+1); err != nil {
					return err
				}
			}
		}
		return nil
	}

	if err := walk("", "", 0); err != nil {
		return nil, err
	}
	return results, nil
}

// StartDeviceAuth starts an OAuth device/browser authorization flow without passwords.
func (c *Client) StartDeviceAuth(ctx context.Context) (DeviceAuthSession, error) {
	base := strings.TrimRight(c.AuthBaseURL, "/")
	if base == "" {
		base = DefaultAuthBaseURL
	}
	var resp struct {
		DeviceCode      string `json:"device_code"`
		UserCode        string `json:"user_code"`
		VerificationURI string `json:"verification_uri"`
		ExpiresIn       int    `json:"expires_in"`
		Interval        int    `json:"interval"`
	}
	err := c.doJSON(ctx, http.MethodPost, base+"/v1/auth/device/code", map[string]any{
		"client_id": c.ClientID,
	}, &resp, false)
	if err != nil {
		return DeviceAuthSession{}, err
	}
	if resp.DeviceCode == "" || resp.VerificationURI == "" {
		return DeviceAuthSession{}, fmt.Errorf("%w: incomplete device auth response", ErrAPIError)
	}
	exp := resp.ExpiresIn
	if exp <= 0 {
		exp = 600
	}
	interval := resp.Interval
	if interval <= 0 {
		interval = 5
	}
	return DeviceAuthSession{
		DeviceCode:      resp.DeviceCode,
		UserCode:        resp.UserCode,
		VerificationURI: resp.VerificationURI,
		ExpiresAt:       time.Now().UTC().Add(time.Duration(exp) * time.Second),
		IntervalSeconds: interval,
	}, nil
}

// PollDeviceAuth polls the status of an OAuth device authorization session.
func (c *Client) PollDeviceAuth(ctx context.Context, deviceCode string) (OAuthPollResult, error) {
	if strings.TrimSpace(deviceCode) == "" {
		return OAuthPollResult{}, fmt.Errorf("%w: empty device code", ErrAPIError)
	}
	base := strings.TrimRight(c.AuthBaseURL, "/")
	if base == "" {
		base = DefaultAuthBaseURL
	}
	var resp struct {
		Status       string `json:"status"`
		AccessToken  string `json:"access_token"`
		RefreshToken string `json:"refresh_token"`
		TokenType    string `json:"token_type"`
		AccountID    string `json:"sub"`
		ExpiresIn    int    `json:"expires_in"`
	}
	err := c.doJSON(ctx, http.MethodPost, base+"/v1/auth/device/token", map[string]any{
		"client_id":   c.ClientID,
		"device_code": deviceCode,
	}, &resp, false)
	if err != nil {
		return OAuthPollResult{}, err
	}
	status := strings.ToLower(strings.TrimSpace(resp.Status))
	if status == "" && resp.AccessToken != "" {
		status = "authorized"
	}
	result := OAuthPollResult{Status: status}
	if status == "authorized" {
		exp := resp.ExpiresIn
		if exp <= 0 {
			exp = 7200
		}
		tok := &OAuthToken{
			AccessToken:  resp.AccessToken,
			RefreshToken: resp.RefreshToken,
			TokenType:    resp.TokenType,
			AccountID:    resp.AccountID,
			ExpiresAt:    time.Now().UTC().Add(time.Duration(exp) * time.Second),
		}
		result.Token = tok
		c.AccessToken = tok.AccessToken
	}
	return result, nil
}

// RefreshToken refreshes an OAuth access token using a refresh token.
func (c *Client) RefreshToken(ctx context.Context, refreshToken string) (*OAuthToken, error) {
	if strings.TrimSpace(refreshToken) == "" {
		return nil, ErrAuthRequired
	}
	base := strings.TrimRight(c.AuthBaseURL, "/")
	if base == "" {
		base = DefaultAuthBaseURL
	}
	var resp struct {
		AccessToken  string `json:"access_token"`
		RefreshToken string `json:"refresh_token"`
		TokenType    string `json:"token_type"`
		AccountID    string `json:"sub"`
		ExpiresIn    int    `json:"expires_in"`
	}
	err := c.doJSON(ctx, http.MethodPost, base+"/v1/auth/token", map[string]any{
		"grant_type":    "refresh_token",
		"client_id":     c.ClientID,
		"refresh_token": refreshToken,
	}, &resp, false)
	if err != nil {
		return nil, err
	}
	exp := resp.ExpiresIn
	if exp <= 0 {
		exp = 7200
	}
	tok := &OAuthToken{
		AccessToken:  resp.AccessToken,
		RefreshToken: resp.RefreshToken,
		TokenType:    resp.TokenType,
		AccountID:    resp.AccountID,
		ExpiresAt:    time.Now().UTC().Add(time.Duration(exp) * time.Second),
	}
	c.AccessToken = tok.AccessToken
	return tok, nil
}

// StageTransfer copies a PikPak share item into the task's cloud staging path and
// issues a signed immutable staging.StagingReceipt binding ownership to (accountID, taskID, remoteID).
func (c *Client) StageTransfer(
	ctx context.Context,
	accountID, taskID, shareID, passCode string,
	item ShareItem,
	store *staging.Store,
) (StagedTransfer, error) {
	if store == nil {
		return StagedTransfer{}, fmt.Errorf("%w: staging store is required", staging.ErrInvalidRequest)
	}
	if strings.TrimSpace(c.AccessToken) == "" {
		return StagedTransfer{}, ErrAuthRequired
	}
	safeName := path.Base(strings.ReplaceAll(item.Name, "\\", "/"))
	if safeName == "" || safeName == "." || safeName == ".." || safeName == "/" {
		safeName = item.ID
	}
	remotePath := staging.DefaultStagingPrefix + strings.TrimSpace(taskID) + "/" + safeName

	base := strings.TrimRight(c.APIBaseURL, "/")
	if base == "" {
		base = DefaultAPIBaseURL
	}
	var resp struct {
		RemoteID    string `json:"remote_id"`
		DownloadURL string `json:"download_url"`
		GCID        string `json:"gcid"`
	}
	copyCtx, cancel, err := staging.CopyContext(ctx)
	if err != nil {
		return StagedTransfer{}, err
	}
	defer cancel()
	err = c.doJSON(copyCtx, http.MethodPost, base+"/drive/v1/share/restore", map[string]any{
		"share_id":        shareID,
		"pass_code_token": passCode,
		"file_ids":        []string{item.ID},
		"target_path":     remotePath,
	}, &resp, true)
	if err != nil {
		return StagedTransfer{}, err
	}
	if resp.RemoteID == "" {
		return StagedTransfer{}, fmt.Errorf("%w: PikPak did not say which file is the temporary copy, so it stays in %s", ErrAPIError, path.Dir(remotePath))
	}

	receipt, err := store.Issue(staging.IssueRequest{
		Provider:   ProviderName,
		AccountID:  accountID,
		TaskID:     taskID,
		RemoteID:   resp.RemoteID,
		RemotePath: remotePath,
		SourceID:   item.ID,
	})
	if err != nil {
		return StagedTransfer{}, err
	}
	if resp.DownloadURL == "" {
		cctx, done := staging.CleanupContext()
		defer done()
		_, _ = c.CleanupStagedTransfer(cctx, receipt, accountID, taskID, store)
		return StagedTransfer{}, fmt.Errorf("%w: incomplete restore response", ErrAPIError)
	}

	gcid := strings.ToLower(strings.TrimSpace(resp.GCID))
	if gcid == "" {
		gcid = item.GCID
	}
	var spec engine.ChecksumSpec
	if gcid != "" {
		spec = engine.ChecksumSpec{
			Algorithm: engine.AlgoGCID,
			Expected:  gcid,
		}
	}
	return StagedTransfer{
		RemoteID:     resp.RemoteID,
		RemotePath:   receipt.RemotePath,
		DownloadURL:  resp.DownloadURL,
		GCID:         gcid,
		ChecksumSpec: spec,
		Receipt:      receipt,
		QuotaWarning: TrashQuotaWarning,
	}, nil
}

// CleanupStagedTransfer moves a staged PikPak cloud copy to trash ONLY after
// internal/staging.Store cryptographically proves ownership for (accountID, taskID).
// Returns TrashQuotaWarning so callers inform the user that cloud trash still uses quota.
func (c *Client) CleanupStagedTransfer(
	ctx context.Context,
	receipt staging.StagingReceipt,
	accountID, taskID string,
	store *staging.Store,
) (string, error) {
	if store == nil {
		return "", fmt.Errorf("%w: staging store is required", staging.ErrInvalidRequest)
	}
	base := strings.TrimRight(c.APIBaseURL, "/")
	if base == "" {
		base = DefaultAPIBaseURL
	}
	deleter := staging.RemoteDeleterFunc(func(dctx context.Context, provider, acctID, remoteID, remotePath string) error {
		return c.doJSON(dctx, http.MethodPost, base+"/drive/v1/files:batchTrash", map[string]any{
			"ids": []string{remoteID},
		}, nil, true)
	})
	if err := store.SafeDelete(ctx, receipt, accountID, taskID, deleter); err != nil {
		return "", err
	}
	return TrashQuotaWarning, nil
}
