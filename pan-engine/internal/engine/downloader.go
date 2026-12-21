package engine

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	DefaultConnections    = 8
	DefaultMinSplitBytes  = 512 * 1024 // 512 KiB
	DefaultMinStealBytes  = 256 * 1024 // 256 KiB
	DefaultMaxRetries     = 5
	DefaultStallTimeout   = 30 * time.Second
	DefaultWatchdogTick   = 250 * time.Millisecond
	DefaultStateFlushTick = 500 * time.Millisecond
)

// Progress reports live download telemetry.
type Progress struct {
	Downloaded      int64   `json:"downloaded"`
	Total           int64   `json:"total"`
	SpeedBytesPerSc int64   `json:"speed_bytes_per_sec"`
	ActiveWorkers   int     `json:"active_workers"`
	Percent         float64 `json:"percent"`
	Phase           string  `json:"phase"`
}

// DownloadOptions configures a single HTTP transfer.
type DownloadOptions struct {
	URL                 string
	DestPath            string
	Headers             map[string]string
	Connections         int
	MinSplitBytes       int64
	MinStealBytes       int64
	MaxRetries          int
	StallTimeout        time.Duration
	SlowGracePeriod     time.Duration
	MinSpeedBytesPerSec int64
	WatchdogTick        time.Duration
	StateFlushInterval  time.Duration
	TaskLimiter         *Limiter
	GlobalLimiter       *Limiter
	HTTPClient          *http.Client
	Checksum            *ChecksumSpec
	OnProgress          func(Progress)
}

// DownloadResult summarizes a completed download.
type DownloadResult struct {
	DestPath        string          `json:"dest_path"`
	TotalBytes      int64           `json:"total_bytes"`
	ResumedBytes    int64           `json:"resumed_bytes"`
	SupportsRange   bool            `json:"supports_range"`
	StolenSegments  int             `json:"stolen_segments"`
	WatchdogResets  int             `json:"watchdog_resets"`
	Checksum        *ChecksumResult `json:"checksum,omitempty"`
}

// SegmentState persists one byte range [Start, End] (inclusive) and its Current cursor.
type SegmentState struct {
	ID      int   `json:"id"`
	Start   int64 `json:"start"`
	End     int64 `json:"end"`
	Current int64 `json:"current"`
}

// ResumeState is atomically persisted to <destPath>.state.json.
type ResumeState struct {
	Version       int            `json:"version"`
	URL           string         `json:"url"`
	ETag          string         `json:"etag,omitempty"`
	LastModified  string         `json:"last_modified,omitempty"`
	TotalSize     int64          `json:"total_size"`
	SupportsRange bool           `json:"supports_range"`
	Segments      []SegmentState `json:"segments"`
	UpdatedAt     time.Time      `json:"updated_at"`
}

type probeInfo struct {
	TotalSize     int64
	SupportsRange bool
	ETag          string
	LastModified  string
}

type activeSegment struct {
	ID          int
	Start       int64
	End         int64
	Current     int64
	InFlightEnd int64
	Assigned    bool
	Retries     int
}

type workScheduler struct {
	mu              sync.Mutex
	cond            *sync.Cond
	segments        []*activeSegment
	nextID          int
	minStealBytes   int64
	stolenSegments  int
	watchdogResets  int
	totalDownloaded int64
	activeWorkers   int
	aborted         bool
}

func newWorkScheduler(segs []*activeSegment, minStealBytes int64) *workScheduler {
	ws := &workScheduler{
		segments:      segs,
		nextID:        len(segs),
		minStealBytes: minStealBytes,
	}
	for _, s := range segs {
		ws.totalDownloaded += s.Current - s.Start
	}
	ws.cond = sync.NewCond(&ws.mu)
	return ws
}

func (ws *workScheduler) abort() {
	ws.mu.Lock()
	ws.aborted = true
	ws.cond.Broadcast()
	ws.mu.Unlock()
}

func (ws *workScheduler) allDoneLocked() bool {
	for _, s := range ws.segments {
		if s.Current <= s.End {
			return false
		}
	}
	return true
}

// acquire returns the next segment to work on, stealing half of the largest
// active segment if no unassigned segments remain. Returns nil when all work is
// complete or aborted.
func (ws *workScheduler) acquire(ctx context.Context) *activeSegment {
	ws.mu.Lock()
	defer ws.mu.Unlock()

	for {
		if ws.aborted || ctx.Err() != nil {
			return nil
		}

		// 1. Pick any unassigned incomplete segment.
		for _, s := range ws.segments {
			if !s.Assigned && s.Current <= s.End {
				s.Assigned = true
				ws.activeWorkers++
				return s
			}
		}

		// 2. Work-stealing: split the largest active segment in half.
		var victim *activeSegment
		var maxRemaining int64
		for _, s := range ws.segments {
			if !s.Assigned || s.Current > s.End {
				continue
			}
			base := s.Current
			if s.InFlightEnd > base {
				base = s.InFlightEnd
			}
			rem := s.End - base + 1
			if rem >= ws.minStealBytes && rem > maxRemaining {
				maxRemaining = rem
				victim = s
			}
		}
		if victim != nil {
			base := victim.Current
			if victim.InFlightEnd > base {
				base = victim.InFlightEnd
			}
			rem := victim.End - base + 1
			splitStart := base + rem/2
			if splitStart <= victim.End && splitStart > base {
				stolen := &activeSegment{
					ID:          ws.nextID,
					Start:       splitStart,
					End:         victim.End,
					Current:     splitStart,
					InFlightEnd: splitStart,
					Assigned:    true,
				}
				ws.nextID++
				victim.End = splitStart - 1
				ws.segments = append(ws.segments, stolen)
				ws.stolenSegments++
				ws.activeWorkers++
				return stolen
			}
		}

		// 3. All done?
		if ws.allDoneLocked() {
			return nil
		}

		// Wait until a worker releases a failed segment or completes.
		doneWait := make(chan struct{})
		go func() {
			select {
			case <-ctx.Done():
				ws.mu.Lock()
				ws.cond.Broadcast()
				ws.mu.Unlock()
			case <-doneWait:
			}
		}()
		ws.cond.Wait()
		close(doneWait)
	}
}

func (ws *workScheduler) release(seg *activeSegment, requeue bool, watchdogReset bool) int {
	ws.mu.Lock()
	retries := 0
	if seg != nil {
		seg.Assigned = false
		seg.InFlightEnd = seg.Current
		if requeue {
			seg.Retries++
		}
		retries = seg.Retries
		if watchdogReset {
			ws.watchdogResets++
		}
	}
	if ws.activeWorkers > 0 {
		ws.activeWorkers--
	}
	ws.cond.Broadcast()
	ws.mu.Unlock()
	return retries
}

func (ws *workScheduler) releaseOnError(seg *activeSegment, maxRetries int, watchdogReset bool) (bool, int) {
	ws.mu.Lock()
	shouldRetry := false
	retries := 0
	if seg != nil {
		seg.Assigned = false
		seg.InFlightEnd = seg.Current
		if seg.Retries < maxRetries {
			seg.Retries++
			shouldRetry = true
		}
		retries = seg.Retries
		if watchdogReset {
			ws.watchdogResets++
		}
	}
	if ws.activeWorkers > 0 {
		ws.activeWorkers--
	}
	ws.cond.Broadcast()
	ws.mu.Unlock()
	return shouldRetry, retries
}

func (ws *workScheduler) snapshot() ([]SegmentState, int64, int) {
	ws.mu.Lock()
	defer ws.mu.Unlock()
	out := make([]SegmentState, len(ws.segments))
	for i, s := range ws.segments {
		out[i] = SegmentState{
			ID:      s.ID,
			Start:   s.Start,
			End:     s.End,
			Current: s.Current,
		}
	}
	return out, ws.totalDownloaded, ws.activeWorkers
}

// Downloader coordinates multi-connection Range downloads with an optional global speed limiter.
type Downloader struct {
	Client        *http.Client
	GlobalLimiter *Limiter
}

// NewDownloader creates a Downloader with sensible default HTTP transport timeouts.
func NewDownloader(globalLimiter *Limiter) *Downloader {
	tr := http.DefaultTransport.(*http.Transport).Clone()
	tr.MaxIdleConnsPerHost = 32
	tr.MaxConnsPerHost = 64
	return &Downloader{
		Client:        &http.Client{Transport: tr},
		GlobalLimiter: globalLimiter,
	}
}

// PartPath returns the temporary .part file path for destPath.
func PartPath(destPath string) string {
	return destPath + ".part"
}

// StatePath returns the durable .state.json path for destPath.
func StatePath(destPath string) string {
	return destPath + ".state.json"
}

// Download performs a resumable, multi-connection HTTP Range download (with
// automatic single-stream fallback when Range is unsupported) and strict
// post-download checksum verification.
func (d *Downloader) Download(ctx context.Context, opts DownloadOptions) (DownloadResult, error) {
	if strings.TrimSpace(opts.URL) == "" || strings.TrimSpace(opts.DestPath) == "" {
		return DownloadResult{}, errors.New("engine: URL and DestPath are required")
	}

	client := opts.HTTPClient
	if client == nil {
		if d != nil && d.Client != nil {
			client = d.Client
		} else {
			client = http.DefaultClient
		}
	}

	globalLimiter := opts.GlobalLimiter
	if globalLimiter == nil && d != nil {
		globalLimiter = d.GlobalLimiter
	}
	limiter := NewCompositeLimiter(opts.TaskLimiter, globalLimiter)

	conns := opts.Connections
	if conns <= 0 {
		conns = DefaultConnections
	}
	minSplit := opts.MinSplitBytes
	if minSplit <= 0 {
		minSplit = DefaultMinSplitBytes
	}
	minSteal := opts.MinStealBytes
	if minSteal <= 0 {
		minSteal = DefaultMinStealBytes
	}
	maxRetries := opts.MaxRetries
	if maxRetries <= 0 {
		maxRetries = DefaultMaxRetries
	}
	stallTimeout := opts.StallTimeout
	if stallTimeout <= 0 {
		stallTimeout = DefaultStallTimeout
	}
	watchdogTick := opts.WatchdogTick
	if watchdogTick <= 0 {
		watchdogTick = DefaultWatchdogTick
	}
	stateFlush := opts.StateFlushInterval
	if stateFlush <= 0 {
		stateFlush = DefaultStateFlushTick
	}
	slowGrace := opts.SlowGracePeriod
	if slowGrace <= 0 {
		slowGrace = 2 * watchdogTick
	}

	if err := os.MkdirAll(filepath.Dir(opts.DestPath), 0o755); err != nil {
		return DownloadResult{}, fmt.Errorf("engine: create dest dir: %w", err)
	}

	probe, err := probeRemote(ctx, client, opts.URL, opts.Headers)
	if err != nil {
		return DownloadResult{}, err
	}

	partPath := PartPath(opts.DestPath)
	statePath := StatePath(opts.DestPath)

	// Single-stream fallback when server doesn't support Range or total size is unknown/tiny.
	if !probe.SupportsRange || probe.TotalSize <= 0 {
		res, err := downloadSingleStream(ctx, client, opts, partPath, probe, limiter)
		if err != nil {
			return DownloadResult{}, err
		}
		return finalizeDownload(partPath, statePath, opts, res)
	}

	// Prepare or resume segments.
	var segs []*activeSegment
	var resumedBytes int64
	if loaded, ok := loadValidResumeState(statePath, partPath, opts.URL, probe); ok {
		segs = make([]*activeSegment, len(loaded.Segments))
		for i, s := range loaded.Segments {
			segs[i] = &activeSegment{
				ID:          s.ID,
				Start:       s.Start,
				End:         s.End,
				Current:     s.Current,
				InFlightEnd: s.Current,
			}
			resumedBytes += s.Current - s.Start
		}
	} else {
		workerCount := conns
		if probe.TotalSize < minSplit {
			workerCount = 1
		} else if maxByMin := int(probe.TotalSize / minSplit); maxByMin < workerCount {
			if maxByMin < 1 {
				workerCount = 1
			} else {
				workerCount = maxByMin
			}
		}
		segs = buildInitialSegments(probe.TotalSize, workerCount)
	}

	partFile, err := os.OpenFile(partPath, os.O_CREATE|os.O_RDWR, 0o644)
	if err != nil {
		return DownloadResult{}, fmt.Errorf("engine: open part file: %w", err)
	}
	// Pre-size the .part file if newly created or smaller than TotalSize.
	if info, serr := partFile.Stat(); serr == nil && info.Size() != probe.TotalSize {
		if err := partFile.Truncate(probe.TotalSize); err != nil {
			_ = partFile.Close()
			return DownloadResult{}, fmt.Errorf("engine: truncate part file: %w", err)
		}
	}

	sched := newWorkScheduler(segs, minSteal)
	runCtx, cancelRun := context.WithCancel(ctx)
	defer cancelRun()

	persistState := func() {
		snap, _, _ := sched.snapshot()
		st := ResumeState{
			Version:       1,
			URL:           opts.URL,
			ETag:          probe.ETag,
			LastModified:  probe.LastModified,
			TotalSize:     probe.TotalSize,
			SupportsRange: true,
			Segments:      snap,
			UpdatedAt:     time.Now().UTC(),
		}
		_ = writeStateAtomic(statePath, st)
	}

	// Persist initial state immediately so even an instant pause/crash leaves durable metadata.
	persistState()

	// Background progress reporter & durable state flusher.
	progressDone := make(chan struct{})
	go func() {
		defer close(progressDone)
		ticker := time.NewTicker(stateFlush)
		defer ticker.Stop()
		lastBytes := resumedBytes
		lastTime := time.Now()
		for {
			select {
			case <-runCtx.Done():
				return
			case now := <-ticker.C:
				persistState()
				if opts.OnProgress != nil {
					_, dl, active := sched.snapshot()
					dt := now.Sub(lastTime).Seconds()
					var speed int64
					if dt > 0 {
						speed = int64(float64(dl-lastBytes) / dt)
						if speed < 0 {
							speed = 0
						}
					}
					lastBytes = dl
					lastTime = now
					pct := 0.0
					if probe.TotalSize > 0 {
						pct = float64(dl) * 100.0 / float64(probe.TotalSize)
					}
					opts.OnProgress(Progress{
						Downloaded:      dl,
						Total:           probe.TotalSize,
						SpeedBytesPerSc: speed,
						ActiveWorkers:   active,
						Percent:         pct,
						Phase:           "downloading",
					})
				}
			}
		}
	}()

	var firstErr error
	var errOnce sync.Once
	setErr := func(e error) {
		errOnce.Do(func() {
			firstErr = e
			sched.abort()
			cancelRun()
		})
	}

	workerPool := conns
	if probe.TotalSize < minSplit && workerPool > 1 {
		workerPool = 1
	}

	var wg sync.WaitGroup
	for i := 0; i < workerPool; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for {
				seg := sched.acquire(runCtx)
				if seg == nil {
					return
				}
				watchdogTriggered, err := downloadSegment(
					runCtx, client, partFile, opts, seg, sched, limiter,
					stallTimeout, slowGrace, opts.MinSpeedBytesPerSec, watchdogTick,
				)
				if err == nil {
					sched.release(seg, false, false)
					continue
				}
				if ctx.Err() != nil {
					sched.release(seg, false, false)
					return
				}
				// Retry transient/watchdog failures up to maxRetries (reads/updates seg.Retries under ws.mu).
				if shouldRetry, retryCount := sched.releaseOnError(seg, maxRetries, watchdogTriggered); shouldRetry {
					backoff := time.Duration(minInt(retryCount, 4)) * 50 * time.Millisecond
					if backoff > 0 {
						timer := time.NewTimer(backoff)
						select {
						case <-runCtx.Done():
							timer.Stop()
							return
						case <-timer.C:
						}
					}
					continue
				}
				setErr(err)
				return
			}
		}()
	}

	wg.Wait()
	cancelRun()
	<-progressDone

	// Flush file and state before returning on error/cancel.
	_ = partFile.Sync()
	persistState()

	if closeErr := partFile.Close(); closeErr != nil && firstErr == nil {
		firstErr = closeErr
	}
	if ctx.Err() != nil {
		return DownloadResult{}, ctx.Err()
	}
	if firstErr != nil {
		return DownloadResult{}, firstErr
	}

	if opts.OnProgress != nil {
		opts.OnProgress(Progress{
			Downloaded:    probe.TotalSize,
			Total:         probe.TotalSize,
			ActiveWorkers: 0,
			Percent:       100,
			Phase:         "verifying",
		})
	}

	res := DownloadResult{
		DestPath:       opts.DestPath,
		TotalBytes:     probe.TotalSize,
		ResumedBytes:   resumedBytes,
		SupportsRange:  true,
		StolenSegments: sched.stolenSegments,
		WatchdogResets: sched.watchdogResets,
	}
	return finalizeDownload(partPath, statePath, opts, res)
}

func finalizeDownload(partPath, statePath string, opts DownloadOptions, res DownloadResult) (DownloadResult, error) {
	if opts.Checksum != nil && strings.TrimSpace(opts.Checksum.Algorithm) != "" {
		spec := *opts.Checksum
		if strings.EqualFold(spec.Algorithm, AlgoMegaAESCTMAC) && spec.DecryptOutputPath == "" {
			// Stream-decrypt verified plaintext directly to final DestPath atomically!
			spec.DecryptOutputPath = opts.DestPath
			cRes, err := VerifyFile(partPath, spec)
			if err != nil {
				return res, err
			}
			_ = os.Remove(partPath)
			_ = os.Remove(statePath)
			res.Checksum = &cRes
			if opts.OnProgress != nil {
				opts.OnProgress(Progress{
					Downloaded: res.TotalBytes,
					Total:      res.TotalBytes,
					Percent:    100,
					Phase:      "completed",
				})
			}
			return res, nil
		}

		cRes, err := VerifyFile(partPath, spec)
		if err != nil {
			return res, err
		}
		res.Checksum = &cRes
	}

	if err := os.Rename(partPath, opts.DestPath); err != nil {
		return res, fmt.Errorf("engine: commit downloaded file: %w", err)
	}
	_ = os.Remove(statePath)

	if opts.OnProgress != nil {
		opts.OnProgress(Progress{
			Downloaded: res.TotalBytes,
			Total:      res.TotalBytes,
			Percent:    100,
			Phase:      "completed",
		})
	}
	return res, nil
}

func downloadSegment(
	ctx context.Context,
	client *http.Client,
	partFile *os.File,
	opts DownloadOptions,
	seg *activeSegment,
	sched *workScheduler,
	limiter *CompositeLimiter,
	stallTimeout time.Duration,
	slowGrace time.Duration,
	minSpeed int64,
	watchdogTick time.Duration,
) (bool, error) {
	sched.mu.Lock()
	start := seg.Current
	end := seg.End
	sched.mu.Unlock()
	if start > end {
		return false, nil
	}

	reqCtx, cancelReq := context.WithCancel(ctx)
	defer cancelReq()

	var lastProgressNano atomic.Int64
	lastProgressNano.Store(time.Now().UnixNano())
	var segBytes atomic.Int64
	var watchdogTriggered atomic.Bool
	segStart := time.Now()

	wdDone := make(chan struct{})
	go func() {
		defer close(wdDone)
		ticker := time.NewTicker(watchdogTick)
		defer ticker.Stop()
		for {
			select {
			case <-reqCtx.Done():
				return
			case now := <-ticker.C:
				last := time.Unix(0, lastProgressNano.Load())
				if now.Sub(last) >= stallTimeout {
					watchdogTriggered.Store(true)
					cancelReq()
					return
				}
				if minSpeed > 0 && now.Sub(segStart) >= slowGrace {
					elapsed := now.Sub(segStart).Seconds()
					if elapsed > 0 && float64(segBytes.Load())/elapsed < float64(minSpeed) {
						watchdogTriggered.Store(true)
						cancelReq()
						return
					}
				}
			}
		}
	}()
	defer func() {
		cancelReq()
		<-wdDone
	}()

	req, err := http.NewRequestWithContext(reqCtx, http.MethodGet, opts.URL, nil)
	if err != nil {
		return false, err
	}
	for k, v := range opts.Headers {
		req.Header.Set(k, v)
	}
	req.Header.Set("Range", fmt.Sprintf("bytes=%d-%d", start, end))

	resp, err := client.Do(req)
	if err != nil {
		if watchdogTriggered.Load() && ctx.Err() == nil {
			return true, fmt.Errorf("engine: download stalled (no data received for %s)", stallTimeout)
		}
		return watchdogTriggered.Load(), err
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusPartialContent && !(resp.StatusCode == http.StatusOK && start == 0) {
		return watchdogTriggered.Load(), fmt.Errorf("engine: unexpected HTTP status %d for range %d-%d", resp.StatusCode, start, end)
	}

	buf := make([]byte, 32*1024)
	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			lastProgressNano.Store(time.Now().UnixNano())
			if err := limiter.Wait(reqCtx, n); err != nil {
				return watchdogTriggered.Load(), err
			}
			// Refresh activity timestamp after intentional rate-limit wait so throttling never trips stall watchdog.
			lastProgressNano.Store(time.Now().UnixNano())

			sched.mu.Lock()
			allowed := seg.End - seg.Current + 1
			if allowed <= 0 {
				sched.mu.Unlock()
				return false, nil
			}
			take := int64(n)
			if take > allowed {
				take = allowed
			}
			writeOff := seg.Current
			seg.InFlightEnd = writeOff + take
			sched.mu.Unlock()

			if _, werr := partFile.WriteAt(buf[:take], writeOff); werr != nil {
				sched.mu.Lock()
				seg.InFlightEnd = seg.Current
				sched.mu.Unlock()
				return false, fmt.Errorf("engine: writeAt offset %d: %w", writeOff, werr)
			}

			sched.mu.Lock()
			seg.Current = writeOff + take
			seg.InFlightEnd = seg.Current
			sched.totalDownloaded += take
			doneSeg := seg.Current > seg.End
			sched.mu.Unlock()

			segBytes.Add(take)
			if doneSeg {
				return false, nil
			}
		}

		if rerr == io.EOF {
			sched.mu.Lock()
			incomplete := seg.Current <= seg.End
			sched.mu.Unlock()
			if incomplete {
				return watchdogTriggered.Load(), io.ErrUnexpectedEOF
			}
			return false, nil
		}
		if rerr != nil {
			return watchdogTriggered.Load(), rerr
		}
	}
}

func downloadSingleStream(
	ctx context.Context,
	client *http.Client,
	opts DownloadOptions,
	partPath string,
	probe probeInfo,
	limiter *CompositeLimiter,
) (DownloadResult, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, opts.URL, nil)
	if err != nil {
		return DownloadResult{}, err
	}
	for k, v := range opts.Headers {
		req.Header.Set(k, v)
	}
	resp, err := client.Do(req)
	if err != nil {
		return DownloadResult{}, err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return DownloadResult{}, fmt.Errorf("engine: unexpected HTTP status %d", resp.StatusCode)
	}

	f, err := os.OpenFile(partPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o644)
	if err != nil {
		return DownloadResult{}, err
	}
	defer f.Close()

	buf := make([]byte, 32*1024)
	var total int64
	expectedTotal := probe.TotalSize
	if expectedTotal <= 0 && resp.ContentLength > 0 {
		expectedTotal = resp.ContentLength
	}
	lastEmit := time.Now()
	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			if err := limiter.Wait(ctx, n); err != nil {
				return DownloadResult{}, err
			}
			if _, werr := f.Write(buf[:n]); werr != nil {
				return DownloadResult{}, werr
			}
			total += int64(n)
			if opts.OnProgress != nil && time.Since(lastEmit) >= 200*time.Millisecond {
				lastEmit = time.Now()
				pct := 0.0
				if expectedTotal > 0 {
					pct = float64(total) * 100.0 / float64(expectedTotal)
				}
				opts.OnProgress(Progress{
					Downloaded:    total,
					Total:         expectedTotal,
					ActiveWorkers: 1,
					Percent:       pct,
					Phase:         "downloading",
				})
			}
		}
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			return DownloadResult{}, rerr
		}
	}
	if err := f.Sync(); err != nil {
		return DownloadResult{}, err
	}
	return DownloadResult{
		DestPath:      opts.DestPath,
		TotalBytes:    total,
		SupportsRange: false,
	}, nil
}

func probeRemote(ctx context.Context, client *http.Client, rawURL string, headers map[string]string) (probeInfo, error) {
	// 1. Try HEAD first.
	req, err := http.NewRequestWithContext(ctx, http.MethodHead, rawURL, nil)
	if err != nil {
		return probeInfo{}, err
	}
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := client.Do(req)
	if err == nil {
		_ = resp.Body.Close()
		if resp.StatusCode >= 200 && resp.StatusCode < 300 {
			info := probeInfo{
				TotalSize:     resp.ContentLength,
				SupportsRange: strings.Contains(strings.ToLower(resp.Header.Get("Accept-Ranges")), "bytes"),
				ETag:          resp.Header.Get("ETag"),
				LastModified:  resp.Header.Get("Last-Modified"),
			}
			if info.SupportsRange && info.TotalSize > 0 {
				return info, nil
			}
		}
	}

	// 2. Fallback Range: bytes=0-0 probe (handles servers that disable HEAD or omit Accept-Ranges on HEAD).
	req2, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return probeInfo{}, err
	}
	for k, v := range headers {
		req2.Header.Set(k, v)
	}
	req2.Header.Set("Range", "bytes=0-0")
	resp2, err := client.Do(req2)
	if err != nil {
		return probeInfo{}, err
	}
	defer resp2.Body.Close()
	_, _ = io.CopyN(io.Discard, resp2.Body, 1)

	if resp2.StatusCode == http.StatusPartialContent {
		total := parseContentRangeTotal(resp2.Header.Get("Content-Range"))
		return probeInfo{
			TotalSize:     total,
			SupportsRange: total > 0,
			ETag:          resp2.Header.Get("ETag"),
			LastModified:  resp2.Header.Get("Last-Modified"),
		}, nil
	}
	if resp2.StatusCode >= 200 && resp2.StatusCode < 300 {
		return probeInfo{
			TotalSize:     resp2.ContentLength,
			SupportsRange: false,
			ETag:          resp2.Header.Get("ETag"),
			LastModified:  resp2.Header.Get("Last-Modified"),
		}, nil
	}
	return probeInfo{}, fmt.Errorf("engine: probe failed with HTTP status %d", resp2.StatusCode)
}

func parseContentRangeTotal(cr string) int64 {
	// Format: "bytes 0-0/12345"
	idx := strings.LastIndexByte(cr, '/')
	if idx < 0 || idx+1 >= len(cr) {
		return -1
	}
	totalStr := strings.TrimSpace(cr[idx+1:])
	if totalStr == "*" {
		return -1
	}
	n, err := strconv.ParseInt(totalStr, 10, 64)
	if err != nil || n <= 0 {
		return -1
	}
	return n
}

func buildInitialSegments(totalSize int64, count int) []*activeSegment {
	if count < 1 {
		count = 1
	}
	segs := make([]*activeSegment, 0, count)
	chunk := totalSize / int64(count)
	var offset int64
	for i := 0; i < count; i++ {
		end := offset + chunk - 1
		if i == count-1 {
			end = totalSize - 1
		}
		segs = append(segs, &activeSegment{
			ID:          i,
			Start:       offset,
			End:         end,
			Current:     offset,
			InFlightEnd: offset,
		})
		offset = end + 1
	}
	return segs
}

func loadValidResumeState(statePath, partPath, rawURL string, probe probeInfo) (*ResumeState, bool) {
	raw, err := os.ReadFile(statePath)
	if err != nil {
		return nil, false
	}
	info, err := os.Stat(partPath)
	if err != nil || info.Size() != probe.TotalSize {
		return nil, false
	}
	var st ResumeState
	if err := json.Unmarshal(raw, &st); err != nil {
		return nil, false
	}
	if st.Version != 1 || st.URL != rawURL || st.TotalSize != probe.TotalSize || len(st.Segments) == 0 {
		return nil, false
	}
	if st.ETag != "" && probe.ETag != "" && st.ETag != probe.ETag {
		return nil, false
	}
	if st.LastModified != "" && probe.LastModified != "" && st.LastModified != probe.LastModified {
		return nil, false
	}
	for _, s := range st.Segments {
		if s.Start < 0 || s.End >= probe.TotalSize || s.Current < s.Start || s.Current > s.End+1 {
			return nil, false
		}
	}
	return &st, true
}

func writeStateAtomic(statePath string, st ResumeState) error {
	raw, err := json.MarshalIndent(st, "", "  ")
	if err != nil {
		return err
	}
	tmpPath := fmt.Sprintf("%s.tmp.%d.%d", statePath, os.Getpid(), time.Now().UnixNano())
	f, err := os.OpenFile(tmpPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	if _, err := f.Write(raw); err != nil {
		_ = f.Close()
		_ = os.Remove(tmpPath)
		return err
	}
	if err := f.Sync(); err != nil {
		_ = f.Close()
		_ = os.Remove(tmpPath)
		return err
	}
	if err := f.Close(); err != nil {
		_ = os.Remove(tmpPath)
		return err
	}
	if err := os.Rename(tmpPath, statePath); err != nil {
		_ = os.Remove(tmpPath)
		return err
	}
	return nil
}

func minInt(a, b int) int {
	if a < b {
		return a
	}
	return b
}
