package torrent

import (
	"bytes"
	"context"
	"crypto/sha1"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func buildTestTorrentBytes(t *testing.T, private bool, pieceLen int64, files []struct {
	path []string
	data []byte
}, trackers []string) ([]byte, []byte) {
	t.Helper()
	var stream bytes.Buffer
	var fileDicts []any
	for _, f := range files {
		stream.Write(f.data)
		pAny := make([]any, len(f.path))
		for i, seg := range f.path {
			pAny[i] = seg
		}
		fileDicts = append(fileDicts, map[string]any{
			"length": int64(len(f.data)),
			"path":   pAny,
		})
	}
	full := stream.Bytes()
	var pieces bytes.Buffer
	for off := int64(0); off < int64(len(full)); off += pieceLen {
		end := off + pieceLen
		if end > int64(len(full)) {
			end = int64(len(full))
		}
		sum := sha1.Sum(full[off:end])
		pieces.Write(sum[:])
	}
	info := map[string]any{
		"name":         "TestBundle",
		"piece length": pieceLen,
		"pieces":       pieces.String(),
		"files":        fileDicts,
	}
	if private {
		info["private"] = int64(1)
	}
	root := map[string]any{
		"info": info,
	}
	if len(trackers) > 0 {
		root["announce"] = trackers[0]
		var tiers []any
		for _, tr := range trackers {
			tiers = append(tiers, []any{tr})
		}
		root["announce-list"] = tiers
	}
	raw, err := EncodeBencode(root)
	if err != nil {
		t.Fatalf("EncodeBencode failed: %v", err)
	}
	return raw, full
}

func startMockSeedPeer(t *testing.T, meta *MetaInfo, fullData []byte, corruptPiece int) (PeerAddr, *atomic.Bool, *atomic.Bool, func()) {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("listen peer: %v", err)
	}
	var receivedUpload atomic.Bool
	var disconnected atomic.Bool

	go func() {
		for {
			conn, err := ln.Accept()
			if err != nil {
				return
			}
			go func(c net.Conn) {
				defer func() {
					_ = c.Close()
					disconnected.Store(true)
				}()
				// Read client handshake.
				hs := make([]byte, 68)
				if _, err := io.ReadFull(c, hs); err != nil {
					return
				}
				var peerID [20]byte
				copy(peerID[:], "-SEED01-012345678901")
				_, _ = c.Write(buildHandshake(meta.RawInfoHash, peerID))
				// Send UNCHOKE and also send a bait REQUEST to prove client enforces NoUpload!
				_ = writePeerMsg(c, msgUnchoke, nil)
				var bait [12]byte
				binary.BigEndian.PutUint32(bait[0:4], 0)
				binary.BigEndian.PutUint32(bait[4:8], 0)
				binary.BigEndian.PutUint32(bait[8:12], 16)
				_ = writePeerMsg(c, msgRequest, bait[:])

				for {
					msgID, payload, err := readPeerMsg(c)
					if err != nil {
						return
					}
					if msgID == msgUnchoke || msgID == msgPiece {
						receivedUpload.Store(true)
					}
					if msgID == msgRequest && len(payload) == 12 {
						idx := int(binary.BigEndian.Uint32(payload[0:4]))
						begin := int64(binary.BigEndian.Uint32(payload[4:8]))
						length := int64(binary.BigEndian.Uint32(payload[8:12]))
						absOff := int64(idx)*meta.PieceLength + begin
						block := append([]byte(nil), fullData[absOff:absOff+length]...)
						if idx == corruptPiece && len(block) > 0 {
							block[0] ^= 0xff
						}
						resp := make([]byte, 8+len(block))
						binary.BigEndian.PutUint32(resp[0:4], uint32(idx))
						binary.BigEndian.PutUint32(resp[4:8], uint32(begin))
						copy(resp[8:], block)
						if err := writePeerMsg(c, msgPiece, resp); err != nil {
							return
						}
					}
				}
			}(conn)
		}
	}()

	tcpAddr := ln.Addr().(*net.TCPAddr)
	return PeerAddr{IP: "127.0.0.1", Port: uint16(tcpAddr.Port)}, &receivedUpload, &disconnected, func() { _ = ln.Close() }
}

func TestBencodeRoundTripAndPrivateTorrentIsolation(t *testing.T) {
	files := []struct {
		path []string
		data []byte
	}{
		{path: []string{"docs", "readme.txt"}, data: bytes.Repeat([]byte("A"), 20000)},
		{path: []string{"media", "clip.mp4"}, data: bytes.Repeat([]byte("B"), 40000)},
		{path: []string{"media", "cover.jpg"}, data: bytes.Repeat([]byte("C"), 12000)},
	}
	privateTracker := "https://private-pt.example.org/announce?passkey=secret123"
	raw, _ := buildTestTorrentBytes(t, true, 16384, files, []string{privateTracker})

	meta, err := ParseTorrentBytes(raw)
	if err != nil {
		t.Fatalf("ParseTorrentBytes failed: %v", err)
	}
	if !meta.Private {
		t.Fatalf("expected meta.Private == true")
	}
	if len(meta.Files) != 3 || meta.Tree == nil {
		t.Fatalf("unexpected files/tree: len=%d tree=%v", len(meta.Files), meta.Tree)
	}

	// Even when caller requests HTTP public tracker supplement, private torrent MUST stay isolated!
	policy := BuildSessionPolicy(meta, PolicyOptions{
		EnableHTTPTrackerSupplement: true,
		UDPBlocked:                  true,
		SupplementTrackers:          []string{"https://public.example.com/announce"},
	})
	if policy.AllowDHT || policy.AllowPEX || policy.AllowLSD || policy.AllowPublicTrackerSupplement {
		t.Fatalf("private torrent isolation breached: %+v", policy)
	}
	if len(policy.Trackers) != 1 || policy.Trackers[0] != privateTracker {
		t.Fatalf("private torrent trackers polluted: %+v", policy.Trackers)
	}
	if err := ValidatePolicy(meta, policy); err != nil {
		t.Fatalf("ValidatePolicy failed for valid private policy: %v", err)
	}

	// Manually tampering policy to inject a public tracker MUST fail ValidatePolicy!
	badPolicy := policy
	badPolicy.Trackers = append(badPolicy.Trackers, "https://public.example.com/announce")
	if err := ValidatePolicy(meta, badPolicy); !errors.Is(err, ErrPrivateTorrentIsolationViolation) {
		t.Fatalf("expected ErrPrivateTorrentIsolationViolation, got %v", err)
	}
}

func TestPublicMagnetHTTPTrackerSupplementWhenUDPBlocked(t *testing.T) {
	magnet := "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=LinuxISO&tr=udp%3A%2F%2Fudp.example.org%3A6969%2Fannounce"
	thunder := "thunder://" + base64.StdEncoding.EncodeToString([]byte("AA"+magnet+"ZZ"))

	meta, err := ParseTarget(thunder)
	if err != nil {
		t.Fatalf("ParseTarget thunder-magnet failed: %v", err)
	}
	if meta.Private || meta.DecodedFrom != "thunder" || meta.InfoHash != "0123456789abcdef0123456789abcdef01234567" {
		t.Fatalf("unexpected magnet meta: %+v", meta)
	}

	policy := BuildSessionPolicy(meta, PolicyOptions{
		EnableHTTPTrackerSupplement: true,
		UDPBlocked:                  true,
	})
	if policy.AllowDHT {
		t.Fatalf("expected DHT disabled when UDPBlocked=true")
	}
	if !policy.AllowPublicTrackerSupplement || len(policy.SupplementedTrackers) == 0 {
		t.Fatalf("expected HTTP public tracker supplement for non-private magnet")
	}
	for _, tr := range policy.Trackers {
		if bytes.HasPrefix([]byte(tr), []byte("udp://")) {
			t.Fatalf("UDP tracker should be filtered when UDPBlocked=true: %q", tr)
		}
	}
}

func TestSelectiveFileDownloadHashVerifyAndNoSeeding(t *testing.T) {
	file0 := bytes.Repeat([]byte("0"), 20000)
	file1 := bytes.Repeat([]byte("1"), 36000)
	file2 := bytes.Repeat([]byte("2"), 10000)

	files := []struct {
		path []string
		data []byte
	}{
		{path: []string{"skip.bin"}, data: file0},
		{path: []string{"wanted", "video.mp4"}, data: file1},
		{path: []string{"skip2.txt"}, data: file2},
	}
	raw, fullData := buildTestTorrentBytes(t, false, 16384, files, nil)
	meta, err := ParseTorrentBytes(raw)
	if err != nil {
		t.Fatalf("ParseTorrentBytes failed: %v", err)
	}

	// Start a bad peer (corrupts piece 1) AND a good peer.
	badPeer, _, _, stopBad := startMockSeedPeer(t, meta, fullData, 1)
	defer stopBad()
	goodPeer, receivedUpload, disconnected, stopGood := startMockSeedPeer(t, meta, fullData, -1)
	defer stopGood()

	// Mock BEP-3 HTTP tracker returning compact 6-byte peer list [badPeer, goodPeer].
	var stoppedEventSeen atomic.Bool
	trackerSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("uploaded") != "0" {
			t.Errorf("expected uploaded=0 in tracker announce, got %q", r.URL.Query().Get("uploaded"))
		}
		if r.URL.Query().Get("event") == "stopped" {
			stoppedEventSeen.Store(true)
		}
		compact := make([]byte, 0, 12)
		for _, p := range []PeerAddr{badPeer, goodPeer} {
			ip := net.ParseIP(p.IP).To4()
			compact = append(compact, ip...)
			var pb [2]byte
			binary.BigEndian.PutUint16(pb[:], p.Port)
			compact = append(compact, pb[:]...)
		}
		resp, _ := EncodeBencode(map[string]any{
			"interval": int64(60),
			"peers":    string(compact),
		})
		_, _ = w.Write(resp)
	}))
	defer trackerSrv.Close()
	meta.Trackers = []string{trackerSrv.URL + "/announce"}

	destDir := t.TempDir()
	// Select ONLY file index 1 ("TestBundle/wanted/video.mp4")!
	report, err := Download(context.Background(), meta, DownloadOptions{
		DestDir:       destDir,
		SelectedFiles: []int{1},
	})
	if err != nil {
		t.Fatalf("Download failed: %v", err)
	}
	if report.Uploaded != 0 || receivedUpload.Load() {
		t.Fatalf("NoUpload invariant violated! report.Uploaded=%d peerSawUpload=%v", report.Uploaded, receivedUpload.Load())
	}
	if !report.DroppedPeers || !stoppedEventSeen.Load() {
		t.Fatalf("DropOnCompletion invariant violated: dropped=%v stoppedEvent=%v", report.DroppedPeers, stoppedEventSeen.Load())
	}
	_ = disconnected

	// Verify ONLY file 1 was created and its bytes are exact!
	wantedPath := filepath.Join(destDir, "TestBundle", "wanted", "video.mp4")
	got, err := os.ReadFile(wantedPath)
	if err != nil || !bytes.Equal(got, file1) {
		t.Fatalf("selected file content mismatch: err=%v len=%d", err, len(got))
	}
	unwanted0 := filepath.Join(destDir, "TestBundle", "skip.bin")
	if _, err := os.Stat(unwanted0); !os.IsNotExist(err) {
		t.Fatalf("unselected file %s must NOT be created", unwanted0)
	}
	unwanted2 := filepath.Join(destDir, "TestBundle", "skip2.txt")
	if _, err := os.Stat(unwanted2); !os.IsNotExist(err) {
		t.Fatalf("unselected file %s must NOT be created", unwanted2)
	}
}

func TestTorrentPathTraversalAndPieceHashRejection(t *testing.T) {
	// Path traversal in torrent file entry must be rejected at parse time!
	badRoot := map[string]any{
		"info": map[string]any{
			"name":         "SafeRoot",
			"piece length": int64(16384),
			"pieces":       string(make([]byte, 20)),
			"files": []any{
				map[string]any{
					"length": int64(10),
					"path":   []any{"..", "escape.txt"},
				},
			},
		},
	}
	raw, err := EncodeBencode(badRoot)
	if err != nil {
		t.Fatalf("EncodeBencode: %v", err)
	}
	if _, err := ParseTorrentBytes(raw); !errors.Is(err, ErrInvalidTorrent) {
		t.Fatalf("expected ErrInvalidTorrent for path traversal, got %v", err)
	}

	// VerifyPiece must reject tampered piece bytes.
	files := []struct {
		path []string
		data []byte
	}{
		{path: []string{"file.bin"}, data: bytes.Repeat([]byte("Z"), 1024)},
	}
	goodRaw, full := buildTestTorrentBytes(t, false, 16384, files, nil)
	meta, err := ParseTorrentBytes(goodRaw)
	if err != nil {
		t.Fatalf("ParseTorrentBytes: %v", err)
	}
	if err := VerifyPiece(meta, 0, full); err != nil {
		t.Fatalf("valid piece failed verification: %v", err)
	}
	bad := append([]byte(nil), full...)
	bad[10] ^= 0x01
	if err := VerifyPiece(meta, 0, bad); !errors.Is(err, ErrPieceHashMismatch) {
		t.Fatalf("expected ErrPieceHashMismatch, got %v", err)
	}
}

