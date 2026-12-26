// Package queue manages a persistent, bounded-concurrency transfer task queue
// with atomic JSON persistence, crash auto-resume, pause/resume/cancel, and
// graceful shutdown.
package queue

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strings"
	"sync"
	"time"

	"linkget-pan/internal/engine"
)

type State string

const (
	StateQueued    State = "queued"
	StateRunning   State = "running"
	StatePaused    State = "paused"
	StateCompleted State = "completed"
	StateFailed    State = "failed"
	StateCancelled State = "cancelled"
)

var (
	ErrTaskNotFound     = errors.New("queue: task not found")
	ErrInvalidTransition = errors.New("queue: invalid task state transition")
	ErrQueueClosed      = errors.New("queue: manager is shut down")
)

// Config controls queue concurrency and transfer defaults.
type Config struct {
	MaxConcurrent      int   `json:"max_concurrent"`
	GlobalSpeedLimit   int64 `json:"global_speed_limit"`   // bytes/sec; 0 = unlimited
	DefaultConnections int   `json:"default_connections"`  // per-task HTTP connections
}

// DefaultConfig returns sensible defaults for desktop transfer queues.
func DefaultConfig() Config {
	return Config{
		MaxConcurrent:      3,
		GlobalSpeedLimit:   0,
		DefaultConnections: engine.DefaultConnections,
	}
}

// Task represents one persisted transfer job.
type Task struct {
	ID            string               `json:"id"`
	URL           string               `json:"url"`
	Provider      string               `json:"provider"`
	DestPath      string               `json:"dest_path"`
	Filename      string               `json:"filename,omitempty"`
	Passcode      string               `json:"passcode,omitempty"`
	Headers       map[string]string    `json:"headers,omitempty"`
	Checksum      *engine.ChecksumSpec `json:"checksum,omitempty"`
	Connections   int                  `json:"connections,omitempty"`
	SpeedLimit    int64                `json:"speed_limit,omitempty"`
	SelectedFiles []int                `json:"selected_files,omitempty"`
	State         State                `json:"state"`
	Downloaded    int64                `json:"downloaded"`
	Total         int64                `json:"total"`
	Speed         int64                `json:"speed"`
	Percent       float64              `json:"percent"`
	Error         string               `json:"error,omitempty"`
	Metadata      map[string]any       `json:"metadata,omitempty"`
	CreatedAt     time.Time            `json:"created_at"`
	UpdatedAt     time.Time            `json:"updated_at"`
	CompletedAt   *time.Time           `json:"completed_at,omitempty"`
}

// carriesLogin reports whether an older version stored this cloud download with the account's cookies.
func (t *Task) carriesLogin() bool {
	if t.Provider != "baidu" && t.Provider != "quark" && t.Provider != "pan123" {
		return false
	}
	for k := range t.Headers {
		if strings.EqualFold(k, "Cookie") || strings.EqualFold(k, "Authorization") {
			return true
		}
	}
	return false
}

func (t *Task) clone() *Task {
	cp := *t
	if t.Headers != nil {
		cp.Headers = make(map[string]string, len(t.Headers))
		for k, v := range t.Headers {
			cp.Headers[k] = v
		}
	}
	if t.Checksum != nil {
		c := *t.Checksum
		cp.Checksum = &c
	}
	if t.SelectedFiles != nil {
		cp.SelectedFiles = append([]int(nil), t.SelectedFiles...)
	}
	if t.Metadata != nil {
		cp.Metadata = make(map[string]any, len(t.Metadata))
		for k, v := range t.Metadata {
			cp.Metadata[k] = v
		}
	}
	if t.CompletedAt != nil {
		ts := *t.CompletedAt
		cp.CompletedAt = &ts
	}
	return &cp
}

// AddTaskRequest specifies parameters for creating a queued download task.
type AddTaskRequest struct {
	ID            string               `json:"id,omitempty"`
	URL           string               `json:"url"`
	Provider      string               `json:"provider,omitempty"`
	DestPath      string               `json:"dest_path"`
	Filename      string               `json:"filename,omitempty"`
	Passcode      string               `json:"passcode,omitempty"`
	Headers       map[string]string    `json:"headers,omitempty"`
	Checksum      *engine.ChecksumSpec `json:"checksum,omitempty"`
	Connections   int                  `json:"connections,omitempty"`
	SpeedLimit    int64                `json:"speed_limit,omitempty"`
	SelectedFiles []int                `json:"selected_files,omitempty"`
	Metadata      map[string]any       `json:"metadata,omitempty"`
	StartPaused   bool                 `json:"start_paused,omitempty"`
}

// Event is emitted for task lifecycle and progress updates.
type Event struct {
	Type      string    `json:"type"`
	TaskID    string    `json:"task_id"`
	State     State     `json:"state"`
	Task      *Task     `json:"task,omitempty"`
	Error     string    `json:"error,omitempty"`
	Timestamp time.Time `json:"timestamp"`
}

// TaskRunner executes a single task and invokes onProgress as bytes arrive.
type TaskRunner func(ctx context.Context, task *Task, globalLimiter *engine.Limiter, onProgress func(engine.Progress)) error

type persistedQueue struct {
	Version int     `json:"version"`
	Config  Config  `json:"config"`
	Tasks   []*Task `json:"tasks"`
}

// Manager coordinates the persistent task queue and bounded worker execution.
type Manager struct {
	mu            sync.Mutex
	storePath     string // empty: in memory only
	config        Config
	globalLimiter *engine.Limiter
	runner        TaskRunner
	onEvent       func(Event)

	tasks       map[string]*Task
	order       []string
	active      map[string]context.CancelFunc
	stopReason  map[string]State // desired target state on context cancel (paused/cancelled/shutdown)
	closed      bool
	shuttingDwn bool

	dispatchCh chan struct{}
	stopCh     chan struct{}
	wg         sync.WaitGroup
	loopDone   chan struct{}
}

// NewManager opens (or initializes) a persistent queue at storePath, or one in memory if storePath is empty.
// If runner is nil, the default multi-connection HTTP engine.Downloader is used.
func NewManager(storePath string, cfg Config, runner TaskRunner, onEvent func(Event)) (*Manager, error) {
	if cfg.MaxConcurrent <= 0 {
		cfg.MaxConcurrent = DefaultConfig().MaxConcurrent
	}
	if cfg.DefaultConnections <= 0 {
		cfg.DefaultConnections = DefaultConfig().DefaultConnections
	}

	globalLimiter := engine.NewLimiter(cfg.GlobalSpeedLimit)
	if runner == nil {
		dl := engine.NewDownloader(globalLimiter)
		runner = func(ctx context.Context, task *Task, gl *engine.Limiter, onProg func(engine.Progress)) error {
			conns := task.Connections
			if conns <= 0 {
				conns = cfg.DefaultConnections
			}
			var taskLimiter *engine.Limiter
			if task.SpeedLimit > 0 {
				taskLimiter = engine.NewLimiter(task.SpeedLimit)
			}
			_, err := dl.Download(ctx, engine.DownloadOptions{
				URL:           task.URL,
				DestPath:      task.DestPath,
				Headers:       task.Headers,
				Connections:   conns,
				TaskLimiter:   taskLimiter,
				GlobalLimiter: gl,
				Checksum:      task.Checksum,
				OnProgress:    onProg,
			})
			return err
		}
	}

	m := &Manager{
		storePath:     storePath,
		config:        cfg,
		globalLimiter: globalLimiter,
		runner:        runner,
		onEvent:       onEvent,
		tasks:         make(map[string]*Task),
		active:        make(map[string]context.CancelFunc),
		stopReason:    make(map[string]State),
		dispatchCh:    make(chan struct{}, 1),
		stopCh:        make(chan struct{}),
		loopDone:      make(chan struct{}),
	}

	if err := m.loadOrInit(); err != nil {
		return nil, err
	}

	go m.dispatchLoop()
	m.triggerDispatch()
	return m, nil
}

// DropStoredLogins removes cloud downloads that older versions stored with account cookies. Their links
// have expired. It leaves a file without such tasks alone, because other processes share it.
func DropStoredLogins(storePath string) error {
	raw, err := os.ReadFile(storePath)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("queue: read store: %w", err)
	}
	var pq persistedQueue
	if json.Unmarshal(raw, &pq) != nil {
		return nil // whoever opens the queue reports it
	}
	kept := slices.DeleteFunc(slices.Clone(pq.Tasks), func(t *Task) bool { return t != nil && t.carriesLogin() })
	if len(kept) == len(pq.Tasks) {
		return nil
	}
	pq.Tasks = kept
	return pq.write(storePath)
}

func (m *Manager) loadOrInit() error {
	if m.storePath == "" {
		return nil
	}
	raw, err := os.ReadFile(m.storePath)
	if err != nil {
		if os.IsNotExist(err) {
			return m.saveLocked()
		}
		return fmt.Errorf("queue: read store: %w", err)
	}
	var pq persistedQueue
	if err := json.Unmarshal(raw, &pq); err != nil {
		return fmt.Errorf("queue: decode store: %w", err)
	}
	if pq.Config.MaxConcurrent > 0 {
		m.config = pq.Config
		m.globalLimiter.SetLimit(m.config.GlobalSpeedLimit)
	}
	now := time.Now().UTC()
	for _, t := range pq.Tasks {
		if t == nil || t.ID == "" {
			continue
		}
		// Auto-resume tasks that were actively running when the process exited/crashed.
		if t.State == StateRunning {
			t.State = StateQueued
			t.Speed = 0
			t.UpdatedAt = now
		}
		m.tasks[t.ID] = t
		m.order = append(m.order, t.ID)
	}
	return m.saveLocked()
}

func (m *Manager) saveLocked() error {
	if m.storePath == "" {
		return nil
	}
	tasks := make([]*Task, 0, len(m.order))
	for _, id := range m.order {
		if t, ok := m.tasks[id]; ok {
			tasks = append(tasks, t.clone())
		}
	}
	pq := persistedQueue{
		Version: 1,
		Config:  m.config,
		Tasks:   tasks,
	}
	return pq.write(m.storePath)
}

func (pq persistedQueue) write(storePath string) error {
	if err := os.MkdirAll(filepath.Dir(storePath), 0o700); err != nil {
		return fmt.Errorf("queue: mkdir: %w", err)
	}
	raw, err := json.MarshalIndent(pq, "", "  ")
	if err != nil {
		return fmt.Errorf("queue: marshal: %w", err)
	}
	tmp := fmt.Sprintf("%s.tmp.%d.%d", storePath, os.Getpid(), time.Now().UnixNano())
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return fmt.Errorf("queue: create temp: %w", err)
	}
	if _, err := f.Write(raw); err != nil {
		_ = f.Close()
		_ = os.Remove(tmp)
		return fmt.Errorf("queue: write temp: %w", err)
	}
	if err := f.Sync(); err != nil {
		_ = f.Close()
		_ = os.Remove(tmp)
		return fmt.Errorf("queue: sync temp: %w", err)
	}
	if err := f.Close(); err != nil {
		_ = os.Remove(tmp)
		return fmt.Errorf("queue: close temp: %w", err)
	}
	if err := os.Rename(tmp, storePath); err != nil {
		_ = os.Remove(tmp)
		return fmt.Errorf("queue: rename: %w", err)
	}
	return nil
}

func (m *Manager) emit(ev Event) {
	if m.onEvent != nil {
		ev.Timestamp = time.Now().UTC()
		m.onEvent(ev)
	}
}

func (m *Manager) triggerDispatch() {
	select {
	case m.dispatchCh <- struct{}{}:
	default:
	}
}

func (m *Manager) dispatchLoop() {
	defer close(m.loopDone)
	for {
		select {
		case <-m.stopCh:
			return
		case <-m.dispatchCh:
			m.scheduleAvailable()
		}
	}
}

func (m *Manager) scheduleAvailable() {
	m.mu.Lock()
	if m.closed || m.shuttingDwn {
		m.mu.Unlock()
		return
	}
	var toStart []*Task
	for _, id := range m.order {
		if len(m.active)+len(toStart) >= m.config.MaxConcurrent {
			break
		}
		if _, stillActive := m.active[id]; stillActive {
			continue
		}
		t := m.tasks[id]
		if t == nil || t.State != StateQueued {
			continue
		}
		t.State = StateRunning
		t.Error = ""
		t.UpdatedAt = time.Now().UTC()
		toStart = append(toStart, t)
	}
	if len(toStart) > 0 {
		_ = m.saveLocked()
	}

	type launched struct {
		task *Task
		ctx  context.Context
	}
	var launches []launched
	for _, t := range toStart {
		ctx, cancel := context.WithCancel(context.Background())
		m.active[t.ID] = cancel
		delete(m.stopReason, t.ID)
		m.wg.Add(1)
		launches = append(launches, launched{task: t.clone(), ctx: ctx})
	}
	m.mu.Unlock()

	for _, l := range launches {
		m.emit(Event{Type: "task_started", TaskID: l.task.ID, State: StateRunning, Task: l.task})
		go m.runTask(l.ctx, l.task)
	}
}

func (m *Manager) runTask(ctx context.Context, taskSnap *Task) {
	defer m.wg.Done()

	var lastSave time.Time
	onProgress := func(p engine.Progress) {
		m.mu.Lock()
		t, ok := m.tasks[taskSnap.ID]
		if !ok || t.State != StateRunning {
			m.mu.Unlock()
			return
		}
		t.Downloaded = p.Downloaded
		if p.Total > 0 {
			t.Total = p.Total
		}
		t.Speed = p.SpeedBytesPerSc
		t.Percent = p.Percent
		t.UpdatedAt = time.Now().UTC()
		if time.Since(lastSave) >= time.Second {
			_ = m.saveLocked()
			lastSave = time.Now()
		}
		cp := t.clone()
		m.mu.Unlock()

		m.emit(Event{
			Type:   "task_progress",
			TaskID: cp.ID,
			State:  cp.State,
			Task:   cp,
		})
	}

	err := m.runner(ctx, taskSnap, m.globalLimiter, onProgress)

	m.mu.Lock()
	delete(m.active, taskSnap.ID)
	reason, hasReason := m.stopReason[taskSnap.ID]
	delete(m.stopReason, taskSnap.ID)

	t, exists := m.tasks[taskSnap.ID]
	var ev *Event
	if exists {
		now := time.Now().UTC()
		t.Speed = 0
		t.UpdatedAt = now
		switch {
		case hasReason && reason == StateQueued:
			// Resumed while previous run was still winding down; keep queued so triggerDispatch launches cleanly.
			t.State = StateQueued
			t.Error = ""
		case hasReason && reason == StatePaused:
			t.State = StatePaused
			ev = &Event{Type: "task_paused", TaskID: t.ID, State: StatePaused, Task: t.clone()}
		case hasReason && reason == StateCancelled:
			t.State = StateCancelled
			ev = &Event{Type: "task_cancelled", TaskID: t.ID, State: StateCancelled, Task: t.clone()}
		case m.shuttingDwn:
			// Leave state as running (or queued) on graceful shutdown so next startup auto-resumes!
			t.State = StateRunning
		case err == nil:
			t.State = StateCompleted
			if t.Total > 0 {
				t.Downloaded = t.Total
			}
			t.Percent = 100
			t.Error = ""
			t.CompletedAt = &now
			ev = &Event{Type: "task_completed", TaskID: t.ID, State: StateCompleted, Task: t.clone()}
		default:
			t.State = StateFailed
			t.Error = err.Error()
			ev = &Event{Type: "task_failed", TaskID: t.ID, State: StateFailed, Task: t.clone(), Error: err.Error()}
		}
		_ = m.saveLocked()
	}
	m.mu.Unlock()

	if ev != nil {
		m.emit(*ev)
	}
	m.triggerDispatch()
}

// Add appends a new task to the persistent queue and triggers scheduling.
func (m *Manager) Add(req AddTaskRequest) (*Task, error) {
	if strings.TrimSpace(req.URL) == "" || strings.TrimSpace(req.DestPath) == "" {
		return nil, errors.New("queue: url and dest_path are required")
	}

	m.mu.Lock()
	if m.closed {
		m.mu.Unlock()
		return nil, ErrQueueClosed
	}

	id := strings.TrimSpace(req.ID)
	if id == "" {
		id = newTaskID()
	}
	if _, dup := m.tasks[id]; dup {
		m.mu.Unlock()
		return nil, fmt.Errorf("queue: duplicate task id %q", id)
	}

	now := time.Now().UTC()
	state := StateQueued
	if req.StartPaused {
		state = StatePaused
	}
	fn := strings.TrimSpace(req.Filename)
	if fn == "" {
		fn = filepath.Base(req.DestPath)
	}
	conns := req.Connections
	if conns <= 0 {
		conns = m.config.DefaultConnections
	}

	task := &Task{
		ID:            id,
		URL:           req.URL,
		Provider:      req.Provider,
		DestPath:      req.DestPath,
		Filename:      fn,
		Passcode:      req.Passcode,
		Headers:       req.Headers,
		Checksum:      req.Checksum,
		Connections:   conns,
		SpeedLimit:    req.SpeedLimit,
		SelectedFiles: req.SelectedFiles,
		State:         state,
		Metadata:      req.Metadata,
		CreatedAt:     now,
		UpdatedAt:     now,
	}
	m.tasks[id] = task
	m.order = append(m.order, id)
	if err := m.saveLocked(); err != nil {
		delete(m.tasks, id)
		m.order = m.order[:len(m.order)-1]
		m.mu.Unlock()
		return nil, err
	}
	snap := task.clone()
	m.mu.Unlock()

	m.emit(Event{Type: "task_queued", TaskID: snap.ID, State: snap.State, Task: snap})
	if !req.StartPaused {
		m.triggerDispatch()
	}
	return snap, nil
}

// Pause pauses a queued or running task while preserving durable resume files.
func (m *Manager) Pause(id string) (*Task, error) {
	m.mu.Lock()
	t, ok := m.tasks[id]
	if !ok {
		m.mu.Unlock()
		return nil, ErrTaskNotFound
	}
	switch t.State {
	case StatePaused:
		cp := t.clone()
		m.mu.Unlock()
		return cp, nil
	case StateQueued:
		if _, stillActive := m.active[id]; stillActive {
			m.stopReason[id] = StatePaused
		}
		t.State = StatePaused
		t.UpdatedAt = time.Now().UTC()
		_ = m.saveLocked()
		cp := t.clone()
		m.mu.Unlock()
		m.emit(Event{Type: "task_paused", TaskID: cp.ID, State: StatePaused, Task: cp})
		return cp, nil
	case StateRunning:
		m.stopReason[id] = StatePaused
		cancel := m.active[id]
		t.State = StatePaused
		t.Speed = 0
		t.UpdatedAt = time.Now().UTC()
		_ = m.saveLocked()
		cp := t.clone()
		m.mu.Unlock()
		if cancel != nil {
			cancel()
		}
		return cp, nil
	default:
		m.mu.Unlock()
		return nil, fmt.Errorf("%w: cannot pause task in state %s", ErrInvalidTransition, t.State)
	}
}

// Resume re-queues a paused, failed, or cancelled task.
func (m *Manager) Resume(id string) (*Task, error) {
	m.mu.Lock()
	if m.closed {
		m.mu.Unlock()
		return nil, ErrQueueClosed
	}
	t, ok := m.tasks[id]
	if !ok {
		m.mu.Unlock()
		return nil, ErrTaskNotFound
	}
	switch t.State {
	case StatePaused, StateFailed, StateCancelled:
		if _, stillActive := m.active[id]; stillActive {
			m.stopReason[id] = StateQueued
		}
		t.State = StateQueued
		t.Error = ""
		t.UpdatedAt = time.Now().UTC()
		_ = m.saveLocked()
		cp := t.clone()
		m.mu.Unlock()
		m.triggerDispatch()
		return cp, nil
	case StateQueued, StateRunning:
		cp := t.clone()
		m.mu.Unlock()
		return cp, nil
	default:
		m.mu.Unlock()
		return nil, fmt.Errorf("%w: cannot resume task in state %s", ErrInvalidTransition, t.State)
	}
}

// Cancel stops a task and marks it cancelled.
func (m *Manager) Cancel(id string) (*Task, error) {
	m.mu.Lock()
	t, ok := m.tasks[id]
	if !ok {
		m.mu.Unlock()
		return nil, ErrTaskNotFound
	}
	if t.State == StateCompleted {
		m.mu.Unlock()
		return nil, fmt.Errorf("%w: task already completed", ErrInvalidTransition)
	}
	cancel := m.active[id]
	if cancel != nil {
		m.stopReason[id] = StateCancelled
	}
	t.State = StateCancelled
	t.Speed = 0
	t.UpdatedAt = time.Now().UTC()
	_ = m.saveLocked()
	cp := t.clone()
	m.mu.Unlock()

	if cancel != nil {
		cancel()
	} else {
		m.emit(Event{Type: "task_cancelled", TaskID: cp.ID, State: StateCancelled, Task: cp})
	}
	return cp, nil
}

// Remove deletes a task from the queue (cancelling it first if active).
// If deletePartFiles is true, removes <DestPath>.part and <DestPath>.state.json.
func (m *Manager) Remove(id string, deletePartFiles bool) error {
	m.mu.Lock()
	t, ok := m.tasks[id]
	if !ok {
		m.mu.Unlock()
		return ErrTaskNotFound
	}
	destPath := t.DestPath
	cancel := m.active[id]
	if cancel != nil {
		m.stopReason[id] = StateCancelled
	}
	delete(m.tasks, id)
	for i, oid := range m.order {
		if oid == id {
			m.order = append(m.order[:i], m.order[i+1:]...)
			break
		}
	}
	_ = m.saveLocked()
	m.mu.Unlock()

	if cancel != nil {
		cancel()
	}
	if deletePartFiles && destPath != "" {
		_ = os.Remove(engine.PartPath(destPath))
		_ = os.Remove(engine.StatePath(destPath))
	}
	m.emit(Event{Type: "task_removed", TaskID: id, State: StateCancelled})
	return nil
}

// Get returns a snapshot of one task.
func (m *Manager) Get(id string) (*Task, bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	t, ok := m.tasks[id]
	if !ok {
		return nil, false
	}
	return t.clone(), true
}

// List returns snapshots of all tasks ordered by insertion time.
func (m *Manager) List() []*Task {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := make([]*Task, 0, len(m.order))
	for _, id := range m.order {
		if t, ok := m.tasks[id]; ok {
			out = append(out, t.clone())
		}
	}
	sort.SliceStable(out, func(i, j int) bool {
		return out[i].CreatedAt.Before(out[j].CreatedAt)
	})
	return out
}

// Config returns a copy of the current queue configuration.
func (m *Manager) Config() Config {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.config
}

// SetConfig updates queue concurrency, global speed limit, and default connections.
func (m *Manager) SetConfig(cfg Config) Config {
	m.mu.Lock()
	if cfg.MaxConcurrent > 0 {
		m.config.MaxConcurrent = cfg.MaxConcurrent
	}
	if cfg.GlobalSpeedLimit >= 0 {
		m.config.GlobalSpeedLimit = cfg.GlobalSpeedLimit
		m.globalLimiter.SetLimit(cfg.GlobalSpeedLimit)
	}
	if cfg.DefaultConnections > 0 {
		m.config.DefaultConnections = cfg.DefaultConnections
	}
	_ = m.saveLocked()
	updated := m.config
	m.mu.Unlock()

	m.triggerDispatch()
	return updated
}

// Shutdown gracefully stops scheduling, cancels running task contexts so they
// flush durable resume state, waits for active workers up to ctx, and persists queue.json.
func (m *Manager) Shutdown(ctx context.Context) error {
	m.mu.Lock()
	if m.closed {
		m.mu.Unlock()
		return nil
	}
	m.closed = true
	m.shuttingDwn = true
	cancels := make([]context.CancelFunc, 0, len(m.active))
	for _, cancel := range m.active {
		cancels = append(cancels, cancel)
	}
	_ = m.saveLocked()
	m.mu.Unlock()

	close(m.stopCh)
	<-m.loopDone

	for _, c := range cancels {
		c()
	}

	done := make(chan struct{})
	go func() {
		m.wg.Wait()
		close(done)
	}()

	select {
	case <-done:
	case <-ctx.Done():
		return ctx.Err()
	}

	m.mu.Lock()
	err := m.saveLocked()
	m.mu.Unlock()
	return err
}

func newTaskID() string {
	b := make([]byte, 8)
	_, _ = rand.Read(b)
	return "task_" + hex.EncodeToString(b)
}
