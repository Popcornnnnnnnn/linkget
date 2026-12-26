package quark

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"

	"linkget-pan/internal/engine"
	"linkget-pan/internal/staging"
)

func TestQuarkVerifyPaginateSearchAndTransportClassification(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/1/clouddrive/share/sharepage/token":
			var req map[string]string
			_ = json.NewDecoder(r.Body).Decode(&req)
			switch req["passcode"] {
			case "qk99":
				_ = json.NewEncoder(w).Encode(map[string]any{
					"code": 0,
					"data": map[string]any{"stoken": "secret_stoken_abc", "title": "Quark Pack"},
				})
			case "wrong":
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 41008, "message": "bad passcode"})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 41004, "message": "expired"})
			}
		case "/1/clouddrive/share/sharepage/detail":
			pdir := r.URL.Query().Get("pdir_fid")
			page := r.URL.Query().Get("_page")
			if pdir == "0" && page == "1" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"code":     0,
					"metadata": map[string]any{"_total": 2, "_page": 1, "_size": 1},
					"data": map[string]any{
						"list": []map[string]any{
							{"fid": "dir1", "file_name": "SubFolder", "dir": true, "share_fid_token": "tok0"},
						},
					},
				})
				return
			}
			if pdir == "0" && page == "2" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"code":     0,
					"metadata": map[string]any{"_total": 2, "_page": 2, "_size": 1},
					"data": map[string]any{
						"list": []map[string]any{
							{"fid": "f1", "file_name": "notes.txt", "size": 128, "dir": false, "crc64": "111222333", "share_fid_token": "tok1"},
						},
					},
				})
				return
			}
			if pdir == "dir1" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"code":     0,
					"metadata": map[string]any{"_total": 1, "_page": 1, "_size": 50},
					"data": map[string]any{
						"list": []map[string]any{
							{"fid": "f2", "file_name": "archive_4k.mkv", "size": 99999, "dir": false, "crc64": "9876543210", "share_fid_token": "tok2"},
						},
					},
				})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"list": []any{}}})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	sess, err := p.VerifyPasscode(ctx, "pwd123", "qk99")
	if err != nil || !sess.Verified || sess.SToken != "secret_stoken_abc" {
		t.Fatalf("VerifyPasscode failed: %+v %v", sess, err)
	}
	if _, err := p.VerifyPasscode(ctx, "pwd123", "wrong"); !errors.Is(err, ErrPasscodeInvalid) {
		t.Fatalf("expected ErrPasscodeInvalid, got %v", err)
	}
	if _, err := p.VerifyPasscode(ctx, "pwd123", "expired"); !errors.Is(err, ErrShareExpired) {
		t.Fatalf("expected ErrShareExpired, got %v", err)
	}

	page1, hasMore, err := p.ListFiles(ctx, sess, "0", 1, 1)
	if err != nil || !hasMore || len(page1) != 1 {
		t.Fatalf("expected page 1 with hasMore=true, got len=%d hasMore=%v err=%v", len(page1), hasMore, err)
	}

	matches, err := p.SearchFiles(ctx, sess, "0", "4k")
	if err != nil {
		t.Fatalf("SearchFiles failed: %v", err)
	}
	if len(matches) != 1 || matches[0].FID != "f2" || matches[0].CRC64 != "9876543210" {
		t.Fatalf("unexpected Quark search results: %+v", matches)
	}

	// Transport retry classification
	if ok, hint := ClassifyTransportError(io.ErrUnexpectedEOF); !ok || hint != "eof_reconnect" {
		t.Fatalf("unexpected EOF hint: %v %q", ok, hint)
	}
	if ok, hint := ClassifyTransportError(tls.RecordHeaderError{Msg: "bad record"}); !ok || hint != "tls_retry" {
		t.Fatalf("unexpected TLS hint: %v %q", ok, hint)
	}
	if ok, hint := ClassifyTransportError(syscall.ECONNRESET); !ok || hint != "conn_reset" {
		t.Fatalf("unexpected reset hint: %v %q", ok, hint)
	}
}

func TestQuarkDirectFirstThenStagingFallbackAndOwnership(t *testing.T) {
	var refuseDirect atomic.Bool
	var saveCalls atomic.Int32
	var deleteCalls atomic.Int32

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/1/clouddrive/file/download":
			var req struct {
				FIDs   []string `json:"fids"`
				SToken string   `json:"stoken"`
			}
			_ = json.NewDecoder(r.Body).Decode(&req)
			if refuseDirect.Load() && req.SToken != "" {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 41020, "message": "direct download refused"})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": []map[string]any{
					{"fid": req.FIDs[0], "download_url": "https://dl.quark.cn/file?kps=secret&id=1", "size": 4096, "crc64": "123456789"},
				},
			})
		case "/1/clouddrive/share/sharepage/save":
			saveCalls.Add(1)
			var req map[string]any
			_ = json.NewDecoder(r.Body).Decode(&req)
			dir, _ := req["to_pdir_path"].(string)
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{
					"save_as_top_fids": []string{"staged-fid-7"},
					"remote_path":      dir + "/clip.mp4",
				},
			})
		case "/1/clouddrive/file/delete":
			deleteCalls.Add(1)
			_ = json.NewEncoder(w).Encode(map[string]any{"code": 0})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	store, err := staging.NewStore(filepath.Join(t.TempDir(), "quark-staging.json"))
	if err != nil {
		t.Fatalf("NewStore: %v", err)
	}
	p := New(Config{
		BaseURL:      srv.URL,
		HTTPClient:   srv.Client(),
		Cookie:       "__pus=secret_cookie",
		AccountID:    "quark-u1",
		StagingStore: store,
	})
	ctx := context.Background()
	sess := ShareSession{PwdID: "p1", SToken: "st1", Verified: true}
	item := ShareItem{FID: "f9", ShareFIDToken: "ft9", Name: "clip.mp4", Size: 4096, CRC64: "123456789"}

	// 1. Direct download succeeds WITHOUT calling save/staging
	refuseDirect.Store(false)
	spec, err := p.ResolveDownload(ctx, sess, item, "task-direct")
	if err != nil {
		t.Fatalf("direct ResolveDownload failed: %v", err)
	}
	if spec.UsedStaging || saveCalls.Load() != 0 || spec.ChecksumType != engine.AlgoCRC64ECMA || spec.Checksum != "123456789" {
		t.Fatalf("expected direct CRC64-ECMA without staging, got %+v saveCalls=%d", spec, saveCalls.Load())
	}

	// 2. When Quark explicitly refuses direct download, falls back to staging + receipt
	refuseDirect.Store(true)
	stagedSpec, err := p.ResolveDownload(ctx, sess, item, "task-fallback")
	if err != nil {
		t.Fatalf("fallback ResolveDownload failed: %v", err)
	}
	if !stagedSpec.UsedStaging || stagedSpec.Receipt == nil || saveCalls.Load() != 1 {
		t.Fatalf("expected staging fallback with receipt, got %+v", stagedSpec)
	}

	// Wrong task refuses remote delete
	if err := p.CleanupStaged(ctx, *stagedSpec.Receipt, "wrong-task"); !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner, got %v", err)
	}
	if deleteCalls.Load() != 0 {
		t.Fatalf("delete called without ownership proof")
	}

	// Valid task deletes staged copy cleanly
	if err := p.CleanupStaged(ctx, *stagedSpec.Receipt, "task-fallback"); err != nil {
		t.Fatalf("CleanupStaged failed: %v", err)
	}
	if deleteCalls.Load() != 1 {
		t.Fatalf("expected 1 delete call, got %d", deleteCalls.Load())
	}
}

func TestQuarkQRLoginAccountAndRedaction(t *testing.T) {
	var step atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/cas/ajax/getTokenForQrcodeLogin":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"status": 2000000,
				"data":   map[string]any{"members": map[string]any{"token": "qr-tok-1"}},
			})
		case "/cas/ajax/getServiceTicketByQrcodeToken":
			switch step.Add(1) {
			case 1:
				_ = json.NewEncoder(w).Encode(map[string]any{"status": 50004001})
			case 2:
				_ = json.NewEncoder(w).Encode(map[string]any{"status": 50004003})
			case 3:
				_ = json.NewEncoder(w).Encode(map[string]any{
					"status": 2000000,
					"data":   map[string]any{"members": map[string]any{"cookie": "__pus=confirmed_quark_cookie"}},
				})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"status": 50004002})
			}
		case "/1/clouddrive/member":
			if !strings.Contains(r.Header.Get("Cookie"), "__pus=confirmed_quark_cookie") {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 40100})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"member_id": "m-42", "nickname": "qtest", "member_type": "SUPER_VIP", "total_capacity": 6000000, "use_capacity": 1000},
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	p := New(Config{BaseURL: srv.URL, PassportURL: srv.URL, HTTPClient: srv.Client()})
	ctx := context.Background()

	qr, err := p.RequestQR(ctx)
	if err != nil || qr.Token != "qr-tok-1" {
		t.Fatalf("RequestQR failed: %+v %v", qr, err)
	}
	p1, _ := p.PollQR(ctx, qr)
	p2, _ := p.PollQR(ctx, qr)
	p3, _ := p.PollQR(ctx, qr)
	p4, _ := p.PollQR(ctx, qr)
	if p1.Status != QRStatusWaiting || p2.Status != QRStatusScanned || p3.Status != QRStatusConfirmed || p4.Status != QRStatusExpired {
		t.Fatalf("unexpected QR transitions: %v %v %v %v", p1.Status, p2.Status, p3.Status, p4.Status)
	}

	acct, err := p.CheckAccount(ctx)
	if err != nil || !acct.IsVIP || acct.AccountID != "m-42" {
		t.Fatalf("CheckAccount unexpected: %+v %v", acct, err)
	}

	redacted := RedactSecrets("__pus=supersecret; https://dl.quark.cn/a?kps=k123&stoken=s456&ok=2")
	if strings.Contains(redacted, "supersecret") || strings.Contains(redacted, "k123") || strings.Contains(redacted, "s456") {
		t.Fatalf("secrets leaked: %s", redacted)
	}
}

func TestQuarkOnlyEverDeletesItsOwnCopy(t *testing.T) {
	saved := func(ids []string, path string) map[string]any {
		return map[string]any{"task_id": "t1", "save_as_top_fids": ids, "remote_path": path}
	}
	for name, c := range map[string]struct {
		reply map[string]any
		want  []string
	}{
		"no ID":              {saved(nil, ""), nil},
		"the shared file":    {saved([]string{"f9"}, ""), nil},
		"another folder":     {saved([]string{"copy"}, "/.linkget-staging/other/clip.mp4"), nil},
		"copy without a URL": {saved([]string{"copy"}, "/.linkget-staging/task/clip.mp4"), []string{"copy"}},
	} {
		t.Run(name, func(t *testing.T) {
			var deleted []string
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch r.URL.Path {
				case "/1/clouddrive/file/download":
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 41020})
				case "/1/clouddrive/share/sharepage/save":
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": c.reply})
				case "/1/clouddrive/file/delete":
					var req struct {
						Files []string `json:"filelist"`
					}
					_ = json.NewDecoder(r.Body).Decode(&req)
					deleted = append(deleted, req.Files...)
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 0})
				}
			}))
			defer srv.Close()
			store, err := staging.NewStore(filepath.Join(t.TempDir(), "staging.json"))
			if err != nil {
				t.Fatal(err)
			}
			p := New(Config{BaseURL: srv.URL, HTTPClient: srv.Client(), Cookie: "c", AccountID: "a", StagingStore: store})
			if _, err := p.ResolveDownload(context.Background(), ShareSession{PwdID: "p"}, ShareItem{FID: "f9", Name: "clip.mp4"}, "task"); err == nil {
				t.Fatal("expected an error")
			}
			if !slices.Equal(deleted, c.want) {
				t.Fatalf("deleted %v, want %v", deleted, c.want)
			}
		})
	}
}
