package baidu

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"linkget-pan/internal/staging"
)

func TestBaiduVerifyListSearchAndErrors(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/share/verify":
			_ = r.ParseForm()
			pwd := r.FormValue("pwd")
			switch pwd {
			case "ok88":
				_ = json.NewEncoder(w).Encode(map[string]any{
					"errno":    0,
					"randsk":   "secret_randsk_xyz",
					"share_id": 1001,
					"uk":       2002,
				})
			case "bad1":
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -9, "err_msg": "wrong pwd"})
			case "cap1":
				_ = json.NewEncoder(w).Encode(map[string]any{
					"errno":     -62,
					"err_msg":   "need captcha",
					"vcode_str": "vc-999",
					"img":       "https://pan.baidu.com/genimage?token=capsecret&id=1",
				})
			case "exp1":
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -7, "err_msg": "expired"})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 31034, "err_msg": "rate limit"})
			}
		case "/share/list":
			dir := r.URL.Query().Get("dir")
			if dir == "" || dir == "/" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"errno":    0,
					"has_more": 0,
					"list": []map[string]any{
						{"fs_id": 11, "path": "/docs", "server_filename": "docs", "size": 0, "isdir": 1},
						{"fs_id": 12, "path": "/readme.txt", "server_filename": "readme.txt", "size": 512, "isdir": 0, "md5": "AABBCCDD"},
					},
				})
				return
			}
			if dir == "/docs" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"errno":    0,
					"has_more": 0,
					"list": []map[string]any{
						{"fs_id": 13, "path": "/docs/report_final.pdf", "server_filename": "report_final.pdf", "size": 4096, "isdir": 0, "md5": "00112233"},
					},
				})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "list": []any{}})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client(), BDUSS: "topsecret_bduss_val"})
	ctx := context.Background()

	sess, err := p.VerifyPasscode(ctx, "1abcDEF", "ok88")
	if err != nil {
		t.Fatalf("VerifyPasscode valid failed: %v", err)
	}
	if !sess.Verified || sess.ShareID != 1001 || sess.UK != 2002 {
		t.Fatalf("unexpected session: %+v", sess)
	}

	if _, err := p.VerifyPasscode(ctx, "1abcDEF", "bad1"); !errors.Is(err, ErrPasscodeInvalid) {
		t.Fatalf("expected ErrPasscodeInvalid, got %v", err)
	}
	if _, err := p.VerifyPasscode(ctx, "1abcDEF", "exp1"); !errors.Is(err, ErrShareExpired) {
		t.Fatalf("expected ErrShareExpired, got %v", err)
	}
	if _, err := p.VerifyPasscode(ctx, "1abcDEF", "lim1"); !errors.Is(err, ErrRateLimited) {
		t.Fatalf("expected ErrRateLimited, got %v", err)
	}
	_, capErr := p.VerifyPasscode(ctx, "1abcDEF", "cap1")
	ce, ok := IsCaptchaRequired(capErr)
	if !ok || ce.CaptchaID != "vc-999" {
		t.Fatalf("expected CaptchaError, got %v", capErr)
	}
	if strings.Contains(ce.Error(), "capsecret") {
		t.Fatalf("captcha error leaked secret query param: %s", ce.Error())
	}

	matches, err := p.SearchFiles(ctx, sess, "/", "report")
	if err != nil {
		t.Fatalf("SearchFiles failed: %v", err)
	}
	if len(matches) != 1 || matches[0].FSID != 13 || matches[0].MD5 != "00112233" {
		t.Fatalf("unexpected search results: %+v", matches)
	}
}

func TestBaiduDirectVsStagedTransferAndOwnershipProtection(t *testing.T) {
	var deleteCalls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/sharedownload":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"list": []map[string]any{
					{"fs_id": 55, "dlink": "https://d.pcs.baidu.com/file/direct?sign=s1", "md5": "deadbeef", "size": 2048},
				},
			})
		case "/share/transfer":
			_ = r.ParseForm()
			targetDir := r.FormValue("path")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"extra": map[string]any{
					"list": []map[string]any{
						{"from": "/movie.mp4", "to": targetDir + "/movie.mp4", "to_fs_id": 99001},
					},
				},
			})
		case "/rest/2.0/xpan/multimedia":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"list": []map[string]any{
					{"fs_id": 99001, "dlink": "https://d.pcs.baidu.com/file/staged", "md5": "deadbeef", "size": 2048},
				},
			})
		case "/api/filemanager":
			deleteCalls.Add(1)
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	store, err := staging.NewStore(filepath.Join(t.TempDir(), "staging.json"))
	if err != nil {
		t.Fatalf("NewStore: %v", err)
	}
	p := New(Config{
		BaseURL:      srv.URL,
		HTTPClient:   srv.Client(),
		BDUSS:        "bduss_secret",
		AccountID:    "acct-baidu-1",
		StagingStore: store,
	})
	ctx := context.Background()
	sess := ShareSession{ShortURL: "s1", ShareID: 10, UK: 20, Randsk: "r1", Verified: true}
	item := ShareItem{FSID: 55, Name: "../../movie.mp4", Path: "/movie.mp4", Size: 2048, MD5: "deadbeef"}

	// SVIP direct download succeeds without staging
	direct, err := p.ResolveDirectDownload(ctx, sess, item, true)
	if err != nil {
		t.Fatalf("SVIP direct download failed: %v", err)
	}
	if direct.UsedStaging || direct.ChecksumType != "md5" || direct.Checksum != "deadbeef" {
		t.Fatalf("unexpected direct spec: %+v", direct)
	}

	// Non-SVIP falls back cleanly to staging transfer with signed StagingReceipt
	if _, err := p.ResolveDirectDownload(ctx, sess, item, false); !errors.Is(err, ErrDirectDownloadUnavailable) {
		t.Fatalf("expected ErrDirectDownloadUnavailable for non-SVIP, got %v", err)
	}
	staged, err := p.StageTransfer(ctx, sess, item, "task-77")
	if err != nil {
		t.Fatalf("StageTransfer failed: %v", err)
	}
	if !strings.HasPrefix(staged.RemotePath, "/.linkget-staging/task-77/") {
		t.Fatalf("expected sanitized staging path, got %q", staged.RemotePath)
	}

	stagedSpec, err := p.DownloadStaged(ctx, staged, item)
	if err != nil {
		t.Fatalf("DownloadStaged failed: %v", err)
	}
	if !stagedSpec.UsedStaging || stagedSpec.Receipt == nil {
		t.Fatalf("expected UsedStaging with receipt: %+v", stagedSpec)
	}

	// Wrong task ID MUST NOT delete remote cloud copy
	if err := p.CleanupStaged(ctx, staged.Receipt, "wrong-task"); !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner for wrong task, got %v", err)
	}
	if deleteCalls.Load() != 0 {
		t.Fatalf("remote delete called despite unverified owner")
	}

	// Tampered receipt MUST NOT delete remote cloud copy
	tampered := staged.Receipt
	tampered.RemotePath = "/user-important/movie.mp4"
	if err := p.CleanupStaged(ctx, tampered, "task-77"); !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner for tampered path, got %v", err)
	}
	if deleteCalls.Load() != 0 {
		t.Fatalf("remote delete called despite tampered receipt")
	}

	// Valid receipt deletes once; replay fails with ErrUnverifiedOwner
	if err := p.CleanupStaged(ctx, staged.Receipt, "task-77"); err != nil {
		t.Fatalf("CleanupStaged with valid receipt failed: %v", err)
	}
	if deleteCalls.Load() != 1 {
		t.Fatalf("expected exactly 1 remote delete, got %d", deleteCalls.Load())
	}
	if err := p.CleanupStaged(ctx, staged.Receipt, "task-77"); !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("expected consumed receipt to be rejected, got %v", err)
	}
}

func TestBaiduQRLoginAccountAndSecretRedaction(t *testing.T) {
	var pollStep atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v2/api/getqrcode":
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "sign": "qr-sign-1", "imgurl": "passport.baidu.com/qr.png"})
		case "/channel/unicast":
			step := pollStep.Add(1)
			switch step {
			case 1:
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 1})
			case 2:
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "channel_v": `{"status":1}`})
			case 3:
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "channel_v": `{"status":0,"bduss":"fresh_bduss_secret"}`})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 2})
			}
		case "/rest/2.0/xpan/nas":
			if !strings.Contains(r.Header.Get("Cookie"), "BDUSS=fresh_bduss_secret") {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -6})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno":      0,
				"uk":         8888,
				"baidu_name": "tester",
				"vip_type":   2,
				"total":      5000000,
				"used":       12345,
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, PassportURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	qr, err := p.RequestQR(ctx)
	if err != nil || qr.Sign != "qr-sign-1" {
		t.Fatalf("RequestQR failed: %+v %v", qr, err)
	}
	r1, _ := p.PollQR(ctx, qr)
	r2, _ := p.PollQR(ctx, qr)
	r3, _ := p.PollQR(ctx, qr)
	r4, _ := p.PollQR(ctx, qr)
	if r1.Status != QRStatusWaiting || r2.Status != QRStatusScanned || r3.Status != QRStatusConfirmed || r4.Status != QRStatusExpired {
		t.Fatalf("unexpected QR state transitions: %v -> %v -> %v -> %v", r1.Status, r2.Status, r3.Status, r4.Status)
	}

	acct, err := p.CheckAccount(ctx)
	if err != nil || !acct.IsSVIP || acct.AccountID != "8888" {
		t.Fatalf("CheckAccount unexpected: %+v %v", acct, err)
	}

	redacted := RedactSecrets("BDUSS=mysecret123; https://pan.baidu.com/x?randsk=abc&token=xyz&channel_id=qrsecret&gid=qrsecret&ok=1")
	if strings.Contains(redacted, "mysecret123") || strings.Contains(redacted, "qrsecret") || strings.Contains(redacted, "abc") || strings.Contains(redacted, "xyz") {
		t.Fatalf("secrets leaked after RedactSecrets: %s", redacted)
	}
	if !strings.Contains(redacted, "ok=1") {
		t.Fatalf("non-sensitive param removed: %s", redacted)
	}
}

func TestBaiduNormalizeShortURLAndHexChecksum(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"1X11q3knRdqqJFgWAunHrIQ", "X11q3knRdqqJFgWAunHrIQ"},
		{"X11q3knRdqqJFgWAunHrIQ", "X11q3knRdqqJFgWAunHrIQ"},
		{"https://pan.baidu.com/s/1X11q3knRdqqJFgWAunHrIQ?pwd=fzK6", "X11q3knRdqqJFgWAunHrIQ"},
		{"https://pan.baidu.com/share/init?surl=X11q3knRdqqJFgWAunHrIQ", "X11q3knRdqqJFgWAunHrIQ"},
		{"1", "1"},
		{"", ""},
	}
	for _, tc := range cases {
		if got := NormalizeShortURL(tc.in); got != tc.want {
			t.Errorf("NormalizeShortURL(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}

	if !IsValidHexChecksum("deadbeef0123456789abcdef01234567") {
		t.Fatalf("expected valid hex md5 to pass")
	}
	if IsValidHexChecksum("cc981bd6eq1f32c283c3e178c60e9a31") {
		t.Fatalf("expected Baidu obfuscated non-hex md5 to fail IsValidHexChecksum")
	}
	if IsValidHexChecksum("") {
		t.Fatalf("expected empty checksum to fail")
	}
}

func TestBaiduRealWireVerifyListBDCLNDAndStringFields(t *testing.T) {
	const rawShare = "1X11q3knRdqqJFgWAunHrIQ"
	const strippedSurl = "X11q3knRdqqJFgWAunHrIQ"
	const encodedRandsk = "abc%2Fdef%2B123%3D%3D"

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/share/verify":
			gotSurl := r.URL.Query().Get("surl")
			if gotSurl != strippedSurl {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 105, "show_msg": "link invalid"})
				return
			}
			if !strings.Contains(r.Header.Get("Referer"), "/share/init?surl="+strippedSurl) {
				t.Errorf("unexpected verify Referer: %q", r.Header.Get("Referer"))
			}
			_ = r.ParseForm()
			if r.FormValue("pwd") != "fzK6" {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -9, "show_msg": "提取码错误"})
				return
			}
			http.SetCookie(w, &http.Cookie{Name: "BDCLND", Value: encodedRandsk, Path: "/"})
			http.SetCookie(w, &http.Cookie{Name: "PANPSC", Value: "panpsc_tok", Path: "/"})
			// Real Baidu /share/verify omits share_id and uk.
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno":      0,
				"err_msg":    "",
				"request_id": 140361690671266780,
				"randsk":     encodedRandsk,
			})
		case "/share/list":
			if r.URL.Query().Get("shorturl") != strippedSurl {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": 140, "show_msg": "啊哦，链接出错了"})
				return
			}
			if r.URL.Query().Get("web") != "5" || r.URL.Query().Get("clienttype") != "0" || r.URL.Query().Get("root") != "1" {
				t.Errorf("unexpected /share/list query: %s", r.URL.RawQuery)
			}
			cookieHdr := r.Header.Get("Cookie")
			if strings.Contains(cookieHdr, "%252F") {
				t.Errorf("BDCLND was double-encoded in Cookie header: %q", cookieHdr)
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -9, "show_msg": "提取码验证失败"})
				return
			}
			if !strings.Contains(cookieHdr, "BDCLND="+encodedRandsk) || !strings.Contains(cookieHdr, "PANPSC=panpsc_tok") {
				t.Errorf("missing expected BDCLND/PANPSC cookies: %q", cookieHdr)
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -9})
				return
			}
			// Real Baidu /share/list encodes fs_id, isdir, size, server_mtime as JSON strings.
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno":    0,
				"share_id": 22874928593,
				"uk":       2432473435,
				"list": []map[string]any{
					{
						"fs_id":           "575303898682645",
						"isdir":           "0",
						"md5":             "cc981bd6eq1f32c283c3e178c60e9a31",
						"path":            "/吴彦忠全部合集/猜名字/004.猜名字.mp4",
						"server_filename": "004.猜名字.mp4",
						"server_mtime":    "1793151220",
						"size":            "113353270",
					},
				},
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	sess, err := p.VerifyPasscode(ctx, rawShare, "fzK6")
	if err != nil {
		t.Fatalf("VerifyPasscode failed: %v", err)
	}
	if sess.ShortURL != strippedSurl {
		t.Fatalf("expected normalized ShortURL %q, got %q", strippedSurl, sess.ShortURL)
	}
	if sess.SeKey != "abc/def+123==" {
		t.Fatalf("expected unescaped SeKey, got %q", sess.SeKey)
	}

	items, err := p.ListFilesWithSession(ctx, &sess, "/")
	if err != nil {
		t.Fatalf("ListFilesWithSession failed: %v", err)
	}
	if sess.ShareID != 22874928593 || sess.UK != 2432473435 {
		t.Fatalf("expected session ShareID/UK populated from /share/list, got %+v", sess)
	}
	if len(items) != 1 || items[0].FSID != 575303898682645 || items[0].Name != "004.猜名字.mp4" || items[0].Size != 113353270 || items[0].IsDir {
		t.Fatalf("unexpected real-wire item: %+v", items)
	}

	// Verify errno=140 maps to ErrShareExpired.
	if _, err := p.ListFiles(ctx, ShareSession{ShortURL: "bad_surl"}, "/"); !errors.Is(err, ErrShareExpired) {
		t.Fatalf("expected errno=140 to map to ErrShareExpired, got %v", err)
	}
}

func TestBaiduQRTokenExchangeAndWebLoginStatusAndEncryptedDirectFallback(t *testing.T) {
	var sawQRExchange, sawFilemetas atomic.Bool
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/channel/unicast":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno":     0,
				"channel_v": `{"status":0,"v":"one_time_32char_qr_confirm_token"}`,
			})
		case "/v3/login/main/qrbdusslogin":
			if r.URL.Query().Get("bduss") != "one_time_32char_qr_confirm_token" {
				t.Errorf("unexpected qrbdusslogin bduss param")
			}
			sawQRExchange.Store(true)
			http.SetCookie(w, &http.Cookie{Name: "BDUSS", Value: "REAL_LONG_BDUSS_VALUE_1234567890", Path: "/"})
			_, _ = w.Write([]byte(`{"code":"110000","errInfo":{"no":"0","msg":""}}`))
		case "/disk/home":
			http.SetCookie(w, &http.Cookie{Name: "STOKEN", Value: "REAL_STOKEN_VALUE", Path: "/"})
			w.WriteHeader(http.StatusOK)
		case "/api/loginStatus":
			ck := r.Header.Get("Cookie")
			if !strings.Contains(ck, "BDUSS=REAL_LONG_BDUSS_VALUE_1234567890") || !strings.Contains(ck, "STOKEN=REAL_STOKEN_VALUE") {
				_ = json.NewEncoder(w).Encode(map[string]any{"errno": -6, "show_msg": "账户已过期"})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"login_info": map[string]any{
					"uk":       "987654321",
					"username": "realuser",
					"vip_type": 2,
				},
			})
		case "/share/tplconfig":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"data":  map[string]any{"sign": "sig123", "timestamp": 1700000000},
			})
		case "/api/sharedownload":
			// Real Baidu web returns encrypted string for list when direct download unavailable.
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"list":  "base64EncryptedPayloadString==",
			})
		case "/api/filemetas":
			sawFilemetas.Store(true)
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"info": []map[string]any{
					{
						"fs_id": "5555",
						"dlink": "https://d.pcs.baidu.com/file/web_staged",
						"md5":   "cc981bd6eq1f32c283c3e178c60e9a31",
						"size":  "1024",
					},
				},
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, PassportURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	poll, err := p.PollQR(ctx, QRSession{Sign: "qr-sign-live"})
	if err != nil {
		t.Fatalf("PollQR failed: %v", err)
	}
	if !sawQRExchange.Load() || poll.Status != QRStatusConfirmed || poll.BDUSS != "REAL_LONG_BDUSS_VALUE_1234567890" || poll.SToken != "REAL_STOKEN_VALUE" {
		t.Fatalf("unexpected QR exchange result: status=%v hasBDUSS=%v hasSToken=%v", poll.Status, poll.BDUSS != "", poll.SToken != "")
	}

	acct, err := p.CheckAccount(ctx)
	if err != nil {
		t.Fatalf("CheckAccount via /api/loginStatus failed: %v", err)
	}
	if acct.AccountID != "987654321" || acct.Username != "realuser" || !acct.IsSVIP {
		t.Fatalf("unexpected account info: %+v", acct)
	}

	// Encrypted string "list" in /api/sharedownload cleanly returns ErrDirectDownloadUnavailable.
	sess := ShareSession{ShortURL: "X11q3knRdqqJFgWAunHrIQ", ShareID: 22874928593, UK: 2432473435, Randsk: "r%2F1", SeKey: "r/1", Verified: true}
	item := ShareItem{FSID: 575303898682645, Name: "004.猜名字.mp4", Size: 1024, MD5: "cc981bd6eq1f32c283c3e178c60e9a31"}
	if _, err := p.ResolveDirectDownload(ctx, sess, item, true); !errors.Is(err, ErrDirectDownloadUnavailable) {
		t.Fatalf("expected ErrDirectDownloadUnavailable for encrypted string list, got %v", err)
	}

	// DownloadStaged uses real /api/filemetas and omits obfuscated non-hex MD5.
	spec, err := p.DownloadStaged(ctx, StageResult{RemoteID: "5555", RemotePath: "/.linkget-staging/t1/004.猜名字.mp4"}, item)
	if err != nil {
		t.Fatalf("DownloadStaged via /api/filemetas failed: %v", err)
	}
	if !sawFilemetas.Load() || spec.URL != "https://d.pcs.baidu.com/file/web_staged" || spec.Checksum != "" || spec.ChecksumType != "" {
		t.Fatalf("unexpected staged spec: %+v", spec)
	}
}

func TestPollQRLongPollTimeoutReturnsWaiting(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// Simulate Baidu /channel/unicast long-poll holding the connection open past pollCtx timeout.
		<-r.Context().Done()
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, PassportURL: srv.URL, HTTPClient: srv.Client()})
	p.qrPollTimeout = 80 * time.Millisecond

	res, err := p.PollQR(context.Background(), QRSession{Sign: "qr-longpoll-sign"})
	if err != nil {
		t.Fatalf("expected nil error on long-poll timeout, got %v", err)
	}
	if res.Status != QRStatusWaiting {
		t.Fatalf("expected QRStatusWaiting on long-poll timeout, got %v", res.Status)
	}
}

func TestResolveDirectDownloadSelfOwnedShareSkipsStaging(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/filemetas":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"errno": 0,
				"info": []map[string]any{
					{
						"fs_id": "575303898682645",
						"dlink": "https://d.pcs.baidu.com/file/self_owned_clip",
						"md5":   "0123456789abcdef0123456789abcdef",
						"size":  113353270,
					},
				},
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, BDUSS: "TEST_BDUSS", AccountID: "2432473435", HTTPClient: srv.Client()})
	sess := ShareSession{ShortURL: "X11q3knRdqqJFgWAunHrIQ", ShareID: 22874928593, UK: 2432473435, Verified: true}
	item := ShareItem{FSID: 575303898682645, Name: "004.猜名字.mp4", Path: "/吴彦忠全部合集/猜名字/004.猜名字.mp4", Size: 113353270}

	spec, err := p.ResolveDirectDownload(context.Background(), sess, item, false)
	if err != nil {
		t.Fatalf("expected self-owned share direct download to succeed without SVIP/staging, got %v", err)
	}
	if spec.UsedStaging || spec.Receipt != nil {
		t.Fatalf("self-owned share must never use staging or issue delete receipt: %+v", spec)
	}
	if spec.URL != "https://d.pcs.baidu.com/file/self_owned_clip" || spec.Size != 113353270 {
		t.Fatalf("unexpected direct download spec: %+v", spec)
	}
}

func TestBaiduQRSignInKeepsOneVisitorThroughout(t *testing.T) {
	var gid string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		visitor, _ := r.Cookie("BAIDUID")
		sameVisitor := visitor != nil && visitor.Value == "visitor-1"
		switch r.URL.Path {
		case "/v2/api/getqrcode":
			gid = r.URL.Query().Get("gid")
			http.SetCookie(w, &http.Cookie{Name: "BAIDUID", Value: "visitor-1", Path: "/"})
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "sign": "qr-sign", "imgurl": "passport.baidu.com/qr.png"})
		case "/channel/unicast":
			if !sameVisitor || gid == "" || r.URL.Query().Get("gid") != gid {
				t.Errorf("poll came from another visitor")
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0, "channel_v": `{"status":0,"v":"one-time"}`})
		case "/v3/login/main/qrbdusslogin":
			if !sameVisitor {
				_, _ = w.Write([]byte(`{"errInfo":{"no":"310005","msg":"expired"}}`))
				return
			}
			http.SetCookie(w, &http.Cookie{Name: "BDUSS", Value: "real-bduss", Path: "/"})
			http.SetCookie(w, &http.Cookie{Name: "STOKEN", Value: "real-stoken", Path: "/"})
			_, _ = w.Write([]byte(`{"errInfo":{"no":"0","msg":""}}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, PassportURL: srv.URL, HTTPClient: srv.Client()})
	qr, err := p.RequestQR(context.Background())
	if err != nil {
		t.Fatalf("RequestQR failed: %v", err)
	}
	res, err := p.PollQR(context.Background(), qr)
	if err != nil || res.Status != QRStatusConfirmed || res.BDUSS != "real-bduss" {
		t.Fatalf("sign-in not confirmed: status=%v err=%v", res.Status, err)
	}
	if strings.Contains(res.Cookie, "BAIDUID") {
		t.Fatal("visitor cookie must not be stored with the credentials")
	}
}

func TestBaiduTransferRefusalKeepsBaidusReason(t *testing.T) {
	var reply map[string]any
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/share/transfer" {
			_ = json.NewEncoder(w).Encode(reply)
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"errno": 0})
	}))
	defer srv.Close()
	store, err := staging.NewStore(filepath.Join(t.TempDir(), "staging.json"))
	if err != nil {
		t.Fatal(err)
	}
	p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client(), BDUSS: "b", AccountID: "a", StagingStore: store})
	transfer := func(r map[string]any) error {
		reply = r
		_, err := p.StageTransfer(context.Background(), ShareSession{ShareID: 1, UK: 2}, ShareItem{FSID: 3, Name: "a.mp4"}, "task")
		return err
	}
	for _, r := range []map[string]any{
		{"errno": -10},
		{"errno": 20},
		{"errno": 12, "info": []map[string]any{{"errno": -10}}},
		{"errno": 0, "info": []map[string]any{{"errno": -10}}},
	} {
		if err := transfer(r); !errors.Is(err, ErrDriveFull) {
			t.Fatalf("%v: expected ErrDriveFull, got %v", r, err)
		}
	}
	err = transfer(map[string]any{"errno": 111, "show_msg": "当前还有未完成的任务"})
	if err == nil || !strings.Contains(err.Error(), "(code 111) 当前还有未完成的任务") {
		t.Fatalf("Baidu's own message was lost: %v", err)
	}
	if err := transfer(map[string]any{"errno": 0, "info": []map[string]any{{"errno": 0}}}); err != nil {
		t.Fatalf("an accepted transfer failed: %v", err)
	}
	// The copy is deleted by its path, so a path outside this task's folder must never get a receipt.
	err = transfer(map[string]any{"errno": 0, "extra": map[string]any{"list": []map[string]any{{"to": "/.linkget-staging/other/a.mp4", "to_fs_id": 9}}}})
	if !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("a foreign path was accepted: %v", err)
	}
	for _, s := range []string{"bdstoken=abc123 x", "https://pan.baidu.com/share/transfer?bdstoken=abc123", `{"bdstoken":"abc123"}`, "randsk=abc123"} {
		if got := RedactSecrets(s); strings.Contains(got, "abc123") {
			t.Fatalf("secret left in %q", got)
		}
	}
}
