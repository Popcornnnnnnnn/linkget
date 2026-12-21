"""CLI commands for zero-jargon onboarding, guides, Telegram setup, and MenuBar install."""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

if __package__:
    from . import agent_output, failures, onboarding_guide, runtime, secure_store
    from .output import status
else:
    import agent_output, failures, onboarding_guide, runtime, secure_store
    from output import status

ONBOARDING_COMMANDS = frozenset({"setup", "guide", "install-menubar"})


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


def _default_menubar_build_script() -> Path:
    pkg_candidate = Path(__file__).resolve().parents[2] / "macos" / "MenuBar" / "build.py"
    if pkg_candidate.is_file():
        return pkg_candidate
    cwd_candidate = Path.cwd() / "macos" / "MenuBar" / "build.py"
    if cwd_candidate.is_file():
        return cwd_candidate
    return pkg_candidate


def _default_menubar_dest() -> Path:
    return Path.home() / "Applications"


def _build_menubar_bundle(build_script: Path, dest_dir: Path) -> Path:
    proc = subprocess.run(
        [sys.executable, str(build_script), str(dest_dir)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        tail = "\n".join(detail.splitlines()[-6:]) if detail else f"exit code {proc.returncode}"
        raise RuntimeError(f"Failed to build LinkGetMenuBar.app: {tail}")
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if lines:
        return Path(lines[-1])
    return dest_dir / "LinkGet.app"


def _shared_secret_store() -> secure_store.SecretStore:
    if __package__:
        from . import commands_pan
    else:
        import commands_pan  # type: ignore[no-redef]
    return commands_pan._secret_store()


def cmd_setup(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget setup",
        description="First-run interactive setup or per-feature guided onboarding (non-blocking in --non-interactive/--json mode).",
    )
    parser.add_argument(
        "topic",
        nargs="?",
        default=None,
        help="Optional topic wizard: weixin, bilibili, telegram, gdrive, pan, menubar",
    )
    parser.add_argument("--lang", choices=list(onboarding_guide.SUPPORTED_LANGS), default="zh", help="Output language (zh or en)")
    parser.add_argument("--destination", choices=("photos", "folder", "cwd"), default=None, help="Set default save destination without prompting")
    parser.add_argument("--folder", type=Path, default=None, help="Folder path when --destination folder is chosen")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output (non-blocking)")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt; return environment snapshot and next steps")
    args = parser.parse_args(argv)
    _setup_modes(args)
    non_interactive = bool(args.non_interactive or args.json or not runtime.is_interactive())
    chosen = onboarding_guide.normalize_lang(args.lang)

    try:
        store = _shared_secret_store()
        if args.topic:
            payload = onboarding_guide.run_feature_wizard(
                args.topic,
                lang=chosen,
                non_interactive=non_interactive,
                as_json=bool(args.json),
                secret_store=store,
                output_fn=(None if args.json else print),
            )
            if args.json:
                agent_output.emit(payload)
            else:
                guide_info = payload.get("guide") or {}
                status("Setup", f"{guide_info.get('title', args.topic)} · {'ready' if payload.get('ready') else 'pending'}")
                if payload.get("message"):
                    status("Note", str(payload["message"]), "32")
                if payload.get("next_command"):
                    status("Next", str(payload["next_command"]))
            return 0 if payload.get("ok", True) else 1

        payload = onboarding_guide.run_first_run_setup(
            lang=chosen,
            non_interactive=non_interactive,
            as_json=bool(args.json),
            default_destination=args.destination,
            folder_path=args.folder,
            output_fn=(None if args.json else print),
            env_kwargs={"secret_store": store},
        )
        if args.json:
            agent_output.emit(payload)
        else:
            env_info = payload["environment"]
            proxy_label = env_info["proxy"]["redacted_url"] or ("direct (no proxy)" if chosen == "en" else "直连（未检测到系统代理）")
            dest = payload["destination"]
            dest_label = dest.get("path") if dest.get("mode") == "folder" else dest.get("mode", "photos")
            status("Environment", "Ready" if payload["ready"] else "Missing required tools", "32" if payload["ready"] else "33")
            status("Proxy", proxy_label)
            status("Destination", str(dest_label))
            for rec in payload.get("recommended_actions") or []:
                status(rec["priority"].capitalize(), f"{rec['title']} -> {rec['command']}")
        return 0
    except (OSError, ValueError, RuntimeError, secure_store.SecretStoreError) as error:
        return _emit_error("setup", args, error)


def cmd_guide(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget guide",
        description="Show zero-jargon bilingual step-by-step setup guides (weixin, bilibili, telegram, gdrive, pan, menubar).",
    )
    parser.add_argument(
        "topic",
        nargs="?",
        default=None,
        help="Optional topic: weixin, bilibili, telegram, gdrive, pan, menubar (omit to list all)",
    )
    parser.add_argument("--lang", choices=list(onboarding_guide.SUPPORTED_LANGS), default="zh", help="Output language (zh or en)")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)
    chosen = onboarding_guide.normalize_lang(args.lang)

    try:
        if not args.topic:
            guides = onboarding_guide.list_setup_guides(lang=chosen)
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "guide",
                "lang": chosen,
                "count": len(guides),
                "guides": guides,
            }
            if args.json:
                agent_output.emit(payload)
            else:
                for item in guides:
                    status(item["topic"], f"{item['title']} · {item['quick_command']}")
            return 0

        guide = onboarding_guide.get_setup_guide(args.topic)
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "guide",
            "lang": chosen,
            "topic": guide.topic,
            "guide": guide.to_dict(lang=chosen),
        }
        if args.json:
            agent_output.emit(payload)
        else:
            print(onboarding_guide.render_setup_guide_text(guide.topic, lang=chosen))
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_error("guide", args, error)


def cmd_tg_setup(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget tg setup",
        description="Configure Telegram API credentials encrypted at rest (automatically skipped when pan-engine has built-in credentials).",
    )
    parser.add_argument("--api-id", default=None, help="Telegram App api_id (digits from https://my.telegram.org/apps)")
    parser.add_argument("--api-hash", default=None, help="Telegram App api_hash (32-char hex from https://my.telegram.org/apps)")
    parser.add_argument("--lang", choices=list(onboarding_guide.SUPPORTED_LANGS), default="zh", help="Output language (zh or en)")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt; inspect status or save provided flags")
    args = parser.parse_args(argv)
    _setup_modes(args)
    chosen = onboarding_guide.normalize_lang(args.lang)
    non_interactive = bool(args.non_interactive or args.json or not runtime.is_interactive())

    try:
        if (args.api_id is not None) ^ (args.api_hash is not None):
            raise ValueError("Provide both --api-id and --api-hash together (or omit both for interactive/status mode).")

        store = _shared_secret_store()
        builtin = onboarding_guide.detect_pan_engine_telegram_builtin()
        if builtin["available"]:
            msg = (
                "检测到 linkget-pan 已内置 Telegram 凭据，已自动跳过 API 申请步骤，直接运行 `linkget tg login --qr` 即可！"
                if chosen == "zh"
                else "Built-in Telegram credentials detected in linkget-pan — skipped API registration. Run `linkget tg login --qr` directly."
            )
            payload: dict[str, Any] = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg setup",
                "lang": chosen,
                "telegram_builtin": True,
                "skip_api_wizard": True,
                "ready": True,
                "message": msg,
                "builtin_credentials": builtin,
                "next_command": "linkget tg login --qr",
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("Telegram", msg, "32")
                status("Next", "linkget tg login --qr")
            return 0

        if args.api_id is not None and args.api_hash is not None:
            saved = onboarding_guide.save_telegram_credentials(
                args.api_id,
                args.api_hash,
                secret_store=store,
            )
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "tg setup",
                "lang": chosen,
                "telegram_builtin": False,
                "skip_api_wizard": False,
                "ready": True,
                "configured": True,
                "api_id": saved["api_id"],
                "api_hash_masked": saved["api_hash_masked"],
                "secret_name": saved["secret_name"],
                "next_command": "linkget tg login --qr",
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("Saved", f"Telegram API credentials encrypted ({saved['secret_name']}, hash={saved['api_hash_masked']})", "32")
                status("Next", "linkget tg login --qr")
            return 0

        if not non_interactive:
            wizard_res = onboarding_guide.run_feature_wizard(
                "telegram",
                lang=chosen,
                non_interactive=False,
                as_json=False,
                secret_store=store,
                output_fn=print,
            )
            if wizard_res.get("credentials_saved"):
                saved = wizard_res["credentials_saved"]
                status("Saved", f"Telegram API credentials encrypted ({saved['secret_name']}, hash={saved['api_hash_masked']})", "32")
            if wizard_res.get("next_command"):
                status("Next", str(wizard_res["next_command"]))
            return 0

        existing = onboarding_guide.load_telegram_credentials(secret_store=store)
        guide = onboarding_guide.get_setup_guide("telegram")
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "tg setup",
            "lang": chosen,
            "telegram_builtin": False,
            "skip_api_wizard": False,
            "ready": existing is not None,
            "configured": existing is not None,
            "api_id": existing["api_id"] if existing else None,
            "api_hash_masked": f"****{existing['api_hash'][-4:]}" if existing else None,
            "builtin_credentials": builtin,
            "guide": guide.to_dict(lang=chosen),
            "next_command": (
                "linkget tg login --qr"
                if existing is not None
                else "linkget tg setup --api-id <API_ID> --api-hash <API_HASH>"
            ),
        }
        if args.json:
            agent_output.emit(payload)
        else:
            if existing is not None:
                status("Telegram", f"API credentials configured (api_id={existing['api_id']})", "32")
                status("Next", "linkget tg login --qr")
            else:
                print(onboarding_guide.render_setup_guide_text("telegram", lang=chosen))
        return 0
    except (OSError, ValueError, RuntimeError, secure_store.SecretStoreError) as error:
        return _emit_error("tg setup", args, error)


def cmd_install_menubar(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget install-menubar",
        description="Build and bundle LinkGetMenuBar.app via macos/MenuBar/build.py into a user-chosen destination (never overwrites existing bundles).",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=None,
        help="Destination folder for LinkGetMenuBar.app (default: ~/Applications; never touches /Applications unless explicitly requested)",
    )
    parser.add_argument("--lang", choices=list(onboarding_guide.SUPPORTED_LANGS), default="zh", help="Output language (zh or en)")
    parser.add_argument("--dry-run", action="store_true", help="Inspect prerequisites and target path without building or writing files")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output")
    parser.add_argument("--non-interactive", action="store_true", help="Never prompt or animate spinners")
    args = parser.parse_args(argv)
    _setup_modes(args)

    try:
        raw_dest = (args.dest if args.dest is not None else _default_menubar_dest()).expanduser()
        if raw_dest.is_symlink():
            raise ValueError(f"Refusing symlink destination directory: {raw_dest}")
        dest_dir = raw_dest.resolve()
        app_path = dest_dir / "LinkGet.app"
        legacy_app_path = dest_dir / "LinkGetMenuBar.app"
        if app_path.is_symlink():
            raise ValueError(f"Refusing symlink target app bundle: {app_path}")
        if legacy_app_path.is_symlink():
            raise ValueError(f"Refusing symlink target app bundle: {legacy_app_path}")
        build_script = _default_menubar_build_script()
        swift_bin = shutil.which("swift")
        existing_bundle = app_path if app_path.exists() else (legacy_app_path if legacy_app_path.exists() else None)
        already_exists = existing_bundle is not None

        if args.dry_run:
            payload = {
                "schema_version": agent_output.SCHEMA_VERSION,
                "ok": True,
                "command": "install-menubar",
                "dry_run": True,
                "platform": sys.platform,
                "dest_dir": str(dest_dir),
                "app_path": str(app_path),
                "already_exists": already_exists,
                "would_overwrite": False,
                "build_script": str(build_script),
                "build_script_exists": build_script.is_file(),
                "swift_available": bool(swift_bin),
                "swift_path": swift_bin,
                "launch_command": f"open {app_path}",
            }
            if args.json:
                agent_output.emit(payload)
            else:
                status("Dry run", f"Would build {app_path} via {build_script}")
                if already_exists:
                    status("Notice", f"Bundle already exists at {app_path} (will not be overwritten)", "33")
                if not swift_bin:
                    status("Missing", "swift toolchain not found (`xcode-select --install`)", "33")
            return 0

        if sys.platform != "darwin":
            raise RuntimeError("LinkGetMenuBar.app is supported on macOS only.")
        if already_exists:
            raise ValueError(
                f"Existing bundle preserved at {existing_bundle}; remove or move it first, or pass a different --dest."
            )
        if not build_script.is_file():
            raise FileNotFoundError(f"MenuBar build script not found: {build_script}")
        if not swift_bin:
            raise RuntimeError("Swift toolchain not found. Install Xcode Command Line Tools (`xcode-select --install`).")

        dest_dir.mkdir(parents=True, exist_ok=True)
        built_app = _build_menubar_bundle(build_script, dest_dir)
        payload = {
            "schema_version": agent_output.SCHEMA_VERSION,
            "ok": True,
            "command": "install-menubar",
            "dry_run": False,
            "dest_dir": str(dest_dir),
            "app_path": str(built_app),
            "launch_command": f"open {built_app}",
        }
        if args.json:
            agent_output.emit(payload)
        else:
            status("Installed", str(built_app), "32")
            status("Launch", f"open {built_app}")
        return 0
    except (OSError, ValueError, RuntimeError) as error:
        return _emit_error("install-menubar", args, error)


def dispatch_subcommand(tokens: list[str]) -> int | None:
    if not tokens:
        return None
    head = tokens[0]
    if head == "help" and len(tokens) == 2 and tokens[1] in ONBOARDING_COMMANDS:
        return dispatch_subcommand([tokens[1], "--help"])
    if head == "setup":
        return cmd_setup(tokens[1:])
    if head == "guide":
        return cmd_guide(tokens[1:])
    if head == "install-menubar":
        return cmd_install_menubar(tokens[1:])
    return None
