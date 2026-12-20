package telegram

import (
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"math"
	"strconv"
	"strings"
	"sync"
	"time"

	gotdsess "github.com/gotd/td/session"
	gotdtg "github.com/gotd/td/telegram"
	gotdauth "github.com/gotd/td/telegram/auth"
	gotddcs "github.com/gotd/td/telegram/dcs"
	"github.com/gotd/td/tg"
	"github.com/gotd/td/tgerr"
)

// GotdConfig configures a real MTProto GotdTransport backed by github.com/gotd/td (MIT).
type GotdConfig struct {
	Creds    APICredentials
	Sessions SessionStore
	Dialer   *IPv4Dialer
	DC       int
}

// gotdSessionStorage bridges LinkGet's SessionStore to gotd/td's session.Storage.
type gotdSessionStorage struct {
	store SessionStore
	mu    sync.RWMutex
	mem   []byte
}

func newGotdSessionStorage(store SessionStore) *gotdSessionStorage {
	return &gotdSessionStorage{store: store}
}

func (s *gotdSessionStorage) LoadSession(ctx context.Context) ([]byte, error) {
	if s.store != nil {
		b, err := s.store.Load(ctx)
		if err != nil {
			return nil, err
		}
		if len(b) > 0 {
			s.mu.Lock()
			s.mem = append([]byte(nil), b...)
			s.mu.Unlock()
			return b, nil
		}
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	if len(s.mem) == 0 {
		return nil, gotdsess.ErrNotFound
	}
	cp := make([]byte, len(s.mem))
	copy(cp, s.mem)
	return cp, nil
}

func (s *gotdSessionStorage) StoreSession(ctx context.Context, data []byte) error {
	cp := make([]byte, len(data))
	copy(cp, data)
	s.mu.Lock()
	s.mem = cp
	s.mu.Unlock()
	if s.store != nil {
		return s.store.Save(ctx, cp)
	}
	return nil
}

func (s *gotdSessionStorage) LatestBytes(ctx context.Context) []byte {
	s.mu.RLock()
	if len(s.mem) > 0 {
		cp := make([]byte, len(s.mem))
		copy(cp, s.mem)
		s.mu.RUnlock()
		return cp
	}
	s.mu.RUnlock()
	if s.store != nil {
		if b, err := s.store.Load(ctx); err == nil && len(b) > 0 {
			return b
		}
	}
	return nil
}

// GotdTransport implements MTProtoTransport and DialogLister using github.com/gotd/td
// with strict IPv4-only dialing and strictly read-only operations (zero send/delete RPCs).
type GotdTransport struct {
	creds    APICredentials
	dialer   *IPv4Dialer
	storage  *gotdSessionStorage
	dc       int
	mu       sync.Mutex
	client   *gotdtg.Client
	filePool map[int]tg.Invoker
}

// NewGotdTransport creates a read-only gotd/td MTProto transport.
// Credentials fall back to optional build-time BuiltinAPIID/BuiltinAPIHash if explicit creds are empty.
func NewGotdTransport(cfg GotdConfig) (*GotdTransport, error) {
	creds, err := ResolveAPICredentials(cfg.Creds)
	if err != nil {
		return nil, err
	}
	dialer := cfg.Dialer
	if dialer == nil {
		dialer = NewIPv4Dialer(DialConfig{})
	}
	return &GotdTransport{
		creds:    creds,
		dialer:   dialer,
		storage:  newGotdSessionStorage(cfg.Sessions),
		dc:       cfg.DC,
		filePool: make(map[int]tg.Invoker),
	}, nil
}

// Credentials returns the resolved (user-supplied or build-injected) API credentials.
func (g *GotdTransport) Credentials() APICredentials {
	return g.creds
}

// BuildGotdOptions builds the gotd/td telegram.Options enforcing IPv4-only dialing and no-updates mode.
func (g *GotdTransport) BuildGotdOptions() gotdtg.Options {
	opts := gotdtg.Options{
		SessionStorage: g.storage,
		NoUpdates:      true,
		Resolver: gotddcs.Plain(gotddcs.PlainOptions{
			Dial:       g.dialer.DialContext,
			Network:    "tcp4",
			PreferIPv6: false,
		}),
	}
	if g.dc > 0 {
		opts.DC = g.dc
	}
	return opts
}

// Connect establishes the underlying MTProto connection lazily.
func (g *GotdTransport) Connect(ctx context.Context) error {
	g.mu.Lock()
	defer g.mu.Unlock()
	if g.client != nil {
		return nil
	}
	cl, err := gotdtg.Connect(ctx, g.creds.APIID, g.creds.APIHash, g.BuildGotdOptions())
	if err != nil {
		return wrapTelegramError(err)
	}
	g.client = cl
	return nil
}

// Close shuts down the MTProto client cleanly.
func (g *GotdTransport) Close() error {
	g.mu.Lock()
	cl := g.client
	g.client = nil
	g.filePool = make(map[int]tg.Invoker)
	g.mu.Unlock()
	if cl != nil {
		return cl.Close()
	}
	return nil
}

func (g *GotdTransport) ensureClient(ctx context.Context) (*gotdtg.Client, error) {
	if err := g.Connect(ctx); err != nil {
		return nil, err
	}
	g.mu.Lock()
	cl := g.client
	g.mu.Unlock()
	if cl == nil {
		return nil, errors.New("telegram: MTProto client not connected")
	}
	return cl, nil
}

func wrapTelegramError(err error) error {
	if err == nil {
		return nil
	}
	if d, ok := tgerr.AsFloodWait(err); ok {
		secs := int(math.Ceil(d.Seconds()))
		if secs < 1 {
			secs = 1
		}
		return &FloodWaitError{Seconds: secs}
	}
	if tgerr.Is(err, "AUTH_KEY_UNREGISTERED") || tgerr.Is(err, "SESSION_REVOKED") || tgerr.Is(err, "USER_DEACTIVATED") {
		return fmt.Errorf("%w: %v", ErrNotAuthorized, err)
	}
	return err
}

// ExportQRLoginToken invokes auth.exportLoginToken and returns a tg://login?token=... QR payload.
func (g *GotdTransport) ExportQRLoginToken(ctx context.Context, apiID int, apiHash string) (QRLoginToken, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return QRLoginToken{}, err
	}
	if apiID <= 0 || strings.TrimSpace(apiHash) == "" {
		apiID = g.creds.APIID
		apiHash = g.creds.APIHash
	}
	res, err := cl.API().AuthExportLoginToken(ctx, &tg.AuthExportLoginTokenRequest{
		APIID:   apiID,
		APIHash: apiHash,
	})
	if err != nil {
		return QRLoginToken{}, wrapTelegramError(err)
	}
	switch v := res.(type) {
	case *tg.AuthLoginToken:
		return QRLoginToken{
			Token:     append([]byte(nil), v.Token...),
			LoginURL:  "tg://login?token=" + base64.RawURLEncoding.EncodeToString(v.Token),
			ExpiresAt: time.Unix(int64(v.Expires), 0).UTC(),
		}, nil
	case *tg.AuthLoginTokenMigrateTo:
		if err := cl.MigrateTo(ctx, v.DCID); err != nil {
			return QRLoginToken{}, wrapTelegramError(err)
		}
		imp, err := cl.API().AuthImportLoginToken(ctx, v.Token)
		if err != nil {
			return QRLoginToken{}, wrapTelegramError(err)
		}
		if tok, ok := imp.(*tg.AuthLoginToken); ok {
			return QRLoginToken{
				Token:     append([]byte(nil), tok.Token...),
				LoginURL:  "tg://login?token=" + base64.RawURLEncoding.EncodeToString(tok.Token),
				ExpiresAt: time.Unix(int64(tok.Expires), 0).UTC(),
			}, nil
		}
		return QRLoginToken{
			Token:     append([]byte(nil), v.Token...),
			LoginURL:  "tg://login?token=" + base64.RawURLEncoding.EncodeToString(v.Token),
			ExpiresAt: time.Now().UTC().Add(30 * time.Second),
		}, nil
	case *tg.AuthLoginTokenSuccess:
		return QRLoginToken{
			Token:     []byte("authorized"),
			LoginURL:  "tg://login?token=authorized",
			ExpiresAt: time.Now().UTC().Add(time.Minute),
		}, nil
	default:
		return QRLoginToken{}, fmt.Errorf("telegram: unexpected exportLoginToken response %T", res)
	}
}

// CheckQRLogin polls Telegram QR login authorization status (handling DC migration and 2FA).
func (g *GotdTransport) CheckQRLogin(ctx context.Context, _ []byte) (AuthState, []byte, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return AuthWaiting, nil, err
	}
	res, err := cl.API().AuthExportLoginToken(ctx, &tg.AuthExportLoginTokenRequest{
		APIID:   g.creds.APIID,
		APIHash: g.creds.APIHash,
	})
	if err != nil {
		if tgerr.Is(err, "SESSION_PASSWORD_NEEDED") {
			return AuthNeeds2FA, nil, nil
		}
		return AuthWaiting, nil, wrapTelegramError(err)
	}
	switch v := res.(type) {
	case *tg.AuthLoginToken:
		return AuthWaiting, nil, nil
	case *tg.AuthLoginTokenMigrateTo:
		if err := cl.MigrateTo(ctx, v.DCID); err != nil {
			return AuthWaiting, nil, wrapTelegramError(err)
		}
		imp, err := cl.API().AuthImportLoginToken(ctx, v.Token)
		if err != nil {
			if tgerr.Is(err, "SESSION_PASSWORD_NEEDED") {
				return AuthNeeds2FA, nil, nil
			}
			return AuthWaiting, nil, wrapTelegramError(err)
		}
		if _, ok := imp.(*tg.AuthLoginTokenSuccess); ok {
			return AuthAuthorized, g.storage.LatestBytes(ctx), nil
		}
		return AuthWaiting, nil, nil
	case *tg.AuthLoginTokenSuccess:
		return AuthAuthorized, g.storage.LatestBytes(ctx), nil
	default:
		return AuthWaiting, nil, fmt.Errorf("telegram: unexpected login token poll response %T", res)
	}
}

// SendPhoneCode requests a Telegram login code for phone.
func (g *GotdTransport) SendPhoneCode(ctx context.Context, _ int, _ string, phone string) (PhoneCodeChallenge, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return PhoneCodeChallenge{}, err
	}
	sent, err := cl.Auth().SendCode(ctx, phone, gotdauth.SendCodeOptions{})
	if err != nil {
		return PhoneCodeChallenge{}, wrapTelegramError(err)
	}
	switch v := sent.(type) {
	case *tg.AuthSentCode:
		return PhoneCodeChallenge{
			Phone:         phone,
			PhoneCodeHash: v.PhoneCodeHash,
		}, nil
	case *tg.AuthSentCodeSuccess:
		return PhoneCodeChallenge{Phone: phone}, nil
	default:
		return PhoneCodeChallenge{}, fmt.Errorf("telegram: unexpected sendCode response %T", sent)
	}
}

// SignInPhoneCode verifies a phone login code, returning AuthNeeds2FA if 2FA SRP is required.
func (g *GotdTransport) SignInPhoneCode(ctx context.Context, phone, phoneCodeHash, code string) (AuthState, []byte, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return AuthNeedsCode, nil, err
	}
	if _, err := cl.Auth().SignIn(ctx, phone, code, phoneCodeHash); err != nil {
		if errors.Is(err, gotdauth.ErrPasswordAuthNeeded) || tgerr.Is(err, "SESSION_PASSWORD_NEEDED") {
			return AuthNeeds2FA, nil, nil
		}
		return AuthNeedsCode, nil, wrapTelegramError(err)
	}
	return AuthAuthorized, g.storage.LatestBytes(ctx), nil
}

// Check2FAPassword completes Telegram 2FA SRP verification.
func (g *GotdTransport) Check2FAPassword(ctx context.Context, password string) (AuthState, []byte, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return AuthNeeds2FA, nil, err
	}
	if _, err := cl.Auth().Password(ctx, password); err != nil {
		return AuthNeeds2FA, nil, wrapTelegramError(err)
	}
	return AuthAuthorized, g.storage.LatestBytes(ctx), nil
}

// ListDialogs lists channels, groups, bots, and Saved Messages, strictly excluding
// all private 1:1 friend DMs.
func (g *GotdTransport) ListDialogs(ctx context.Context, limit int) ([]DialogInfo, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return nil, err
	}
	if limit <= 0 || limit > DefaultPageSize {
		limit = DefaultPageSize
	}
	res, err := cl.API().MessagesGetDialogs(ctx, &tg.MessagesGetDialogsRequest{
		Limit:      limit,
		OffsetPeer: &tg.InputPeerEmpty{},
	})
	if err != nil {
		return nil, wrapTelegramError(err)
	}

	var (
		dialogs []tg.DialogClass
		chats   []tg.ChatClass
		users   []tg.UserClass
	)
	switch d := res.(type) {
	case *tg.MessagesDialogs:
		dialogs, chats, users = d.Dialogs, d.Chats, d.Users
	case *tg.MessagesDialogsSlice:
		dialogs, chats, users = d.Dialogs, d.Chats, d.Users
	case *tg.MessagesDialogsNotModified:
		return nil, nil
	default:
		return nil, fmt.Errorf("telegram: unexpected getDialogs response %T", res)
	}

	selfID, _, _ := cl.SelfID()
	if selfID == 0 {
		if self, err := cl.Self(ctx); err == nil && self != nil {
			selfID = self.ID
		}
	}
	return classifyDialogsFromTG(dialogs, chats, users, selfID), nil
}

func classifyDialogsFromTG(dialogs []tg.DialogClass, chats []tg.ChatClass, users []tg.UserClass, selfID int64) []DialogInfo {
	userMap := make(map[int64]*tg.User, len(users))
	for _, uc := range users {
		if u, ok := uc.(*tg.User); ok {
			userMap[u.ID] = u
		}
	}
	chatMap := make(map[int64]*tg.Chat, len(chats))
	chanMap := make(map[int64]*tg.Channel, len(chats))
	for _, cc := range chats {
		switch c := cc.(type) {
		case *tg.Chat:
			chatMap[c.ID] = c
		case *tg.Channel:
			chanMap[c.ID] = c
		}
	}

	out := make([]DialogInfo, 0, len(dialogs))
	for _, dc := range dialogs {
		dlg, ok := dc.(*tg.Dialog)
		if !ok {
			continue
		}
		switch peer := dlg.Peer.(type) {
		case *tg.PeerUser:
			u := userMap[peer.UserID]
			if u == nil {
				continue
			}
			if u.Self || (selfID > 0 && u.ID == selfID) {
				out = append(out, DialogInfo{
					ID:         u.ID,
					AccessHash: u.AccessHash,
					Title:      "Saved Messages",
					Username:   u.Username,
					Kind:       DialogKindSaved,
				})
			} else if u.Bot {
				title := strings.TrimSpace(u.FirstName + " " + u.LastName)
				if title == "" {
					title = u.Username
				}
				out = append(out, DialogInfo{
					ID:         u.ID,
					AccessHash: u.AccessHash,
					Title:      title,
					Username:   u.Username,
					Kind:       DialogKindBot,
				})
			}
			// Regular non-bot, non-self users are private 1:1 friend DMs -> STRICTLY OMITTED!
		case *tg.PeerChat:
			c := chatMap[peer.ChatID]
			if c == nil {
				continue
			}
			out = append(out, DialogInfo{
				ID:         c.ID,
				Title:      c.Title,
				Kind:       DialogKindGroup,
				NoForwards: c.Noforwards,
			})
		case *tg.PeerChannel:
			ch := chanMap[peer.ChannelID]
			if ch == nil {
				continue
			}
			kind := DialogKindChannel
			if ch.Megagroup {
				kind = DialogKindGroup
			}
			out = append(out, DialogInfo{
				ID:         ch.ID,
				AccessHash: ch.AccessHash,
				Title:      ch.Title,
				Username:   ch.Username,
				Kind:       kind,
				NoForwards: ch.Noforwards,
			})
		}
	}
	return out
}

// ResolveDialog resolves a parsed Telegram link to a read-only DialogInfo,
// strictly refusing private 1:1 friend DMs with ErrPrivateDMRefused.
func (g *GotdTransport) ResolveDialog(ctx context.Context, ref LinkRef) (DialogInfo, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return DialogInfo{}, err
	}

	switch ref.Kind {
	case LinkSavedMessages:
		self, err := cl.Self(ctx)
		if err != nil {
			return DialogInfo{}, wrapTelegramError(err)
		}
		return DialogInfo{
			ID:         self.ID,
			AccessHash: self.AccessHash,
			Title:      "Saved Messages",
			Username:   self.Username,
			Kind:       DialogKindSaved,
		}, nil

	case LinkPublic:
		resolved, err := cl.API().ContactsResolveUsername(ctx, &tg.ContactsResolveUsernameRequest{
			Username: strings.TrimPrefix(ref.Username, "@"),
		})
		if err != nil {
			return DialogInfo{}, wrapTelegramError(err)
		}
		switch p := resolved.Peer.(type) {
		case *tg.PeerUser:
			for _, uc := range resolved.Users {
				u, ok := uc.(*tg.User)
				if !ok || u.ID != p.UserID {
					continue
				}
				if u.Self {
					return DialogInfo{ID: u.ID, AccessHash: u.AccessHash, Title: "Saved Messages", Username: u.Username, Kind: DialogKindSaved}, nil
				}
				if u.Bot {
					title := strings.TrimSpace(u.FirstName + " " + u.LastName)
					if title == "" {
						title = u.Username
					}
					return DialogInfo{ID: u.ID, AccessHash: u.AccessHash, Title: title, Username: u.Username, Kind: DialogKindBot}, nil
				}
				// Regular human user -> private 1:1 friend DM -> REFUSE!
				return DialogInfo{}, ErrPrivateDMRefused
			}
			return DialogInfo{}, ErrPrivateDMRefused

		case *tg.PeerChannel:
			for _, cc := range resolved.Chats {
				ch, ok := cc.(*tg.Channel)
				if !ok || ch.ID != p.ChannelID {
					continue
				}
				kind := DialogKindChannel
				if ch.Megagroup {
					kind = DialogKindGroup
				}
				return DialogInfo{
					ID:         ch.ID,
					AccessHash: ch.AccessHash,
					Title:      ch.Title,
					Username:   ch.Username,
					Kind:       kind,
					NoForwards: ch.Noforwards,
				}, nil
			}
			return DialogInfo{}, ErrInvalidLink

		case *tg.PeerChat:
			for _, cc := range resolved.Chats {
				c, ok := cc.(*tg.Chat)
				if !ok || c.ID != p.ChatID {
					continue
				}
				return DialogInfo{
					ID:         c.ID,
					Title:      c.Title,
					Kind:       DialogKindGroup,
					NoForwards: c.Noforwards,
				}, nil
			}
			return DialogInfo{}, ErrInvalidLink
		default:
			return DialogInfo{}, ErrInvalidLink
		}

	case LinkPrivateChannel:
		dialogs, err := g.ListDialogs(ctx, DefaultPageSize)
		if err != nil {
			return DialogInfo{}, err
		}
		for _, d := range dialogs {
			if d.ID == ref.InternalID && (d.Kind == DialogKindChannel || d.Kind == DialogKindGroup) {
				return d, nil
			}
		}
		return DialogInfo{}, fmt.Errorf("telegram: private channel %d not found in joined dialogs", ref.InternalID)

	case LinkInvite:
		inv, err := cl.API().MessagesCheckChatInvite(ctx, ref.InviteHash)
		if err != nil {
			return DialogInfo{}, wrapTelegramError(err)
		}
		already, ok := inv.(*tg.ChatInviteAlready)
		if !ok {
			return DialogInfo{}, errors.New("telegram: invite link refers to a chat you have not joined (read-only mode never auto-joins)")
		}
		switch c := already.Chat.(type) {
		case *tg.Channel:
			kind := DialogKindChannel
			if c.Megagroup {
				kind = DialogKindGroup
			}
			return DialogInfo{
				ID:         c.ID,
				AccessHash: c.AccessHash,
				Title:      c.Title,
				Username:   c.Username,
				Kind:       kind,
				NoForwards: c.Noforwards,
			}, nil
		case *tg.Chat:
			return DialogInfo{
				ID:         c.ID,
				Title:      c.Title,
				Kind:       DialogKindGroup,
				NoForwards: c.Noforwards,
			}, nil
		default:
			return DialogInfo{}, ErrInvalidLink
		}

	default:
		return DialogInfo{}, ErrInvalidLink
	}
}

func dialogToInputPeer(dialog DialogInfo) (tg.InputPeerClass, error) {
	switch dialog.Kind {
	case DialogKindPrivateDM:
		return nil, ErrPrivateDMRefused
	case DialogKindSaved:
		return &tg.InputPeerSelf{}, nil
	case DialogKindBot:
		return &tg.InputPeerUser{UserID: dialog.ID, AccessHash: dialog.AccessHash}, nil
	case DialogKindChannel:
		return &tg.InputPeerChannel{ChannelID: dialog.ID, AccessHash: dialog.AccessHash}, nil
	case DialogKindGroup:
		if dialog.AccessHash != 0 {
			return &tg.InputPeerChannel{ChannelID: dialog.ID, AccessHash: dialog.AccessHash}, nil
		}
		return &tg.InputPeerChat{ChatID: dialog.ID}, nil
	default:
		return nil, ErrInvalidLink
	}
}

// FetchMessages retrieves one read-only page of message history via messages.getHistory.
func (g *GotdTransport) FetchMessages(ctx context.Context, dialog DialogInfo, offsetID int64, limit int) ([]Message, error) {
	peer, err := dialogToInputPeer(dialog)
	if err != nil {
		return nil, err
	}
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return nil, err
	}
	if limit <= 0 || limit > DefaultPageSize {
		limit = DefaultPageSize
	}
	res, err := cl.API().MessagesGetHistory(ctx, &tg.MessagesGetHistoryRequest{
		Peer:     peer,
		OffsetID: int(offsetID),
		Limit:    limit,
	})
	if err != nil {
		return nil, wrapTelegramError(err)
	}

	var rawMsgs []tg.MessageClass
	switch m := res.(type) {
	case *tg.MessagesMessages:
		rawMsgs = m.Messages
	case *tg.MessagesMessagesSlice:
		rawMsgs = m.Messages
	case *tg.MessagesChannelMessages:
		rawMsgs = m.Messages
	case *tg.MessagesMessagesNotModified:
		return nil, nil
	default:
		return nil, fmt.Errorf("telegram: unexpected getHistory response %T", res)
	}

	out := make([]Message, 0, len(rawMsgs))
	for _, mc := range rawMsgs {
		msg, ok := mc.(*tg.Message)
		if !ok {
			continue
		}
		out = append(out, convertTGMessage(msg, dialog.NoForwards))
	}
	return out, nil
}

func convertTGMessage(msg *tg.Message, dialogNoForwards bool) Message {
	out := Message{
		ID:      int64(msg.ID),
		Date:    time.Unix(int64(msg.Date), 0).UTC(),
		Caption: msg.Message,
	}
	noForwards := dialogNoForwards || msg.Noforwards

	switch media := msg.Media.(type) {
	case *tg.MessageMediaDocument:
		doc, ok := media.Document.(*tg.Document)
		if !ok || doc == nil {
			return out
		}
		out.HasMedia = true
		out.MimeType = doc.MimeType
		for _, attr := range doc.Attributes {
			switch a := attr.(type) {
			case *tg.DocumentAttributeFilename:
				out.FileName = a.FileName
			case *tg.DocumentAttributeAudio:
				out.DurationSeconds = a.Duration
				out.IsVoice = a.Voice
			case *tg.DocumentAttributeVideo:
				out.DurationSeconds = int(math.Round(a.Duration))
				out.IsVideoNote = a.RoundMessage
			}
		}
		if strings.TrimSpace(out.FileName) == "" {
			ext := extFromMime(doc.MimeType)
			out.FileName = fmt.Sprintf("tg_doc_%d%s", doc.ID, ext)
		}
		out.File = FileLocation{
			FileID:        fmt.Sprintf("doc:%d", doc.ID),
			NumericID:     doc.ID,
			MediaType:     "document",
			DCID:          doc.DCID,
			AccessHash:    doc.AccessHash,
			FileReference: append([]byte(nil), doc.FileReference...),
			Size:          doc.Size,
			NoForwards:    noForwards,
		}

	case *tg.MessageMediaPhoto:
		photo, ok := media.Photo.(*tg.Photo)
		if !ok || photo == nil {
			return out
		}
		bestType := ""
		var bestSize int64
		for _, sc := range photo.Sizes {
			switch ps := sc.(type) {
			case *tg.PhotoSize:
				if int64(ps.Size) > bestSize {
					bestSize = int64(ps.Size)
					bestType = ps.Type
				}
			case *tg.PhotoSizeProgressive:
				if len(ps.Sizes) > 0 {
					last := int64(ps.Sizes[len(ps.Sizes)-1])
					if last > bestSize {
						bestSize = last
						bestType = ps.Type
					}
				}
			}
		}
		if bestType != "" && bestSize > 0 {
			out.HasMedia = true
			out.MimeType = "image/jpeg"
			out.FileName = fmt.Sprintf("tg_photo_%d.jpg", photo.ID)
			out.File = FileLocation{
				FileID:        fmt.Sprintf("photo:%d", photo.ID),
				NumericID:     photo.ID,
				MediaType:     "photo",
				DCID:          photo.DCID,
				AccessHash:    photo.AccessHash,
				FileReference: append([]byte(nil), photo.FileReference...),
				ThumbSize:     bestType,
				Size:          bestSize,
				NoForwards:    noForwards,
			}
		}
	}

	return out
}

func extFromMime(mimeType string) string {
	switch strings.ToLower(strings.TrimSpace(mimeType)) {
	case "video/mp4":
		return ".mp4"
	case "video/webm":
		return ".webm"
	case "video/x-matroska":
		return ".mkv"
	case "audio/mpeg":
		return ".mp3"
	case "audio/ogg":
		return ".ogg"
	case "audio/mp4":
		return ".m4a"
	case "application/pdf":
		return ".pdf"
	case "application/zip":
		return ".zip"
	default:
		return ".bin"
	}
}

func alignUploadLimit(want int) int {
	const (
		minPart = 4096
		maxPart = 1024 * 1024
	)
	if want <= minPart {
		return minPart
	}
	if want >= maxPart {
		return maxPart
	}
	// Telegram upload.getFile requires limit to be a power-of-two multiple of 4096 up to 1 MiB.
	size := minPart
	for size < want && size < maxPart {
		size *= 2
	}
	return size
}

func (g *GotdTransport) invokerForDC(ctx context.Context, cl *gotdtg.Client, dcID int) (tg.Invoker, error) {
	if dcID <= 0 || dcID == cl.Config().ThisDC {
		return cl, nil
	}
	g.mu.Lock()
	if inv, ok := g.filePool[dcID]; ok {
		g.mu.Unlock()
		return inv, nil
	}
	g.mu.Unlock()

	inv, err := cl.FileDC(ctx, dcID)
	if err != nil {
		return nil, wrapTelegramError(err)
	}
	g.mu.Lock()
	g.filePool[dcID] = inv
	g.mu.Unlock()
	return inv, nil
}

// FetchFileChunk downloads one chunk of a Telegram file via upload.getFile,
// handling cross-DC routing, chunk alignment, and FLOOD_WAIT mapping.
func (g *GotdTransport) FetchFileChunk(ctx context.Context, loc FileLocation, offset int64, limit int) ([]byte, error) {
	cl, err := g.ensureClient(ctx)
	if err != nil {
		return nil, err
	}

	numID := loc.NumericID
	if numID == 0 {
		parts := strings.SplitN(loc.FileID, ":", 2)
		if len(parts) == 2 {
			numID, _ = strconv.ParseInt(parts[1], 10, 64)
		}
	}
	if numID == 0 {
		return nil, fmt.Errorf("%w: missing numeric file ID in %q", ErrUnsupportedMedia, loc.FileID)
	}

	var inputLoc tg.InputFileLocationClass
	if loc.MediaType == "photo" || strings.HasPrefix(loc.FileID, "photo:") {
		inputLoc = &tg.InputPhotoFileLocation{
			ID:            numID,
			AccessHash:    loc.AccessHash,
			FileReference: loc.FileReference,
			ThumbSize:     loc.ThumbSize,
		}
	} else {
		inputLoc = &tg.InputDocumentFileLocation{
			ID:            numID,
			AccessHash:    loc.AccessHash,
			FileReference: loc.FileReference,
			ThumbSize:     loc.ThumbSize,
		}
	}

	inv, err := g.invokerForDC(ctx, cl, loc.DCID)
	if err != nil {
		return nil, err
	}
	api := tg.NewClient(inv)
	reqLimit := alignUploadLimit(limit)
	res, err := api.UploadGetFile(ctx, &tg.UploadGetFileRequest{
		Location: inputLoc,
		Offset:   offset,
		Limit:    reqLimit,
		Precise:  true,
	})
	if err != nil {
		return nil, wrapTelegramError(err)
	}
	fileChunk, ok := res.(*tg.UploadFile)
	if !ok {
		return nil, fmt.Errorf("telegram: unsupported upload.getFile response %T", res)
	}
	data := fileChunk.Bytes
	if limit > 0 && len(data) > limit {
		data = data[:limit]
	}
	return append([]byte(nil), data...), nil
}
