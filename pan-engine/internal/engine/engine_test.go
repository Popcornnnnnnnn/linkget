package engine

import (
	"bytes"
	"context"
	"crypto/md5"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"hash/crc64"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func makeDeterministicPayload(size int) []byte {
	out := make([]byte, size)
	for i := range out {
		out[i] = byte((i*31 + 17) & 0xff)
	}
	return out
}

func newRangeServer(t *testing.T, payload []byte, etag string, hook func(w http.ResponseWriter, r *http.Request, start, end int64) bool) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if etag != "" {
			w.Header().Set("ETag", etag)
		}
		w.Header().Set("Accept-Ranges", "bytes")
		if r.Method == http.MethodHead {
			w.Header().Set("Content-Length", strconv.Itoa(len(payload)))
			w.WriteHeader(http.StatusOK)
			return
		}
		rng := r.Header.Get("Range")
		if rng == "" {
			w.Header().Set("Content-Length", strconv.Itoa(len(payload)))
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write(payload)
			return
		}
		spec := strings.TrimPrefix(rng, "bytes=")
		parts := strings.SplitN(spec, "-", 2)
		start, _ := strconv.ParseInt(parts[0], 10, 64)
		end := int64(len(payload) - 1)
		if parts[1] != "" {
			end, _ = strconv.ParseInt(parts[1], 10, 64)
		}
		if end >= int64(len(payload)) {
			end = int64(len(payload) - 1)
		}
		if hook != nil && hook(w, r, start, end) {
			return
		}
		chunk := payload[start : end+1]
		w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, end, len(payload)))
		w.Header().Set("Content-Length", strconv.Itoa(len(chunk)))
		w.WriteHeader(http.StatusPartialContent)
		_, _ = w.Write(chunk)
	}))
}

func TestWorkStealingRangeDownload(t *testing.T) {
	payload := makeDeterministicPayload(256 * 1024) // 256 KiB
	wantSHA := sha256.Sum256(payload)

	// Throttle segment starting at 0 so fast workers finish their segments and steal its tail!
	srv := newRangeServer(t, payload, `"etag-v1"`, func(w http.ResponseWriter, r *http.Request, start, end int64) bool {
		if start == 0 && end > 0 {
			w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, end, len(payload)))
			w.Header().Set("Content-Length", strconv.FormatInt(end-start+1, 10))
			w.WriteHeader(http.StatusPartialContent)
			pos := start
			for pos <= end {
				if r.Context().Err() != nil {
					return true
				}
				next := pos + 4096
				if next > end+1 {
					next = end + 1
				}
				_, _ = w.Write(payload[pos:next])
				if fl, ok := w.(http.Flusher); ok {
					fl.Flush()
				}
				pos = next
				time.Sleep(15 * time.Millisecond)
			}
			return true
		}
		return false
	})
	defer srv.Close()

	dest := filepath.Join(t.TempDir(), "file.bin")
	dl := NewDownloader(nil)
	res, err := dl.Download(context.Background(), DownloadOptions{
		URL:           srv.URL + "/file.bin",
		DestPath:      dest,
		Connections:   4,
		MinSplitBytes: 16 * 1024,
		MinStealBytes: 8 * 1024,
		Checksum: &ChecksumSpec{
			Algorithm: AlgoSHA256,
			Expected:  hex.EncodeToString(wantSHA[:]),
		},
	})
	if err != nil {
		t.Fatalf("Download failed: %v", err)
	}
	if res.StolenSegments == 0 {
		t.Fatalf("expected work-stealing to occur (>0 stolen segments), got 0")
	}
	if res.Checksum == nil || !res.Checksum.Verified {
		t.Fatalf("expected verified SHA256 checksum, got %+v", res.Checksum)
	}
	got, err := os.ReadFile(dest)
	if err != nil {
		t.Fatalf("read dest failed: %v", err)
	}
	if !bytes.Equal(got, payload) {
		t.Fatalf("downloaded bytes do not match payload")
	}
	// State and .part files must be cleaned up on success.
	if _, err := os.Stat(PartPath(dest)); !os.IsNotExist(err) {
		t.Fatalf(".part file should be removed after commit")
	}
	if _, err := os.Stat(StatePath(dest)); !os.IsNotExist(err) {
		t.Fatalf(".state.json should be removed after commit")
	}
}

func TestSlowConnectionWatchdogAndFailover(t *testing.T) {
	payload := makeDeterministicPayload(64 * 1024)
	var firstReqStalled atomic.Bool

	srv := newRangeServer(t, payload, `"etag-wd"`, func(w http.ResponseWriter, r *http.Request, start, end int64) bool {
		// Stall the very first range request completely until watchdog cancels it.
		if start == 0 && end > 0 && firstReqStalled.CompareAndSwap(false, true) {
			w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, end, len(payload)))
			w.Header().Set("Content-Length", strconv.FormatInt(end-start+1, 10))
			w.WriteHeader(http.StatusPartialContent)
			if fl, ok := w.(http.Flusher); ok {
				fl.Flush()
			}
			<-r.Context().Done()
			return true
		}
		return false
	})
	defer srv.Close()

	dest := filepath.Join(t.TempDir(), "watchdog.bin")
	dl := NewDownloader(nil)
	res, err := dl.Download(context.Background(), DownloadOptions{
		URL:           srv.URL + "/watchdog.bin",
		DestPath:      dest,
		Connections:   2,
		MinSplitBytes: 16 * 1024,
		MinStealBytes: 64 * 1024,
		StallTimeout:  120 * time.Millisecond,
		WatchdogTick:  30 * time.Millisecond,
		MaxRetries:    3,
	})
	if err != nil {
		t.Fatalf("Download with watchdog failover failed: %v", err)
	}
	if res.WatchdogResets == 0 {
		t.Fatalf("expected watchdog reset count > 0, got 0")
	}
	got, err := os.ReadFile(dest)
	if err != nil || !bytes.Equal(got, payload) {
		t.Fatalf("watchdog failover produced invalid output (err=%v, len=%d)", err, len(got))
	}
}

func TestDurableResumeFromPartAndState(t *testing.T) {
	payload := makeDeterministicPayload(128 * 1024)
	var phase atomic.Int32 // 0 = first run (slow so we cancel mid-way), 1 = resume run
	var resumedBytesServed atomic.Int64

	srv := newRangeServer(t, payload, `"etag-resume"`, func(w http.ResponseWriter, r *http.Request, start, end int64) bool {
		if phase.Load() == 0 {
			w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, end, len(payload)))
			w.Header().Set("Content-Length", strconv.FormatInt(end-start+1, 10))
			w.WriteHeader(http.StatusPartialContent)
			pos := start
			for pos <= end {
				if r.Context().Err() != nil {
					return true
				}
				next := pos + 4096
				if next > end+1 {
					next = end + 1
				}
				_, _ = w.Write(payload[pos:next])
				if fl, ok := w.(http.Flusher); ok {
					fl.Flush()
				}
				pos = next
				time.Sleep(15 * time.Millisecond)
			}
			return true
		}
		resumedBytesServed.Add(end - start + 1)
		return false
	})
	defer srv.Close()

	dest := filepath.Join(t.TempDir(), "resume.bin")
	dl := NewDownloader(nil)

	ctx1, cancel1 := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel1()
	_, err := dl.Download(ctx1, DownloadOptions{
		URL:                srv.URL + "/resume.bin",
		DestPath:           dest,
		Connections:        2,
		MinSplitBytes:      16 * 1024,
		StateFlushInterval: 20 * time.Millisecond,
		OnProgress: func(p Progress) {
			if p.Downloaded >= 16*1024 {
				cancel1()
			}
		},
	})
	if !errors.Is(err, context.DeadlineExceeded) && !errors.Is(err, context.Canceled) {
		t.Fatalf("expected cancellation on first run, got %v", err)
	}
	if _, err := os.Stat(StatePath(dest)); err != nil {
		t.Fatalf("expected .state.json to exist after cancel: %v", err)
	}

	// Second run must resume cleanly from durable state.
	phase.Store(1)
	res, err := dl.Download(context.Background(), DownloadOptions{
		URL:           srv.URL + "/resume.bin",
		DestPath:      dest,
		Connections:   2,
		MinSplitBytes: 16 * 1024,
	})
	if err != nil {
		t.Fatalf("resumed download failed: %v", err)
	}
	if res.ResumedBytes <= 0 {
		t.Fatalf("expected ResumedBytes > 0, got %d", res.ResumedBytes)
	}
	if resumedBytesServed.Load() >= int64(len(payload)) {
		t.Fatalf("expected server to serve strictly fewer bytes on resume: served=%d total=%d", resumedBytesServed.Load(), len(payload))
	}
	got, err := os.ReadFile(dest)
	if err != nil || !bytes.Equal(got, payload) {
		t.Fatalf("resumed file content mismatch")
	}
}

func TestSingleStreamFallbackAndSpeedLimiter(t *testing.T) {
	payload := makeDeterministicPayload(48 * 1024)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// Deliberately do NOT advertise Accept-Ranges and always return 200 OK.
		w.Header().Set("Content-Length", strconv.Itoa(len(payload)))
		w.WriteHeader(http.StatusOK)
		if r.Method != http.MethodHead {
			_, _ = w.Write(payload)
		}
	}))
	defer srv.Close()

	dest := filepath.Join(t.TempDir(), "single.bin")
	dl := NewDownloader(NewLimiter(256 * 1024)) // global 256 KiB/s
	res, err := dl.Download(context.Background(), DownloadOptions{
		URL:         srv.URL + "/single.bin",
		DestPath:    dest,
		TaskLimiter: NewLimiter(128 * 1024), // per-task 128 KiB/s
	})
	if err != nil {
		t.Fatalf("single stream download failed: %v", err)
	}
	if res.SupportsRange {
		t.Fatalf("expected SupportsRange=false for non-range server")
	}
	got, err := os.ReadFile(dest)
	if err != nil || !bytes.Equal(got, payload) {
		t.Fatalf("single stream payload mismatch")
	}
}

func TestChecksumVerifiersAndMegaAESCTRMAC(t *testing.T) {
	dir := t.TempDir()
	// Use > 300 KiB so GCID spans multiple 256 KiB blocks and Mega spans multiple chunks (128 KiB + 256 KiB).
	payload := makeDeterministicPayload(300 * 1024)
	plainPath := filepath.Join(dir, "plain.bin")
	if err := os.WriteFile(plainPath, payload, 0o600); err != nil {
		t.Fatalf("write plain: %v", err)
	}

	// 1. MD5
	md5Sum := md5.Sum(payload)
	if res, err := VerifyFile(plainPath, ChecksumSpec{Algorithm: AlgoMD5, Expected: hex.EncodeToString(md5Sum[:])}); err != nil || !res.Verified {
		t.Fatalf("MD5 verify failed: %v %+v", err, res)
	}

	// 2. SHA256
	shaSum := sha256.Sum256(payload)
	if res, err := VerifyFile(plainPath, ChecksumSpec{Algorithm: AlgoSHA256, Expected: hex.EncodeToString(shaSum[:])}); err != nil || !res.Verified {
		t.Fatalf("SHA256 verify failed: %v %+v", err, res)
	}

	// 3. CRC64-ECMA (both hex and decimal forms)
	ecma := crc64.Checksum(payload, crc64.MakeTable(crc64.ECMA))
	if res, err := VerifyFile(plainPath, ChecksumSpec{Algorithm: AlgoCRC64ECMA, Expected: fmt.Sprintf("%016x", ecma)}); err != nil || !res.Verified {
		t.Fatalf("CRC64-ECMA hex verify failed: %v", err)
	}
	if res, err := VerifyFile(plainPath, ChecksumSpec{Algorithm: AlgoCRC64ECMA, Expected: strconv.FormatUint(ecma, 10)}); err != nil || !res.Verified {
		t.Fatalf("CRC64-ECMA decimal verify failed: %v", err)
	}

	// 4. CRC64-ISO
	iso := crc64.Checksum(payload, crc64.MakeTable(crc64.ISO))
	if res, err := VerifyFile(plainPath, ChecksumSpec{Algorithm: AlgoCRC64ISO, Expected: fmt.Sprintf("%016x", iso)}); err != nil || !res.Verified {
		t.Fatalf("CRC64-ISO verify failed: %v", err)
	}

	// 5. GCID
	gcid, err := ComputeFileDigest(plainPath, AlgoGCID)
	if err != nil || len(gcid) != 40 {
		t.Fatalf("GCID compute failed: %q err=%v", gcid, err)
	}
	if res, err := VerifyFile(plainPath, ChecksumSpec{Algorithm: AlgoGCID, Expected: strings.ToUpper(gcid)}); err != nil || !res.Verified {
		t.Fatalf("GCID verify failed: %v", err)
	}
	if _, err := VerifyFile(plainPath, ChecksumSpec{Algorithm: AlgoGCID, Expected: strings.Repeat("0", 40)}); !errors.Is(err, ErrChecksumMismatch) {
		t.Fatalf("expected ErrChecksumMismatch for wrong GCID, got %v", err)
	}

	// 6. Mega AES-128-CTR + CBC-MAC streaming decrypt & verify
	aesKey := []byte{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}
	nonce := []byte{0xa1, 0xb2, 0xc3, 0xd4, 0xe5, 0xf6, 0x07, 0x18}
	var cipherBuf bytes.Buffer
	metaMAC, err := MegaStreamEncryptor(&cipherBuf, bytes.NewReader(payload), aesKey, nonce)
	if err != nil {
		t.Fatalf("MegaStreamEncryptor failed: %v", err)
	}

	// Pack into standard 32-byte Mega file key: first 16 bytes = aesKey ^ (nonce || metaMAC), last 16 = nonce || metaMAC.
	packed := make([]byte, 32)
	copy(packed[16:24], nonce)
	copy(packed[24:32], metaMAC)
	for i := 0; i < 16; i++ {
		packed[i] = aesKey[i] ^ packed[i+16]
	}
	packedKeyB64 := base64.RawURLEncoding.EncodeToString(packed)

	encPath := filepath.Join(dir, "mega.enc")
	decPath := filepath.Join(dir, "mega.dec")
	if err := os.WriteFile(encPath, cipherBuf.Bytes(), 0o600); err != nil {
		t.Fatalf("write enc: %v", err)
	}

	cRes, err := VerifyFile(encPath, ChecksumSpec{
		Algorithm:         AlgoMegaAESCTMAC,
		MegaKey:           packedKeyB64,
		DecryptOutputPath: decPath,
	})
	if err != nil || !cRes.Verified {
		t.Fatalf("Mega decrypt+verify failed: %v %+v", err, cRes)
	}
	decrypted, err := os.ReadFile(decPath)
	if err != nil || !bytes.Equal(decrypted, payload) {
		t.Fatalf("Mega decrypted bytes do not match original plaintext")
	}

	// Tamper 1 bit of ciphertext -> MUST fail MAC check and NOT create output file!
	tampered := append([]byte(nil), cipherBuf.Bytes()...)
	tampered[150000] ^= 0x01
	tamperedPath := filepath.Join(dir, "mega.tampered.enc")
	badDecPath := filepath.Join(dir, "mega.bad.dec")
	_ = os.WriteFile(tamperedPath, tampered, 0o600)
	if _, err := VerifyFile(tamperedPath, ChecksumSpec{
		Algorithm:         AlgoMegaAESCTMAC,
		MegaKey:           packedKeyB64,
		DecryptOutputPath: badDecPath,
	}); !errors.Is(err, ErrMegaMACMismatch) {
		t.Fatalf("expected ErrMegaMACMismatch on tampered ciphertext, got %v", err)
	}
	if _, err := os.Stat(badDecPath); !os.IsNotExist(err) {
		t.Fatalf("tampered Mega decrypt must not leave output file behind")
	}
}

func TestDownloadStrictChecksumRejectsCorruptFile(t *testing.T) {
	payload := makeDeterministicPayload(32 * 1024)
	srv := newRangeServer(t, payload, `"etag-bad"`, nil)
	defer srv.Close()

	dest := filepath.Join(t.TempDir(), "corrupt.bin")
	dl := NewDownloader(nil)
	_, err := dl.Download(context.Background(), DownloadOptions{
		URL:      srv.URL + "/corrupt.bin",
		DestPath: dest,
		Checksum: &ChecksumSpec{
			Algorithm: AlgoSHA256,
			Expected:  strings.Repeat("f", 64),
		},
	})
	if !errors.Is(err, ErrChecksumMismatch) {
		t.Fatalf("expected ErrChecksumMismatch, got %v", err)
	}
	if _, err := os.Stat(dest); !os.IsNotExist(err) {
		t.Fatalf("final destination must NOT be committed when checksum fails")
	}
}

func TestResumeRestartsCleanlyOnETagChange(t *testing.T) {
	v1 := makeDeterministicPayload(64 * 1024)
	v2 := bytes.Repeat([]byte{0x5a, 0xa5, 0x3c, 0xc3}, 16*1024)
	var currentPayload atomic.Pointer[[]byte]
	var currentETag atomic.Pointer[string]
	currentPayload.Store(&v1)
	e1 := `"etag-1"`
	e2 := `"etag-2"`
	currentETag.Store(&e1)

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		data := *currentPayload.Load()
		w.Header().Set("ETag", *currentETag.Load())
		w.Header().Set("Accept-Ranges", "bytes")
		if r.Method == http.MethodHead {
			w.Header().Set("Content-Length", strconv.Itoa(len(data)))
			w.WriteHeader(http.StatusOK)
			return
		}
		rng := r.Header.Get("Range")
		parts := strings.SplitN(strings.TrimPrefix(rng, "bytes="), "-", 2)
		start, _ := strconv.ParseInt(parts[0], 10, 64)
		end, _ := strconv.ParseInt(parts[1], 10, 64)
		if end >= int64(len(data)) {
			end = int64(len(data) - 1)
		}
		chunk := data[start : end+1]
		w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, end, len(data)))
		w.Header().Set("Content-Length", strconv.Itoa(len(chunk)))
		w.WriteHeader(http.StatusPartialContent)
		_, _ = w.Write(chunk)
	}))
	defer srv.Close()

	dest := filepath.Join(t.TempDir(), "etag.bin")
	// Pre-seed a half-complete .part + .state.json for etag-1.
	_ = os.WriteFile(PartPath(dest), v1, 0o644)
	_ = writeStateAtomic(StatePath(dest), ResumeState{
		Version:       1,
		URL:           srv.URL + "/etag.bin",
		ETag:          e1,
		TotalSize:     int64(len(v1)),
		SupportsRange: true,
		Segments: []SegmentState{
			{ID: 0, Start: 0, End: int64(len(v1)) - 1, Current: 32 * 1024},
		},
	})

	// Server updates resource to v2 with etag-2.
	currentPayload.Store(&v2)
	currentETag.Store(&e2)

	dl := NewDownloader(nil)
	res, err := dl.Download(context.Background(), DownloadOptions{
		URL:           srv.URL + "/etag.bin",
		DestPath:      dest,
		Connections:   2,
		MinSplitBytes: 16 * 1024,
	})
	if err != nil {
		t.Fatalf("Download after ETag change failed: %v", err)
	}
	if res.ResumedBytes != 0 {
		t.Fatalf("expected ResumedBytes==0 after ETag change, got %d", res.ResumedBytes)
	}
	got, err := os.ReadFile(dest)
	if err != nil || !bytes.Equal(got, v2) {
		t.Fatalf("expected full v2 payload after ETag invalidation")
	}
}

