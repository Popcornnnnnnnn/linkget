package pikpak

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

	"linkget-pan/internal/engine"
	"linkget-pan/internal/staging"
)

func TestParseShareURLAndClassifyAccess(t *testing.T) {
	ref, err := ParseShareURL("https://mypikpak.com/s/VNShare123/Folder9 提取码: AB12")
	if err != nil {
		t.Fatalf("ParseShareURL: %v", err)
	}
	if ref.ShareID != "VNShare123" || ref.ParentID != "Folder9" || ref.PassCode != "AB12" {
		t.Fatalf("unexpected ref: %+v", ref)
	}

	if _, err := ParseShareURL("https://example.com/s/123"); !errors.Is(err, ErrInvalidShareURL) {
		t.Fatalf("expected ErrInvalidShareURL, got %v", err)
	}

	cases := []struct {
		name string
		item ShareItem
		want AccessMode
	}{
		{"image", ShareItem{Name: "pic.jpg", MimeType: "image/jpeg"}, AccessAnonymousDirect},
		{"audio", ShareItem{Name: "song.flac", MimeType: "audio/flac"}, AccessAnonymousDirect},
		{"short_video_120s", ShareItem{Name: "clip.mp4", MimeType: "video/mp4", DurationSeconds: 120}, AccessAnonymousDirect},
		{"long_video_121s", ShareItem{Name: "movie.mp4", MimeType: "video/mp4", DurationSeconds: 121}, AccessRequiresOAuth},
		{"unknown_duration_video", ShareItem{Name: "stream.mkv", MimeType: "video/x-matroska", DurationSeconds: 0}, AccessRequiresOAuth},
		{"archive_file", ShareItem{Name: "bundle.zip", MimeType: "application/zip"}, AccessRequiresOAuth},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := ClassifyAccess(tc.item); got != tc.want {
				t.Fatalf("ClassifyAccess(%s) = %s, want %s", tc.name, got, tc.want)
			}
		})
	}
}

func TestOAuthDeviceFlowAndTokenRedaction(t *testing.T) {
	var polls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/auth/device/code":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"device_code":      "dev_code_1",
				"user_code":        "ABCD-1234",
				"verification_uri": "https://mypikpak.com/device",
				"expires_in":       300,
				"interval":         1,
			})
		case "/v1/auth/device/token":
			if polls.Add(1) == 1 {
				_ = json.NewEncoder(w).Encode(map[string]any{"status": "pending"})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"status":        "authorized",
				"access_token":  "SECRET_ACCESS_TOKEN",
				"refresh_token": "SECRET_REFRESH_TOKEN",
				"token_type":    "Bearer",
				"sub":           "acct_42",
				"expires_in":    7200,
			})
		case "/v1/auth/token":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"access_token":  "REFRESHED_ACCESS_TOKEN",
				"refresh_token": "REFRESHED_REFRESH_TOKEN",
				"token_type":    "Bearer",
				"sub":           "acct_42",
				"expires_in":    7200,
			})
		}
	}))
	defer srv.Close()

	client := NewClient(srv.Client())
	client.AuthBaseURL = srv.URL

	sess, err := client.StartDeviceAuth(context.Background())
	if err != nil || sess.UserCode != "ABCD-1234" {
		t.Fatalf("StartDeviceAuth: %+v err=%v", sess, err)
	}
	res1, err := client.PollDeviceAuth(context.Background(), sess.DeviceCode)
	if err != nil || res1.Status != "pending" {
		t.Fatalf("first poll expected pending, got %+v err=%v", res1, err)
	}
	res2, err := client.PollDeviceAuth(context.Background(), sess.DeviceCode)
	if err != nil || res2.Status != "authorized" || res2.Token == nil {
		t.Fatalf("second poll expected authorized, got %+v err=%v", res2, err)
	}
	redacted := res2.Token.String()
	if strings.Contains(redacted, "SECRET_ACCESS_TOKEN") || strings.Contains(redacted, "SECRET_REFRESH_TOKEN") {
		t.Fatalf("token String() leaked secret: %s", redacted)
	}

	refreshed, err := client.RefreshToken(context.Background(), res2.Token.RefreshToken)
	if err != nil || refreshed.AccessToken != "REFRESHED_ACCESS_TOKEN" {
		t.Fatalf("RefreshToken failed: %+v err=%v", refreshed, err)
	}
}

func TestListSearchStageTransferAndOwnershipProtection(t *testing.T) {
	var trashCalls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/drive/v1/share/detail":
			parentID := r.URL.Query().Get("parent_id")
			if parentID == "" {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"files": []map[string]any{
						{"id": "dir1", "name": "Lectures", "kind": "drive#folder", "size": "0"},
						{"id": "img1", "name": "cover.png", "kind": "drive#file", "mime_type": "image/png", "size": "2048", "hash": "aa11bb22"},
					},
				})
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{
				"files": []map[string]any{
					{
						"id":               "vid1",
						"parent_id":        "dir1",
						"name":             "full_movie.mp4",
						"kind":             "drive#file",
						"mime_type":        "video/mp4",
						"size":             "524288000",
						"duration_seconds": 3600,
						"hash":             "0123456789abcdef0123456789abcdef01234567",
					},
				},
			})
		case "/drive/v1/share/restore":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"remote_id":    "staged_remote_99",
				"download_url": "https://cdn.mypikpak.com/dl/staged_remote_99",
				"gcid":         "0123456789abcdef0123456789abcdef01234567",
			})
		case "/drive/v1/files:batchTrash":
			trashCalls.Add(1)
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`{"task_id":"trash_1"}`))
		}
	}))
	defer srv.Close()

	client := NewClient(srv.Client())
	client.APIBaseURL = srv.URL
	client.AccessToken = "valid_oauth_token"

	found, err := client.SearchShare(context.Background(), "VNShare123", "AB12", "movie")
	if err != nil {
		t.Fatalf("SearchShare: %v", err)
	}
	if len(found) != 1 || found[0].Path != "Lectures/full_movie.mp4" {
		t.Fatalf("unexpected search results: %+v", found)
	}
	if found[0].AccessMode != AccessRequiresOAuth || found[0].ChecksumSpec.Algorithm != engine.AlgoGCID {
		t.Fatalf("unexpected item metadata: %+v", found[0])
	}

	store, err := staging.NewStore(filepath.Join(t.TempDir(), "staging.json"))
	if err != nil {
		t.Fatalf("NewStore: %v", err)
	}

	staged, err := client.StageTransfer(context.Background(), "acct_42", "task_1", "VNShare123", "AB12", found[0], store)
	if err != nil {
		t.Fatalf("StageTransfer: %v", err)
	}
	if staged.ChecksumSpec.Algorithm != engine.AlgoGCID || staged.QuotaWarning == "" {
		t.Fatalf("unexpected staged transfer: %+v", staged)
	}

	// Wrong account MUST be rejected and NEVER call PikPak batchTrash.
	if _, err := client.CleanupStagedTransfer(context.Background(), staged.Receipt, "wrong_account", "task_1", store); !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner for wrong account, got %v", err)
	}
	if trashCalls.Load() != 0 {
		t.Fatalf("batchTrash was called despite unverified owner!")
	}

	// Valid owner cleanup succeeds once and returns cloud trash quota warning.
	warn, err := client.CleanupStagedTransfer(context.Background(), staged.Receipt, "acct_42", "task_1", store)
	if err != nil {
		t.Fatalf("CleanupStagedTransfer valid: %v", err)
	}
	if !strings.Contains(strings.ToLower(warn), "quota") {
		t.Fatalf("expected trash quota warning, got %q", warn)
	}
	if trashCalls.Load() != 1 {
		t.Fatalf("expected exactly 1 batchTrash call, got %d", trashCalls.Load())
	}

	// Replaying the consumed receipt MUST be refused without calling batchTrash again.
	if _, err := client.CleanupStagedTransfer(context.Background(), staged.Receipt, "acct_42", "task_1", store); !errors.Is(err, staging.ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner on replay, got %v", err)
	}
	if trashCalls.Load() != 1 {
		t.Fatalf("batchTrash called again on consumed receipt!")
	}
}
