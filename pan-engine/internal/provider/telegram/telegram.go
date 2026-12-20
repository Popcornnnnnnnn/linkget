package telegram

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	DefaultPageSize  = 100
	DefaultChunkSize = 512 * 1024
	DefaultLanes     = 4
	MaxLanes         = 8
	MaxFloodRetries  = 5
)

var (
	ErrMissingAPICredentials = errors.New("telegram: explicit api_id and api_hash are required (never bundled)")
	ErrInvalidLink           = errors.New("telegram: invalid Telegram link or target")
	ErrPrivateDMRefused      = errors.New("telegram: private 1:1 friend DMs are refused by read-only privacy policy")
	ErrNotAuthorized         = errors.New("telegram: session is not authorized")
	ErrUnsupportedMedia      = errors.New("telegram: message has no downloadable media")
)

// FloodWaitError represents a Telegram FLOOD_WAIT_X rate limit response.
type FloodWaitError struct {
	Seconds int
}

func (e *FloodWaitError) Error() string {
	return fmt.Sprintf("telegram: FLOOD_WAIT_%d", e.Seconds)
}

// IsFloodWait extracts the wait duration in seconds if err is a FloodWaitError.
func IsFloodWait(err error) (int, bool) {
	var fw *FloodWaitError
	if errors.As(err, &fw) && fw.Seconds > 0 {
		return fw.Seconds, true
	}
	return 0, false
}

// BuiltinAPIID and BuiltinAPIHash may optionally be injected at build time via:
//   -ldflags "-X linkget-pan/internal/provider/telegram.BuiltinAPIID=... -X linkget-pan/internal/provider/telegram.BuiltinAPIHash=..."
// They are ALWAYS empty in git (zero secrets committed).
var (
	BuiltinAPIID   = ""
	BuiltinAPIHash = ""
)

// APICredentials holds caller-supplied or build-injected Telegram API credentials.
type APICredentials struct {
	APIID   int
	APIHash string
}

// ResolveAPICredentials returns explicit credentials when provided, otherwise
// falls back to optional build-time injected BuiltinAPIID/BuiltinAPIHash.
func ResolveAPICredentials(explicit APICredentials) (APICredentials, error) {
	if explicit.APIID > 0 && strings.TrimSpace(explicit.APIHash) != "" {
		return APICredentials{
			APIID:   explicit.APIID,
			APIHash: strings.TrimSpace(explicit.APIHash),
		}, nil
	}
	if strings.TrimSpace(BuiltinAPIID) != "" && strings.TrimSpace(BuiltinAPIHash) != "" {
		id, err := strconv.Atoi(strings.TrimSpace(BuiltinAPIID))
		if err == nil && id > 0 {
			return APICredentials{
				APIID:   id,
				APIHash: strings.TrimSpace(BuiltinAPIHash),
			}, nil
		}
	}
	return APICredentials{}, ErrMissingAPICredentials
}

// HasBuiltinAPICredentials reports whether valid build-time credentials were injected.
func HasBuiltinAPICredentials() bool {
	_, err := ResolveAPICredentials(APICredentials{})
	return err == nil
}

// String redacts APIHash so credentials never leak in logs.
func (c APICredentials) String() string {
	return fmt.Sprintf("APICredentials{api_id=%d, api_hash=REDACTED}", c.APIID)
}

// Validate ensures explicit caller credentials were supplied.
func (c APICredentials) Validate() error {
	if c.APIID <= 0 || strings.TrimSpace(c.APIHash) == "" {
		return ErrMissingAPICredentials
	}
	return nil
}

// SessionStore persists opaque/encrypted Telegram session blobs.
type SessionStore interface {
	Load(ctx context.Context) ([]byte, error)
	Save(ctx context.Context, blob []byte) error
	Clear(ctx context.Context) error
}

// MemorySessionStore is a thread-safe in-memory SessionStore for tests.
type MemorySessionStore struct {
	mu   sync.RWMutex
	blob []byte
}

func (m *MemorySessionStore) Load(_ context.Context) ([]byte, error) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	if len(m.blob) == 0 {
		return nil, nil
	}
	cp := make([]byte, len(m.blob))
	copy(cp, m.blob)
	return cp, nil
}

func (m *MemorySessionStore) Save(_ context.Context, blob []byte) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	cp := make([]byte, len(blob))
	copy(cp, blob)
	m.blob = cp
	return nil
}

func (m *MemorySessionStore) Clear(_ context.Context) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.blob = nil
	return nil
}

// FileSessionStore persists an opaque session blob atomically with 0o600 permissions.
type FileSessionStore struct {
	Path string
	mu   sync.Mutex
}

func (f *FileSessionStore) Load(_ context.Context) ([]byte, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	b, err := os.ReadFile(f.Path)
	if os.IsNotExist(err) {
		return nil, nil
	}
	return b, err
}

func (f *FileSessionStore) Save(_ context.Context, blob []byte) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := os.MkdirAll(filepath.Dir(f.Path), 0o700); err != nil {
		return err
	}
	tmp := fmt.Sprintf("%s.tmp.%d", f.Path, time.Now().UnixNano())
	file, err := os.OpenFile(tmp, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	if _, err := file.Write(blob); err != nil {
		_ = file.Close()
		_ = os.Remove(tmp)
		return err
	}
	if err := file.Sync(); err != nil {
		_ = file.Close()
		_ = os.Remove(tmp)
		return err
	}
	if err := file.Close(); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	return os.Rename(tmp, f.Path)
}

func (f *FileSessionStore) Clear(_ context.Context) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	err := os.Remove(f.Path)
	if os.IsNotExist(err) {
		return nil
	}
	return err
}

type AuthState string

const (
	AuthWaiting    AuthState = "waiting"
	AuthNeedsCode  AuthState = "needs_code"
	AuthNeeds2FA   AuthState = "needs_2fa"
	AuthAuthorized AuthState = "authorized"
	AuthExpired    AuthState = "expired"
)

type QRLoginToken struct {
	Token     []byte    `json:"-"`
	LoginURL  string    `json:"login_url"`
	ExpiresAt time.Time `json:"expires_at"`
}

type PhoneCodeChallenge struct {
	Phone         string `json:"-"`
	PhoneCodeHash string `json:"-"`
}

type LinkKind string

const (
	LinkPublic         LinkKind = "public"
	LinkPrivateChannel LinkKind = "private_channel"
	LinkInvite         LinkKind = "invite"
	LinkSavedMessages  LinkKind = "saved_messages"
)

// LinkRef describes a parsed Telegram link or dialog specifier.
type LinkRef struct {
	Kind       LinkKind `json:"kind"`
	Username   string   `json:"username,omitempty"`
	InternalID int64    `json:"internal_id,omitempty"`
	MessageID  int64    `json:"message_id,omitempty"`
	InviteHash string   `json:"invite_hash,omitempty"`
	LikelyBot  bool     `json:"likely_bot,omitempty"`
}

// ParseLink parses t.me/<channel>, t.me/<channel>/<msg_id>, t.me/c/<id>/<msg_id>,
// t.me/+<invite>, t.me/joinchat/<invite>, t.me/<bot>, and `saved` / `me`.
func ParseLink(raw string) (LinkRef, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return LinkRef{}, fmt.Errorf("%w: empty target", ErrInvalidLink)
	}
	lower := strings.ToLower(trimmed)
	if lower == "saved" || lower == "me" || lower == "saved_messages" {
		return LinkRef{Kind: LinkSavedMessages}, nil
	}
	if !strings.Contains(trimmed, "://") && strings.HasPrefix(lower, "t.me/") {
		trimmed = "https://" + trimmed
	}
	u, err := url.Parse(trimmed)
	if err != nil {
		return LinkRef{}, fmt.Errorf("%w: %v", ErrInvalidLink, err)
	}
	host := strings.ToLower(strings.TrimPrefix(u.Hostname(), "www."))
	if host != "t.me" && host != "telegram.me" && host != "telegram.dog" {
		return LinkRef{}, fmt.Errorf("%w: unsupported host %q", ErrInvalidLink, u.Hostname())
	}

	parts := strings.Split(strings.Trim(u.Path, "/"), "/")
	if len(parts) == 0 || parts[0] == "" {
		return LinkRef{}, fmt.Errorf("%w: missing path", ErrInvalidLink)
	}
	first := parts[0]
	if strings.EqualFold(first, "saved") {
		return LinkRef{Kind: LinkSavedMessages}, nil
	}
	if strings.HasPrefix(first, "+") && len(first) > 1 {
		return LinkRef{Kind: LinkInvite, InviteHash: first[1:]}, nil
	}
	if strings.EqualFold(first, "joinchat") {
		if len(parts) < 2 || parts[1] == "" {
			return LinkRef{}, fmt.Errorf("%w: missing invite hash", ErrInvalidLink)
		}
		return LinkRef{Kind: LinkInvite, InviteHash: parts[1]}, nil
	}
	if strings.EqualFold(first, "c") {
		if len(parts) < 2 {
			return LinkRef{}, fmt.Errorf("%w: missing private channel ID", ErrInvalidLink)
		}
		chanID, err := strconv.ParseInt(parts[1], 10, 64)
		if err != nil || chanID <= 0 {
			return LinkRef{}, fmt.Errorf("%w: invalid channel ID %q", ErrInvalidLink, parts[1])
		}
		var msgID int64
		if len(parts) >= 3 && parts[2] != "" {
			msgID, err = strconv.ParseInt(parts[2], 10, 64)
			if err != nil || msgID <= 0 {
				return LinkRef{}, fmt.Errorf("%w: invalid message ID %q", ErrInvalidLink, parts[2])
			}
		}
		return LinkRef{Kind: LinkPrivateChannel, InternalID: chanID, MessageID: msgID}, nil
	}

	var msgID int64
	if len(parts) >= 2 && parts[1] != "" {
		msgID, err = strconv.ParseInt(parts[1], 10, 64)
		if err != nil || msgID <= 0 {
			return LinkRef{}, fmt.Errorf("%w: invalid message ID %q", ErrInvalidLink, parts[1])
		}
	}
	return LinkRef{
		Kind:       LinkPublic,
		Username:   first,
		MessageID:  msgID,
		LikelyBot:  strings.HasSuffix(strings.ToLower(first), "bot"),
	}, nil
}

type DialogKind string

const (
	DialogKindChannel   DialogKind = "channel"
	DialogKindGroup     DialogKind = "group"
	DialogKindBot       DialogKind = "bot"
	DialogKindSaved     DialogKind = "saved_messages"
	DialogKindPrivateDM DialogKind = "private_dm"
)

// DialogInfo describes a resolved Telegram dialog.
type DialogInfo struct {
	ID          int64      `json:"id"`
	AccessHash  int64      `json:"-"`
	Title       string     `json:"title"`
	Username    string     `json:"username,omitempty"`
	Kind        DialogKind `json:"kind"`
	NoForwards  bool       `json:"no_forwards"`
}

type MediaKind string

const (
	MediaKindVideo     MediaKind = "video"
	MediaKindAudio     MediaKind = "audio"
	MediaKindVoice     MediaKind = "voice"
	MediaKindVideoNote MediaKind = "video_note"
	MediaKindDocument  MediaKind = "document"
)

// FileLocation identifies a downloadable Telegram file for chunked transfer.
type FileLocation struct {
	FileID        string `json:"file_id"`
	DCID          int    `json:"dc_id"`
	AccessHash    int64  `json:"-"`
	FileReference []byte `json:"-"`
	ThumbSize     string `json:"thumb_size,omitempty"`
	MediaType     string `json:"media_type,omitempty"` // "document" or "photo"
	NumericID     int64  `json:"numeric_id,omitempty"`
	Size          int64  `json:"size"`
	NoForwards    bool   `json:"no_forwards"`
}

// Message represents a read-only Telegram message returned by MTProtoTransport.
type Message struct {
	ID              int64        `json:"id"`
	Date            time.Time    `json:"date"`
	Caption         string       `json:"caption,omitempty"`
	FileName        string       `json:"file_name,omitempty"`
	MimeType        string       `json:"mime_type,omitempty"`
	DurationSeconds int          `json:"duration_seconds,omitempty"`
	IsVoice         bool         `json:"is_voice,omitempty"`
	IsVideoNote     bool         `json:"is_video_note,omitempty"`
	HasMedia        bool         `json:"has_media"`
	File            FileLocation `json:"file,omitempty"`
}

// MediaItem is a classified, scan-ready Telegram media entry.
type MediaItem struct {
	MessageID         int64        `json:"message_id"`
	Date              time.Time    `json:"date"`
	Kind              MediaKind    `json:"kind"`
	FileName          string       `json:"file_name"`
	Caption           string       `json:"caption,omitempty"`
	MimeType          string       `json:"mime_type,omitempty"`
	DurationSeconds   int          `json:"duration_seconds,omitempty"`
	Size              int64        `json:"size"`
	NoForwards        bool         `json:"no_forwards"`
	AlreadyDownloaded bool         `json:"already_downloaded"`
	File              FileLocation `json:"file"`
}

// ClassifyMediaKind maps Telegram message metadata to video, audio, voice, video_note, or document.
func ClassifyMediaKind(msg Message) MediaKind {
	if msg.IsVoice {
		return MediaKindVoice
	}
	if msg.IsVideoNote {
		return MediaKindVideoNote
	}
	mime := strings.ToLower(strings.TrimSpace(msg.MimeType))
	if strings.HasPrefix(mime, "video/") {
		return MediaKindVideo
	}
	if strings.HasPrefix(mime, "audio/") {
		return MediaKindAudio
	}
	ext := strings.ToLower(filepath.Ext(msg.FileName))
	switch ext {
	case ".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi":
		return MediaKindVideo
	case ".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus", ".aac":
		return MediaKindAudio
	default:
		return MediaKindDocument
	}
}

// DialogLister is optionally implemented by MTProtoTransport implementations
// that support listing the user's channels, groups, bots, and Saved Messages.
type DialogLister interface {
	ListDialogs(ctx context.Context, limit int) ([]DialogInfo, error)
}

// MTProtoTransport abstracts the underlying read-only MTProto network session.
type MTProtoTransport interface {
	ExportQRLoginToken(ctx context.Context, apiID int, apiHash string) (QRLoginToken, error)
	CheckQRLogin(ctx context.Context, token []byte) (AuthState, []byte, error)
	SendPhoneCode(ctx context.Context, apiID int, apiHash, phone string) (PhoneCodeChallenge, error)
	SignInPhoneCode(ctx context.Context, phone, phoneCodeHash, code string) (AuthState, []byte, error)
	Check2FAPassword(ctx context.Context, password string) (AuthState, []byte, error)
	ResolveDialog(ctx context.Context, ref LinkRef) (DialogInfo, error)
	FetchMessages(ctx context.Context, dialog DialogInfo, offsetID int64, limit int) ([]Message, error)
	FetchFileChunk(ctx context.Context, loc FileLocation, offset int64, limit int) ([]byte, error)
}

// Client is a strictly read-only Telegram media provider (zero send/delete/mutation methods).
type Client struct {
	Creds     APICredentials
	Transport MTProtoTransport
	Sessions  SessionStore
	Dialer    *IPv4Dialer
	WaitFunc  func(ctx context.Context, d time.Duration) error

	mu    sync.RWMutex
	state AuthState
}

// NewClient constructs a read-only Telegram media client requiring explicit API credentials.
func NewClient(creds APICredentials, transport MTProtoTransport, sessions SessionStore, dialer *IPv4Dialer) (*Client, error) {
	if err := creds.Validate(); err != nil {
		return nil, err
	}
	if transport == nil {
		return nil, errors.New("telegram: MTProtoTransport is required")
	}
	if dialer == nil {
		dialer = NewIPv4Dialer(DialConfig{})
	}
	return &Client{
		Creds:     creds,
		Transport: transport,
		Sessions:  sessions,
		Dialer:    dialer,
		WaitFunc:  defaultWait,
		state:     AuthWaiting,
	}, nil
}

func defaultWait(ctx context.Context, d time.Duration) error {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-t.C:
		return nil
	}
}

func (c *Client) waitFlood(ctx context.Context, seconds int) error {
	waitFn := c.WaitFunc
	if waitFn == nil {
		waitFn = defaultWait
	}
	if seconds < 1 {
		seconds = 1
	}
	return waitFn(ctx, time.Duration(seconds)*time.Second)
}

func (c *Client) setState(st AuthState) {
	c.mu.Lock()
	c.state = st
	c.mu.Unlock()
}

// AuthState returns the current login state.
func (c *Client) AuthState() AuthState {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.state
}

// StartQRLogin initiates QR-code login without bundling credentials.
func (c *Client) StartQRLogin(ctx context.Context) (QRLoginToken, error) {
	if err := c.Creds.Validate(); err != nil {
		return QRLoginToken{}, err
	}
	tok, err := c.Transport.ExportQRLoginToken(ctx, c.Creds.APIID, c.Creds.APIHash)
	if err != nil {
		return QRLoginToken{}, err
	}
	c.setState(AuthWaiting)
	return tok, nil
}

// PollQRLogin checks QR login progress and persists the opaque session blob when authorized.
func (c *Client) PollQRLogin(ctx context.Context, tok QRLoginToken) (AuthState, error) {
	if !tok.ExpiresAt.IsZero() && time.Now().UTC().After(tok.ExpiresAt) {
		c.setState(AuthExpired)
		return AuthExpired, nil
	}
	st, blob, err := c.Transport.CheckQRLogin(ctx, tok.Token)
	if err != nil {
		return c.AuthState(), err
	}
	c.setState(st)
	if st == AuthAuthorized && c.Sessions != nil && len(blob) > 0 {
		if err := c.Sessions.Save(ctx, blob); err != nil {
			return st, err
		}
	}
	return st, nil
}

// StartPhoneLogin sends a login code to phone.
func (c *Client) StartPhoneLogin(ctx context.Context, phone string) (PhoneCodeChallenge, error) {
	if err := c.Creds.Validate(); err != nil {
		return PhoneCodeChallenge{}, err
	}
	ch, err := c.Transport.SendPhoneCode(ctx, c.Creds.APIID, c.Creds.APIHash, strings.TrimSpace(phone))
	if err != nil {
		return PhoneCodeChallenge{}, err
	}
	c.setState(AuthNeedsCode)
	return ch, nil
}

// SubmitPhoneCode completes phone-code login (transitioning to AuthNeeds2FA or AuthAuthorized).
func (c *Client) SubmitPhoneCode(ctx context.Context, challenge PhoneCodeChallenge, code string) (AuthState, error) {
	st, blob, err := c.Transport.SignInPhoneCode(ctx, challenge.Phone, challenge.PhoneCodeHash, strings.TrimSpace(code))
	if err != nil {
		return c.AuthState(), err
	}
	c.setState(st)
	if st == AuthAuthorized && c.Sessions != nil && len(blob) > 0 {
		if err := c.Sessions.Save(ctx, blob); err != nil {
			return st, err
		}
	}
	return st, nil
}

// Submit2FAPassword completes 2FA SRP verification and persists the session blob on success.
func (c *Client) Submit2FAPassword(ctx context.Context, password string) (AuthState, error) {
	st, blob, err := c.Transport.Check2FAPassword(ctx, password)
	if err != nil {
		return c.AuthState(), err
	}
	c.setState(st)
	if st == AuthAuthorized && c.Sessions != nil && len(blob) > 0 {
		if err := c.Sessions.Save(ctx, blob); err != nil {
			return st, err
		}
	}
	return st, nil
}

// ResolveDialog resolves a parsed Telegram link and enforces the read-only privacy policy
// (refusing private 1:1 friend DMs with ErrPrivateDMRefused).
func (c *Client) ResolveDialog(ctx context.Context, ref LinkRef) (DialogInfo, error) {
	info, err := c.Transport.ResolveDialog(ctx, ref)
	if err != nil {
		return DialogInfo{}, err
	}
	if info.Kind == DialogKindPrivateDM {
		return DialogInfo{}, ErrPrivateDMRefused
	}
	return info, nil
}

// ListDialogs lists the user's dialogs (channels, groups, bots, Saved Messages),
// strictly filtering out all private 1:1 friend DMs.
func (c *Client) ListDialogs(ctx context.Context, limit int) ([]DialogInfo, error) {
	lister, ok := c.Transport.(DialogLister)
	if !ok {
		return nil, errors.New("telegram: transport does not support dialog listing")
	}
	if limit <= 0 {
		limit = DefaultPageSize
	}
	var raw []DialogInfo
	var err error
	for attempt := 0; attempt <= MaxFloodRetries; attempt++ {
		raw, err = lister.ListDialogs(ctx, limit)
		if err == nil {
			break
		}
		secs, isFW := IsFloodWait(err)
		if !isFW || attempt == MaxFloodRetries {
			return nil, err
		}
		if werr := c.waitFlood(ctx, secs); werr != nil {
			return nil, werr
		}
	}
	out := make([]DialogInfo, 0, len(raw))
	for _, d := range raw {
		if d.Kind == DialogKindPrivateDM {
			continue
		}
		out = append(out, d)
	}
	return out, nil
}

// ScanOptions controls paginated Telegram media scanning.
type ScanOptions struct {
	PageSize     int
	MaxPages     int // 0 = full scan until end of history
	Keyword      string
	Kinds        []MediaKind
	IsDownloaded func(msgID int64, fileID string) bool
}

// ScanMedia scans a resolved Telegram dialog (100 messages/page by default),
// classifying media types, applying filters, marking already-downloaded items,
// and respecting FLOOD_WAIT backoffs and context cancellation.
func (c *Client) ScanMedia(ctx context.Context, dialog DialogInfo, opts ScanOptions) ([]MediaItem, error) {
	if dialog.Kind == DialogKindPrivateDM {
		return nil, ErrPrivateDMRefused
	}
	pageSize := opts.PageSize
	if pageSize <= 0 || pageSize > DefaultPageSize {
		pageSize = DefaultPageSize
	}
	kw := strings.ToLower(strings.TrimSpace(opts.Keyword))
	kindFilter := make(map[MediaKind]bool, len(opts.Kinds))
	for _, k := range opts.Kinds {
		kindFilter[k] = true
	}

	results := make([]MediaItem, 0)
	var offsetID int64
	pages := 0

	for {
		if err := ctx.Err(); err != nil {
			return results, err
		}
		if opts.MaxPages > 0 && pages >= opts.MaxPages {
			break
		}

		var msgs []Message
		var err error
		for attempt := 0; attempt <= MaxFloodRetries; attempt++ {
			msgs, err = c.Transport.FetchMessages(ctx, dialog, offsetID, pageSize)
			if err == nil {
				break
			}
			secs, isFW := IsFloodWait(err)
			if !isFW || attempt == MaxFloodRetries {
				return results, err
			}
			if werr := c.waitFlood(ctx, secs); werr != nil {
				return results, werr
			}
		}
		pages++
		if len(msgs) == 0 {
			break
		}

		minID := msgs[0].ID
		for _, m := range msgs {
			if m.ID < minID {
				minID = m.ID
			}
			if !m.HasMedia {
				continue
			}
			kind := ClassifyMediaKind(m)
			if len(kindFilter) > 0 && !kindFilter[kind] {
				continue
			}
			name := strings.TrimSpace(m.FileName)
			if name == "" {
				name = fmt.Sprintf("msg_%d", m.ID)
			}
			if kw != "" {
				haystack := strings.ToLower(name + " " + m.Caption + " " + m.MimeType)
				if !strings.Contains(haystack, kw) {
					continue
				}
			}
			already := false
			if opts.IsDownloaded != nil {
				already = opts.IsDownloaded(m.ID, m.File.FileID)
			}
			loc := m.File
			loc.NoForwards = loc.NoForwards || dialog.NoForwards
			results = append(results, MediaItem{
				MessageID:         m.ID,
				Date:              m.Date,
				Kind:              kind,
				FileName:          name,
				Caption:           m.Caption,
				MimeType:          m.MimeType,
				DurationSeconds:   m.DurationSeconds,
				Size:              loc.Size,
				NoForwards:        loc.NoForwards,
				AlreadyDownloaded: already,
				File:              loc,
			})
		}

		if len(msgs) < pageSize || minID <= 1 || (offsetID != 0 && minID >= offsetID) {
			break
		}
		offsetID = minID
	}
	return results, nil
}

// DownloadOptions configures multi-lane resumable Telegram media downloads.
type DownloadOptions struct {
	Lanes      int // clamped to [1..8]
	ChunkSize  int // default 512 KiB
	OnProgress func(downloaded, total int64)
}

// DownloadResult summarizes a completed Telegram media download.
type DownloadResult struct {
	OutputPath    string `json:"output_path"`
	BytesWritten  int64  `json:"bytes_written"`
	SHA256        string `json:"sha256"`
	ResumedChunks int    `json:"resumed_chunks"`
	TotalChunks   int    `json:"total_chunks"`
}

type chunkResumeState struct {
	FileID    string `json:"file_id"`
	TotalSize int64  `json:"total_size"`
	ChunkSize int    `json:"chunk_size"`
	Completed []bool `json:"completed"`
}

func saveResumeState(statePath string, st chunkResumeState) error {
	raw, err := json.Marshal(st)
	if err != nil {
		return err
	}
	tmp := fmt.Sprintf("%s.tmp.%d.%d", statePath, os.Getpid(), time.Now().UnixNano())
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	if _, err := f.Write(raw); err != nil {
		_ = f.Close()
		_ = os.Remove(tmp)
		return err
	}
	if err := f.Sync(); err != nil {
		_ = f.Close()
		_ = os.Remove(tmp)
		return err
	}
	if err := f.Close(); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	return os.Rename(tmp, statePath)
}

// DownloadMedia downloads a Telegram media file using up to 8 concurrent lanes with
// durable chunk-bitmap resume (.part + .tgpart.json), FLOOD_WAIT backoff, and support
// for protected/noforwards channels.
func (c *Client) DownloadMedia(ctx context.Context, item MediaItem, dstPath string, opts DownloadOptions) (DownloadResult, error) {
	if item.File.FileID == "" || item.File.Size <= 0 {
		return DownloadResult{}, ErrUnsupportedMedia
	}
	lanes := opts.Lanes
	if lanes <= 0 {
		lanes = DefaultLanes
	}
	if lanes > MaxLanes {
		lanes = MaxLanes
	}
	chunkSize := opts.ChunkSize
	if chunkSize <= 0 {
		chunkSize = DefaultChunkSize
	}

	if err := os.MkdirAll(filepath.Dir(dstPath), 0o700); err != nil {
		return DownloadResult{}, err
	}

	totalSize := item.File.Size
	totalChunks := int((totalSize + int64(chunkSize) - 1) / int64(chunkSize))
	partPath := dstPath + ".part"
	statePath := dstPath + ".tgpart.json"

	state := chunkResumeState{
		FileID:    item.File.FileID,
		TotalSize: totalSize,
		ChunkSize: chunkSize,
		Completed: make([]bool, totalChunks),
	}

	resumedChunks := 0
	var alreadyBytes int64
	if raw, err := os.ReadFile(statePath); err == nil {
		var prev chunkResumeState
		if json.Unmarshal(raw, &prev) == nil &&
			prev.FileID == item.File.FileID &&
			prev.TotalSize == totalSize &&
			prev.ChunkSize == chunkSize &&
			len(prev.Completed) == totalChunks {
			if info, serr := os.Stat(partPath); serr == nil && info.Size() == totalSize {
				state.Completed = prev.Completed
				for idx, done := range state.Completed {
					if done {
						resumedChunks++
						alreadyBytes += chunkLength(idx, chunkSize, totalSize)
					}
				}
			}
		}
	}

	f, err := os.OpenFile(partPath, os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return DownloadResult{}, err
	}
	if info, err := f.Stat(); err != nil || info.Size() != totalSize {
		if err := f.Truncate(totalSize); err != nil {
			_ = f.Close()
			return DownloadResult{}, err
		}
	}

	pending := make(chan int, totalChunks)
	for i, done := range state.Completed {
		if !done {
			pending <- i
		}
	}
	close(pending)

	dlCtx, cancel := context.WithCancel(ctx)
	defer cancel()

	var (
		mu         sync.Mutex
		downloaded = alreadyBytes
		firstErr   error
		wg         sync.WaitGroup
	)
	recordErr := func(err error) {
		mu.Lock()
		if firstErr == nil {
			firstErr = err
			cancel()
		}
		mu.Unlock()
	}

	workerCount := lanes
	if totalChunks < workerCount {
		workerCount = totalChunks
	}
	if workerCount < 1 {
		workerCount = 1
	}

	for w := 0; w < workerCount; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for idx := range pending {
				if dlCtx.Err() != nil {
					return
				}
				offset := int64(idx) * int64(chunkSize)
				wantLen := int(chunkLength(idx, chunkSize, totalSize))

				var data []byte
				var cerr error
				for attempt := 0; attempt <= MaxFloodRetries; attempt++ {
					data, cerr = c.Transport.FetchFileChunk(dlCtx, item.File, offset, wantLen)
					if cerr == nil {
						break
					}
					secs, isFW := IsFloodWait(cerr)
					if !isFW || attempt == MaxFloodRetries {
						recordErr(cerr)
						return
					}
					if werr := c.waitFlood(dlCtx, secs); werr != nil {
						recordErr(werr)
						return
					}
				}
				if len(data) != wantLen {
					recordErr(fmt.Errorf("telegram: short chunk %d: got %d bytes, want %d", idx, len(data), wantLen))
					return
				}
				if _, werr := f.WriteAt(data, offset); werr != nil {
					recordErr(werr)
					return
				}

				mu.Lock()
				state.Completed[idx] = true
				downloaded += int64(len(data))
				curDownloaded := downloaded
				_ = saveResumeState(statePath, state)
				mu.Unlock()

				if opts.OnProgress != nil {
					opts.OnProgress(curDownloaded, totalSize)
				}
			}
		}()
	}

	wg.Wait()
	if err := f.Sync(); err != nil && firstErr == nil {
		firstErr = err
	}
	if err := f.Close(); err != nil && firstErr == nil {
		firstErr = err
	}
	if firstErr != nil {
		return DownloadResult{}, firstErr
	}
	if err := ctx.Err(); err != nil {
		return DownloadResult{}, err
	}

	// Verify all chunks completed before atomic finalization.
	for i, done := range state.Completed {
		if !done {
			return DownloadResult{}, fmt.Errorf("telegram: incomplete chunk %d", i)
		}
	}

	sum, err := fileSHA256(partPath)
	if err != nil {
		return DownloadResult{}, err
	}
	if err := os.Rename(partPath, dstPath); err != nil {
		return DownloadResult{}, err
	}
	_ = os.Remove(statePath)

	return DownloadResult{
		OutputPath:    dstPath,
		BytesWritten:  totalSize,
		SHA256:        sum,
		ResumedChunks: resumedChunks,
		TotalChunks:   totalChunks,
	}, nil
}

func chunkLength(idx, chunkSize int, totalSize int64) int64 {
	start := int64(idx) * int64(chunkSize)
	rem := totalSize - start
	if rem > int64(chunkSize) {
		return int64(chunkSize)
	}
	return rem
}

func fileSHA256(p string) (string, error) {
	f, err := os.Open(p)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}
