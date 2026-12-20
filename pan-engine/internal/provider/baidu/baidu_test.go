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

	redacted := RedactSecrets("BDUSS=mysecret123; https://pan.baidu.com/x?randsk=abc&token=xyz&ok=1")
	if strings.Contains(redacted, "mysecret123") || strings.Contains(redacted, "abc") || strings.Contains(redacted, "xyz") {
		t.Fatalf("secrets leaked after RedactSecrets: %s", redacted)
	}
	if !strings.Contains(redacted, "ok=1") {
		t.Fatalf("non-sensitive param removed: %s", redacted)
	}
}
