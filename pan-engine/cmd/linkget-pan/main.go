// Command linkget-pan runs the Clean-Room MIT LinkGet Go transfer engine as a
// line-delimited JSON-RPC 2.0 daemon over stdio with streaming progress events.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"linkget-pan/internal/engine"
	"linkget-pan/internal/provider/torrent"
	"linkget-pan/internal/queue"
	"linkget-pan/internal/share"
	"linkget-pan/internal/staging"
)

const engineVersion = "0.1.0"

// JSON-RPC 2.0 error codes.
const (
	errCodeParse          = -32700
	errCodeInvalidRequest = -32600
	errCodeMethodNotFound = -32601
	errCodeInvalidParams  = -32602
	errCodeInternal       = -32603
	errCodeTaskNotFound   = -32001
	errCodeUnsupported    = -32002
)

type rpcRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id,omitempty"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params,omitempty"`
}

type rpcError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Data    any    `json:"data,omitempty"`
}

type rpcResponse struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Result  any             `json:"result,omitempty"`
	Error   *rpcError       `json:"error,omitempty"`
}

type rpcNotification struct {
	JSONRPC string `json:"jsonrpc"`
	Method  string `json:"method"`
	Params  any    `json:"params"`
}

type server struct {
	stateDir     string
	queueMgr     *queue.Manager
	stagingStore *staging.Store
	downloader   *engine.Downloader
	outMu        sync.Mutex
	out          io.Writer
	shutdownCh   chan struct{}
	shutdownOnce sync.Once
}

func newServer(stateDir string, cfg queue.Config, out io.Writer) (*server, error) {
	if err := os.MkdirAll(stateDir, 0o700); err != nil {
		return nil, fmt.Errorf("create state dir: %w", err)
	}
	stStore, err := staging.NewStore(filepath.Join(stateDir, "staging.json"))
	if err != nil {
		return nil, err
	}

	s := &server{
		stateDir:     stateDir,
		stagingStore: stStore,
		downloader:   engine.NewDownloader(nil),
		out:          out,
		shutdownCh:   make(chan struct{}),
	}

	qPath := filepath.Join(stateDir, "queue.json")
	mgr, err := queue.NewManager(qPath, cfg, s.executeTask, s.onQueueEvent)
	if err != nil {
		return nil, err
	}
	s.queueMgr = mgr
	return s, nil
}

func (s *server) writeJSONLine(v any) error {
	raw, err := json.Marshal(v)
	if err != nil {
		return err
	}
	s.outMu.Lock()
	defer s.outMu.Unlock()
	if _, err := s.out.Write(append(raw, '\n')); err != nil {
		return err
	}
	return nil
}

func (s *server) onQueueEvent(ev queue.Event) {
	_ = s.writeJSONLine(rpcNotification{
		JSONRPC: "2.0",
		Method:  "event",
		Params:  ev,
	})
}

func (s *server) executeTask(ctx context.Context, task *queue.Task, globalLimiter *engine.Limiter, onProgress func(engine.Progress)) error {
	det, _ := share.Detect(task.URL)
	targetURL := task.URL
	if det.DecodedFrom == "thunder" && det.URL != "" {
		targetURL = det.URL
	}

	var taskLimiter *engine.Limiter
	if task.SpeedLimit > 0 {
		taskLimiter = engine.NewLimiter(task.SpeedLimit)
	}

	// Route local .torrent downloads through the clean-room BitTorrent provider.
	if det.Provider == share.ProviderTorrent && det.Extra["local_file"] == "true" {
		meta, err := torrent.ParseTorrentFile(det.URL)
		if err != nil {
			return err
		}
		var peers []torrent.PeerAddr
		if rawPeers, ok := task.Metadata["peers"]; ok {
			if b, err := json.Marshal(rawPeers); err == nil {
				_ = json.Unmarshal(b, &peers)
			}
		}
		enableSupp, _ := task.Metadata["enable_http_tracker_supplement"].(bool)
		udpBlocked, _ := task.Metadata["udp_blocked"].(bool)

		_, err = torrent.Download(ctx, meta, torrent.DownloadOptions{
			DestDir:       task.DestPath,
			SelectedFiles: task.SelectedFiles,
			PolicyOptions: torrent.PolicyOptions{
				EnableHTTPTrackerSupplement: enableSupp,
				UDPBlocked:                  udpBlocked,
			},
			Peers:      peers,
			Limiter:    engine.NewCompositeLimiter(taskLimiter, globalLimiter),
			OnProgress: onProgress,
		})
		return err
	}

	// Direct HTTP/HTTPS download (including Thunder-decoded HTTP URLs and resolved direct cloud links).
	if strings.HasPrefix(strings.ToLower(targetURL), "http://") || strings.HasPrefix(strings.ToLower(targetURL), "https://") {
		conns := task.Connections
		if conns <= 0 {
			conns = s.queueMgr.Config().DefaultConnections
		}
		_, err := s.downloader.Download(ctx, engine.DownloadOptions{
			URL:           targetURL,
			DestPath:      task.DestPath,
			Headers:       task.Headers,
			Connections:   conns,
			TaskLimiter:   taskLimiter,
			GlobalLimiter: globalLimiter,
			Checksum:      task.Checksum,
			OnProgress:    onProgress,
		})
		return err
	}

	return fmt.Errorf("direct download requires an HTTP(S) URL or local .torrent file (detected provider: %s)", det.Provider)
}

func (s *server) handleRequest(req rpcRequest) rpcResponse {
	resp := rpcResponse{
		JSONRPC: "2.0",
		ID:      req.ID,
	}
	if req.JSONRPC != "" && req.JSONRPC != "2.0" {
		resp.Error = &rpcError{Code: errCodeInvalidRequest, Message: "jsonrpc must be '2.0'"}
		return resp
	}

	switch req.Method {
	case "health":
		resp.Result = map[string]any{
			"status":    "ok",
			"engine":    "linkget-pan",
			"version":   engineVersion,
			"pid":       os.Getpid(),
			"state_dir": s.stateDir,
			"config":    s.queueMgr.Config(),
		}
		return resp

	case "detect_link":
		var p struct {
			Input string `json:"input"`
			URL   string `json:"url"`
			All   bool   `json:"all"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		rawInput := p.Input
		if rawInput == "" {
			rawInput = p.URL
		}
		if p.All {
			resp.Result = map[string]any{"links": share.DetectAll(rawInput)}
			return resp
		}
		det, err := share.Detect(rawInput)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error(), Data: det}
			return resp
		}
		resp.Result = det
		return resp

	case "parse_share":
		var p struct {
			Input                       string   `json:"input"`
			URL                         string   `json:"url"`
			Passcode                    string   `json:"passcode"`
			EnableHTTPTrackerSupplement bool     `json:"enable_http_tracker_supplement"`
			UDPBlocked                  bool     `json:"udp_blocked"`
			SupplementTrackers          []string `json:"supplement_trackers"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		rawInput := p.Input
		if rawInput == "" {
			rawInput = p.URL
		}
		det, err := share.Detect(rawInput)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
			return resp
		}
		if p.Passcode != "" {
			det.Passcode = p.Passcode
		}
		out := map[string]any{
			"detected": det,
		}
		if det.Provider == share.ProviderMagnet || det.Provider == share.ProviderTorrent {
			meta, terr := torrent.ParseTarget(rawInput)
			if terr != nil {
				resp.Error = &rpcError{Code: errCodeInternal, Message: terr.Error()}
				return resp
			}
			pol := torrent.BuildSessionPolicy(meta, torrent.PolicyOptions{
				EnableHTTPTrackerSupplement: p.EnableHTTPTrackerSupplement,
				UDPBlocked:                  p.UDPBlocked,
				SupplementTrackers:          p.SupplementTrackers,
			})
			out["torrent"] = meta
			out["policy"] = pol
		}
		resp.Result = out
		return resp

	case "start_download":
		var p struct {
			ID                          string               `json:"id"`
			URL                         string               `json:"url"`
			DestPath                    string               `json:"dest_path"`
			Filename                    string               `json:"filename"`
			Passcode                    string               `json:"passcode"`
			Headers                     map[string]string    `json:"headers"`
			Checksum                    *engine.ChecksumSpec `json:"checksum"`
			Connections                 int                  `json:"connections"`
			SpeedLimit                  int64                `json:"speed_limit"`
			SelectedFiles               []int                `json:"selected_files"`
			StartPaused                 bool                 `json:"start_paused"`
			EnableHTTPTrackerSupplement bool                 `json:"enable_http_tracker_supplement"`
			UDPBlocked                  bool                 `json:"udp_blocked"`
			Peers                       []torrent.PeerAddr   `json:"peers"`
			Metadata                    map[string]any       `json:"metadata"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		det, _ := share.Detect(p.URL)
		provider := string(det.Provider)
		if provider == "" {
			provider = string(share.ProviderHTTP)
		}
		passcode := p.Passcode
		if passcode == "" {
			passcode = det.Passcode
		}
		meta := p.Metadata
		if meta == nil {
			meta = map[string]any{}
		}
		if p.EnableHTTPTrackerSupplement {
			meta["enable_http_tracker_supplement"] = true
		}
		if p.UDPBlocked {
			meta["udp_blocked"] = true
		}
		if len(p.Peers) > 0 {
			meta["peers"] = p.Peers
		}
		task, err := s.queueMgr.Add(queue.AddTaskRequest{
			ID:            p.ID,
			URL:           p.URL,
			Provider:      provider,
			DestPath:      p.DestPath,
			Filename:      p.Filename,
			Passcode:      passcode,
			Headers:       p.Headers,
			Checksum:      p.Checksum,
			Connections:   p.Connections,
			SpeedLimit:    p.SpeedLimit,
			SelectedFiles: p.SelectedFiles,
			Metadata:      meta,
			StartPaused:   p.StartPaused,
		})
		if err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		resp.Result = task
		return resp

	case "pause_task":
		var p struct {
			TaskID string `json:"task_id"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil || p.TaskID == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "task_id is required"}
			return resp
		}
		task, err := s.queueMgr.Pause(p.TaskID)
		if err != nil {
			resp.Error = mapQueueErr(err)
			return resp
		}
		resp.Result = task
		return resp

	case "resume_task":
		var p struct {
			TaskID string `json:"task_id"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil || p.TaskID == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "task_id is required"}
			return resp
		}
		task, err := s.queueMgr.Resume(p.TaskID)
		if err != nil {
			resp.Error = mapQueueErr(err)
			return resp
		}
		resp.Result = task
		return resp

	case "cancel_task":
		var p struct {
			TaskID string `json:"task_id"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil || p.TaskID == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "task_id is required"}
			return resp
		}
		task, err := s.queueMgr.Cancel(p.TaskID)
		if err != nil {
			resp.Error = mapQueueErr(err)
			return resp
		}
		resp.Result = task
		return resp

	case "remove_task":
		var p struct {
			TaskID      string `json:"task_id"`
			DeleteFiles bool   `json:"delete_files"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil || p.TaskID == "" {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "task_id is required"}
			return resp
		}
		if err := s.queueMgr.Remove(p.TaskID, p.DeleteFiles); err != nil {
			resp.Error = mapQueueErr(err)
			return resp
		}
		resp.Result = map[string]any{"removed": true, "task_id": p.TaskID}
		return resp

	case "list_tasks":
		resp.Result = map[string]any{"tasks": s.queueMgr.List()}
		return resp

	case "set_config":
		var p struct {
			MaxConcurrent      *int   `json:"max_concurrent"`
			GlobalSpeedLimit   *int64 `json:"global_speed_limit"`
			DefaultConnections *int   `json:"default_connections"`
		}
		if err := unmarshalParams(req.Params, &p); err != nil {
			resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
			return resp
		}
		cur := s.queueMgr.Config()
		if p.MaxConcurrent != nil {
			cur.MaxConcurrent = *p.MaxConcurrent
		}
		if p.GlobalSpeedLimit != nil {
			cur.GlobalSpeedLimit = *p.GlobalSpeedLimit
		}
		if p.DefaultConnections != nil {
			cur.DefaultConnections = *p.DefaultConnections
		}
		updated := s.queueMgr.SetConfig(cur)
		resp.Result = updated
		return resp

	case "shutdown":
		s.shutdownOnce.Do(func() { close(s.shutdownCh) })
		resp.Result = map[string]any{"status": "shutting_down"}
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeMethodNotFound, Message: fmt.Sprintf("unknown method %q", req.Method)}
		return resp
	}
}

func unmarshalParams(raw json.RawMessage, dst any) error {
	if len(raw) == 0 || string(raw) == "null" {
		return nil
	}
	return json.Unmarshal(raw, dst)
}

func mapQueueErr(err error) *rpcError {
	if errors.Is(err, queue.ErrTaskNotFound) {
		return &rpcError{Code: errCodeTaskNotFound, Message: err.Error()}
	}
	return &rpcError{Code: errCodeInternal, Message: err.Error()}
}

func (s *server) serve(in io.Reader) error {
	scanner := bufio.NewScanner(in)
	scanner.Buffer(make([]byte, 64*1024), 8*1024*1024)

	lineCh := make(chan string)
	errCh := make(chan error, 1)
	go func() {
		defer close(lineCh)
		for scanner.Scan() {
			lineCh <- scanner.Text()
		}
		if err := scanner.Err(); err != nil {
			errCh <- err
		}
	}()

	for {
		select {
		case <-s.shutdownCh:
			return nil
		case err := <-errCh:
			return err
		case line, ok := <-lineCh:
			if !ok {
				return nil
			}
			line = strings.TrimSpace(line)
			if line == "" {
				continue
			}
			var req rpcRequest
			if err := json.Unmarshal([]byte(line), &req); err != nil {
				_ = s.writeJSONLine(rpcResponse{
					JSONRPC: "2.0",
					ID:      json.RawMessage("null"),
					Error:   &rpcError{Code: errCodeParse, Message: err.Error()},
				})
				continue
			}
			resp := s.handleRequest(req)
			if len(req.ID) > 0 && string(req.ID) != "null" {
				_ = s.writeJSONLine(resp)
			}
			if req.Method == "shutdown" {
				return nil
			}
		}
	}
}

func defaultStateDir() string {
	home, err := os.UserHomeDir()
	if err != nil || home == "" {
		return filepath.Join(os.TempDir(), "linkget-pan-state")
	}
	return filepath.Join(home, ".local", "state", "linkget-pan")
}

func main() {
	stateDir := flag.String("state-dir", defaultStateDir(), "directory for persistent queue and staging receipts")
	maxConcurrent := flag.Int("max-concurrent", 3, "maximum concurrent downloads")
	globalSpeed := flag.Int64("global-speed-limit", 0, "global speed limit in bytes/sec (0 = unlimited)")
	showVersion := flag.Bool("version", false, "print engine version and exit")
	flag.Parse()

	if *showVersion {
		fmt.Printf("linkget-pan %s\n", engineVersion)
		return
	}

	cfg := queue.DefaultConfig()
	if *maxConcurrent > 0 {
		cfg.MaxConcurrent = *maxConcurrent
	}
	if *globalSpeed >= 0 {
		cfg.GlobalSpeedLimit = *globalSpeed
	}

	srv, err := newServer(*stateDir, cfg, os.Stdout)
	if err != nil {
		fmt.Fprintf(os.Stderr, "linkget-pan startup failed: %v\n", err)
		os.Exit(1)
	}

	sigCh := make(chan os.Signal, 1)
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM)
	go func() {
		<-sigCh
		srv.shutdownOnce.Do(func() { close(srv.shutdownCh) })
	}()

	serveErr := srv.serve(os.Stdin)

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.queueMgr.Shutdown(ctx)

	if serveErr != nil {
		fmt.Fprintf(os.Stderr, "linkget-pan serve error: %v\n", serveErr)
		os.Exit(1)
	}
}
