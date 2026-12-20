// Package share detects and normalizes cloud-drive share links, magnet URIs,
// .torrent links/paths, bare infohashes, Thunder URIs, and Telegram links.
package share

import (
	"encoding/base32"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"net/url"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

// Provider identifies the detected transfer/share source.
type Provider string

const (
	ProviderBaidu    Provider = "baidu"
	ProviderQuark    Provider = "quark"
	Provider123Pan   Provider = "123pan"
	ProviderMega     Provider = "mega"
	ProviderPikPak   Provider = "pikpak"
	ProviderMagnet   Provider = "magnet"
	ProviderTorrent  Provider = "torrent"
	ProviderThunder  Provider = "thunder"
	ProviderTelegram Provider = "telegram"
	ProviderHTTP     Provider = "http"
	ProviderUnknown  Provider = "unknown"
)

var (
	ErrEmptyInput     = errors.New("share: empty input")
	ErrInvalidThunder = errors.New("share: invalid thunder URI")
	ErrUnsupported    = errors.New("share: unsupported link")
)

// DetectedLink holds structured metadata parsed from a raw link or share message.
type DetectedLink struct {
	Provider         Provider          `json:"provider"`
	Kind             string            `json:"kind"`
	RawInput         string            `json:"raw_input"`
	URL              string            `json:"url"`
	OriginalURL      string            `json:"original_url,omitempty"`
	DecodedFrom      string            `json:"decoded_from,omitempty"`
	ShareID          string            `json:"share_id,omitempty"`
	Passcode         string            `json:"passcode,omitempty"`
	InfoHash         string            `json:"infohash,omitempty"`
	InfoHashV2       string            `json:"infohash_v2,omitempty"`
	DisplayName      string            `json:"display_name,omitempty"`
	Trackers         []string          `json:"trackers,omitempty"`
	WebSeeds         []string          `json:"web_seeds,omitempty"`
	MessageID        int64             `json:"message_id,omitempty"`
	IsPrivateChannel bool              `json:"is_private_channel,omitempty"`
	Extra            map[string]string `json:"extra,omitempty"`
}

var (
	urlTokenRe = regexp.MustCompile(`(?i)(?:https?://|magnet:\?|thunder://|file://)[^\s"'<>]+`)

	// Passcode patterns commonly embedded in Chinese/English pan share text.
	passcodeTextRe = regexp.MustCompile(`(?i)(?:提取码|提取密码|访问码|密码|口令|passcode|pwd|code)\s*[:：=是为]?\s*([A-Za-z0-9]{4,8})\b`)

	// Bare 40-char SHA-1 hex infohash (exact token).
	bareHex40Re = regexp.MustCompile(`(?i)^[0-9a-f]{40}$`)

	// Bare 32-char Base32 infohash (RFC 4648 A-Z2-7).
	bareBase32Re = regexp.MustCompile(`(?i)^[A-Z2-7]{32}$`)

	// Exact 40-char hex infohash in text (not part of a longer hex string).
	embeddedHex40Re = regexp.MustCompile(`(?i)(?:^|[^0-9a-fA-F])([0-9a-fA-F]{40})(?:$|[^0-9a-fA-F])`)

	// Local .torrent file path pattern.
	localTorrentRe = regexp.MustCompile(`(?i)^(?:/|\.{1,2}/|[A-Za-z]:\\).+\.torrent$`)

	hex40Re  = regexp.MustCompile(`(?i)^[0-9a-f]{40}$`)
	hex64Re  = regexp.MustCompile(`(?i)^[0-9a-f]{64}$`)
	base32Re = regexp.MustCompile(`(?i)^[A-Z2-7]{32}$`)
)

// DecodeThunder decodes a thunder://<base64> URI by Base64-decoding the payload
// and stripping the mandatory "AA" prefix and "ZZ" suffix.
func DecodeThunder(uri string) (string, error) {
	trimmed := strings.TrimSpace(uri)
	lower := strings.ToLower(trimmed)
	if !strings.HasPrefix(lower, "thunder://") {
		return "", fmt.Errorf("%w: missing thunder:// scheme", ErrInvalidThunder)
	}
	payload := strings.TrimSpace(trimmed[len("thunder://"):])
	payload = strings.TrimRight(payload, "/")
	if payload == "" {
		return "", fmt.Errorf("%w: empty payload", ErrInvalidThunder)
	}

	raw, err := decodeBase64Flexible(payload)
	if err != nil {
		return "", fmt.Errorf("%w: base64 decode: %v", ErrInvalidThunder, err)
	}
	decoded := string(raw)
	if len(decoded) < 5 || !strings.HasPrefix(decoded, "AA") || !strings.HasSuffix(decoded, "ZZ") {
		return "", fmt.Errorf("%w: missing AA...ZZ envelope", ErrInvalidThunder)
	}
	inner := strings.TrimSpace(decoded[2 : len(decoded)-2])
	if inner == "" {
		return "", fmt.Errorf("%w: empty inner URL", ErrInvalidThunder)
	}
	return inner, nil
}

func decodeBase64Flexible(s string) ([]byte, error) {
	// Strip whitespace that sometimes wraps pasted thunder links.
	clean := strings.Map(func(r rune) rune {
		if r == '\r' || r == '\n' || r == ' ' || r == '\t' {
			return -1
		}
		return r
	}, s)
	if out, err := base64.StdEncoding.DecodeString(clean); err == nil {
		return out, nil
	}
	if out, err := base64.RawStdEncoding.DecodeString(strings.TrimRight(clean, "=")); err == nil {
		return out, nil
	}
	if out, err := base64.URLEncoding.DecodeString(clean); err == nil {
		return out, nil
	}
	return base64.RawURLEncoding.DecodeString(strings.TrimRight(clean, "="))
}

// ExtractPasscode extracts a share passcode from either query parameters in rawURL
// or surrounding share text (e.g. "提取码: ab12").
func ExtractPasscode(text, rawURL string) string {
	if rawURL != "" {
		if u, err := url.Parse(rawURL); err == nil {
			q := u.Query()
			for _, key := range []string{"pwd", "passcode", "code", "password", "extraction_code"} {
				if v := strings.TrimSpace(q.Get(key)); v != "" {
					return v
				}
			}
		}
	}
	if text != "" {
		if m := passcodeTextRe.FindStringSubmatch(text); len(m) == 2 {
			return strings.TrimSpace(m[1])
		}
	}
	return ""
}

// Detect inspects a single link or pasted share message and returns the primary detected link.
func Detect(input string) (DetectedLink, error) {
	trimmed := strings.TrimSpace(input)
	if trimmed == "" {
		return DetectedLink{}, ErrEmptyInput
	}

	// 1. Direct thunder:// URI (may appear alone or inside text).
	if token := firstURLToken(trimmed); token != "" {
		return detectTokenWithContext(token, trimmed)
	}

	// 2. Local .torrent path.
	if localTorrentRe.MatchString(trimmed) || strings.HasSuffix(strings.ToLower(trimmed), ".torrent") {
		cleanPath := filepath.Clean(trimmed)
		return DetectedLink{
			Provider:    ProviderTorrent,
			Kind:        "torrent",
			RawInput:    input,
			URL:         cleanPath,
			DisplayName: filepath.Base(cleanPath),
			Extra:       map[string]string{"local_file": "true"},
		}, nil
	}

	// 3. Bare 40-char hex infohash (exact string).
	if bareHex40Re.MatchString(trimmed) {
		h := strings.ToLower(trimmed)
		return DetectedLink{
			Provider:    ProviderMagnet,
			Kind:        "magnet",
			RawInput:    input,
			URL:         "magnet:?xt=urn:btih:" + h,
			OriginalURL: trimmed,
			DecodedFrom: "bare_infohash",
			InfoHash:    h,
		}, nil
	}

	// 4. Bare 32-char Base32 infohash (exact string).
	if bareBase32Re.MatchString(trimmed) {
		if hexHash, err := base32InfoHashToHex(trimmed); err == nil {
			return DetectedLink{
				Provider:    ProviderMagnet,
				Kind:        "magnet",
				RawInput:    input,
				URL:         "magnet:?xt=urn:btih:" + hexHash,
				OriginalURL: trimmed,
				DecodedFrom: "bare_infohash_base32",
				InfoHash:    hexHash,
			}, nil
		}
	}

	// 5. Embedded bare 40-char hex infohash inside text.
	if m := embeddedHex40Re.FindStringSubmatch(trimmed); len(m) == 2 {
		h := strings.ToLower(m[1])
		return DetectedLink{
			Provider:    ProviderMagnet,
			Kind:        "magnet",
			RawInput:    input,
			URL:         "magnet:?xt=urn:btih:" + h,
			OriginalURL: m[1],
			DecodedFrom: "bare_infohash",
			InfoHash:    h,
		}, nil
	}

	return DetectedLink{
		Provider: ProviderUnknown,
		Kind:     "unknown",
		RawInput: input,
		URL:      trimmed,
	}, ErrUnsupported
}

// DetectAll scans multi-line text and returns all recognized links (deduplicated by canonical URL).
func DetectAll(text string) []DetectedLink {
	trimmed := strings.TrimSpace(text)
	if trimmed == "" {
		return nil
	}
	tokens := urlTokenRe.FindAllString(trimmed, -1)
	seen := make(map[string]struct{})
	var results []DetectedLink
	for _, rawTok := range tokens {
		tok := trimTrailingPunctuation(rawTok)
		if tok == "" {
			continue
		}
		det, err := detectTokenWithContext(tok, trimmed)
		if err != nil {
			continue
		}
		if _, dup := seen[det.URL]; dup {
			continue
		}
		seen[det.URL] = struct{}{}
		results = append(results, det)
	}
	if len(results) == 0 {
		if det, err := Detect(trimmed); err == nil {
			results = append(results, det)
		}
	}
	return results
}

func firstURLToken(text string) string {
	tok := urlTokenRe.FindString(text)
	return trimTrailingPunctuation(tok)
}

func trimTrailingPunctuation(s string) string {
	return strings.TrimRight(s, ".,;!?)]}。，；！？】）》\"'")
}

func detectTokenWithContext(token, fullContext string) (DetectedLink, error) {
	lower := strings.ToLower(token)

	// Handle thunder:// by decoding and recursively classifying the inner URL.
	if strings.HasPrefix(lower, "thunder://") {
		inner, err := DecodeThunder(token)
		if err != nil {
			return DetectedLink{
				Provider: ProviderThunder,
				Kind:     "thunder",
				RawInput: fullContext,
				URL:      token,
			}, err
		}
		det, err := detectTokenWithContext(inner, fullContext)
		if err != nil {
			return DetectedLink{
				Provider:    ProviderThunder,
				Kind:        "thunder",
				RawInput:    fullContext,
				URL:         inner,
				OriginalURL: token,
				DecodedFrom: "thunder",
			}, nil
		}
		det.RawInput = fullContext
		det.OriginalURL = token
		det.DecodedFrom = "thunder"
		return det, nil
	}

	// Magnet URI.
	if strings.HasPrefix(lower, "magnet:?") {
		return parseMagnetLink(token, fullContext)
	}

	// file:// .torrent URI.
	if strings.HasPrefix(lower, "file://") {
		u, err := url.Parse(token)
		if err == nil && strings.HasSuffix(strings.ToLower(u.Path), ".torrent") {
			return DetectedLink{
				Provider:    ProviderTorrent,
				Kind:        "torrent",
				RawInput:    fullContext,
				URL:         u.Path,
				OriginalURL: token,
				DisplayName: filepath.Base(u.Path),
				Extra:       map[string]string{"local_file": "true"},
			}, nil
		}
	}

	u, err := url.Parse(token)
	if err != nil || u.Host == "" {
		return DetectedLink{
			Provider: ProviderUnknown,
			Kind:     "unknown",
			RawInput: fullContext,
			URL:      token,
		}, ErrUnsupported
	}

	host := strings.ToLower(u.Hostname())
	path := u.Path
	passcode := ExtractPasscode(fullContext, token)

	// 1. Baidu Pan.
	if host == "pan.baidu.com" || host == "yun.baidu.com" {
		shareID := ""
		if strings.HasPrefix(path, "/s/") {
			shareID = strings.Trim(strings.TrimPrefix(path, "/s/"), "/")
		} else if strings.HasPrefix(path, "/share/init") {
			shareID = strings.TrimSpace(u.Query().Get("surl"))
		}
		if shareID != "" {
			return DetectedLink{
				Provider: ProviderBaidu,
				Kind:     "cloud_share",
				RawInput: fullContext,
				URL:      stripQueryKey(u, "pwd"),
				ShareID:  shareID,
				Passcode: passcode,
			}, nil
		}
	}

	// 2. Quark Pan.
	if host == "pan.quark.cn" || host == "drive.quark.cn" {
		if strings.HasPrefix(path, "/s/") {
			shareID := strings.Trim(strings.TrimPrefix(path, "/s/"), "/")
			if idx := strings.IndexByte(shareID, '/'); idx >= 0 {
				shareID = shareID[:idx]
			}
			return DetectedLink{
				Provider: ProviderQuark,
				Kind:     "cloud_share",
				RawInput: fullContext,
				URL:      stripQueryKey(u, "pwd"),
				ShareID:  shareID,
				Passcode: passcode,
			}, nil
		}
	}

	// 3. 123Pan (multiple official share domains).
	if is123PanHost(host) && strings.HasPrefix(path, "/s/") {
		shareID := strings.Trim(strings.TrimPrefix(path, "/s/"), "/")
		shareID = strings.TrimSuffix(shareID, ".html")
		return DetectedLink{
			Provider: Provider123Pan,
			Kind:     "cloud_share",
			RawInput: fullContext,
			URL:      stripQueryKey(u, "pwd"),
			ShareID:  shareID,
			Passcode: passcode,
		}, nil
	}

	// 4. Mega (new /file/<id>#<key>, /folder/<id>#<key>, legacy /#!<id>!<key>, /#F!<id>!<key>).
	if host == "mega.nz" || host == "www.mega.nz" || host == "mega.co.nz" || host == "www.mega.co.nz" {
		if det, ok := parseMegaURL(u, token, fullContext); ok {
			return det, nil
		}
	}

	// 5. PikPak.
	if host == "mypikpak.com" || host == "www.mypikpak.com" || host == "pikpak.me" || host == "www.pikpak.me" {
		if strings.HasPrefix(path, "/s/") {
			shareID := strings.Trim(strings.TrimPrefix(path, "/s/"), "/")
			if idx := strings.IndexByte(shareID, '/'); idx >= 0 {
				shareID = shareID[:idx]
			}
			return DetectedLink{
				Provider: ProviderPikPak,
				Kind:     "cloud_share",
				RawInput: fullContext,
				URL:      stripQueryKey(u, "pwd"),
				ShareID:  shareID,
				Passcode: passcode,
			}, nil
		}
	}

	// 6. Telegram (t.me, telegram.me, telegram.dog).
	if host == "t.me" || host == "www.t.me" || host == "telegram.me" || host == "telegram.dog" {
		if det, ok := parseTelegramURL(u, token, fullContext); ok {
			return det, nil
		}
	}

	// 7. Remote .torrent URL.
	if strings.HasSuffix(strings.ToLower(path), ".torrent") {
		return DetectedLink{
			Provider:    ProviderTorrent,
			Kind:        "torrent",
			RawInput:    fullContext,
			URL:         token,
			DisplayName: filepath.Base(path),
			Extra:       map[string]string{"local_file": "false"},
		}, nil
	}

	// 8. Generic HTTP/HTTPS link.
	if u.Scheme == "http" || u.Scheme == "https" {
		return DetectedLink{
			Provider: ProviderHTTP,
			Kind:     "http",
			RawInput: fullContext,
			URL:      token,
		}, nil
	}

	return DetectedLink{
		Provider: ProviderUnknown,
		Kind:     "unknown",
		RawInput: fullContext,
		URL:      token,
	}, ErrUnsupported
}

func is123PanHost(host string) bool {
	switch host {
	case "123pan.com", "www.123pan.com",
		"123pan.cn", "www.123pan.cn",
		"123684.com", "www.123684.com",
		"123865.com", "www.123865.com",
		"123912.com", "www.123912.com",
		"123pan.net", "www.123pan.net":
		return true
	default:
		return false
	}
}

func parseMegaURL(u *url.URL, rawURL, fullContext string) (DetectedLink, bool) {
	path := strings.Trim(u.Path, "/")
	frag := u.Fragment
	extra := map[string]string{}

	// Modern format: /file/<id>#<key> or /folder/<id>#<key>
	if strings.HasPrefix(path, "file/") || strings.HasPrefix(path, "folder/") {
		parts := strings.Split(path, "/")
		if len(parts) >= 2 && parts[1] != "" {
			extra["mega_type"] = parts[0]
			key := frag
			if idx := strings.IndexByte(key, '/'); idx >= 0 {
				extra["subpath"] = key[idx+1:]
				key = key[:idx]
			}
			return DetectedLink{
				Provider: ProviderMega,
				Kind:     "cloud_share",
				RawInput: fullContext,
				URL:      rawURL,
				ShareID:  parts[1],
				Passcode: key,
				Extra:    extra,
			}, true
		}
	}

	// Legacy format: /#!<id>!<key> or /#F!<id>!<key>
	if strings.HasPrefix(frag, "!") || strings.HasPrefix(frag, "F!") {
		kind := "file"
		rest := frag
		if strings.HasPrefix(rest, "F!") {
			kind = "folder"
			rest = strings.TrimPrefix(rest, "F!")
		} else {
			rest = strings.TrimPrefix(rest, "!")
		}
		parts := strings.SplitN(rest, "!", 2)
		if len(parts) >= 1 && parts[0] != "" {
			key := ""
			if len(parts) == 2 {
				key = parts[1]
			}
			extra["mega_type"] = kind
			return DetectedLink{
				Provider: ProviderMega,
				Kind:     "cloud_share",
				RawInput: fullContext,
				URL:      rawURL,
				ShareID:  parts[0],
				Passcode: key,
				Extra:    extra,
			}, true
		}
	}
	return DetectedLink{}, false
}

func parseTelegramURL(u *url.URL, rawURL, fullContext string) (DetectedLink, bool) {
	parts := splitPathNonEmpty(u.Path)
	if len(parts) == 0 {
		return DetectedLink{}, false
	}

	det := DetectedLink{
		Provider: ProviderTelegram,
		Kind:     "telegram",
		RawInput: fullContext,
		URL:      rawURL,
		Extra:    map[string]string{},
	}

	// Private channel/supergroup: t.me/c/<chat_id>/<msg_id> or t.me/c/<chat_id>/<topic>/<msg_id>
	if parts[0] == "c" && len(parts) >= 3 {
		det.IsPrivateChannel = true
		det.ShareID = parts[1]
		if id, err := strconv.ParseInt(parts[len(parts)-1], 10, 64); err == nil {
			det.MessageID = id
		}
		if len(parts) == 4 {
			det.Extra["topic_id"] = parts[2]
		}
		return det, true
	}

	// Public preview format: t.me/s/<channel>/<msg_id>
	if parts[0] == "s" && len(parts) >= 2 {
		det.ShareID = parts[1]
		if len(parts) >= 3 {
			if id, err := strconv.ParseInt(parts[2], 10, 64); err == nil {
				det.MessageID = id
			}
		}
		return det, true
	}

	// Standard public channel/message: t.me/<channel>/<msg_id> or t.me/<channel>
	det.ShareID = parts[0]
	if len(parts) >= 2 {
		if id, err := strconv.ParseInt(parts[len(parts)-1], 10, 64); err == nil {
			det.MessageID = id
		}
		if len(parts) == 3 {
			det.Extra["topic_id"] = parts[1]
		}
	}
	return det, true
}

func parseMagnetLink(rawMagnet, fullContext string) (DetectedLink, error) {
	u, err := url.Parse(rawMagnet)
	if err != nil {
		return DetectedLink{}, fmt.Errorf("share: invalid magnet URI: %w", err)
	}
	q := u.Query()
	xts := q["xt"]
	var v1, v2 string
	for _, xt := range xts {
		lowerXT := strings.ToLower(strings.TrimSpace(xt))
		switch {
		case strings.HasPrefix(lowerXT, "urn:btih:"):
			hash := strings.TrimSpace(xt[len("urn:btih:"):])
			if hex40Re.MatchString(hash) {
				v1 = strings.ToLower(hash)
			} else if base32Re.MatchString(hash) {
				if converted, err := base32InfoHashToHex(hash); err == nil {
					v1 = converted
				}
			}
		case strings.HasPrefix(lowerXT, "urn:btmh:"):
			// BEP-52 multihash: 1220 + 64 hex chars (SHA-256).
			mh := strings.ToLower(strings.TrimSpace(xt[len("urn:btmh:"):]))
			if strings.HasPrefix(mh, "1220") && hex64Re.MatchString(mh[4:]) {
				v2 = mh[4:]
			} else if hex64Re.MatchString(mh) {
				v2 = mh
			}
		}
	}
	if v1 == "" && v2 == "" {
		return DetectedLink{}, fmt.Errorf("share: magnet URI missing valid btih/btmh infohash")
	}

	trackers := dedupeStrings(q["tr"])
	webSeeds := dedupeStrings(q["ws"])
	dn := strings.TrimSpace(q.Get("dn"))

	return DetectedLink{
		Provider:    ProviderMagnet,
		Kind:        "magnet",
		RawInput:    fullContext,
		URL:         rawMagnet,
		InfoHash:    v1,
		InfoHashV2:  v2,
		DisplayName: dn,
		Trackers:    trackers,
		WebSeeds:    webSeeds,
	}, nil
}

func base32InfoHashToHex(b32 string) (string, error) {
	raw, err := base32.StdEncoding.WithPadding(base32.NoPadding).DecodeString(strings.ToUpper(strings.TrimSpace(b32)))
	if err != nil {
		return "", err
	}
	if len(raw) != 20 {
		return "", fmt.Errorf("expected 20 bytes from base32 infohash, got %d", len(raw))
	}
	return hex.EncodeToString(raw), nil
}

func stripQueryKey(u *url.URL, key string) string {
	cp := *u
	q := cp.Query()
	q.Del(key)
	cp.RawQuery = q.Encode()
	return cp.String()
}

func splitPathNonEmpty(p string) []string {
	raw := strings.Split(strings.Trim(p, "/"), "/")
	var out []string
	for _, s := range raw {
		if s != "" {
			out = append(out, s)
		}
	}
	return out
}

func dedupeStrings(in []string) []string {
	if len(in) == 0 {
		return nil
	}
	seen := make(map[string]struct{}, len(in))
	out := make([]string, 0, len(in))
	for _, s := range in {
		s = strings.TrimSpace(s)
		if s == "" {
			continue
		}
		if _, ok := seen[s]; ok {
			continue
		}
		seen[s] = struct{}{}
		out = append(out, s)
	}
	return out
}
