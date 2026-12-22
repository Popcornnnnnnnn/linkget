package torrent

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestTorrentRedirectPolicy(t *testing.T) {
	cases := []struct {
		from, to string
		ok       bool
	}{
		{"https://archive.org/a.torrent", "https://ia800.us.archive.org/a.torrent", true},
		{"http://example.org/a.torrent", "https://example.org/a.torrent", true},
		{"http://127.0.0.1:8000/a.torrent", "http://127.0.0.1:8000/b.torrent", true},
		{"https://example.org/a.torrent", "http://example.org/a.torrent", false},
		{"http://example.org/a.torrent", "http://127.0.0.1:8080/x", false},
		{"http://example.org/a.torrent", "http://[::ffff:127.0.0.1]/x", false},
		{"http://example.org/a.torrent", "http://169.254.169.254/latest", false},
		{"https://example.org/a.torrent", "https://192.168.1.1/x", false},
		{"https://example.org/a.torrent", "https://localhost./x", false},
	}
	for _, c := range cases {
		from, _ := http.NewRequest(http.MethodGet, c.from, nil)
		to, _ := http.NewRequest(http.MethodGet, c.to, nil)
		if err := checkTorrentRedirect(to, []*http.Request{from}); (err == nil) != c.ok {
			t.Errorf("%s -> %s: err = %v, want ok = %v", c.from, c.to, err, c.ok)
		}
	}
}

func TestRemoteTorrentFetchAppliesRedirectPolicy(t *testing.T) {
	hit := false
	inner := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { hit = true }))
	defer inner.Close()
	outer := httptest.NewTLSServer(http.RedirectHandler(inner.URL, http.StatusFound))
	defer outer.Close()
	if _, err := fetchRemoteTorrentBytes(context.Background(), outer.Client(), outer.URL); err == nil || hit {
		t.Fatalf("downgrade followed: err = %v, inner reached = %v", err, hit)
	}
}
