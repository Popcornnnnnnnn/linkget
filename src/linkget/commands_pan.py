"""CLI subcommands for Go pan-engine, Telegram, and BitTorrent/Magnet inspection (G27-G30)."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path
import sys
from typing import Any

if __package__:
    from . import accounts, agent_output, pan_client, runtime
    from .output import status
else:
    import accounts, agent_output, pan_client, runtime
    from output import status

PAN_COMMANDS = frozenset({"pan", "tg", "bt"})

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


def _find_ready_binary() -> Path | None:
    local_bin = default_pan_bin_path()
    if local_bin.is_file():
        return local_bin
    try:
        return pan_client.locate_pan_binary(auto_build=False)
    except pan_client.PanBinaryNotFoundError:
        return None


def _setup_modes(args) -> None:
    if getattr(args, "non_interactive", False) or getattr(args, "json", False):
        runtime.set_non_interactive(True)
    if getattr(args, "json", False):
        runtime.set_json_mode(True)


def _emit_error(cmd_name: str, args, error: BaseException, *, exit_code: int = 1) -> int:
    if getattr(args, "json", False) or runtime.json_mode():
        agent_output.emit(agent_output.error_payload(cmd_name, error, exit_code=exit_code))
    else:
        status("Error", str(error), "31", stream=sys.stderr)
    return exit_code


def _detected_to_dict(item: pan_client.DetectedLink) -> dict[str, Any]:
    data = asdict(item)
    if data.get("provider") == "mega" and data.get("passcode"):
        # Never echo raw Mega decryption keys in plain passcode slots.
        data["passcode"] = ""
    return data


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
        "note": "Go pan-engine binary not built yet; run `linkget pan build` for full share parsing and transfer execution.",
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
        with pan_client.PanClient(binary_path=binary, state_dir=accounts.directory().parent / "pan-state") as client:
            parsed = client.parse_share(
                target,
                passcode=passcode,
                fetch_remote=fetch_remote,
                dialog_kind=dialog_kind,
            )
        return "go", parsed
    return "fallback", _fallback_parse_share(target, passcode=passcode, dialog_kind=dialog_kind)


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

    args = parser.parse_args(argv)
    if not args.subcommand:
        parser.print_help()
        return 0
    _setup_modes(args)

    try:
        if args.subcommand == "providers":
            binary = _find_ready_binary()
            if binary is not None:
                with pan_client.PanClient(binary_path=binary, state_dir=accounts.directory().parent / "pan-state") as client:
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
                with pan_client.PanClient(binary_path=binary, state_dir=accounts.directory().parent / "pan-state") as client:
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

        return 0
    except (OSError, ValueError, RuntimeError, pan_client.PanEngineError) as error:
        return _emit_error(f"pan {args.subcommand}", args, error)


def cmd_tg(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget tg",
        description="Read-only Telegram channel/group/bot/Saved Messages inspection (refuses private 1:1 DMs).",
    )
    sub = parser.add_subparsers(dest="subcommand")
    p_parse = sub.add_parser("parse", help="Parse a Telegram t.me link and enforce privacy policy")
    p_parse.add_argument("url", help="Telegram URL (t.me/<channel>, t.me/c/<id>/<msg>, saved)")
    p_parse.add_argument("--dialog-kind", default="", help="Optional dialog classification hint")
    p_parse.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_parse.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

    args = parser.parse_args(argv)
    if not args.subcommand:
        parser.print_help()
        return 0
    _setup_modes(args)
    try:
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
    except (OSError, ValueError, RuntimeError, pan_client.PanEngineError) as error:
        return _emit_error("tg parse", args, error)


def cmd_bt(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget bt",
        description="Inspect Magnet links, .torrent files, and thunder:// URIs (no-upload download-only policy).",
    )
    sub = parser.add_subparsers(dest="subcommand")
    p_insp = sub.add_parser("inspect", help="Inspect a magnet URI, .torrent file, bare infohash, or thunder:// link")
    p_insp.add_argument("target", help="Magnet URI, thunder:// URI, bare infohash, or local .torrent file")
    p_insp.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_insp.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")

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
        engine_src, parsed = _run_parse_share(target)
        detected_info = parsed.get("detected") if isinstance(parsed.get("detected"), dict) else {}
        provider = parsed.get("provider") or detected_info.get("provider")
        decoded_from = detected_info.get("decoded_from") or ""
        if provider not in {"torrent", "magnet", "thunder"} and decoded_from != "thunder":
            raise pan_client.PanUnsupportedLinkError(-32002, "Expected a magnet URI, .torrent file, bare infohash, or thunder:// link.")
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "bt inspect",
            "engine": engine_src,
            "torrent": parsed,
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("BitTorrent", f"inspected via {engine_src} (no-upload policy)")
        return 0
    except (OSError, ValueError, RuntimeError, pan_client.PanEngineError) as error:
        return _emit_error("bt inspect", args, error)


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
