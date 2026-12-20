// Package torrent implements a 100% clean-room MIT BitTorrent / Magnet /
// .torrent / thunder:// provider with bencode parsing, file-tree selection,
// SHA-1 piece verification, strict private-torrent isolation, no-seeding
// enforcement, and BEP-3 HTTP tracker + TCP peer-wire downloading.
package torrent

import (
	"bytes"
	"errors"
	"fmt"
	"sort"
	"strconv"
)

var (
	ErrInvalidBencode = errors.New("torrent: invalid bencode")
)

const maxBencodeDepth = 64

// DecodeBencode decodes a single bencoded value into Go primitives:
//   - int64 for integers
//   - string for byte strings (preserving raw bytes)
//   - []any for lists
//   - map[string]any for dictionaries
func DecodeBencode(data []byte) (any, error) {
	val, next, err := decodeAt(data, 0, 0)
	if err != nil {
		return nil, err
	}
	if next != len(data) {
		return nil, fmt.Errorf("%w: trailing %d bytes", ErrInvalidBencode, len(data)-next)
	}
	return val, nil
}

// ExtractRawInfoDict returns the exact unmodified bencoded byte slice of the
// top-level "info" dictionary in a .torrent file so SHA-1/SHA-256 infohashes
// are computed without re-encoding drift.
func ExtractRawInfoDict(data []byte) ([]byte, error) {
	if len(data) < 2 || data[0] != 'd' {
		return nil, fmt.Errorf("%w: top-level value is not a dictionary", ErrInvalidBencode)
	}
	pos := 1
	for pos < len(data) && data[pos] != 'e' {
		keyVal, nextPos, err := decodeString(data, pos)
		if err != nil {
			return nil, err
		}
		valStart := nextPos
		_, valEnd, err := decodeAt(data, valStart, 1)
		if err != nil {
			return nil, err
		}
		if keyVal == "info" {
			if data[valStart] != 'd' {
				return nil, fmt.Errorf("%w: info value is not a dictionary", ErrInvalidBencode)
			}
			out := make([]byte, valEnd-valStart)
			copy(out, data[valStart:valEnd])
			return out, nil
		}
		pos = valEnd
	}
	return nil, fmt.Errorf("%w: missing info dictionary", ErrInvalidBencode)
}

func decodeAt(data []byte, pos int, depth int) (any, int, error) {
	if depth > maxBencodeDepth {
		return nil, pos, fmt.Errorf("%w: nesting depth exceeded", ErrInvalidBencode)
	}
	if pos >= len(data) {
		return nil, pos, fmt.Errorf("%w: unexpected EOF at %d", ErrInvalidBencode, pos)
	}
	switch data[pos] {
	case 'i':
		return decodeInt(data, pos)
	case 'l':
		return decodeList(data, pos, depth+1)
	case 'd':
		return decodeDict(data, pos, depth+1)
	default:
		if data[pos] >= '0' && data[pos] <= '9' {
			return decodeString(data, pos)
		}
		return nil, pos, fmt.Errorf("%w: unexpected byte %q at %d", ErrInvalidBencode, data[pos], pos)
	}
}

func decodeInt(data []byte, pos int) (int64, int, error) {
	end := bytes.IndexByte(data[pos+1:], 'e')
	if end < 0 {
		return 0, pos, fmt.Errorf("%w: unterminated integer", ErrInvalidBencode)
	}
	raw := string(data[pos+1 : pos+1+end])
	if len(raw) == 0 || raw == "-0" || (len(raw) > 1 && raw[0] == '0') || (len(raw) > 2 && raw[0] == '-' && raw[1] == '0') {
		return 0, pos, fmt.Errorf("%w: invalid integer %q", ErrInvalidBencode, raw)
	}
	n, err := strconv.ParseInt(raw, 10, 64)
	if err != nil {
		return 0, pos, fmt.Errorf("%w: parse int %q: %v", ErrInvalidBencode, raw, err)
	}
	return n, pos + 1 + end + 1, nil
}

func decodeString(data []byte, pos int) (string, int, error) {
	colon := bytes.IndexByte(data[pos:], ':')
	if colon <= 0 {
		return "", pos, fmt.Errorf("%w: missing string length colon", ErrInvalidBencode)
	}
	lenStr := string(data[pos : pos+colon])
	n, err := strconv.Atoi(lenStr)
	if err != nil || n < 0 {
		return "", pos, fmt.Errorf("%w: invalid string length %q", ErrInvalidBencode, lenStr)
	}
	start := pos + colon + 1
	end := start + n
	if end > len(data) || end < start {
		return "", pos, fmt.Errorf("%w: string exceeds input bounds", ErrInvalidBencode)
	}
	return string(data[start:end]), end, nil
}

func decodeList(data []byte, pos int, depth int) ([]any, int, error) {
	pos++ // skip 'l'
	var list []any
	for pos < len(data) && data[pos] != 'e' {
		v, next, err := decodeAt(data, pos, depth)
		if err != nil {
			return nil, pos, err
		}
		list = append(list, v)
		pos = next
	}
	if pos >= len(data) || data[pos] != 'e' {
		return nil, pos, fmt.Errorf("%w: unterminated list", ErrInvalidBencode)
	}
	return list, pos + 1, nil
}

func decodeDict(data []byte, pos int, depth int) (map[string]any, int, error) {
	pos++ // skip 'd'
	dict := make(map[string]any)
	for pos < len(data) && data[pos] != 'e' {
		k, next, err := decodeString(data, pos)
		if err != nil {
			return nil, pos, err
		}
		v, next2, err := decodeAt(data, next, depth)
		if err != nil {
			return nil, next, err
		}
		dict[k] = v
		pos = next2
	}
	if pos >= len(data) || data[pos] != 'e' {
		return nil, pos, fmt.Errorf("%w: unterminated dict", ErrInvalidBencode)
	}
	return dict, pos + 1, nil
}

// EncodeBencode encodes Go primitives (int, int64, string, []byte, []any, map[string]any)
// into canonical BEP-3 bencode (with dictionary keys sorted lexicographically).
func EncodeBencode(v any) ([]byte, error) {
	var buf bytes.Buffer
	if err := encodeInto(&buf, v); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func encodeInto(buf *bytes.Buffer, v any) error {
	switch x := v.(type) {
	case int:
		buf.WriteByte('i')
		buf.WriteString(strconv.Itoa(x))
		buf.WriteByte('e')
	case int64:
		buf.WriteByte('i')
		buf.WriteString(strconv.FormatInt(x, 10))
		buf.WriteByte('e')
	case string:
		buf.WriteString(strconv.Itoa(len(x)))
		buf.WriteByte(':')
		buf.WriteString(x)
	case []byte:
		buf.WriteString(strconv.Itoa(len(x)))
		buf.WriteByte(':')
		buf.Write(x)
	case []any:
		buf.WriteByte('l')
		for _, item := range x {
			if err := encodeInto(buf, item); err != nil {
				return err
			}
		}
		buf.WriteByte('e')
	case []string:
		buf.WriteByte('l')
		for _, item := range x {
			if err := encodeInto(buf, item); err != nil {
				return err
			}
		}
		buf.WriteByte('e')
	case map[string]any:
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		buf.WriteByte('d')
		for _, k := range keys {
			buf.WriteString(strconv.Itoa(len(k)))
			buf.WriteByte(':')
			buf.WriteString(k)
			if err := encodeInto(buf, x[k]); err != nil {
				return err
			}
		}
		buf.WriteByte('e')
	default:
		return fmt.Errorf("%w: unsupported value type %T", ErrInvalidBencode, v)
	}
	return nil
}
