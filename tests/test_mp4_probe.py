"""Offline unit tests for clean-room MP4 probing, CTTS repair, RatePacer, and Iwara ranking (G18)."""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest

from linkget.mp4_probe import (
    Mp4FormatError,
    RatePacer,
    detect_mp4_ctts_anomaly,
    fix_mp4_ctts,
    partition_iwara_sources,
    probe_mp4_header,
    rank_iwara_sources,
)


def _box(box_type: bytes, payload: bytes, *, extended: bool = False) -> bytes:
    if extended:
        return struct.pack(">I4sQ", 1, box_type, 16 + len(payload)) + payload
    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


def _ftyp(major: bytes = b"isom", compatible: tuple[bytes, ...] = (b"isom", b"mp42")) -> bytes:
    return _box(b"ftyp", major + struct.pack(">I", 512) + b"".join(compatible))


def _mvhd(timescale: int, duration: int, *, version: int = 0) -> bytes:
    if version == 0:
        body = struct.pack(">BBHIIII", 0, 0, 0, 0, 0, timescale, duration) + b"\x00" * 80
    else:
        body = struct.pack(">BBHQQIQ", 1, 0, 0, 0, 0, timescale, duration) + b"\x00" * 80
    return _box(b"mvhd", body)


def _tkhd(width: int, height: int, *, version: int = 0) -> bytes:
    if version == 0:
        header = struct.pack(">BBHIIIII", 0, 0, 3, 0, 0, 1, 0, 0)
        middle = b"\x00" * 52  # 24..76
    else:
        header = struct.pack(">BBHQQIIQ", 1, 0, 3, 0, 0, 1, 0, 0)
        middle = b"\x00" * 52  # 36..88
    dims = struct.pack(">II", width << 16, height << 16)
    return _box(b"tkhd", header + middle + dims)


def _mdhd(timescale: int, duration: int, *, version: int = 0) -> bytes:
    if version == 0:
        body = struct.pack(">BBHIIII", 0, 0, 0, 0, 0, timescale, duration) + b"\x00" * 4
    else:
        body = struct.pack(">BBHQQIQ", 1, 0, 0, 0, 0, timescale, duration) + b"\x00" * 4
    return _box(b"mdhd", body)


def _hdlr(handler_type: bytes) -> bytes:
    return _box(b"hdlr", struct.pack(">II", 0, 0) + handler_type + b"\x00" * 16)


def _stsd(codec: bytes, *, width: int = 0, height: int = 0) -> bytes:
    if width or height:
        entry_payload = b"\x00" * 24 + struct.pack(">HH", width, height) + b"\x00" * 8
    else:
        entry_payload = b"\x00" * 16
    sample_entry = _box(codec, entry_payload)
    return _box(b"stsd", struct.pack(">II", 0, 1) + sample_entry)


def _ctts(version: int, entries: list[tuple[int, int]]) -> bytes:
    fmt = ">II" if version == 0 else ">Ii"
    packed = b"".join(struct.pack(fmt, count, offset) for count, offset in entries)
    return _box(b"ctts", struct.pack(">BBHI", version, 0, 0, len(entries)) + packed)


def _build_synthetic_mp4(
    *,
    fast_start: bool = True,
    version: int = 0,
    width: int = 1920,
    height: int = 1080,
    tkhd_zero_dims: bool = False,
    video_codec: bytes = b"avc1",
    audio_codec: bytes | None = b"mp4a",
    timescale: int = 30_000,
    duration_ticks: int = 900_000,
    ctts_box: bytes | None = None,
    extended_mdat: bool = False,
) -> bytes:
    stbl_children = _stsd(video_codec, width=width, height=height)
    if ctts_box is not None:
        stbl_children += ctts_box
    video_trak = _box(
        b"trak",
        _tkhd(0 if tkhd_zero_dims else width, 0 if tkhd_zero_dims else height, version=version)
        + _box(
            b"mdia",
            _mdhd(timescale, duration_ticks, version=version)
            + _hdlr(b"vide")
            + _box(b"minf", _box(b"stbl", stbl_children)),
        ),
    )

    moov_children = _mvhd(timescale, duration_ticks, version=version) + video_trak
    if audio_codec is not None:
        audio_trak = _box(
            b"trak",
            _tkhd(0, 0, version=version)
            + _box(
                b"mdia",
                _mdhd(48_000, 1_440_000, version=version)
                + _hdlr(b"soun")
                + _box(b"minf", _box(b"stbl", _stsd(audio_codec))),
            ),
        )
        moov_children += audio_trak

    moov = _box(b"moov", moov_children)
    mdat = _box(b"mdat", b"\xab\xcd\xef\x01" * 64, extended=extended_mdat)
    if fast_start:
        return _ftyp() + moov + mdat
    return _ftyp() + mdat + moov


class ProbeMp4HeaderTests(unittest.TestCase):
    def test_fast_start_v0_avc1_and_mp4a(self) -> None:
        data = _build_synthetic_mp4(
            fast_start=True,
            version=0,
            width=1920,
            height=1080,
            video_codec=b"avc1",
            audio_codec=b"mp4a",
            timescale=1000,
            duration_ticks=12_500,
        )
        result = probe_mp4_header(data)
        self.assertEqual(result.major_brand, "isom")
        self.assertEqual(result.compatible_brands, ("isom", "mp42"))
        self.assertAlmostEqual(result.duration_seconds or 0.0, 12.5, places=4)
        self.assertEqual(result.width, 1920)
        self.assertEqual(result.height, 1080)
        self.assertEqual(result.video_codec, "avc1")
        self.assertEqual(result.audio_codec, "mp4a")
        self.assertEqual(result.codec, "avc1")
        self.assertEqual(result.codecs, ("avc1", "mp4a"))
        self.assertTrue(result.fast_start)
        self.assertEqual(len(result.tracks), 2)

    def test_non_fast_start_v1_hvc1_av01_and_extended_size(self) -> None:
        for codec in (b"hvc1", b"hev1", b"av01"):
            with self.subTest(codec=codec):
                data = _build_synthetic_mp4(
                    fast_start=False,
                    version=1,
                    width=3840,
                    height=2160,
                    video_codec=codec,
                    audio_codec=b"mp4a",
                    timescale=90_000,
                    duration_ticks=450_000,
                    extended_mdat=True,
                )
                result = probe_mp4_header(data)
                self.assertFalse(result.fast_start)
                self.assertAlmostEqual(result.duration_seconds or 0.0, 5.0, places=4)
                self.assertEqual(result.width, 3840)
                self.assertEqual(result.height, 2160)
                self.assertEqual(result.video_codec, codec.decode("ascii"))
                self.assertEqual(result.audio_codec, "mp4a")

    def test_header_prefix_with_truncated_mdat_and_stsd_dim_fallback(self) -> None:
        full = _build_synthetic_mp4(
            fast_start=True,
            width=1280,
            height=720,
            tkhd_zero_dims=True,
            video_codec=b"hvc1",
            audio_codec=None,
        )
        # Keep ftyp + moov + only first 12 bytes of mdat (simulating partial HTTP range read).
        mdat_pos = full.index(b"mdat") - 4
        prefix = full[: mdat_pos + 12]
        result = probe_mp4_header(prefix)
        self.assertTrue(result.fast_start)
        self.assertEqual(result.width, 1280)
        self.assertEqual(result.height, 720)
        self.assertEqual(result.video_codec, "hvc1")

    def test_malformed_and_truncated_boxes_raise(self) -> None:
        valid = _build_synthetic_mp4(fast_start=True)
        moov_pos = valid.index(b"moov") - 4
        truncated_moov = valid[: moov_pos + 24]

        bad_inputs = [
            b"",
            b"short",
            b"not_an_mp4_file_at_all_123456",
            _ftyp(),  # missing moov
            truncated_moov,
            struct.pack(">I4s", 4, b"ftyp") + b"\x00" * 16,  # size < 8
            struct.pack(">I4sQ", 1, b"ftyp", 8) + b"\x00" * 16,  # 64-bit size < 16
            _ftyp() + _box(b"moov", _box(b"mvhd", struct.pack(">BBH", 9, 0, 0) + b"\x00" * 40)),
        ]
        for raw in bad_inputs:
            with self.subTest(raw=raw[:20]):
                with self.assertRaises(Mp4FormatError):
                    probe_mp4_header(raw)


class CttsDetectAndFixTests(unittest.TestCase):
    def test_clean_ctts_not_modified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp4 = Path(tmp) / "clean.mp4"
            raw = _build_synthetic_mp4(
                timescale=30_000,
                ctts_box=_ctts(0, [(1, 0), (1, 1001), (1, 2002)]),
            )
            mp4.write_bytes(raw)

            report = detect_mp4_ctts_anomaly(mp4)
            self.assertFalse(report.has_anomaly)
            self.assertEqual(report.ctts_count, 1)
            self.assertEqual(report.anomalous_boxes, 0)

            res = fix_mp4_ctts(mp4)
            self.assertFalse(res.modified)
            self.assertEqual(mp4.read_bytes(), raw)

    def test_repairs_version0_negative_wrap_and_excessive_offsets_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Case 1: v0 negative wrap (-2000 ticks encoded as unsigned 0xFFFFF830)
            p1 = root / "neg_wrap.mp4"
            raw1 = _build_synthetic_mp4(
                fast_start=False,
                timescale=30_000,
                ctts_box=_ctts(0, [(1, 0xFFFFF830), (2, 1001)]),
            )
            p1.write_bytes(raw1)

            rep1 = detect_mp4_ctts_anomaly(p1)
            self.assertTrue(rep1.has_anomaly)
            self.assertIn("version0_negative_wrap", rep1.reasons)

            fix1 = fix_mp4_ctts(p1)
            self.assertTrue(fix1.modified)
            self.assertEqual(fix1.fixed_boxes, 1)
            self.assertEqual(fix1.fixed_entries, 1)
            self.assertEqual(len(p1.read_bytes()), len(raw1))
            self.assertFalse(detect_mp4_ctts_anomaly(p1).has_anomaly)
            # Container still probes cleanly after atomic repair.
            self.assertEqual(probe_mp4_header(p1.read_bytes()).video_codec, "avc1")
            # No leftover temp files.
            self.assertEqual([f.name for f in root.iterdir()], ["neg_wrap.mp4"])

            # Case 2: v1 excessive signed offset (> 60s * 30000 = 1_800_000) written to separate output_path
            p2 = root / "huge_v1.mp4"
            out2 = root / "huge_v1_fixed.mp4"
            raw2 = _build_synthetic_mp4(
                timescale=30_000,
                ctts_box=_ctts(1, [(1, -50_000_000), (1, 1000), (1, 90_000_000)]),
            )
            p2.write_bytes(raw2)

            rep2 = detect_mp4_ctts_anomaly(p2)
            self.assertTrue(rep2.has_anomaly)
            self.assertEqual(rep2.anomalous_entries, 2)
            self.assertIn("excessive_offset", rep2.reasons)

            fix2 = fix_mp4_ctts(p2, output_path=out2)
            self.assertTrue(fix2.modified)
            self.assertEqual(fix2.fixed_entries, 2)
            self.assertEqual(p2.read_bytes(), raw2)  # original untouched
            self.assertFalse(detect_mp4_ctts_anomaly(out2).has_anomaly)

    def test_truncated_ctts_and_directory_guards_preserve_existing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = root / "broken.mp4"
            # Claim 100 entries in a 16-byte ctts payload.
            bad_ctts = _box(b"ctts", struct.pack(">BBHI", 0, 0, 0, 100) + b"\x00" * 8)
            raw = _build_synthetic_mp4(ctts_box=bad_ctts)
            broken.write_bytes(raw)

            report = detect_mp4_ctts_anomaly(broken)
            self.assertTrue(report.has_anomaly)
            self.assertIn("truncated_ctts", report.reasons)

            existing_dest = root / "keep_me.mp4"
            existing_dest.write_bytes(b"ORIGINAL_CONTENT")
            with self.assertRaises(Mp4FormatError):
                fix_mp4_ctts(broken, output_path=existing_dest)
            self.assertEqual(existing_dest.read_bytes(), b"ORIGINAL_CONTENT")

            with self.assertRaises(ValueError):
                detect_mp4_ctts_anomaly(root)
            with self.assertRaises(ValueError):
                fix_mp4_ctts(broken, output_path=root)
            with self.assertRaises(FileNotFoundError):
                fix_mp4_ctts(root / "nonexistent.mp4")


class RatePacerTests(unittest.TestCase):
    def test_per_domain_pacing_with_deterministic_clock(self) -> None:
        now = [100.0]
        sleeps: list[float] = []

        def fake_clock() -> float:
            return now[0]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds

        pacer = RatePacer(min_interval_seconds=0.5, clock=fake_clock, sleeper=fake_sleep)
        self.assertEqual(pacer.wait("douyin.com"), 0.0)
        self.assertAlmostEqual(pacer.next_delay("douyin.com"), 0.5, places=6)
        # Different domain is completely independent.
        self.assertEqual(pacer.wait("bilibili.com"), 0.0)
        # Full URL normalizes to hostname.
        self.assertAlmostEqual(pacer.wait("https://douyin.com/video/123"), 0.5, places=6)
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 0.5, places=6)

        pacer.reset("douyin.com")
        self.assertEqual(pacer.wait("douyin.com"), 0.0)

    def test_thread_safe_concurrent_pacing_real_clock(self) -> None:
        pacer = RatePacer(min_interval_seconds=0.03)
        completion_times: list[float] = []
        other_delay: list[float] = []
        lock = threading.Lock()

        def worker_same() -> None:
            pacer.wait("www.douyin.com")
            with lock:
                completion_times.append(time.monotonic())

        def worker_other() -> None:
            delay = pacer.wait("other.example")
            other_delay.append(delay)

        start = time.monotonic()
        threads = [threading.Thread(target=worker_same) for _ in range(4)]
        other = threading.Thread(target=worker_other)
        for t in threads:
            t.start()
        other.start()
        for t in threads:
            t.join(timeout=3)
        other.join(timeout=3)

        elapsed = max(completion_times) - start
        self.assertEqual(len(completion_times), 4)
        self.assertGreaterEqual(elapsed, 0.08)
        self.assertEqual(other_delay, [0.0])

    def test_invalid_intervals_and_domains_raise(self) -> None:
        for bad in (-0.1, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                RatePacer(min_interval_seconds=bad)  # type: ignore[arg-type]
        pacer = RatePacer(0.1)
        for bad_domain in ("", "   ", "https://"):
            with self.assertRaises(ValueError):
                pacer.wait(bad_domain)


class IwaraRankingTests(unittest.TestCase):
    def test_best_prefers_source_and_numeric_skips_previews(self) -> None:
        entries = [
            {"name": "preview", "src": {"view": "https://cdn.example/video_preview.mp4"}, "height": 540},
            {"name": "360", "src": {"download": "https://cdn.example/360.mp4"}},
            {"name": "540", "src": {"download": "https://cdn.example/540.mp4"}},
            {"name": "Source", "src": {"download": "https://cdn.example/source.mp4"}},
        ]
        snapshot = [dict(e) for e in entries]

        full, previews = partition_iwara_sources(entries)
        self.assertEqual(len(full), 3)
        self.assertEqual(len(previews), 1)

        ranked_best = rank_iwara_sources(entries)
        self.assertEqual([e["name"] for e in ranked_best], ["Source", "540", "360"])

        ranked_540 = rank_iwara_sources(entries, preference="540p")
        self.assertEqual([e["name"] for e in ranked_540], ["540", "360", "Source"])

        # Even if requested resolution matches only a preview clip, full video wins and preview is skipped.
        no_full_720 = [
            {"name": "preview 720p", "src": {"view": "https://cdn.example/p720.mp4"}},
            {"name": "360", "src": {"download": "https://cdn.example/360.mp4"}},
            {"name": "Source", "src": {"download": "https://cdn.example/source.mp4"}},
        ]
        ranked_720 = rank_iwara_sources(no_full_720, preference="720")
        self.assertEqual([e["name"] for e in ranked_720], ["360", "Source"])

        # include_previews appends previews at the end.
        ranked_with_preview = rank_iwara_sources(entries, preference="best", include_previews=True)
        self.assertEqual([e["name"] for e in ranked_with_preview], ["Source", "540", "360", "preview"])

        # Input not mutated.
        self.assertEqual(entries, snapshot)

    def test_preview_only_fallback_and_validation(self) -> None:
        only_previews = [
            {"name": "preview 360", "src": {"view": "https://cdn.example/p360.mp4"}},
            {"name": "preview 540", "src": {"view": "https://cdn.example/p540.mp4"}},
        ]
        ranked = rank_iwara_sources(only_previews)
        self.assertEqual([e["name"] for e in ranked], ["preview 540", "preview 360"])
        self.assertEqual(rank_iwara_sources([]), [])

        with self.assertRaises(ValueError):
            rank_iwara_sources(only_previews, preference="bogus")
        with self.assertRaises(ValueError):
            rank_iwara_sources(["not-a-dict"])  # type: ignore[list-item]


if __name__ == "__main__":
    unittest.main()
