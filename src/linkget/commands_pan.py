"""CLI subcommands for Go pan-engine, Telegram, and BitTorrent/Magnet transfers (G27-G30)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict
import getpass
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

if __package__:
    from . import accounts, agent_output, bilibili_auth, commands_onboarding, failures, onboarding_guide, pan_client, progress, runtime, secure_store
    from .output import status
else:
    import accounts, agent_output, bilibili_auth, commands_onboarding, failures, onboarding_guide, pan_client, progress, runtime, secure_store
    from output import status

PAN_COMMANDS = frozenset({"pan", "tg", "bt"})
CLOUD_LOGIN_PROVIDERS = ("baidu", "quark", "pan123", "pikpak")

OFFLINE_PROVIDER_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "name": "baidu",
        "display_name": "Baidu Netdisk",
        "kind": "cloud_drive",
        "auth_mode": "qr_or_cookie",
        "auth_required": True,
        "anonymous_supported": False,
        "supports_passcode": True,
        "supports_selective_files": True,
        "supports_staging_proof": True,
        "checksum_algorithms": ["md5"],
        "notes": "SVIP direct download or staging-proof temporary transfer.",
    },
    {
        "name": "quark",
        "display_name": "Quark Drive",
        "kind": "cloud_drive",
        "auth_mode": "qr_or_cookie",
        "auth_required": True,
        "anonymous_supported": False,
        "supports_passcode": True,
        "supports_selective_files": True,
        "supports_staging_proof": True,
        "checksum_algorithms": ["crc64-ecma"],
        "notes": "Direct download prioritized without occupying cloud quota.",
    },
    {
        "name": "pan123",
        "display_name": "123Pan",
        "kind": "cloud_drive",
        "auth_mode": "qr_or_token",
        "auth_required": False,
        "anonymous_supported": True,
        "supports_passcode": True,
        "supports_selective_files": True,
        "supports_staging_proof": True,
        "checksum_algorithms": ["md5"],
        "notes": "Uses sharer traffic first with staging-proof fallback.",
    },
    {
        "name": "mega",
        "display_name": "Mega.nz",
        "kind": "cloud_drive",
        "auth_mode": "none",
        "auth_required": False,
        "anonymous_supported": True,
        "supports_passcode": False,
        "supports_selective_files": True,
        "supports_staging_proof": False,
        "checksum_algorithms": ["mega-aes-ctr-mac"],
        "notes": "Public link/folder decryption via fragment key; no login required.",
    },
    {
        "name": "pikpak",
        "display_name": "PikPak",
        "kind": "cloud_drive",
        "auth_mode": "oauth",
        "auth_required": False,
        "anonymous_supported": True,
        "supports_passcode": True,
        "supports_selective_files": True,
        "supports_staging_proof": True,
        "checksum_algorithms": ["gcid"],
        "notes": "Images, audio, and videos <=120s supported without login; larger videos use OAuth.",
    },
    {
        "name": "telegram",
        "display_name": "Telegram",
        "kind": "messenger",
        "auth_mode": "qr_or_phone_2fa",
        "auth_required": True,
        "anonymous_supported": False,
        "supports_passcode": False,
        "supports_selective_files": True,
        "supports_staging_proof": False,
        "checksum_algorithms": ["sha256"],
        "notes": "Read-only channels/groups/bots/Saved Messages; private 1:1 DMs refused; IPv4-only dialer.",
    },
    {
        "name": "torrent",
        "display_name": "BitTorrent / Magnet / Thunder",
        "kind": "p2p",
        "auth_mode": "none",
        "auth_required": False,
        "anonymous_supported": True,
        "supports_passcode": False,
        "supports_selective_files": True,
        "supports_staging_proof": False,
        "checksum_algorithms": ["sha1", "sha256"],
        "notes": "No-upload download-only policy with strict private-torrent isolation.",
    },
    {
        "name": "direct",
        "display_name": "Direct HTTP/HTTPS",
        "kind": "http",
        "auth_mode": "none",
        "auth_required": False,
        "anonymous_supported": True,
        "supports_passcode": False,
        "supports_selective_files": False,
        "supports_staging_proof": False,
        "checksum_algorithms": ["md5", "sha256", "crc64-ecma", "crc64-iso"],
        "notes": "Multi-connection range transfer engine with stall watchdog and resume.",
    },
)


def default_pan_bin_path() -> Path:
    return accounts.directory().parent / "bin" / "linkget-pan"


def _pan_state_dir() -> Path:
    return accounts.directory().parent / "pan-state"


def _secret_store() -> secure_store.SecretStore:
    return secure_store.SecretStore(onboarding_guide.default_secret_store_root())


def _provider_secret_name(provider: str) -> str:
    norm = provider.strip().lower()
    if norm == "123pan":
        norm = "pan123"
    return f"pan_{norm}"


_CREDENTIAL_FIELDS = ("bduss", "cookie", "access_token", "refresh_token", "session_b64", "stoken")


def _save_provider_creds(provider: str, updates: dict[str, Any]) -> str:
    """Persist provider credentials encrypted at rest via LinkGet's SecretStore."""
    name = _provider_secret_name(provider)
    store = _secret_store()
    existing = _load_provider_creds(provider)
    merged = dict(existing)
    refreshed_auth = False
    for k, v in updates.items():
        if v not in (None, ""):
            merged[k] = v
            if k in _CREDENTIAL_FIELDS:
                refreshed_auth = True
    if refreshed_auth:
        merged.pop("session_expired", None)
        merged.pop("expired_reason", None)
    store.save_secret(name, json.dumps(merged, separators=(",", ":")).encode("utf-8"))
    return name


def _mark_provider_session_expired(provider: str, reason: str = "", *, checked: dict[str, Any] | None = None) -> bool:
    """Mark saved provider credentials as expired without deleting them.

    With `checked`, does nothing if a new sign-in replaced those credentials meanwhile.
    """
    existing = _load_provider_creds(provider)
    if not existing:
        return False
    if checked is not None and any(
        existing.get(field) != checked.get(field) for field in ("cookie", "bduss", "access_token")
    ):
        return False
    updated = dict(existing)
    updated["session_expired"] = True
    if reason:
        updated["expired_reason"] = failures.redact(reason)[:160]
    try:
        _secret_store().save_secret(
            _provider_secret_name(provider),
            json.dumps(updated, separators=(",", ":")).encode("utf-8"),
        )
        return True
    except (secure_store.SecretStoreError, OSError):
        return False


def _is_auth_expired_error(error: BaseException) -> bool:
    if isinstance(error, pan_client.PanAuthRequiredError):
        return True
    if getattr(error, "code", None) == -32003:
        return True
    lower = str(error).lower()
    return any(
        needle in lower
        for needle in (
            "authentication required",
            "session expired",
            "session invalid",
            "login required",
            "invalid bduss",
            "cookie expired",
        )
    )


def _load_provider_creds(provider: str) -> dict[str, Any]:
    """Load encrypted provider credentials if present; returns empty dict if absent."""
    name = _provider_secret_name(provider)
    try:
        raw = _secret_store().load_secret(name)
    except (secure_store.SecretStoreError, OSError):
        return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _emit_ndjson(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def parse_select_range(spec: str | None) -> list[int] | None:
    """Parse 1-based user selection spec (e.g. '1,3-5,8') into sorted 0-based indices."""
    if spec is None or not str(spec).strip():
        return None
    indices: set[int] = set()
    for part in str(spec).split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            pieces = token.split("-", 1)
            try:
                start = int(pieces[0].strip())
                end = int(pieces[1].strip())
            except ValueError as exc:
                raise ValueError(f"Invalid selection range {token!r}; expected positive integers like 1,3-5.") from exc
            if start < 1 or end < start:
                raise ValueError(f"Invalid selection range {token!r}; start must be >= 1 and <= end.")
            if end - start > 10000:
                raise ValueError(f"Selection range {token!r} is too large.")
            for num in range(start, end + 1):
                indices.add(num - 1)
        else:
            try:
                num = int(token)
            except ValueError as exc:
                raise ValueError(f"Invalid selection index {token!r}; expected positive integer.") from exc
            if num < 1:
                raise ValueError(f"Invalid selection index {token!r}; indices are 1-based.")
            indices.add(num - 1)
    if not indices:
        raise ValueError(f"Invalid selection specification {spec!r}; expected positive integers like 1,3-5.")
    return sorted(indices)


def _parse_explicit_select(raw_select: str | None) -> list[int] | None:
    """Parse explicit `--select`; reject empty/invalid values instead of downloading all files."""
    if raw_select is None:
        return None
    selected = parse_select_range(raw_select)
    if not selected:
        raise ValueError("--select requires at least one 1-based file index (for example: --select 1,3-5).")
    return selected


def _annotate_pan_select_indices(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Annotate non-directory pan items with 1-based `select_index` matching Go pan_download."""
    annotated: list[dict[str, Any]] = []
    next_select = 1
    for raw in items:
        item = dict(raw) if isinstance(raw, dict) else {}
        if item.get("is_dir"):
            item["select_index"] = None
        else:
            item["select_index"] = next_select
            next_select += 1
        annotated.append(item)
    return annotated


def _annotate_pan_search_select_indices(
    search_items: list[dict[str, Any]],
    full_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Map `pan search` matches to their true 1-based `select_index` in the full share list."""
    full_files = [
        item for item in _annotate_pan_select_indices(full_items)
        if not item.get("is_dir") and isinstance(item.get("select_index"), int)
    ]
    full_has_ids = any(str(f.get("id") or "") for f in full_files)
    full_has_paths = any(str(f.get("path") or "") for f in full_files)
    used_positions: set[int] = set()

    def _find_select_index(item: dict[str, Any]) -> int | None:
        item_id = str(item.get("id") or "")
        if item_id and full_has_ids:
            for pos, cand in enumerate(full_files):
                if pos not in used_positions and str(cand.get("id") or "") == item_id:
                    used_positions.add(pos)
                    return int(cand["select_index"])
            return None

        item_path = str(item.get("path") or "")
        if item_path and full_has_paths:
            for pos, cand in enumerate(full_files):
                if pos not in used_positions and str(cand.get("path") or "") == item_path:
                    used_positions.add(pos)
                    return int(cand["select_index"])
            return None

        item_name = str(item.get("name") or "")
        item_size = item.get("size")
        if item_name:
            if item_size is not None:
                for pos, cand in enumerate(full_files):
                    if pos not in used_positions and str(cand.get("name") or "") == item_name and cand.get("size") == item_size:
                        used_positions.add(pos)
                        return int(cand["select_index"])
            for pos, cand in enumerate(full_files):
                if pos not in used_positions and str(cand.get("name") or "") == item_name:
                    used_positions.add(pos)
                    return int(cand["select_index"])
        return None

    annotated: list[dict[str, Any]] = []
    for raw in search_items:
        item = dict(raw) if isinstance(raw, dict) else {}
        if item.get("is_dir"):
            item["select_index"] = None
        else:
            explicit = item.get("select_index")
            if isinstance(explicit, int) and not isinstance(explicit, bool) and explicit > 0:
                item["select_index"] = explicit
            else:
                item["select_index"] = _find_select_index(item)
        annotated.append(item)
    return annotated


def _annotate_torrent_files(files: list[Any]) -> tuple[list[Any], dict[str, int]]:
    annotated: list[Any] = []
    path_map: dict[str, int] = {}
    next_select = 1
    for raw in files:
        if not isinstance(raw, dict):
            annotated.append(raw)
            continue
        entry = dict(raw)
        if entry.get("is_dir"):
            entry["select_index"] = None
        else:
            raw_idx = entry.get("index")
            if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
                sel = raw_idx + 1
                next_select = max(next_select, sel + 1)
            else:
                sel = next_select
                next_select += 1
            entry["select_index"] = sel
            path_key = str(entry.get("path") or "")
            if path_key:
                path_map[path_key] = sel
        annotated.append(entry)
    return annotated, path_map


def _annotate_torrent_tree(node: Any, path_map: dict[str, int], counter: list[int]) -> Any:
    if not isinstance(node, dict):
        return node
    copy_node = dict(node)
    if copy_node.get("is_dir"):
        copy_node["select_index"] = None
    else:
        path_key = str(copy_node.get("path") or "")
        if path_key and path_key in path_map:
            copy_node["select_index"] = path_map[path_key]
        else:
            raw_idx = copy_node.get("index")
            if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
                sel = raw_idx + 1
                counter[0] = max(counter[0], sel + 1)
            else:
                sel = counter[0]
                counter[0] += 1
            copy_node["select_index"] = sel
    children = copy_node.get("children")
    if isinstance(children, list):
        copy_node["children"] = [_annotate_torrent_tree(child, path_map, counter) for child in children]
    return copy_node


def _annotate_torrent_select_indices(parsed: dict[str, Any]) -> dict[str, Any]:
    """Annotate torrent file entries and tree nodes with canonical 1-based `select_index`."""
    if not isinstance(parsed, dict):
        return parsed
    result = dict(parsed)
    path_map: dict[str, int] = {}
    if isinstance(result.get("torrent"), dict):
        meta = dict(result["torrent"])
        if isinstance(meta.get("files"), list):
            meta["files"], path_map = _annotate_torrent_files(meta["files"])
        if isinstance(meta.get("tree"), dict):
            meta["tree"] = _annotate_torrent_tree(meta["tree"], path_map, [1])
        result["torrent"] = meta
    if isinstance(result.get("files"), list):
        result["files"], top_map = _annotate_torrent_files(result["files"])
        path_map.update(top_map)
    if isinstance(result.get("tree"), dict):
        result["tree"] = _annotate_torrent_tree(result["tree"], path_map, [1])
    return result


def _find_ready_binary() -> Path | None:
    env_bin = os.environ.get("LINKGET_PAN_BIN", "").strip()
    if env_bin:
        cand = Path(env_bin).expanduser()
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    local_bin = default_pan_bin_path()
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return local_bin
    try:
        return pan_client.locate_pan_binary(auto_build=False)
    except pan_client.PanBinaryNotFoundError:
        return None


def _require_ready_binary(*, auto_build: bool = True) -> Path:
    binary = _find_ready_binary()
    if binary is not None:
        return binary
    if auto_build:
        return pan_client.build_pan_engine(output_path=default_pan_bin_path())
    raise pan_client.PanBinaryNotFoundError(
        f"linkget-pan binary not found; run `{pan_client.helper_setup_command()}` first."
    )


def _open_pan_client(*, auto_build: bool = True, on_event=None) -> pan_client.PanClient:
    binary = _require_ready_binary(auto_build=auto_build)
    return pan_client.PanClient(binary_path=binary, state_dir=_pan_state_dir(), on_event=on_event)


@contextmanager
def _transfer_client(args, source: str):
    """A client that shows how far its downloads are."""
    terminal = not (args.json or args.non_interactive or runtime.json_mode()) and sys.stderr.isatty()
    shown = progress.Transfer(source, terminal)
    try:
        with _open_pan_client(auto_build=True, on_event=shown) as client:
            yield client
    finally:
        shown.close()


def _setup_modes(args) -> None:
    if getattr(args, "non_interactive", False) or getattr(args, "json", False):
        runtime.set_non_interactive(True)
    if getattr(args, "json", False):
        runtime.set_json_mode(True)


def _emit_error(cmd_name: str, args, error: BaseException, *, exit_code: int = 1) -> int:
    if getattr(args, "json", False) or runtime.json_mode():
        agent_output.emit(agent_output.error_payload(cmd_name, error, exit_code=exit_code))
    else:
        status("Error", failures.redact(error), "31", stream=sys.stderr)
    return exit_code


def _detected_to_dict(item: pan_client.DetectedLink) -> dict[str, Any]:
    data = asdict(item)
    if data.get("provider") == "mega" and data.get("passcode"):
        # Never echo raw Mega decryption keys in plain passcode slots.
        data["passcode"] = ""
    return data


def _format_size(num_bytes: int) -> str:
    size = float(max(0, int(num_bytes or 0)))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024.0 or unit == "TiB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TiB"


def _resolve_folder(folder: Path | None) -> Path:
    dest = folder.expanduser() if folder is not None else Path.cwd()
    if dest.is_symlink():
        raise ValueError("Symbolic links are not permitted as output directories.")
    dest.mkdir(parents=True, exist_ok=True)
    return dest.resolve()


def _resolve_cloud_creds_for_url(url: str) -> tuple[str, dict[str, Any]]:
    try:
        det = pan_client.detect_link_fallback(url)
        provider = det.provider
    except pan_client.PanUnsupportedLinkError:
        provider = ""
    if provider == "123pan":
        provider = "pan123"
    if not provider:
        return "", {}
    return provider, _load_provider_creds(provider)


def _load_tg_api_creds() -> dict[str, Any]:
    try:
        creds = onboarding_guide.load_telegram_credentials(secret_store=_secret_store())
        return creds if isinstance(creds, dict) else {}
    except (secure_store.SecretStoreError, OSError):
        return {}


def _resolve_tg_params(args) -> dict[str, Any]:
    saved = _load_provider_creds("telegram")
    shared = _load_tg_api_creds()
    api_id = int(
        getattr(args, "api_id", 0)
        or os.environ.get("LINKGET_TG_API_ID")
        or saved.get("api_id")
        or shared.get("api_id")
        or 0
    )
    api_hash = str(
        getattr(args, "api_hash", "")
        or os.environ.get("LINKGET_TG_API_HASH")
        or saved.get("api_hash")
        or shared.get("api_hash")
        or ""
    ).strip()
    proxy_url = str(getattr(args, "proxy", "") or os.environ.get("LINKGET_TG_PROXY") or saved.get("proxy_url") or "").strip()
    session_b64 = str(saved.get("session_b64") or "").strip()
    return {
        "api_id": api_id,
        "api_hash": api_hash,
        "proxy_url": proxy_url,
        "session_b64": session_b64,
    }


def _fallback_parse_share(target: str, *, passcode: str = "", dialog_kind: str = "") -> dict[str, Any]:
    lowered = target.strip().lower()
    if dialog_kind.strip().lower() == "private_dm" or lowered.startswith("tg://user"):
        raise pan_client.PanPolicyRefusedError(
            -32005,
            "Private 1:1 Telegram DMs are refused by LinkGet's read-only privacy policy.",
        )
    detected = pan_client.detect_link_fallback(target)
    if detected is None:
        raise pan_client.PanUnsupportedLinkError(-32002, f"Unsupported or unrecognized pan/transfer target: {target}")
    effective_passcode = passcode or detected.passcode
    result: dict[str, Any] = {
        "provider": detected.provider,
        "kind": detected.kind,
        "detected": _detected_to_dict(detected),
        "passcode_present": bool(effective_passcode),
        "engine": "fallback",
        "note": f"Go pan-engine binary not found; run `{pan_client.helper_setup_command()}` for full share parsing and transfer execution.",
    }
    if detected.provider in {"torrent", "magnet"}:
        result["policy"] = {"no_upload": True, "drop_on_completion": True}
    return result


def _run_parse_share(
    target: str,
    *,
    passcode: str = "",
    fetch_remote: bool = False,
    dialog_kind: str = "",
) -> tuple[str, dict[str, Any]]:
    binary = _find_ready_binary()
    if binary is not None:
        with pan_client.PanClient(binary_path=binary, state_dir=_pan_state_dir()) as client:
            parsed = client.parse_share(
                target,
                passcode=passcode,
                fetch_remote=fetch_remote,
                dialog_kind=dialog_kind,
            )
        return "go", parsed
    return "fallback", _fallback_parse_share(target, passcode=passcode, dialog_kind=dialog_kind)


def _render_qr_terminal(qr_url: str, *, title: str, extra_hint: str = "") -> str:
    qr_ascii = bilibili_auth.render_qr_ascii(qr_url)
    if not runtime.json_mode():
        status("QR Login", title, "36")
        print(qr_ascii)
        if extra_hint:
            status("Code", extra_hint, "33")
        status("URL", qr_url)
    return qr_ascii


def _handle_pan_login(args) -> int:
    provider = args.provider.strip().lower()
    if provider == "123pan":
        provider = "pan123"
    if provider not in CLOUD_LOGIN_PROVIDERS:
        raise ValueError(f"Unsupported login provider {args.provider!r}; expected one of: {', '.join(CLOUD_LOGIN_PROVIDERS)}")

    qr_stream = bool(getattr(args, "qr_stream", False))
    if args.no_poll and qr_stream:
        raise ValueError("Do not combine --no-poll with --qr-stream.")

    if qr_stream:
        try:
            with _open_pan_client(auto_build=True) as client:
                qr_res = client.pan_login_qr(provider)
                session_id = str(qr_res.get("session_id") or "")
                qr_url = str(qr_res.get("qr_url") or qr_res.get("image_url") or "")
                expires_in = int(qr_res.get("expires_in") or 180)
                user_code = str(qr_res.get("user_code") or "")
                qr_event: dict[str, Any] = {
                    "event": "qr",
                    "provider": provider,
                    "status": "waiting",
                    "qr_url": qr_url,
                    "qr_is_image": provider == "baidu",
                    "session_id": session_id,
                    "expires_in": expires_in,
                }
                if user_code:
                    qr_event["user_code"] = user_code
                _emit_ndjson(qr_event)

                timeout_s = max(1, int(args.timeout or expires_in))
                poll_interval = max(0.01, float(args.poll_interval or qr_res.get("interval_seconds") or 2.0))
                deadline = time.monotonic() + timeout_s
                last_emitted = "waiting"

                while time.monotonic() < deadline:
                    poll = client.pan_login_poll(provider, session_id)
                    st = str(poll.get("status") or "waiting")
                    msg = str(poll.get("message") or "")
                    if st == "scanned":
                        if last_emitted != "scanned":
                            _emit_ndjson({
                                "event": "status",
                                "provider": provider,
                                "status": "scanned",
                            })
                            last_emitted = "scanned"
                    elif st == "confirmed":
                        creds = dict(poll.get("credentials") or {})
                        secret_name = _save_provider_creds(provider, creds)
                        account_info: dict[str, Any] = {}
                        try:
                            acct = client.pan_account_check(
                                provider,
                                cookie=str(creds.get("cookie") or ""),
                                bduss=str(creds.get("bduss") or ""),
                                stoken=str(creds.get("stoken") or ""),
                                access_token=str(creds.get("access_token") or ""),
                                account_id=str(creds.get("account_id") or ""),
                            )
                            account_info = dict(acct.get("account") or {})
                            if account_info.get("account_id"):
                                _save_provider_creds(provider, {"account_id": str(account_info["account_id"])})
                        except pan_client.PanEngineError:
                            pass
                        account_label = str(
                            account_info.get("username")
                            or account_info.get("nickname")
                            or account_info.get("account_id")
                            or ""
                        )
                        _emit_ndjson({
                            "event": "status",
                            "provider": provider,
                            "status": "confirmed",
                            "ok": True,
                            "account_label": account_label,
                            "authenticated": True,
                            "stored_secret": secret_name,
                            "account": account_info,
                        })
                        return 0
                    elif st == "expired":
                        _emit_ndjson({
                            "event": "status",
                            "provider": provider,
                            "status": "expired",
                            "ok": False,
                        })
                        return 1
                    elif st == "failed":
                        _emit_ndjson({
                            "event": "error",
                            "provider": provider,
                            "status": "failed",
                            "ok": False,
                            "error": failures.redact(msg or f"{provider} QR login failed"),
                        })
                        return 1
                    sleep_for = min(poll_interval, max(0.0, deadline - time.monotonic()))
                    if sleep_for > 0:
                        time.sleep(sleep_for)

                _emit_ndjson({
                    "event": "status",
                    "provider": provider,
                    "status": "expired",
                    "ok": False,
                })
                return 1
        except (OSError, ValueError, RuntimeError, pan_client.PanEngineError, secure_store.SecretStoreError) as error:
            _emit_ndjson({
                "event": "error",
                "provider": provider,
                "status": "failed",
                "ok": False,
                "error": failures.redact(error),
            })
            return 1

    with _open_pan_client(auto_build=True) as client:
        qr_res = client.pan_login_qr(provider)
        session_id = str(qr_res.get("session_id") or "")
        qr_url = str(qr_res.get("qr_url") or qr_res.get("image_url") or "")
        expires_in = int(qr_res.get("expires_in") or 180)
        user_code = str(qr_res.get("user_code") or "")
        qr_ascii = _render_qr_terminal(
            qr_url,
            title=f"Scan QR code with {provider} app to sign in",
            extra_hint=f"User code: {user_code}" if user_code else "",
        )

        if args.no_poll:
            payload: dict[str, Any] = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "pan login",
                "provider": provider,
                "status": "waiting",
                "session_id": session_id,
                "qr_url": qr_url,
                "qr_ascii": qr_ascii,
                "expires_in": expires_in,
            }
            if user_code:
                payload["user_code"] = user_code
            if args.json:
                agent_output.emit(payload)
            return 0

        timeout_s = max(1, int(args.timeout or expires_in))
        poll_interval = max(0.2, float(args.poll_interval or qr_res.get("interval_seconds") or 2.0))
        deadline = time.monotonic() + timeout_s
        last_status = "waiting"
        last_message = ""
        creds: dict[str, Any] = {}

        while time.monotonic() < deadline:
            remaining = max(0, int(deadline - time.monotonic()))
            if not args.json and not runtime.non_interactive():
                sys.stderr.write(f"\rWaiting for {provider} QR scan ({last_status})... {remaining:3d}s remaining ")
                sys.stderr.flush()
            poll = client.pan_login_poll(provider, session_id)
            last_status = str(poll.get("status") or "waiting")
            last_message = str(poll.get("message") or "")
            if last_status == "confirmed":
                creds = dict(poll.get("credentials") or {})
                break
            if last_status in {"expired", "failed"}:
                break
            sleep_for = min(poll_interval, max(0.0, deadline - time.monotonic()))
            if sleep_for > 0:
                time.sleep(sleep_for)

        if not args.json and not runtime.non_interactive():
            sys.stderr.write("\r" + " " * 72 + "\r")
            sys.stderr.flush()

        if last_status != "confirmed":
            raise RuntimeError(f"{provider} QR login did not complete (status={last_status}{': ' + last_message if last_message else ''})")

        secret_name = _save_provider_creds(provider, creds)
        account_info: dict[str, Any] = {}
        try:
            acct = client.pan_account_check(
                provider,
                cookie=str(creds.get("cookie") or ""),
                bduss=str(creds.get("bduss") or ""),
                stoken=str(creds.get("stoken") or ""),
                access_token=str(creds.get("access_token") or ""),
                account_id=str(creds.get("account_id") or ""),
            )
            account_info = dict(acct.get("account") or {})
            if account_info.get("account_id"):
                _save_provider_creds(provider, {"account_id": str(account_info["account_id"])})
        except pan_client.PanEngineError:
            pass

        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "pan login",
            "provider": provider,
            "status": "confirmed",
            "authenticated": True,
            "stored_secret": secret_name,
            "account": account_info,
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("Logged in", f"{provider} credentials encrypted in SecretStore ({secret_name})", "32")
        return 0


def _handle_pan_ls_or_search(args, *, is_search: bool) -> int:
    provider, creds = _resolve_cloud_creds_for_url(args.url)
    try:
        with _open_pan_client(auto_build=True) as client:
            common = dict(
                passcode=args.passcode or "",
                dir_path=args.dir_path or "",
                cookie=str(creds.get("cookie") or ""),
                bduss=str(creds.get("bduss") or ""),
                stoken=str(creds.get("stoken") or ""),
                access_token=str(creds.get("access_token") or ""),
                account_id=str(creds.get("account_id") or ""),
            )
            full_items: list[dict[str, Any]] = []
            if is_search:
                res = client.pan_search_files(args.url, args.keyword, **common)
                cmd_name = "pan search"
                if res.get("items"):
                    try:
                        full_res = client.pan_list_files(args.url, **{**common, "dir_path": ""})
                        full_items = list(full_res.get("items") or [])
                    except (pan_client.PanEngineError, RuntimeError):
                        full_items = []
            else:
                res = client.pan_list_files(args.url, **common)
                cmd_name = "pan ls"
    except pan_client.PanEngineError as exc:
        if provider and creds and _is_auth_expired_error(exc):
            _mark_provider_session_expired(provider, str(exc), checked=creds)
        raise

    if is_search:
        items = _annotate_pan_search_select_indices(list(res.get("items") or []), full_items)
    else:
        items = _annotate_pan_select_indices(list(res.get("items") or []))
    payload = {
        "schema_version": agent_output.SCHEMA_VERSION,
        "ok": True,
        "command": cmd_name,
        "provider": res.get("provider", ""),
        "share_id": res.get("share_id", ""),
        "url": res.get("url") or args.url,
        "count": len(items),
        "items": items,
    }
    if is_search:
        payload["keyword"] = args.keyword
    if args.json:
        agent_output.emit(payload)
    else:
        for item in items:
            kind = "DIR " if item.get("is_dir") else "FILE"
            if item.get("is_dir"):
                label = "[DIR]"
            elif item.get("select_index") is not None:
                label = f"[{item['select_index']}]"
            else:
                label = "[-]"
            status(label, f"{kind} {item.get('name', '')} ({_format_size(item.get('size', 0))})")
    return 0


def _handle_pan_get(args) -> int:
    selected = _parse_explicit_select(args.select)
    dest_dir = _resolve_folder(args.folder)
    provider, creds = _resolve_cloud_creds_for_url(args.url)
    try:
        with _transfer_client(args, provider or "direct") as client:
            res = client.pan_download(
                args.url,
                dest_dir,
                passcode=args.passcode or "",
                selected_files=selected,
                connections=args.connections,
                speed_limit=args.speed_limit,
                cookie=str(creds.get("cookie") or ""),
                bduss=str(creds.get("bduss") or ""),
                stoken=str(creds.get("stoken") or ""),
                access_token=str(creds.get("access_token") or ""),
                account_id=str(creds.get("account_id") or ""),
            )
    except pan_client.PanEngineError as exc:
        if provider and creds and _is_auth_expired_error(exc):
            _mark_provider_session_expired(provider, str(exc), checked=creds)
        raise
    downloaded = list(res.get("downloaded") or [])
    payload = {
        "schema_version": agent_output.SCHEMA_VERSION,
        "ok": True,
        "command": "pan get",
        "provider": res.get("provider", ""),
        "share_id": res.get("share_id", ""),
        "dest_dir": str(dest_dir),
        "count": len(downloaded),
        "downloaded": downloaded,
    }
    if args.json:
        agent_output.emit(payload)
    else:
        for entry in downloaded:
            status("Downloaded", f"{entry.get('name', '')} -> {entry.get('dest_path', '')}", "32")
            if entry.get("quota_warning"):
                status("Notice", str(entry["quota_warning"]), "33")
    return 0


def cmd_pan(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget pan",
        description="Cloud drive, BitTorrent/Magnet, and Telegram transfer engine commands (G27-G30).",
    )
    sub = parser.add_subparsers(dest="subcommand")

    p_prov = sub.add_parser("providers", help="List supported pan/transfer providers and auth capabilities")
    p_prov.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_prov.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_det = sub.add_parser("detect", help="Detect provider, share ID, passcode, or decoded thunder URL")
    p_det.add_argument("text", help="URL, magnet URI, thunder URI, or share text")
    p_det.add_argument("--all", dest="all_links", action="store_true", help="Detect all links in text")
    p_det.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_det.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_parse = sub.add_parser("parse", help="Parse a cloud share, .torrent, magnet, or Telegram link")
    p_parse.add_argument("target", help="Share URL, magnet URI, thunder URI, or local .torrent path")
    p_parse.add_argument("--passcode", default="", help="Optional share extraction passcode")
    p_parse.add_argument("--fetch-remote", action="store_true", help="Fetch live remote metadata when supported")
    p_parse.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_parse.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_build = sub.add_parser("build", help="Compile the Go pan-engine binary on demand")
    p_build.add_argument("--output", type=Path, help="Optional binary output path")
    p_build.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_build.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_login = sub.add_parser("login", help="Sign in to Baidu, Quark, 123Pan, or PikPak via terminal QR code")
    p_login.add_argument(
        "provider",
        type=lambda s: "pan123" if s.strip().lower() == "123pan" else s.strip().lower(),
        choices=CLOUD_LOGIN_PROVIDERS,
        help="Cloud drive provider",
    )
    p_login.add_argument("--timeout", type=int, default=180, help="QR poll timeout in seconds")
    p_login.add_argument("--poll-interval", type=float, default=2.0, help="QR poll interval in seconds")
    p_login.add_argument("--no-poll", action="store_true", help="Return QR session immediately without polling")
    p_login.add_argument("--qr-stream", action="store_true", help="Stream NDJSON QR lifecycle events in one process")
    p_login.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_login.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_ls = sub.add_parser("ls", help="List files inside a cloud share link")
    p_ls.add_argument("url", help="Cloud share URL (Baidu, Quark, 123Pan, Mega, PikPak)")
    p_ls.add_argument("--passcode", default="", help="Optional share extraction passcode")
    p_ls.add_argument("--dir", dest="dir_path", default="", help="Optional subfolder path")
    p_ls.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_ls.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_search = sub.add_parser("search", help="Search files recursively inside a cloud share link")
    p_search.add_argument("url", help="Cloud share URL")
    p_search.add_argument("keyword", help="Case-insensitive search keyword")
    p_search.add_argument("--passcode", default="", help="Optional share extraction passcode")
    p_search.add_argument("--dir", dest="dir_path", default="", help="Optional root subfolder path")
    p_search.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_search.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_get = sub.add_parser("get", help="Download files from a cloud share link")
    p_get.add_argument("url", help="Cloud share URL")
    p_get.add_argument("--passcode", default="", help="Optional share extraction passcode")
    p_get.add_argument("--select", default=None, help="1-based file index range to download (e.g. 1,3-5)")
    p_get.add_argument("--folder", type=Path, default=None, help="Destination output directory")
    p_get.add_argument("--connections", type=int, default=None, help="Parallel HTTP connections per file")
    p_get.add_argument("--speed-limit", type=int, default=None, help="Speed limit in bytes/sec")
    p_get.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_get.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    args = parser.parse_args(argv)
    if not args.subcommand:
        parser.print_help()
        return 0
    _setup_modes(args)

    try:
        if args.subcommand == "providers":
            binary = _find_ready_binary()
            if binary is not None:
                with pan_client.PanClient(binary_path=binary, state_dir=_pan_state_dir()) as client:
                    providers = [asdict(item) for item in client.list_providers()]
                engine_src = "go"
            else:
                providers = [dict(row) for row in OFFLINE_PROVIDER_CATALOG]
                engine_src = "offline_catalog"
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "pan providers",
                "engine": engine_src,
                "binary_ready": binary is not None,
                "count": len(providers),
                "providers": providers,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                for row in providers:
                    status(row["name"], f"{row['display_name']} · auth={row['auth_mode']}")
            return 0

        if args.subcommand == "detect":
            binary = _find_ready_binary()
            if binary is not None:
                with pan_client.PanClient(binary_path=binary, state_dir=_pan_state_dir()) as client:
                    raw = client.detect_link(args.text, all_links=bool(args.all_links))
                engine_src = "go"
            else:
                raw = (
                    pan_client.detect_all_links_fallback(args.text)
                    if args.all_links
                    else pan_client.detect_link_fallback(args.text)
                )
                engine_src = "fallback"
            if args.all_links:
                items = [_detected_to_dict(item) for item in (raw or [])]
                payload = {
                    "schema_version": agent_output.SCHEMA_VERSION,
                    "ok": True,
                    "command": "pan detect",
                    "engine": engine_src,
                    "count": len(items),
                    "links": items,
                }
            else:
                detected = _detected_to_dict(raw) if raw is not None else None
                payload = {
                    "schema_version": agent_output.SCHEMA_VERSION,
                    "ok": detected is not None,
                    "command": "pan detect",
                    "engine": engine_src,
                    "detected": detected,
                }
                if detected is None:
                    raise pan_client.PanUnsupportedLinkError(-32002, "No supported pan, magnet, thunder, or Telegram link detected.")
            if args.json:
                agent_output.emit(payload)
            else:
                if args.all_links:
                    for idx, item in enumerate(payload["links"], 1):
                        status(f"Link {idx}", f"{item['provider']} ({item['kind']}) · {item['url']}")
                else:
                    det = payload["detected"]
                    status("Provider", f"{det['provider']} ({det['kind']})")
                    if det.get("share_id"):
                        status("Share ID", str(det["share_id"]))
                    if det.get("passcode"):
                        status("Passcode", "detected")
            return 0

        if args.subcommand == "parse":
            target = args.target
            expanded = Path(target).expanduser()
            if expanded.is_symlink():
                raise ValueError("Symbolic links are not permitted for local torrent paths.")
            if expanded.is_file():
                target = str(expanded.resolve())
            engine_src, parsed = _run_parse_share(
                target,
                passcode=args.passcode,
                fetch_remote=bool(args.fetch_remote),
            )
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "pan parse",
                "engine": engine_src,
                "share": parsed,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("Provider", str(parsed.get("provider", "unknown")))
                status("Engine", engine_src)
            return 0

        if args.subcommand == "build":
            out_path = args.output.expanduser().resolve() if args.output else default_pan_bin_path()
            built = pan_client.build_pan_engine(output_path=out_path)
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "pan build",
                "binary_path": str(built),
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("Built", str(built), "32")
            return 0

        if args.subcommand == "login":
            return _handle_pan_login(args)

        if args.subcommand == "ls":
            return _handle_pan_ls_or_search(args, is_search=False)

        if args.subcommand == "search":
            return _handle_pan_ls_or_search(args, is_search=True)

        if args.subcommand == "get":
            return _handle_pan_get(args)

        return 0
    except (OSError, ValueError, RuntimeError, pan_client.PanEngineError, secure_store.SecretStoreError) as error:
        return _emit_error(f"pan {args.subcommand}", args, error)


def _handle_tg_login(args) -> int:
    tg_params = _resolve_tg_params(args)
    api_id = tg_params["api_id"]
    api_hash = tg_params["api_hash"]
    proxy_url = tg_params["proxy_url"]

    # Persist user-supplied API credentials/proxy encrypted at rest when provided.
    if getattr(args, "api_id", 0) or getattr(args, "api_hash", "") or getattr(args, "proxy", ""):
        _save_provider_creds(
            "telegram",
            {
                "api_id": api_id or None,
                "api_hash": api_hash or None,
                "proxy_url": proxy_url or None,
            },
        )
        if api_id and api_hash:
            try:
                onboarding_guide.save_telegram_credentials(api_id, api_hash, secret_store=_secret_store())
            except (ValueError, secure_store.SecretStoreError, OSError):
                pass

    use_phone = bool(args.phone) or bool(args.code) or bool(args.password)
    if args.qr and use_phone:
        raise ValueError("Choose either --qr or --phone for Telegram login, not both.")
    qr_stream = bool(getattr(args, "qr_stream", False))
    if args.no_poll and qr_stream:
        raise ValueError("Do not combine --no-poll with --qr-stream.")
    if qr_stream and use_phone:
        raise ValueError("--qr-stream applies to Telegram QR login only, not --phone.")

    if qr_stream:
        try:
            with _open_pan_client(auto_build=True) as client:
                qr_res = client.tg_login_qr(
                    action="start",
                    api_id=api_id,
                    api_hash=api_hash,
                    proxy_url=proxy_url,
                )
                session_id = str(qr_res.get("session_id") or "")
                login_url = str(qr_res.get("login_url") or qr_res.get("qr_url") or "")
                expires_in = int(qr_res.get("expires_in") or 60)
                _emit_ndjson({
                    "event": "qr",
                    "provider": "telegram",
                    "status": "waiting",
                    "qr_url": login_url,
                    "qr_is_image": False,
                    "session_id": session_id,
                    "expires_in": expires_in,
                })

                timeout_s = max(1, int(args.timeout or expires_in))
                poll_interval = max(0.01, float(args.poll_interval or 2.0))
                deadline = time.monotonic() + timeout_s
                last_emitted = "waiting"
                final_status = "expired"
                session_b64 = ""

                while time.monotonic() < deadline:
                    poll = client.tg_login_qr(action="poll", session_id=session_id)
                    st = str(poll.get("status") or "waiting")
                    if st == "scanned":
                        if last_emitted != "scanned":
                            _emit_ndjson({
                                "event": "status",
                                "provider": "telegram",
                                "status": "scanned",
                            })
                            last_emitted = "scanned"
                    elif st == "authorized":
                        session_b64 = str(poll.get("session_b64") or "")
                        final_status = "authorized"
                        break
                    elif st in {"needs_2fa", "expired", "failed"}:
                        final_status = st
                        break
                    sleep_for = min(poll_interval, max(0.0, deadline - time.monotonic()))
                    if sleep_for > 0:
                        time.sleep(sleep_for)

                if final_status == "needs_2fa":
                    pwd = str(args.password or "")
                    if pwd:
                        srp = client.tg_login_phone(step="verify_2fa", session_id=session_id, password=pwd)
                        final_status = str(srp.get("status") or "failed")
                        session_b64 = str(srp.get("session_b64") or "")
                    else:
                        _emit_ndjson({
                            "event": "error",
                            "provider": "telegram",
                            "status": "failed",
                            "ok": False,
                            "error": "Telegram account has 2FA enabled; pass --password or use phone + 2FA login.",
                        })
                        return 1

                if final_status == "authorized":
                    secret_name = _save_provider_creds(
                        "telegram",
                        {
                            "api_id": api_id or None,
                            "api_hash": api_hash or None,
                            "proxy_url": proxy_url or None,
                            "session_b64": session_b64,
                        },
                    )
                    _emit_ndjson({
                        "event": "status",
                        "provider": "telegram",
                        "status": "confirmed",
                        "ok": True,
                        "account_label": "Telegram",
                        "authenticated": True,
                        "stored_secret": secret_name,
                    })
                    return 0

                if final_status == "expired":
                    _emit_ndjson({
                        "event": "status",
                        "provider": "telegram",
                        "status": "expired",
                        "ok": False,
                    })
                    return 1

                _emit_ndjson({
                    "event": "error",
                    "provider": "telegram",
                    "status": "failed",
                    "ok": False,
                    "error": f"Telegram QR login did not complete (status={final_status})",
                })
                return 1
        except (OSError, ValueError, RuntimeError, pan_client.PanEngineError, secure_store.SecretStoreError) as error:
            _emit_ndjson({
                "event": "error",
                "provider": "telegram",
                "status": "failed",
                "ok": False,
                "error": failures.redact(error),
            })
            return 1

    with _open_pan_client(auto_build=True) as client:
        if use_phone:
            session_id = str(args.session_id or "")
            step_status = ""
            session_b64 = ""

            if not session_id:
                if not args.phone:
                    raise ValueError("--phone is required to start phone login.")
                sent = client.tg_login_phone(
                    step="send_code",
                    phone=args.phone,
                    api_id=api_id,
                    api_hash=api_hash,
                    proxy_url=proxy_url,
                )
                session_id = str(sent.get("session_id") or "")
                step_status = str(sent.get("status") or "needs_code")
                phone_code_hash = str(sent.get("phone_code_hash") or "")

                code = str(args.code or "").strip()
                if not code and not runtime.non_interactive() and not args.json:
                    code = input("Enter Telegram login code: ").strip()

                if not code:
                    payload = {
                        "schema_version": agent_output.SCHEMA_VERSION,
                        "ok": True,
                        "command": "tg login",
                        "mode": "phone",
                        "status": step_status,
                        "session_id": session_id,
                        "phone_code_hash": phone_code_hash,
                    }
                    if args.json:
                        agent_output.emit(payload)
                    else:
                        status("Telegram", f"code sent (session_id={session_id})", "36")
                    return 0

                verified = client.tg_login_phone(
                    step="verify_code",
                    session_id=session_id,
                    code=code,
                    phone_code_hash=phone_code_hash,
                )
                step_status = str(verified.get("status") or "")
                session_b64 = str(verified.get("session_b64") or "")
            elif args.code:
                verified = client.tg_login_phone(
                    step="verify_code",
                    session_id=session_id,
                    code=args.code,
                )
                step_status = str(verified.get("status") or "")
                session_b64 = str(verified.get("session_b64") or "")
            elif args.password:
                step_status = "needs_2fa"

            if step_status == "needs_2fa":
                pwd = str(args.password or "")
                if not pwd and not runtime.non_interactive() and not args.json:
                    pwd = getpass.getpass("Enter Telegram 2FA password: ")
                if not pwd:
                    payload = {
                        "schema_version": agent_output.SCHEMA_VERSION,
                        "ok": True,
                        "command": "tg login",
                        "mode": "phone",
                        "status": "needs_2fa",
                        "session_id": session_id,
                    }
                    if args.json:
                        agent_output.emit(payload)
                    else:
                        status("Telegram", "2FA password required", "33")
                    return 0
                srp = client.tg_login_phone(
                    step="verify_2fa",
                    session_id=session_id,
                    password=pwd,
                )
                step_status = str(srp.get("status") or "")
                session_b64 = str(srp.get("session_b64") or "")

            if step_status != "authorized":
                raise RuntimeError(f"Telegram phone login incomplete (status={step_status})")

            secret_name = _save_provider_creds(
                "telegram",
                {
                    "api_id": api_id or None,
                    "api_hash": api_hash or None,
                    "proxy_url": proxy_url or None,
                    "session_b64": session_b64,
                },
            )
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg login",
                "mode": "phone",
                "status": "authorized",
                "authenticated": True,
                "stored_secret": secret_name,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("Logged in", f"Telegram session encrypted in SecretStore ({secret_name})", "32")
            return 0

        # Default: QR login
        qr_res = client.tg_login_qr(
            action="start",
            api_id=api_id,
            api_hash=api_hash,
            proxy_url=proxy_url,
        )
        session_id = str(qr_res.get("session_id") or "")
        login_url = str(qr_res.get("login_url") or qr_res.get("qr_url") or "")
        expires_in = int(qr_res.get("expires_in") or 60)
        qr_ascii = _render_qr_terminal(login_url, title="Scan QR code in Telegram -> Settings -> Devices -> Link Desktop Device")

        if args.no_poll:
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg login",
                "mode": "qr",
                "status": "waiting",
                "session_id": session_id,
                "login_url": login_url,
                "qr_ascii": qr_ascii,
                "expires_in": expires_in,
            }
            if args.json:
                agent_output.emit(payload)
            return 0

        timeout_s = max(1, int(args.timeout or expires_in))
        poll_interval = max(0.2, float(args.poll_interval or 2.0))
        deadline = time.monotonic() + timeout_s
        last_status = "waiting"
        session_b64 = ""

        while time.monotonic() < deadline:
            remaining = max(0, int(deadline - time.monotonic()))
            if not args.json and not runtime.non_interactive():
                sys.stderr.write(f"\rWaiting for Telegram QR scan ({last_status})... {remaining:3d}s remaining ")
                sys.stderr.flush()
            poll = client.tg_login_qr(action="poll", session_id=session_id)
            last_status = str(poll.get("status") or "waiting")
            if last_status == "authorized":
                session_b64 = str(poll.get("session_b64") or "")
                break
            if last_status in {"needs_2fa", "expired"}:
                break
            sleep_for = min(poll_interval, max(0.0, deadline - time.monotonic()))
            if sleep_for > 0:
                time.sleep(sleep_for)

        if not args.json and not runtime.non_interactive():
            sys.stderr.write("\r" + " " * 72 + "\r")
            sys.stderr.flush()

        if last_status == "needs_2fa":
            pwd = str(args.password or "")
            if not pwd and not runtime.non_interactive() and not args.json:
                pwd = getpass.getpass("Enter Telegram 2FA password: ")
            if pwd:
                srp = client.tg_login_phone(step="verify_2fa", session_id=session_id, password=pwd)
                last_status = str(srp.get("status") or "")
                session_b64 = str(srp.get("session_b64") or "")

        if last_status != "authorized":
            raise RuntimeError(f"Telegram QR login did not complete (status={last_status})")

        secret_name = _save_provider_creds(
            "telegram",
            {
                "api_id": api_id or None,
                "api_hash": api_hash or None,
                "proxy_url": proxy_url or None,
                "session_b64": session_b64,
            },
        )
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "tg login",
            "mode": "qr",
            "status": "authorized",
            "authenticated": True,
            "stored_secret": secret_name,
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("Logged in", f"Telegram session encrypted in SecretStore ({secret_name})", "32")
        return 0


def cmd_tg(argv: list[str]) -> int:
    if argv and argv[0] == "setup":
        return commands_onboarding.cmd_tg_setup(argv[1:])
    parser = argparse.ArgumentParser(
        prog="linkget tg",
        description="Read-only Telegram channel/group/bot/Saved Messages inspection & downloads (refuses private 1:1 DMs).",
    )
    sub = parser.add_subparsers(dest="subcommand")

    sub.add_parser("setup", help="Configure Telegram API credentials encrypted at rest (auto-skipped if built-in)")

    p_parse = sub.add_parser("parse", help="Parse a Telegram t.me link and enforce privacy policy")
    p_parse.add_argument("url", help="Telegram URL (t.me/<channel>, t.me/c/<id>/<msg>, saved)")
    p_parse.add_argument("--dialog-kind", default="", help="Optional dialog classification hint")
    p_parse.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_parse.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_login = sub.add_parser("login", help="Authenticate read-only Telegram session via QR or phone + 2FA")
    p_login.add_argument("--qr", action="store_true", help="Sign in with terminal QR code (default)")
    p_login.add_argument("--phone", default="", help="Sign in with phone number (+E.164)")
    p_login.add_argument("--code", default="", help="Phone verification code")
    p_login.add_argument("--password", default="", help="2FA SRP password if enabled")
    p_login.add_argument("--session-id", default="", help="Continue an existing phone login session")
    p_login.add_argument("--api-id", type=int, default=0, help="Telegram API ID (stored encrypted)")
    p_login.add_argument("--api-hash", default="", help="Telegram API hash (stored encrypted)")
    p_login.add_argument("--proxy", default="", help="Optional IPv4 HTTP/SOCKS5 proxy URL")
    p_login.add_argument("--timeout", type=int, default=120, help="QR poll timeout in seconds")
    p_login.add_argument("--poll-interval", type=float, default=2.0, help="QR poll interval in seconds")
    p_login.add_argument("--no-poll", action="store_true", help="Return QR session immediately without polling")
    p_login.add_argument("--qr-stream", action="store_true", help="Stream NDJSON QR lifecycle events in one process")
    p_login.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_login.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_dlgs = sub.add_parser("dialogs", help="List accessible channels, groups, bots, and Saved Messages (excludes 1:1 DMs)")
    p_dlgs.add_argument("--limit", type=int, default=100, help="Maximum dialogs to fetch")
    p_dlgs.add_argument("--api-id", type=int, default=0, help="Optional Telegram API ID override")
    p_dlgs.add_argument("--api-hash", default="", help="Optional Telegram API hash override")
    p_dlgs.add_argument("--proxy", default="", help="Optional IPv4 HTTP/SOCKS5 proxy URL")
    p_dlgs.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_dlgs.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_scan = sub.add_parser("scan", help="Scan media in a Telegram channel, group, bot, or Saved Messages")
    p_scan.add_argument("target", help="Telegram URL (t.me/<channel>, t.me/c/<id>, saved)")
    p_scan.add_argument("--type", dest="media_type", choices=("video", "audio", "document", "all"), default="all", help="Media type filter")
    p_scan.add_argument("--keyword", default="", help="Optional filename/caption keyword filter")
    p_scan.add_argument("--limit", type=int, default=100, help="Maximum media items to return")
    p_scan.add_argument("--dialog-kind", default="", help="Optional dialog classification hint")
    p_scan.add_argument("--api-id", type=int, default=0, help="Optional Telegram API ID override")
    p_scan.add_argument("--api-hash", default="", help="Optional Telegram API hash override")
    p_scan.add_argument("--proxy", default="", help="Optional IPv4 HTTP/SOCKS5 proxy URL")
    p_scan.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_scan.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_get = sub.add_parser("get", help="Download media from a Telegram channel, group, bot, or Saved Messages")
    p_get.add_argument("target", help="Telegram URL (t.me/<channel>, t.me/<channel>/<msg>, saved)")
    p_get.add_argument("--select", default=None, help="1-based media index range to download (e.g. 1,3-5)")
    p_get.add_argument("--folder", type=Path, default=None, help="Destination output directory")
    p_get.add_argument("--type", dest="media_type", choices=("video", "audio", "document", "all"), default="all", help="Media type filter")
    p_get.add_argument("--limit", type=int, default=100, help="Maximum scanned items to consider")
    p_get.add_argument("--lanes", type=int, default=4, help="Parallel chunk download lanes (1-8)")
    p_get.add_argument("--dialog-kind", default="", help="Optional dialog classification hint")
    p_get.add_argument("--api-id", type=int, default=0, help="Optional Telegram API ID override")
    p_get.add_argument("--api-hash", default="", help="Optional Telegram API hash override")
    p_get.add_argument("--proxy", default="", help="Optional IPv4 HTTP/SOCKS5 proxy URL")
    p_get.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_get.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    args = parser.parse_args(argv)
    if not args.subcommand:
        parser.print_help()
        return 0
    _setup_modes(args)

    try:
        if args.subcommand == "parse":
            engine_src, parsed = _run_parse_share(args.url, dialog_kind=args.dialog_kind)
            if parsed.get("provider") not in {"telegram", None}:
                raise pan_client.PanUnsupportedLinkError(-32002, "Expected a Telegram link (t.me/... or saved).")
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg parse",
                "engine": engine_src,
                "telegram": parsed,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("Telegram", f"parsed via {engine_src}")
            return 0

        if args.subcommand == "login":
            return _handle_tg_login(args)

        if args.subcommand == "dialogs":
            tgp = _resolve_tg_params(args)
            with _open_pan_client(auto_build=True) as client:
                res = client.tg_dialogs(
                    limit=args.limit,
                    api_id=tgp["api_id"],
                    api_hash=tgp["api_hash"],
                    proxy_url=tgp["proxy_url"],
                    session_b64=tgp["session_b64"],
                )
            dialogs = list(res.get("dialogs") or [])
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg dialogs",
                "private_dm_refused": True,
                "count": len(dialogs),
                "dialogs": dialogs,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                for idx, dlg in enumerate(dialogs, 1):
                    status(f"[{idx}]", f"{dlg.get('kind', '')} · {dlg.get('title', '')} (id={dlg.get('id', '')})")
            return 0

        if args.subcommand == "scan":
            tgp = _resolve_tg_params(args)
            with _open_pan_client(auto_build=True) as client:
                res = client.tg_scan(
                    args.target,
                    media_type=args.media_type,
                    keyword=args.keyword,
                    limit=args.limit,
                    dialog_kind=args.dialog_kind,
                    api_id=tgp["api_id"],
                    api_hash=tgp["api_hash"],
                    proxy_url=tgp["proxy_url"],
                    session_b64=tgp["session_b64"],
                )
            items = list(res.get("items") or [])
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg scan",
                "dialog": res.get("dialog"),
                "count": len(items),
                "items": items,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                for idx, it in enumerate(items, 1):
                    status(f"[{idx}]", f"{it.get('kind', '')} · {it.get('file_name', '')} ({_format_size(it.get('size', 0))})")
            return 0

        if args.subcommand == "get":
            selected = _parse_explicit_select(args.select)
            dest_dir = _resolve_folder(args.folder)
            tgp = _resolve_tg_params(args)
            with _transfer_client(args, "telegram") as client:
                res = client.tg_download(
                    args.target,
                    dest_dir,
                    selected_files=selected,
                    media_type=args.media_type,
                    limit=args.limit,
                    lanes=args.lanes,
                    dialog_kind=args.dialog_kind,
                    api_id=tgp["api_id"],
                    api_hash=tgp["api_hash"],
                    proxy_url=tgp["proxy_url"],
                    session_b64=tgp["session_b64"],
                )
            downloaded = list(res.get("downloaded") or [])
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg get",
                "dialog": res.get("dialog"),
                "dest_dir": str(dest_dir),
                "count": len(downloaded),
                "downloaded": downloaded,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                for entry in downloaded:
                    status("Downloaded", f"{entry.get('file_name', '')} -> {entry.get('output_path', '')}", "32")
            return 0

        return 0
    except (OSError, ValueError, RuntimeError, pan_client.PanEngineError, secure_store.SecretStoreError) as error:
        return _emit_error(f"tg {args.subcommand}", args, error)


def cmd_bt(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget bt",
        description="Inspect & download Magnet links, .torrent files, and thunder:// URIs (strict no-upload policy).",
    )
    sub = parser.add_subparsers(dest="subcommand")

    p_insp = sub.add_parser("inspect", help="Inspect a magnet URI, .torrent file, bare infohash, or thunder:// link")
    p_insp.add_argument("target", help="Magnet URI, thunder:// URI, bare infohash, or local .torrent file")
    p_insp.add_argument("--fetch-remote", action="store_true", help="Fetch live magnet metadata via ut_metadata/DHT/trackers")
    p_insp.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_insp.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    p_get = sub.add_parser("get", help="Download a magnet URI, .torrent file, bare infohash, or thunder:// link (no seeding)")
    p_get.add_argument("target", help="Magnet URI, thunder:// URI, bare infohash, or local .torrent file")
    p_get.add_argument("--select", default=None, help="1-based file index range to download (e.g. 1,3-5)")
    p_get.add_argument("--folder", type=Path, default=None, help="Destination output directory")
    p_get.add_argument("--http-tracker-supplement", action="store_true", help="Supplement HTTP public trackers (non-private magnets only)")
    p_get.add_argument("--udp-blocked", action="store_true", help="Disable DHT/uTP and filter UDP trackers (non-private magnets only)")
    p_get.add_argument("--speed-limit", type=int, default=None, help="Download speed limit in bytes/sec")
    p_get.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_get.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    args = parser.parse_args(argv)
    if not args.subcommand:
        parser.print_help()
        return 0
    _setup_modes(args)
    try:
        target = args.target
        expanded = Path(target).expanduser()
        if expanded.is_symlink():
            raise ValueError("Symbolic links are not permitted for .torrent paths.")
        if expanded.is_file():
            target = str(expanded.resolve())

        if args.subcommand == "inspect":
            engine_src, parsed = _run_parse_share(target, fetch_remote=bool(args.fetch_remote))
            detected_info = parsed.get("detected") if isinstance(parsed.get("detected"), dict) else {}
            provider = parsed.get("provider") or detected_info.get("provider")
            decoded_from = detected_info.get("decoded_from") or ""
            if provider not in {"torrent", "magnet", "thunder"} and decoded_from != "thunder":
                raise pan_client.PanUnsupportedLinkError(-32002, "Expected a magnet URI, .torrent file, bare infohash, or thunder:// link.")
            annotated = _annotate_torrent_select_indices(parsed)
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "bt inspect",
                "engine": engine_src,
                "torrent": annotated,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("BitTorrent", f"inspected via {engine_src} (no-upload policy)")
            return 0

        if args.subcommand == "get":
            selected = _parse_explicit_select(args.select)
            dest_dir = _resolve_folder(args.folder)
            with _transfer_client(args, "torrent") as client:
                res = client.bt_download(
                    target,
                    dest_dir,
                    selected_files=selected,
                    enable_http_tracker_supplement=bool(args.http_tracker_supplement),
                    udp_blocked=bool(args.udp_blocked),
                    speed_limit=args.speed_limit,
                )
            report = dict(res.get("report") or {})
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "bt get",
                "task_id": res.get("task_id", ""),
                "dest_dir": str(dest_dir),
                "report": report,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                written = report.get("written_files") or []
                status("Completed", f"{len(written)} file(s) downloaded to {dest_dir} (uploaded=0, peers dropped)", "32")
            return 0

        return 0
    except (OSError, ValueError, RuntimeError, pan_client.PanEngineError) as error:
        return _emit_error(f"bt {args.subcommand}", args, error)


def dispatch_subcommand(tokens: list[str]) -> int | None:
    if not tokens:
        return None
    head = tokens[0]
    if head == "help" and len(tokens) == 2 and tokens[1] in PAN_COMMANDS:
        return dispatch_subcommand([tokens[1], "--help"])
    if head == "pan":
        return cmd_pan(tokens[1:])
    if head == "tg":
        return cmd_tg(tokens[1:])
    if head == "bt":
        return cmd_bt(tokens[1:])
    return None
