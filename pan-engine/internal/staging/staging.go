// Package staging enforces cryptographic ownership proof for temporary cloud
// staging copies. No remote cloud file is ever auto-deleted unless its
// immutable StagingReceipt is verified against the current task, account,
// staging path prefix, and persisted store signature.
package staging

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

var (
	// ErrUnverifiedOwner is returned whenever cloud staging ownership cannot
	// be cryptographically proven. Callers MUST NOT delete the remote file.
	ErrUnverifiedOwner = errors.New("staging: unverified cloud staging ownership; refusing auto-delete")
	// ErrInvalidRequest indicates malformed staging receipt inputs.
	ErrInvalidRequest = errors.New("staging: invalid staging receipt request")
)

const (
	ReceiptVersion       = 1
	DefaultStagingPrefix = "/.linkget-staging/"
)

// StagingReceipt is an immutable cryptographic ownership record for a remote
// temporary copy created during cloud-drive transfer staging.
type StagingReceipt struct {
	Version    int       `json:"version"`
	ReceiptID  string    `json:"receipt_id"`
	Provider   string    `json:"provider"`
	AccountID  string    `json:"account_id"`
	TaskID     string    `json:"task_id"`
	RemoteID   string    `json:"remote_id"`
	RemotePath string    `json:"remote_path"`
	CreatedAt  time.Time `json:"created_at"`
	Nonce      string    `json:"nonce"`
	OwnerHash  string    `json:"owner_hash"`
	Signature  string    `json:"signature"`
	Consumed   bool      `json:"consumed"`
}

// IssueRequest holds the fields required to mint a StagingReceipt.
type IssueRequest struct {
	Provider   string
	AccountID  string
	TaskID     string
	RemoteID   string
	RemotePath string
	// SourceID is the shared file's own ID. A service that reports it as the copy's ID reported no copy.
	SourceID string
	// TaskDir, if set, is the folder made for this task. The copy must lie inside it.
	TaskDir string
}

// RemoteDeleter executes the remote cloud deletion after ownership verification succeeds.
type RemoteDeleter interface {
	DeleteRemote(ctx context.Context, provider, accountID, remoteID, remotePath string) error
}

// Limits for making and for deleting a temporary copy. After a stop, a copy that has started may still
// take both, so ExitTimeout covers them. PanClient waits as long before it kills the engine.
const (
	CopyTimeout    = 30 * time.Second
	CleanupTimeout = 10 * time.Second
	ExitTimeout    = CopyTimeout + CleanupTimeout + 5*time.Second
)

// CopyContext lets a copy that has started finish after a cancel, so that it can be found and deleted.
func CopyContext(ctx context.Context) (context.Context, context.CancelFunc, error) {
	if err := ctx.Err(); err != nil {
		return nil, nil, err
	}
	copyCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), CopyTimeout)
	return copyCtx, cancel, nil
}

// CleanupContext outlives a cancelled transfer long enough to delete its temporary cloud copy.
func CleanupContext() (context.Context, context.CancelFunc) {
	return context.WithTimeout(context.Background(), CleanupTimeout)
}

// RemoteDeleterFunc adapts a function to RemoteDeleter.
type RemoteDeleterFunc func(ctx context.Context, provider, accountID, remoteID, remotePath string) error

func (f RemoteDeleterFunc) DeleteRemote(ctx context.Context, provider, accountID, remoteID, remotePath string) error {
	return f(ctx, provider, accountID, remoteID, remotePath)
}

// ComputeOwnerHash deterministically binds account, task, provider, remote ID,
// remote path, creation timestamp, and nonce into a domain-separated SHA-256 hex digest.
func ComputeOwnerHash(provider, accountID, taskID, remoteID, remotePath string, createdAt time.Time, nonce string) string {
	h := sha256.New()
	parts := []string{
		"linkget-cloud-staging-owner-v1",
		provider,
		accountID,
		taskID,
		remoteID,
		remotePath,
		createdAt.UTC().Format(time.RFC3339Nano),
		nonce,
	}
	for _, p := range parts {
		h.Write([]byte(p))
		h.Write([]byte{0})
	}
	return hex.EncodeToString(h.Sum(nil))
}

func computeSignature(secret []byte, r StagingReceipt) string {
	mac := hmac.New(sha256.New, secret)
	fields := []string{
		fmt.Sprintf("v=%d", r.Version),
		r.ReceiptID,
		r.Provider,
		r.AccountID,
		r.TaskID,
		r.RemoteID,
		r.RemotePath,
		r.CreatedAt.UTC().Format(time.RFC3339Nano),
		r.Nonce,
		r.OwnerHash,
	}
	for _, f := range fields {
		mac.Write([]byte(f))
		mac.Write([]byte{0})
	}
	return hex.EncodeToString(mac.Sum(nil))
}

type persistedStore struct {
	Version  int                       `json:"version"`
	Secret   string                    `json:"secret_hex"`
	Receipts map[string]StagingReceipt `json:"receipts"`
}

// Store persists and verifies immutable staging receipts on disk with atomic writes.
type Store struct {
	mu            sync.Mutex
	path          string
	stagingPrefix string
	secret        []byte
	receipts      map[string]StagingReceipt
	inFlight      map[string]bool
}

// NewStore opens or initializes a staging receipt store at storePath.
func NewStore(storePath string) (*Store, error) {
	return NewStoreWithPrefix(storePath, DefaultStagingPrefix)
}

// NewStoreWithPrefix opens or initializes a store enforcing the given remote staging path prefix.
func NewStoreWithPrefix(storePath, stagingPrefix string) (*Store, error) {
	if strings.TrimSpace(storePath) == "" {
		return nil, fmt.Errorf("%w: store path is empty", ErrInvalidRequest)
	}
	prefix := normalizeStagingPrefix(stagingPrefix)
	if prefix == "/" {
		return nil, fmt.Errorf("%w: staging prefix cannot be root '/'", ErrInvalidRequest)
	}

	s := &Store{
		path:          storePath,
		stagingPrefix: prefix,
		receipts:      make(map[string]StagingReceipt),
		inFlight:      make(map[string]bool),
	}

	if err := s.loadOrInit(); err != nil {
		return nil, err
	}
	return s, nil
}

func normalizeStagingPrefix(p string) string {
	clean := path.Clean("/" + strings.TrimSpace(p))
	if clean == "/" {
		return "/"
	}
	return clean + "/"
}

func (s *Store) loadOrInit() error {
	data, err := os.ReadFile(s.path)
	if err != nil {
		if !os.IsNotExist(err) {
			return fmt.Errorf("staging: read store: %w", err)
		}
		sec := make([]byte, 32)
		if _, err := rand.Read(sec); err != nil {
			return fmt.Errorf("staging: generate secret: %w", err)
		}
		s.secret = sec
		return s.saveLocked()
	}

	var ps persistedStore
	if err := json.Unmarshal(data, &ps); err != nil {
		return fmt.Errorf("staging: decode store: %w", err)
	}
	sec, err := hex.DecodeString(ps.Secret)
	if err != nil || len(sec) < 32 {
		return fmt.Errorf("%w: corrupted store secret", ErrUnverifiedOwner)
	}
	s.secret = sec
	if ps.Receipts != nil {
		s.receipts = ps.Receipts
	}
	return nil
}

func (s *Store) saveLocked() error {
	if err := os.MkdirAll(filepath.Dir(s.path), 0o700); err != nil {
		return fmt.Errorf("staging: mkdir: %w", err)
	}
	ps := persistedStore{
		Version:  ReceiptVersion,
		Secret:   hex.EncodeToString(s.secret),
		Receipts: s.receipts,
	}
	raw, err := json.MarshalIndent(ps, "", "  ")
	if err != nil {
		return fmt.Errorf("staging: marshal store: %w", err)
	}
	tmpPath := fmt.Sprintf("%s.tmp.%d.%d", s.path, os.Getpid(), time.Now().UnixNano())
	f, err := os.OpenFile(tmpPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return fmt.Errorf("staging: create temp store: %w", err)
	}
	if _, err := f.Write(raw); err != nil {
		_ = f.Close()
		_ = os.Remove(tmpPath)
		return fmt.Errorf("staging: write temp store: %w", err)
	}
	if err := f.Sync(); err != nil {
		_ = f.Close()
		_ = os.Remove(tmpPath)
		return fmt.Errorf("staging: sync temp store: %w", err)
	}
	if err := f.Close(); err != nil {
		_ = os.Remove(tmpPath)
		return fmt.Errorf("staging: close temp store: %w", err)
	}
	if err := os.Rename(tmpPath, s.path); err != nil {
		_ = os.Remove(tmpPath)
		return fmt.Errorf("staging: atomic rename: %w", err)
	}
	return nil
}

func (s *Store) validateRemotePath(remotePath string) error {
	if remotePath == "" || strings.Contains(remotePath, "\x00") {
		return fmt.Errorf("%w: empty or null remote path", ErrUnverifiedOwner)
	}
	// Reject explicit path traversal segments before cleaning.
	for _, seg := range strings.Split(remotePath, "/") {
		if seg == ".." {
			return fmt.Errorf("%w: path traversal segment in %q", ErrUnverifiedOwner, remotePath)
		}
	}
	clean := path.Clean("/" + remotePath)
	if !strings.HasPrefix(clean, s.stagingPrefix) || clean == strings.TrimSuffix(s.stagingPrefix, "/") {
		return fmt.Errorf("%w: remote path %q is outside staging prefix %q", ErrUnverifiedOwner, remotePath, s.stagingPrefix)
	}
	return nil
}

// Issue creates and persists a signed immutable StagingReceipt for a newly staged cloud file.
func (s *Store) Issue(req IssueRequest) (StagingReceipt, error) {
	if strings.TrimSpace(req.Provider) == "" ||
		strings.TrimSpace(req.AccountID) == "" ||
		strings.TrimSpace(req.TaskID) == "" ||
		strings.TrimSpace(req.RemoteID) == "" {
		return StagingReceipt{}, fmt.Errorf("%w: provider, account_id, task_id, and remote_id are required", ErrInvalidRequest)
	}
	if err := s.validateRemotePath(req.RemotePath); err != nil {
		return StagingReceipt{}, err
	}
	if req.SourceID != "" && strings.TrimSpace(req.RemoteID) == req.SourceID {
		return StagingReceipt{}, fmt.Errorf("%w: the copy has the shared file's own ID", ErrUnverifiedOwner)
	}
	if req.TaskDir != "" && !strings.HasPrefix(path.Clean("/"+req.RemotePath), path.Clean("/"+req.TaskDir)+"/") {
		return StagingReceipt{}, fmt.Errorf("%w: remote path %q is outside this task's folder", ErrUnverifiedOwner, req.RemotePath)
	}

	nonceBytes := make([]byte, 16)
	idBytes := make([]byte, 12)
	if _, err := rand.Read(nonceBytes); err != nil {
		return StagingReceipt{}, fmt.Errorf("staging: nonce: %w", err)
	}
	if _, err := rand.Read(idBytes); err != nil {
		return StagingReceipt{}, fmt.Errorf("staging: receipt id: %w", err)
	}

	now := time.Now().UTC()
	nonce := hex.EncodeToString(nonceBytes)
	cleanRemotePath := path.Clean("/" + req.RemotePath)

	r := StagingReceipt{
		Version:    ReceiptVersion,
		ReceiptID:  "rcpt_" + hex.EncodeToString(idBytes),
		Provider:   strings.TrimSpace(req.Provider),
		AccountID:  strings.TrimSpace(req.AccountID),
		TaskID:     strings.TrimSpace(req.TaskID),
		RemoteID:   strings.TrimSpace(req.RemoteID),
		RemotePath: cleanRemotePath,
		CreatedAt:  now,
		Nonce:      nonce,
		OwnerHash:  ComputeOwnerHash(strings.TrimSpace(req.Provider), strings.TrimSpace(req.AccountID), strings.TrimSpace(req.TaskID), strings.TrimSpace(req.RemoteID), cleanRemotePath, now, nonce),
	}

	s.mu.Lock()
	defer s.mu.Unlock()
	r.Signature = computeSignature(s.secret, r)
	s.receipts[r.ReceiptID] = r
	if err := s.saveLocked(); err != nil {
		delete(s.receipts, r.ReceiptID)
		return StagingReceipt{}, err
	}
	return r, nil
}

// Verify cryptographically proves that receipt belongs to expectedAccountID,
// expectedTaskID, and expectedRemoteID, matches the immutable stored receipt,
// and targets a path inside the store's staging prefix.
func (s *Store) Verify(receipt StagingReceipt, expectedAccountID, expectedTaskID, expectedRemoteID string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.verifyLocked(receipt, expectedAccountID, expectedTaskID, expectedRemoteID)
}

func (s *Store) verifyLocked(receipt StagingReceipt, expectedAccountID, expectedTaskID, expectedRemoteID string) error {
	if receipt.Version != ReceiptVersion || receipt.ReceiptID == "" || receipt.Nonce == "" {
		return fmt.Errorf("%w: incomplete receipt metadata", ErrUnverifiedOwner)
	}
	if err := s.validateRemotePath(receipt.RemotePath); err != nil {
		return err
	}

	// Must match expected caller context (task + account + remote object).
	if expectedAccountID == "" || receipt.AccountID != expectedAccountID {
		return fmt.Errorf("%w: account mismatch", ErrUnverifiedOwner)
	}
	if expectedTaskID == "" || receipt.TaskID != expectedTaskID {
		return fmt.Errorf("%w: task mismatch", ErrUnverifiedOwner)
	}
	if expectedRemoteID == "" || receipt.RemoteID != expectedRemoteID {
		return fmt.Errorf("%w: remote object ID mismatch", ErrUnverifiedOwner)
	}

	// Recompute OwnerHash and compare in constant time.
	wantOwnerHash := ComputeOwnerHash(
		receipt.Provider,
		receipt.AccountID,
		receipt.TaskID,
		receipt.RemoteID,
		receipt.RemotePath,
		receipt.CreatedAt,
		receipt.Nonce,
	)
	if !hmac.Equal([]byte(wantOwnerHash), []byte(receipt.OwnerHash)) {
		return fmt.Errorf("%w: owner hash mismatch", ErrUnverifiedOwner)
	}

	// Recompute HMAC signature and compare in constant time.
	wantSig := computeSignature(s.secret, receipt)
	if !hmac.Equal([]byte(wantSig), []byte(receipt.Signature)) {
		return fmt.Errorf("%w: receipt signature invalid", ErrUnverifiedOwner)
	}

	// Must exist in persistent receipt ledger and be identical to immutable original.
	stored, ok := s.receipts[receipt.ReceiptID]
	if !ok {
		return fmt.Errorf("%w: receipt not found in ledger", ErrUnverifiedOwner)
	}
	if stored.Consumed {
		return fmt.Errorf("%w: receipt already consumed", ErrUnverifiedOwner)
	}
	if stored.Provider != receipt.Provider ||
		stored.AccountID != receipt.AccountID ||
		stored.TaskID != receipt.TaskID ||
		stored.RemoteID != receipt.RemoteID ||
		stored.RemotePath != receipt.RemotePath ||
		!stored.CreatedAt.Equal(receipt.CreatedAt) ||
		stored.Nonce != receipt.Nonce ||
		!hmac.Equal([]byte(stored.OwnerHash), []byte(receipt.OwnerHash)) ||
		!hmac.Equal([]byte(stored.Signature), []byte(receipt.Signature)) {
		return fmt.Errorf("%w: receipt diverged from immutable ledger record", ErrUnverifiedOwner)
	}
	return nil
}

// SafeDelete verifies ownership BEFORE invoking deleter.DeleteRemote. If ownership
// cannot be cryptographically proven or another deletion for the same receipt is
// already in-flight, deleter is NEVER called and ErrUnverifiedOwner is returned.
func (s *Store) SafeDelete(ctx context.Context, receipt StagingReceipt, expectedAccountID, expectedTaskID string, deleter RemoteDeleter) error {
	if deleter == nil {
		return fmt.Errorf("%w: nil deleter", ErrInvalidRequest)
	}

	s.mu.Lock()
	if err := s.verifyLocked(receipt, expectedAccountID, expectedTaskID, receipt.RemoteID); err != nil {
		s.mu.Unlock()
		return err
	}
	if s.inFlight[receipt.ReceiptID] {
		s.mu.Unlock()
		return fmt.Errorf("%w: receipt deletion already in-flight", ErrUnverifiedOwner)
	}
	s.inFlight[receipt.ReceiptID] = true
	s.mu.Unlock()

	err := deleter.DeleteRemote(ctx, receipt.Provider, receipt.AccountID, receipt.RemoteID, receipt.RemotePath)

	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.inFlight, receipt.ReceiptID)
	if err != nil {
		return err
	}
	if stored, ok := s.receipts[receipt.ReceiptID]; ok {
		stored.Consumed = true
		s.receipts[receipt.ReceiptID] = stored
		_ = s.saveLocked()
	}
	return nil
}

// Get retrieves an immutable copy of a receipt by ID.
func (s *Store) Get(receiptID string) (StagingReceipt, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	r, ok := s.receipts[receiptID]
	return r, ok
}
