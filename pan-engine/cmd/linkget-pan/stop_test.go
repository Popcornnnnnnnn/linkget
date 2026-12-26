package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"

	"linkget-pan/internal/queue"
)

// A download that receives nothing must still stop at once and delete its temporary cloud copy.
func TestStoppingASilentDownloadDeletesItsCloudCopy(t *testing.T) {
	for name, stop := range map[string]func(*server, io.Writer){
		"shutdown request": func(_ *server, in io.Writer) {
			_, _ = io.WriteString(in, `{"jsonrpc":"2.0","id":2,"method":"shutdown"}`+"\n")
		},
		"parent gone": func(s *server, _ io.Writer) {
			var calls atomic.Int32
			go s.watchParent(func() int { return int(min(calls.Add(1), 2)) }, time.Millisecond)
		},
	} {
		t.Run(name, func(t *testing.T) {
			started := make(chan struct{}, 8)
			var deleted atomic.Int32
			var base string
			cloud := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				reply := func(v map[string]any) { _ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": v}) }
				switch r.URL.Path {
				case "/b/api/share/get":
					reply(map[string]any{"InfoList": []map[string]any{{"FileId": 1, "FileName": "a.mp4", "Size": 1000}}, "Next": "-1"})
				case "/b/api/share/download/info":
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 5110})
				case "/b/api/file/copy":
					reply(map[string]any{"fileId": 7})
				case "/b/api/file/download_info":
					reply(map[string]any{"DownloadUrl": base + "/silent"})
				case "/silent":
					started <- struct{}{}
					<-r.Context().Done()
				case "/b/api/file/trash":
					deleted.Add(1)
					reply(nil)
				default:
					http.NotFound(w, r)
				}
			}))
			defer cloud.Close()
			base = cloud.URL

			srv, err := newServer(t.TempDir(), queue.DefaultConfig(), io.Discard)
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
				defer cancel()
				_ = srv.queueMgr.Shutdown(ctx)
			}()
			inR, inW := io.Pipe()
			defer inW.Close()
			served := make(chan error, 1)
			go func() { served <- srv.serve(inR) }()
			req, _ := json.Marshal(map[string]any{"jsonrpc": "2.0", "id": 1, "method": "pan_download", "params": map[string]any{
				"url": "https://www.123pan.com/s/ABCD-9999.html", "dest_dir": t.TempDir(), "base_url": base, "access_token": "t", "account_id": "a",
			}})
			_, _ = inW.Write(append(req, '\n'))
			select {
			case <-started:
			case err := <-served:
				t.Fatalf("server ended early: %v", err)
			case <-time.After(5 * time.Second):
				t.Fatal("the download never started")
			}
			stop(srv, inW)
			select {
			case <-served:
			case <-time.After(5 * time.Second):
				t.Fatal("the server kept running")
			}
			if deleted.Load() != 1 {
				t.Fatalf("the temporary copy was deleted %d times", deleted.Load())
			}
		})
	}
}
