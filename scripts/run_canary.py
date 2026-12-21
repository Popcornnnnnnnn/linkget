#!/usr/bin/env python3
"""Run last-mile smoke check + multi-format Canary patrol against a saved baseline.

Designed for weekly automated patrol (launchd or manual pre-release gate):
- Runs scripts/smoke_e2e.py against the active installed linkget binary.
- Runs scripts/validate_media.py --prune-media --compare-saved against a baseline.
- Writes a compact latest-canary.json digest and optionally notifies via t3-notify
  ONLY when smoke fails or previously passing controls regress.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Path to baseline results.json")
    parser.add_argument("--output-root", type=Path, default=Path(".local/media-validation/canary-runs"))
    parser.add_argument("--sites", nargs="+")
    parser.add_argument("--formats", nargs="+")
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--notify", action="store_true", help="Send t3-notify alert on smoke failure or Canary regression.")
    parser.add_argument("--skip-smoke", action="store_true")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=str(repo_root / "src"))
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d_%H%M%S")
    run_dir = (args.output_root if args.output_root.is_absolute() else repo_root / args.output_root) / stamp
    run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    smoke_ok = True
    smoke_payload = None
    if not args.skip_smoke:
        smoke_proc = subprocess.run(
            [sys.executable, str(repo_root / "scripts" / "smoke_e2e.py"), "--json"],
            text=True, capture_output=True, env=env, timeout=60,
        )
        smoke_ok = smoke_proc.returncode == 0
        try:
            smoke_payload = json.loads(smoke_proc.stdout)
        except ValueError:
            smoke_payload = {"ok": smoke_ok, "raw": smoke_proc.stdout[-500:], "stderr": smoke_proc.stderr[-500:]}
        (run_dir / "smoke.json").write_text(json.dumps(smoke_payload, ensure_ascii=False, indent=2))

    validate_dir = run_dir / "corpus"
    cmd = [
        sys.executable,
        str(repo_root / "scripts" / "validate_media.py"),
        "--prune-media",
        "--compare-saved",
        "--timeout", str(args.timeout),
        "--workers", str(args.workers),
        "--output", str(validate_dir),
    ]
    if args.baseline and args.baseline.is_file():
        cmd += ["--baseline", str(args.baseline)]
    if args.sites:
        cmd += ["--sites", *args.sites]
    if args.formats:
        cmd += ["--formats", *args.formats]

    val_proc = subprocess.run(cmd, text=True, capture_output=True, env=env, cwd=str(repo_root))
    summary_path = validate_dir / "summary.json"
    summary = json.loads(summary_path.read_text()) if summary_path.is_file() else {
        "error": val_proc.stderr[-500:] or val_proc.stdout[-500:],
        "regression_count": 0,
    }
    regressions = summary.get("regressions", [])
    overall_ok = smoke_ok and val_proc.returncode == 0

    digest = {
        "time": stamp,
        "ok": overall_ok,
        "smoke_ok": smoke_ok,
        "validate_exit": val_proc.returncode,
        "run_dir": str(run_dir),
        "summary": summary,
    }
    latest_path = run_dir.parent / "latest.json"
    latest_path.write_text(json.dumps(digest, ensure_ascii=False, indent=2))
    print(json.dumps(digest, ensure_ascii=False, indent=2))

    if args.notify and not overall_ok:
        notifier = Path.home() / ".local/bin/t3-notify"
        if notifier.is_file():
            reasons = []
            if not smoke_ok:
                reasons.append("last-mile smoke failed")
            if regressions:
                reasons.append(f"{len(regressions)} Canary regression(s)")
            elif val_proc.returncode != 0:
                reasons.append(f"canary exited {val_proc.returncode}")
            subprocess.run(
                [
                    str(notifier),
                    "--source", "linkget canary",
                    "--message", f"Linkget weekly patrol flagged: {', '.join(reasons)}. See {run_dir}",
                ],
                check=False,
            )
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
