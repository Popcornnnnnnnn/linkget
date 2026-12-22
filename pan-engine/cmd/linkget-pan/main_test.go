package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"linkget-pan/internal/provider/mega"
	"linkget-pan/internal/queue"
)

func TestJSONRPCServerEndToEnd(t *testing.T) {
	payload := bytes.Repeat([]byte("hello-linkget-pan-"), 2048)
	wantSHA := sha256.Sum256(payload)
	httpSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Accept-Ranges", "bytes")
		w.Header().Set("Content-Length", strconv.Itoa(len(payload)))
		if r.Method == http.MethodHead {
			w.WriteHeader(http.StatusOK)
			return
		}
		rng := r.Header.Get("Range")
		if rng == "" {
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write(payload)
			return
		}
		parts := strings.SplitN(strings.TrimPrefix(rng, "bytes="), "-", 2)
		start, _ := strconv.Atoi(parts[0])
		end, _ := strconv.Atoi(parts[1])
		chunk := payload[start : end+1]
		w.Header().Set("Content-Range", "bytes "+strconv.Itoa(start)+"-"+strconv.Itoa(end)+"/"+strconv.Itoa(len(payload)))
		w.Header().Set("Content-Length", strconv.Itoa(len(chunk)))
		w.WriteHeader(http.StatusPartialContent)
		_, _ = w.Write(chunk)
	}))
	defer httpSrv.Close()

	stateDir := t.TempDir()
	destPath := filepath.Join(t.TempDir(), "out.bin")

	inR, inW := io.Pipe()
	outR, outW := io.Pipe()

	srv, err := newServer(stateDir, queue.DefaultConfig(), outW)
	if err != nil {
		t.Fatalf("newServer failed: %v", err)
	}
	serveDone := make(chan error, 1)
	go func() {
		err := srv.serve(inR)
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.queueMgr.Shutdown(ctx)
		_ = outW.Close()
		serveDone <- err
	}()

	reader := bufio.NewScanner(outR)
	sendAndWait := func(id int, method string, params any) (map[string]any, []map[string]any) {
		t.Helper()
		req := map[string]any{
			"jsonrpc": "2.0",
			"id":      id,
			"method":  method,
			"params":  params,
		}
		b, _ := json.Marshal(req)
		if _, err := inW.Write(append(b, '\n')); err != nil {
			t.Fatalf("write req: %v", err)
		}
		var events []map[string]any
		for reader.Scan() {
			var msg map[string]any
			if err := json.Unmarshal(reader.Bytes(), &msg); err != nil {
				t.Fatalf("decode line: %v", err)
			}
			if _, hasID := msg["id"]; !hasID {
				events = append(events, msg)
				continue
			}
			return msg, events
		}
		t.Fatalf("EOF before response for %s", method)
		return nil, nil
	}

	// 1. health
	resp, _ := sendAndWait(1, "health", nil)
	res := resp["result"].(map[string]any)
	if res["status"] != "ok" {
		t.Fatalf("unexpected health: %+v", resp)
	}

	// 2. detect_link
	resp, _ = sendAndWait(2, "detect_link", map[string]any{
		"input": "https://pan.baidu.com/s/1testABC 提取码: 7788",
	})
	det := resp["result"].(map[string]any)
	if det["provider"] != "baidu" || det["passcode"] != "7788" {
		t.Fatalf("unexpected detect_link: %+v", det)
	}

	// 3. set_config
	resp, _ = sendAndWait(3, "set_config", map[string]any{
		"max_concurrent":      2,
		"global_speed_limit":  0,
		"default_connections": 4,
	})
	cfgRes := resp["result"].(map[string]any)
	if int(cfgRes["max_concurrent"].(float64)) != 2 {
		t.Fatalf("unexpected set_config: %+v", cfgRes)
	}

	// 4. start_download with SHA256 verification
	resp, _ = sendAndWait(4, "start_download", map[string]any{
		"url":       httpSrv.URL + "/out.bin",
		"dest_path": destPath,
		"checksum": map[string]any{
			"algorithm": "sha256",
			"expected":  hex.EncodeToString(wantSHA[:]),
		},
	})
	taskMap := resp["result"].(map[string]any)
	taskID := taskMap["id"].(string)

	// Wait until task completes.
	deadline := time.Now().Add(5 * time.Second)
	completed := false
	for time.Now().Before(deadline) {
		listResp, _ := sendAndWait(5, "list_tasks", nil)
		tasks := listResp["result"].(map[string]any)["tasks"].([]any)
		for _, item := range tasks {
			tm := item.(map[string]any)
			if tm["id"] == taskID && tm["state"] == "completed" {
				completed = true
				break
			}
		}
		if completed {
			break
		}
		time.Sleep(25 * time.Millisecond)
	}
	if !completed {
		t.Fatalf("task %s did not complete in time", taskID)
	}

	got, err := os.ReadFile(destPath)
	if err != nil || !bytes.Equal(got, payload) {
		t.Fatalf("downloaded file mismatch: err=%v len=%d", err, len(got))
	}

	// 5. pause_task / resume_task / cancel_task / parse_share / error path
	pausedTaskResp, _ := sendAndWait(6, "start_download", map[string]any{
		"url":          httpSrv.URL + "/paused.bin",
		"dest_path":    filepath.Join(t.TempDir(), "paused.bin"),
		"start_paused": true,
	})
	pausedID := pausedTaskResp["result"].(map[string]any)["id"].(string)
	if pausedTaskResp["result"].(map[string]any)["state"] != "paused" {
		t.Fatalf("expected paused state: %+v", pausedTaskResp)
	}
	cancelResp, _ := sendAndWait(7, "cancel_task", map[string]any{"task_id": pausedID})
	if cancelResp["result"].(map[string]any)["state"] != "cancelled" {
		t.Fatalf("expected cancelled state: %+v", cancelResp)
	}
	parseResp, _ := sendAndWait(8, "parse_share", map[string]any{
		"input":                          "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Demo",
		"enable_http_tracker_supplement": true,
		"udp_blocked":                    true,
	})
	parseResult := parseResp["result"].(map[string]any)
	pol := parseResult["policy"].(map[string]any)
	if pol["no_upload"] != true || pol["allow_public_tracker_supplement"] != true {
		t.Fatalf("unexpected parse_share policy: %+v", pol)
	}
	unknownResp, _ := sendAndWait(9, "no_such_method", nil)
	if unknownResp["error"] == nil {
		t.Fatalf("expected RPC error for unknown method")
	}

	// 6. remove_task
	resp, _ = sendAndWait(10, "remove_task", map[string]any{"task_id": taskID})
	if resp["result"].(map[string]any)["removed"] != true {
		t.Fatalf("remove_task failed: %+v", resp)
	}

	// 7. shutdown
	resp, _ = sendAndWait(11, "shutdown", nil)
	if resp["result"].(map[string]any)["status"] != "shutting_down" {
		t.Fatalf("shutdown failed: %+v", resp)
	}
	_ = inW.Close()

	if err := <-serveDone; err != nil {
		t.Fatalf("serve returned error: %v", err)
	}
}

func TestJSONRPCAllSevenProvidersDispatch(t *testing.T) {
	srv, err := newServer(t.TempDir(), queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatalf("newServer: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = srv.queueMgr.Shutdown(ctx)
	}()

	call := func(method string, params any) rpcResponse {
		t.Helper()
		var rawParams json.RawMessage
		if params != nil {
			b, _ := json.Marshal(params)
			rawParams = b
		}
		return srv.handleRequest(rpcRequest{
			JSONRPC: "2.0",
			ID:      json.RawMessage("1"),
			Method:  method,
			Params:  rawParams,
		})
	}

	// 1. health lists all 8 providers.
	h := call("health", nil)
	if h.Error != nil {
		t.Fatalf("health error: %+v", h.Error)
	}
	hMap := h.Result.(map[string]any)
	provs := hMap["providers"].([]string)
	if len(provs) != 8 {
		t.Fatalf("expected 8 providers in health, got %v", provs)
	}

	// 2. list_providers returns offline capability catalog.
	lp := call("list_providers", nil)
	if lp.Error != nil {
		t.Fatalf("list_providers error: %+v", lp.Error)
	}
	caps := lp.Result.(map[string]any)["providers"].([]ProviderCapability)
	if len(caps) != 8 {
		t.Fatalf("expected 8 provider capabilities, got %d", len(caps))
	}

	// 3. Mega parse_share (valid packed file key, never leaks raw key in response).
	packedKey, err := mega.PackFileKey(
		bytes.Repeat([]byte{0x11}, 16),
		bytes.Repeat([]byte{0x22}, 8),
		bytes.Repeat([]byte{0x33}, 8),
	)
	if err != nil {
		t.Fatalf("PackFileKey: %v", err)
	}
	megaResp := call("parse_share", map[string]any{
		"input": "https://mega.nz/file/AbCdEf12#" + packedKey,
	})
	if megaResp.Error != nil {
		t.Fatalf("mega parse_share error: %+v", megaResp.Error)
	}
	megaRes := megaResp.Result.(map[string]any)
	megaInfo := megaRes["mega"].(map[string]any)
	if megaRes["provider"] != "mega" || megaInfo["id"] != "AbCdEf12" || megaInfo["key_valid"] != true {
		t.Fatalf("unexpected mega parse_share: %+v", megaRes)
	}
	// Ensure raw secret key is not leaked in detected.passcode.
	sanitizedBytes, _ := json.Marshal(megaRes["mega"])
	if strings.Contains(string(sanitizedBytes), packedKey) {
		t.Fatalf("mega secret key leaked in mega metadata")
	}

	// 4. PikPak parse_share with anonymous vs OAuth access classification.
	ppAnon := call("parse_share", map[string]any{
		"input": "https://mypikpak.com/s/VN123456?pwd=pass",
		"sample_item": map[string]any{
			"kind":             "video",
			"duration_seconds": 90,
		},
	})
	if ppAnon.Error != nil {
		t.Fatalf("pikpak anon parse_share error: %+v", ppAnon.Error)
	}
	if ppAnon.Result.(map[string]any)["auth_required"] != false {
		t.Fatalf("expected anonymous_direct for 90s PikPak video")
	}
	ppOAuth := call("parse_share", map[string]any{
		"input": "https://mypikpak.com/s/VN123456",
		"sample_item": map[string]any{
			"kind":             "video",
			"duration_seconds": 600,
		},
	})
	if ppOAuth.Error != nil || ppOAuth.Result.(map[string]any)["auth_required"] != true {
		t.Fatalf("expected requires_oauth for 600s PikPak video: %+v", ppOAuth)
	}

	// 5. Baidu, Quark, 123Pan offline parse_share + typed passcode/auth errors.
	bdResp := call("parse_share", map[string]any{
		"input": "https://pan.baidu.com/s/1abcDEF 提取码: xy12",
	})
	if bdResp.Error != nil || bdResp.Result.(map[string]any)["provider"] != "baidu" {
		t.Fatalf("baidu parse_share failed: %+v", bdResp)
	}
	bdNeedAuth := call("parse_share", map[string]any{
		"input":        "https://pan.baidu.com/s/1abcDEF 提取码: xy12",
		"fetch_remote": true,
	})
	if bdNeedAuth.Error == nil || bdNeedAuth.Error.Code != errCodeAuthRequired {
		t.Fatalf("expected errCodeAuthRequired for baidu fetch_remote without cookie, got %+v", bdNeedAuth.Error)
	}
	qkNeedPwd := call("parse_share", map[string]any{
		"input":            "https://pan.quark.cn/s/9876543210ab",
		"require_passcode": true,
	})
	if qkNeedPwd.Error == nil || qkNeedPwd.Error.Code != errCodePasscodeRequired {
		t.Fatalf("expected errCodePasscodeRequired for quark missing passcode, got %+v", qkNeedPwd.Error)
	}
	p123Resp := call("parse_share", map[string]any{
		"input": "https://www.123pan.com/s/ABCD-1234.html 提取码: 9988",
	})
	if p123Resp.Error != nil || p123Resp.Result.(map[string]any)["provider"] != "pan123" {
		t.Fatalf("pan123 parse_share failed: %+v", p123Resp)
	}

	// 6. Telegram public link + saved shorthand + strict private-DM refusal.
	tgPub := call("parse_share", map[string]any{
		"input": "https://t.me/my_channel/42",
	})
	if tgPub.Error != nil || tgPub.Result.(map[string]any)["provider"] != "telegram" {
		t.Fatalf("telegram public parse_share failed: %+v", tgPub)
	}
	tgSaved := call("parse_share", map[string]any{
		"input": "saved",
	})
	if tgSaved.Error != nil || tgSaved.Result.(map[string]any)["provider"] != "telegram" {
		t.Fatalf("telegram saved parse_share failed: %+v", tgSaved)
	}
	tgDM1 := call("parse_share", map[string]any{
		"input":       "https://t.me/friend_user",
		"dialog_kind": "private_dm",
	})
	if tgDM1.Error == nil || tgDM1.Error.Code != errCodePolicyRefused {
		t.Fatalf("expected errCodePolicyRefused for telegram dialog_kind=private_dm, got %+v", tgDM1.Error)
	}
	tgDM2 := call("parse_share", map[string]any{
		"input": "tg://user?id=123456",
	})
	if tgDM2.Error == nil || tgDM2.Error.Code != errCodePolicyRefused {
		t.Fatalf("expected errCodePolicyRefused for tg://user?id=..., got %+v", tgDM2.Error)
	}
}

func TestRemoteTorrentInspectionRequiresOptIn(t *testing.T) {
	remote := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.RequestURI() != "/album.torrent?version=2" {
			http.NotFound(w, r)
			return
		}
		io.WriteString(w, "d4:infod6:lengthi1e4:name5:a.txt12:piece lengthi16384e6:pieces20:012345678901234567897:privatei1eee")
	}))
	defer remote.Close()
	for _, fetch := range []bool{false, true} {
		params, _ := json.Marshal(parseShareParams{Input: remote.URL + "/album.torrent?version=2", FetchRemote: fetch})
		response := (&server{}).handleParseShare(rpcRequest{Method: "parse_share", Params: params})
		if response.Error != nil {
			t.Fatal(response.Error)
		}
		raw, _ := json.Marshal(response.Result)
		var result struct {
			Torrent struct {
				Private bool
				Files   []struct{ Path string }
			}
			Policy struct {
				NoUpload bool `json:"no_upload"`
				AllowDHT bool `json:"allow_dht"`
			}
		}
		if err := json.Unmarshal(raw, &result); err != nil {
			t.Fatal(err)
		}
		if fetch {
			if len(result.Torrent.Files) != 1 || result.Torrent.Files[0].Path != "a.txt" || !result.Torrent.Private || result.Policy.AllowDHT || !result.Policy.NoUpload {
				t.Fatalf("missing private torrent metadata: %s", raw)
			}
		} else if len(result.Torrent.Files) != 0 {
			t.Fatal("fetched without opt-in")
		}
	}
}
