"""CLI subcommand `linkget sync` for Mac iCloud Drive / folder cloud sync."""
from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import sys

if __package__:
    from . import agent_output, cloud_sync, failures, runtime
    from .output import status
else:
    import agent_output, cloud_sync, failures, runtime  # type: ignore[no-redef]
    from output import status  # type: ignore[no-redef]

SYNC_COMMANDS = frozenset({"sync"})


def _emit_error(args, error: BaseException, *, exit_code: int = 1) -> int:
    if getattr(args, "json", False) or runtime.json_mode():
        agent_output.emit(agent_output.error_payload("sync", error, exit_code=exit_code))
    else:
        status("Error", failures.redact(error), "31", stream=sys.stderr)
    return exit_code


def _read_passphrase(args) -> str | None:
    if getattr(args, "passphrase_stdin", False):
        return sys.stdin.read().rstrip("\r\n")
    env_var = getattr(args, "passphrase_env", None)
    if env_var:
        val = os.environ.get(env_var)
        if not val:
            raise cloud_sync.SyncPassphraseError(f"Environment variable {env_var} is not set.")
        return val
    return None


def cmd_sync(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="linkget sync",
        description="Sync LinkGet library, portable preferences, and E2E-encrypted account logins across Macs via iCloud Drive.",
    )
    sub = parser.add_subparsers(dest="action")

    p_status = sub.add_parser("status", help="Show cloud sync status and discovered devices")
    p_status.add_argument("--json", action="store_true", help="Print structured JSON output")

    p_enable = sub.add_parser("enable", help="Enable cloud sync (default: iCloud Drive/LinkGet) and sync immediately")
    p_enable.add_argument("--dir", type=Path, default=None, help="Custom sync directory (default: iCloud Drive/LinkGet)")
    p_enable.add_argument("--no-library", action="store_true", help="Do not sync library history/folders")
    p_enable.add_argument("--no-preferences", action="store_true", help="Do not sync portable preferences")
    p_enable.add_argument("--no-accounts", action="store_true", help="Do not sync encrypted account logins")
    p_enable.add_argument("--passphrase-stdin", action="store_true", help="Read E2E sync passphrase from stdin")
    p_enable.add_argument("--passphrase-env", metavar="VAR", default=None, help="Read E2E sync passphrase from environment variable VAR")
    p_enable.add_argument("--no-sync", action="store_true", help="Enable without running an immediate sync pass")
    p_enable.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_enable.add_argument("--non-interactive", action="store_true", help="Never prompt")

    p_disable = sub.add_parser("disable", help="Disable cloud sync (keeps all local data)")
    p_disable.add_argument("--json", action="store_true", help="Print structured JSON output")

    p_now = sub.add_parser("now", help="Run one immediate bidirectional cloud sync")
    p_now.add_argument("--dir", type=Path, default=None, help="Override sync directory for this run")
    p_now.add_argument("--force", action="store_true", help="Sync even if cloud sync is currently disabled")
    p_now.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_now.add_argument("--non-interactive", action="store_true", help="Never prompt")

    p_pass = sub.add_parser("set-passphrase", help="Set or verify the E2E encryption passphrase for syncing account logins")
    p_pass.add_argument("--dir", type=Path, default=None, help="Sync directory containing the vault")
    p_pass.add_argument("--passphrase-stdin", action="store_true", help="Read passphrase from stdin (recommended for scripts/GUI)")
    p_pass.add_argument("--passphrase-env", metavar="VAR", default=None, help="Read passphrase from environment variable VAR")
    p_pass.add_argument("--json", action="store_true", help="Print structured JSON output")
    p_pass.add_argument("--non-interactive", action="store_true", help="Never prompt")

    p_clear = sub.add_parser("clear-passphrase", help="Remove the cached E2E sync key from this Mac's local Keychain store")
    p_clear.add_argument("--json", action="store_true", help="Print structured JSON output")

    args = parser.parse_args(argv or ["status"])
    action = args.action or "status"
    if getattr(args, "json", False):
        runtime.set_json_mode(True)
    if getattr(args, "non_interactive", False) or getattr(args, "json", False):
        runtime.set_non_interactive(True)

    try:
        if action == "status":
            info = cloud_sync.get_status()
            payload = {"schema_version": agent_output.SCHEMA_VERSION, "ok": True, "command": "sync", "action": "status", **info}
            if getattr(args, "json", False):
                agent_output.emit(payload)
            else:
                state_label = "enabled" if info["enabled"] else "disabled"
                status("Cloud Sync", f"{state_label} · {info['sync_dir']}", "32" if info["enabled"] else "33")
                status("Device", f"{info['device_name']} ({info['device_id'][:8]}) · {info['devices_count']} device(s) in vault")
                key_label = "ready" if info["account_key_configured"] else ("vault exists (enter passphrase)" if info["vault_initialized"] else "not set")
                status("Encrypted Logins", f"{'on' if info['sync_accounts'] else 'off'} · key {key_label}")
                if info["last_sync_at"]:
                    status("Last Sync", str(info["last_sync_at"]))
            return 0

        if action == "enable":
            passphrase = _read_passphrase(args)
            res = cloud_sync.enable(
                sync_dir=args.dir,
                sync_library=not args.no_library,
                sync_preferences=not args.no_preferences,
                sync_accounts=not args.no_accounts,
                passphrase=passphrase,
                run_initial_sync=not args.no_sync,
            )
            payload = {"schema_version": agent_output.SCHEMA_VERSION, "ok": True, "command": "sync", "action": "enable", **res}
            if args.json:
                agent_output.emit(payload)
            else:
                status("Cloud Sync", f"Enabled at {res['sync_dir']}", "32")
                for warn in res.get("warnings") or []:
                    status("Note", warn, "33")
            return 0

        if action == "disable":
            res = cloud_sync.disable()
            payload = {"schema_version": agent_output.SCHEMA_VERSION, "ok": True, "command": "sync", "action": "disable", **res}
            if args.json:
                agent_output.emit(payload)
            else:
                status("Cloud Sync", "Disabled (local data preserved)", "33")
            return 0

        if action == "now":
            res = cloud_sync.sync_now(sync_dir=args.dir, force=bool(args.force))
            payload = {"schema_version": agent_output.SCHEMA_VERSION, "ok": True, "command": "sync", "action": "now", **res}
            if args.json:
                agent_output.emit(payload)
            else:
                lib = res["library"]
                acc = res["accounts"]
                status(
                    "Synced",
                    f"library +{lib['items_added']}/~{lib['items_updated']}/-{lib['items_deleted']}, "
                    f"prefs ~{res['preferences_updated']}, "
                    f"accounts {'on' if acc['accounts_synced'] else 'off'} (~{acc['accounts_updated']})",
                    "32",
                )
                for warn in res.get("warnings") or []:
                    status("Note", warn, "33")
            return 0

        if action == "set-passphrase":
            passphrase = _read_passphrase(args)
            if passphrase is None:
                if getattr(args, "non_interactive", False) or not runtime.is_interactive():
                    raise cloud_sync.SyncPassphraseError("Pass --passphrase-stdin or --passphrase-env in non-interactive mode.")
                first = getpass.getpass("Sync passphrase (min 6 chars): ")
                second = getpass.getpass("Confirm sync passphrase: ")
                if first != second:
                    raise cloud_sync.SyncPassphraseError("Passphrases do not match.")
                passphrase = first
            res = cloud_sync.set_passphrase(passphrase, sync_dir=args.dir)
            payload = {"schema_version": agent_output.SCHEMA_VERSION, "ok": True, "command": "sync", "action": "set-passphrase", **res}
            if args.json:
                agent_output.emit(payload)
            else:
                msg = "Verified against existing cloud vault and saved in Keychain" if res["vault_mode"] == "verified_existing" else "Initialized encrypted cloud vault and saved key in Keychain"
                status("Sync Key", msg, "32")
            return 0

        if action == "clear-passphrase":
            res = cloud_sync.clear_passphrase()
            payload = {"schema_version": agent_output.SCHEMA_VERSION, "ok": True, "command": "sync", "action": "clear-passphrase", **res}
            if args.json:
                agent_output.emit(payload)
            else:
                status("Sync Key", "Removed from local Keychain store" if res["removed"] else "Not configured", "33")
            return 0

        parser.print_help()
        return 0
    except (OSError, ValueError, RuntimeError, cloud_sync.CloudSyncError) as exc:
        return _emit_error(args, exc)


def dispatch_subcommand(tokens: list[str]) -> int | None:
    if not tokens:
        return None
    head = tokens[0]
    if head == "help" and len(tokens) == 2 and tokens[1] in SYNC_COMMANDS:
        return cmd_sync(["--help"])
    if head == "sync":
        return cmd_sync(tokens[1:])
    return None
