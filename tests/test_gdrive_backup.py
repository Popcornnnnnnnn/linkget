"""Offline loopback unit tests for Google Drive OAuth2 PKCE & resumable backup (G23)."""

from __future__ import annotations

import base64
import hashlib
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from linkget.gdrive_backup import (
    GDRIVE_SCOPE,
    GDriveAuthError,
    GDriveSignInRequired,
    GDriveUploadError,
    GoogleDriveUploader,
    LoopbackOAuthCallbackServer,
    OAuthClientConfig,
    RESUME_STATE_FILENAME,
    build_pkce_auth_request,
    exchange_auth_code,
    load_oauth_client_config,
    move_to_trash,
    redact_gdrive_secrets,
    refresh_access_token,
    validate_google_url,
)


class _MockGoogleDriveServer:
    """Stateful offline loopback server implementing Google OAuth token + Drive v3 resumable API."""

    def __init__(self) -> None:
        self.folders: dict[tuple[str, str], str] = {}
        self.files: list[dict[str, object]] = []
        self.sessions: dict[str, dict[str, object]] = {}
        self.fail_put_once_at_offset: int | None = None
        self.chunk_offsets_received: list[int] = []
        self.token_forms: list[dict[str, list[str]]] = []
        self.token_status = 200
        self._id_counter = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _next_id(self, prefix: str) -> str:
                outer._id_counter += 1
                return f"{prefix}_{outer._id_counter}"

            def _send_json(self, status: int, data: object, extra_headers: dict[str, str] | None = None) -> None:
                raw = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                query = parse_qs(parsed.query)
                if parsed.path == "/drive/v3/files":
                    q = (query.get("q") or [""])[0]
                    name_m = re.search(r"name = '([^']+)'", q)
                    parent_m = re.search(r"'([^']+)' in parents", q)
                    is_folder = "application/vnd.google-apps.folder" in q
                    name = name_m.group(1) if name_m else ""
                    parent = parent_m.group(1) if parent_m else "root"
                    if is_folder:
                        fid = outer.folders.get((parent, name))
                        files = [{"id": fid, "name": name}] if fid else []
                    else:
                        files = [
                            {"id": f["id"], "name": f["name"], "size": str(f["size"])}
                            for f in outer.files
                            if f["parent"] == parent and f["name"] == name
                        ]
                    self._send_json(200, {"files": files})
                    return
                self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)

                if parsed.path == "/token":
                    form = parse_qs(raw.decode("utf-8"))
                    outer.token_forms.append(form)
                    if outer.token_status != 200:
                        self._send_json(outer.token_status, {"error": "invalid_grant"})
                        return
                    grant = (form.get("grant_type") or [""])[0]
                    if grant == "authorization_code":
                        self._send_json(
                            200,
                            {
                                "access_token": "ya29.NEW_ACCESS_1",
                                "refresh_token": "1//NEW_REFRESH_1",
                                "token_type": "Bearer",
                                "expires_in": 3600,
                                "scope": GDRIVE_SCOPE,
                            },
                        )
                    else:
                        # Omit refresh_token on refresh (real Google behavior).
                        self._send_json(
                            200,
                            {
                                "access_token": "ya29.REFRESHED_ACCESS_2",
                                "token_type": "Bearer",
                                "expires_in": 3600,
                                "scope": GDRIVE_SCOPE,
                            },
                        )
                    return

                if parsed.path == "/drive/v3/files":
                    meta = json.loads(raw.decode("utf-8"))
                    parent = (meta.get("parents") or ["root"])[0]
                    name = meta["name"]
                    fid = self._next_id("fld")
                    outer.folders[(parent, name)] = fid
                    self._send_json(200, {"id": fid, "name": name})
                    return

                if parsed.path == "/upload/drive/v3/files":
                    meta = json.loads(raw.decode("utf-8"))
                    total = int(self.headers.get("X-Upload-Content-Length", "0"))
                    sid = self._next_id("sess")
                    outer.sessions[sid] = {
                        "name": meta["name"],
                        "parent": meta["parents"][0],
                        "total": total,
                        "buf": bytearray(),
                        "done": None,
                    }
                    session_url = f"{outer.base_url}/upload/session/{sid}"
                    self._send_json(200, {}, {"Location": session_url})
                    return

                self._send_json(404, {"error": "not_found"})

            def do_PUT(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                if not parsed.path.startswith("/upload/session/"):
                    self._send_json(404, {"error": "not_found"})
                    return
                sid = parsed.path.rsplit("/", 1)[-1]
                sess = outer.sessions.get(sid)
                if sess is None:
                    self._send_json(404, {"error": "session_expired"})
                    return

                length = int(self.headers.get("Content-Length", "0"))
                chunk = self.rfile.read(length)
                content_range = self.headers.get("Content-Range", "")
                buf: bytearray = sess["buf"]  # type: ignore[assignment]
                total: int = sess["total"]  # type: ignore[assignment]

                # Status probe: bytes */total
                if content_range.startswith("bytes */"):
                    if sess["done"] is not None:
                        self._send_json(200, sess["done"])
                        return
                    self.send_response(308)
                    if len(buf) > 0:
                        self.send_header("Range", f"bytes=0-{len(buf) - 1}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)
                if m is None:
                    self._send_json(400, {"error": "bad_range"})
                    return
                start, end, req_total = int(m.group(1)), int(m.group(2)), int(m.group(3))
                outer.chunk_offsets_received.append(start)

                if outer.fail_put_once_at_offset is not None and start == outer.fail_put_once_at_offset:
                    outer.fail_put_once_at_offset = None
                    self._send_json(503, {"error": "transient_failure"})
                    return

                if start != len(buf) or req_total != total:
                    self._send_json(400, {"error": "offset_mismatch"})
                    return
                buf.extend(chunk)

                if len(buf) < total:
                    self.send_response(308)
                    self.send_header("Range", f"bytes=0-{len(buf) - 1}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                file_id = self._next_id("file")
                record = {
                    "id": file_id,
                    "name": sess["name"],
                    "parent": sess["parent"],
                    "size": len(buf),
                    "data": bytes(buf),
                }
                outer.files.append(record)
                done_payload = {"id": file_id, "name": sess["name"], "size": str(len(buf))}
                sess["done"] = done_payload
                self._send_json(200, done_payload)

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    def __enter__(self) -> "_MockGoogleDriveServer":
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


class PkceAndOAuthTests(unittest.TestCase):
    def test_load_client_config_pkce_s256_and_callback_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "client_secret.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "installed": {
                            "client_id": "12345.apps.googleusercontent.com",
                            "client_secret": "SECRET_CLIENT_XYZ",
                            "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
                            "token_uri": "https://oauth2.googleapis.com/token",
                            "redirect_uris": ["http://127.0.0.1"],
                        }
                    }
                ),
                encoding="utf-8",
            )
            cfg = load_oauth_client_config(cfg_path)
            self.assertEqual(cfg.client_id, "12345.apps.googleusercontent.com")
            self.assertNotIn("SECRET_CLIENT_XYZ", repr(cfg))

            pkce = build_pkce_auth_request(cfg, port=54321)
            self.assertNotIn(pkce.code_verifier, repr(pkce))
            expected_challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(pkce.code_verifier.encode("ascii")).digest())
                .rstrip(b"=")
                .decode("ascii")
            )
            self.assertEqual(pkce.code_challenge, expected_challenge)
            query = parse_qs(urlsplit(pkce.auth_url).query)
            self.assertEqual(query["scope"], [GDRIVE_SCOPE])
            self.assertEqual(query["code_challenge_method"], ["S256"])

            # Real local loopback OAuth callback capture + CSRF state validation.
            with LoopbackOAuthCallbackServer(pkce.state) as cb:
                with urlopen(f"{cb.redirect_uri}?state={pkce.state}&code=AUTH_CODE_777", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                self.assertEqual(cb.wait_for_code(timeout=2), "AUTH_CODE_777")

            with LoopbackOAuthCallbackServer("expected_state") as cb:
                try:
                    with urlopen(f"{cb.redirect_uri}?state=wrong_state&code=EVIL", timeout=5):
                        pass
                except HTTPError as err:
                    err.close()
                with self.assertRaises(GDriveAuthError):
                    cb.wait_for_code(timeout=2)

    def test_token_exchange_refresh_and_secret_redaction(self) -> None:
        with _MockGoogleDriveServer() as server:
            cfg = OAuthClientConfig(
                client_id="cid_test",
                client_secret="SUPER_SECRET_CS",
                token_uri=f"{server.base_url}/token",
            )
            tok = exchange_auth_code(
                cfg,
                code="AUTH_CODE_SECRET",
                code_verifier="VERIFIER_SECRET_999",
                redirect_uri="http://127.0.0.1:9999/callback",
                allow_loopback=True,
            )
            self.assertEqual(tok.access_token, "ya29.NEW_ACCESS_1")
            self.assertEqual(tok.refresh_token, "1//NEW_REFRESH_1")
            self.assertNotIn("ya29.NEW_ACCESS_1", repr(tok))
            self.assertNotIn("1//NEW_REFRESH_1", repr(tok))

            refreshed = refresh_access_token(cfg, tok.refresh_token or "", allow_loopback=True)
            self.assertEqual(refreshed.access_token, "ya29.REFRESHED_ACCESS_2")
            self.assertEqual(refreshed.refresh_token, "1//NEW_REFRESH_1")

            # Auth error must redact all secrets.
            server.token_status = 400
            with self.assertRaises(GDriveAuthError) as ctx:
                exchange_auth_code(
                    cfg,
                    code="AUTH_CODE_SECRET",
                    code_verifier="VERIFIER_SECRET_999",
                    redirect_uri="http://127.0.0.1:9999/callback",
                    allow_loopback=True,
                )
            msg = str(ctx.exception)
            self.assertNotIn("SUPER_SECRET_CS", msg)
            self.assertNotIn("VERIFIER_SECRET_999", msg)
            self.assertNotIn("AUTH_CODE_SECRET", msg)

        class Rejecting:
            def __init__(self, body):
                self.body = body

            def open(self, request, timeout):
                raise HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO(self.body))

        # Only Google's own rejection means the user has to sign in again.
        google = OAuthClientConfig(client_id="cid_test", client_secret="cs", token_uri="https://oauth2.googleapis.com/token")
        for body, expected in ((b'{"error": "invalid_grant"}', GDriveSignInRequired),
                               (b'{"error": "invalid_request"}', GDriveAuthError), (b"", GDriveAuthError),
                               (b'{"error": "invalid_client"}', GDriveAuthError),
                               (b'{"error": {"code": 403}}', GDriveAuthError)):
            with self.subTest(body=body), self.assertRaises(GDriveAuthError) as ctx:
                refresh_access_token(google, "1//R", opener=Rejecting(body))
            self.assertIs(type(ctx.exception), expected)

        redacted = redact_gdrive_secrets(
            "Authorization: Bearer ya29.SECRET https://www.googleapis.com/x?access_token=abc&k=1",
            secrets_to_hide=("ya29.SECRET",),
        )
        self.assertNotIn("ya29.SECRET", redacted)
        self.assertNotIn("access_token=abc", redacted)
        with self.assertRaises(ValueError):
            validate_google_url("http://169.254.169.254/latest/meta-data/")


class ResumableUploadAndTrashTests(unittest.TestCase):
    def test_folder_hierarchy_chunked_resume_dedup_and_safe_trash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _MockGoogleDriveServer() as server:
            root = Path(tmp)
            state_dir = root / "state"
            trash_dir = root / "trash"
            local_file = root / "vacation.mp4"
            payload = (b"0123456789ABCDEF" * 320)  # 5120 bytes
            local_file.write_bytes(payload)

            # Fail at offset 2048 during first upload attempt to simulate crash/interruption!
            server.fail_put_once_at_offset = 2048
            uploader1 = GoogleDriveUploader(
                "ya29.VALID_TOKEN",
                state_dir=state_dir,
                api_base_url=server.base_url,
                upload_base_url=server.base_url,
                chunk_size=2048,
                allow_loopback=True,
                trash_dir=trash_dir,
            )
            with self.assertRaises(GDriveUploadError):
                uploader1.upload_file(
                    local_file,
                    category="Media",
                    site_or_provider="youtube",
                    year_month="2026-04",
                    trash_local_after_upload=True,
                )

            # On failure: local file MUST NOT be trashed, and durable resume state exists!
            self.assertTrue(local_file.is_file())
            self.assertFalse(trash_dir.exists())
            state_file = state_dir / RESUME_STATE_FILENAME
            self.assertTrue(state_file.is_file())
            self.assertEqual(server.chunk_offsets_received, [0, 2048])

            # Simulate restart with a brand new uploader instance -> resumes cleanly at byte 2048!
            progress_events: list[tuple[int, int]] = []
            uploader2 = GoogleDriveUploader(
                "ya29.VALID_TOKEN",
                state_dir=state_dir,
                api_base_url=server.base_url,
                upload_base_url=server.base_url,
                chunk_size=2048,
                allow_loopback=True,
                trash_dir=trash_dir,
            )
            res = uploader2.upload_file(
                local_file,
                category="Media",
                site_or_provider="youtube",
                year_month="2026-04",
                trash_local_after_upload=True,
                on_progress=lambda done, total: progress_events.append((done, total)),
            )

            self.assertEqual(res.status, "uploaded")
            self.assertEqual(res.remote_path, "LinkGet/Media/youtube/2026-04/vacation.mp4")
            self.assertEqual(res.total_bytes, len(payload))
            # Resumed from byte 2048 (only sent 2048..5120 = 3072 bytes on second run!).
            self.assertEqual(res.bytes_uploaded, len(payload) - 2048)
            self.assertEqual(server.chunk_offsets_received, [0, 2048, 2048, 4096])
            self.assertEqual(server.files[0]["data"], payload)
            self.assertEqual(progress_events[-1], (len(payload), len(payload)))
            # Local file safely moved to trash_dir (NOT deleted), and resume entry cleared.
            self.assertFalse(local_file.exists())
            self.assertIsNotNone(res.trashed_local_path)
            self.assertEqual(res.trashed_local_path.read_bytes(), payload)
            self.assertEqual(json.loads(state_file.read_text(encoding="utf-8")), {})

            # Re-uploading an identical file (same name + exact size) skips cleanly!
            local_copy = root / "vacation.mp4"
            local_copy.write_bytes(payload)
            dedup_res = uploader2.upload_file(
                local_copy,
                category="Media",
                site_or_provider="youtube",
                year_month="2026-04",
                trash_local_after_upload=True,
            )
            self.assertEqual(dedup_res.status, "skipped_existing")
            self.assertEqual(dedup_res.file_id, res.file_id)
            self.assertEqual(dedup_res.bytes_uploaded, 0)
            # Non-overwriting trash move created "vacation (2).mp4"!
            self.assertEqual(dedup_res.trashed_local_path.name, "vacation (2).mp4")
            self.assertTrue((trash_dir / "vacation.mp4").is_file())

    def test_move_to_trash_rejects_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                move_to_trash(root, trash_dir=root / "trash")


if __name__ == "__main__":
    unittest.main()
