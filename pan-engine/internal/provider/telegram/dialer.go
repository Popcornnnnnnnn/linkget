// Package telegram implements a Clean-Room MIT read-only Telegram media provider
// with strict IPv4-only dialing (direct, HTTP CONNECT, SOCKS5), QR/phone/2FA login
// state machine, FLOOD_WAIT backoff, and multi-lane resumable chunk downloading.
package telegram

import (
	"bufio"
	"context"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

var (
	// ErrIPv6Disabled is returned when a target or proxy resolves/points only to IPv6.
	ErrIPv6Disabled = errors.New("telegram: IPv6 dialing is disabled; IPv4-only transport enforced")
	// ErrProxyDial indicates proxy handshake or tunnel establishment failure.
	ErrProxyDial = errors.New("telegram: proxy dial failed")
)

// DialConfig configures the IPv4-only transport dialer.
type DialConfig struct {
	ProxyURL string
	Timeout  time.Duration
}

// IPv4Dialer establishes TCP4-only connections directly or through HTTP CONNECT / SOCKS5 proxies.
type IPv4Dialer struct {
	ProxyURL string
	Timeout  time.Duration
}

// NewIPv4Dialer creates a dialer that strictly enforces IPv4-only connections.
func NewIPv4Dialer(cfg DialConfig) *IPv4Dialer {
	timeout := cfg.Timeout
	if timeout <= 0 {
		timeout = 15 * time.Second
	}
	return &IPv4Dialer{
		ProxyURL: strings.TrimSpace(cfg.ProxyURL),
		Timeout:  timeout,
	}
}

func validateIPv4Target(addr string) (host string, port uint16, ip4 net.IP, err error) {
	h, portStr, splitErr := net.SplitHostPort(strings.TrimSpace(addr))
	if splitErr != nil || h == "" {
		return "", 0, nil, fmt.Errorf("telegram: invalid address %q", addr)
	}
	p, perr := strconv.Atoi(portStr)
	if perr != nil || p < 1 || p > 65535 {
		return "", 0, nil, fmt.Errorf("telegram: invalid port in %q", addr)
	}
	if ip := net.ParseIP(h); ip != nil {
		v4 := ip.To4()
		if v4 == nil {
			return "", 0, nil, fmt.Errorf("%w: %q", ErrIPv6Disabled, h)
		}
		return h, uint16(p), v4, nil
	}
	return h, uint16(p), nil, nil
}

func redactProxyURL(raw string) string {
	u, err := url.Parse(raw)
	if err != nil {
		return "<invalid-proxy>"
	}
	if u.User != nil {
		u.User = url.UserPassword("REDACTED", "REDACTED")
	}
	return u.String()
}

// DialContext connects to addr strictly over IPv4 (`tcp4`), optionally via HTTP CONNECT or SOCKS5 proxy.
func (d *IPv4Dialer) DialContext(ctx context.Context, network, addr string) (net.Conn, error) {
	netLower := strings.ToLower(strings.TrimSpace(network))
	if netLower == "tcp6" || netLower == "udp6" || netLower == "ip6" {
		return nil, fmt.Errorf("%w: requested network %q", ErrIPv6Disabled, network)
	}

	targetHost, targetPort, targetIP4, err := validateIPv4Target(addr)
	if err != nil {
		return nil, err
	}

	baseDialer := &net.Dialer{Timeout: d.Timeout}
	if d.ProxyURL == "" {
		return baseDialer.DialContext(ctx, "tcp4", net.JoinHostPort(targetHost, strconv.Itoa(int(targetPort))))
	}

	pu, err := url.Parse(d.ProxyURL)
	if err != nil {
		return nil, fmt.Errorf("%w: invalid proxy URL", ErrProxyDial)
	}
	scheme := strings.ToLower(pu.Scheme)
	proxyHost := pu.Hostname()
	proxyPort := pu.Port()
	if proxyHost == "" {
		return nil, fmt.Errorf("%w: empty proxy host", ErrProxyDial)
	}
	if proxyPort == "" {
		if scheme == "socks5" || scheme == "socks5h" {
			proxyPort = "1080"
		} else {
			proxyPort = "8080"
		}
	}
	if _, _, _, verr := validateIPv4Target(net.JoinHostPort(proxyHost, proxyPort)); verr != nil {
		return nil, verr
	}

	conn, err := baseDialer.DialContext(ctx, "tcp4", net.JoinHostPort(proxyHost, proxyPort))
	if err != nil {
		return nil, fmt.Errorf("%w (%s): %v", ErrProxyDial, redactProxyURL(d.ProxyURL), err)
	}

	if deadline, ok := ctx.Deadline(); ok {
		_ = conn.SetDeadline(deadline)
	} else {
		_ = conn.SetDeadline(time.Now().Add(d.Timeout))
	}

	switch scheme {
	case "http", "https":
		err = handshakeHTTPConnect(conn, targetHost, targetPort, pu.User)
	case "socks5", "socks5h":
		err = handshakeSOCKS5(conn, targetHost, targetPort, targetIP4, pu.User)
	default:
		_ = conn.Close()
		return nil, fmt.Errorf("%w: unsupported proxy scheme %q", ErrProxyDial, scheme)
	}
	if err != nil {
		_ = conn.Close()
		return nil, fmt.Errorf("%w (%s): %v", ErrProxyDial, redactProxyURL(d.ProxyURL), err)
	}
	_ = conn.SetDeadline(time.Time{})
	return conn, nil
}

func handshakeHTTPConnect(conn net.Conn, targetHost string, targetPort uint16, user *url.Userinfo) error {
	target := net.JoinHostPort(targetHost, strconv.Itoa(int(targetPort)))
	var b strings.Builder
	b.WriteString("CONNECT ")
	b.WriteString(target)
	b.WriteString(" HTTP/1.1\r\nHost: ")
	b.WriteString(target)
	b.WriteString("\r\n")
	if user != nil {
		pw, _ := user.Password()
		cred := base64.StdEncoding.EncodeToString([]byte(user.Username() + ":" + pw))
		b.WriteString("Proxy-Authorization: Basic ")
		b.WriteString(cred)
		b.WriteString("\r\n")
	}
	b.WriteString("\r\n")
	if _, err := io.WriteString(conn, b.String()); err != nil {
		return err
	}
	br := bufio.NewReader(conn)
	resp, err := http.ReadResponse(br, &http.Request{Method: http.MethodConnect})
	if err != nil {
		return err
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("CONNECT rejected with HTTP %d", resp.StatusCode)
	}
	return nil
}

func handshakeSOCKS5(conn net.Conn, targetHost string, targetPort uint16, targetIP4 net.IP, user *url.Userinfo) error {
	methods := []byte{0x00}
	if user != nil {
		methods = []byte{0x00, 0x02}
	}
	greet := append([]byte{0x05, byte(len(methods))}, methods...)
	if _, err := conn.Write(greet); err != nil {
		return err
	}
	var sel [2]byte
	if _, err := io.ReadFull(conn, sel[:]); err != nil {
		return err
	}
	if sel[0] != 0x05 {
		return fmt.Errorf("invalid SOCKS5 version %d", sel[0])
	}
	switch sel[1] {
	case 0x00:
		// No auth required
	case 0x02:
		if user == nil {
			return fmt.Errorf("SOCKS5 server requires authentication")
		}
		u := user.Username()
		p, _ := user.Password()
		if len(u) > 255 || len(p) > 255 {
			return fmt.Errorf("SOCKS5 credentials exceed 255 bytes")
		}
		authReq := make([]byte, 0, 3+len(u)+len(p))
		authReq = append(authReq, 0x01, byte(len(u)))
		authReq = append(authReq, []byte(u)...)
		authReq = append(authReq, byte(len(p)))
		authReq = append(authReq, []byte(p)...)
		if _, err := conn.Write(authReq); err != nil {
			return err
		}
		var authResp [2]byte
		if _, err := io.ReadFull(conn, authResp[:]); err != nil {
			return err
		}
		if authResp[1] != 0x00 {
			return fmt.Errorf("SOCKS5 authentication failed (status %d)", authResp[1])
		}
	default:
		return fmt.Errorf("SOCKS5 auth method unsupported (%d)", sel[1])
	}

	req := make([]byte, 0, 10+len(targetHost))
	req = append(req, 0x05, 0x01, 0x00)
	if targetIP4 != nil {
		req = append(req, 0x01)
		req = append(req, targetIP4...)
	} else {
		if len(targetHost) > 255 {
			return fmt.Errorf("target hostname too long for SOCKS5")
		}
		req = append(req, 0x03, byte(len(targetHost)))
		req = append(req, []byte(targetHost)...)
	}
	var portBuf [2]byte
	binary.BigEndian.PutUint16(portBuf[:], targetPort)
	req = append(req, portBuf[:]...)
	if _, err := conn.Write(req); err != nil {
		return err
	}

	var head [4]byte
	if _, err := io.ReadFull(conn, head[:]); err != nil {
		return err
	}
	if head[0] != 0x05 || head[1] != 0x00 {
		return fmt.Errorf("SOCKS5 connect rejected (rep=%d)", head[1])
	}
	// Drain bound address + 2-byte port.
	var addrLen int
	switch head[3] {
	case 0x01:
		addrLen = 4
	case 0x03:
		var l [1]byte
		if _, err := io.ReadFull(conn, l[:]); err != nil {
			return err
		}
		addrLen = int(l[0])
	case 0x04:
		addrLen = 16
	default:
		return fmt.Errorf("SOCKS5 unknown reply ATYP %d", head[3])
	}
	discard := make([]byte, addrLen+2)
	if _, err := io.ReadFull(conn, discard); err != nil {
		return err
	}
	return nil
}
