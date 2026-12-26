package queue

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"linkget-pan/internal/engine"
)

func waitForState(t *testing.T, m *Manager, id string, want State, timeout time.Duration) *Task {
	t.Helper()
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		if task, ok := m.Get(id); ok && task.State == want {
			return task
		}
		time.Sleep(15 * time.Millisecond)
	}
	task, _ := m.Get(id)
	t.Fatalf("timed out waiting for task %s to reach %s (current=%+v)", id, want, task)
	return nil
}

func TestQueueBoundedConcurrencyAndPauseResume(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "queue.json")

	var currentRunning atomic.Int32
	var maxObserved atomic.Int32
	release := make(chan struct{})

	runner := func(ctx context.Context, task *Task, _ *engine.Limiter, onProg func(engine.Progress)) error {
		cur := currentRunning.Add(1)
		for {
			prev := maxObserved.Load()
			if cur <= prev || maxObserved.CompareAndSwap(prev, cur) {
				break
			}
		}
		defer currentRunning.Add(-1)

		onProg(engine.Progress{Downloaded: 50, Total: 100, Percent: 50, Phase: "downloading"})
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-release:
			onProg(engine.Progress{Downloaded: 100, Total: 100, Percent: 100, Phase: "completed"})
			return nil
		}
	}

	cfg := Config{MaxConcurrent: 2, DefaultConnections: 4}
	mgr, err := NewManager(storePath, cfg, runner, nil)
	if err != nil {
		t.Fatalf("NewManager failed: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = mgr.Shutdown(ctx)
	}()

	var ids []string
	for i := 0; i < 4; i++ {
		task, err := mgr.Add(AddTaskRequest{
			URL:      "https://example.com/file.bin",
			DestPath: filepath.Join(t.TempDir(), "file.bin"),
		})
		if err != nil {
			t.Fatalf("Add failed: %v", err)
		}
		ids = append(ids, task.ID)
	}

	// Wait until 2 are running and check bounded concurrency never exceeds 2.
	waitForState(t, mgr, ids[0], StateRunning, 2*time.Second)
	waitForState(t, mgr, ids[1], StateRunning, 2*time.Second)
	time.Sleep(60 * time.Millisecond)
	if maxObserved.Load() > 2 {
		t.Fatalf("bounded concurrency violated: maxObserved=%d want <= 2", maxObserved.Load())
	}

	// Pause task 0 -> task 2 should start!
	if _, err := mgr.Pause(ids[0]); err != nil {
		t.Fatalf("Pause failed: %v", err)
	}
	waitForState(t, mgr, ids[0], StatePaused, 2*time.Second)
	waitForState(t, mgr, ids[2], StateRunning, 2*time.Second)

	// Unblock remaining tasks and resume task 0.
	close(release)
	for _, id := range ids[1:] {
		waitForState(t, mgr, id, StateCompleted, 2*time.Second)
	}
	if _, err := mgr.Resume(ids[0]); err != nil {
		t.Fatalf("Resume failed: %v", err)
	}
	waitForState(t, mgr, ids[0], StateCompleted, 2*time.Second)
}

func TestQueueCrashRecoveryAutoResumesActiveTasks(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "queue.json")

	// Simulate an unclean crash where task_running was mid-flight and task_paused was paused.
	now := time.Now().UTC()
	crashed := persistedQueue{
		Version: 1,
		Config:  Config{MaxConcurrent: 2, DefaultConnections: 4},
		Tasks: []*Task{
			{
				ID:        "task_running",
				URL:       "https://example.com/recover.bin",
				DestPath:  filepath.Join(t.TempDir(), "recover.bin"),
				State:     StateRunning,
				CreatedAt: now,
				UpdatedAt: now,
			},
			{
				ID:        "task_paused",
				URL:       "https://example.com/paused.bin",
				DestPath:  filepath.Join(t.TempDir(), "paused.bin"),
				State:     StatePaused,
				CreatedAt: now.Add(time.Second),
				UpdatedAt: now.Add(time.Second),
			},
		},
	}
	raw, _ := json.MarshalIndent(crashed, "", "  ")
	if err := os.WriteFile(storePath, raw, 0o600); err != nil {
		t.Fatalf("write crashed queue: %v", err)
	}

	var mu sync.Mutex
	ranIDs := make(map[string]int)
	runner := func(ctx context.Context, task *Task, _ *engine.Limiter, onProg func(engine.Progress)) error {
		mu.Lock()
		ranIDs[task.ID]++
		mu.Unlock()
		onProg(engine.Progress{Downloaded: 10, Total: 10, Percent: 100, Phase: "completed"})
		return nil
	}

	mgr, err := NewManager(storePath, DefaultConfig(), runner, nil)
	if err != nil {
		t.Fatalf("NewManager recovery failed: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = mgr.Shutdown(ctx)
	}()

	// task_running must auto-resume and finish; task_paused must stay paused!
	waitForState(t, mgr, "task_running", StateCompleted, 2*time.Second)
	time.Sleep(50 * time.Millisecond)

	pausedTask, ok := mgr.Get("task_paused")
	if !ok || pausedTask.State != StatePaused {
		t.Fatalf("task_paused should remain paused after restart, got %+v", pausedTask)
	}
	mu.Lock()
	defer mu.Unlock()
	if ranIDs["task_running"] != 1 || ranIDs["task_paused"] != 0 {
		t.Fatalf("unexpected execution counts: %+v", ranIDs)
	}
}

func TestQueueGracefulShutdownPreservesActiveTaskForNextBoot(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "queue.json")
	started := make(chan struct{})

	runner := func(ctx context.Context, task *Task, _ *engine.Limiter, _ func(engine.Progress)) error {
		select {
		case started <- struct{}{}:
		default:
		}
		<-ctx.Done()
		return ctx.Err()
	}

	mgr, err := NewManager(storePath, Config{MaxConcurrent: 1, DefaultConnections: 2}, runner, nil)
	if err != nil {
		t.Fatalf("NewManager failed: %v", err)
	}
	added, err := mgr.Add(AddTaskRequest{
		ID:       "task_graceful",
		URL:      "https://example.com/big.bin",
		DestPath: filepath.Join(t.TempDir(), "big.bin"),
	})
	if err != nil {
		t.Fatalf("Add failed: %v", err)
	}
	<-started

	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	if err := mgr.Shutdown(ctx); err != nil {
		t.Fatalf("Shutdown failed: %v", err)
	}

	// Reboot with a completing runner -> task_graceful must automatically resume and complete!
	mgr2, err := NewManager(storePath, DefaultConfig(), func(context.Context, *Task, *engine.Limiter, func(engine.Progress)) error {
		return nil
	}, nil)
	if err != nil {
		t.Fatalf("reboot NewManager failed: %v", err)
	}
	defer func() {
		c2, cancel2 := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel2()
		_ = mgr2.Shutdown(c2)
	}()

	waitForState(t, mgr2, added.ID, StateCompleted, 2*time.Second)
}

func TestQueueCancelAndRemoveDeletesPartFiles(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "queue.json")
	dest := filepath.Join(t.TempDir(), "removable.bin")
	_ = os.WriteFile(engine.PartPath(dest), []byte("partial"), 0o644)
	_ = os.WriteFile(engine.StatePath(dest), []byte("{}"), 0o600)

	mgr, err := NewManager(storePath, DefaultConfig(), func(ctx context.Context, _ *Task, _ *engine.Limiter, _ func(engine.Progress)) error {
		<-ctx.Done()
		return ctx.Err()
	}, nil)
	if err != nil {
		t.Fatalf("NewManager failed: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = mgr.Shutdown(ctx)
	}()

	added, err := mgr.Add(AddTaskRequest{
		URL:         "https://example.com/removable.bin",
		DestPath:    dest,
		StartPaused: true,
	})
	if err != nil {
		t.Fatalf("Add failed: %v", err)
	}
	cancelled, err := mgr.Cancel(added.ID)
	if err != nil || cancelled.State != StateCancelled {
		t.Fatalf("Cancel failed: task=%+v err=%v", cancelled, err)
	}
	if err := mgr.Remove(added.ID, true); err != nil {
		t.Fatalf("Remove failed: %v", err)
	}
	if _, err := os.Stat(engine.PartPath(dest)); !os.IsNotExist(err) {
		t.Fatalf("expected .part file to be deleted on Remove(deleteFiles=true)")
	}
	if _, err := os.Stat(engine.StatePath(dest)); !os.IsNotExist(err) {
		t.Fatalf("expected .state.json to be deleted on Remove(deleteFiles=true)")
	}
}

func TestQueuePauseImmediateResumeDoesNotOverlapOrFail(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "queue.json")
	firstStarted := make(chan struct{})
	var attempt atomic.Int32
	var activeOnTask atomic.Int32
	var maxConcurrentOnTask atomic.Int32

	runner := func(ctx context.Context, task *Task, _ *engine.Limiter, _ func(engine.Progress)) error {
		cur := activeOnTask.Add(1)
		for {
			prev := maxConcurrentOnTask.Load()
			if cur <= prev || maxConcurrentOnTask.CompareAndSwap(prev, cur) {
				break
			}
		}
		defer activeOnTask.Add(-1)

		runNum := attempt.Add(1)
		if runNum == 1 {
			close(firstStarted)
			<-ctx.Done()
			// Simulate slow flush of .state.json after cancellation while Resume() has already been called.
			time.Sleep(80 * time.Millisecond)
			return ctx.Err()
		}
		return nil
	}

	mgr, err := NewManager(storePath, Config{MaxConcurrent: 2, DefaultConnections: 2}, runner, nil)
	if err != nil {
		t.Fatalf("NewManager failed: %v", err)
	}
	defer func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = mgr.Shutdown(ctx)
	}()

	task, err := mgr.Add(AddTaskRequest{
		URL:      "https://example.com/overlap.bin",
		DestPath: filepath.Join(t.TempDir(), "overlap.bin"),
	})
	if err != nil {
		t.Fatalf("Add failed: %v", err)
	}
	<-firstStarted

	// Immediately Pause then Resume while run 1 is still winding down!
	if _, err := mgr.Pause(task.ID); err != nil {
		t.Fatalf("Pause failed: %v", err)
	}
	if _, err := mgr.Resume(task.ID); err != nil {
		t.Fatalf("Resume failed: %v", err)
	}

	waitForState(t, mgr, task.ID, StateCompleted, 3*time.Second)
	if maxConcurrentOnTask.Load() != 1 {
		t.Fatalf("task overlapped with itself! maxConcurrentOnTask=%d want 1", maxConcurrentOnTask.Load())
	}
	if attempt.Load() != 2 {
		t.Fatalf("expected exactly 2 runner invocations (paused run + resumed run), got %d", attempt.Load())
	}
}



func TestOneCommandDownloadLeavesTheSharedQueueFileAlone(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "queue.json")
	mgr, err := NewManager(storePath, DefaultConfig(), func(context.Context, *Task, *engine.Limiter, func(engine.Progress)) error {
		return nil
	}, nil)
	if err != nil {
		t.Fatal(err)
	}
	other := []byte("written by another process")
	if err := os.WriteFile(storePath, other, 0o600); err != nil {
		t.Fatal(err)
	}
	added, err := mgr.Add(AddTaskRequest{URL: "https://example.com/c", DestPath: "/tmp/c", Ephemeral: true})
	if err != nil {
		t.Fatal(err)
	}
	waitForState(t, mgr, added.ID, StateCompleted, 2*time.Second)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_ = mgr.Shutdown(ctx)
	if got, _ := os.ReadFile(storePath); !bytes.Equal(got, other) {
		t.Fatalf("queue file was rewritten: %s", got)
	}
}

func TestQueueNeverStoresOneCommandDownloadsOrLogins(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "queue.json")
	old := persistedQueue{Version: 1, Config: DefaultConfig(), Tasks: []*Task{
		{ID: "old", URL: "https://example.com/a", DestPath: "/tmp/a", State: StateRunning, Headers: map[string]string{"cookie": "secret"}},
		{ID: "kept", URL: "https://example.com/b", DestPath: "/tmp/b", State: StatePaused},
	}}
	raw, _ := json.Marshal(old)
	if err := os.WriteFile(storePath, raw, 0o600); err != nil {
		t.Fatal(err)
	}
	mgr, err := NewManager(storePath, DefaultConfig(), func(context.Context, *Task, *engine.Limiter, func(engine.Progress)) error {
		return nil
	}, nil)
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := mgr.Get("old"); ok {
		t.Fatal("a stored task with account cookies was resumed")
	}
	added, err := mgr.Add(AddTaskRequest{URL: "https://example.com/c", DestPath: "/tmp/c", Headers: map[string]string{"Cookie": "secret"}, Ephemeral: true})
	if err != nil {
		t.Fatal(err)
	}
	waitForState(t, mgr, added.ID, StateCompleted, 2*time.Second)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_ = mgr.Shutdown(ctx)
	saved, err := os.ReadFile(storePath)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(saved), "secret") || strings.Contains(string(saved), added.ID) || !strings.Contains(string(saved), "kept") {
		t.Fatalf("unexpected queue file: %s", saved)
	}
}
