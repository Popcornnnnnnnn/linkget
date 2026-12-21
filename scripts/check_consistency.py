#!/usr/bin/env python3
"""Offline cross-surface contract, stdlib-shadowing, license, and TLA+ drift checker (G32)."""

from __future__ import annotations

import argparse
import ast
from dataclasses import asdict, dataclass, field
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

SCHEMA_VERSION = 1
DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]

_CRITICAL_STDLIB_NAMES: frozenset[str] = frozenset(
    {
        "abc", "argparse", "ast", "asyncio", "base64", "calendar", "collections",
        "concurrent", "contextlib", "copy", "csv", "dataclasses", "datetime",
        "email", "enum", "functools", "hashlib", "hmac", "html", "http", "inspect",
        "io", "itertools", "json", "logging", "math", "multiprocessing", "operator",
        "os", "pathlib", "pprint", "queue", "re", "secrets", "selectors", "shutil",
        "signal", "socket", "sqlite3", "ssl", "stat", "string", "struct",
        "subprocess", "sys", "tempfile", "textwrap", "threading", "time",
        "traceback", "typing", "unicodedata", "unittest", "urllib", "warnings",
        "weakref", "xml", "zipfile",
    }
)
STDLIB_MODULE_NAMES: frozenset[str] = (
    frozenset(getattr(sys, "stdlib_module_names", ())) | _CRITICAL_STDLIB_NAMES
)

_VALID_JSON_SCHEMA_TYPES = frozenset(
    {"string", "integer", "number", "boolean", "array", "object"}
)
_SYNC_COMMIT_RE = re.compile(r"`sync_commit`:\s*`([0-9a-f]{40})`")
_COVERED_FILE_RE = re.compile(r"`(src/linkget/[A-Za-z0-9_./-]+\.py)`")
_SHELL_EXEC_RE = re.compile(r"\bexec\s*\(\s*`")
_GPL_HEADER_RE = re.compile(
    r"(?:"
    r"GNU\s+(?:Lesser\s+|Affero\s+)?General\s+Public\s+License"
    r"|SPDX-License-Identifier:\s*(?:A?L?GPL[- ]?[23](?:\.0)?)"
    r"|under\s+the\s+terms\s+of\s+the\s+GNU\s+General\s+Public"
    r")",
    re.IGNORECASE,
)
_GO_GPL_DEP_RE = re.compile(r"(?i)\bgpl\b")
_SOURCE_SUFFIXES = frozenset({".py", ".go", ".swift", ".ts", ".tsx", ".js", ".mjs", ".applescript"})
_SKIP_DIR_NAMES = frozenset(
    {".git", ".build", "node_modules", "__pycache__", "dist", ".venv", "venv"}
)


@dataclass
class CheckResult:
    name: str
    status: str  # "passed", "failed", or "skipped"
    summary: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_stdlib_shadowing(repo_root: Path) -> CheckResult:
    """Verify no module or subpackage under ``src/linkget/`` shadows a Python stdlib module."""
    pkg_dir = Path(repo_root) / "src" / "linkget"
    if not pkg_dir.is_dir():
        return CheckResult(
            name="stdlib_shadowing",
            status="failed",
            summary="src/linkget directory is missing.",
            errors=["Missing src/linkget directory."],
        )

    shadows: list[str] = []
    checked = 0
    for entry in sorted(pkg_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.name == "__pycache__":
            continue
        if entry.is_file() and entry.suffix == ".py":
            stem = entry.stem
            if stem in {"__init__", "__main__"}:
                continue
            checked += 1
            if stem in STDLIB_MODULE_NAMES:
                shadows.append(f"src/linkget/{entry.name} shadows stdlib module {stem!r}")
        elif entry.is_dir() and (entry / "__init__.py").is_file():
            checked += 1
            if entry.name in STDLIB_MODULE_NAMES:
                shadows.append(f"src/linkget/{entry.name}/ shadows stdlib module {entry.name!r}")

    if shadows:
        return CheckResult(
            name="stdlib_shadowing",
            status="failed",
            summary=f"Found {len(shadows)} stdlib-shadowing module(s) under src/linkget/.",
            errors=shadows,
            details={"checked_modules": checked},
        )
    return CheckResult(
        name="stdlib_shadowing",
        status="passed",
        summary=f"Checked {checked} modules under src/linkget/; zero stdlib shadowing.",
        details={"checked_modules": checked},
    )


def _extract_mcp_tools(repo_root: Path) -> list[dict[str, Any]]:
    mcp_path = Path(repo_root) / "src" / "linkget" / "mcp_server.py"
    source = mcp_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(mcp_path))

    # First try pure-AST literal evaluation (ideal for isolated fixture repos).
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "TOOLS":
                    try:
                        val = ast.literal_eval(node.value)
                        if isinstance(val, list):
                            return val
                    except (ValueError, SyntaxError):
                        break

    # Fall back to loading the module when TOOLS references package constants (e.g. engines.SAVE_TYPES).
    src_dir = str((Path(repo_root) / "src").resolve())
    added_path = False
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
        added_path = True
    try:
        if Path(repo_root).resolve() == DEFAULT_REPO_ROOT.resolve():
            import linkget.mcp_server as live_mcp  # type: ignore[import-not-found]

            tools = getattr(live_mcp, "TOOLS", None)
        else:
            spec = importlib.util.spec_from_file_location("_consistency_mcp_tmp", mcp_path)
            if spec is None or spec.loader is None:
                raise RuntimeError("Could not load mcp_server.py")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            try:
                spec.loader.exec_module(mod)
                tools = getattr(mod, "TOOLS", None)
            finally:
                sys.modules.pop(spec.name, None)
    finally:
        if added_path and src_dir in sys.path:
            sys.path.remove(src_dir)

    if not isinstance(tools, list):
        raise ValueError("mcp_server.py does not define a TOOLS list.")
    return tools


def check_mcp_schema_and_docs(repo_root: Path) -> CheckResult:
    """Validate MCP tool JSON Schemas and verify all tools are documented in ``docs/AGENT_SKILL.md``."""
    root = Path(repo_root)
    mcp_path = root / "src" / "linkget" / "mcp_server.py"
    docs_path = root / "docs" / "AGENT_SKILL.md"
    errors: list[str] = []
    warnings: list[str] = []

    if not mcp_path.is_file():
        return CheckResult(
            name="mcp_schema_and_docs",
            status="failed",
            summary="src/linkget/mcp_server.py is missing.",
            errors=["Missing src/linkget/mcp_server.py."],
        )

    try:
        tools = _extract_mcp_tools(root)
    except Exception as error:
        return CheckResult(
            name="mcp_schema_and_docs",
            status="failed",
            summary=f"Failed to load MCP TOOLS: {error}",
            errors=[str(error)],
        )

    if not tools:
        errors.append("mcp_server.py TOOLS list is empty.")

    tool_names: list[str] = []
    seen_names: set[str] = set()
    for idx, tool in enumerate(tools):
        if not isinstance(tool, dict):
            errors.append(f"TOOLS[{idx}] must be a dict.")
            continue
        name = tool.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            errors.append(f"TOOLS[{idx}] has invalid tool name: {name!r}.")
            continue
        if name in seen_names:
            errors.append(f"Duplicate MCP tool name: {name!r}.")
        seen_names.add(name)
        tool_names.append(name)

        desc = tool.get("description")
        if not isinstance(desc, str) or not desc.strip():
            errors.append(f"MCP tool {name!r} is missing a non-empty description.")

        schema = tool.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            errors.append(f"MCP tool {name!r} inputSchema must be a JSON Schema object.")
            continue
        props = schema.get("properties")
        if not isinstance(props, dict):
            errors.append(f"MCP tool {name!r} inputSchema.properties must be a dict.")
            continue
        for prop_name, prop_schema in props.items():
            if not isinstance(prop_schema, dict):
                errors.append(f"MCP tool {name!r} property {prop_name!r} schema must be a dict.")
                continue
            prop_type = prop_schema.get("type")
            if prop_type not in _VALID_JSON_SCHEMA_TYPES:
                errors.append(
                    f"MCP tool {name!r} property {prop_name!r} has invalid type {prop_type!r}."
                )
            if "enum" in prop_schema:
                enum_vals = prop_schema["enum"]
                if not isinstance(enum_vals, list) or not enum_vals:
                    errors.append(
                        f"MCP tool {name!r} property {prop_name!r} has invalid empty/non-list enum."
                    )

        required = schema.get("required", [])
        if not isinstance(required, list):
            errors.append(f"MCP tool {name!r} inputSchema.required must be a list.")
        else:
            for req_field in required:
                if req_field not in props:
                    errors.append(
                        f"MCP tool {name!r} requires undeclared property {req_field!r}."
                    )

    if not docs_path.is_file():
        errors.append("Missing docs/AGENT_SKILL.md.")
    else:
        docs_text = docs_path.read_text(encoding="utf-8")
        for name in tool_names:
            if not re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", docs_text):
                errors.append(
                    f"MCP tool {name!r} in src/linkget/mcp_server.py is not documented in docs/AGENT_SKILL.md."
                )

    if errors:
        return CheckResult(
            name="mcp_schema_and_docs",
            status="failed",
            summary=f"MCP schema/docs check failed with {len(errors)} error(s).",
            errors=errors,
            warnings=warnings,
            details={"tool_count": len(tool_names), "tools": tool_names},
        )
    return CheckResult(
        name="mcp_schema_and_docs",
        status="passed",
        summary=f"Validated {len(tool_names)} MCP tool schemas and docs/AGENT_SKILL.md alignment.",
        warnings=warnings,
        details={"tool_count": len(tool_names), "tools": tool_names},
    )


def check_raycast_alignment(repo_root: Path) -> CheckResult:
    """Validate ``raycast/package.json`` commands, source files, and safe CLI invocation."""
    raycast_dir = Path(repo_root) / "raycast"
    if not raycast_dir.is_dir():
        return CheckResult(
            name="raycast_alignment",
            status="skipped",
            summary="raycast/ directory is not present.",
        )

    pkg_path = raycast_dir / "package.json"
    if not pkg_path.is_file():
        return CheckResult(
            name="raycast_alignment",
            status="failed",
            summary="raycast/package.json is missing.",
            errors=["Missing raycast/package.json."],
        )

    errors: list[str] = []
    warnings: list[str] = []
    try:
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return CheckResult(
            name="raycast_alignment",
            status="failed",
            summary=f"raycast/package.json is unreadable: {error}",
            errors=[str(error)],
        )

    if not isinstance(pkg, dict):
        return CheckResult(
            name="raycast_alignment",
            status="failed",
            summary="raycast/package.json root must be an object.",
            errors=["raycast/package.json root is not a JSON object."],
        )

    if pkg.get("license") != "MIT":
        errors.append(f"raycast/package.json license must be 'MIT', got {pkg.get('license')!r}.")

    commands = pkg.get("commands")
    command_names: list[str] = []
    if not isinstance(commands, list) or not commands:
        errors.append("raycast/package.json must declare at least one command.")
    else:
        for cmd in commands:
            if not isinstance(cmd, dict) or not isinstance(cmd.get("name"), str) or not cmd["name"].strip():
                errors.append("Malformed command entry in raycast/package.json.")
                continue
            cname = cmd["name"].strip()
            command_names.append(cname)
            src_tsx = raycast_dir / "src" / f"{cname}.tsx"
            src_ts = raycast_dir / "src" / f"{cname}.ts"
            if not src_tsx.is_file() and not src_ts.is_file():
                errors.append(f"Raycast command {cname!r} is missing src/{cname}.tsx.")

    cli_ts = raycast_dir / "src" / "lib" / "cli.ts"
    if cli_ts.is_file():
        cli_text = cli_ts.read_text(encoding="utf-8", errors="replace")
        if _SHELL_EXEC_RE.search(cli_text):
            errors.append("raycast/src/lib/cli.ts uses template-string shell exec(); use execFile instead.")
        if "--non-interactive" not in cli_text or "--json" not in cli_text:
            warnings.append("raycast/src/lib/cli.ts does not reference both --non-interactive and --json.")

    if errors:
        return CheckResult(
            name="raycast_alignment",
            status="failed",
            summary=f"Raycast alignment check failed with {len(errors)} error(s).",
            errors=errors,
            warnings=warnings,
            details={"commands": command_names},
        )
    return CheckResult(
        name="raycast_alignment",
        status="passed",
        summary=f"Verified Raycast manifest ({len(command_names)} commands) and CLI safety.",
        warnings=warnings,
        details={"commands": command_names},
    )


def check_optional_surfaces(repo_root: Path) -> CheckResult:
    """Check ``pan-engine/`` (Go) and ``macos/MenuBar/`` (Swift) manifests when present."""
    root = Path(repo_root)
    errors: list[str] = []
    surface_status: dict[str, str] = {}

    pan_dir = root / "pan-engine"
    if not pan_dir.is_dir():
        surface_status["pan-engine"] = "skipped"
    else:
        go_mod = pan_dir / "go.mod"
        if not go_mod.is_file():
            errors.append("pan-engine/ is present but pan-engine/go.mod is missing.")
            surface_status["pan-engine"] = "failed"
        else:
            mod_text = go_mod.read_text(encoding="utf-8", errors="replace")
            if not re.search(r"^module\s+\S+", mod_text, re.MULTILINE):
                errors.append("pan-engine/go.mod is missing a 'module' directive.")
            if not re.search(r"^go\s+\d+\.\d+", mod_text, re.MULTILINE):
                errors.append("pan-engine/go.mod is missing a 'go' version directive.")
            if _GO_GPL_DEP_RE.search(mod_text):
                errors.append("pan-engine/go.mod references a suspected GPL dependency.")
            if not list(pan_dir.rglob("*.go")):
                errors.append("pan-engine/ contains no .go source files.")
            surface_status["pan-engine"] = "failed" if any("pan-engine" in e for e in errors) else "checked"

    menubar_dir = root / "macos" / "MenuBar"
    if not menubar_dir.is_dir():
        surface_status["macos/MenuBar"] = "skipped"
    else:
        pkg_swift = menubar_dir / "Package.swift"
        if not pkg_swift.is_file():
            errors.append("macos/MenuBar/ is present but Package.swift is missing.")
            surface_status["macos/MenuBar"] = "failed"
        else:
            swift_text = pkg_swift.read_text(encoding="utf-8", errors="replace")
            if "swift-tools-version" not in swift_text:
                errors.append("macos/MenuBar/Package.swift is missing swift-tools-version header.")
            if ".macOS(" not in swift_text:
                errors.append("macos/MenuBar/Package.swift does not declare a .macOS platform.")
            if not list(menubar_dir.rglob("*.swift")):
                errors.append("macos/MenuBar/ contains no .swift source files.")
            surface_status["macos/MenuBar"] = (
                "failed" if any("macos/MenuBar" in e for e in errors) else "checked"
            )

    if errors:
        return CheckResult(
            name="optional_surfaces",
            status="failed",
            summary=f"Optional surface check failed with {len(errors)} error(s).",
            errors=errors,
            details={"surfaces": surface_status},
        )
    if all(v == "skipped" for v in surface_status.values()):
        return CheckResult(
            name="optional_surfaces",
            status="skipped",
            summary="Optional pan-engine/ and macos/MenuBar/ directories are not yet present.",
            details={"surfaces": surface_status},
        )
    return CheckResult(
        name="optional_surfaces",
        status="passed",
        summary=f"Optional surface manifests verified: {surface_status}.",
        details={"surfaces": surface_status},
    )


def check_tla_sync_commit(repo_root: Path) -> CheckResult:
    """Read TLA+ ``sync_commit`` from ``verify-media-lifecycle/SKILL.md`` and report covered-file drift."""
    root = Path(repo_root)
    skill_path = root / ".agents" / "skills" / "verify-media-lifecycle" / "SKILL.md"
    mirror_path = root / ".claude" / "skills" / "verify-media-lifecycle" / "SKILL.md"

    if not skill_path.is_file():
        return CheckResult(
            name="tla_sync_commit",
            status="skipped",
            summary="verify-media-lifecycle/SKILL.md is not present.",
        )

    skill_text = skill_path.read_text(encoding="utf-8")
    match = _SYNC_COMMIT_RE.search(skill_text)
    if match is None:
        return CheckResult(
            name="tla_sync_commit",
            status="failed",
            summary="Could not parse sync_commit SHA from verify-media-lifecycle/SKILL.md.",
            errors=["Missing `sync_commit`: `<40-hex>` record in SKILL.md."],
        )

    sync_commit = match.group(1)
    covered_files = sorted(set(_COVERED_FILE_RE.findall(skill_text)))
    errors: list[str] = []
    warnings: list[str] = []

    if mirror_path.is_file():
        mirror_match = _SYNC_COMMIT_RE.search(mirror_path.read_text(encoding="utf-8"))
        if mirror_match is None or mirror_match.group(1) != sync_commit:
            errors.append(
                ".claude/skills/verify-media-lifecycle/SKILL.md sync_commit does not match .agents/ copy."
            )

    drifted_files: list[str] = []
    git_checked = False
    if covered_files and (root / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", f"{sync_commit}..HEAD", "--", *covered_files],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            git_checked = True
            drifted_files = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            if drifted_files:
                warnings.append(
                    f"{len(drifted_files)} TLA+-governed file(s) changed since sync_commit {sync_commit[:8]}: "
                    + ", ".join(drifted_files)
                )
        else:
            warnings.append(
                f"Could not diff against sync_commit {sync_commit[:8]} (shallow clone or unreachable commit)."
            )

    details = {
        "sync_commit": sync_commit,
        "covered_files_count": len(covered_files),
        "git_checked": git_checked,
        "drifted_files": drifted_files,
    }
    if errors:
        return CheckResult(
            name="tla_sync_commit",
            status="failed",
            summary="TLA+ skill sync_commit mirror mismatch.",
            errors=errors,
            warnings=warnings,
            details=details,
        )
    drift_note = f"{len(drifted_files)} drifted" if git_checked else "git diff skipped"
    return CheckResult(
        name="tla_sync_commit",
        status="passed",
        summary=f"TLA+ sync_commit {sync_commit[:8]} covers {len(covered_files)} files ({drift_note}).",
        warnings=warnings,
        details=details,
    )


def check_license_hygiene(repo_root: Path) -> CheckResult:
    """Verify MIT LICENSE exists and flag accidental GPL license headers in source trees."""
    root = Path(repo_root)
    errors: list[str] = []
    scanned = 0

    license_file = root / "LICENSE"
    if not license_file.is_file():
        errors.append("Root LICENSE file is missing.")
    else:
        lic_text = license_file.read_text(encoding="utf-8", errors="replace")
        if "MIT License" not in lic_text and "Permission is hereby granted, free of charge" not in lic_text:
            errors.append("Root LICENSE file does not appear to contain the MIT License.")

    scan_roots = (
        root / "src" / "linkget",
        root / "pan-engine",
        root / "macos" / "MenuBar",
        root / "raycast" / "src",
    )
    for base in scan_roots:
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if any(part in _SKIP_DIR_NAMES for part in path.parts):
                continue
            if not path.is_file() or path.suffix.lower() not in _SOURCE_SUFFIXES:
                continue
            scanned += 1
            try:
                head = "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[:80])
            except OSError:
                continue
            if _GPL_HEADER_RE.search(head):
                rel = path.relative_to(root).as_posix()
                errors.append(f"Accidental GPL license header detected in {rel}.")

    if errors:
        return CheckResult(
            name="license_hygiene",
            status="failed",
            summary=f"License hygiene check failed with {len(errors)} violation(s).",
            errors=errors,
            details={"scanned_files": scanned},
        )
    return CheckResult(
        name="license_hygiene",
        status="passed",
        summary=f"MIT LICENSE verified; scanned {scanned} source files with zero GPL headers.",
        details={"scanned_files": scanned},
    )


def run_all_checks(repo_root: Path = DEFAULT_REPO_ROOT) -> dict[str, Any]:
    """Execute all offline consistency checks and return structured schema v1 report."""
    root = Path(repo_root).resolve()
    results = [
        check_stdlib_shadowing(root),
        check_mcp_schema_and_docs(root),
        check_raycast_alignment(root),
        check_optional_surfaces(root),
        check_tla_sync_commit(root),
        check_license_hygiene(root),
    ]
    counts = {
        "passed": sum(1 for r in results if r.status == "passed"),
        "skipped": sum(1 for r in results if r.status == "skipped"),
        "failed": sum(1 for r in results if r.status == "failed"),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": counts["failed"] == 0,
        "repo_root": str(root),
        "summary": counts,
        "checks": [r.to_dict() for r in results],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run LinkGet offline cross-surface consistency and hygiene checks."
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON report")
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_REPO_ROOT,
        help="Repository root directory (defaults to script parent repo)",
    )
    args = parser.parse_args(argv)
    report = run_all_checks(args.root)

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["checks"]:
            tag = item["status"].upper()
            print(f"[{tag}] {item['name']}: {item['summary']}")
            for err in item["errors"]:
                print(f"  ERROR: {err}")
            for warn in item["warnings"]:
                print(f"  WARN: {warn}")
        summary = report["summary"]
        print(
            f"\nConsistency summary: {summary['passed']} passed, "
            f"{summary['skipped']} skipped, {summary['failed']} failed."
        )

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
