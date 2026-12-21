"""Offline unit tests for managed engine wheel hot-update & SHA-256 verification (G25)."""

from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import stat
import tempfile
import threading
import unittest
import zipfile

from linkget.engine_update import (
    DEFAULT_PYPI_BASE,
    IntegrityError,
    PackageReleaseInfo,
    activate_pending_overrides,
    check_deno_release,
    check_package_update,
    check_ytdlp_bundle_updates,
    install_wheel_override,
    is_prerelease,
    parse_version_key,
    resolve_engine_override_path,
    resolve_pypi_mirror,
    verify_binary_sha256,
    verify_override_integrity,
)


def _build_wheel_bytes(files: dict[str, bytes], *, symlink_name: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        if symlink_name is not None:
            info = zipfile.ZipInfo(symlink_name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


class _LoopbackPyPiServer:
    def __init__(self, routes: dict[str, bytes]) -> None:
        self.routes = routes
        self.paths_seen: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.paths_seen.append(self.path)
                body = outer.routes.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    def __enter__(self) -> "_LoopbackPyPiServer":
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class PyPiResolutionAndMirrorTests(unittest.TestCase):
    def test_mirror_precedence_and_validation(self) -> None:
        self.assertEqual(resolve_pypi_mirror(env={}), DEFAULT_PYPI_BASE)
        self.assertEqual(
            resolve_pypi_mirror(env={"LINKGET_PYPI_MIRROR": "https://mirrors.tuna.tsinghua.edu.cn/"}),
            "https://mirrors.tuna.tsinghua.edu.cn",
        )
        self.assertEqual(
            resolve_pypi_mirror(
                config_mirror="https://config.mirror.example/",
                env={"LINKGET_PYPI_MIRROR": "https://env.mirror.example/"},
            ),
            "https://config.mirror.example",
        )
        self.assertEqual(
            resolve_pypi_mirror(
                "https://explicit.mirror.example/",
                config_mirror="https://config.mirror.example/",
                env={"LINKGET_PYPI_MIRROR": "https://env.mirror.example/"},
            ),
            "https://explicit.mirror.example",
        )
        with self.assertRaises(ValueError):
            resolve_pypi_mirror("http://insecure.mirror.example")
        with self.assertRaises(ValueError):
            resolve_pypi_mirror("https://user:pass@mirror.example")

    def test_version_ordering_and_stable_vs_nightly_bundle(self) -> None:
        self.assertGreater(parse_version_key("2026.4.12"), parse_version_key("2026.4.2"))
        self.assertGreater(parse_version_key("2026.4.12"), parse_version_key("2026.4.12.dev1"))
        self.assertGreater(parse_version_key("2026.4.13.dev1"), parse_version_key("2026.4.12"))
        self.assertTrue(is_prerelease("2026.4.13.dev1"))
        self.assertFalse(is_prerelease("2026.4.12"))

        stable_whl = _build_wheel_bytes({"yt_dlp/__init__.py": b'VERSION = "2026.4.12"\n'})
        nightly_whl = _build_wheel_bytes({"yt_dlp/__init__.py": b'VERSION = "2026.4.13.dev1"\n'})
        ejs_whl = _build_wheel_bytes({"yt_dlp_ejs/__init__.py": b'VERSION = "0.5.0"\n'})
        stable_sha = hashlib.sha256(stable_whl).hexdigest()
        nightly_sha = hashlib.sha256(nightly_whl).hexdigest()
        ejs_sha = hashlib.sha256(ejs_whl).hexdigest()

        with _LoopbackPyPiServer({}) as server:
            server.routes["/pypi/yt-dlp/json"] = json.dumps(
                {
                    "releases": {
                        "2026.4.2": [
                            {
                                "filename": "yt_dlp-2026.4.2-py3-none-any.whl",
                                "packagetype": "bdist_wheel",
                                "url": f"{server.base_url}/files/yt_dlp-2026.4.2.whl",
                                "digests": {"sha256": stable_sha},
                            }
                        ],
                        "2026.4.12": [
                            {
                                "filename": "yt_dlp-2026.4.12-py3-none-any.whl",
                                "packagetype": "bdist_wheel",
                                "url": f"{server.base_url}/files/yt_dlp-2026.4.12.whl",
                                "digests": {"sha256": stable_sha},
                            }
                        ],
                        "2026.4.13.dev1": [
                            {
                                "filename": "yt_dlp-2026.4.13.dev1-py3-none-any.whl",
                                "packagetype": "bdist_wheel",
                                "url": f"{server.base_url}/files/yt_dlp-2026.4.13.dev1.whl",
                                "digests": {"sha256": nightly_sha},
                            }
                        ],
                        "2026.5.0": [
                            {
                                "filename": "yt_dlp-2026.5.0-py3-none-any.whl",
                                "packagetype": "bdist_wheel",
                                "yanked": True,
                                "url": f"{server.base_url}/files/yt_dlp-yanked.whl",
                                "digests": {"sha256": stable_sha},
                            }
                        ],
                    }
                }
            ).encode("utf-8")
            server.routes["/pypi/yt-dlp-ejs/json"] = json.dumps(
                {
                    "releases": {
                        "0.5.0": [
                            {
                                "filename": "yt_dlp_ejs-0.5.0-py3-none-any.whl",
                                "packagetype": "bdist_wheel",
                                "url": f"{server.base_url}/files/yt_dlp_ejs-0.5.0.whl",
                                "digests": {"sha256": ejs_sha},
                            }
                        ]
                    }
                }
            ).encode("utf-8")

            stable_info = check_package_update(
                "yt-dlp",
                channel="stable",
                current_version="2026.4.2",
                mirror_url=server.base_url,
                allow_loopback=True,
            )
            self.assertEqual(stable_info.version, "2026.4.12")
            self.assertTrue(stable_info.update_available)

            nightly_info = check_package_update(
                "yt-dlp",
                channel="nightly",
                current_version="2026.4.12",
                mirror_url=server.base_url,
                allow_loopback=True,
            )
            self.assertEqual(nightly_info.version, "2026.4.13.dev1")
            self.assertTrue(nightly_info.update_available)

            bundle = check_ytdlp_bundle_updates(
                channel="stable",
                current_versions={"yt-dlp": "2026.4.12", "yt-dlp-ejs": "0.4.0"},
                mirror_url=server.base_url,
                allow_loopback=True,
            )
            self.assertFalse(bundle["yt-dlp"].update_available)
            self.assertTrue(bundle["yt-dlp-ejs"].update_available)


class SupplyChainStagingAndIntegrityTests(unittest.TestCase):
    def test_sha256_mismatch_and_zip_slip_rejected_before_activation(self) -> None:
        good_whl = _build_wheel_bytes({"yt_dlp/__init__.py": b"ok = True\n"})
        tampered_whl = _build_wheel_bytes({"yt_dlp/__init__.py": b"evil = True\n"})
        expected_sha = hashlib.sha256(good_whl).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "engine_overrides"
            rel = PackageReleaseInfo(
                package="yt-dlp",
                version="2026.4.12",
                wheel_filename="yt_dlp-2026.4.12-py3-none-any.whl",
                wheel_url="https://files.pythonhosted.org/yt_dlp.whl",
                sha256=expected_sha,
                channel="stable",
                update_available=True,
            )
            with self.assertRaises(IntegrityError):
                install_wheel_override(rel, root, fetcher=lambda _u: tampered_whl)
            # Refused download must leave zero wheel files and zero extracted dirs.
            self.assertEqual(list((root / "downloads").iterdir()), [])
            self.assertFalse((root / "pending" / "yt-dlp").exists())
            self.assertFalse((root / "active" / "yt-dlp").exists())

            # Zip-slip traversal entry inside an otherwise SHA-256-matched wheel is rejected.
            slip_whl = _build_wheel_bytes({"../escape.py": b"pwned"})
            slip_rel = PackageReleaseInfo(
                package="yt-dlp",
                version="2026.4.12",
                wheel_filename="yt_dlp-slip.whl",
                wheel_url="https://files.pythonhosted.org/slip.whl",
                sha256=hashlib.sha256(slip_whl).hexdigest(),
                channel="stable",
                update_available=True,
            )
            with self.assertRaises(IntegrityError):
                install_wheel_override(slip_rel, root, fetcher=lambda _u: slip_whl)
            self.assertFalse((root / "escape.py").exists())

            # Symlink member inside wheel is rejected.
            sym_whl = _build_wheel_bytes({"yt_dlp/__init__.py": b"ok"}, symlink_name="yt_dlp/link.py")
            sym_rel = PackageReleaseInfo(
                package="yt-dlp",
                version="2026.4.12",
                wheel_filename="yt_dlp-sym.whl",
                wheel_url="https://files.pythonhosted.org/sym.whl",
                sha256=hashlib.sha256(sym_whl).hexdigest(),
                channel="stable",
                update_available=True,
            )
            with self.assertRaises(IntegrityError):
                install_wheel_override(sym_rel, root, fetcher=lambda _u: sym_whl)

    def test_atomic_staging_activation_and_corruption_fallback(self) -> None:
        whl_v1 = _build_wheel_bytes(
            {"yt_dlp/__init__.py": b'VERSION = "1"\n', "yt_dlp/core.py": b"def run(): return 1\n"}
        )
        whl_v2 = _build_wheel_bytes(
            {"yt_dlp/__init__.py": b'VERSION = "2"\n', "yt_dlp/core.py": b"def run(): return 2\n"}
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "engine_overrides"
            system_fallback = Path(tmp) / "system_engines"
            system_fallback.mkdir()

            rel1 = PackageReleaseInfo(
                package="yt-dlp",
                version="2026.4.1",
                wheel_filename="yt_dlp-2026.4.1-py3-none-any.whl",
                wheel_url="https://files.pythonhosted.org/v1.whl",
                sha256=hashlib.sha256(whl_v1).hexdigest(),
                channel="stable",
                update_available=True,
            )
            staged1 = install_wheel_override(rel1, root, fetcher=lambda _u: whl_v1, activate_now=False)
            self.assertFalse(staged1.activated)
            self.assertTrue((root / "pending" / "yt-dlp").is_dir())
            self.assertFalse((root / "active" / "yt-dlp").exists())

            # Next startup activates pending/ atomically and verifies every file.
            resolved1 = resolve_engine_override_path(root, fallback_path=system_fallback)
            self.assertEqual(resolved1.source, "override")
            self.assertEqual(resolved1.versions, {"yt-dlp": "2026.4.1"})
            self.assertIsNone(resolved1.fallback_reason)
            self.assertFalse((root / "pending" / "yt-dlp").exists())

            # Staging v2 leaves v1 active untouched mid-process.
            rel2 = PackageReleaseInfo(
                package="yt-dlp",
                version="2026.4.12",
                wheel_filename="yt_dlp-2026.4.12-py3-none-any.whl",
                wheel_url="https://files.pythonhosted.org/v2.whl",
                sha256=hashlib.sha256(whl_v2).hexdigest(),
                channel="stable",
                update_available=True,
            )
            install_wheel_override(rel2, root, fetcher=lambda _u: whl_v2, activate_now=False)
            self.assertIn('VERSION = "1"', (root / "active" / "yt-dlp" / "yt_dlp" / "__init__.py").read_text())
            activated = activate_pending_overrides(root)
            self.assertEqual(activated, {"yt-dlp": "2026.4.12"})
            self.assertIn('VERSION = "2"', (root / "active" / "yt-dlp" / "yt_dlp" / "__init__.py").read_text())

            # Tampering a single byte triggers automatic fallback to system engines!
            target_py = root / "active" / "yt-dlp" / "yt_dlp" / "core.py"
            original_bytes = target_py.read_bytes()
            target_py.write_bytes(original_bytes + b"# tampered\n")

            report = verify_override_integrity(root)
            self.assertFalse(report.valid)
            fallback_res = resolve_engine_override_path(root, fallback_path=system_fallback)
            self.assertEqual(fallback_res.source, "system")
            self.assertEqual(fallback_res.paths, (system_fallback,))
            self.assertIsNotNone(fallback_res.fallback_reason)

            # Restoring file makes it valid again; injecting an extra unverified file fails integrity!
            target_py.write_bytes(original_bytes)
            self.assertTrue(verify_override_integrity(root).valid)
            (root / "active" / "yt-dlp" / "injected.py").write_text("print('pwn')\n", encoding="utf-8")
            self.assertFalse(verify_override_integrity(root).valid)


class DenoVerificationTests(unittest.TestCase):
    def test_verify_binary_sha256_and_check_deno_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_path = Path(tmp) / "deno"
            data = b"fake-deno-binary-bytes"
            bin_path.write_bytes(data)
            good_sha = hashlib.sha256(data).hexdigest()

            self.assertTrue(verify_binary_sha256(bin_path, good_sha))
            self.assertFalse(verify_binary_sha256(bin_path, "0" * 64))
            with self.assertRaises(ValueError):
                verify_binary_sha256(bin_path, "not-a-sha256")

        with _LoopbackPyPiServer({}) as server:
            server.routes["/deno/sha"] = f"{good_sha}  deno-aarch64-apple-darwin.zip\n".encode("utf-8")
            server.routes["/deno/latest"] = json.dumps(
                {
                    "tag_name": "v2.3.1",
                    "assets": [
                        {
                            "name": "deno-aarch64-apple-darwin.zip",
                            "browser_download_url": f"{server.base_url}/deno/zip",
                        },
                        {
                            "name": "deno-aarch64-apple-darwin.zip.sha256sum",
                            "browser_download_url": f"{server.base_url}/deno/sha",
                        },
                    ],
                }
            ).encode("utf-8")

            info = check_deno_release(
                arch="aarch64-apple-darwin",
                current_version="2.2.0",
                api_url=f"{server.base_url}/deno/latest",
                allow_loopback=True,
            )
            self.assertEqual(info.version, "2.3.1")
            self.assertEqual(info.sha256, good_sha)
            self.assertTrue(info.update_available)


if __name__ == "__main__":
    unittest.main()
