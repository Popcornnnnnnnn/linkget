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
