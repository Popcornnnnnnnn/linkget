package share

import (
	"encoding/base64"
	"strings"
	"testing"
)

func TestDecodeThunder(t *testing.T) {
	inner := "https://cdn.example.com/files/archive.tar.gz?token=abc"
	encoded := "thunder://" + base64.StdEncoding.EncodeToString([]byte("AA"+inner+"ZZ"))

	got, err := DecodeThunder(encoded)
	if err != nil {
		t.Fatalf("DecodeThunder failed: %v", err)
	}
	if got != inner {
		t.Fatalf("got %q, want %q", got, inner)
	}

	// Unpadded base64 should also work.
	unpadded := "thunder://" + strings.TrimRight(base64.StdEncoding.EncodeToString([]byte("AA"+inner+"ZZ")), "=")
	got2, err := DecodeThunder(unpadded)
	if err != nil || got2 != inner {
		t.Fatalf("unpadded DecodeThunder failed: got=%q err=%v", got2, err)
	}

	// Missing AA...ZZ wrapper must fail.
	bad := "thunder://" + base64.StdEncoding.EncodeToString([]byte(inner))
	if _, err := DecodeThunder(bad); err == nil {
		t.Fatalf("expected error for missing AA..ZZ envelope")
	}
}

func TestDetectCloudProvidersAndPasscodes(t *testing.T) {
	cases := []struct {
		name     string
		input    string
		provider Provider
		shareID  string
		passcode string
	}{
		{
			name:     "baidu_with_chinese_passcode",
			input:    "链接: https://pan.baidu.com/s/1aBcDeFgHiJk 提取码: xy12 复制这段内容后打开百度网盘",
			provider: ProviderBaidu,
			shareID:  "1aBcDeFgHiJk",
			passcode: "xy12",
		},
		{
			name:     "baidu_init_surl_pwd",
			input:    "https://pan.baidu.com/share/init?surl=abcDEF123&pwd=9k8m",
			provider: ProviderBaidu,
			shareID:  "abcDEF123",
			passcode: "9k8m",
		},
		{
			name:     "quark_with_pwd_query",
			input:    "https://pan.quark.cn/s/9876543210ab?pwd=QWER",
			provider: ProviderQuark,
			shareID:  "9876543210ab",
			passcode: "QWER",
		},
		{
			name:     "123pan_with_passcode",
			input:    "https://www.123684.com/s/ABCD-1234.html 提取码：8899",
			provider: Provider123Pan,
			shareID:  "ABCD-1234",
			passcode: "8899",
		},
		{
			name:     "mega_modern_file",
			input:    "https://mega.nz/file/AbCdEfGh#SecretKey1234567890",
			provider: ProviderMega,
			shareID:  "AbCdEfGh",
			passcode: "SecretKey1234567890",
		},
		{
			name:     "mega_legacy_folder",
			input:    "https://mega.nz/#F!FoldId99!FolderKeyXYZ",
			provider: ProviderMega,
			shareID:  "FoldId99",
			passcode: "FolderKeyXYZ",
		},
		{
			name:     "pikpak_share",
			input:    "https://mypikpak.com/s/VN1234567890?pwd=pass",
			provider: ProviderPikPak,
			shareID:  "VN1234567890",
			passcode: "pass",
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			det, err := Detect(tc.input)
			if err != nil {
				t.Fatalf("Detect(%q) unexpected error: %v", tc.input, err)
			}
			if det.Provider != tc.provider {
				t.Fatalf("provider=%q want %q", det.Provider, tc.provider)
			}
			if det.ShareID != tc.shareID {
				t.Fatalf("shareID=%q want %q", det.ShareID, tc.shareID)
			}
			if det.Passcode != tc.passcode {
				t.Fatalf("passcode=%q want %q", det.Passcode, tc.passcode)
			}
		})
	}
}

func TestDetectMagnetTorrentBareHashThunderTelegram(t *testing.T) {
	v1Hash := "0123456789abcdef0123456789abcdef01234567"
	v2Hash := strings.Repeat("ab", 32)

	t.Run("hybrid_magnet", func(t *testing.T) {
		m := "magnet:?xt=urn:btih:" + strings.ToUpper(v1Hash) +
			"&xt=urn:btmh:1220" + v2Hash +
			"&dn=Ubuntu+ISO&tr=https%3A%2F%2Ftracker.example.com%2Fannounce"
		det, err := Detect(m)
		if err != nil {
			t.Fatalf("Detect magnet failed: %v", err)
		}
		if det.Provider != ProviderMagnet || det.InfoHash != v1Hash || det.InfoHashV2 != v2Hash {
			t.Fatalf("unexpected magnet detection: %+v", det)
		}
		if det.DisplayName != "Ubuntu ISO" || len(det.Trackers) != 1 {
			t.Fatalf("unexpected magnet metadata: %+v", det)
		}
	})

	t.Run("base32_magnet", func(t *testing.T) {
		// 20 zero bytes in base32 is 32 'A's -> 40 '0's in hex.
		m := "magnet:?xt=urn:btih:" + strings.Repeat("A", 32)
		det, err := Detect(m)
		if err != nil {
			t.Fatalf("Detect base32 magnet failed: %v", err)
		}
		if det.InfoHash != strings.Repeat("0", 40) {
			t.Fatalf("got infohash %q, want 40 zeros", det.InfoHash)
		}
	})

	t.Run("bare_40_hex_infohash", func(t *testing.T) {
		det, err := Detect(strings.ToUpper(v1Hash))
		if err != nil {
			t.Fatalf("Detect bare hash failed: %v", err)
		}
		if det.Provider != ProviderMagnet || det.InfoHash != v1Hash || det.DecodedFrom != "bare_infohash" {
			t.Fatalf("unexpected bare hash result: %+v", det)
		}
		if det.URL != "magnet:?xt=urn:btih:"+v1Hash {
			t.Fatalf("unexpected normalized URL: %q", det.URL)
		}
	})

	t.Run("thunder_wrapping_magnet", func(t *testing.T) {
		inner := "magnet:?xt=urn:btih:" + v1Hash + "&dn=Demo"
		th := "thunder://" + base64.StdEncoding.EncodeToString([]byte("AA"+inner+"ZZ"))
		det, err := Detect(th)
		if err != nil {
			t.Fatalf("Detect thunder magnet failed: %v", err)
		}
		if det.Provider != ProviderMagnet || det.DecodedFrom != "thunder" || det.InfoHash != v1Hash {
			t.Fatalf("unexpected thunder magnet result: %+v", det)
		}
	})

	t.Run("torrent_remote_and_local", func(t *testing.T) {
		det, err := Detect("https://example.org/releases/sample.torrent")
		if err != nil || det.Provider != ProviderTorrent || det.DisplayName != "sample.torrent" {
			t.Fatalf("remote torrent failed: %+v err=%v", det, err)
		}
		det2, err := Detect("/tmp/downloads/movie.torrent")
		if err != nil || det2.Provider != ProviderTorrent || det2.Extra["local_file"] != "true" {
			t.Fatalf("local torrent failed: %+v err=%v", det2, err)
		}
	})

	t.Run("telegram_public_and_private", func(t *testing.T) {
		det, err := Detect("https://t.me/mychannel/42")
		if err != nil || det.Provider != ProviderTelegram || det.ShareID != "mychannel" || det.MessageID != 42 || det.IsPrivateChannel {
			t.Fatalf("public telegram failed: %+v err=%v", det, err)
		}
		det2, err := Detect("https://t.me/c/1234567890/99")
		if err != nil || det2.Provider != ProviderTelegram || det2.ShareID != "1234567890" || det2.MessageID != 99 || !det2.IsPrivateChannel {
			t.Fatalf("private telegram failed: %+v err=%v", det2, err)
		}
	})
}

func TestDetectAllMultiLink(t *testing.T) {
	text := `
分享1: https://pan.quark.cn/s/1122334455 提取码: abcd
分享2: https://t.me/demo_chan/77
重复: https://t.me/demo_chan/77
`
	all := DetectAll(text)
	if len(all) != 2 {
		t.Fatalf("got %d links, want 2: %+v", len(all), all)
	}
	if all[0].Provider != ProviderQuark || all[0].Passcode != "abcd" {
		t.Fatalf("unexpected first link: %+v", all[0])
	}
	if all[1].Provider != ProviderTelegram || all[1].MessageID != 77 {
		t.Fatalf("unexpected second link: %+v", all[1])
	}
}
