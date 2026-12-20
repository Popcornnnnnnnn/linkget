package staging

import (
	"context"
	"errors"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
)

func TestStagingIssueVerifyAndSafeDelete(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "staging.json")
	store, err := NewStore(storePath)
	if err != nil {
		t.Fatalf("NewStore failed: %v", err)
	}

	rcpt, err := store.Issue(IssueRequest{
		Provider:   "baidu",
		AccountID:  "acct-1",
		TaskID:     "task-42",
		RemoteID:   "fs-999",
		RemotePath: "/.linkget-staging/task-42/movie.mp4",
	})
	if err != nil {
		t.Fatalf("Issue failed: %v", err)
	}

	// Reload store from disk to verify persistence across restarts.
	reloaded, err := NewStore(storePath)
	if err != nil {
		t.Fatalf("reload NewStore failed: %v", err)
	}
	if err := reloaded.Verify(rcpt, "acct-1", "task-42", "fs-999"); err != nil {
		t.Fatalf("Verify on reloaded store failed: %v", err)
	}

	deleted := 0
	deleter := RemoteDeleterFunc(func(_ context.Context, provider, accountID, remoteID, remotePath string) error {
		deleted++
		if provider != "baidu" || accountID != "acct-1" || remoteID != "fs-999" {
			t.Errorf("unexpected delete args: %s %s %s %s", provider, accountID, remoteID, remotePath)
		}
		return nil
	})

	if err := reloaded.SafeDelete(context.Background(), rcpt, "acct-1", "task-42", deleter); err != nil {
		t.Fatalf("SafeDelete failed: %v", err)
	}
	if deleted != 1 {
		t.Fatalf("expected 1 delete call, got %d", deleted)
	}

	// Second delete with already-consumed receipt must be refused.
	if err := reloaded.SafeDelete(context.Background(), rcpt, "acct-1", "task-42", deleter); !errors.Is(err, ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner on replay, got %v", err)
	}
	if deleted != 1 {
		t.Fatalf("deleter must not be called on replay, got %d", deleted)
	}
}

func TestStagingRefusesUnverifiedOwnership(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "staging.json")
	store, err := NewStore(storePath)
	if err != nil {
		t.Fatalf("NewStore failed: %v", err)
	}

	// Issuing outside staging prefix must be refused.
	if _, err := store.Issue(IssueRequest{
		Provider:   "quark",
		AccountID:  "acct-1",
		TaskID:     "task-1",
		RemoteID:   "fid-1",
		RemotePath: "/MyPhotos/family.jpg",
	}); !errors.Is(err, ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner for non-staging path, got %v", err)
	}

	// Path traversal out of staging prefix must be refused.
	if _, err := store.Issue(IssueRequest{
		Provider:   "quark",
		AccountID:  "acct-1",
		TaskID:     "task-1",
		RemoteID:   "fid-1",
		RemotePath: "/.linkget-staging/../MyPhotos/family.jpg",
	}); !errors.Is(err, ErrUnverifiedOwner) {
		t.Fatalf("expected ErrUnverifiedOwner for traversal path, got %v", err)
	}

	rcpt, err := store.Issue(IssueRequest{
		Provider:   "quark",
		AccountID:  "acct-1",
		TaskID:     "task-1",
		RemoteID:   "fid-1",
		RemotePath: "/.linkget-staging/task-1/temp.bin",
	})
	if err != nil {
		t.Fatalf("Issue failed: %v", err)
	}

	called := false
	neverDelete := RemoteDeleterFunc(func(context.Context, string, string, string, string) error {
		called = true
		return nil
	})

	// Wrong account.
	if err := store.SafeDelete(context.Background(), rcpt, "acct-other", "task-1", neverDelete); !errors.Is(err, ErrUnverifiedOwner) {
		t.Fatalf("wrong account should fail with ErrUnverifiedOwner, got %v", err)
	}

	// Wrong task.
	if err := store.SafeDelete(context.Background(), rcpt, "acct-1", "task-other", neverDelete); !errors.Is(err, ErrUnverifiedOwner) {
		t.Fatalf("wrong task should fail with ErrUnverifiedOwner, got %v", err)
	}

	// Tampered remote ID.
	tampered := rcpt
	tampered.RemoteID = "fid-victim"
	if err := store.SafeDelete(context.Background(), tampered, "acct-1", "task-1", neverDelete); !errors.Is(err, ErrUnverifiedOwner) {
		t.Fatalf("tampered remoteID should fail with ErrUnverifiedOwner, got %v", err)
	}

	// Forged receipt from another store (different secret).
	otherStore, err := NewStore(filepath.Join(t.TempDir(), "other.json"))
	if err != nil {
		t.Fatalf("other NewStore failed: %v", err)
	}
	forged, err := otherStore.Issue(IssueRequest{
		Provider:   "quark",
		AccountID:  "acct-1",
		TaskID:     "task-1",
		RemoteID:   "fid-1",
		RemotePath: "/.linkget-staging/task-1/temp.bin",
	})
	if err != nil {
		t.Fatalf("other Issue failed: %v", err)
	}
	if err := store.SafeDelete(context.Background(), forged, "acct-1", "task-1", neverDelete); !errors.Is(err, ErrUnverifiedOwner) {
		t.Fatalf("foreign store receipt should fail with ErrUnverifiedOwner, got %v", err)
	}

	if called {
		t.Fatalf("deleter MUST NEVER be invoked when ownership verification fails")
	}
}

func TestStagingConcurrentSafeDeleteOnlyDeletesOnce(t *testing.T) {
	storePath := filepath.Join(t.TempDir(), "staging.json")
	store, err := NewStore(storePath)
	if err != nil {
		t.Fatalf("NewStore failed: %v", err)
	}
	rcpt, err := store.Issue(IssueRequest{
		Provider:   "baidu",
		AccountID:  "acct-1",
		TaskID:     "task-race",
		RemoteID:   "fs-race",
		RemotePath: "/.linkget-staging/task-race/file.bin",
	})
	if err != nil {
		t.Fatalf("Issue failed: %v", err)
	}

	entered := make(chan struct{})
	release := make(chan struct{})
	var deleteCalls atomic.Int32

	deleter := RemoteDeleterFunc(func(context.Context, string, string, string, string) error {
		if deleteCalls.Add(1) == 1 {
			close(entered)
			<-release
		}
		return nil
	})

	var wg sync.WaitGroup
	errs := make([]error, 2)
	wg.Add(1)
	go func() {
		defer wg.Done()
		errs[0] = store.SafeDelete(context.Background(), rcpt, "acct-1", "task-race", deleter)
	}()

	<-entered
	errs[1] = store.SafeDelete(context.Background(), rcpt, "acct-1", "task-race", deleter)
	close(release)
	wg.Wait()

	if errs[0] != nil {
		t.Fatalf("first SafeDelete failed: %v", errs[0])
	}
	if !errors.Is(errs[1], ErrUnverifiedOwner) {
		t.Fatalf("concurrent SafeDelete should fail with ErrUnverifiedOwner, got %v", errs[1])
	}
	if deleteCalls.Load() != 1 {
		t.Fatalf("DeleteRemote must be invoked strictly once, got %d", deleteCalls.Load())
	}
}

