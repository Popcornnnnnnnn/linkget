package torrent

import (
	"bytes"
	"context"
	"encoding/base64"
	"errors"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
	"time"

	atorrent "github.com/anacrolix/torrent"
	ametainfo "github.com/anacrolix/torrent/metainfo"
	astorage "github.com/anacrolix/torrent/storage"
)

func startAnacrolixLoopbackSeeder(t *testing.T, torrentBytes []byte, seedDir string) (PeerAddr, string, func()) {
	t.Helper()
	mi, err := ametainfo.Load(bytes.NewReader(torrentBytes))
	if err != nil {
		t.Fatalf("load metainfo: %v", err)
	}
	cfg := atorrent.NewDefaultClientConfig()
	cfg.Slogger = slog.New(slog.DiscardHandler)
	cfg.ListenHost = func(string) string { return "127.0.0.1" }
	cfg.DisableIPv6 = true
	cfg.ListenPort = 0
	cfg.Seed = true
	cfg.NoUpload = false
	cfg.NoDHT = true
	cfg.DisablePEX = true
	cfg.DisableTrackers = true
	cfg.NoDefaultPortForwarding = true
	store := astorage.NewFileOpts(astorage.NewFileClientOpts{
		ClientBaseDir:   seedDir,
		DisableMmap:     true,
		PieceCompletion: astorage.NewMapPieceCompletion(),
	})
	cfg.DefaultStorage = store

	cl, err := atorrent.NewClient(cfg)
	if err != nil {
		_ = store.Close()
		t.Fatalf("start loopback seeder client: %v", err)
	}

	tor, err := cl.AddTorrent(mi)
	if err != nil {
		_ = cl.Close()
		_ = store.Close()
		t.Fatalf("seeder AddTorrent: %v", err)
	}
	if err := tor.VerifyData(); err != nil {
		_ = cl.Close()
		_ = store.Close()
		t.Fatalf("seeder VerifyData: %v", err)
	}
	if tor.BytesMissing() != 0 {
		_ = cl.Close()
		_ = store.Close()
		t.Fatalf("seeder still missing %d bytes", tor.BytesMissing())
	}

	peer := PeerAddr{IP: "127.0.0.1", Port: uint16(cl.LocalPort())}
	magnetURI := "magnet:?xt=urn:btih:" + tor.InfoHash().HexString() + "&dn=TestBundle"
	stop := func() {
		tor.Drop()
		_ = cl.Close()
		_ = store.Close()
	}
	return peer, magnetURI, stop
}

func TestBuildAnacrolixClientConfigInvariants(t *testing.T) {
	// Private torrent MUST strictly disable DHT, PEX, upload, and seeding.
	privMeta := &MetaInfo{
		SourceKind: "torrent_file",
		Private:    true,
		Trackers:   []string{"https://private.pt.example/announce?passkey=abc"},
	}
	privPol := BuildSessionPolicy(privMeta, PolicyOptions{
		EnableHTTPTrackerSupplement: true,
		UDPBlocked:                  false,
	})
	privCfg := BuildAnacrolixClientConfig(privPol, LiveDownloadOptions{})
	if !privCfg.NoUpload || privCfg.Seed || !privCfg.DisableAggressiveUpload {
		t.Fatalf("private config breached no-seeding invariant: NoUpload=%v Seed=%v", privCfg.NoUpload, privCfg.Seed)
	}
	if !privCfg.NoDHT || !privCfg.DisablePEX {
		t.Fatalf("private config breached isolation invariant: NoDHT=%v DisablePEX=%v", privCfg.NoDHT, privCfg.DisablePEX)
	}

	// Public magnet with UDPBlocked disables DHT and uTP, keeps NoUpload=true.
	pubMeta := &MetaInfo{
		SourceKind: "magnet",
		Private:    false,
		InfoHash:   "0123456789abcdef0123456789abcdef01234567",
	}
	pubPol := BuildSessionPolicy(pubMeta, PolicyOptions{
		EnableHTTPTrackerSupplement: true,
		UDPBlocked:                  true,
	})
	pubCfg := BuildAnacrolixClientConfig(pubPol, LiveDownloadOptions{
		PolicyOptions: PolicyOptions{UDPBlocked: true},
		SpeedLimit:    256 * 1024,
	})
	if !pubCfg.NoUpload || pubCfg.Seed {
		t.Fatalf("public config breached no-seeding invariant")
	}
	if !pubCfg.NoDHT || !pubCfg.DisableUTP {
		t.Fatalf("UDPBlocked should disable DHT and uTP: NoDHT=%v DisableUTP=%v", pubCfg.NoDHT, pubCfg.DisableUTP)
	}
	if pubCfg.DownloadRateLimiter == nil {
		t.Fatalf("expected DownloadRateLimiter when SpeedLimit > 0")
	}
}

func TestAnacrolixLiveMagnetMetadataAndSelectiveDownload(t *testing.T) {
	file0 := bytes.Repeat([]byte("A"), 20000)
	file1 := bytes.Repeat([]byte("B"), 36000)
	file2 := bytes.Repeat([]byte("C"), 12000)

	seedDir := t.TempDir()
	mustWrite := func(rel string, data []byte) {
		full := filepath.Join(seedDir, rel)
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatalf("mkdir: %v", err)
		}
		if err := os.WriteFile(full, data, 0o644); err != nil {
			t.Fatalf("write: %v", err)
		}
	}
	mustWrite("TestBundle/skip.bin", file0)
	mustWrite("TestBundle/wanted/clip.mp4", file1)
	mustWrite("TestBundle/extra.txt", file2)

	files := []struct {
		path []string
		data []byte
	}{
		{path: []string{"skip.bin"}, data: file0},
		{path: []string{"wanted", "clip.mp4"}, data: file1},
		{path: []string{"extra.txt"}, data: file2},
	}
	rawTorrent, _ := buildTestTorrentBytes(t, false, 16384, files, nil)
	peer, magnetURI, stopSeeder := startAnacrolixLoopbackSeeder(t, rawTorrent, seedDir)
	defer stopSeeder()

	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()

	// 1. Real BEP-9 ut_metadata fetch over loopback from Thunder-wrapped magnet URI!
	thunderMagnet := "thunder://" + base64.StdEncoding.EncodeToString([]byte("AA"+magnetURI+"ZZ"))
	fetchedMeta, err := FetchMagnetMetadata(ctx, thunderMagnet, LiveDownloadOptions{
		Peers:           []PeerAddr{peer},
		DisableTrackers: true,
		DisableDHT:      true,
		MetadataTimeout: 10 * time.Second,
	})
	if err != nil {
		t.Fatalf("FetchMagnetMetadata failed: %v", err)
	}
	if fetchedMeta.DecodedFrom != "thunder" || len(fetchedMeta.Files) != 3 || fetchedMeta.Tree == nil {
		t.Fatalf("unexpected fetched magnet metadata: %+v", fetchedMeta)
	}
	if fetchedMeta.Files[1].Path != "TestBundle/wanted/clip.mp4" || fetchedMeta.Files[1].Length != int64(len(file1)) {
		t.Fatalf("unexpected file[1]: %+v", fetchedMeta.Files[1])
	}

	// 2. Real selective download via magnet URI: select ONLY file index 1!
	destDir := t.TempDir()
	report, err := DownloadLive(ctx, thunderMagnet, LiveDownloadOptions{
		DestDir:         destDir,
		SelectedFiles:   []int{1},
		Peers:           []PeerAddr{peer},
		DisableTrackers: true,
		DisableDHT:      true,
		MetadataTimeout: 10 * time.Second,
	})
	if err != nil {
		t.Fatalf("DownloadLive magnet failed: %v", err)
	}
	if report.Uploaded != 0 || !report.DroppedPeers || !report.Policy.NoUpload {
		t.Fatalf("no-seeding report invariant failed: %+v", report)
	}
	if len(report.WrittenFiles) != 1 {
		t.Fatalf("expected exactly 1 written file, got %v", report.WrittenFiles)
	}
	got, err := os.ReadFile(filepath.Join(destDir, "TestBundle", "wanted", "clip.mp4"))
	if err != nil || !bytes.Equal(got, file1) {
		t.Fatalf("selected file bytes mismatch: err=%v len=%d", err, len(got))
	}
	// Unselected files MUST NOT exist in DestDir (even across shared boundary pieces)!
	if _, err := os.Stat(filepath.Join(destDir, "TestBundle", "skip.bin")); !os.IsNotExist(err) {
		t.Fatalf("unselected file skip.bin leaked into DestDir")
	}
	if _, err := os.Stat(filepath.Join(destDir, "TestBundle", "extra.txt")); !os.IsNotExist(err) {
		t.Fatalf("unselected file extra.txt leaked into DestDir")
	}

	// 3. Real .torrent file download via DownloadLive (all files).
	torrentPath := filepath.Join(t.TempDir(), "sample.torrent")
	if err := os.WriteFile(torrentPath, rawTorrent, 0o644); err != nil {
		t.Fatalf("write torrent: %v", err)
	}
	destAll := t.TempDir()
	repAll, err := DownloadLive(ctx, torrentPath, LiveDownloadOptions{
		DestDir:         destAll,
		Peers:           []PeerAddr{peer},
		DisableTrackers: true,
		DisableDHT:      true,
	})
	if err != nil {
		t.Fatalf("DownloadLive .torrent failed: %v", err)
	}
	if len(repAll.WrittenFiles) != 3 || repAll.Uploaded != 0 || !repAll.DroppedPeers {
		t.Fatalf("unexpected full download report: %+v", repAll)
	}
	if got0, err := os.ReadFile(filepath.Join(destAll, "TestBundle", "skip.bin")); err != nil || !bytes.Equal(got0, file0) {
		t.Fatalf("file0 mismatch: err=%v", err)
	}
	if got2, err := os.ReadFile(filepath.Join(destAll, "TestBundle", "extra.txt")); err != nil || !bytes.Equal(got2, file2) {
		t.Fatalf("file2 mismatch: err=%v", err)
	}

	// Inspect a remote .torrent, then download one file via the same URL.
	remote := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.RequestURI() != "/bundle.torrent?revision=1" {
			http.NotFound(w, r)
			return
		}
		w.Write(rawTorrent)
	}))
	defer remote.Close()
	target := remote.URL + "/bundle.torrent?revision=1"
	opts := LiveDownloadOptions{
		DestDir: t.TempDir(), HTTPClient: remote.Client(), Peers: []PeerAddr{peer},
		DisableTrackers: true, DisableDHT: true,
	}
	meta, err := FetchMagnetMetadata(ctx, target, opts)
	if err != nil || len(meta.Files) != 3 {
		t.Fatalf("remote torrent metadata: %v, %v", meta, err)
	}
	opts.SelectedFiles = []int{meta.Files[1].Index}
	download, err := DownloadLive(ctx, target, opts)
	if err != nil || len(download.WrittenFiles) != 1 || download.Uploaded != 0 || !download.Policy.NoUpload {
		t.Fatalf("remote selective download: %v, %v", download, err)
	}
	if got, err := os.ReadFile(filepath.Join(opts.DestDir, "TestBundle", "wanted", "clip.mp4")); err != nil || !bytes.Equal(got, file1) {
		t.Fatalf("remote selective download returned wrong file: %v", err)
	}
}

func TestAnacrolixPrivateMagnetRefusedOnPublicDiscovery(t *testing.T) {
	file0 := bytes.Repeat([]byte("P"), 20000)
	seedDir := t.TempDir()
	full := filepath.Join(seedDir, "TestBundle", "secret.bin")
	if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
		t.Fatalf("mkdir: %v", err)
	}
	if err := os.WriteFile(full, file0, 0o644); err != nil {
		t.Fatalf("write: %v", err)
	}
	files := []struct {
		path []string
		data []byte
	}{
		{path: []string{"secret.bin"}, data: file0},
	}
	// Private torrent seeded locally, accessed via magnet with public discovery enabled -> MUST refuse!
	rawPriv, _ := buildTestTorrentBytes(t, true, 16384, files, []string{"https://pt.example/announce"})
	peer, magnetURI, stopSeeder := startAnacrolixLoopbackSeeder(t, rawPriv, seedDir)
	defer stopSeeder()

	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()

	_, err := DownloadLive(ctx, magnetURI, LiveDownloadOptions{
		DestDir:         t.TempDir(),
		Peers:           []PeerAddr{peer},
		DisableTrackers: true,
		DisableDHT:      true,
	})
	if !errors.Is(err, ErrPrivateTorrentIsolationViolation) {
		t.Fatalf("expected ErrPrivateTorrentIsolationViolation for private magnet, got %v", err)
	}
}
