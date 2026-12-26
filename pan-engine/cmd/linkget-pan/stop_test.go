package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"linkget-pan/internal/queue"
)

// A download that receives nothing must still stop at once and delete its temporary cloud copy.
func TestStoppingASilentDownloadDeletesItsCloudCopy(t *testing.T) {
	shutdown := func(_ *server, in io.Writer) {
		_, _ = io.WriteString(in, `{"jsonrpc":"2.0","id":2,"method":"shutdown"}`+"\n")
	}
	parentGone := func(s *server, _ io.Writer) {
		var calls atomic.Int32
		go s.watchParent(func() int { return int(min(calls.Add(1), 2)) }, time.Millisecond)
	}
	for name, c := range map[string]struct {
		stop     func(*server, io.Writer)
		slowCopy bool // stop while the cloud is still making the copy
		unread   bool // nobody reads the engine's output
	}{
		"shutdown request": {stop: shutdown},
		"parent gone":      {stop: parentGone},
		"during the copy":  {stop: shutdown, slowCopy: true},
		"output not read":  {stop: shutdown, unread: true},
	} {
		t.Run(name, func(t *testing.T) {
			started := make(chan struct{}, 8)
			finishCopy := make(chan struct{})
			deleted := make(chan struct{}, 8)
			var base string
			cloud := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				reply := func(v map[string]any) { _ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": v}) }
				switch r.URL.Path {
				case "/b/api/share/get":
					reply(map[string]any{"InfoList": []map[string]any{{"FileId": 1, "FileName": "a.mp4", "Size": 1000}}, "Next": "-1"})
				case "/b/api/share/download/info":
					_ = json.NewEncoder(w).Encode(map[string]any{"code": 5110})
				case "/b/api/file/copy":
					if c.slowCopy {
						started <- struct{}{}
						<-finishCopy
					}
					reply(map[string]any{"fileId": 7})
				case "/b/api/file/download_info":
					reply(map[string]any{"DownloadUrl": base + "/silent"})
				case "/silent":
					started <- struct{}{}
					<-r.Context().Done()
				case "/b/api/file/trash":
					deleted <- struct{}{}
					reply(nil)
				default:
					http.NotFound(w, r)
				}
			}))
			defer cloud.Close()
			base = cloud.URL

			outR, outW := io.Pipe()
			if !c.unread {
				go func() { _, _ = io.Copy(io.Discard, outR) }()
			}
			srv, err := newServer(t.TempDir(), queue.DefaultConfig(), outW)
			if err != nil {
				t.Fatal(err)
			}
			defer func() {
				ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
				defer cancel()
				srv.closeQueues(ctx)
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
			c.stop(srv, inW)
			if c.slowCopy {
				<-srv.ctx.Done()
				close(finishCopy)
			}
			select {
			case <-deleted:
			case <-time.After(5 * time.Second):
				t.Fatal("the temporary copy was not deleted")
			}
			_ = outR.Close() // only now can the unread reply end
			select {
			case <-served:
			case <-time.After(5 * time.Second):
				t.Fatal("the server kept running")
			}
		})
	}
}

// Another process may be running the tasks in the shared queue file.
func TestOneCommandDownloadLeavesTheSharedQueueAlone(t *testing.T) {
	var fetched sync.Map
	files := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fetched.Store(r.URL.Path, true)
		_, _ = io.WriteString(w, "data")
	}))
	defer files.Close()
	dir := t.TempDir()
	path := filepath.Join(dir, "queue.json")
	stored := fmt.Sprintf(`{"version":1,"config":{"max_concurrent":3},"tasks":[{"id":"other","url":"%s/other.bin","dest_path":%q,"state":"running"}]}`, files.URL, filepath.Join(dir, "other.bin"))
	if err := os.WriteFile(path, []byte(stored), 0o600); err != nil {
		t.Fatal(err)
	}
	srv, err := newServer(dir, queue.DefaultConfig(), io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		srv.closeQueues(ctx)
	}()
	if resp := callRPC(t, srv, "pan_download", map[string]any{"url": files.URL + "/mine.bin", "dest_dir": t.TempDir()}); resp.Error != nil {
		t.Fatalf("download failed: %+v", resp.Error)
	}
	if _, ok := fetched.Load("/other.bin"); ok {
		t.Fatal("another process's download was started")
	}
	if got, _ := os.ReadFile(path); string(got) != stored {
		t.Fatalf("queue file was rewritten: %s", got)
	}
	// Asking for the queue opens it and resumes its tasks.
	resp := callRPC(t, srv, "list_tasks", nil)
	if tasks := resp.Result.(map[string]any)["tasks"].([]*queue.Task); len(tasks) != 1 || tasks[0].ID != "other" {
		t.Fatalf("unexpected tasks: %+v", tasks)
	}
}
