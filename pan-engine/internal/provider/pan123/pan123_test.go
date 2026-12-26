package pan123

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"testing"

	"linkget-pan/internal/staging"
)

func TestPan123ShareInfoRecursiveSearchAndExpiredDetection(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/b/api/share/get":
			key := r.URL.Query().Get("shareKey")
			pwd := r.URL.Query().Get("SharePwd")
			parent := r.URL.Query().Get("ParentFileId")
			if key == "expired-key" {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 5103, "message": "expired"})
				return
			}
			if key == "expired-flag" {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"Expired": true}})
				return
			}
			if pwd != "p123" {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 5104, "message": "invalid passcode"})
				return
			}
			if parent == "0" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"code": 0,
					"data": map[string]any{
						"ShareName": "Sample Bundle",
						"Next":      "-1",
						"InfoList": []map[string]any{
							{"FileId": 100, "ParentFileId": 0, "FileName": "Videos", "Type": 1},
							{"FileId": 101, "ParentFileId": 0, "FileName": "index.txt", "Type": 0, "Size": 64, "Etag": "aaa111"},
						},
					},
				})
				return
			}
			if parent == "100" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"code": 0,
					"data": map[string]any{
						"Next": "-1",
						"InfoList": []map[string]any{
							{"FileId": 102, "ParentFileId": 100, "FileName": "demo_hd.mp4", "Type": 0, "Size": 8192, "Etag": "cafebabe", "S3KeyFlag": "180-0"},
						},
					},
				})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"Next": "-1", "InfoList": []any{}}})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	if _, err := p.GetShareInfo(ctx, "expired-key", "p123"); !errors.Is(err, ErrShareExpired) {
		t.Fatalf("expected ErrShareExpired for 5103, got %v", err)
	}
	if _, err := p.GetShareInfo(ctx, "expired-flag", "p123"); !errors.Is(err, ErrShareExpired) {
		t.Fatalf("expected ErrShareExpired for Expired=true, got %v", err)
	}
	if _, err := p.GetShareInfo(ctx, "valid-key", "wrong"); !errors.Is(err, ErrPasscodeInvalid) {
		t.Fatalf("expected ErrPasscodeInvalid, got %v", err)
	}

	sess, err := p.GetShareInfo(ctx, "valid-key", "p123")
	if err != nil || !sess.Verified || sess.ShareName != "Sample Bundle" {
		t.Fatalf("GetShareInfo failed: %+v %v", sess, err)
	}

	matches, err := p.SearchFiles(ctx, sess, 0, "demo_hd")
	if err != nil {
		t.Fatalf("SearchFiles failed: %v", err)
	}
	if len(matches) != 1 || matches[0].FileID != 102 || matches[0].MD5 != "cafebabe" {
		t.Fatalf("unexpected search results: %+v", matches)
	}
}

func TestPan123SharerTrafficDirectAndExhaustedStagingFallback(t *testing.T) {
	var trafficExhausted atomic.Bool
	var copyCalls atomic.Int32
	var trashCalls atomic.Int32

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/b/api/share/download/info":
			if trafficExhausted.Load() {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 5110, "message": "sharer traffic exhausted"})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{
					"DownloadURL": "https://cdn.123pan.cn/direct?auth_key=sec123",
					"Etag":        "cafebabe",
					"Size":        8192,
				},
			})
		case "/b/api/file/copy":
			copyCalls.Add(1)
			var req map[string]any
			_ = json.NewDecoder(r.Body).Decode(&req)
			targetDir, _ := req["targetPath"].(string)
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{
					"fileId":     77001,
					"remotePath": targetDir + "/demo_hd.mp4",
				},
			})
		case "/b/api/file/download_info":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{
					"DownloadUrl": "https://cdn.123pan.cn/staged?auth_key=sec456",
				},
			})
		case "/b/api/file/trash":
			trashCalls.Add(1)
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	store, err := staging.NewStore(filepath.Join(t.TempDir(), "pan123-staging.json"))
	if err != nil {
		t.Fatalf("NewStore: %v", err)
	}
	p := New(Config{
		BaseURL:      srv.URL,
		HTTPClient:   srv.Client(),
		AccessToken:  "tok_secret_123",
		AccountID:    "u123",
		StagingStore: store,
	})
	ctx := context.Background()
	sess := ShareSession{ShareKey: "k1", Passcode: "p123", Verified: true}
	item := ShareItem{FileID: 102, Name: "demo_hd.mp4", Size: 8192, MD5: "cafebabe", Etag: "cafebabe", S3KeyFlag: "180-0"}

	// 1. Direct download uses sharer's traffic with zero staging copies
	trafficExhausted.Store(false)
	direct, err := p.ResolveDownload(ctx, sess, item, "task-1")
	if err != nil {
		t.Fatalf("direct ResolveDownload failed: %v", err)
	}
	if direct.UsedStaging || !direct.UsedSharerTraffic || copyCalls.Load() != 0 || direct.ChecksumType != "md5" {
		t.Fatalf("unexpected direct spec: %+v", direct)
	}

	// 2. When sharer traffic is exhausted, falls back to staging with signed StagingReceipt
	trafficExhausted.Store(true)
	stagedSpec, err := p.ResolveDownload(ctx, sess, item, "task-2")
	if err != nil {
		t.Fatalf("staging fallback ResolveDownload failed: %v", err)
	}
	if !stagedSpec.UsedStaging || stagedSpec.UsedSharerTraffic || stagedSpec.Receipt == nil || copyCalls.Load() != 1 {
		t.Fatalf("unexpected staged spec: %+v", stagedSpec)
	}

	// Ownership verification blocks wrong task from trashing cloud copy
	if err := p.CleanupStaged(ctx, *stagedSpec.Receipt, "wrong-task"); !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner, got %v", err)
	}
	if trashCalls.Load() != 0 {
		t.Fatalf("remote trash called without verified owner")
	}

	// Valid receipt trashes staged copy cleanly
	if err := p.CleanupStaged(ctx, *stagedSpec.Receipt, "task-2"); err != nil {
		t.Fatalf("CleanupStaged failed: %v", err)
	}
	if trashCalls.Load() != 1 {
		t.Fatalf("expected 1 trash call, got %d", trashCalls.Load())
	}
}

func TestPan123QRTokenLoginAndRedaction(t *testing.T) {
	var step atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/b/api/user/qrcode/create":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"uuid": "u-qr-1", "qrUrl": "https://www.123pan.com/qr/u-qr-1"},
			})
		case "/b/api/user/qrcode/check":
			switch step.Add(1) {
			case 1:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"state": 0}})
			case 2:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"state": 1}})
			case 3:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"state": 2, "token": "jwt_secret_token"}})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"state": 3}})
			}
		case "/b/api/user/info":
			if r.Header.Get("Authorization") != "Bearer jwt_secret_token" {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 401})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"UID": 505, "Nickname": "panuser", "Vip": true, "SpacePermanent": 2000000, "SpaceUsed": 1024},
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	qr, err := p.RequestQR(ctx)
	if err != nil || qr.UUID != "u-qr-1" {
		t.Fatalf("RequestQR failed: %+v %v", qr, err)
	}
	r1, _ := p.PollQR(ctx, qr)
	r2, _ := p.PollQR(ctx, qr)
	r3, _ := p.PollQR(ctx, qr)
	r4, _ := p.PollQR(ctx, qr)
	if r1.Status != QRStatusWaiting || r2.Status != QRStatusScanned || r3.Status != QRStatusConfirmed || r4.Status != QRStatusExpired {
		t.Fatalf("unexpected QR transitions: %v %v %v %v", r1.Status, r2.Status, r3.Status, r4.Status)
	}

	acct, err := p.CheckAccount(ctx)
	if err != nil || !acct.IsVIP || acct.AccountID != "505" {
		t.Fatalf("CheckAccount unexpected: %+v %v", acct, err)
	}

	redacted := RedactSecrets("Authorization: Bearer jwt_secret_token https://cdn.123pan.cn/f?auth_key=k999&ok=1")
	if strings.Contains(redacted, "jwt_secret_token") || strings.Contains(redacted, "k999") {
		t.Fatalf("secrets leaked: %s", redacted)
	}
}

func TestPan123LiveLoginHostQRFlow(t *testing.T) {
	var step atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/user/qr-code/generate":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"uniID": "uni-123-live", "url": "https://yun.123pan.cn/wx-app-login.html"},
			})
		case "/api/user/qr-code/result":
			switch step.Add(1) {
			case 1:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"loginStatus": 0}})
			case 2:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"loginStatus": 1}})
			case 3:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"loginStatus": 2}})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"loginStatus": 3}})
			}
		case "/api/user/qr-code/wx_code":
			if step.Load() < 3 {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"wxCode": ""}})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"wxCode": "wx_code_live_99"}})
		case "/api/user/sign_in":
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			if body["wechat_code"] != "wx_code_live_99" {
				t.Errorf("unexpected sign_in payload: %+v", body)
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"token": "jwt_live_token_123"}})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, LoginURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	qr, err := p.RequestQR(ctx)
	if err != nil || qr.UUID != "uni-123-live" || qr.QRURL != "https://yun.123pan.cn/wx-app-login.html?uniID=uni-123-live" {
		t.Fatalf("RequestQR unexpected: %+v %v", qr, err)
	}
	r1, _ := p.PollQR(ctx, qr)
	r2, _ := p.PollQR(ctx, qr)
	r3, err3 := p.PollQR(ctx, qr)
	r4, _ := p.PollQR(ctx, qr)
	if r1.Status != QRStatusWaiting || r2.Status != QRStatusScanned || err3 != nil || r3.Status != QRStatusConfirmed || r3.AccessToken != "jwt_live_token_123" || r4.Status != QRStatusExpired {
		t.Fatalf("unexpected live QR flow: r1=%+v r2=%+v r3=%+v err3=%v r4=%+v", r1, r2, r3, err3, r4)
	}
}

func TestPan123CheckAccountReportsRejectedToken(t *testing.T) {
	for _, code := range []int{401, codeNotSignedIn} {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
			_ = json.NewEncoder(w).Encode(map[string]any{"code": code, "message": "未登录"})
		}))
		_, err := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client(), AccessToken: "old"}).CheckAccount(context.Background())
		srv.Close()
		if !errors.Is(err, ErrAuthRequired) {
			t.Fatalf("code %d: want ErrAuthRequired, got %v", code, err)
		}
	}
}

func TestPan123OnlyEverDeletesItsOwnCopy(t *testing.T) {
	for name, c := range map[string]struct {
		reply map[string]any
		want  []string
	}{
		"no ID":              {map[string]any{}, nil},
		"the shared file":    {map[string]any{"fileId": 102}, nil},
		"another folder":     {map[string]any{"fileId": 7, "remotePath": "/.linkget-staging/other/a.mp4"}, nil},
		"copy without a URL": {map[string]any{"fileId": 7, "remotePath": "/.linkget-staging/task/a.mp4"}, []string{"7"}},
	} {
		t.Run(name, func(t *testing.T) {
			var deleted []string
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch r.URL.Path {
				case "/b/api/share/download/info":
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 5110})
				case "/b/api/file/copy":
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": c.reply})
				case "/b/api/file/download_info":
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 1})
				case "/b/api/file/trash":
					var req struct {
						Files []struct {
							ID string `json:"fileId"`
						} `json:"fileTrashInfoList"`
					}
					_ = json.NewDecoder(r.Body).Decode(&req)
					for _, f := range req.Files {
						deleted = append(deleted, f.ID)
					}
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 0})
				}
			}))
			defer srv.Close()
			store, err := staging.NewStore(filepath.Join(t.TempDir(), "staging.json"))
			if err != nil {
				t.Fatal(err)
			}
			p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client(), AccessToken: "t", AccountID: "a", StagingStore: store})
			if _, err := p.ResolveDownload(context.Background(), ShareSession{ShareKey: "k"}, ShareItem{FileID: 102, Name: "a.mp4"}, "task"); err == nil {
				t.Fatal("expected an error")
			}
			if !slices.Equal(deleted, c.want) {
				t.Fatalf("deleted %v, want %v", deleted, c.want)
			}
		})
	}
}
