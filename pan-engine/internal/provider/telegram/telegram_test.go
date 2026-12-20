package telegram

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type mockTransport struct {
	mu           sync.Mutex
	qrPolls      int
	floodOnce    bool
	floodHits    atomic.Int32
	dialogs      map[string]DialogInfo
	pages        map[int64][]Message
	fileData     map[string][]byte
	failChunkAt  int
	chunkFetches atomic.Int32
}

func (m *mockTransport) ExportQRLoginToken(_ context.Context, apiID int, apiHash string) (QRLoginToken, error) {
	return QRLoginToken{
		Token:     []byte("qr-tok-1"),
		LoginURL:  "tg://login?token=qr-tok-1",
		ExpiresAt: time.Now().UTC().Add(2 * time.Minute),
	}, nil
}

func (m *mockTransport) CheckQRLogin(_ context.Context, _ []byte) (AuthState, []byte, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.qrPolls++
	if m.qrPolls == 1 {
		return AuthWaiting, nil, nil
	}
	return AuthAuthorized, []byte("opaque-qr-session"), nil
}

func (m *mockTransport) SendPhoneCode(_ context.Context, _ int, _, phone string) (PhoneCodeChallenge, error) {
	return PhoneCodeChallenge{Phone: phone, PhoneCodeHash: "hash_123"}, nil
}

func (m *mockTransport) SignInPhoneCode(_ context.Context, _, _, code string) (AuthState, []byte, error) {
	if code == "2FA" {
		return AuthNeeds2FA, nil, nil
	}
	return AuthAuthorized, []byte("opaque-phone-session"), nil
}

func (m *mockTransport) Check2FAPassword(_ context.Context, password string) (AuthState, []byte, error) {
	if password != "correct-srp" {
		return AuthNeeds2FA, nil, errors.New("invalid 2FA password")
	}
	return AuthAuthorized, []byte("opaque-2fa-session"), nil
}

func (m *mockTransport) ResolveDialog(_ context.Context, ref LinkRef) (DialogInfo, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	key := ref.Username
	if ref.Kind == LinkSavedMessages {
		key = "saved"
	} else if ref.Kind == LinkPrivateChannel {
		key = fmt.Sprintf("c/%d", ref.InternalID)
	}
	if d, ok := m.dialogs[key]; ok {
		return d, nil
	}
	return DialogInfo{}, ErrInvalidLink
}

func (m *mockTransport) FetchMessages(_ context.Context, _ DialogInfo, offsetID int64, _ int) ([]Message, error) {
	m.mu.Lock()
	if m.floodOnce {
		m.floodOnce = false
		m.floodHits.Add(1)
		m.mu.Unlock()
		return nil, &FloodWaitError{Seconds: 2}
	}
	msgs := append([]Message(nil), m.pages[offsetID]...)
	m.mu.Unlock()
	return msgs, nil
}

func (m *mockTransport) FetchFileChunk(_ context.Context, loc FileLocation, offset int64, limit int) ([]byte, error) {
	n := int(m.chunkFetches.Add(1))
	m.mu.Lock()
	failAt := m.failChunkAt
	data := m.fileData[loc.FileID]
	m.mu.Unlock()

	if failAt > 0 && n == failAt {
		return nil, errors.New("simulated mid-transfer disconnect")
	}
	if offset >= int64(len(data)) {
		return nil, nil
	}
	end := offset + int64(limit)
	if end > int64(len(data)) {
		end = int64(len(data))
	}
	out := make([]byte, end-offset)
	copy(out, data[offset:end])
	return out, nil
}

func TestParseLinkAndPrivateDMRefusal(t *testing.T) {
	pub, err := ParseLink("https://t.me/my_channel/42")
	if err != nil || pub.Kind != LinkPublic || pub.Username != "my_channel" || pub.MessageID != 42 {
		t.Fatalf("unexpected public link: %+v err=%v", pub, err)
	}
	priv, err := ParseLink("https://t.me/c/123456789/77")
	if err != nil || priv.Kind != LinkPrivateChannel || priv.InternalID != 123456789 || priv.MessageID != 77 {
		t.Fatalf("unexpected private channel link: %+v err=%v", priv, err)
	}
	inv, err := ParseLink("https://t.me/+AbCdEfGh")
	if err != nil || inv.Kind != LinkInvite || inv.InviteHash != "AbCdEfGh" {
		t.Fatalf("unexpected invite link: %+v err=%v", inv, err)
	}
	bot, err := ParseLink("t.me/MediaHelperBot")
	if err != nil || !bot.LikelyBot {
		t.Fatalf("expected LikelyBot: %+v err=%v", bot, err)
	}
	saved, err := ParseLink("saved")
	if err != nil || saved.Kind != LinkSavedMessages {
		t.Fatalf("expected LinkSavedMessages: %+v err=%v", saved, err)
	}

	// Missing API credentials must fail
	if _, err := NewClient(APICredentials{}, &mockTransport{}, nil, nil); !errors.Is(err, ErrMissingAPICredentials) {
		t.Fatalf("expected ErrMissingAPICredentials, got %v", err)
	}

	tr := &mockTransport{
		dialogs: map[string]DialogInfo{
			"friend_dm": {ID: 99, Title: "Private Friend", Kind: DialogKindPrivateDM},
			"saved":     {ID: 1, Title: "Saved Messages", Kind: DialogKindSaved},
		},
	}
	client, err := NewClient(APICredentials{APIID: 12345, APIHash: "secret-hash"}, tr, &MemorySessionStore{}, nil)
	if err != nil {
		t.Fatalf("NewClient: %v", err)
	}
	if strings.Contains(client.Creds.String(), "secret-hash") {
		t.Fatalf("APICredentials.String leaked api_hash")
	}

	dmRef, _ := ParseLink("https://t.me/friend_dm")
	if _, err := client.ResolveDialog(context.Background(), dmRef); !errors.Is(err, ErrPrivateDMRefused) {
		t.Fatalf("expected ErrPrivateDMRefused for private 1:1 DM, got %v", err)
	}
	if d, err := client.ResolveDialog(context.Background(), saved); err != nil || d.Kind != DialogKindSaved {
		t.Fatalf("expected Saved Messages to resolve, got %+v err=%v", d, err)
	}
}

func TestLoginStateMachineQRAndPhone2FA(t *testing.T) {
	store := &MemorySessionStore{}
	tr := &mockTransport{}
	client, err := NewClient(APICredentials{APIID: 100, APIHash: "hash"}, tr, store, nil)
	if err != nil {
		t.Fatalf("NewClient: %v", err)
	}

	// QR login flow: waiting -> authorized
	tok, err := client.StartQRLogin(context.Background())
	if err != nil || !strings.HasPrefix(tok.LoginURL, "tg://login") {
		t.Fatalf("StartQRLogin: %+v err=%v", tok, err)
	}
	st1, err := client.PollQRLogin(context.Background(), tok)
	if err != nil || st1 != AuthWaiting {
		t.Fatalf("first QR poll expected waiting, got %s err=%v", st1, err)
	}
	st2, err := client.PollQRLogin(context.Background(), tok)
	if err != nil || st2 != AuthAuthorized {
		t.Fatalf("second QR poll expected authorized, got %s err=%v", st2, err)
	}
	savedBlob, _ := store.Load(context.Background())
	if string(savedBlob) != "opaque-qr-session" {
		t.Fatalf("expected saved QR session blob, got %q", string(savedBlob))
	}

	// Phone + code + 2FA SRP flow
	ch, err := client.StartPhoneLogin(context.Background(), "+15551234567")
	if err != nil || client.AuthState() != AuthNeedsCode {
		t.Fatalf("StartPhoneLogin: %+v state=%s err=%v", ch, client.AuthState(), err)
	}
	stCode, err := client.SubmitPhoneCode(context.Background(), ch, "2FA")
	if err != nil || stCode != AuthNeeds2FA {
		t.Fatalf("expected AuthNeeds2FA, got %s err=%v", stCode, err)
	}
	if _, err := client.Submit2FAPassword(context.Background(), "wrong"); err == nil {
		t.Fatalf("expected error for wrong 2FA password")
	}
	st2FA, err := client.Submit2FAPassword(context.Background(), "correct-srp")
	if err != nil || st2FA != AuthAuthorized {
		t.Fatalf("expected AuthAuthorized after 2FA, got %s err=%v", st2FA, err)
	}
	savedBlob, _ = store.Load(context.Background())
	if string(savedBlob) != "opaque-2fa-session" {
		t.Fatalf("expected saved 2FA session blob, got %q", string(savedBlob))
	}
}

func TestIPv4OnlyDialPolicy(t *testing.T) {
	dialer := NewIPv4Dialer(DialConfig{Timeout: 2 * time.Second})
	if _, err := dialer.DialContext(context.Background(), "tcp6", "127.0.0.1:80"); !errors.Is(err, ErrIPv6Disabled) {
		t.Fatalf("expected ErrIPv6Disabled for tcp6 network, got %v", err)
	}
	if _, err := dialer.DialContext(context.Background(), "tcp", "[::1]:443"); !errors.Is(err, ErrIPv6Disabled) {
		t.Fatalf("expected ErrIPv6Disabled for IPv6 literal, got %v", err)
	}

	// Local TCP4 loopback listener succeeds
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen tcp4: %v", err)
	}
	defer ln.Close()
	go func() {
		if c, err := ln.Accept(); err == nil {
			_ = c.Close()
		}
	}()
	conn, err := dialer.DialContext(context.Background(), "tcp", ln.Addr().String())
	if err != nil {
		t.Fatalf("expected IPv4 loopback dial to succeed, got %v", err)
	}
	_ = conn.Close()

	// HTTP CONNECT IPv4 proxy handshake + credential redaction on rejection
	httpProxyLn, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen http proxy: %v", err)
	}
	defer httpProxyLn.Close()
	go func() {
		if c, err := httpProxyLn.Accept(); err == nil {
			buf := make([]byte, 512)
			_, _ = c.Read(buf)
			_, _ = c.Write([]byte("HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n"))
			_ = c.Close()
		}
	}()
	proxyDialer := NewIPv4Dialer(DialConfig{
		ProxyURL: "http://alice:TOPSECRET@" + httpProxyLn.Addr().String(),
		Timeout:  2 * time.Second,
	})
	_, err = proxyDialer.DialContext(context.Background(), "tcp", "149.154.167.50:443")
	if !errors.Is(err, ErrProxyDial) {
		t.Fatalf("expected ErrProxyDial, got %v", err)
	}
	if strings.Contains(err.Error(), "TOPSECRET") {
		t.Fatalf("proxy error leaked credentials: %v", err)
	}

	// SOCKS5 IPv4 proxy handshake (no-auth)
	socksLn, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen socks5: %v", err)
	}
	defer socksLn.Close()
	go func() {
		if c, err := socksLn.Accept(); err == nil {
			defer c.Close()
			buf := make([]byte, 32)
			_, _ = c.Read(buf) // greeting
			_, _ = c.Write([]byte{0x05, 0x00})
			_, _ = c.Read(buf) // connect request
			_, _ = c.Write([]byte{0x05, 0x00, 0x00, 0x01, 127, 0, 0, 1, 0x01, 0xbb})
		}
	}()
	socksDialer := NewIPv4Dialer(DialConfig{
		ProxyURL: "socks5://" + socksLn.Addr().String(),
		Timeout:  2 * time.Second,
	})
	sconn, err := socksDialer.DialContext(context.Background(), "tcp", "149.154.167.50:443")
	if err != nil {
		t.Fatalf("expected SOCKS5 IPv4 dial to succeed, got %v", err)
	}
	_ = sconn.Close()
}

func TestScanMediaClassificationPaginationFloodWaitAndDownloadResume(t *testing.T) {
	payload := bytes.Repeat([]byte("Protected Telegram Channel HD Stream! "), 6000) // ~228 KiB
	wantSum := sha256.Sum256(payload)
	wantHex := hex.EncodeToString(wantSum[:])

	tr := &mockTransport{
		floodOnce: true,
		pages: map[int64][]Message{
			0: {
				{ID: 105, Caption: "Text only"},
				{ID: 104, FileName: "lecture_part1.mp4", MimeType: "video/mp4", HasMedia: true, File: FileLocation{FileID: "f_vid", Size: int64(len(payload))}},
				{ID: 103, FileName: "voice.ogg", IsVoice: true, HasMedia: true, File: FileLocation{FileID: "f_voice", Size: 4096}},
			},
			103: {
				{ID: 102, FileName: "circle.mp4", IsVideoNote: true, HasMedia: true, File: FileLocation{FileID: "f_note", Size: 8192}},
				{ID: 101, FileName: "slides.pdf", MimeType: "application/pdf", HasMedia: true, File: FileLocation{FileID: "f_doc", Size: 2048}},
				{ID: 100, FileName: "podcast.mp3", MimeType: "audio/mpeg", HasMedia: true, File: FileLocation{FileID: "f_aud", Size: 1024}},
			},
		},
		fileData: map[string][]byte{
			"f_vid": payload,
		},
	}

	var waited atomic.Int32
	client, err := NewClient(APICredentials{APIID: 1, APIHash: "h"}, tr, &MemorySessionStore{}, nil)
	if err != nil {
		t.Fatalf("NewClient: %v", err)
	}
	client.WaitFunc = func(_ context.Context, _ time.Duration) error {
		waited.Add(1)
		return nil
	}

	dialog := DialogInfo{ID: 500, Title: "Protected Course", Kind: DialogKindChannel, NoForwards: true}
	items, err := client.ScanMedia(context.Background(), dialog, ScanOptions{
		PageSize: 3,
		IsDownloaded: func(msgID int64, _ string) bool {
			return msgID == 100
		},
	})
	if err != nil {
		t.Fatalf("ScanMedia: %v", err)
	}
	if waited.Load() != 1 || tr.floodHits.Load() != 1 {
		t.Fatalf("expected 1 FLOOD_WAIT backoff, waited=%d hits=%d", waited.Load(), tr.floodHits.Load())
	}
	if len(items) != 5 {
		t.Fatalf("expected 5 media items across 2 pages, got %d", len(items))
	}
	kinds := map[MediaKind]bool{}
	for _, it := range items {
		kinds[it.Kind] = true
		if !it.NoForwards {
			t.Fatalf("expected NoForwards propagated to item %d", it.MessageID)
		}
		if it.MessageID == 100 && !it.AlreadyDownloaded {
			t.Fatalf("expected msg 100 marked AlreadyDownloaded")
		}
	}
	for _, wantKind := range []MediaKind{MediaKindVideo, MediaKindVoice, MediaKindVideoNote, MediaKindDocument, MediaKindAudio} {
		if !kinds[wantKind] {
			t.Fatalf("missing classified media kind %s", wantKind)
		}
	}

	// Keyword filter check
	filtered, err := client.ScanMedia(context.Background(), dialog, ScanOptions{PageSize: 3, Keyword: "LECTURE"})
	if err != nil || len(filtered) != 1 || filtered[0].MessageID != 104 {
		t.Fatalf("unexpected keyword filter result: %+v err=%v", filtered, err)
	}

	// Multi-lane resumable download: fail mid-way on chunk 3, then resume cleanly!
	tmpDir := t.TempDir()
	dst := filepath.Join(tmpDir, "lecture_part1.mp4")

	tr.mu.Lock()
	tr.failChunkAt = 3
	tr.mu.Unlock()
	if _, err := client.DownloadMedia(context.Background(), filtered[0], dst, DownloadOptions{
		Lanes:     1,
		ChunkSize: 32 * 1024,
	}); err == nil {
		t.Fatalf("expected simulated mid-transfer error on first attempt")
	}

	// Resume with 8 concurrent lanes (verifying zero data races & chunk reuse)
	tr.mu.Lock()
	tr.failChunkAt = 0
	tr.mu.Unlock()
	res, err := client.DownloadMedia(context.Background(), filtered[0], dst, DownloadOptions{
		Lanes:     8,
		ChunkSize: 32 * 1024,
	})
	if err != nil {
		t.Fatalf("resumed DownloadMedia failed: %v", err)
	}
	if res.ResumedChunks < 2 {
		t.Fatalf("expected >=2 resumed chunks, got %d", res.ResumedChunks)
	}
	if res.SHA256 != wantHex || res.BytesWritten != int64(len(payload)) {
		t.Fatalf("checksum/size mismatch: %+v want=%s", res, wantHex)
	}
	got, err := os.ReadFile(dst)
	if err != nil || !bytes.Equal(got, payload) {
		t.Fatalf("downloaded file content mismatch: err=%v", err)
	}
}
