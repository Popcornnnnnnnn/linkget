package torrent

import (
	"crypto/sha1"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"

	"linkget-pan/internal/share"
)

var (
	ErrInvalidTorrent                  = errors.New("torrent: invalid torrent metadata")
	ErrPieceHashMismatch               = errors.New("torrent: piece SHA-1 hash mismatch")
	ErrPrivateTorrentIsolationViolation = errors.New("torrent: private torrent isolation violation")
	ErrNoFilesSelected                 = errors.New("torrent: no valid files selected")
)

// DefaultPublicHTTPTrackers is an optional list of HTTP/HTTPS-only public trackers
// that may ONLY be supplemented for NON-PRIVATE magnets when UDP/proxy blocks DHT/UDP.
var DefaultPublicHTTPTrackers = []string{
	"https://tracker.opentrackr.org:443/announce",
	"https://tracker.tamersunion.org:443/announce",
	"http://tracker.openbittorrent.com:80/announce",
}

// FileEntry describes one file inside a single-file or multi-file torrent.
type FileEntry struct {
	Index      int    `json:"index"`
	Path       string `json:"path"`
	Length     int64  `json:"length"`
	Offset     int64  `json:"offset"`
	FirstPiece int    `json:"first_piece"`
	LastPiece  int    `json:"last_piece"`
	Selected   bool   `json:"selected"`
}

// TreeNode represents a hierarchical directory/file tree for UI selective file picking.
type TreeNode struct {
	Name     string      `json:"name"`
	Path     string      `json:"path"`
	IsDir    bool        `json:"is_dir"`
	Index    int         `json:"index,omitempty"`
	Length   int64       `json:"length"`
	Children []*TreeNode `json:"children,omitempty"`
}

// MetaInfo holds parsed .torrent or magnet metadata.
type MetaInfo struct {
	SourceKind  string      `json:"source_kind"` // "torrent_file" or "magnet"
	InfoHash    string      `json:"infohash"`
	InfoHashV2  string      `json:"infohash_v2,omitempty"`
	Name        string      `json:"name"`
	Private     bool        `json:"private"`
	PieceLength int64       `json:"piece_length,omitempty"`
	NumPieces   int         `json:"num_pieces,omitempty"`
	TotalLength int64       `json:"total_length,omitempty"`
	Trackers    []string    `json:"trackers,omitempty"`
	WebSeeds    []string    `json:"web_seeds,omitempty"`
	Files       []FileEntry `json:"files,omitempty"`
	Tree        *TreeNode   `json:"tree,omitempty"`
	DecodedFrom string      `json:"decoded_from,omitempty"`

	// Raw 20-byte piece SHA-1 digests (omitted from JSON responses).
	PieceHashes [][20]byte `json:"-"`
	RawInfoHash [20]byte   `json:"-"`
}

// SessionPolicy governs tracker, peer-discovery, and no-seeding rules for a torrent session.
type SessionPolicy struct {
	Private                      bool     `json:"private"`
	NoUpload                     bool     `json:"no_upload"`
	DropOnCompletion             bool     `json:"drop_on_completion"`
	AllowDHT                     bool     `json:"allow_dht"`
	AllowPEX                     bool     `json:"allow_pex"`
	AllowLSD                     bool     `json:"allow_lsd"`
	AllowPublicTrackerSupplement bool     `json:"allow_public_tracker_supplement"`
	Trackers                     []string `json:"trackers"`
	SupplementedTrackers         []string `json:"supplemented_trackers,omitempty"`
}

// PolicyOptions configures optional behavior for non-private torrents.
type PolicyOptions struct {
	EnableHTTPTrackerSupplement bool
	UDPBlocked                  bool
	SupplementTrackers          []string
}

// SelectionPlan identifies which files and which minimal piece indices are required.
type SelectionPlan struct {
	SelectedFiles  []FileEntry `json:"selected_files"`
	RequiredPieces []int       `json:"required_pieces"`
	SelectedBytes  int64       `json:"selected_bytes"`
}

// ParseTarget parses a .torrent file path, magnet URI, bare infohash, or thunder:// wrapper.
func ParseTarget(input string) (*MetaInfo, error) {
	det, err := share.Detect(input)
	if err != nil {
		return nil, err
	}
	switch det.Provider {
	case share.ProviderTorrent:
		if det.Extra["local_file"] == "true" {
			meta, err := ParseTorrentFile(det.URL)
			if err != nil {
				return nil, err
			}
			meta.DecodedFrom = det.DecodedFrom
			return meta, nil
		}
		return &MetaInfo{
			SourceKind:  "torrent_url",
			Name:        det.DisplayName,
			DecodedFrom: det.DecodedFrom,
		}, nil

	case share.ProviderMagnet:
		meta := &MetaInfo{
			SourceKind:  "magnet",
			InfoHash:    det.InfoHash,
			InfoHashV2:  det.InfoHashV2,
			Name:        det.DisplayName,
			Private:     false, // Magnets without metainfo are public until verified by BEP-9 metadata.
			Trackers:    append([]string(nil), det.Trackers...),
			WebSeeds:    append([]string(nil), det.WebSeeds...),
			DecodedFrom: det.DecodedFrom,
		}
		if len(det.InfoHash) == 40 {
			if raw, herr := hex.DecodeString(det.InfoHash); herr == nil && len(raw) == 20 {
				copy(meta.RawInfoHash[:], raw)
			}
		}
		return meta, nil

	default:
		return nil, fmt.Errorf("%w: unsupported provider %q", ErrInvalidTorrent, det.Provider)
	}
}

// ParseTorrentFile reads and parses a local .torrent file.
func ParseTorrentFile(filePath string) (*MetaInfo, error) {
	raw, err := os.ReadFile(filePath)
	if err != nil {
		return nil, err
	}
	return ParseTorrentBytes(raw)
}

// ParseTorrentBytes parses raw bencoded .torrent bytes into MetaInfo.
func ParseTorrentBytes(data []byte) (*MetaInfo, error) {
	rawInfo, err := ExtractRawInfoDict(data)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidTorrent, err)
	}
	decoded, err := DecodeBencode(data)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidTorrent, err)
	}
	root, ok := decoded.(map[string]any)
	if !ok {
		return nil, fmt.Errorf("%w: root is not a dict", ErrInvalidTorrent)
	}
	info, ok := root["info"].(map[string]any)
	if !ok {
		return nil, fmt.Errorf("%w: info is not a dict", ErrInvalidTorrent)
	}

	name, _ := info["name"].(string)
	if strings.TrimSpace(name) == "" {
		return nil, fmt.Errorf("%w: missing info.name", ErrInvalidTorrent)
	}
	cleanRootName, err := sanitizeRelPath([]string{name})
	if err != nil {
		return nil, fmt.Errorf("%w: unsafe info.name: %v", ErrInvalidTorrent, err)
	}

	pieceLen, ok := info["piece length"].(int64)
	if !ok || pieceLen <= 0 {
		return nil, fmt.Errorf("%w: invalid piece length", ErrInvalidTorrent)
	}

	piecesRaw, _ := info["pieces"].(string)
	if len(piecesRaw) == 0 || len(piecesRaw)%20 != 0 {
		return nil, fmt.Errorf("%w: pieces length %d is not a positive multiple of 20", ErrInvalidTorrent, len(piecesRaw))
	}
	numPieces := len(piecesRaw) / 20
	pieceHashes := make([][20]byte, numPieces)
	for i := 0; i < numPieces; i++ {
		copy(pieceHashes[i][:], piecesRaw[i*20:(i+1)*20])
	}

	privateFlag := false
	if pv, exists := info["private"]; exists {
		if iv, ok := pv.(int64); ok && iv == 1 {
			privateFlag = true
		}
	}

	// Parse files (single-file or multi-file).
	var files []FileEntry
	var totalLen int64
	if rawFiles, multi := info["files"].([]any); multi {
		var offset int64
		for i, item := range rawFiles {
			fd, ok := item.(map[string]any)
			if !ok {
				return nil, fmt.Errorf("%w: file entry %d is not a dict", ErrInvalidTorrent, i)
			}
			length, ok := fd["length"].(int64)
			if !ok || length < 0 {
				return nil, fmt.Errorf("%w: file entry %d invalid length", ErrInvalidTorrent, i)
			}
			rawPathList, ok := fd["path"].([]any)
			if !ok || len(rawPathList) == 0 {
				return nil, fmt.Errorf("%w: file entry %d missing path", ErrInvalidTorrent, i)
			}
			segs := make([]string, 0, len(rawPathList)+1)
			segs = append(segs, cleanRootName)
			for _, pItem := range rawPathList {
				ps, ok := pItem.(string)
				if !ok || ps == "" {
					return nil, fmt.Errorf("%w: file entry %d invalid path segment", ErrInvalidTorrent, i)
				}
				segs = append(segs, ps)
			}
			safePath, err := sanitizeRelPath(segs)
			if err != nil {
				return nil, fmt.Errorf("%w: file entry %d unsafe path: %v", ErrInvalidTorrent, i, err)
			}
			firstP, lastP := pieceBounds(offset, length, pieceLen)
			files = append(files, FileEntry{
				Index:      i,
				Path:       safePath,
				Length:     length,
				Offset:     offset,
				FirstPiece: firstP,
				LastPiece:  lastP,
				Selected:   true,
			})
			offset += length
		}
		totalLen = offset
	} else {
		length, ok := info["length"].(int64)
		if !ok || length < 0 {
			return nil, fmt.Errorf("%w: missing single-file info.length", ErrInvalidTorrent)
		}
		firstP, lastP := pieceBounds(0, length, pieceLen)
		files = []FileEntry{{
			Index:      0,
			Path:       cleanRootName,
			Length:     length,
			Offset:     0,
			FirstPiece: firstP,
			LastPiece:  lastP,
			Selected:   true,
		}}
		totalLen = length
	}

	// Verify piece count matches total length.
	expectedPieces := int((totalLen + pieceLen - 1) / pieceLen)
	if totalLen == 0 {
		expectedPieces = 0
	}
	if expectedPieces > 0 && numPieces != expectedPieces {
		return nil, fmt.Errorf("%w: piece hash count %d does not match expected %d", ErrInvalidTorrent, numPieces, expectedPieces)
	}

	// Trackers: announce + announce-list.
	var trackers []string
	seenTr := make(map[string]struct{})
	addTracker := func(tr string) {
		tr = strings.TrimSpace(tr)
		if tr == "" {
			return
		}
		if _, dup := seenTr[tr]; dup {
			return
		}
		seenTr[tr] = struct{}{}
		trackers = append(trackers, tr)
	}
	if ann, ok := root["announce"].(string); ok {
		addTracker(ann)
	}
	if annList, ok := root["announce-list"].([]any); ok {
		for _, tier := range annList {
			if tierList, ok := tier.([]any); ok {
				for _, item := range tierList {
					if s, ok := item.(string); ok {
						addTracker(s)
					}
				}
			}
		}
	}

	// Web seeds (BEP-19 url-list).
	var webSeeds []string
	switch ul := root["url-list"].(type) {
	case string:
		if strings.TrimSpace(ul) != "" {
			webSeeds = append(webSeeds, strings.TrimSpace(ul))
		}
	case []any:
		for _, item := range ul {
			if s, ok := item.(string); ok && strings.TrimSpace(s) != "" {
				webSeeds = append(webSeeds, strings.TrimSpace(s))
			}
		}
	}

	v1Hash := sha1.Sum(rawInfo)
	v2HashHex := ""
	if mv, ok := info["meta version"].(int64); ok && mv == 2 {
		v2Sum := sha256.Sum256(rawInfo)
		v2HashHex = hex.EncodeToString(v2Sum[:])
	}

	meta := &MetaInfo{
		SourceKind:  "torrent_file",
		InfoHash:    hex.EncodeToString(v1Hash[:]),
		InfoHashV2:  v2HashHex,
		Name:        cleanRootName,
		Private:     privateFlag,
		PieceLength: pieceLen,
		NumPieces:   numPieces,
		TotalLength: totalLen,
		Trackers:    trackers,
		WebSeeds:    webSeeds,
		Files:       files,
		Tree:        BuildFileTree(files),
		PieceHashes: pieceHashes,
		RawInfoHash: v1Hash,
	}
	return meta, nil
}

// BuildSessionPolicy constructs the enforced BitTorrent session policy.
//
// CRITICAL INVARIANT:
//   - NoUpload is ALWAYS true and DropOnCompletion is ALWAYS true (no seeding!).
//   - If meta.Private == true, DHT, PEX, LSD, and public tracker supplements are
//     STRICTLY DISABLED, and ONLY the torrent's own embedded trackers are kept!
//   - If meta.Private == false and opts.EnableHTTPTrackerSupplement is true,
//     HTTP/HTTPS public trackers may be appended (and UDP trackers filtered when UDPBlocked).
func BuildSessionPolicy(meta *MetaInfo, opts PolicyOptions) SessionPolicy {
	policy := SessionPolicy{
		Private:          meta.Private,
		NoUpload:         true,
		DropOnCompletion: true,
	}

	if meta.Private {
		// Strict private-torrent isolation: NEVER enable DHT/PEX/LSD or attach public trackers!
		policy.AllowDHT = false
		policy.AllowPEX = false
		policy.AllowLSD = false
		policy.AllowPublicTrackerSupplement = false
		policy.Trackers = append([]string(nil), meta.Trackers...)
		return policy
	}

	// Public torrent / magnet.
	policy.AllowDHT = !opts.UDPBlocked
	policy.AllowPEX = true
	policy.AllowLSD = false

	seen := make(map[string]struct{})
	addIfAllowed := func(tr string, isSupplement bool) {
		tr = strings.TrimSpace(tr)
		if tr == "" {
			return
		}
		u, err := url.Parse(tr)
		if err != nil {
			return
		}
		scheme := strings.ToLower(u.Scheme)
		if isSupplement && scheme != "http" && scheme != "https" {
			return
		}
		if opts.UDPBlocked && scheme == "udp" {
			return
		}
		if _, dup := seen[tr]; dup {
			return
		}
		seen[tr] = struct{}{}
		policy.Trackers = append(policy.Trackers, tr)
		if isSupplement {
			policy.SupplementedTrackers = append(policy.SupplementedTrackers, tr)
		}
	}

	for _, tr := range meta.Trackers {
		addIfAllowed(tr, false)
	}

	if opts.EnableHTTPTrackerSupplement {
		policy.AllowPublicTrackerSupplement = true
		supplements := opts.SupplementTrackers
		if len(supplements) == 0 {
			supplements = DefaultPublicHTTPTrackers
		}
		for _, tr := range supplements {
			addIfAllowed(tr, true)
		}
	}

	return policy
}

// ValidatePolicy verifies that a SessionPolicy does not violate private-torrent
// isolation or no-seeding invariants.
func ValidatePolicy(meta *MetaInfo, policy SessionPolicy) error {
	if !policy.NoUpload || !policy.DropOnCompletion {
		return errors.New("torrent: seeding/upload is forbidden by no-seeding policy")
	}
	if !meta.Private {
		return nil
	}
	if policy.AllowDHT || policy.AllowPEX || policy.AllowLSD || policy.AllowPublicTrackerSupplement || len(policy.SupplementedTrackers) > 0 {
		return fmt.Errorf("%w: DHT/PEX/LSD/public trackers must be disabled for private torrents", ErrPrivateTorrentIsolationViolation)
	}
	allowed := make(map[string]struct{}, len(meta.Trackers))
	for _, tr := range meta.Trackers {
		allowed[tr] = struct{}{}
	}
	for _, tr := range policy.Trackers {
		if _, ok := allowed[tr]; !ok {
			return fmt.Errorf("%w: external tracker %q cannot be attached to private torrent", ErrPrivateTorrentIsolationViolation, tr)
		}
	}
	return nil
}

// SelectFiles computes the minimal set of files and required pieces for the given
// file indices. An empty indices slice selects all files.
func SelectFiles(meta *MetaInfo, indices []int) (*SelectionPlan, error) {
	if meta == nil || len(meta.Files) == 0 {
		return nil, ErrNoFilesSelected
	}
	wanted := make(map[int]bool)
	if len(indices) == 0 {
		for _, f := range meta.Files {
			wanted[f.Index] = true
		}
	} else {
		for _, idx := range indices {
			if idx < 0 || idx >= len(meta.Files) {
				return nil, fmt.Errorf("%w: file index %d out of range [0,%d)", ErrNoFilesSelected, idx, len(meta.Files))
			}
			wanted[idx] = true
		}
	}

	pieceSet := make(map[int]struct{})
	var selected []FileEntry
	var selectedBytes int64
	for _, f := range meta.Files {
		if !wanted[f.Index] {
			continue
		}
		cp := f
		cp.Selected = true
		selected = append(selected, cp)
		selectedBytes += f.Length
		if f.Length > 0 {
			for p := f.FirstPiece; p <= f.LastPiece; p++ {
				pieceSet[p] = struct{}{}
			}
		}
	}
	if len(selected) == 0 {
		return nil, ErrNoFilesSelected
	}

	pieces := make([]int, 0, len(pieceSet))
	for p := range pieceSet {
		pieces = append(pieces, p)
	}
	sort.Ints(pieces)

	return &SelectionPlan{
		SelectedFiles:  selected,
		RequiredPieces: pieces,
		SelectedBytes:  selectedBytes,
	}, nil
}

// VerifyPiece verifies raw piece bytes against the expected SHA-1 hash in meta.
func VerifyPiece(meta *MetaInfo, pieceIndex int, data []byte) error {
	if meta == nil || pieceIndex < 0 || pieceIndex >= len(meta.PieceHashes) {
		return fmt.Errorf("%w: piece index %d out of range", ErrInvalidTorrent, pieceIndex)
	}
	expectedLen := PieceSize(meta, pieceIndex)
	if int64(len(data)) != expectedLen {
		return fmt.Errorf("%w: piece %d length %d != expected %d", ErrPieceHashMismatch, pieceIndex, len(data), expectedLen)
	}
	sum := sha1.Sum(data)
	if sum != meta.PieceHashes[pieceIndex] {
		return fmt.Errorf("%w: piece %d sha1 got %x want %x", ErrPieceHashMismatch, pieceIndex, sum, meta.PieceHashes[pieceIndex])
	}
	return nil
}

// PieceSize returns the exact byte size of pieceIndex (handling the final shorter piece).
func PieceSize(meta *MetaInfo, pieceIndex int) int64 {
	start := int64(pieceIndex) * meta.PieceLength
	rem := meta.TotalLength - start
	if rem < meta.PieceLength {
		return rem
	}
	return meta.PieceLength
}

// BuildFileTree constructs a nested directory tree from flat FileEntry records.
func BuildFileTree(files []FileEntry) *TreeNode {
	root := &TreeNode{Name: "", Path: "", IsDir: true}
	for _, f := range files {
		parts := strings.Split(f.Path, "/")
		curr := root
		curr.Length += f.Length
		prefix := ""
		for i, part := range parts {
			if prefix == "" {
				prefix = part
			} else {
				prefix = prefix + "/" + part
			}
			isLast := i == len(parts)-1
			var child *TreeNode
			for _, c := range curr.Children {
				if c.Name == part && c.IsDir == !isLast {
					child = c
					break
				}
			}
			if child == nil {
				child = &TreeNode{
					Name:  part,
					Path:  prefix,
					IsDir: !isLast,
				}
				if isLast {
					child.Index = f.Index
					child.Length = f.Length
				}
				curr.Children = append(curr.Children, child)
			}
			if !isLast {
				child.Length += f.Length
			}
			curr = child
		}
	}
	sortTree(root)
	return root
}

func sortTree(n *TreeNode) {
	sort.Slice(n.Children, func(i, j int) bool {
		if n.Children[i].IsDir != n.Children[j].IsDir {
			return n.Children[i].IsDir
		}
		return n.Children[i].Name < n.Children[j].Name
	})
	for _, c := range n.Children {
		if c.IsDir {
			sortTree(c)
		}
	}
}

func pieceBounds(offset, length, pieceLen int64) (int, int) {
	if length <= 0 || pieceLen <= 0 {
		return 0, 0
	}
	first := int(offset / pieceLen)
	last := int((offset + length - 1) / pieceLen)
	return first, last
}

func sanitizeRelPath(segments []string) (string, error) {
	cleanSegs := make([]string, 0, len(segments))
	for _, seg := range segments {
		if strings.Contains(seg, "\x00") || strings.Contains(seg, "/") || strings.Contains(seg, "\\") {
			return "", fmt.Errorf("illegal path separator or NUL in %q", seg)
		}
		if seg == "." || seg == ".." || seg == "" {
			return "", fmt.Errorf("illegal traversal segment %q", seg)
		}
		cleanSegs = append(cleanSegs, seg)
	}
	joined := path.Clean(strings.Join(cleanSegs, "/"))
	if strings.HasPrefix(joined, "/") || strings.HasPrefix(joined, "..") || filepath.IsAbs(joined) {
		return "", fmt.Errorf("unsafe relative path %q", joined)
	}
	return joined, nil
}
