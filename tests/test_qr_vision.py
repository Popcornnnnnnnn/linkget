from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from linkget.qr_vision import (
    QrPayload,
    classify_qr_payload,
    extract_supported_links,
    scan_qr_clipboard,
    scan_qr_image,
    summarize_qr_scan,
)


def _generate_qr_png_macos(text: str, output_png: Path) -> None:
    """Generate a valid QR PNG offline on macOS using CoreImage CIQRCodeGenerator."""
    swift_code = r'''
import Foundation
import CoreImage
import AppKit

let text = CommandLine.arguments[1]
let outPath = CommandLine.arguments[2]
guard let data = text.data(using: .utf8),
      let filter = CIFilter(name: "CIQRCodeGenerator") else { exit(1) }
filter.setValue(data, forKey: "inputMessage")
filter.setValue("M", forKey: "inputCorrectionLevel")
guard let output = filter.outputImage else { exit(1) }
let scaled = output.transformed(by: CGAffineTransform(scaleX: 10, y: 10))
let rep = NSCIImageRep(ciImage: scaled)
let nsImage = NSImage(size: rep.size)
nsImage.addRepresentation(rep)
guard let tiff = nsImage.tiffRepresentation,
      let bitmap = NSBitmapImageRep(data: tiff),
      let png = bitmap.representation(using: .png, properties: [:]) else { exit(1) }
try png.write(to: URL(fileURLWithPath: outPath))
'''
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "gen_qr.swift"
        src.write_text(swift_code, encoding="utf-8")
        proc = subprocess.run(
            ["/usr/bin/swift", str(src), text, str(output_png)],
            capture_output=True,
            text=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
        if proc.returncode != 0 or not output_png.is_file():
            raise RuntimeError(f"CIQRCodeGenerator helper failed: {proc.stderr}")


class QrClassificationTests(unittest.TestCase):
    def test_classifies_urls_magnets_thunder_pan_shares_and_mini_programs(self):
        url_p = classify_qr_payload("https://www.bilibili.com/video/BV1xx411c7mD.")
        self.assertEqual(url_p.kind, "url")
        self.assertTrue(url_p.supported)
        self.assertEqual(url_p.url, "https://www.bilibili.com/video/BV1xx411c7mD")

        # WeChat Channels URL must remain supported (not misclassified as mini-program)
        sph_p = classify_qr_payload("https://weixin.qq.com/sph/AbCdEf123")
        self.assertEqual(sph_p.kind, "url")
        self.assertTrue(sph_p.supported)

        mag_p = classify_qr_payload("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Sample")
        self.assertEqual(mag_p.kind, "magnet")
        self.assertTrue(mag_p.supported)

        th_p = classify_qr_payload("thunder://QUFodHRwOi8vZXhhbXBsZS5jb20vYS5tcDRaWg==")
        self.assertEqual(th_p.kind, "thunder")
        self.assertTrue(th_p.supported)

        baidu_p = classify_qr_payload("链接: https://pan.baidu.com/s/1abcXYZ 提取码: 8k2m 复制这段内容后打开百度网盘")
        self.assertEqual(baidu_p.kind, "pan_share")
        self.assertEqual(baidu_p.provider, "baidu")
        self.assertEqual(baidu_p.url, "https://pan.baidu.com/s/1abcXYZ")
        self.assertEqual(baidu_p.passcode, "8k2m")
        self.assertTrue(baidu_p.supported)

        quark_p = classify_qr_payload("https://pan.quark.cn/s/abcdef123456?pwd=ab12")
        self.assertEqual(quark_p.kind, "pan_share")
        self.assertEqual(quark_p.provider, "quark")
        self.assertEqual(quark_p.passcode, "ab12")

        # Mini-program / app-only codes are gracefully skipped
        for raw in (
            "wxapp://pages/index/index",
            "https://u.wechat.com/ML1234567890",
            "https://weixin.qq.com/g/AwYAA123",
            "https://qr.alipay.com/fkx12345",
        ):
            with self.subTest(raw=raw):
                mp = classify_qr_payload(raw)
                self.assertEqual(mp.kind, "mini_program")
                self.assertFalse(mp.supported)
                self.assertIsNotNone(mp.message)

        plain = classify_qr_payload("Hello world 12345")
        self.assertEqual(plain.kind, "text")
        self.assertFalse(plain.supported)

    def test_scan_with_injectable_runner_and_error_guards(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img = root / "sample.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")

            def fake_runner(args):
                self.assertEqual(args, ["--file", str(img)])
                return {
                    "ok": True,
                    "codes": [
                        {"payload": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "confidence": 0.99},
                        {"payload": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "confidence": 0.95},
                        {"payload": "https://u.wechat.com/M12345", "confidence": 0.9},
                    ],
                }

            payloads = scan_qr_image(img, runner=fake_runner)
            self.assertEqual(len(payloads), 2)
            self.assertEqual(len(extract_supported_links(payloads)), 1)
            summary = summarize_qr_scan(payloads)
            self.assertEqual(summary["supported_count"], 1)
            self.assertEqual(summary["skipped_count"], 1)

            with self.assertRaises(FileNotFoundError):
                scan_qr_image(root / "missing.png", runner=fake_runner)
            with self.assertRaises(ValueError):
                scan_qr_image(root, runner=fake_runner)

        # Clipboard empty image returns clean ValueError
        with self.assertRaisesRegex(ValueError, "Clipboard"):
            scan_qr_clipboard(runner=lambda args: {"ok": False, "codes": [], "error": "no_clipboard_image"})

        # Clipboard valid QR via runner
        clip_res = scan_qr_clipboard(
            runner=lambda args: [{"payload": "https://pan.quark.cn/s/xyz999 提取码：QWER", "confidence": 1.0}]
        )
        self.assertEqual(len(clip_res), 1)
        self.assertEqual(clip_res[0].provider, "quark")
        self.assertEqual(clip_res[0].passcode, "QWER")

    @unittest.skipUnless(sys.platform == "darwin", "macOS Vision test requires Darwin")
    def test_real_macos_vision_end_to_end_decodes_generated_qr_png(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            qr_png = root / "generated_qr.png"
            cache_dir = root / "qr-tools-cache"
            expected_text = "https://pan.baidu.com/s/1TestVisionQR 提取码: A9B2"
            _generate_qr_png_macos(expected_text, qr_png)

            payloads = scan_qr_image(qr_png, cache_dir=cache_dir)
            self.assertEqual(len(payloads), 1)
            hit = payloads[0]
            self.assertIsInstance(hit, QrPayload)
            self.assertEqual(hit.kind, "pan_share")
            self.assertEqual(hit.provider, "baidu")
            self.assertEqual(hit.url, "https://pan.baidu.com/s/1TestVisionQR")
            self.assertEqual(hit.passcode, "A9B2")
            self.assertTrue(hit.supported)


if __name__ == "__main__":
    unittest.main()
