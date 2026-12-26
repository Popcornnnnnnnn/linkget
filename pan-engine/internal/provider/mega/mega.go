// Package mega implements a Clean-Room MIT Mega.nz public file and folder share
// provider with AES-CBC attribute decryption and streaming AES-128-CTR + CBC-MAC verification.
package mega

import (
	"bytes"
	"cmp"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
	"sync/atomic"
	"time"

	"linkget-pan/internal/engine"
)

const (
	DefaultAPIBaseURL = "https://g.api.mega.co.nz/cs"
	maxAPIResponse    = 16 * 1024 * 1024
)

var (
	ErrInvalidShareURL  = errors.New("mega: invalid share URL")
	ErrInvalidKey       = errors.New("mega: invalid encryption key")
	ErrInvalidAttribute = errors.New("mega: failed to decrypt node attributes")
	ErrAPIError         = errors.New("mega: API error")
)

// ShareRef describes a parsed public Mega file or folder share URL.
type ShareRef struct {
	Kind      string `json:"kind"` // "file" or "folder"
	ID        string `json:"id"`
	Key       string `json:"-"` // never serialize secret key accidentally
	SubNodeID string `json:"sub_node_id,omitempty"`
}

// FileKey holds an unpacked 32-byte Mega file key.
type FileKey struct {
	AESKey    []byte
	Nonce     []byte
	MetaMAC   []byte
	PackedB64 string
}

// NodeAttributes holds decrypted Mega node attributes (from `MEGA{...}`).
type NodeAttributes struct {
	Name string `json:"n"`
}

// NodeItem represents a file or folder inside a Mega public share.
type NodeItem struct {
	ID           string              `json:"id"`
	ParentID     string              `json:"parent_id,omitempty"`
	Name         string              `json:"name"`
	Path         string              `json:"path"`
	IsDir        bool                `json:"is_dir"`
	Size         int64               `json:"size"`
	DownloadURL  string              `json:"download_url,omitempty"`
	PackedKey    string              `json:"-"`
	ChecksumSpec engine.ChecksumSpec `json:"checksum_spec,omitempty"`
}

// Client interacts with Mega's public JSON-RPC API without requiring login.
type Client struct {
	HTTPClient *http.Client
	BaseURL    string
	seq        atomic.Int64
}

// NewClient constructs a Mega public share client.
func NewClient(httpClient *http.Client) *Client {
	if httpClient == nil {
		httpClient = &http.Client{Timeout: 30 * time.Second}
	}
	c := &Client{
		HTTPClient: httpClient,
		BaseURL:    DefaultAPIBaseURL,
	}
	c.seq.Store(1)
	return c
}

// ParseShareURL parses modern (mega.nz/file/<id>#<key>, mega.nz/folder/<id>#<key>)
// and legacy (mega.nz/#!<id>!<key>, mega.nz/#F!<id>!<key>) public Mega URLs.
func ParseShareURL(rawURL string) (ShareRef, error) {
	u, err := url.Parse(strings.TrimSpace(rawURL))
	if err != nil {
		return ShareRef{}, fmt.Errorf("%w: %v", ErrInvalidShareURL, err)
	}
	host := strings.ToLower(strings.TrimPrefix(u.Hostname(), "www."))
	if host != "mega.nz" && host != "mega.co.nz" {
		return ShareRef{}, fmt.Errorf("%w: unsupported host %q", ErrInvalidShareURL, u.Hostname())
	}

	frag := strings.TrimSpace(u.Fragment)
	// Legacy format: #!<id>!<key> or #F!<id>!<key>
	if strings.HasPrefix(frag, "!") {
		parts := strings.Split(strings.TrimPrefix(frag, "!"), "!")
		if len(parts) < 2 || parts[0] == "" || parts[1] == "" {
			return ShareRef{}, fmt.Errorf("%w: incomplete legacy file fragment", ErrInvalidShareURL)
		}
		return ShareRef{Kind: "file", ID: parts[0], Key: parts[1]}, nil
	}
	if strings.HasPrefix(frag, "F!") {
		parts := strings.Split(strings.TrimPrefix(frag, "F!"), "!")
		if len(parts) < 2 || parts[0] == "" || parts[1] == "" {
			return ShareRef{}, fmt.Errorf("%w: incomplete legacy folder fragment", ErrInvalidShareURL)
		}
		return ShareRef{Kind: "folder", ID: parts[0], Key: parts[1]}, nil
	}

	// Modern format: /file/<id>#<key> or /folder/<id>#<key>[/file/<subID>]
	segments := strings.Split(strings.Trim(u.Path, "/"), "/")
	if len(segments) < 2 {
		return ShareRef{}, fmt.Errorf("%w: missing share path", ErrInvalidShareURL)
	}
	kind := strings.ToLower(segments[0])
	id := strings.TrimSpace(segments[1])
	if (kind != "file" && kind != "folder") || id == "" {
		return ShareRef{}, fmt.Errorf("%w: unsupported path %q", ErrInvalidShareURL, u.Path)
	}

	key := frag
	subNodeID := ""
	if idx := strings.Index(frag, "/"); idx >= 0 {
		key = frag[:idx]
		rest := strings.Split(strings.Trim(frag[idx+1:], "/"), "/")
		if len(rest) >= 2 && (rest[0] == "file" || rest[0] == "folder") {
			subNodeID = rest[1]
		}
	}
	if key == "" {
		return ShareRef{}, fmt.Errorf("%w: missing decryption key in URL fragment", ErrInvalidShareURL)
	}
	return ShareRef{Kind: kind, ID: id, Key: key, SubNodeID: subNodeID}, nil
}

// DecodeBase64URL decodes Mega's URL-safe Base64 (with or without padding).
func DecodeBase64URL(s string) ([]byte, error) {
	clean := strings.TrimSpace(s)
	if clean == "" {
		return nil, fmt.Errorf("%w: empty base64", ErrInvalidKey)
	}
	clean = strings.TrimRight(clean, "=")
	b, err := base64.RawURLEncoding.DecodeString(clean)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrInvalidKey, err)
	}
	return b, nil
}

// EncodeBase64URL encodes bytes in Mega's unpadded URL-safe Base64 format.
func EncodeBase64URL(b []byte) string {
	return base64.RawURLEncoding.EncodeToString(b)
}

// FoldFileKey decodes a 32-byte packed Mega file key into its folded 16-byte
// AES-128 key, 8-byte CTR nonce, and 8-byte expected meta-MAC.
func FoldFileKey(encodedKey string) (FileKey, error) {
	aesKey, nonce, mac, err := engine.UnpackMegaKey(encodedKey)
	if err != nil {
		return FileKey{}, fmt.Errorf("%w: %v", ErrInvalidKey, err)
	}
	raw, err := DecodeBase64URL(encodedKey)
	if err != nil {
		// Accept 64-char hex by re-encoding packed bytes as URL-safe Base64.
		packed := make([]byte, 32)
		for i := 0; i < 16; i++ {
			if i < 8 {
				packed[16+i] = nonce[i]
				packed[i] = aesKey[i] ^ nonce[i]
			} else {
				packed[16+i] = mac[i-8]
				packed[i] = aesKey[i] ^ mac[i-8]
			}
		}
		raw = packed
	}
	return FileKey{
		AESKey:    aesKey,
		Nonce:     nonce,
		MetaMAC:   mac,
		PackedB64: EncodeBase64URL(raw),
	}, nil
}

// PackFileKey builds a 32-byte Mega packed key from a 16-byte AES key, 8-byte nonce, and 8-byte meta-MAC.
func PackFileKey(aesKey, nonce, metaMAC []byte) (string, error) {
	if len(aesKey) != 16 || len(nonce) != 8 || len(metaMAC) != 8 {
		return "", fmt.Errorf("%w: need 16-byte key, 8-byte nonce, 8-byte meta-MAC", ErrInvalidKey)
	}
	packed := make([]byte, 32)
	copy(packed[16:24], nonce)
	copy(packed[24:32], metaMAC)
	for i := 0; i < 16; i++ {
		packed[i] = aesKey[i] ^ packed[16+i]
	}
	return EncodeBase64URL(packed), nil
}

// DecryptAttributes decrypts a Mega base64-encoded AES-128-CBC node attribute blob (`MEGA{...}`).
func DecryptAttributes(encodedAttr string, aesKey []byte) (NodeAttributes, error) {
	if len(aesKey) != 16 {
		return NodeAttributes{}, fmt.Errorf("%w: AES key must be 16 bytes", ErrInvalidKey)
	}
	ct, err := DecodeBase64URL(encodedAttr)
	if err != nil {
		return NodeAttributes{}, fmt.Errorf("%w: %v", ErrInvalidAttribute, err)
	}
	if len(ct) == 0 || len(ct)%aes.BlockSize != 0 {
		return NodeAttributes{}, fmt.Errorf("%w: ciphertext length %d not a multiple of 16", ErrInvalidAttribute, len(ct))
	}
	block, err := aes.NewCipher(aesKey)
	if err != nil {
		return NodeAttributes{}, err
	}
	iv := make([]byte, aes.BlockSize)
	plain := make([]byte, len(ct))
	cipher.NewCBCDecrypter(block, iv).CryptBlocks(plain, ct)

	plain = bytes.TrimRight(plain, "\x00")
	if !bytes.HasPrefix(plain, []byte("MEGA{")) {
		return NodeAttributes{}, fmt.Errorf("%w: missing MEGA{ prefix", ErrInvalidAttribute)
	}
	var attrs NodeAttributes
	if err := json.Unmarshal(plain[4:], &attrs); err != nil {
		return NodeAttributes{}, fmt.Errorf("%w: invalid JSON: %v", ErrInvalidAttribute, err)
	}
	return attrs, nil
}

// EncryptAttributes encrypts NodeAttributes into a Mega base64 AES-128-CBC attribute blob.
func EncryptAttributes(attrs NodeAttributes, aesKey []byte) (string, error) {
	if len(aesKey) != 16 {
		return "", fmt.Errorf("%w: AES key must be 16 bytes", ErrInvalidKey)
	}
	raw, err := json.Marshal(attrs)
	if err != nil {
		return "", err
	}
	plain := append([]byte("MEGA"), raw...)
	if rem := len(plain) % aes.BlockSize; rem != 0 {
		plain = append(plain, make([]byte, aes.BlockSize-rem)...)
	}
	block, err := aes.NewCipher(aesKey)
	if err != nil {
		return "", err
	}
	iv := make([]byte, aes.BlockSize)
	ct := make([]byte, len(plain))
	cipher.NewCBCEncrypter(block, iv).CryptBlocks(ct, plain)
	return EncodeBase64URL(ct), nil
}

// DecryptNodeKeyECB decrypts a child node's encrypted 16-byte or 32-byte key using AES-128-ECB.
func DecryptNodeKeyECB(encodedNodeKey string, masterKey []byte) ([]byte, error) {
	if len(masterKey) != 16 {
		return nil, fmt.Errorf("%w: folder master key must be 16 bytes", ErrInvalidKey)
	}
	keyPart := encodedNodeKey
	if idx := strings.Index(encodedNodeKey, ":"); idx >= 0 {
		keyPart = encodedNodeKey[idx+1:]
	}
	ct, err := DecodeBase64URL(keyPart)
	if err != nil {
		return nil, err
	}
	if len(ct) != 16 && len(ct) != 32 {
		return nil, fmt.Errorf("%w: encrypted node key length %d must be 16 or 32", ErrInvalidKey, len(ct))
	}
	block, err := aes.NewCipher(masterKey)
	if err != nil {
		return nil, err
	}
	plain := make([]byte, len(ct))
	for off := 0; off < len(ct); off += aes.BlockSize {
		block.Decrypt(plain[off:off+aes.BlockSize], ct[off:off+aes.BlockSize])
	}
	return plain, nil
}

// EncryptNodeKeyECB encrypts a 16-byte or 32-byte node key with AES-128-ECB (helper for fixtures/tests).
func EncryptNodeKeyECB(rawNodeKey, masterKey []byte) (string, error) {
	if len(masterKey) != 16 || (len(rawNodeKey) != 16 && len(rawNodeKey) != 32) {
		return "", fmt.Errorf("%w: invalid ECB key lengths", ErrInvalidKey)
	}
	block, err := aes.NewCipher(masterKey)
	if err != nil {
		return "", err
	}
	ct := make([]byte, len(rawNodeKey))
	for off := 0; off < len(rawNodeKey); off += aes.BlockSize {
		block.Encrypt(ct[off:off+aes.BlockSize], rawNodeKey[off:off+aes.BlockSize])
	}
	return EncodeBase64URL(ct), nil
}

func (c *Client) callRPC(ctx context.Context, queryParams url.Values, payload any) ([]json.RawMessage, error) {
	base := c.BaseURL
	if strings.TrimSpace(base) == "" {
		base = DefaultAPIBaseURL
	}
	u, err := url.Parse(base)
	if err != nil {
		return nil, fmt.Errorf("mega: invalid API URL: %w", err)
	}
	q := u.Query()
	q.Set("id", fmt.Sprintf("%d", c.seq.Add(1)))
	for k, vals := range queryParams {
		for _, v := range vals {
			q.Set(k, v)
		}
	}
	u.RawQuery = q.Encode()

	bodyBytes, err := json.Marshal([]any{payload})
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, u.String(), bytes.NewReader(bodyBytes))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")

	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return nil, fmt.Errorf("mega: request failed: %w", err)
	}
	defer resp.Body.Close()

	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxAPIResponse+1))
	if err != nil {
		return nil, fmt.Errorf("mega: read response: %w", err)
	}
	if len(raw) > maxAPIResponse {
		return nil, fmt.Errorf("%w: response exceeded %d bytes", ErrAPIError, maxAPIResponse)
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, fmt.Errorf("%w: HTTP %d", ErrAPIError, resp.StatusCode)
	}

	// Mega returns a single negative integer on top-level errors.
	var topCode int
	if err := json.Unmarshal(raw, &topCode); err == nil && topCode < 0 {
		return nil, fmt.Errorf("%w: code %d", ErrAPIError, topCode)
	}

	var list []json.RawMessage
	if err := json.Unmarshal(raw, &list); err != nil {
		return nil, fmt.Errorf("%w: decode response: %v", ErrAPIError, err)
	}
	if len(list) == 0 {
		return nil, fmt.Errorf("%w: empty RPC response", ErrAPIError)
	}
	var itemCode int
	if err := json.Unmarshal(list[0], &itemCode); err == nil && itemCode < 0 {
		return nil, fmt.Errorf("%w: code %d", ErrAPIError, itemCode)
	}
	return list, nil
}

type rpcGetFileResponse struct {
	Size int64  `json:"s"`
	Attr string `json:"at"`
	URL  string `json:"g"`
}

// GetFileInfo resolves metadata and download URL for a single public Mega file share.
func (c *Client) GetFileInfo(ctx context.Context, ref ShareRef) (NodeItem, error) {
	if ref.Kind != "file" || ref.ID == "" {
		return NodeItem{}, fmt.Errorf("%w: expected file share ref", ErrInvalidShareURL)
	}
	fk, err := FoldFileKey(ref.Key)
	if err != nil {
		return NodeItem{}, err
	}

	list, err := c.callRPC(ctx, nil, map[string]any{
		"a": "g",
		"g": 1,
		"p": ref.ID,
	})
	if err != nil {
		return NodeItem{}, err
	}
	var res rpcGetFileResponse
	if err := json.Unmarshal(list[0], &res); err != nil {
		return NodeItem{}, fmt.Errorf("%w: decode file response: %v", ErrAPIError, err)
	}
	attrs, err := DecryptAttributes(res.Attr, fk.AESKey)
	if err != nil {
		return NodeItem{}, err
	}
	name := strings.TrimSpace(attrs.Name)
	if name == "" {
		name = ref.ID
	}
	return NodeItem{
		ID:          ref.ID,
		Name:        name,
		Path:        name,
		IsDir:       false,
		Size:        res.Size,
		DownloadURL: res.URL,
		PackedKey:   fk.PackedB64,
		ChecksumSpec: engine.ChecksumSpec{
			Algorithm: engine.AlgoMegaAESCTMAC,
			MegaKey:   fk.PackedB64,
		},
	}, nil
}

// ResolveFolderFileDownload resolves the direct encrypted download URL for a file node inside a public folder.
func (c *Client) ResolveFolderFileDownload(ctx context.Context, folderID string, item NodeItem) (NodeItem, error) {
	if folderID == "" || item.ID == "" || item.IsDir {
		return NodeItem{}, fmt.Errorf("%w: invalid folder file target", ErrInvalidShareURL)
	}
	q := url.Values{}
	q.Set("n", folderID)
	list, err := c.callRPC(ctx, q, map[string]any{
		"a": "g",
		"g": 1,
		"n": item.ID,
	})
	if err != nil {
		return NodeItem{}, err
	}
	var res rpcGetFileResponse
	if err := json.Unmarshal(list[0], &res); err != nil {
		return NodeItem{}, fmt.Errorf("%w: decode folder file response: %v", ErrAPIError, err)
	}
	item.DownloadURL = res.URL
	if res.Size > 0 {
		item.Size = res.Size
	}
	return item, nil
}

type rpcFolderNode struct {
	Handle string `json:"h"`
	Parent string `json:"p"`
	Type   int    `json:"t"` // 0 = file, 1 = folder
	Attr   string `json:"a"`
	Key    string `json:"k"`
	Size   int64  `json:"s"`
}

type rpcFolderResponse struct {
	Nodes []rpcFolderNode `json:"f"`
}

// ListFolder fetches and decrypts all files and subfolders in a public Mega folder share.
func (c *Client) ListFolder(ctx context.Context, ref ShareRef) ([]NodeItem, error) {
	if ref.Kind != "folder" || ref.ID == "" {
		return nil, fmt.Errorf("%w: expected folder share ref", ErrInvalidShareURL)
	}
	masterKey, err := DecodeBase64URL(ref.Key)
	if err != nil || len(masterKey) != 16 {
		return nil, fmt.Errorf("%w: folder key must decode to 16 bytes", ErrInvalidKey)
	}

	q := url.Values{}
	q.Set("n", ref.ID)
	list, err := c.callRPC(ctx, q, map[string]any{
		"a": "f",
		"c": 1,
		"r": 1,
	})
	if err != nil {
		return nil, err
	}
	var res rpcFolderResponse
	if err := json.Unmarshal(list[0], &res); err != nil {
		return nil, fmt.Errorf("%w: decode folder response: %v", ErrAPIError, err)
	}

	nodesByID := make(map[string]NodeItem, len(res.Nodes))
	order := make([]string, 0, len(res.Nodes))

	for _, raw := range res.Nodes {
		if raw.Type != 0 && raw.Type != 1 {
			continue
		}
		decKey, err := DecryptNodeKeyECB(raw.Key, masterKey)
		if err != nil {
			return nil, fmt.Errorf("mega: node %s key: %w", raw.Handle, err)
		}
		var aesKey []byte
		var packedB64 string
		if raw.Type == 1 {
			if len(decKey) < 16 {
				return nil, fmt.Errorf("%w: folder node %s key too short", ErrInvalidKey, raw.Handle)
			}
			aesKey = decKey[:16]
		} else {
			if len(decKey) != 32 {
				return nil, fmt.Errorf("%w: file node %s key must be 32 bytes", ErrInvalidKey, raw.Handle)
			}
			packedB64 = EncodeBase64URL(decKey)
			fk, err := FoldFileKey(packedB64)
			if err != nil {
				return nil, err
			}
			aesKey = fk.AESKey
		}

		attrs, err := DecryptAttributes(raw.Attr, aesKey)
		if err != nil {
			return nil, fmt.Errorf("mega: node %s attrs: %w", raw.Handle, err)
		}
		name := strings.TrimSpace(attrs.Name)
		if name == "" {
			name = raw.Handle
		}
		item := NodeItem{
			ID:       raw.Handle,
			ParentID: raw.Parent,
			Name:     name,
			IsDir:    raw.Type == 1,
			Size:     raw.Size,
		}
		if !item.IsDir {
			item.PackedKey = packedB64
			item.ChecksumSpec = engine.ChecksumSpec{
				Algorithm: engine.AlgoMegaAESCTMAC,
				MegaKey:   packedB64,
			}
		}
		nodesByID[item.ID] = item
		order = append(order, item.ID)
	}

	// Build hierarchical relative paths safely (guarding against parent cycles).
	resolvePath := func(id string) string {
		parts := make([]string, 0, 8)
		seen := make(map[string]bool)
		curr := id
		for curr != "" && !seen[curr] {
			seen[curr] = true
			n, ok := nodesByID[curr]
			if !ok {
				break
			}
			parts = append(parts, n.Name)
			curr = n.ParentID
		}
		for i, j := 0, len(parts)-1; i < j; i, j = i+1, j-1 {
			parts[i], parts[j] = parts[j], parts[i]
		}
		return path.Clean(strings.Join(parts, "/"))
	}

	items := make([]NodeItem, 0, len(order))
	for _, id := range order {
		item := nodesByID[id]
		item.Path = resolvePath(id)
		items = append(items, item)
	}
	sort.Slice(items, func(i, j int) bool {
		return items[i].Path < items[j].Path
	})
	return items, nil
}

// SearchFolder lists a public Mega folder share and returns items matching keyword (case-insensitive).
func (c *Client) SearchFolder(ctx context.Context, ref ShareRef, keyword string) ([]NodeItem, error) {
	items, err := c.ListFolder(ctx, ref)
	if err != nil {
		return nil, err
	}
	kw := strings.ToLower(strings.TrimSpace(keyword))
	if kw == "" {
		return items, nil
	}
	matched := make([]NodeItem, 0)
	for _, item := range items {
		if strings.Contains(strings.ToLower(item.Name), kw) ||
			strings.Contains(strings.ToLower(item.Path), kw) {
			matched = append(matched, item)
		}
	}
	return matched, nil
}

// DownloadAndDecrypt downloads an encrypted Mega file stream and runs engine.VerifyFile
// with `mega-aes-ctr-mac` for streaming AES-128-CTR decryption and CBC-MAC authentication.
// onProgress, if set, receives the bytes written so far.
func (c *Client) DownloadAndDecrypt(ctx context.Context, item NodeItem, dstPath string, onProgress func(int64)) (engine.ChecksumResult, error) {
	if item.IsDir || strings.TrimSpace(item.DownloadURL) == "" || strings.TrimSpace(item.PackedKey) == "" {
		return engine.ChecksumResult{}, fmt.Errorf("%w: item missing download URL or decryption key", ErrInvalidShareURL)
	}
	if err := os.MkdirAll(filepath.Dir(dstPath), 0o700); err != nil {
		return engine.ChecksumResult{}, err
	}

	// The client's time limit covers the whole body, so a large file needs one for silence instead.
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	stalled := time.AfterFunc(stallTimeout, func() { cancel(errStalled) })
	defer stalled.Stop()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, item.DownloadURL, nil)
	if err != nil {
		return engine.ChecksumResult{}, err
	}
	transfer := *c.HTTPClient
	transfer.Timeout = 0
	resp, err := transfer.Do(req)
	if err != nil {
		return engine.ChecksumResult{}, fmt.Errorf("mega: download failed: %w", cmp.Or(context.Cause(ctx), err))
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return engine.ChecksumResult{}, fmt.Errorf("%w: download HTTP %d", ErrAPIError, resp.StatusCode)
	}

	encTmp, err := os.CreateTemp(filepath.Dir(dstPath), ".mega-enc-*.tmp")
	if err != nil {
		return engine.ChecksumResult{}, err
	}
	encTmpPath := encTmp.Name()
	defer os.Remove(encTmpPath)

	if _, err := io.Copy(encTmp, &progressReader{r: resp.Body, report: onProgress, stalled: stalled}); err != nil {
		_ = encTmp.Close()
		return engine.ChecksumResult{}, fmt.Errorf("mega: download failed: %w", cmp.Or(context.Cause(ctx), err))
	}
	if err := encTmp.Close(); err != nil {
		return engine.ChecksumResult{}, err
	}

	spec := engine.ChecksumSpec{
		Algorithm:         engine.AlgoMegaAESCTMAC,
		MegaKey:           item.PackedKey,
		DecryptOutputPath: dstPath,
	}
	return engine.VerifyFile(encTmpPath, spec)
}

const stallTimeout = time.Minute

var errStalled = errors.New("Mega sent nothing for a minute")

// progressReader reports the running byte count at most five times a second.
type progressReader struct {
	r       io.Reader
	n       int64
	last    time.Time
	report  func(int64)
	stalled *time.Timer
}

func (p *progressReader) Read(b []byte) (int, error) {
	n, err := p.r.Read(b)
	if n > 0 {
		p.stalled.Reset(stallTimeout)
	}
	p.n += int64(n)
	if p.report != nil && time.Since(p.last) >= 200*time.Millisecond {
		p.last = time.Now()
		p.report(p.n)
	}
	return n, err
}
