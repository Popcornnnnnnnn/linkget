package torrent

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"linkget-pan/internal/engine"
)

const (
	btProtocolString = "BitTorrent protocol"
	btBlockSize      = 16 * 1024

	msgChoke         byte = 0
	msgUnchoke       byte = 1
	msgInterested    byte = 2
	msgNotInterested byte = 3
	msgHave          byte = 4
	msgBitfield      byte = 5
	msgRequest       byte = 6
	msgPiece         byte = 7
	msgCancel        byte = 8
)

// PeerAddr identifies a BitTorrent TCP peer endpoint.
type PeerAddr struct {
	IP   string `json:"ip"`
	Port uint16 `json:"port"`
}

func (p PeerAddr) String() string {
	return net.JoinHostPort(p.IP, strconv.Itoa(int(p.Port)))
}

// TrackerResponse holds peers returned by a BEP-3 HTTP tracker announce.
type TrackerResponse struct {
	Interval int64      `json:"interval"`
	Peers    []PeerAddr `json:"peers"`
}

// DownloadOptions configures a clean-room BitTorrent download session.
type DownloadOptions struct {
	DestDir       string
	SelectedFiles []int
	PolicyOptions PolicyOptions
	Peers         []PeerAddr // optional explicit peers (skips or supplements tracker discovery)
	HTTPClient    *http.Client
	Limiter       *engine.CompositeLimiter
	DialTimeout   time.Duration
	OnProgress    func(engine.Progress)
}

// DownloadReport summarizes a completed no-seeding torrent download.
type DownloadReport struct {
	Policy         SessionPolicy `json:"policy"`
	WrittenFiles   []string      `json:"written_files"`
	VerifiedPieces int           `json:"verified_pieces"`
	Downloaded     int64         `json:"downloaded"`
	Uploaded       int64         `json:"uploaded"` // MUST always be 0 (NoUpload)
	DroppedPeers   bool          `json:"dropped_peers"`
}

// GeneratePeerID creates a clean-room 20-byte BEP-20 peer ID (-LG0100-...).
func GeneratePeerID() [20]byte {
	var id [20]byte
	copy(id[:8], "-LG0100-")
	_, _ = rand.Read(id[8:])
	return id
}

// AnnounceHTTP performs a BEP-3 HTTP/HTTPS tracker announce (always with uploaded=0).
func AnnounceHTTP(ctx context.Context, client *http.Client, trackerURL string, infoHash, peerID [20]byte, left int64, event string) (*TrackerResponse, error) {
	u, err := url.Parse(trackerURL)
	if err != nil {
		return nil, err
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return nil, fmt.Errorf("torrent: unsupported tracker scheme %q for HTTP announce", u.Scheme)
	}
	if client == nil {
		client = &http.Client{Timeout: 10 * time.Second}
	}

	// Raw-escape 20-byte binary info_hash and peer_id per BEP-3.
	rawQuery := fmt.Sprintf(
		"info_hash=%s&peer_id=%s&port=6881&uploaded=0&downloaded=0&left=%d&compact=1",
		escapeBinary(infoHash[:]),
		escapeBinary(peerID[:]),
		left,
	)
	if event != "" {
		rawQuery += "&event=" + url.QueryEscape(event)
	}
	if u.RawQuery != "" {
		u.RawQuery = u.RawQuery + "&" + rawQuery
	} else {
		u.RawQuery = rawQuery
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u.String(), nil)
	if err != nil {
		return nil, err
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("torrent: tracker HTTP %d", resp.StatusCode)
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, 4*1024*1024))
	if err != nil {
		return nil, err
	}
	decoded, err := DecodeBencode(body)
	if err != nil {
		return nil, err
	}
	dict, ok := decoded.(map[string]any)
	if !ok {
		return nil, errors.New("torrent: tracker response is not a bencode dict")
	}
	if fail, ok := dict["failure reason"].(string); ok && fail != "" {
		return nil, fmt.Errorf("torrent: tracker failure: %s", fail)
	}

	tr := &TrackerResponse{}
	if iv, ok := dict["interval"].(int64); ok {
		tr.Interval = iv
	}

	switch p := dict["peers"].(type) {
	case string:
		// Compact 6-byte IPv4 peer list (BEP-23).
		raw := []byte(p)
		for i := 0; i+6 <= len(raw); i += 6 {
			ip := net.IPv4(raw[i], raw[i+1], raw[i+2], raw[i+3]).String()
			port := binary.BigEndian.Uint16(raw[i+4 : i+6])
			if port > 0 {
				tr.Peers = append(tr.Peers, PeerAddr{IP: ip, Port: port})
			}
		}
	case []any:
		for _, item := range p {
			pd, ok := item.(map[string]any)
			if !ok {
				continue
			}
			ip, _ := pd["ip"].(string)
			port, _ := pd["port"].(int64)
			if ip != "" && port > 0 && port <= 65535 {
				tr.Peers = append(tr.Peers, PeerAddr{IP: ip, Port: uint16(port)})
			}
		}
	}
	return tr, nil
}

// Download executes a selective-file, hash-verified, strictly no-seeding BitTorrent
// download via HTTP trackers and BEP-3 TCP peer wire protocol.
func Download(ctx context.Context, meta *MetaInfo, opts DownloadOptions) (*DownloadReport, error) {
	if meta == nil || len(meta.PieceHashes) == 0 {
		return nil, fmt.Errorf("%w: metainfo with piece hashes is required", ErrInvalidTorrent)
	}
	if strings.TrimSpace(opts.DestDir) == "" {
		return nil, errors.New("torrent: DestDir is required")
	}

	policy := BuildSessionPolicy(meta, opts.PolicyOptions)
	if err := ValidatePolicy(meta, policy); err != nil {
		return nil, err
	}

	plan, err := SelectFiles(meta, opts.SelectedFiles)
	if err != nil {
		return nil, err
	}

	peerID := GeneratePeerID()
	peers := append([]PeerAddr(nil), opts.Peers...)

	// Query HTTP/HTTPS trackers allowed by policy (never external trackers on private torrents!).
	for _, trURL := range policy.Trackers {
		if strings.HasPrefix(strings.ToLower(trURL), "http://") || strings.HasPrefix(strings.ToLower(trURL), "https://") {
			if trResp, err := AnnounceHTTP(ctx, opts.HTTPClient, trURL, meta.RawInfoHash, peerID, plan.SelectedBytes, "started"); err == nil {
				peers = append(peers, trResp.Peers...)
			}
		}
	}
	peers = dedupePeers(peers)
	if len(peers) == 0 {
		return nil, errors.New("torrent: no peers available")
	}

	dialTimeout := opts.DialTimeout
	if dialTimeout <= 0 {
		dialTimeout = 5 * time.Second
	}

	// Open/pre-create selected destination files only (unselected files are NEVER created!).
	fileHandles := make(map[int]*os.File, len(plan.SelectedFiles))
	writtenPaths := make([]string, 0, len(plan.SelectedFiles))
	closeAll := func() {
		for _, f := range fileHandles {
			_ = f.Close()
		}
	}
	defer closeAll()

	for _, fe := range plan.SelectedFiles {
		fullPath := filepath.Join(opts.DestDir, filepath.FromSlash(fe.Path))
		if err := os.MkdirAll(filepath.Dir(fullPath), 0o755); err != nil {
			return nil, err
		}
		f, err := os.OpenFile(fullPath, os.O_CREATE|os.O_RDWR|os.O_TRUNC, 0o644)
		if err != nil {
			return nil, err
		}
		if fe.Length > 0 {
			if err := f.Truncate(fe.Length); err != nil {
				_ = f.Close()
				return nil, err
			}
		}
		fileHandles[fe.Index] = f
		writtenPaths = append(writtenPaths, fullPath)
	}

	// Download and verify every required piece; try peers in order, rejecting any corrupt peer.
	remaining := append([]int(nil), plan.RequiredPieces...)
	verifiedPieces := 0
	var totalDownloaded int64

	for _, peer := range peers {
		if len(remaining) == 0 {
			break
		}
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		stillNeeded, dlBytes, err := fetchPiecesFromPeer(
			ctx, peer, meta, peerID, remaining, plan.SelectedFiles, fileHandles,
			dialTimeout, opts.Limiter, func(delta int64) {
				totalDownloaded += delta
				if opts.OnProgress != nil {
					pct := 0.0
					if plan.SelectedBytes > 0 {
						pct = float64(totalDownloaded) * 100.0 / float64(plan.SelectedBytes)
						if pct > 100 {
							pct = 100
						}
					}
					opts.OnProgress(engine.Progress{
						Downloaded:    totalDownloaded,
						Total:         plan.SelectedBytes,
						ActiveWorkers: 1,
						Percent:       pct,
						Phase:         "downloading",
					})
				}
			},
		)
		verifiedPieces += len(remaining) - len(stillNeeded)
		remaining = stillNeeded
		if err != nil && len(remaining) == 0 {
			// Completed cleanly before peer closed.
			_ = dlBytes
		}
	}

	if len(remaining) > 0 {
		return nil, fmt.Errorf("%w: %d required piece(s) could not be verified from peers", ErrPieceHashMismatch, len(remaining))
	}

	for _, f := range fileHandles {
		if err := f.Sync(); err != nil {
			return nil, err
		}
	}

	// Send BEP-3 event=stopped (with uploaded=0) to drop out of swarm immediately (no seeding!).
	for _, trURL := range policy.Trackers {
		if strings.HasPrefix(strings.ToLower(trURL), "http://") || strings.HasPrefix(strings.ToLower(trURL), "https://") {
			_, _ = AnnounceHTTP(ctx, opts.HTTPClient, trURL, meta.RawInfoHash, peerID, 0, "stopped")
		}
	}

	if opts.OnProgress != nil {
		opts.OnProgress(engine.Progress{
			Downloaded: plan.SelectedBytes,
			Total:      plan.SelectedBytes,
			Percent:    100,
			Phase:      "completed",
		})
	}

	return &DownloadReport{
		Policy:         policy,
		WrittenFiles:   writtenPaths,
		VerifiedPieces: verifiedPieces,
		Downloaded:     totalDownloaded,
		Uploaded:       0, // Strict NoUpload invariant
		DroppedPeers:   true,
	}, nil
}

func fetchPiecesFromPeer(
	ctx context.Context,
	peer PeerAddr,
	meta *MetaInfo,
	peerID [20]byte,
	pieces []int,
	selectedFiles []FileEntry,
	fileHandles map[int]*os.File,
	dialTimeout time.Duration,
	limiter *engine.CompositeLimiter,
	onBytes func(int64),
) ([]int, int64, error) {
	dialer := net.Dialer{Timeout: dialTimeout}
	conn, err := dialer.DialContext(ctx, "tcp", peer.String())
	if err != nil {
		return pieces, 0, err
	}
	// Guaranteed DropOnCompletion: close TCP connection immediately when done!
	defer conn.Close()

	// Cancel connection if context is cancelled.
	stopWatch := make(chan struct{})
	go func() {
		select {
		case <-ctx.Done():
			_ = conn.Close()
		case <-stopWatch:
		}
	}()
	defer close(stopWatch)

	// 1. BEP-3 Handshake.
	hs := buildHandshake(meta.RawInfoHash, peerID)
	if _, err := conn.Write(hs); err != nil {
		return pieces, 0, err
	}
	respHS := make([]byte, 68)
	if _, err := io.ReadFull(conn, respHS); err != nil {
		return pieces, 0, err
	}
	if respHS[0] != byte(len(btProtocolString)) || string(respHS[1:20]) != btProtocolString {
		return pieces, 0, errors.New("torrent: invalid peer handshake protocol")
	}
	if !bytes.Equal(respHS[28:48], meta.RawInfoHash[:]) {
		return pieces, 0, errors.New("torrent: peer info_hash mismatch")
	}

	// 2. Send INTERESTED (NEVER send UNCHOKE or PIECE -> strict NoUpload!).
	if err := writePeerMsg(conn, msgInterested, nil); err != nil {
		return pieces, 0, err
	}

	// Wait for UNCHOKE while ignoring/dropping any incoming REQUESTs (NoUpload!).
	choked := true
	for choked {
		msgID, _, err := readPeerMsg(conn)
		if err != nil {
			return pieces, 0, err
		}
		if msgID == msgUnchoke {
			choked = false
		}
	}

	var remaining []int
	var downloaded int64
	for i, pieceIdx := range pieces {
		pieceLen := PieceSize(meta, pieceIdx)
		pieceBuf := make([]byte, pieceLen)
		gotBytes := int64(0)

		for offset := int64(0); offset < pieceLen; offset += btBlockSize {
			reqLen := int64(btBlockSize)
			if offset+reqLen > pieceLen {
				reqLen = pieceLen - offset
			}
			var payload [12]byte
			binary.BigEndian.PutUint32(payload[0:4], uint32(pieceIdx))
			binary.BigEndian.PutUint32(payload[4:8], uint32(offset))
			binary.BigEndian.PutUint32(payload[8:12], uint32(reqLen))
			if err := writePeerMsg(conn, msgRequest, payload[:]); err != nil {
				remaining = append(remaining, pieces[i:]...)
				return remaining, downloaded, err
			}

			// Read until matching PIECE block arrives (ignoring any peer REQUEST/KEEPALIVE/HAVE/BITFIELD).
			for {
				msgID, msgPayload, err := readPeerMsg(conn)
				if err != nil {
					remaining = append(remaining, pieces[i:]...)
					return remaining, downloaded, err
				}
				if msgID == msgChoke {
					remaining = append(remaining, pieces[i:]...)
					return remaining, downloaded, errors.New("torrent: choked by peer")
				}
				if msgID != msgPiece || len(msgPayload) < 8 {
					// Strictly ignore msgRequest (NoUpload!) and other non-piece messages.
					continue
				}
				gotIdx := int(binary.BigEndian.Uint32(msgPayload[0:4]))
				gotBegin := int64(binary.BigEndian.Uint32(msgPayload[4:8]))
				blockData := msgPayload[8:]
				if gotIdx == pieceIdx && gotBegin == offset && int64(len(blockData)) == reqLen {
					if limiter != nil {
						if err := limiter.Wait(ctx, len(blockData)); err != nil {
							remaining = append(remaining, pieces[i:]...)
							return remaining, downloaded, err
						}
					}
					copy(pieceBuf[offset:offset+reqLen], blockData)
					gotBytes += reqLen
					break
				}
			}
		}

		// Strictly verify SHA-1 hash BEFORE writing bytes to selected files!
		if err := VerifyPiece(meta, pieceIdx, pieceBuf); err != nil {
			// Disconnect corrupt peer and return remaining pieces so another peer can fulfill them.
			remaining = append(remaining, pieces[i:]...)
			return remaining, downloaded, err
		}

		written, err := writePieceToSelectedFiles(meta, pieceIdx, pieceBuf, selectedFiles, fileHandles)
		if err != nil {
			remaining = append(remaining, pieces[i:]...)
			return remaining, downloaded, err
		}
		downloaded += written
		if onBytes != nil && written > 0 {
			onBytes(written)
		}
	}

	return remaining, downloaded, nil
}

func writePieceToSelectedFiles(meta *MetaInfo, pieceIdx int, pieceData []byte, selectedFiles []FileEntry, handles map[int]*os.File) (int64, error) {
	pieceStart := int64(pieceIdx) * meta.PieceLength
	pieceEnd := pieceStart + int64(len(pieceData))
	var written int64

	for _, fe := range selectedFiles {
		if fe.Length == 0 {
			continue
		}
		fileStart := fe.Offset
		fileEnd := fe.Offset + fe.Length
		overlapStart := maxInt64(pieceStart, fileStart)
		overlapEnd := minInt64(pieceEnd, fileEnd)
		if overlapStart >= overlapEnd {
			continue
		}
		srcStart := overlapStart - pieceStart
		srcEnd := overlapEnd - pieceStart
		dstOffset := overlapStart - fileStart
		f := handles[fe.Index]
		if _, err := f.WriteAt(pieceData[srcStart:srcEnd], dstOffset); err != nil {
			return written, err
		}
		written += overlapEnd - overlapStart
	}
	return written, nil
}

func buildHandshake(infoHash, peerID [20]byte) []byte {
	buf := make([]byte, 68)
	buf[0] = byte(len(btProtocolString))
	copy(buf[1:20], btProtocolString)
	// Reserved bytes left all-zero (no DHT/extension upload advertisements).
	copy(buf[28:48], infoHash[:])
	copy(buf[48:68], peerID[:])
	return buf
}

func writePeerMsg(w io.Writer, msgID byte, payload []byte) error {
	var header [5]byte
	binary.BigEndian.PutUint32(header[0:4], uint32(1+len(payload)))
	header[4] = msgID
	if _, err := w.Write(header[:]); err != nil {
		return err
	}
	if len(payload) > 0 {
		_, err := w.Write(payload)
		return err
	}
	return nil
}

func readPeerMsg(r io.Reader) (byte, []byte, error) {
	for {
		var lenBuf [4]byte
		if _, err := io.ReadFull(r, lenBuf[:]); err != nil {
			return 0, nil, err
		}
		length := binary.BigEndian.Uint32(lenBuf[:])
		if length == 0 {
			// Keep-alive; continue reading.
			continue
		}
		if length > 2*1024*1024 {
			return 0, nil, fmt.Errorf("torrent: peer message too large (%d bytes)", length)
		}
		msg := make([]byte, length)
		if _, err := io.ReadFull(r, msg); err != nil {
			return 0, nil, err
		}
		return msg[0], msg[1:], nil
	}
}

func escapeBinary(b []byte) string {
	var sb strings.Builder
	for _, c := range b {
		if (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '.' || c == '-' || c == '_' || c == '~' {
			sb.WriteByte(c)
		} else {
			fmt.Fprintf(&sb, "%%%02X", c)
		}
	}
	return sb.String()
}

func dedupePeers(in []PeerAddr) []PeerAddr {
	seen := make(map[string]struct{}, len(in))
	out := make([]PeerAddr, 0, len(in))
	for _, p := range in {
		k := p.String()
		if _, ok := seen[k]; ok {
			continue
		}
		seen[k] = struct{}{}
		out = append(out, p)
	}
	return out
}

func maxInt64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func minInt64(a, b int64) int64 {
	if a < b {
		return a
	}
	return b
}
