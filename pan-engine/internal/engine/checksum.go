package engine

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/md5"
	"crypto/sha1"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"hash/crc64"
	"io"
	"os"
	"strconv"
	"strings"
)

var (
	// ErrChecksumMismatch indicates post-download integrity verification failed.
	ErrChecksumMismatch = errors.New("engine: checksum mismatch")
	// ErrUnsupportedChecksum indicates an unrecognized checksum algorithm.
	ErrUnsupportedChecksum = errors.New("engine: unsupported checksum algorithm")
	// ErrMegaMACMismatch indicates Mega AES-CTR+CBC-MAC authentication failed.
	ErrMegaMACMismatch = errors.New("engine: mega AES-CTR+MAC authentication failed")
)

const (
	AlgoMD5          = "md5"
	AlgoSHA256       = "sha256"
	AlgoCRC64ECMA    = "crc64-ecma"
	AlgoCRC64ISO     = "crc64-iso"
	AlgoGCID         = "gcid"
	AlgoMegaAESCTMAC = "mega-aes-ctr-mac"
)

// ChecksumSpec configures strict post-download verification.
type ChecksumSpec struct {
	Algorithm string `json:"algorithm"`
	Expected  string `json:"expected,omitempty"`
	// MegaKey is an optional URL-safe Base64 32-byte packed Mega file key
	// (or raw 16-byte AES key when MegaIV + Expected are provided separately).
	MegaKey string `json:"mega_key,omitempty"`
	// MegaIV is an optional 8-byte hex nonce if MegaKey is raw 16-byte AES key.
	MegaIV string `json:"mega_iv,omitempty"`
	// DecryptOutputPath is used for streaming Mega decryption; if empty, file is verified in-place/streamed.
	DecryptOutputPath string `json:"decrypt_output_path,omitempty"`
}

// ChecksumResult reports the computed and verified digest.
type ChecksumResult struct {
	Algorithm string `json:"algorithm"`
	Actual    string `json:"actual"`
	Expected  string `json:"expected"`
	Verified  bool   `json:"verified"`
}

// ComputeFileDigest computes a standard digest (md5, sha256, crc64-ecma, crc64-iso, gcid) for path.
func ComputeFileDigest(path, algorithm string) (string, error) {
	algo := strings.ToLower(strings.TrimSpace(algorithm))
	f, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer f.Close()

	switch algo {
	case AlgoMD5:
		h := md5.New()
		if _, err := io.Copy(h, f); err != nil {
			return "", err
		}
		return hex.EncodeToString(h.Sum(nil)), nil

	case AlgoSHA256:
		h := sha256.New()
		if _, err := io.Copy(h, f); err != nil {
			return "", err
		}
		return hex.EncodeToString(h.Sum(nil)), nil

	case AlgoCRC64ECMA:
		h := crc64.New(crc64.MakeTable(crc64.ECMA))
		if _, err := io.Copy(h, f); err != nil {
			return "", err
		}
		return fmt.Sprintf("%016x", h.Sum64()), nil

	case AlgoCRC64ISO:
		h := crc64.New(crc64.MakeTable(crc64.ISO))
		if _, err := io.Copy(h, f); err != nil {
			return "", err
		}
		return fmt.Sprintf("%016x", h.Sum64()), nil

	case AlgoGCID:
		info, err := f.Stat()
		if err != nil {
			return "", err
		}
		return computeGCID(f, info.Size())

	default:
		return "", fmt.Errorf("%w: %q", ErrUnsupportedChecksum, algorithm)
	}
}

// computeGCID implements the public GCID (block SHA-1 tree) checksum algorithm:
// choose blockSize = 0x40000 (256 KiB), doubling while fileSize/blockSize > 0x200
// up to 0x200000 (2 MiB), compute SHA-1 of each block, and return SHA-1 of the
// concatenated raw 20-byte block digests.
func computeGCID(r io.Reader, fileSize int64) (string, error) {
	blockSize := int64(0x40000)
	for blockSize < 0x200000 && fileSize/blockSize > 0x200 {
		blockSize <<= 1
	}

	outer := sha1.New()
	buf := make([]byte, blockSize)
	for {
		n, err := io.ReadFull(r, buf)
		if n > 0 {
			blockSum := sha1.Sum(buf[:n])
			outer.Write(blockSum[:])
		}
		if err == io.EOF || err == io.ErrUnexpectedEOF {
			break
		}
		if err != nil {
			return "", err
		}
	}
	return hex.EncodeToString(outer.Sum(nil)), nil
}

// VerifyFile strictly verifies the file at path against spec.
func VerifyFile(path string, spec ChecksumSpec) (ChecksumResult, error) {
	algo := strings.ToLower(strings.TrimSpace(spec.Algorithm))
	if algo == "" {
		return ChecksumResult{}, nil
	}

	if algo == AlgoMegaAESCTMAC {
		key, iv, expectedMAC, err := resolveMegaParams(spec)
		if err != nil {
			return ChecksumResult{}, err
		}
		outPath := spec.DecryptOutputPath
		actualMAC, err := DecryptAndVerifyMegaFile(path, outPath, key, iv, expectedMAC)
		if err != nil {
			return ChecksumResult{
				Algorithm: algo,
				Actual:    hex.EncodeToString(actualMAC),
				Expected:  hex.EncodeToString(expectedMAC),
				Verified:  false,
			}, err
		}
		return ChecksumResult{
			Algorithm: algo,
			Actual:    hex.EncodeToString(actualMAC),
			Expected:  hex.EncodeToString(expectedMAC),
			Verified:  true,
		}, nil
	}

	actual, err := ComputeFileDigest(path, algo)
	if err != nil {
		return ChecksumResult{}, err
	}
	expected := normalizeExpectedDigest(algo, spec.Expected)
	if expected == "" {
		return ChecksumResult{Algorithm: algo, Actual: actual, Verified: false},
			fmt.Errorf("%w: expected digest is empty for %s", ErrChecksumMismatch, algo)
	}
	if !strings.EqualFold(actual, expected) {
		return ChecksumResult{
			Algorithm: algo,
			Actual:    actual,
			Expected:  expected,
			Verified:  false,
		}, fmt.Errorf("%w (%s): got %s, want %s", ErrChecksumMismatch, algo, actual, expected)
	}
	return ChecksumResult{
		Algorithm: algo,
		Actual:    actual,
		Expected:  expected,
		Verified:  true,
	}, nil
}

func normalizeExpectedDigest(algo, expected string) string {
	s := strings.TrimSpace(expected)
	if s == "" {
		return ""
	}
	// Accept either 16-char hex OR unsigned base-10 uint64 for CRC64 (Alibaba/123Pan APIs often return decimal).
	if algo == AlgoCRC64ECMA || algo == AlgoCRC64ISO {
		if len(s) != 16 {
			if u, err := strconv.ParseUint(s, 10, 64); err == nil {
				return fmt.Sprintf("%016x", u)
			}
		}
	}
	return strings.ToLower(s)
}

// UnpackMegaKey unpacks a 32-byte Mega file key (URL-safe Base64 or 64-char hex)
// into its 16-byte AES-128 key, 8-byte CTR nonce (IV), and 8-byte expected meta-MAC.
func UnpackMegaKey(encoded string) (aesKey, nonce, metaMAC []byte, err error) {
	s := strings.TrimSpace(encoded)
	var raw []byte
	if len(s) == 64 {
		if dec, herr := hex.DecodeString(s); herr == nil && len(dec) == 32 {
			raw = dec
		}
	}
	if raw == nil {
		dec, berr := base64.RawURLEncoding.DecodeString(strings.TrimRight(s, "="))
		if berr != nil {
			dec, berr = base64.URLEncoding.DecodeString(s)
			if berr != nil {
				return nil, nil, nil, fmt.Errorf("engine: decode mega key: %w", berr)
			}
		}
		raw = dec
	}
	if len(raw) != 32 {
		return nil, nil, nil, fmt.Errorf("engine: mega packed key must be 32 bytes, got %d", len(raw))
	}
	aesKey = make([]byte, 16)
	for i := 0; i < 16; i++ {
		aesKey[i] = raw[i] ^ raw[i+16]
	}
	nonce = make([]byte, 8)
	copy(nonce, raw[16:24])
	metaMAC = make([]byte, 8)
	copy(metaMAC, raw[24:32])
	return aesKey, nonce, metaMAC, nil
}

func resolveMegaParams(spec ChecksumSpec) (aesKey, nonce, expectedMAC []byte, err error) {
	if spec.MegaKey != "" && spec.MegaIV == "" {
		return UnpackMegaKey(spec.MegaKey)
	}
	aesKey, err = hex.DecodeString(strings.TrimSpace(spec.MegaKey))
	if err != nil || len(aesKey) != 16 {
		return nil, nil, nil, fmt.Errorf("engine: invalid 16-byte hex mega AES key")
	}
	nonce, err = hex.DecodeString(strings.TrimSpace(spec.MegaIV))
	if err != nil || len(nonce) != 8 {
		return nil, nil, nil, fmt.Errorf("engine: invalid 8-byte hex mega nonce")
	}
	expectedMAC, err = hex.DecodeString(strings.TrimSpace(spec.Expected))
	if err != nil || len(expectedMAC) != 8 {
		return nil, nil, nil, fmt.Errorf("engine: invalid 8-byte hex mega expected MAC")
	}
	return aesKey, nonce, expectedMAC, nil
}

// megaChunkSize returns the Mega CBC-MAC chunk size for chunk index i (0-based):
// 128 KiB, 256 KiB, 384 KiB, 512 KiB, 640 KiB, 768 KiB, 896 KiB, then 1 MiB forever.
func megaChunkSize(chunkIndex int) int64 {
	if chunkIndex < 7 {
		return int64(chunkIndex+1) * 128 * 1024
	}
	return 1024 * 1024
}

// MegaStreamEncryptor encrypts plaintext with AES-128-CTR and computes Mega's
// 8-byte condensed CBC-MAC meta-MAC (useful for testing and symmetric verification).
func MegaStreamEncryptor(dst io.Writer, src io.Reader, aesKey, nonce []byte) ([]byte, error) {
	if len(aesKey) != 16 || len(nonce) != 8 {
		return nil, fmt.Errorf("engine: mega requires 16-byte key and 8-byte nonce")
	}
	block, err := aes.NewCipher(aesKey)
	if err != nil {
		return nil, err
	}
	var ctrIV [16]byte
	copy(ctrIV[:8], nonce)
	stream := cipher.NewCTR(block, ctrIV[:])

	macState := newMegaMACAccumulator(block, nonce)
	buf := make([]byte, 64*1024)
	encBuf := make([]byte, 64*1024)

	for {
		n, rerr := src.Read(buf)
		if n > 0 {
			macState.WritePlaintext(buf[:n])
			stream.XORKeyStream(encBuf[:n], buf[:n])
			if _, werr := dst.Write(encBuf[:n]); werr != nil {
				return nil, werr
			}
		}
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			return nil, rerr
		}
	}
	return macState.Finalize(), nil
}

// DecryptAndVerifyMegaStream streams AES-128-CTR decryption of src to dst (dst may be io.Discard)
// while computing Mega's chunked CBC-MAC over the decrypted plaintext and checking expectedMAC.
func DecryptAndVerifyMegaStream(dst io.Writer, src io.Reader, aesKey, nonce, expectedMAC []byte) ([]byte, error) {
	if len(aesKey) != 16 || len(nonce) != 8 {
		return nil, fmt.Errorf("engine: mega requires 16-byte key and 8-byte nonce")
	}
	block, err := aes.NewCipher(aesKey)
	if err != nil {
		return nil, err
	}
	var ctrIV [16]byte
	copy(ctrIV[:8], nonce)
	stream := cipher.NewCTR(block, ctrIV[:])

	macState := newMegaMACAccumulator(block, nonce)
	buf := make([]byte, 64*1024)
	plainBuf := make([]byte, 64*1024)

	for {
		n, rerr := src.Read(buf)
		if n > 0 {
			stream.XORKeyStream(plainBuf[:n], buf[:n])
			macState.WritePlaintext(plainBuf[:n])
			if dst != nil {
				if _, werr := dst.Write(plainBuf[:n]); werr != nil {
					return nil, werr
				}
			}
		}
		if rerr == io.EOF {
			break
		}
		if rerr != nil {
			return nil, rerr
		}
	}
	actualMAC := macState.Finalize()
	if len(expectedMAC) == 8 {
		var diff byte
		for i := 0; i < 8; i++ {
			diff |= actualMAC[i] ^ expectedMAC[i]
		}
		if diff != 0 {
			return actualMAC, fmt.Errorf("%w: got %x, want %x", ErrMegaMACMismatch, actualMAC, expectedMAC)
		}
	}
	return actualMAC, nil
}

// DecryptAndVerifyMegaFile decrypts srcPath into dstPath (if dstPath != "", via atomic
// temp file removed on MAC failure) and verifies the Mega 8-byte meta-MAC.
func DecryptAndVerifyMegaFile(srcPath, dstPath string, aesKey, nonce, expectedMAC []byte) ([]byte, error) {
	in, err := os.Open(srcPath)
	if err != nil {
		return nil, err
	}
	defer in.Close()

	if dstPath == "" {
		return DecryptAndVerifyMegaStream(io.Discard, in, aesKey, nonce, expectedMAC)
	}

	tmpPath := dstPath + ".mega.tmp"
	out, err := os.OpenFile(tmpPath, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return nil, err
	}
	actualMAC, err := DecryptAndVerifyMegaStream(out, in, aesKey, nonce, expectedMAC)
	if err != nil {
		_ = out.Close()
		_ = os.Remove(tmpPath)
		return actualMAC, err
	}
	if err := out.Sync(); err != nil {
		_ = out.Close()
		_ = os.Remove(tmpPath)
		return actualMAC, err
	}
	if err := out.Close(); err != nil {
		_ = os.Remove(tmpPath)
		return actualMAC, err
	}
	if err := os.Rename(tmpPath, dstPath); err != nil {
		_ = os.Remove(tmpPath)
		return actualMAC, err
	}
	return actualMAC, nil
}

type megaMACAccumulator struct {
	block       cipher.Block
	chunkInitIV [16]byte
	metaMAC     [16]byte
	chunkMAC    [16]byte
	chunkIndex  int
	chunkPos    int64
	chunkLimit  int64
	pending     [16]byte
	pendingLen  int
	hasBytes    bool
}

func newMegaMACAccumulator(block cipher.Block, nonce []byte) *megaMACAccumulator {
	m := &megaMACAccumulator{
		block:      block,
		chunkLimit: megaChunkSize(0),
	}
	copy(m.chunkInitIV[:8], nonce)
	copy(m.chunkInitIV[8:16], nonce)
	m.chunkMAC = m.chunkInitIV
	return m
}

func (m *megaMACAccumulator) WritePlaintext(p []byte) {
	for len(p) > 0 {
		m.hasBytes = true
		remChunk := m.chunkLimit - m.chunkPos
		take := int64(len(p))
		if take > remChunk {
			take = remChunk
		}
		m.feedChunk(p[:take])
		p = p[take:]
		m.chunkPos += take
		if m.chunkPos == m.chunkLimit {
			m.finishChunk()
		}
	}
}

func (m *megaMACAccumulator) feedChunk(data []byte) {
	for len(data) > 0 {
		need := 16 - m.pendingLen
		if len(data) < need {
			copy(m.pending[m.pendingLen:], data)
			m.pendingLen += len(data)
			return
		}
		copy(m.pending[m.pendingLen:], data[:need])
		data = data[need:]
		m.pendingLen = 0
		for i := 0; i < 16; i++ {
			m.chunkMAC[i] ^= m.pending[i]
		}
		m.block.Encrypt(m.chunkMAC[:], m.chunkMAC[:])
	}
}

func (m *megaMACAccumulator) finishChunk() {
	if m.pendingLen > 0 {
		for i := m.pendingLen; i < 16; i++ {
			m.pending[i] = 0
		}
		for i := 0; i < 16; i++ {
			m.chunkMAC[i] ^= m.pending[i]
		}
		m.block.Encrypt(m.chunkMAC[:], m.chunkMAC[:])
		m.pendingLen = 0
	}
	for i := 0; i < 16; i++ {
		m.metaMAC[i] ^= m.chunkMAC[i]
	}
	m.block.Encrypt(m.metaMAC[:], m.metaMAC[:])

	m.chunkIndex++
	m.chunkPos = 0
	m.chunkLimit = megaChunkSize(m.chunkIndex)
	m.chunkMAC = m.chunkInitIV
}

func (m *megaMACAccumulator) Finalize() []byte {
	if m.chunkPos > 0 || !m.hasBytes {
		m.finishChunk()
	}
	out := make([]byte, 8)
	m0 := binary.BigEndian.Uint32(m.metaMAC[0:4])
	m1 := binary.BigEndian.Uint32(m.metaMAC[4:8])
	m2 := binary.BigEndian.Uint32(m.metaMAC[8:12])
	m3 := binary.BigEndian.Uint32(m.metaMAC[12:16])
	binary.BigEndian.PutUint32(out[0:4], m0^m1)
	binary.BigEndian.PutUint32(out[4:8], m2^m3)
	return out
}
