#!/usr/bin/env python3
"""Last-mile end-to-end smoke check against the actual installed linkget binary.

Safe and read-only toward user data:
- Uses an isolated temporary LINKGET_HOME for all CLI commands.
- Never modifies user config, jobs, browser cookies, or Apple Photos.
- On macOS, verifies Photos library read permissions and fast SQLite lookup
  latency without importing or mutating any media.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


def resolve_raycast_binary(preferred=None):
    if preferred:
        return str(Path(preferred).expanduser())
    for candidate in (
        Path.home() / ".local/bin/linkget",
        Path("/opt/homebrew/bin/linkget"),
        Path("/usr/local/bin/linkget"),
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which("linkget") or "linkget"


def _run_json(cmd, env, timeout=30):
    started = time.monotonic()
    result = subprocess.run(cmd, text=True, capture_output=True, env=env, timeout=timeout)
    elapsed = round(time.monotonic() - started, 3)
    payload = None
    for line in reversed(result.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                payload = json.loads(line)
                break
            except ValueError:
                pass
    return result.returncode, payload, result.stdout.strip(), result.stderr.strip(), elapsed


def check_binary_parity(target_binary):
    path_bin = shutil.which("linkget")
    target_resolved = str(Path(target_binary).resolve()) if Path(target_binary).exists() else target_binary
    path_resolved = str(Path(path_bin).resolve()) if path_bin and Path(path_bin).exists() else path_bin
    matched = (path_resolved is None) or (target_resolved == path_resolved)
    return {
        "name": "binary_parity",
        "ok": matched,
        "target_binary": target_binary,
        "target_resolved": target_resolved,
        "path_binary": path_bin,
        "path_resolved": path_resolved,
        "detail": (
            f"target and PATH both resolve to {target_resolved}"
            if matched
            else f"drift: target={target_resolved} vs PATH={path_resolved}"
        ),
    }


def check_cli_roundtrip(binary, isolated_home):
    env = dict(os.environ, LINKGET_HOME=str(isolated_home), LINKGET_NO_UPDATE_CHECK="1")
    checks = []

    rc, doc, _, err, elapsed = _run_json([binary, "doctor", "--json"], env)
    missing_tools = (doc or {}).get("missing_tools", [])
    checks.append({
        "name": "doctor",
        "ok": rc == 0 and isinstance(doc, dict) and doc.get("ok") is True and not missing_tools,
        "elapsed_s": elapsed,
        "version": (doc or {}).get("version"),
        "missing_tools": missing_tools,
        "install_drift": (doc or {}).get("install_drift", False),
        "detail": err or f"v{(doc or {}).get('version', '?')} · tools ok · drift={(doc or {}).get('install_drift', False)}",
    })

    rc_cfg, cfg, _, err_cfg, elapsed_cfg = _run_json([binary, "config", "--json"], env)
    checks.append({
        "name": "config_isolated",
        "ok": rc_cfg == 0 and isinstance(cfg, dict) and cfg.get("ok") is True,
        "elapsed_s": elapsed_cfg,
        "detail": err_cfg or "isolated config ok",
    })

    rc_clean, clean, _, err_clean, elapsed_clean = _run_json([binary, "clean", "--json"], env)
    checks.append({
        "name": "clean_dry_run",
        "ok": rc_clean == 0 and isinstance(clean, dict) and clean.get("ok") is True,
        "elapsed_s": elapsed_clean,
        "detail": err_clean or "dry-run clean ok",
    })

    sample_file = isolated_home / "smoke.mp4"
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        gen = subprocess.run(
            [
                ffmpeg, "-nostdin", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.5",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(sample_file),
            ],
            capture_output=True, text=True, timeout=20,
        )
        if gen.returncode == 0 and sample_file.is_file():
            rc_ins, ins, _, err_ins, elapsed_ins = _run_json(
                [binary, "inspect", str(sample_file), "--no-network", "--json"], env,
            )
            checks.append({
                "name": "inspect_local_video",
                "ok": rc_ins == 0 and isinstance(ins, dict) and ins.get("ok") is True and ins.get("kind") == "local_file",
                "elapsed_s": elapsed_ins,
                "detail": err_ins or f"kind={(ins or {}).get('kind')}",
            })
    return checks


def _resolve_binary_python_env(binary):
    """Resolve the Python interpreter and PYTHONPATH belonging to ``binary`` itself.

    Supports both Python entry-point scripts (uv/pip/venv) and Homebrew's
    ``#!/bin/sh`` wrapper ``exec "<python>" "<libexec>/linkget/cli.py" "$@"``.
    Never silently falls back to the git checkout's ``src/`` tree.
    """
    try:
        text = Path(binary).read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        raise RuntimeError(f"Could not read binary {binary}: {exc}") from exc
    lines = text.splitlines()
    first_line = lines[0].strip() if lines else ""
    if first_line.startswith("#!") and "python" in first_line:
        parts = shlex.split(first_line[2:].strip())
        if parts and Path(parts[0]).is_file():
            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            return parts[0], env
    for line in lines[1:]:
        match = re.match(r'^\s*exec\s+"([^"]+)"\s+"([^"]+)"', line)
        if match and "python" in match.group(1):
            py_exe, script_path = match.group(1), Path(match.group(2))
            if Path(py_exe).is_file() and script_path.is_file():
                pkg_root = script_path.parent.parent
                env = dict(os.environ, PYTHONPATH=str(pkg_root))
                return py_exe, env
    raise RuntimeError(f"Could not resolve installed Python runtime from {binary}")


def check_macos_photos_readonly(binary, max_lookup_seconds=5.0, allow_stopped=False):
    if sys.platform != "darwin":
        return [{"name": "photos_readonly", "ok": True, "skipped": True, "detail": "non-macOS"}]

    probe_code = """
import json, os, pathlib, subprocess, tempfile, time
from linkget import photos
out = {"applescript_ok": False, "photos_running": False, "originals_readable": None, "sqlite_readable": None, "lookup_seconds": None, "lookup_used_sqlite": None, "error": None, "photos_module": photos.__file__}
script = pathlib.Path(photos.__file__).with_name("import.applescript")
with tempfile.TemporaryDirectory(prefix="linkget-smoke-scpt-") as tmp:
    compiled = pathlib.Path(tmp) / "import.scpt"
    c = subprocess.run(["/usr/bin/osacompile", "-o", str(compiled), str(script)], capture_output=True, text=True, timeout=15)
    out["applescript_ok"] = c.returncode == 0
    if c.returncode != 0:
        out["error"] = c.stderr.strip()
try:
    lib = photos.library_directory().resolve()
    out["photos_running"] = True
    out["library_name"] = lib.name
    out["originals_readable"] = os.access(lib / "originals", os.R_OK)
    out["sqlite_readable"] = os.access(lib / "database" / "Photos.sqlite", os.R_OK)
    if not hasattr(photos, "lookup_library_filenames"):
        out["lookup_used_sqlite"] = False
        out["error"] = "installed photos module lacks lookup_library_filenames"
    else:
        t0 = time.monotonic()
        found = photos.lookup_library_filenames(["linkget-smoke-nonexistent-00000000.mp4"])
        out["lookup_seconds"] = round(time.monotonic() - t0, 4)
        out["lookup_used_sqlite"] = isinstance(found, dict)
except Exception as exc:
    out["error"] = str(exc)
print(json.dumps(out))
"""
    try:
        python_exe, env = _resolve_binary_python_env(binary)
    except RuntimeError as exc:
        return [{"name": "photos_readonly", "ok": False, "detail": str(exc)}]
    proc = subprocess.run([python_exe, "-c", probe_code], text=True, capture_output=True, env=env, timeout=30)
    if proc.returncode != 0:
        return [{"name": "photos_readonly", "ok": False, "detail": proc.stderr.strip() or proc.stdout.strip()}]
    data = json.loads(proc.stdout.strip())
    if not data.get("photos_running"):
        ok = bool(data.get("applescript_ok")) and allow_stopped
        detail = (
            "Photos.app not running (allowed via --allow-photos-stopped)"
            if allow_stopped
            else f"Photos.app not running ({data.get('error')}); open Photos or pass --allow-photos-stopped"
        )
        return [{"name": "photos_readonly", "ok": ok, "skipped": allow_stopped, "detail": detail, **data}]
    ok = (
        bool(data.get("applescript_ok"))
        and bool(data.get("originals_readable"))
        and bool(data.get("sqlite_readable"))
        and bool(data.get("lookup_used_sqlite"))
        and data.get("lookup_seconds") is not None
        and data["lookup_seconds"] <= max_lookup_seconds
    )
    return [{
        "name": "photos_readonly",
        "ok": ok,
        **data,
    }]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", help="Explicit linkget binary to smoke-test (defaults to Raycast resolution)")
    parser.add_argument("--no-photos", action="store_true", help="Skip macOS Photos read-only probe")
    parser.add_argument("--allow-photos-stopped", action="store_true", help="Do not fail if Photos.app is not running")
    parser.add_argument("--max-lookup-seconds", type=float, default=5.0)
    parser.add_argument("--json", action="store_true", dest="json_output")
    args = parser.parse_args()

    binary = resolve_raycast_binary(args.binary)
    results = [check_binary_parity(binary)]
    with tempfile.TemporaryDirectory(prefix="linkget-smoke-home-") as tmp:
        results.extend(check_cli_roundtrip(binary, Path(tmp)))
    if not args.no_photos:
        results.extend(
            check_macos_photos_readonly(
                binary,
                max_lookup_seconds=args.max_lookup_seconds,
                allow_stopped=args.allow_photos_stopped,
            )
        )

    all_ok = all(item.get("ok") for item in results)
    summary = {"ok": all_ok, "binary": binary, "checks": results}
    if args.json_output:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for item in results:
            tag = "SKIP" if item.get("skipped") else ("PASS" if item.get("ok") else "FAIL")
            detail = item.get("detail") or (
                f"sqlite={item.get('lookup_used_sqlite')} lookup={item.get('lookup_seconds')}s "
                f"originals_ok={item.get('originals_readable')} applescript_ok={item.get('applescript_ok')}"
                if item["name"] == "photos_readonly" else ""
            )
            print(f"[{tag}] {item['name']}: {detail}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
