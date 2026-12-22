package torrent

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	agenerics "github.com/anacrolix/generics"
	atorrent "github.com/anacrolix/torrent"
	ametainfo "github.com/anacrolix/torrent/metainfo"
	astorage "github.com/anacrolix/torrent/storage"
	atypes "github.com/anacrolix/torrent/types"
	"golang.org/x/time/rate"

	"linkget-pan/internal/engine"
	"linkget-pan/internal/share"
)

const (
	defaultMetadataTimeout = 60 * time.Second
	maxRemoteTorrentBytes  = 16 * 1024 * 1024
)

// LiveDownloadOptions configures a real-world anacrolix/torrent BitTorrent / Magnet session.
type LiveDownloadOptions struct {
	DestDir         string
	SelectedFiles   []int
	PolicyOptions   PolicyOptions
	Peers           []PeerAddr
	SpeedLimit      int64 // bytes/sec; 0 = unlimited
	DisableTrackers bool  // optional override for offline loopback peer tests
	DisableDHT      bool  // optional override for offline loopback peer tests
	MetadataTimeout time.Duration
	HTTPClient      *http.Client
	OnProgress      func(engine.Progress)
}

type peerAddrWrapper struct {
	addr netip.AddrPort
}

func (p peerAddrWrapper) String() string {
	return p.addr.String()
}

func toAnacrolixPeerInfo(p PeerAddr) (atorrent.PeerInfo, bool) {
	ip, err := netip.ParseAddr(strings.TrimSpace(p.IP))
	if err != nil || p.Port == 0 {
		return atorrent.PeerInfo{}, false
	}
	return atorrent.PeerInfo{
		Addr: peerAddrWrapper{addr: netip.AddrPortFrom(ip, p.Port)},
	}, true
}

// BuildAnacrolixClientConfig creates an anacrolix/torrent ClientConfig that strictly
// enforces LinkGet's no-seeding and private-torrent isolation invariants.
func BuildAnacrolixClientConfig(policy SessionPolicy, opts LiveDownloadOptions) *atorrent.ClientConfig {
	cfg := atorrent.NewDefaultClientConfig()
	cfg.Slogger = slog.New(slog.DiscardHandler)
	cfg.Debug = false
	cfg.ListenPort = 0
	cfg.NoDefaultPortForwarding = true

	// STRICT NO-SEEDING INVARIANTS (always enforced regardless of options).
	cfg.NoUpload = true
	cfg.Seed = false
	cfg.DisableAggressiveUpload = true

	if policy.Private {
		// STRICT PRIVATE-TORRENT ISOLATION: never DHT, never PEX.
		cfg.NoDHT = true
		cfg.DisablePEX = true
	} else {
		cfg.NoDHT = !policy.AllowDHT || opts.DisableDHT
		cfg.DisablePEX = !policy.AllowPEX
		if opts.PolicyOptions.UDPBlocked {
			cfg.NoDHT = true
			cfg.DisableUTP = true
		}
	}

	if opts.DisableTrackers {
		cfg.DisableTrackers = true
	}

	if opts.SpeedLimit > 0 {
		burst := int(opts.SpeedLimit)
		if burst < 64*1024 {
			burst = 64 * 1024
		}
		cfg.DownloadRateLimiter = rate.NewLimiter(rate.Limit(opts.SpeedLimit), burst)
	}

	return cfg
}

func openAnacrolixClient(policy SessionPolicy, opts LiveDownloadOptions, storageDir string) (*atorrent.Client, func(), error) {
	cfg := BuildAnacrolixClientConfig(policy, opts)
	var storageCloser astorage.ClientImplCloser
	if storageDir != "" {
		storageCloser = astorage.NewFileOpts(astorage.NewFileClientOpts{
			ClientBaseDir:   storageDir,
			DisableMmap:     true,
			UsePartFiles:    agenerics.Some(false),
			PieceCompletion: astorage.NewMapPieceCompletion(),
		})
		cfg.DefaultStorage = storageCloser
	}

	cl, err := atorrent.NewClient(cfg)
	if err != nil {
		if storageCloser != nil {
			_ = storageCloser.Close()
		}
		return nil, nil, fmt.Errorf("torrent: start anacrolix client: %w", err)
	}

	cleanup := func() {
		_ = cl.Close()
		if storageCloser != nil {
			_ = storageCloser.Close()
		}
	}
	return cl, cleanup, nil
}

// metaInfoFromAnacrolix converts an anacrolix/torrent Info (after GotInfo) into LinkGet's MetaInfo,
// validating every file path against path traversal.
func metaInfoFromAnacrolix(t *atorrent.Torrent, sourceKind, decodedFrom string, trackers, webSeeds []string) (*MetaInfo, error) {
	info := t.Info()
	if info == nil {
		return nil, fmt.Errorf("%w: torrent info not available", ErrInvalidTorrent)
	}
	rootName := info.BestName()
	if strings.TrimSpace(rootName) == "" {
		rootName = t.InfoHash().HexString()
	}
	cleanRoot, err := sanitizeRelPath([]string{rootName})
	if err != nil {
		return nil, fmt.Errorf("%w: unsafe info.name: %v", ErrInvalidTorrent, err)
	}

	isPrivate := info.Private != nil && *info.Private
	pieceLen := info.PieceLength
	numPieces := info.NumPieces()

	var files []FileEntry
	var totalLen int64
	if info.IsDir() {
		var offset int64
		for i, fi := range info.UpvertedFiles() {
			segs := make([]string, 0, len(fi.Path)+1)
			segs = append(segs, cleanRoot)
			segs = append(segs, fi.BestPath()...)
			safePath, perr := sanitizeRelPath(segs)
			if perr != nil {
				return nil, fmt.Errorf("%w: file %d unsafe path: %v", ErrInvalidTorrent, i, perr)
			}
			firstP, lastP := pieceBounds(offset, fi.Length, pieceLen)
			files = append(files, FileEntry{
				Index:      i,
				Path:       safePath,
				Length:     fi.Length,
				Offset:     offset,
				FirstPiece: firstP,
				LastPiece:  lastP,
				Selected:   true,
			})
			offset += fi.Length
		}
		totalLen = offset
	} else {
		length := info.Length
		firstP, lastP := pieceBounds(0, length, pieceLen)
		files = []FileEntry{{
			Index:      0,
			Path:       cleanRoot,
			Length:     length,
			Offset:     0,
			FirstPiece: firstP,
			LastPiece:  lastP,
			Selected:   true,
		}}
		totalLen = length
	}

	var pieceHashes [][20]byte
	if len(info.Pieces) > 0 && len(info.Pieces)%20 == 0 {
		n := len(info.Pieces) / 20
		pieceHashes = make([][20]byte, n)
		for i := 0; i < n; i++ {
			copy(pieceHashes[i][:], info.Pieces[i*20:(i+1)*20])
		}
	}

	ih := t.InfoHash()
	var rawIH [20]byte
	copy(rawIH[:], ih[:])

	return &MetaInfo{
		SourceKind:  sourceKind,
		InfoHash:    ih.HexString(),
		Name:        cleanRoot,
		Private:     isPrivate,
		PieceLength: pieceLen,
		NumPieces:   numPieces,
		TotalLength: totalLen,
		Trackers:    append([]string(nil), trackers...),
		WebSeeds:    append([]string(nil), webSeeds...),
		Files:       files,
		Tree:        BuildFileTree(files),
		DecodedFrom: decodedFrom,
		PieceHashes: pieceHashes,
		RawInfoHash: rawIH,
	}, nil
}

// checkTorrentRedirect lets mirrors redirect over TLS (archive.org does) but never
// downgrades to HTTP or lets a public link reach this machine or its network.
// Hostnames are not resolved: fake-IP proxies map public names to private ranges.
func checkTorrentRedirect(req *http.Request, via []*http.Request) error {
	if len(via) >= 5 {
		return errors.New("torrent: too many redirects")
	}
	previous := via[len(via)-1].URL
	if req.URL.Scheme != "https" && (req.URL.Scheme != "http" || previous.Scheme == "https") {
		return errors.New("torrent: refused redirect to an insecure address")
	}
	host := strings.TrimSuffix(strings.ToLower(req.URL.Hostname()), ".")
	if host == strings.TrimSuffix(strings.ToLower(via[0].URL.Hostname()), ".") {
		return nil
	}
	local := host == "localhost" || strings.HasSuffix(host, ".localhost") || strings.HasSuffix(host, ".local")
	if ip, err := netip.ParseAddr(host); err == nil {
		ip = ip.Unmap()
		local = !ip.IsGlobalUnicast() || ip.IsPrivate()
	}
	if local {
		return errors.New("torrent: refused redirect to a local address")
	}
	return nil
}

func fetchRemoteTorrentBytes(ctx context.Context, client *http.Client, rawURL string) ([]byte, error) {
	if client == nil {
		client = &http.Client{Timeout: 30 * time.Second}
	}
	if client.CheckRedirect == nil {
		guarded := *client
		guarded.CheckRedirect = checkTorrentRedirect
		client = &guarded
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return nil, err
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, fmt.Errorf("torrent: fetch remote .torrent HTTP %d", resp.StatusCode)
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxRemoteTorrentBytes+1))
	if err != nil {
		return nil, err
	}
	if len(raw) > maxRemoteTorrentBytes {
		return nil, fmt.Errorf("%w: remote .torrent exceeds %d bytes", ErrInvalidTorrent, maxRemoteTorrentBytes)
	}
	return raw, nil
}

func trackersToTiers(trackers []string) [][]string {
	if len(trackers) == 0 {
		return nil
	}
	tiers := make([][]string, 0, len(trackers))
	for _, tr := range trackers {
		if strings.TrimSpace(tr) != "" {
			tiers = append(tiers, []string{tr})
		}
	}
	return tiers
}

// FetchMagnetMetadata fetches full BitTorrent metainfo (files, sizes, piece length,
// private flag) via real ut_metadata / DHT / HTTP+UDP trackers for magnet URIs,
// thunder:// links, bare infohashes, or local/remote .torrent files.
func FetchMagnetMetadata(ctx context.Context, target string, opts LiveDownloadOptions) (*MetaInfo, error) {
	det, err := share.Detect(target)
	if err != nil {
		return nil, err
	}

	if det.Provider == share.ProviderTorrent {
		if det.Extra["local_file"] == "true" {
			meta, err := ParseTorrentFile(det.URL)
			if err != nil {
				return nil, err
			}
			meta.DecodedFrom = det.DecodedFrom
			return meta, nil
		}
		raw, err := fetchRemoteTorrentBytes(ctx, opts.HTTPClient, det.URL)
		if err != nil {
			return nil, err
		}
		meta, err := ParseTorrentBytes(raw)
		if err != nil {
			return nil, err
		}
		meta.DecodedFrom = det.DecodedFrom
		return meta, nil
	}

	if det.Provider != share.ProviderMagnet {
		return nil, fmt.Errorf("%w: unsupported provider %q", ErrInvalidTorrent, det.Provider)
	}

	baseMeta, err := ParseTarget(target)
	if err != nil {
		return nil, err
	}
	policy := BuildSessionPolicy(baseMeta, opts.PolicyOptions)
	if err := ValidatePolicy(baseMeta, policy); err != nil {
		return nil, err
	}

	tmpDir, err := os.MkdirTemp("", "linkget-bt-meta-*")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(tmpDir)

	cl, cleanup, err := openAnacrolixClient(policy, opts, tmpDir)
	if err != nil {
		return nil, err
	}
	defer cleanup()

	spec, err := atorrent.TorrentSpecFromMagnetUri(det.URL)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidTorrent, err)
	}
	spec.Trackers = trackersToTiers(policy.Trackers)
	if len(baseMeta.WebSeeds) > 0 {
		spec.Webseeds = append([]string(nil), baseMeta.WebSeeds...)
	}

	t, _, err := cl.AddTorrentSpec(spec)
	if err != nil {
		return nil, fmt.Errorf("torrent: add magnet spec: %w", err)
	}
	defer t.Drop()

	if len(opts.Peers) > 0 {
		var peers []atorrent.PeerInfo
		for _, p := range opts.Peers {
			if pi, ok := toAnacrolixPeerInfo(p); ok {
				peers = append(peers, pi)
			}
		}
		if len(peers) > 0 {
			t.AddPeers(peers)
		}
	}

	metaTimeout := opts.MetadataTimeout
	if metaTimeout <= 0 {
		metaTimeout = defaultMetadataTimeout
	}
	metaCtx, cancel := context.WithTimeout(ctx, metaTimeout)
	defer cancel()

	select {
	case <-t.GotInfo():
	case <-metaCtx.Done():
		return nil, fmt.Errorf("torrent: magnet metadata fetch timed out/cancelled: %w", metaCtx.Err())
	}

	return metaInfoFromAnacrolix(t, "magnet", det.DecodedFrom, policy.Trackers, baseMeta.WebSeeds)
}

// DownloadLive downloads a magnet URI, local/remote .torrent file, bare infohash,
// or thunder://-wrapped target using github.com/anacrolix/torrent while strictly
// enforcing:
//   - selective file downloading (unselected files are never placed into DestDir)
//   - SHA-1 piece-hash verification
//   - NoUpload / Seed=false / DropOnCompletion (zero seeding)
//   - strict private-torrent isolation (NoDHT, DisablePEX, zero public trackers)
func DownloadLive(ctx context.Context, target string, opts LiveDownloadOptions) (*DownloadReport, error) {
	if strings.TrimSpace(opts.DestDir) == "" {
		return nil, errors.New("torrent: DestDir is required")
	}
	det, err := share.Detect(target)
	if err != nil {
		return nil, err
	}

	var (
		preMeta    *MetaInfo
		torrentRaw []byte
		isMagnet   bool
	)

	switch det.Provider {
	case share.ProviderTorrent:
		if det.Extra["local_file"] == "true" {
			torrentRaw, err = os.ReadFile(det.URL)
			if err != nil {
				return nil, err
			}
		} else {
			torrentRaw, err = fetchRemoteTorrentBytes(ctx, opts.HTTPClient, det.URL)
			if err != nil {
				return nil, err
			}
		}
		preMeta, err = ParseTorrentBytes(torrentRaw)
		if err != nil {
			return nil, err
		}
		preMeta.DecodedFrom = det.DecodedFrom
	case share.ProviderMagnet:
		isMagnet = true
		preMeta, err = ParseTarget(target)
		if err != nil {
			return nil, err
		}
	default:
		return nil, fmt.Errorf("%w: unsupported provider %q", ErrInvalidTorrent, det.Provider)
	}

	policy := BuildSessionPolicy(preMeta, opts.PolicyOptions)
	if err := ValidatePolicy(preMeta, policy); err != nil {
		return nil, err
	}

	if err := os.MkdirAll(opts.DestDir, 0o755); err != nil {
		return nil, err
	}

	// Stage downloads inside an isolated hidden directory so boundary pieces
	// shared with unselected files never leave unselected files in DestDir.
	stageDir, err := os.MkdirTemp(opts.DestDir, ".linkget-bt-stage-*")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(stageDir)

	cl, cleanup, err := openAnacrolixClient(policy, opts, stageDir)
	if err != nil {
		return nil, err
	}

	var spec *atorrent.TorrentSpec
	if isMagnet {
		spec, err = atorrent.TorrentSpecFromMagnetUri(det.URL)
		if err != nil {
			cleanup()
			return nil, fmt.Errorf("%w: %v", ErrInvalidTorrent, err)
		}
		spec.Trackers = trackersToTiers(policy.Trackers)
		if len(preMeta.WebSeeds) > 0 {
			spec.Webseeds = append([]string(nil), preMeta.WebSeeds...)
		}
	} else {
		mi, merr := ametainfo.Load(bytes.NewReader(torrentRaw))
		if merr != nil {
			cleanup()
			return nil, fmt.Errorf("%w: %v", ErrInvalidTorrent, merr)
		}
		spec, err = atorrent.TorrentSpecFromMetaInfoErr(mi)
		if err != nil {
			cleanup()
			return nil, fmt.Errorf("%w: %v", ErrInvalidTorrent, err)
		}
		// Strictly override trackers from validated policy (never external trackers on private torrents).
		spec.Trackers = trackersToTiers(policy.Trackers)
	}

	t, _, err := cl.AddTorrentSpec(spec)
	if err != nil {
		cleanup()
		return nil, fmt.Errorf("torrent: add torrent spec: %w", err)
	}

	// Guarantee drop & close before returning (strict DropOnCompletion / no-seeding).
	dropped := false
	dropAndClose := func() {
		if dropped {
			return
		}
		dropped = true
		t.DisallowDataUpload()
		_ = t.CloseWriters()
		t.Drop()
		cleanup()
	}
	defer dropAndClose()

	// Explicitly disallow data upload at torrent level as defense-in-depth.
	t.DisallowDataUpload()

	if len(opts.Peers) > 0 {
		var peers []atorrent.PeerInfo
		for _, p := range opts.Peers {
			if pi, ok := toAnacrolixPeerInfo(p); ok {
				peers = append(peers, pi)
			}
		}
		if len(peers) > 0 {
			t.AddPeers(peers)
		}
	}

	if opts.OnProgress != nil && isMagnet {
		opts.OnProgress(engine.Progress{Phase: "fetching_metadata"})
	}

	metaTimeout := opts.MetadataTimeout
	if metaTimeout <= 0 {
		metaTimeout = defaultMetadataTimeout
	}
	metaCtx, metaCancel := context.WithTimeout(ctx, metaTimeout)
	select {
	case <-t.GotInfo():
		metaCancel()
	case <-metaCtx.Done():
		metaCancel()
		return nil, fmt.Errorf("torrent: waiting for metadata failed: %w", metaCtx.Err())
	}

	resolvedMeta, err := metaInfoFromAnacrolix(t, preMeta.SourceKind, preMeta.DecodedFrom, policy.Trackers, preMeta.WebSeeds)
	if err != nil {
		return nil, err
	}

	// Defense-in-depth: if a magnet resolved to a private torrent while public
	// discovery (DHT/PEX/public trackers) was permitted, abort immediately!
	if isMagnet && resolvedMeta.Private && (policy.AllowDHT || policy.AllowPEX || policy.AllowPublicTrackerSupplement) {
		return nil, fmt.Errorf("%w: magnet resolved to private torrent; download via .torrent file to preserve tracker isolation", ErrPrivateTorrentIsolationViolation)
	}

	plan, err := SelectFiles(resolvedMeta, opts.SelectedFiles)
	if err != nil {
		return nil, err
	}

	allFiles := t.Files()
	if len(allFiles) != len(resolvedMeta.Files) {
		return nil, fmt.Errorf("%w: file count mismatch (%d vs %d)", ErrInvalidTorrent, len(allFiles), len(resolvedMeta.Files))
	}

	selectedSet := make(map[int]bool, len(plan.SelectedFiles))
	for _, fe := range plan.SelectedFiles {
		selectedSet[fe.Index] = true
	}

	// Cancel all pieces first, then enable ONLY selected files!
	if len(opts.SelectedFiles) > 0 {
		t.CancelPieces(0, t.NumPieces())
		for i, f := range allFiles {
			if selectedSet[i] {
				f.SetPriority(atypes.PiecePriorityNormal)
			} else {
				f.SetPriority(atypes.PiecePriorityNone)
			}
		}
	} else {
		t.DownloadAll()
	}

	selectedATFiles := make([]*atorrent.File, 0, len(plan.SelectedFiles))
	for _, fe := range plan.SelectedFiles {
		selectedATFiles = append(selectedATFiles, allFiles[fe.Index])
	}

	// Poll until all selected files have completed SHA-1 verified download.
	startTime := time.Now()
	var prevDone int64
	prevTime := startTime
	ticker := time.NewTicker(150 * time.Millisecond)
	defer ticker.Stop()

	checkComplete := func() (doneBytes int64, complete bool) {
		complete = true
		for _, f := range selectedATFiles {
			c := f.BytesCompleted()
			doneBytes += c
			if c < f.Length() {
				complete = false
			}
		}
		return doneBytes, complete
	}

	for {
		doneBytes, complete := checkComplete()
		now := time.Now()
		dt := now.Sub(prevTime).Seconds()
		var speed int64
		if dt > 0 && doneBytes >= prevDone {
			speed = int64(float64(doneBytes-prevDone) / dt)
		}
		prevDone = doneBytes
		prevTime = now

		if opts.OnProgress != nil {
			pct := 0.0
			if plan.SelectedBytes > 0 {
				pct = float64(doneBytes) * 100.0 / float64(plan.SelectedBytes)
				if pct > 100 {
					pct = 100
				}
			} else if complete {
				pct = 100
			}
			opts.OnProgress(engine.Progress{
				Downloaded:      doneBytes,
				Total:           plan.SelectedBytes,
				SpeedBytesPerSc: speed,
				ActiveWorkers:   len(t.PeerConns()),
				Percent:         pct,
				Phase:           "downloading",
			})
		}

		if complete {
			break
		}

		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-ticker.C:
		}
	}

	// Count verified pieces covering selected files.
	verifiedPieces := 0
	for _, pIdx := range plan.RequiredPieces {
		if pIdx >= 0 && pIdx < t.NumPieces() && t.PieceState(pIdx).Complete {
			verifiedPieces++
		}
	}

	// Capture staged relative paths before dropping and closing storage handles.
	type fileCopySpec struct {
		srcPath string
		dstPath string
	}
	copySpecs := make([]fileCopySpec, 0, len(plan.SelectedFiles))
	for _, fe := range plan.SelectedFiles {
		af := allFiles[fe.Index]
		srcPath := filepath.Join(stageDir, filepath.FromSlash(af.Path()))
		dstPath := filepath.Join(opts.DestDir, filepath.FromSlash(fe.Path))
		copySpecs = append(copySpecs, fileCopySpec{srcPath: srcPath, dstPath: dstPath})
	}

	// Immediately drop torrent & close client so zero upload/seeding happens!
	dropAndClose()

	// Move ONLY the selected files out of stageDir into DestDir.
	absDestDir, err := filepath.Abs(opts.DestDir)
	if err != nil {
		return nil, err
	}
	writtenPaths := make([]string, 0, len(copySpecs))
	for _, cs := range copySpecs {
		absDst, err := filepath.Abs(cs.dstPath)
		if err != nil {
			return nil, err
		}
		if absDst != absDestDir && !strings.HasPrefix(absDst, absDestDir+string(os.PathSeparator)) {
			return nil, fmt.Errorf("%w: destination escapes DestDir", ErrInvalidTorrent)
		}
		if err := os.MkdirAll(filepath.Dir(absDst), 0o755); err != nil {
			return nil, err
		}
		if err := moveOrCopyFile(cs.srcPath, absDst); err != nil {
			return nil, err
		}
		writtenPaths = append(writtenPaths, absDst)
	}
	sort.Strings(writtenPaths)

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
		Downloaded:     plan.SelectedBytes,
		Uploaded:       0, // Strict NoUpload invariant
		DroppedPeers:   true,
	}, nil
}

func moveOrCopyFile(src, dst string) error {
	if err := os.Rename(src, dst); err == nil {
		return nil
	}
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()

	tmp := dst + ".tmp." + randomHex(6)
	out, err := os.OpenFile(tmp, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o644)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, in); err != nil {
		_ = out.Close()
		_ = os.Remove(tmp)
		return err
	}
	if err := out.Sync(); err != nil {
		_ = out.Close()
		_ = os.Remove(tmp)
		return err
	}
	if err := out.Close(); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	if err := os.Rename(tmp, dst); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	return nil
}

func randomHex(n int) string {
	b := make([]byte, n)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// ParsePeerStrings parses "ip:port" strings into PeerAddr entries.
func ParsePeerStrings(addrs []string) []PeerAddr {
	out := make([]PeerAddr, 0, len(addrs))
	for _, raw := range addrs {
		h, portStr, err := net.SplitHostPort(strings.TrimSpace(raw))
		if err != nil {
			continue
		}
		p, err := strconv.Atoi(portStr)
		if err != nil || p < 1 || p > 65535 {
			continue
		}
		out = append(out, PeerAddr{IP: h, Port: uint16(p)})
	}
	return out
}
