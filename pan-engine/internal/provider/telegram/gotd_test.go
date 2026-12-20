package telegram

import (
	"context"
	"errors"
	"testing"
	"time"

	gotdsess "github.com/gotd/td/session"
	"github.com/gotd/td/tg"
	"github.com/gotd/td/tgerr"
)

func TestResolveAPICredentialsBuiltinFallbackAndOverride(t *testing.T) {
	// Default repo values MUST be empty (zero secrets committed).
	if BuiltinAPIID != "" || BuiltinAPIHash != "" {
		t.Fatalf("BuiltinAPIID/BuiltinAPIHash must be empty in git repo")
	}
	if HasBuiltinAPICredentials() {
		t.Fatalf("expected HasBuiltinAPICredentials() == false by default")
	}
	if _, err := ResolveAPICredentials(APICredentials{}); !errors.Is(err, ErrMissingAPICredentials) {
		t.Fatalf("expected ErrMissingAPICredentials when no builtin and no explicit creds, got %v", err)
	}

	// Simulate build-time -ldflags injection.
	origID, origHash := BuiltinAPIID, BuiltinAPIHash
	t.Cleanup(func() {
		BuiltinAPIID = origID
		BuiltinAPIHash = origHash
	})
	BuiltinAPIID = "2040"
	BuiltinAPIHash = "builtin-test-hash"

	if !HasBuiltinAPICredentials() {
		t.Fatalf("expected HasBuiltinAPICredentials() == true after injection")
	}
	resolved, err := ResolveAPICredentials(APICredentials{})
	if err != nil || resolved.APIID != 2040 || resolved.APIHash != "builtin-test-hash" {
		t.Fatalf("unexpected builtin credentials: %+v err=%v", resolved, err)
	}

	// Explicit user credentials MUST override builtin credentials.
	explicit, err := ResolveAPICredentials(APICredentials{APIID: 99999, APIHash: "user-hash"})
	if err != nil || explicit.APIID != 99999 || explicit.APIHash != "user-hash" {
		t.Fatalf("explicit credentials should override builtin: %+v err=%v", explicit, err)
	}
}

func TestGotdTransportConstructionAndInterfaces(t *testing.T) {
	// Verify GotdTransport satisfies both MTProtoTransport and DialogLister at compile time.
	var _ MTProtoTransport = (*GotdTransport)(nil)
	var _ DialogLister = (*GotdTransport)(nil)

	if _, err := NewGotdTransport(GotdConfig{}); !errors.Is(err, ErrMissingAPICredentials) {
		t.Fatalf("expected ErrMissingAPICredentials, got %v", err)
	}

	store := &MemorySessionStore{}
	dialer := NewIPv4Dialer(DialConfig{Timeout: 5 * time.Second})
	gt, err := NewGotdTransport(GotdConfig{
		Creds:    APICredentials{APIID: 12345, APIHash: "abc123hash"},
		Sessions: store,
		Dialer:   dialer,
	})
	if err != nil {
		t.Fatalf("NewGotdTransport failed: %v", err)
	}
	opts := gt.BuildGotdOptions()
	if !opts.NoUpdates || opts.Resolver == nil || opts.SessionStorage == nil {
		t.Fatalf("unexpected gotd options: %+v", opts)
	}

	// Verify session storage adapter round-trip.
	ctx := context.Background()
	if _, err := opts.SessionStorage.LoadSession(ctx); !errors.Is(err, gotdsess.ErrNotFound) {
		t.Fatalf("expected gotdsess.ErrNotFound on empty session, got %v", err)
	}
	if err := opts.SessionStorage.StoreSession(ctx, []byte("mtproto-session-blob")); err != nil {
		t.Fatalf("StoreSession: %v", err)
	}
	loaded, err := opts.SessionStorage.LoadSession(ctx)
	if err != nil || string(loaded) != "mtproto-session-blob" {
		t.Fatalf("LoadSession mismatch: %q err=%v", string(loaded), err)
	}
	persisted, _ := store.Load(ctx)
	if string(persisted) != "mtproto-session-blob" {
		t.Fatalf("underlying SessionStore not updated: %q", string(persisted))
	}
}

func TestGotdClassifyDialogsExcludesPrivateDMs(t *testing.T) {
	dialogs := []tg.DialogClass{
		&tg.Dialog{Peer: &tg.PeerUser{UserID: 1}},     // Self -> Saved Messages
		&tg.Dialog{Peer: &tg.PeerUser{UserID: 2}},     // Friend DM -> MUST BE EXCLUDED
		&tg.Dialog{Peer: &tg.PeerUser{UserID: 3}},     // Bot -> INCLUDED
		&tg.Dialog{Peer: &tg.PeerChat{ChatID: 10}},    // Basic Group -> INCLUDED
		&tg.Dialog{Peer: &tg.PeerChannel{ChannelID: 20}}, // Broadcast Channel -> INCLUDED
		&tg.Dialog{Peer: &tg.PeerChannel{ChannelID: 21}}, // Supergroup -> INCLUDED
	}
	users := []tg.UserClass{
		&tg.User{ID: 1, Self: true, FirstName: "Me"},
		&tg.User{ID: 2, FirstName: "Best", LastName: "Friend"},
		&tg.User{ID: 3, Bot: true, FirstName: "ArchiveBot", Username: "ArchiveBot"},
	}
	chats := []tg.ChatClass{
		&tg.Chat{ID: 10, Title: "Study Group"},
		&tg.Channel{ID: 20, Broadcast: true, Title: "Tech News", Username: "technews", Noforwards: true},
		&tg.Channel{ID: 21, Megagroup: true, Title: "Dev Supergroup"},
	}

	got := classifyDialogsFromTG(dialogs, chats, users, 1)
	if len(got) != 5 {
		t.Fatalf("expected 5 non-DM dialogs (excluding friend DM), got %d: %+v", len(got), got)
	}
	for _, d := range got {
		if d.ID == 2 || d.Kind == DialogKindPrivateDM {
			t.Fatalf("private 1:1 DM leaked into dialog list: %+v", d)
		}
	}
	if _, err := dialogToInputPeer(DialogInfo{ID: 2, Kind: DialogKindPrivateDM}); !errors.Is(err, ErrPrivateDMRefused) {
		t.Fatalf("expected ErrPrivateDMRefused for private DM input peer, got %v", err)
	}
}

func TestGotdConvertMessageAlignLimitAndFloodWait(t *testing.T) {
	docMsg := &tg.Message{
		ID:      77,
		Date:    1700000000,
		Message: "Lecture video",
		Media: &tg.MessageMediaDocument{
			Document: &tg.Document{
				ID:            987654,
				AccessHash:    112233,
				FileReference: []byte{1, 2, 3},
				MimeType:      "video/mp4",
				Size:          4096000,
				DCID:          4,
				Attributes: []tg.DocumentAttributeClass{
					&tg.DocumentAttributeFilename{FileName: "ep01.mp4"},
					&tg.DocumentAttributeVideo{Duration: 95.4},
				},
			},
		},
	}
	m := convertTGMessage(docMsg, true)
	if !m.HasMedia || m.FileName != "ep01.mp4" || m.DurationSeconds != 95 || !m.File.NoForwards || m.File.DCID != 4 {
		t.Fatalf("unexpected converted message: %+v", m)
	}
	if ClassifyMediaKind(m) != MediaKindVideo {
		t.Fatalf("expected MediaKindVideo, got %s", ClassifyMediaKind(m))
	}

	// Verify upload.getFile chunk limit alignment.
	if alignUploadLimit(100) != 4096 || alignUploadLimit(5000) != 8192 || alignUploadLimit(512*1024) != 512*1024 || alignUploadLimit(2*1024*1024) != 1024*1024 {
		t.Fatalf("unexpected alignUploadLimit results")
	}

	// Verify FLOOD_WAIT translation from gotd/td tgerr.
	fwErr := wrapTelegramError(&tgerr.Error{Code: 420, Message: "FLOOD_WAIT_17", Type: "FLOOD_WAIT", Argument: 17})
	secs, ok := IsFloodWait(fwErr)
	if !ok || secs != 17 {
		t.Fatalf("expected FloodWaitError(17), got %v (ok=%v secs=%d)", fwErr, ok, secs)
	}
}
