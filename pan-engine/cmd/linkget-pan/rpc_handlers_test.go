package main

import (
	"bytes"
	"context"
	"crypto/md5"
	"crypto/sha1"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	atorrent "github.com/anacrolix/torrent"
	ametainfo "github.com/anacrolix/torrent/metainfo"
	astorage "github.com/anacrolix/torrent/storage"

	"linkget-pan/internal/provider/telegram"
	"linkget-pan/internal/provider/torrent"
	"linkget-pan/internal/queue"
)

func callRPC(t *testing.T, srv *server, method string, params any) rpcResponse {
	t.Helper()
	var raw json.RawMessage
	if params != nil {
		b, err := json.Marshal(params)
		if err != nil {
			t.Fatalf("marshal params: %v", err)
		}
		raw = b
	}
	return srv.handleRequest(rpcRequest{
		JSONRPC: "2.0",
		ID:      json.RawMessage("1"),
		Method:  method,
		Params:  raw,
	})
}

func TestRPCCloudAuthListSearchAndDownload(t *testing.T) {
	filePayload := bytes.Repeat([]byte("123pan-live-file-payload-"), 1024)
	md5Sum := md5.Sum(filePayload)
	md5Hex := hex.EncodeToString(md5Sum[:])

	var pollCount int
	var srvURL string
	mockAPI := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/b/api/user/qrcode/create":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"uuid": "qr-uuid-1", "qrUrl": "https://123pan.example/qr/1"},
			})
		case "/b/api/user/qrcode/check":
			pollCount++
			state := 0
			tok := ""
			if pollCount >= 2 {
				state = 2
				tok = "live-token-123"
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"state": state, "token": tok},
			})
		case "/b/api/user/info":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"UID": 42, "Nickname": "Tester", "Vip": true, "SpacePermanent": 1000000, "SpaceUsed": 1000},
			})
		case "/b/api/share/get":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{
					"InfoList": []map[string]any{
						{"FileId": 101, "FileName": "notes.txt", "Size": 128, "Type": 0, "Etag": "abcd", "S3KeyFlag": "k1"},
						{"FileId": 102, "FileName": "video.mp4", "Size": len(filePayload), "Type": 0, "Etag": md5Hex, "S3KeyFlag": "k2"},
					},
					"Next": "-1",
				},
			})
		case "/b/api/share/download/info":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{
					"DownloadURL": srvURL + "/cdn/video.mp4",
					"Etag":        md5Hex,
					"Size":        len(filePayload),
				},
			})
		case "/cdn/video.mp4":
			w.Header().Set("Accept-Ranges", "bytes")
			w.Header().Set("Content-Length", strconv.Itoa(len(filePayload)))
			if r.Method == http.MethodHead {
				w.WriteHeader(http.StatusOK)
				return
			}
			rng := r.Header.Get("Range")
			if strings.HasPrefix(rng, "bytes=") {
				parts := strings.SplitN(strings.TrimPrefix(rng, "bytes="), "-", 2)
				s, _ := strconv.Atoi(parts[0])
				e, _ := strconv.Atoi(parts[1])
				chunk := filePayload[s : e+1]
				w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", s, e, len(filePayload)))
				w.Header().Set("Content-Length", strconv.Itoa(len(chunk)))
				w.WriteHeader(http.StatusPartialContent)
				_, _ = w.Write(chunk)
				return
			}
			_, _ = w.Write(filePayload)
		default:
			http.NotFound(w, r)
		}
	}))
	defer mockAPI.Close()
	srvURL = mockAPI.URL

	srv, err := newServer(t.TempDir(), queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatalf("newServer: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		srv.closeTGSessions()
		_ = srv.queueMgr.Shutdown(ctx)
	}()

	// 1. pan_login_qr + pan_login_poll
	qrResp := callRPC(t, srv, "pan_login_qr", map[string]any{
		"provider": "pan123",
		"base_url": mockAPI.URL,
	})
	if qrResp.Error != nil {
		t.Fatalf("pan_login_qr error: %+v", qrResp.Error)
	}
	qrRes := qrResp.Result.(map[string]any)
	if qrRes["session_id"] != "qr-uuid-1" {
		t.Fatalf("unexpected qr result: %+v", qrRes)
	}
	poll1 := callRPC(t, srv, "pan_login_poll", map[string]any{
		"provider":   "pan123",
		"session_id": "qr-uuid-1",
		"base_url":   mockAPI.URL,
	})
	if poll1.Error != nil || poll1.Result.(map[string]any)["status"] != "waiting" {
		t.Fatalf("expected waiting on poll1: %+v", poll1)
	}
	poll2 := callRPC(t, srv, "pan_login_poll", map[string]any{
		"provider":   "pan123",
		"session_id": "qr-uuid-1",
		"base_url":   mockAPI.URL,
	})
	if poll2.Error != nil || poll2.Result.(map[string]any)["status"] != "confirmed" {
		t.Fatalf("expected confirmed on poll2: %+v", poll2)
	}

	// 2. pan_account_check
	acct := callRPC(t, srv, "pan_account_check", map[string]any{
		"provider":     "pan123",
		"access_token": "live-token-123",
		"base_url":     mockAPI.URL,
	})
	if acct.Error != nil || acct.Result.(map[string]any)["authenticated"] != true {
		t.Fatalf("pan_account_check failed: %+v", acct)
	}

	// 3. pan_list_files + pan_search_files
	ls := callRPC(t, srv, "pan_list_files", map[string]any{
		"url":      "https://www.123pan.com/s/ABCD-9999.html",
		"passcode": "1234",
		"base_url": mockAPI.URL,
	})
	if ls.Error != nil || ls.Result.(map[string]any)["count"] != 2 {
		t.Fatalf("pan_list_files failed: %+v", ls)
	}
	sr := callRPC(t, srv, "pan_search_files", map[string]any{
		"url":      "https://www.123pan.com/s/ABCD-9999.html",
		"passcode": "1234",
		"keyword":  "video",
		"base_url": mockAPI.URL,
	})
	if sr.Error != nil || sr.Result.(map[string]any)["count"] != 1 {
		t.Fatalf("pan_search_files failed: %+v", sr)
	}

	// 4. pan_download (selective index 1 -> video.mp4 via multi-conn engine + MD5!)
	destDir := t.TempDir()
	dl := callRPC(t, srv, "pan_download", map[string]any{
		"url":            "https://www.123pan.com/s/ABCD-9999.html",
		"passcode":       "1234",
		"dest_dir":       destDir,
		"selected_files": []int{1},
		"connections":    4,
		"base_url":       mockAPI.URL,
	})
	if dl.Error != nil {
		t.Fatalf("pan_download error: %+v", dl.Error)
	}
	got, err := os.ReadFile(filepath.Join(destDir, "video.mp4"))
	if err != nil || !bytes.Equal(got, filePayload) {
		t.Fatalf("downloaded video.mp4 mismatch: err=%v len=%d", err, len(got))
	}
}

func TestRPCBTDownloadLoopbackLive(t *testing.T) {
	file0 := bytes.Repeat([]byte("X"), 18000)
	file1 := bytes.Repeat([]byte("Y"), 22000)
	seedDir := t.TempDir()
	for rel, data := range map[string][]byte{
		"Pack/a.bin": file0,
		"Pack/b.bin": file1,
	} {
		full := filepath.Join(seedDir, rel)
		_ = os.MkdirAll(filepath.Dir(full), 0o755)
		_ = os.WriteFile(full, data, 0o644)
	}

	combined := append(append([]byte(nil), file0...), file1...)
	const pieceLen = 16384
	var pieces bytes.Buffer
	for off := 0; off < len(combined); off += pieceLen {
		end := off + pieceLen
		if end > len(combined) {
			end = len(combined)
		}
		h := sha1.Sum(combined[off:end])
		pieces.Write(h[:])
	}
	rawTorrent, err := torrent.EncodeBencode(map[string]any{
		"info": map[string]any{
			"name":         "Pack",
			"piece length": int64(pieceLen),
			"pieces":       pieces.String(),
			"files": []any{
				map[string]any{"length": int64(len(file0)), "path": []any{"a.bin"}},
				map[string]any{"length": int64(len(file1)), "path": []any{"b.bin"}},
			},
		},
	})
	if err != nil {
		t.Fatalf("EncodeBencode: %v", err)
	}
	mi, err := ametainfo.Load(bytes.NewReader(rawTorrent))
	if err != nil {
		t.Fatalf("load metainfo: %v", err)
	}
	cfg := atorrent.NewDefaultClientConfig()
	cfg.Slogger = slog.New(slog.DiscardHandler)
	cfg.ListenHost = func(string) string { return "127.0.0.1" }
	cfg.DisableIPv6 = true
	cfg.ListenPort = 0
	cfg.Seed = true
	cfg.NoUpload = false
	cfg.NoDHT = true
	cfg.DisablePEX = true
	cfg.DisableTrackers = true
	cfg.NoDefaultPortForwarding = true
	store := astorage.NewFileOpts(astorage.NewFileClientOpts{
		ClientBaseDir:   seedDir,
		DisableMmap:     true,
		PieceCompletion: astorage.NewMapPieceCompletion(),
	})
	cfg.DefaultStorage = store
	seeder, err := atorrent.NewClient(cfg)
	if err != nil {
		t.Fatalf("seeder client: %v", err)
	}
	defer func() {
		_ = seeder.Close()
		_ = store.Close()
	}()
	st, err := seeder.AddTorrent(mi)
	if err != nil {
		t.Fatalf("seeder AddTorrent: %v", err)
	}
	_ = st.VerifyData()
	peer := torrent.PeerAddr{IP: "127.0.0.1", Port: uint16(seeder.LocalPort())}
	magnet := "magnet:?xt=urn:btih:" + st.InfoHash().HexString() + "&dn=Pack"

	srv, err := newServer(t.TempDir(), queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatalf("newServer: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.queueMgr.Shutdown(ctx)
	}()

	destDir := t.TempDir()
	resp := callRPC(t, srv, "bt_download", map[string]any{
		"target":                   magnet,
		"dest_dir":                 destDir,
		"selected_files":           []int{1},
		"peers":                    []torrent.PeerAddr{peer},
		"disable_trackers":         true,
		"disable_dht":              true,
		"metadata_timeout_seconds": 10,
	})
	if resp.Error != nil {
		t.Fatalf("bt_download error: %+v", resp.Error)
	}
	got, err := os.ReadFile(filepath.Join(destDir, "Pack", "b.bin"))
	if err != nil || !bytes.Equal(got, file1) {
		t.Fatalf("bt_download b.bin mismatch: err=%v len=%d", err, len(got))
	}
	if _, err := os.Stat(filepath.Join(destDir, "Pack", "a.bin")); !os.IsNotExist(err) {
		t.Fatalf("unselected a.bin should not exist")
	}
}

type mockRPCMTProto struct {
	mu               sync.Mutex
	qrPolls          int
	fileData         map[string][]byte
	fetchPagesCalled int
	multiPageMode    bool
}

func (m *mockRPCMTProto) ExportQRLoginToken(_ context.Context, _ int, _ string) (telegram.QRLoginToken, error) {
	return telegram.QRLoginToken{
		Token:     []byte("tok"),
		LoginURL:  "tg://login?token=dG9r",
		ExpiresAt: time.Now().UTC().Add(time.Minute),
	}, nil
}

func (m *mockRPCMTProto) CheckQRLogin(_ context.Context, _ []byte) (telegram.AuthState, []byte, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.qrPolls++
	if m.qrPolls == 1 {
		return telegram.AuthWaiting, nil, nil
	}
	return telegram.AuthAuthorized, []byte("tg-session-qr"), nil
}

func (m *mockRPCMTProto) SendPhoneCode(_ context.Context, _ int, _, phone string) (telegram.PhoneCodeChallenge, error) {
	return telegram.PhoneCodeChallenge{Phone: phone, PhoneCodeHash: "pch_1"}, nil
}

func (m *mockRPCMTProto) SignInPhoneCode(_ context.Context, _, _, code string) (telegram.AuthState, []byte, error) {
	if code == "2fa" {
		return telegram.AuthNeeds2FA, nil, nil
	}
	return telegram.AuthAuthorized, []byte("tg-session-phone"), nil
}

func (m *mockRPCMTProto) Check2FAPassword(_ context.Context, pw string) (telegram.AuthState, []byte, error) {
	if pw != "srp-ok" {
		return telegram.AuthNeeds2FA, nil, fmt.Errorf("bad password")
	}
	return telegram.AuthAuthorized, []byte("tg-session-2fa"), nil
}

func (m *mockRPCMTProto) ListDialogs(_ context.Context, _ int) ([]telegram.DialogInfo, error) {
	return []telegram.DialogInfo{
		{ID: 1, Title: "Saved Messages", Kind: telegram.DialogKindSaved},
		{ID: 2, Title: "Private Friend", Kind: telegram.DialogKindPrivateDM}, // MUST be filtered!
		{ID: 100, Title: "Media Channel", Username: "media_chan", Kind: telegram.DialogKindChannel},
	}, nil
}

func (m *mockRPCMTProto) ResolveDialog(_ context.Context, ref telegram.LinkRef) (telegram.DialogInfo, error) {
	if ref.Username == "private_friend" {
		return telegram.DialogInfo{ID: 2, Title: "Private Friend", Kind: telegram.DialogKindPrivateDM}, nil
	}
	return telegram.DialogInfo{ID: 100, Title: "Media Channel", Username: "media_chan", Kind: telegram.DialogKindChannel}, nil
}

func (m *mockRPCMTProto) FetchMessages(_ context.Context, _ telegram.DialogInfo, offsetID int64, limit int) ([]telegram.Message, error) {
	m.mu.Lock()
	m.fetchPagesCalled++
	multi := m.multiPageMode
	m.mu.Unlock()
	if multi {
		// Return a full page of `limit` messages so ScanMedia would keep paging unless MaxPages bounds it.
		base := int64(500)
		if offsetID > 0 {
			base = offsetID - 1
		}
		msgs := make([]telegram.Message, 0, limit)
		for i := 0; i < limit; i++ {
			id := base - int64(i)
			if id <= 1 {
				break
			}
			msgs = append(msgs, telegram.Message{
				ID:       id,
				FileName: fmt.Sprintf("clip_%d.mp4", id),
				MimeType: "video/mp4",
				HasMedia: true,
				File:     telegram.FileLocation{FileID: "doc:55", Size: int64(len(m.fileData["doc:55"]))},
			})
		}
		return msgs, nil
	}
	if offsetID > 0 {
		return nil, nil
	}
	return []telegram.Message{
		{
			ID: 55, FileName: "clip.mp4", MimeType: "video/mp4", HasMedia: true,
			File: telegram.FileLocation{FileID: "doc:55", Size: int64(len(m.fileData["doc:55"]))},
		},
		{
			ID: 54, FileName: "doc.pdf", MimeType: "application/pdf", HasMedia: true,
			File: telegram.FileLocation{FileID: "doc:54", Size: 1024},
		},
	}, nil
}

func (m *mockRPCMTProto) FetchFileChunk(_ context.Context, loc telegram.FileLocation, offset int64, limit int) ([]byte, error) {
	data := m.fileData[loc.FileID]
	end := offset + int64(limit)
	if end > int64(len(data)) {
		end = int64(len(data))
	}
	return append([]byte(nil), data[offset:end]...), nil
}

func TestRPCTelegramLoginDialogsScanAndDownload(t *testing.T) {
	vidBytes := bytes.Repeat([]byte("TG-VIDEO-DATA-"), 4096)
	wantSHA := sha256.Sum256(vidBytes)

	mockTr := &mockRPCMTProto{
		fileData: map[string][]byte{"doc:55": vidBytes},
	}

	srv, err := newServer(t.TempDir(), queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatalf("newServer: %v", err)
	}
	srv.tgTransportFactory = func(_ telegram.GotdConfig) (telegram.MTProtoTransport, func(), error) {
		return mockTr, func() {}, nil
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		srv.closeTGSessions()
		_ = srv.queueMgr.Shutdown(ctx)
	}()

	// 1. tg_login_qr start -> poll (waiting) -> poll (authorized + session_b64)
	qrStart := callRPC(t, srv, "tg_login_qr", map[string]any{
		"action":   "start",
		"api_id":   12345,
		"api_hash": "hash123",
	})
	if qrStart.Error != nil {
		t.Fatalf("tg_login_qr start error: %+v", qrStart.Error)
	}
	sid := qrStart.Result.(map[string]any)["session_id"].(string)
	qrP1 := callRPC(t, srv, "tg_login_qr", map[string]any{"action": "poll", "session_id": sid})
	if qrP1.Error != nil || qrP1.Result.(map[string]any)["status"] != "waiting" {
		t.Fatalf("expected waiting: %+v", qrP1)
	}
	qrP2 := callRPC(t, srv, "tg_login_qr", map[string]any{"action": "poll", "session_id": sid})
	if qrP2.Error != nil || qrP2.Result.(map[string]any)["status"] != "authorized" {
		t.Fatalf("expected authorized: %+v", qrP2)
	}
	sessB64 := qrP2.Result.(map[string]any)["session_b64"].(string)
	if raw, _ := base64.StdEncoding.DecodeString(sessB64); string(raw) != "tg-session-qr" {
		t.Fatalf("unexpected session_b64: %q", string(raw))
	}

	// 2. tg_login_phone -> needs_2fa -> authorized
	ph1 := callRPC(t, srv, "tg_login_phone", map[string]any{
		"step": "send_code", "phone": "+15550001111", "api_id": 12345, "api_hash": "hash123",
	})
	phSID := ph1.Result.(map[string]any)["session_id"].(string)
	ph2 := callRPC(t, srv, "tg_login_phone", map[string]any{
		"step": "verify_code", "session_id": phSID, "code": "2fa",
	})
	if ph2.Error != nil || ph2.Result.(map[string]any)["status"] != "needs_2fa" {
		t.Fatalf("expected needs_2fa: %+v", ph2)
	}
	ph3 := callRPC(t, srv, "tg_login_phone", map[string]any{
		"step": "verify_2fa", "session_id": phSID, "password": "srp-ok",
	})
	if ph3.Error != nil || ph3.Result.(map[string]any)["status"] != "authorized" {
		t.Fatalf("expected authorized after 2fa: %+v", ph3)
	}

	// 3. tg_dialogs strictly excludes private 1:1 DMs!
	dlgs := callRPC(t, srv, "tg_dialogs", map[string]any{
		"api_id": 12345, "api_hash": "hash123", "session_b64": sessB64,
	})
	if dlgs.Error != nil || dlgs.Result.(map[string]any)["count"] != 2 {
		t.Fatalf("expected 2 non-DM dialogs, got %+v", dlgs)
	}

	// 4. tg_scan refuses private DM and filters by media_type=video
	dmScan := callRPC(t, srv, "tg_scan", map[string]any{
		"target": "https://t.me/private_friend", "api_id": 12345, "api_hash": "hash123",
	})
	if dmScan.Error == nil || dmScan.Error.Code != errCodePolicyRefused {
		t.Fatalf("expected errCodePolicyRefused for private friend DM, got %+v", dmScan.Error)
	}
	vidScan := callRPC(t, srv, "tg_scan", map[string]any{
		"target": "https://t.me/media_chan", "media_type": "video", "api_id": 12345, "api_hash": "hash123",
	})
	if vidScan.Error != nil || vidScan.Result.(map[string]any)["count"] != 1 {
		t.Fatalf("expected 1 video item in tg_scan, got %+v", vidScan)
	}

	// 5. tg_download downloads clip.mp4 and verifies SHA-256!
	destDir := t.TempDir()
	tgDL := callRPC(t, srv, "tg_download", map[string]any{
		"target": "https://t.me/media_chan", "media_type": "video", "dest_dir": destDir,
		"selected_files": []int{0}, "api_id": 12345, "api_hash": "hash123", "session_b64": sessB64,
	})
	if tgDL.Error != nil {
		t.Fatalf("tg_download error: %+v", tgDL.Error)
	}
	gotVid, err := os.ReadFile(filepath.Join(destDir, "clip.mp4"))
	if err != nil || sha256.Sum256(gotVid) != wantSHA {
		t.Fatalf("tg_download clip.mp4 mismatch: err=%v len=%d", err, len(gotVid))
	}

	// 6. Verify tg_download bounds ScanMedia pages when limit is set (prevents full-history crawls).
	mockTr.mu.Lock()
	mockTr.multiPageMode = true
	mockTr.fetchPagesCalled = 0
	mockTr.mu.Unlock()
	boundedDir := t.TempDir()
	bounded := callRPC(t, srv, "tg_download", map[string]any{
		"target": "https://t.me/media_chan", "dest_dir": boundedDir,
		"limit": 50, "selected_files": []int{0}, "api_id": 12345, "api_hash": "hash123", "session_b64": sessB64,
	})
	if bounded.Error != nil {
		t.Fatalf("bounded tg_download error: %+v", bounded.Error)
	}
	mockTr.mu.Lock()
	pages := mockTr.fetchPagesCalled
	mockTr.mu.Unlock()
	if pages != 1 {
		t.Fatalf("expected tg_download(limit=50) to fetch exactly 1 page, got %d pages", pages)
	}
}

func TestRPCDirectDownloadStripsQueryTokensFromFilename(t *testing.T) {
	payload := []byte("signed-cdn-archive-payload")
	cdn := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Length", strconv.Itoa(len(payload)))
		if r.Method == http.MethodHead {
			w.WriteHeader(http.StatusOK)
			return
		}
		_, _ = w.Write(payload)
	}))
	defer cdn.Close()

	srv, err := newServer(t.TempDir(), queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatalf("newServer: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.queueMgr.Shutdown(ctx)
	}()

	destDir := t.TempDir()
	signedURL := cdn.URL + "/releases/archive.zip?token=TOPSECRET_QUERY_TOKEN&expires=999"
	resp := callRPC(t, srv, "pan_download", map[string]any{
		"url":      signedURL,
		"dest_dir": destDir,
	})
	if resp.Error != nil {
		t.Fatalf("pan_download direct signed URL failed: %+v", resp.Error)
	}
	rawJSON, _ := json.Marshal(resp.Result)
	if strings.Contains(string(rawJSON), "TOPSECRET_QUERY_TOKEN") || strings.Contains(string(rawJSON), "?") {
		t.Fatalf("query token leaked into pan_download response: %s", string(rawJSON))
	}
	got, err := os.ReadFile(filepath.Join(destDir, "archive.zip"))
	if err != nil || !bytes.Equal(got, payload) {
		t.Fatalf("expected clean filename archive.zip, err=%v len=%d", err, len(got))
	}
}

func TestFormatVersionLineReflectsTelegramBuiltin(t *testing.T) {
	origID, origHash := telegram.BuiltinAPIID, telegram.BuiltinAPIHash
	defer func() {
		telegram.BuiltinAPIID = origID
		telegram.BuiltinAPIHash = origHash
	}()

	telegram.BuiltinAPIID = ""
	telegram.BuiltinAPIHash = ""
	if got := formatVersionLine(); !strings.Contains(got, "telegram_builtin=false") {
		t.Fatalf("expected telegram_builtin=false when unset, got %q", got)
	}

	telegram.BuiltinAPIID = "123456"
	telegram.BuiltinAPIHash = "0123456789abcdef0123456789abcdef"
	if got := formatVersionLine(); !strings.Contains(got, "telegram_builtin=true") {
		t.Fatalf("expected telegram_builtin=true when set, got %q", got)
	}
}

func TestRPCBaiduRealWireListAndStagedDownload(t *testing.T) {
	filePayload := bytes.Repeat([]byte("baidu-staged-mp4-bytes-"), 2048)
	var mockURL string
	var sawDelete, hang atomic.Bool
	hanging := make(chan struct{}, 8)

	mockAPI := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/loginStatus":
			if !strings.Contains(r.Header.Get("Cookie"), "BDUSS=valid_bduss") {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -6, "show_msg": "账户已过期"})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno":      0,
				"login_info": map[string]any{"uk": "777888", "username": "bduser", "vip_type": 0},
			})
		case "/share/verify":
			if r.URL.Query().Get("surl") != "X11q3knRdqqJFgWAunHrIQ" {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 105})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "randsk": "rk%2Fval%3D%3D"})
		case "/share/list":
			if r.URL.Query().Get("shorturl") != "X11q3knRdqqJFgWAunHrIQ" || !strings.Contains(r.Header.Get("Cookie"), "BDCLND=rk%2Fval%3D%3D") {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -9})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno":    0,
				"share_id": 22874928593,
				"uk":       2432473435,
				"list": []map[string]any{
					{
						"fs_id":           "575303898682645",
						"isdir":           "0",
						"md5":             "cc981bd6eq1f32c283c3e178c60e9a31",
						"path":            "/demo/004.猜名字.mp4",
						"server_filename": "004.猜名字.mp4",
						"size":            strconv.Itoa(len(filePayload)),
					},
				},
			})
		case "/api/gettemplatevariable":
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "result": map[string]any{"bdstoken": "bds_tok"}})
		case "/api/create":
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0})
		case "/share/transfer":
			if r.URL.Query().Get("shareid") != "22874928593" || r.URL.Query().Get("from") != "2432473435" {
				t.Errorf("share/transfer missing ShareID/UK populated from /share/list: %s", r.URL.RawQuery)
			}
			_ = r.ParseForm()
			targetDir := r.FormValue("path")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"extra": map[string]any{
					"list": []map[string]any{
						{"from": "/demo/004.猜名字.mp4", "to": targetDir + "/004.猜名字.mp4", "to_fs_id": 998877},
					},
				},
			})
		case "/api/filemetas":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"info": []map[string]any{
					{
						"fs_id": "998877",
						"dlink": mockURL + "/cdn/004.mp4",
						"md5":   "cc981bd6eq1f32c283c3e178c60e9a31",
						"size":  strconv.Itoa(len(filePayload)),
					},
				},
			})
		case "/api/filemanager":
			sawDelete.Store(true)
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0})
		case "/cdn/004.mp4":
			w.Header().Set("Content-Length", strconv.Itoa(len(filePayload)))
			if r.Method == http.MethodHead {
				w.WriteHeader(http.StatusOK)
				return
			}
			if hang.Load() {
				_, _ = w.Write(filePayload[:1024])
				w.(http.Flusher).Flush()
				hanging <- struct{}{}
				<-r.Context().Done()
				return
			}
			_, _ = w.Write(filePayload)
		default:
			http.NotFound(w, r)
		}
	}))
	defer mockAPI.Close()
	mockURL = mockAPI.URL

	stateDir := t.TempDir()
	srv, err := newServer(stateDir, queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatalf("newServer: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.queueMgr.Shutdown(ctx)
	}()

	// 1. Anonymous pan_list_files works on public Baidu share link.
	ls := callRPC(t, srv, "pan_list_files", map[string]any{
		"url":      "https://pan.baidu.com/s/1X11q3knRdqqJFgWAunHrIQ",
		"passcode": "fzK6",
		"base_url": mockAPI.URL,
	})
	if ls.Error != nil || ls.Result.(map[string]any)["count"] != 1 {
		t.Fatalf("anonymous baidu pan_list_files failed: %+v", ls)
	}

	// 2. pan_download with expired BDUSS returns errCodeAuthRequired cleanly.
	destDir := t.TempDir()
	expiredDL := callRPC(t, srv, "pan_download", map[string]any{
		"url":      "https://pan.baidu.com/s/1X11q3knRdqqJFgWAunHrIQ",
		"passcode": "fzK6",
		"dest_dir": destDir,
		"bduss":    "expired_short_token",
		"base_url": mockAPI.URL,
	})
	if expiredDL.Error == nil || expiredDL.Error.Code != errCodeAuthRequired {
		t.Fatalf("expected errCodeAuthRequired for expired BDUSS, got %+v", expiredDL.Error)
	}

	// 3. pan_download with valid BDUSS auto-resolves account_id, stages, downloads, and cleans up.
	dl := callRPC(t, srv, "pan_download", map[string]any{
		"url":      "https://pan.baidu.com/s/1X11q3knRdqqJFgWAunHrIQ",
		"passcode": "fzK6",
		"dest_dir": destDir,
		"bduss":    "valid_bduss",
		"base_url": mockAPI.URL,
	})
	if dl.Error != nil {
		t.Fatalf("baidu staged pan_download failed: %+v", dl.Error)
	}
	got, err := os.ReadFile(filepath.Join(destDir, "004.猜名字.mp4"))
	if err != nil || !bytes.Equal(got, filePayload) {
		t.Fatalf("downloaded 004.猜名字.mp4 mismatch: err=%v len=%d", err, len(got))
	}
	if !sawDelete.Load() {
		t.Fatalf("expected cryptographic staging cleanup to delete temporary remote copy")
	}
	stored, err := os.ReadFile(filepath.Join(stateDir, "queue.json"))
	if err != nil || bytes.Contains(stored, []byte("valid_bduss")) || bytes.Contains(stored, []byte("/cdn/004.mp4")) {
		t.Fatalf("a finished download stayed in the queue file: err=%v %s", err, stored)
	}

	// 4. Stopping in the middle still deletes the temporary copy.
	hang.Store(true)
	sawDelete.Store(false)
	done := make(chan rpcResponse, 1)
	go func() {
		done <- callRPC(t, srv, "pan_download", map[string]any{
			"url":      "https://pan.baidu.com/s/1X11q3knRdqqJFgWAunHrIQ",
			"passcode": "fzK6",
			"dest_dir": t.TempDir(),
			"bduss":    "valid_bduss",
			"base_url": mockAPI.URL,
		})
	}()
	<-hanging
	srv.stop()
	select {
	case resp := <-done:
		if resp.Error == nil || !sawDelete.Load() {
			t.Fatalf("stopped download: error=%+v deleted=%v", resp.Error, sawDelete.Load())
		}
	case <-time.After(10 * time.Second):
		t.Fatal("a stopped download kept running")
	}
}

func TestBaiduLoginPollReusesTheVisitorThatRequestedTheQRCode(t *testing.T) {
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v2/api/getqrcode":
			http.SetCookie(w, &http.Cookie{Name: "BAIDUID", Value: "visitor-1", Path: "/"})
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "sign": "qr-sign", "imgurl": "x/qr.png"})
		case "/channel/unicast":
			if c, _ := r.Cookie("BAIDUID"); c == nil || c.Value != "visitor-1" {
				t.Errorf("poll came from another visitor")
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 2})
		default:
			http.NotFound(w, r)
		}
	}))
	defer api.Close()
	srv, err := newServer(t.TempDir(), queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.queueMgr.Shutdown(ctx)
	}()

	params := map[string]any{"provider": "baidu", "base_url": api.URL, "passport_url": api.URL}
	if resp := callRPC(t, srv, "pan_login_qr", params); resp.Error != nil {
		t.Fatalf("pan_login_qr error: %+v", resp.Error)
	}
	params["session_id"] = "qr-sign"
	resp := callRPC(t, srv, "pan_login_poll", params)
	if resp.Error != nil || resp.Result.(map[string]any)["status"] != "expired" {
		t.Fatalf("unexpected poll result: %+v", resp)
	}
	if len(srv.baiduQRSessions) != 0 {
		t.Fatal("finished sign-in session was kept")
	}
}

func TestBatchProgressPlacesAFileWithinTheWholeSelection(t *testing.T) {
	sizes := []int64{100, 999, 300}
	batch := newBatch([]int{0, 2}, func(i int) int64 { return sizes[i] })
	batch.file = 1
	got := batch.metadata()
	if got["file"] != 1 || got["files"] != 2 || got["bytes_before"] != int64(100) || got["bytes_total"] != int64(400) {
		t.Fatalf("unexpected metadata: %+v", got)
	}
	sizes[0] = 0
	batch = newBatch([]int{0, 2}, func(i int) int64 { return sizes[i] })
	if got := batch.metadata(); got["bytes_total"] != int64(0) {
		t.Fatalf("an unknown size must leave the total unknown: %+v", got)
	}
}
