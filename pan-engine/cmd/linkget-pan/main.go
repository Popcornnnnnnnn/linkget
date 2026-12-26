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
	"linkget-pan/internal/provider/baidu"
	"linkget-pan/internal/provider/mega"
	"linkget-pan/internal/provider/pan123"
	"linkget-pan/internal/provider/pikpak"
	"linkget-pan/internal/provider/quark"
	"linkget-pan/internal/provider/telegram"
	"linkget-pan/internal/provider/torrent"
	"linkget-pan/internal/queue"
	"linkget-pan/internal/share"
	"linkget-pan/internal/staging"
)

const engineVersion = "0.2.0"

// SupportedProviders lists every provider wired into linkget-pan.
var SupportedProviders = []string{
	"baidu",
	"quark",
	"pan123",
	"mega",
	"pikpak",
	"telegram",
	"torrent",
	"direct",
}

// JSON-RPC 2.0 error codes.
const (
	errCodeParse            = -32700
	errCodeInvalidRequest   = -32600
	errCodeMethodNotFound   = -32601
	errCodeInvalidParams    = -32602
	errCodeInternal         = -32603
	errCodeTaskNotFound     = -32001
	errCodeUnsupported      = -32002
	errCodeAuthRequired     = -32003
	errCodePasscodeRequired = -32004
	errCodePolicyRefused    = -32005
)

// ProviderCapability describes a provider's offline capability and auth summary.
type ProviderCapability struct {
	Name                   string   `json:"name"`
	DisplayName            string   `json:"display_name"`
	Kind                   string   `json:"kind"`
	AuthMode               string   `json:"auth_mode"`
	AuthRequired           bool     `json:"auth_required"`
	AnonymousSupported     bool     `json:"anonymous_supported"`
	SupportsPasscode       bool     `json:"supports_passcode"`
	SupportsSelectiveFiles bool     `json:"supports_selective_files"`
	SupportsStagingProof   bool     `json:"supports_staging_proof"`
	ChecksumAlgorithms     []string `json:"checksum_algorithms"`
	Notes                  string   `json:"notes"`
}

func providerCatalog() []ProviderCapability {
	return []ProviderCapability{
		{
			Name:                   "baidu",
			DisplayName:            "Baidu Netdisk",
			Kind:                   "cloud_share",
			AuthMode:               "qr_or_cookie",
			AuthRequired:           true,
			AnonymousSupported:     false,
			SupportsPasscode:       true,
			SupportsSelectiveFiles: true,
			SupportsStagingProof:   true,
			ChecksumAlgorithms:     []string{engine.AlgoMD5},
			Notes:                  "Supports QR/cookie auth, passcode verification, SVIP direct links, and cryptographically proven staging cleanup.",
		},
		{
			Name:                   "quark",
			DisplayName:            "Quark Drive",
			Kind:                   "cloud_share",
			AuthMode:               "qr_or_cookie",
			AuthRequired:           true,
			AnonymousSupported:     false,
			SupportsPasscode:       true,
			SupportsSelectiveFiles: true,
			SupportsStagingProof:   true,
			ChecksumAlgorithms:     []string{engine.AlgoCRC64ECMA},
			Notes:                  "Direct-download-first with CRC64-ECMA verification and cryptographically proven staging fallback.",
		},
		{
			Name:                   "pan123",
			DisplayName:            "123Pan",
			Kind:                   "cloud_share",
			AuthMode:               "qr_or_token",
			AuthRequired:           false,
			AnonymousSupported:     true,
			SupportsPasscode:       true,
			SupportsSelectiveFiles: true,
			SupportsStagingProof:   true,
			ChecksumAlgorithms:     []string{engine.AlgoMD5},
			Notes:                  "Uses sharer free traffic first; falls back to cryptographically proven staging only when needed.",
		},
		{
			Name:                   "mega",
			DisplayName:            "Mega.nz",
			Kind:                   "cloud_share",
			AuthMode:               "none_public",
			AuthRequired:           false,
			AnonymousSupported:     true,
			SupportsPasscode:       false,
			SupportsSelectiveFiles: true,
			SupportsStagingProof:   false,
			ChecksumAlgorithms:     []string{engine.AlgoMegaAESCTMAC},
			Notes:                  "Zero-login public file/folder share decryption with streaming AES-128-CTR and CBC-MAC verification.",
		},
		{
			Name:                   "pikpak",
			DisplayName:            "PikPak",
			Kind:                   "cloud_share",
			AuthMode:               "anonymous_or_oauth",
			AuthRequired:           false,
			AnonymousSupported:     true,
			SupportsPasscode:       true,
			SupportsSelectiveFiles: true,
			SupportsStagingProof:   true,
			ChecksumAlgorithms:     []string{engine.AlgoGCID},
			Notes:                  "Anonymous direct download for images, audio, and videos <=120s; OAuth device login + staging proof for larger files.",
		},
		{
			Name:                   "telegram",
			DisplayName:            "Telegram",
			Kind:                   "telegram",
			AuthMode:               "explicit_api_credentials_and_qr_or_phone",
			AuthRequired:           true,
			AnonymousSupported:     false,
			SupportsPasscode:       false,
			SupportsSelectiveFiles: true,
			SupportsStagingProof:   false,
			ChecksumAlgorithms:     []string{engine.AlgoSHA256},
			Notes:                  "Read-only channels/groups/bots/Saved Messages over strict IPv4-only transport; private 1:1 friend DMs are refused.",
		},
		{
			Name:                   "torrent",
			DisplayName:            "BitTorrent / Magnet / Thunder",
			Kind:                   "torrent",
			AuthMode:               "none",
			AuthRequired:           false,
			AnonymousSupported:     true,
			SupportsPasscode:       false,
			SupportsSelectiveFiles: true,
			SupportsStagingProof:   false,
			ChecksumAlgorithms:     []string{"sha1"},
			Notes:                  "Selective file picking, SHA-1 piece verification, strict no-seeding (NoUpload + drop on completion), and strict private-torrent tracker/DHT/PEX isolation.",
		},
		{
			Name:                   "direct",
			DisplayName:            "Direct HTTP(S) / Thunder",
			Kind:                   "direct",
			AuthMode:               "none",
			AuthRequired:           false,
			AnonymousSupported:     true,
			SupportsPasscode:       false,
			SupportsSelectiveFiles: false,
			SupportsStagingProof:   false,
			ChecksumAlgorithms:     []string{engine.AlgoMD5, engine.AlgoSHA256, engine.AlgoCRC64ECMA, engine.AlgoCRC64ISO, engine.AlgoGCID},
			Notes:                  "Multi-connection HTTP Range downloader with work-stealing, slow-connection watchdog, speed limits, and durable .part + .state.json resume.",
		},
	}
}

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
	stateDir           string
	downloads          *queue.Manager // of the running command; never stored
	queueMgr           *queue.Manager // stored and shared by all processes; opened on first use
	stagingStore       *staging.Store
	downloader         *engine.Downloader
	out                io.Writer
	lines              chan outLine
	shutdownCh         chan struct{}
	shutdownOnce       sync.Once
	ctx                context.Context // ends when the server stops
	cancel             context.CancelFunc
	tgMu               sync.Mutex
	tgSessions         map[string]*activeTGSession
	baiduQRMu          sync.Mutex
	baiduQRSessions    map[string]*baidu.Provider
	tgTransportFactory func(cfg telegram.GotdConfig) (telegram.MTProtoTransport, func(), error)
}

func newServer(stateDir string, cfg queue.Config, out io.Writer) (*server, error) {
	if err := os.MkdirAll(stateDir, 0o700); err != nil {
		return nil, fmt.Errorf("create state dir: %w", err)
	}
	stStore, err := staging.NewStore(filepath.Join(stateDir, "staging.json"))
	if err != nil {
		return nil, err
	}

	ctx, cancel := context.WithCancel(context.Background())
	s := &server{
		ctx:                ctx,
		cancel:             cancel,
		stateDir:           stateDir,
		stagingStore:       stStore,
		downloader:         engine.NewDownloader(nil),
		out:                out,
		lines:              make(chan outLine, 1024),
		shutdownCh:         make(chan struct{}),
		tgSessions:         make(map[string]*activeTGSession),
		baiduQRSessions:    make(map[string]*baidu.Provider),
		tgTransportFactory: defaultTGTransportFactory,
	}

	if err := queue.DropStoredLogins(s.queuePath()); err != nil {
		return nil, err
	}
	if s.downloads, err = queue.NewManager("", cfg, s.executeTask, s.onQueueEvent); err != nil {
		return nil, err
	}
	go s.writeLines()
	return s, nil
}

func (s *server) queuePath() string { return filepath.Join(s.stateDir, "queue.json") }

// openQueue loads the stored queue, which also resumes its tasks. A command that only downloads
// something must not do that: another process may be running those tasks.
func (s *server) openQueue() error {
	if s.queueMgr != nil {
		return nil
	}
	mgr, err := queue.NewManager(s.queuePath(), s.downloads.Config(), s.executeTask, s.onQueueEvent)
	if err != nil {
		return err
	}
	s.queueMgr = mgr
	s.downloads.SetConfig(mgr.Config())
	return nil
}

func (s *server) closeQueues(ctx context.Context) {
	_ = s.downloads.Shutdown(ctx)
	if s.queueMgr != nil {
		_ = s.queueMgr.Shutdown(ctx)
	}
}

type outLine struct {
	raw     []byte
	written chan error // nil if nobody waits
}

// writeLines is the only writer, so a reader that stops reading cannot block a download or its cleanup.
func (s *server) writeLines() {
	for line := range s.lines {
		_, err := s.out.Write(line.raw)
		if err != nil {
			s.stop() // whoever asked is gone
		}
		if line.written != nil {
			line.written <- err
		}
	}
}

func (s *server) writeJSONLine(v any) error {
	raw, err := json.Marshal(v)
	if err != nil {
		return err
	}
	line := outLine{append(raw, '\n'), make(chan error, 1)}
	s.lines <- line
	return <-line.written
}

// stop ends running transfers, so they can remove their temporary cloud copies, and then the server.
func (s *server) stop() {
	s.cancel()
	s.shutdownOnce.Do(func() { close(s.shutdownCh) })
}

func (s *server) onQueueEvent(ev queue.Event) {
	if ev.Task != nil && ev.Task.Headers != nil {
		t := *ev.Task
		t.Headers = nil // may hold the account's cookies
		ev.Task = &t
	}
	raw, err := json.Marshal(rpcNotification{
		JSONRPC: "2.0",
		Method:  "event",
		Params:  ev,
	})
	if err != nil {
		return
	}
	select {
	case s.lines <- outLine{raw: append(raw, '\n')}:
	default: // nobody has read the last thousand events
	}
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

	// Route magnet / .torrent / thunder-magnet downloads through the real anacrolix/torrent engine.
	if det.Provider == share.ProviderTorrent || det.Provider == share.ProviderMagnet {
		var peers []torrent.PeerAddr
		if rawPeers, ok := task.Metadata["peers"]; ok {
			if b, err := json.Marshal(rawPeers); err == nil {
				_ = json.Unmarshal(b, &peers)
			}
		}
		enableSupp, _ := task.Metadata["enable_http_tracker_supplement"].(bool)
		udpBlocked, _ := task.Metadata["udp_blocked"].(bool)
		disableTrackers, _ := task.Metadata["disable_trackers"].(bool)
		disableDHT, _ := task.Metadata["disable_dht"].(bool)

		_, err := torrent.DownloadLive(ctx, task.URL, torrent.LiveDownloadOptions{
			DestDir:       task.DestPath,
			SelectedFiles: task.SelectedFiles,
			PolicyOptions: torrent.PolicyOptions{
				EnableHTTPTrackerSupplement: enableSupp,
				UDPBlocked:                  udpBlocked,
			},
			Peers:           peers,
			SpeedLimit:      task.SpeedLimit,
			DisableTrackers: disableTrackers,
			DisableDHT:      disableDHT,
			OnProgress:      onProgress,
		})
		return err
	}

	// Direct HTTP/HTTPS download (including Thunder-decoded HTTP URLs and resolved direct cloud links).
	if strings.HasPrefix(strings.ToLower(targetURL), "http://") || strings.HasPrefix(strings.ToLower(targetURL), "https://") {
		conns := task.Connections
		if conns <= 0 {
			conns = s.downloads.Config().DefaultConnections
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
	case "start_download", "pause_task", "resume_task", "cancel_task", "remove_task", "list_tasks", "set_config":
		if err := s.openQueue(); err != nil {
			resp.Error = &rpcError{Code: errCodeInternal, Message: err.Error()}
			return resp
		}
	}

	switch req.Method {
	case "health":
		resp.Result = map[string]any{
			"status":    "ok",
			"engine":    "linkget-pan",
			"version":   engineVersion,
			"pid":       os.Getpid(),
			"state_dir": s.stateDir,
			"providers": append([]string(nil), SupportedProviders...),
			"config":    s.downloads.Config(),
		}
		return resp

	case "list_providers":
		resp.Result = map[string]any{
			"providers": providerCatalog(),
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
		det, err := detectWithTelegramShorthand(rawInput)
		if err != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error(), Data: det}
			return resp
		}
		resp.Result = det
		return resp

	case "parse_share":
		return s.handleParseShare(req)

	case "pan_login_qr":
		return s.handlePanLoginQR(req)

	case "pan_login_poll":
		return s.handlePanLoginPoll(req)

	case "pan_account_check":
		return s.handlePanAccountCheck(req)

	case "pan_list_files":
		return s.handlePanListFiles(req)

	case "pan_search_files":
		return s.handlePanSearchFiles(req)

	case "pan_download":
		return s.handlePanDownload(req)

	case "bt_download":
		return s.handleBTDownload(req)

	case "tg_login_qr":
		return s.handleTGLoginQR(req)

	case "tg_login_phone":
		return s.handleTGLoginPhone(req)

	case "tg_dialogs":
		return s.handleTGDialogs(req)

	case "tg_scan":
		return s.handleTGScan(req)

	case "tg_download":
		return s.handleTGDownload(req)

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
		provider := canonicalProviderName(det.Provider)
		if provider == "" {
			provider = "direct"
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
		s.downloads.SetConfig(cur)
		resp.Result = updated
		return resp

	case "shutdown":
		s.stop()
		resp.Result = map[string]any{"status": "shutting_down"}
		return resp

	default:
		resp.Error = &rpcError{Code: errCodeMethodNotFound, Message: fmt.Sprintf("unknown method %q", req.Method)}
		return resp
	}
}

type parseShareParams struct {
	Input                       string            `json:"input"`
	URL                         string            `json:"url"`
	Passcode                    string            `json:"passcode"`
	FetchRemote                 bool              `json:"fetch_remote"`
	RequirePasscode             bool              `json:"require_passcode"`
	EnableHTTPTrackerSupplement bool              `json:"enable_http_tracker_supplement"`
	UDPBlocked                  bool              `json:"udp_blocked"`
	SupplementTrackers          []string          `json:"supplement_trackers"`
	DialogKind                  string            `json:"dialog_kind"`
	BaseURL                     string            `json:"base_url"`
	Cookie                      string            `json:"cookie"`
	BDUSS                       string            `json:"bduss"`
	SToken                      string            `json:"stoken"`
	AccessToken                 string            `json:"access_token"`
	AccountID                   string            `json:"account_id"`
	APIID                       int               `json:"api_id"`
	APIHash                     string            `json:"api_hash"`
	SampleItem                  *pikpak.ShareItem `json:"sample_item"`
}

func (s *server) handleParseShare(req rpcRequest) rpcResponse {
	resp := rpcResponse{
		JSONRPC: "2.0",
		ID:      req.ID,
	}
	var p parseShareParams
	if err := unmarshalParams(req.Params, &p); err != nil {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: err.Error()}
		return resp
	}
	rawInput := strings.TrimSpace(p.Input)
	if rawInput == "" {
		rawInput = strings.TrimSpace(p.URL)
	}
	if rawInput == "" {
		resp.Error = &rpcError{Code: errCodeInvalidParams, Message: "input or url is required"}
		return resp
	}

	// Enforce Telegram private 1:1 DM refusal up front before any network/session call.
	if isTelegramPrivateDMTarget(rawInput, p.DialogKind) {
		resp.Error = &rpcError{
			Code:    errCodePolicyRefused,
			Message: telegram.ErrPrivateDMRefused.Error(),
			Data:    map[string]any{"provider": "telegram", "reason": "private_dm_refused"},
		}
		return resp
	}

	det, err := detectWithTelegramShorthand(rawInput)
	if err != nil {
		resp.Error = &rpcError{Code: errCodeUnsupported, Message: err.Error()}
		return resp
	}
	if p.Passcode != "" {
		det.Passcode = p.Passcode
	}

	canonical := canonicalProviderName(det.Provider)
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()

	switch det.Provider {
	case share.ProviderMagnet, share.ProviderTorrent:
		polOpts := torrent.PolicyOptions{
			EnableHTTPTrackerSupplement: p.EnableHTTPTrackerSupplement,
			UDPBlocked:                  p.UDPBlocked,
			SupplementTrackers:          p.SupplementTrackers,
		}
		var meta *torrent.MetaInfo
		var terr error
		if p.FetchRemote && (det.Provider == share.ProviderMagnet || det.Extra["local_file"] != "true") {
			meta, terr = torrent.FetchMagnetMetadata(ctx, rawInput, torrent.LiveDownloadOptions{
				PolicyOptions: polOpts,
			})
		} else {
			meta, terr = torrent.ParseTarget(rawInput)
		}
		if terr != nil {
			resp.Error = &rpcError{Code: errCodeInternal, Message: terr.Error()}
			return resp
		}
		pol := torrent.BuildSessionPolicy(meta, polOpts)
		resp.Result = map[string]any{
			"provider":          "torrent",
			"detected":          det,
			"torrent":           meta,
			"policy":            pol,
			"auth_required":     false,
			"passcode_required": false,
		}
		return resp

	case share.ProviderMega:
		ref, merr := mega.ParseShareURL(det.URL)
		if merr != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: merr.Error()}
			return resp
		}
		keyValid := false
		if ref.Kind == "file" {
			if _, kerr := mega.FoldFileKey(ref.Key); kerr != nil {
				resp.Error = &rpcError{Code: errCodeUnsupported, Message: kerr.Error()}
				return resp
			}
			keyValid = true
		} else {
			if rawKey, kerr := mega.DecodeBase64URL(ref.Key); kerr != nil || len(rawKey) != 16 {
				resp.Error = &rpcError{Code: errCodeUnsupported, Message: mega.ErrInvalidKey.Error()}
				return resp
			}
			keyValid = true
		}
		// Never leak raw decryption key back through detected.passcode when returning parsed mega metadata.
		sanitizedDet := det
		sanitizedDet.Passcode = ""
		megaMeta := map[string]any{
			"kind":               ref.Kind,
			"id":                 ref.ID,
			"sub_node_id":        ref.SubNodeID,
			"has_key":            ref.Key != "",
			"key_valid":          keyValid,
			"checksum_algorithm": engine.AlgoMegaAESCTMAC,
		}
		out := map[string]any{
			"provider":          "mega",
			"detected":          sanitizedDet,
			"mega":              megaMeta,
			"auth_required":     false,
			"passcode_required": false,
		}
		if p.FetchRemote {
			client := mega.NewClient(nil)
			if p.BaseURL != "" {
				client.BaseURL = p.BaseURL
			}
			if ref.Kind == "folder" {
				items, ierr := client.ListFolder(ctx, ref)
				if ierr != nil {
					resp.Error = &rpcError{Code: errCodeInternal, Message: ierr.Error()}
					return resp
				}
				out["items"] = items
			} else {
				item, ierr := client.GetFileInfo(ctx, ref)
				if ierr != nil {
					resp.Error = &rpcError{Code: errCodeInternal, Message: ierr.Error()}
					return resp
				}
				out["items"] = []mega.NodeItem{item}
			}
		}
		resp.Result = out
		return resp

	case share.ProviderPikPak:
		parseInput := rawInput
		if det.DecodedFrom == "thunder" && det.URL != "" {
			parseInput = det.URL
		}
		ref, perr := pikpak.ParseShareURL(parseInput)
		if perr != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: perr.Error()}
			return resp
		}
		passcode := det.Passcode
		if passcode == "" {
			passcode = ref.PassCode
		}
		accessMode := pikpak.AccessAnonymousDirect
		if p.SampleItem != nil {
			accessMode = pikpak.ClassifyAccess(*p.SampleItem)
		}
		pikpakMeta := map[string]any{
			"share_id":                    ref.ShareID,
			"parent_id":                   ref.ParentID,
			"has_passcode":                passcode != "",
			"access_mode":                 accessMode,
			"anonymous_max_video_seconds": pikpak.MaxAnonymousVideoSeconds,
			"quota_warning":               pikpak.TrashQuotaWarning,
			"checksum_algorithm":          engine.AlgoGCID,
		}
		out := map[string]any{
			"provider":          "pikpak",
			"detected":          det,
			"pikpak":            pikpakMeta,
			"auth_required":     accessMode == pikpak.AccessRequiresOAuth,
			"passcode_required": p.RequirePasscode && passcode == "",
		}
		if p.FetchRemote {
			client := pikpak.NewClient(nil)
			if p.BaseURL != "" {
				client.APIBaseURL = p.BaseURL
			}
			if p.AccessToken != "" {
				client.AccessToken = p.AccessToken
			}
			items, lerr := client.ListShare(ctx, ref.ShareID, passcode, ref.ParentID)
			if lerr != nil {
				resp.Error = mapProviderErr("pikpak", lerr)
				return resp
			}
			out["items"] = items
		}
		resp.Result = out
		return resp

	case share.ProviderBaidu:
		if p.RequirePasscode && det.Passcode == "" {
			resp.Error = &rpcError{Code: errCodePasscodeRequired, Message: baidu.ErrPasscodeInvalid.Error()}
			return resp
		}
		shareInfo := map[string]any{
			"provider":           "baidu",
			"share_id":           det.ShareID,
			"has_passcode":       det.Passcode != "",
			"checksum_algorithm": engine.AlgoMD5,
			"staging_protected":  true,
		}
		out := map[string]any{
			"provider":          "baidu",
			"detected":          det,
			"share_info":        shareInfo,
			"auth_required":     p.Cookie == "" && p.BDUSS == "",
			"passcode_required": det.Passcode == "",
		}
		if p.FetchRemote {
			if p.Cookie == "" && p.BDUSS == "" {
				resp.Error = &rpcError{Code: errCodeAuthRequired, Message: baidu.ErrAuthRequired.Error()}
				return resp
			}
			prov := baidu.New(baidu.Config{
				BaseURL:      p.BaseURL,
				Cookie:       p.Cookie,
				BDUSS:        p.BDUSS,
				SToken:       p.SToken,
				AccountID:    p.AccountID,
				StagingStore: s.stagingStore,
			})
			sess, verr := prov.VerifyPasscode(ctx, det.ShareID, det.Passcode)
			if verr != nil {
				resp.Error = mapProviderErr("baidu", verr)
				return resp
			}
			items, lerr := prov.ListFilesWithSession(ctx, &sess, "/")
			if lerr != nil {
				resp.Error = mapProviderErr("baidu", lerr)
				return resp
			}
			out["session"] = sess
			out["items"] = items
		}
		resp.Result = out
		return resp

	case share.ProviderQuark:
		if p.RequirePasscode && det.Passcode == "" {
			resp.Error = &rpcError{Code: errCodePasscodeRequired, Message: quark.ErrPasscodeInvalid.Error()}
			return resp
		}
		shareInfo := map[string]any{
			"provider":           "quark",
			"share_id":           det.ShareID,
			"has_passcode":       det.Passcode != "",
			"checksum_algorithm": engine.AlgoCRC64ECMA,
			"staging_protected":  true,
		}
		out := map[string]any{
			"provider":          "quark",
			"detected":          det,
			"share_info":        shareInfo,
			"auth_required":     p.Cookie == "",
			"passcode_required": det.Passcode == "",
		}
		if p.FetchRemote {
			if p.Cookie == "" {
				resp.Error = &rpcError{Code: errCodeAuthRequired, Message: quark.ErrAuthRequired.Error()}
				return resp
			}
			prov := quark.New(quark.Config{
				BaseURL:      p.BaseURL,
				Cookie:       p.Cookie,
				AccountID:    p.AccountID,
				StagingStore: s.stagingStore,
			})
			sess, verr := prov.VerifyPasscode(ctx, det.ShareID, det.Passcode)
			if verr != nil {
				resp.Error = mapProviderErr("quark", verr)
				return resp
			}
			items, lerr := prov.ListAllFiles(ctx, sess, "0")
			if lerr != nil {
				resp.Error = mapProviderErr("quark", lerr)
				return resp
			}
			out["session"] = sess
			out["items"] = items
		}
		resp.Result = out
		return resp

	case share.Provider123Pan:
		if p.RequirePasscode && det.Passcode == "" {
			resp.Error = &rpcError{Code: errCodePasscodeRequired, Message: pan123.ErrPasscodeInvalid.Error()}
			return resp
		}
		shareInfo := map[string]any{
			"provider":             "pan123",
			"share_id":             det.ShareID,
			"has_passcode":         det.Passcode != "",
			"sharer_traffic_first": true,
			"checksum_algorithm":   engine.AlgoMD5,
			"staging_protected":    true,
		}
		out := map[string]any{
			"provider":          "pan123",
			"detected":          det,
			"share_info":        shareInfo,
			"auth_required":     false,
			"passcode_required": det.Passcode == "",
		}
		if p.FetchRemote {
			prov := pan123.New(pan123.Config{
				BaseURL:      p.BaseURL,
				AccessToken:  p.AccessToken,
				AccountID:    p.AccountID,
				StagingStore: s.stagingStore,
			})
			sess, gerr := prov.GetShareInfo(ctx, det.ShareID, det.Passcode)
			if gerr != nil {
				resp.Error = mapProviderErr("pan123", gerr)
				return resp
			}
			items, lerr := prov.ListFiles(ctx, sess, 0)
			if lerr != nil {
				resp.Error = mapProviderErr("pan123", lerr)
				return resp
			}
			out["session"] = sess
			out["items"] = items
		}
		resp.Result = out
		return resp

	case share.ProviderTelegram:
		tgTarget := det.URL
		if tgTarget == "" {
			tgTarget = rawInput
		}
		ref, terr := telegram.ParseLink(tgTarget)
		if terr != nil {
			resp.Error = &rpcError{Code: errCodeUnsupported, Message: terr.Error()}
			return resp
		}
		if p.FetchRemote {
			if _, cerr := telegram.ResolveAPICredentials(telegram.APICredentials{APIID: p.APIID, APIHash: p.APIHash}); cerr != nil {
				resp.Error = &rpcError{Code: errCodeAuthRequired, Message: cerr.Error()}
				return resp
			}
		}
		resp.Result = map[string]any{
			"provider":          "telegram",
			"detected":          det,
			"telegram":          ref,
			"auth_required":     true,
			"passcode_required": false,
			"policy": map[string]any{
				"read_only":                         true,
				"ipv4_only":                         true,
				"private_dm_refused":                true,
				"explicit_api_credentials_required": !telegram.HasBuiltinAPICredentials(),
				"has_builtin_credentials":           telegram.HasBuiltinAPICredentials(),
			},
		}
		return resp

	default:
		resp.Result = map[string]any{
			"provider":          canonical,
			"detected":          det,
			"auth_required":     false,
			"passcode_required": false,
		}
		return resp
	}
}

func isTelegramPrivateDMTarget(rawInput, dialogKind string) bool {
	if strings.EqualFold(strings.TrimSpace(dialogKind), string(telegram.DialogKindPrivateDM)) {
		return true
	}
	lower := strings.ToLower(strings.TrimSpace(rawInput))
	if strings.HasPrefix(lower, "tg://user") || strings.HasPrefix(lower, "tg://openmessage") {
		return true
	}
	return false
}

func detectWithTelegramShorthand(rawInput string) (share.DetectedLink, error) {
	det, err := share.Detect(rawInput)
	if err == nil {
		return det, nil
	}
	// Support Telegram shorthands ("saved", "me", "saved_messages", "t.me/...").
	ref, terr := telegram.ParseLink(rawInput)
	if terr == nil {
		urlNorm := strings.TrimSpace(rawInput)
		if ref.Kind == telegram.LinkSavedMessages {
			urlNorm = "saved_messages"
		} else if !strings.Contains(urlNorm, "://") && strings.HasPrefix(strings.ToLower(urlNorm), "t.me/") {
			urlNorm = "https://" + urlNorm
		}
		shareID := ref.Username
		if shareID == "" && ref.InternalID > 0 {
			shareID = fmt.Sprintf("%d", ref.InternalID)
		}
		if shareID == "" && ref.InviteHash != "" {
			shareID = "+" + ref.InviteHash
		}
		if shareID == "" && ref.Kind == telegram.LinkSavedMessages {
			shareID = "saved_messages"
		}
		return share.DetectedLink{
			Provider:         share.ProviderTelegram,
			Kind:             "telegram",
			RawInput:         rawInput,
			URL:              urlNorm,
			ShareID:          shareID,
			MessageID:        ref.MessageID,
			IsPrivateChannel: ref.Kind == telegram.LinkPrivateChannel,
		}, nil
	}
	return det, err
}

func canonicalProviderName(p share.Provider) string {
	switch p {
	case share.Provider123Pan:
		return "pan123"
	case share.ProviderMagnet, share.ProviderTorrent:
		return "torrent"
	case share.ProviderHTTP, share.ProviderThunder:
		return "direct"
	default:
		return string(p)
	}
}

func mapProviderErr(provider string, err error) *rpcError {
	switch {
	case errors.Is(err, baidu.ErrAuthRequired),
		errors.Is(err, quark.ErrAuthRequired),
		errors.Is(err, pan123.ErrAuthRequired),
		errors.Is(err, pikpak.ErrAuthRequired),
		errors.Is(err, telegram.ErrMissingAPICredentials),
		errors.Is(err, telegram.ErrNotAuthorized):
		return &rpcError{Code: errCodeAuthRequired, Message: err.Error(), Data: map[string]any{"provider": provider}}
	case errors.Is(err, baidu.ErrPasscodeInvalid),
		errors.Is(err, quark.ErrPasscodeInvalid),
		errors.Is(err, pan123.ErrPasscodeInvalid):
		return &rpcError{Code: errCodePasscodeRequired, Message: err.Error(), Data: map[string]any{"provider": provider}}
	case errors.Is(err, telegram.ErrPrivateDMRefused):
		return &rpcError{Code: errCodePolicyRefused, Message: err.Error(), Data: map[string]any{"provider": provider}}
	default:
		return &rpcError{Code: errCodeInternal, Message: err.Error(), Data: map[string]any{"provider": provider}}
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

	lineCh := make(chan string, 4096)
	errCh := make(chan error, 1)
	go func() {
		defer close(lineCh)
		for scanner.Scan() {
			line := scanner.Text()
			// The loop below is busy during a download, so a request to stop has to cancel it from here.
			var req rpcRequest
			if json.Unmarshal([]byte(line), &req) == nil && req.Method == "shutdown" {
				s.cancel()
			}
			lineCh <- line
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

// watchParent stops the server once the process that started it is gone. A silent download
// writes nothing, so it would not notice a closed pipe.
func (s *server) watchParent(parent func() int, every time.Duration) {
	first := parent()
	ticker := time.NewTicker(every)
	defer ticker.Stop()
	for {
		select {
		case <-s.ctx.Done():
			return
		case <-ticker.C:
			if parent() != first {
				s.stop()
				return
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

func formatVersionLine() string {
	return fmt.Sprintf("linkget-pan %s telegram_builtin=%t", engineVersion, telegram.HasBuiltinAPICredentials())
}

func main() {
	stateDir := flag.String("state-dir", defaultStateDir(), "directory for persistent queue and staging receipts")
	maxConcurrent := flag.Int("max-concurrent", 3, "maximum concurrent downloads")
	globalSpeed := flag.Int64("global-speed-limit", 0, "global speed limit in bytes/sec (0 = unlimited)")
	showVersion := flag.Bool("version", false, "print engine version and exit")
	flag.Parse()

	if *showVersion {
		fmt.Println(formatVersionLine())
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
	// Without SIGPIPE here, a write after the parent exits would kill the process before any cleanup.
	signal.Notify(sigCh, syscall.SIGINT, syscall.SIGTERM, syscall.SIGPIPE)
	go func() {
		<-sigCh
		srv.stop()
	}()
	go srv.watchParent(os.Getppid, 500*time.Millisecond)
	go func() {
		// Nothing can interrupt a write to a pipe nobody reads.
		<-srv.ctx.Done()
		time.Sleep(staging.ExitTimeout)
		os.Exit(1)
	}()

	serveErr := srv.serve(os.Stdin)

	srv.closeTGSessions()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	srv.closeQueues(ctx)

	if serveErr != nil {
		fmt.Fprintf(os.Stderr, "linkget-pan serve error: %v\n", serveErr)
		os.Exit(1)
	}
}
