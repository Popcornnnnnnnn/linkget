"""Offline unit tests for G32 cross-surface consistency checker and weekly compat workflow."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "check_consistency.py"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "compat-weekly.yml"


def _load_consistency_module():
    spec = importlib.util.spec_from_file_location("check_consistency", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


CC = _load_consistency_module()


def _create_minimal_clean_repo(root: Path) -> None:
    (root / "LICENSE").write_text(
        "MIT License\n\nPermission is hereby granted, free of charge, to any person...\n",
        encoding="utf-8",
    )
    pkg = root / "src" / "linkget"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "sample_mod.py").write_text('"""MIT clean module."""\n', encoding="utf-8")
    (pkg / "mcp_server.py").write_text(
        "TOOLS = [\n"
        "    {\n"
        "        'name': 'inspect_url',\n"
        "        'description': 'Inspect a URL.',\n"
        "        'inputSchema': {\n"
        "            'type': 'object',\n"
        "            'properties': {'url': {'type': 'string'}},\n"
        "            'required': ['url'],\n"
        "        },\n"
        "    }\n"
        "]\n",
        encoding="utf-8",
    )
    docs = root / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "AGENT_SKILL.md").write_text(
        "# Agent Skill\nExposes `inspect_url`.\n", encoding="utf-8"
    )


class ConsistencyChecksUnitTests(unittest.TestCase):
    def test_stdlib_shadowing_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_minimal_clean_repo(root)
            self.assertEqual(CC.check_stdlib_shadowing(root).status, "passed")

            # Creating src/linkget/collections.py must be caught immediately.
            (root / "src" / "linkget" / "collections.py").write_text("x = 1\n", encoding="utf-8")
            (root / "src" / "linkget" / "json.py").write_text("y = 2\n", encoding="utf-8")
            res = CC.check_stdlib_shadowing(root)
            self.assertEqual(res.status, "failed")
            self.assertTrue(any("collections.py" in e for e in res.errors))
            self.assertTrue(any("json.py" in e for e in res.errors))

    def test_license_and_gpl_header_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_minimal_clean_repo(root)
            self.assertEqual(CC.check_license_hygiene(root).status, "passed")

            (root / "src" / "linkget" / "bad_copy.py").write_text(
                "# SPDX-License-Identifier: GPL-3.0-only\n"
                "# This program is free software under the GNU General Public License\n",
                encoding="utf-8",
            )
            res = CC.check_license_hygiene(root)
            self.assertEqual(res.status, "failed")
            self.assertTrue(any("bad_copy.py" in e for e in res.errors))

            # Missing MIT LICENSE also fails.
            (root / "src" / "linkget" / "bad_copy.py").unlink()
            (root / "LICENSE").unlink()
            res_no_lic = CC.check_license_hygiene(root)
            self.assertEqual(res_no_lic.status, "failed")

    def test_mcp_schema_and_docs_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_minimal_clean_repo(root)
            self.assertEqual(CC.check_mcp_schema_and_docs(root).status, "passed")

            # Undocumented tool + undeclared required property must fail.
            (root / "src" / "linkget" / "mcp_server.py").write_text(
                "TOOLS = [\n"
                "    {\n"
                "        'name': 'undocumented_tool',\n"
                "        'description': 'Test.',\n"
                "        'inputSchema': {\n"
                "            'type': 'object',\n"
                "            'properties': {'url': {'type': 'string'}},\n"
                "            'required': ['missing_prop'],\n"
                "        },\n"
                "    }\n"
                "]\n",
                encoding="utf-8",
            )
            res = CC.check_mcp_schema_and_docs(root)
            self.assertEqual(res.status, "failed")
            self.assertTrue(any("missing_prop" in e for e in res.errors))
            self.assertTrue(any("undocumented_tool" in e for e in res.errors))

    def test_tla_sync_commit_parser_and_git_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_minimal_clean_repo(root)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            governed = root / "src" / "linkget" / "photos.py"
            governed.write_text("v = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()

            skill = root / ".agents" / "skills" / "verify-media-lifecycle" / "SKILL.md"
            skill.parent.mkdir(parents=True, exist_ok=True)
            skill.write_text(
                f"- `sync_commit`: `{sha}`\n- `src/linkget/photos.py`: `retain`\n",
                encoding="utf-8",
            )
            res_clean = CC.check_tla_sync_commit(root)
            self.assertEqual(res_clean.status, "passed")
            self.assertEqual(res_clean.details["sync_commit"], sha)
            self.assertEqual(res_clean.details["drifted_files"], [])

            # Modify governed file after sync_commit -> drift reported cleanly as warning.
            governed.write_text("v = 2\n", encoding="utf-8")
            subprocess.run(["git", "add", "src/linkget/photos.py"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "change photos"], cwd=root, check=True)
            res_drift = CC.check_tla_sync_commit(root)
            self.assertEqual(res_drift.status, "passed")
            self.assertEqual(res_drift.details["drifted_files"], ["src/linkget/photos.py"])
            self.assertTrue(res_drift.warnings)

    def test_optional_surfaces_and_raycast_checks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _create_minimal_clean_repo(root)
            self.assertEqual(CC.check_optional_surfaces(root).status, "skipped")
            self.assertEqual(CC.check_raycast_alignment(root).status, "skipped")

            # Valid pan-engine + macos/MenuBar pass.
            (root / "pan-engine").mkdir()
            (root / "pan-engine" / "go.mod").write_text("module linkget-pan\n\ngo 1.24\n", encoding="utf-8")
            (root / "pan-engine" / "main.go").write_text("package main\n", encoding="utf-8")
            (root / "macos" / "MenuBar" / "Sources").mkdir(parents=True)
            (root / "macos" / "MenuBar" / "Package.swift").write_text(
                "// swift-tools-version: 5.9\nplatforms: [.macOS(.v13)]\n", encoding="utf-8"
            )
            (root / "macos" / "MenuBar" / "Sources" / "App.swift").write_text("import SwiftUI\n", encoding="utf-8")
            self.assertEqual(CC.check_optional_surfaces(root).status, "passed")

            # Missing Raycast command file fails cleanly.
            (root / "raycast").mkdir()
            (root / "raycast" / "package.json").write_text(
                json.dumps({"license": "MIT", "commands": [{"name": "missing-cmd"}]}),
                encoding="utf-8",
            )
            self.assertEqual(CC.check_raycast_alignment(root).status, "failed")

    def test_real_repo_self_check_and_json_cli_contract(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = CC.main(["--json", "--root", str(REPO_ROOT)])
        self.assertEqual(code, 0, msg=buf.getvalue())
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["schema_version"], 1)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["failed"], 0)
        names = {c["name"] for c in payload["checks"]}
        self.assertEqual(
            names,
            {
                "stdlib_shadowing",
                "mcp_schema_and_docs",
                "raycast_alignment",
                "optional_surfaces",
                "tla_sync_commit",
                "license_hygiene",
            },
        )

    def test_weekly_compat_workflow_structure(self) -> None:
        self.assertTrue(WORKFLOW_PATH.is_file())
        text = WORKFLOW_PATH.read_text(encoding="utf-8")
        for expected in (
            "schedule:",
            "cron:",
            "workflow_dispatch:",
            "bundled",
            "stable",
            "nightly",
            "--pre",
            "scripts/check_compatibility.py",
            "scripts/check_consistency.py --json",
            "pan-engine/go.mod",
            "go vet -tags nowebtorrent,purego_utp,nosqlite ./...",
            "go test -tags nowebtorrent,purego_utp,nosqlite -race ./...",
            "macos/MenuBar/Package.swift",
            "swift test",
            "cache: false",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("cache-dependency-path: pan-engine/go.sum", text)


if __name__ == "__main__":
    unittest.main()
