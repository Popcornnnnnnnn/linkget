"""Offline unit tests for linkget.proxy_net (G24)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

from linkget.proxy_net import (
    ManagedProcessGroup,
    SystemProxyConfig,
    apply_low_priority_preexec,
    normalize_proxy_url,
    parse_scutil_proxy,
    read_macos_system_proxy,
    redact_proxy_url,
    resolve_proxy,
)


class ProxyNetTests(unittest.TestCase):
    def test_parse_scutil_proxy_all_enabled_socks_only_ipv6_and_disabled(self):
        full_output = """<dictionary> {
  ExceptionsList : <array> {
    0 : 127.0.0.1
    1 : localhost
    2 : *.local
  }
  HTTPEnable : 1
  HTTPPort : 7897
  HTTPProxy : 127.0.0.1
  HTTPSEnable : 1
  HTTPSPort : 7897
  HTTPSProxy : 127.0.0.1
  ProxyAutoConfigEnable : 1
  ProxyAutoConfigURLString : http://127.0.0.1:7897/proxy.pac
  SOCKSEnable : 1
  SOCKSPort : 7898
  SOCKSProxy : 127.0.0.1
}
"""
        cfg = read_macos_system_proxy(scutil_output=full_output)
        self.assertEqual(cfg.http, "http://127.0.0.1:7897")
        self.assertEqual(cfg.https, "http://127.0.0.1:7897")
        self.assertEqual(cfg.socks, "socks5h://127.0.0.1:7898")
        self.assertEqual(cfg.exceptions, ("127.0.0.1", "localhost", "*.local"))
        self.assertEqual(cfg.pac_url, "http://127.0.0.1:7897/proxy.pac")
        self.assertEqual(cfg.preferred_url, "http://127.0.0.1:7897")

        socks_only_ipv6 = """<dictionary> {
  HTTPEnable : 0
  HTTPProxy : 127.0.0.1
  HTTPPort : 7897
  HTTPSEnable : 0
  SOCKSEnable : 1
  SOCKSProxy : ::1
  SOCKSPort : 1080
}
"""
        cfg_socks = parse_scutil_proxy(socks_only_ipv6)
        self.assertIsNone(cfg_socks.http)
        self.assertIsNone(cfg_socks.https)
        self.assertEqual(cfg_socks.socks, "socks5h://[::1]:1080")
        self.assertEqual(cfg_socks.preferred_url, "socks5h://[::1]:1080")
        self.assertEqual(cfg_socks.as_urllib_proxies(), {"http": "socks5h://[::1]:1080", "https": "socks5h://[::1]:1080"})

        disabled = """<dictionary> {
  HTTPEnable : 0
  HTTPSEnable : 0
  SOCKSEnable : 0
}
"""
        cfg_empty = parse_scutil_proxy(disabled)
        self.assertIsNone(cfg_empty.preferred_url)
        self.assertEqual(cfg_empty.as_urllib_proxies(), {})

    def test_resolve_proxy_precedence_and_direct_override(self):
        mac_cfg = SystemProxyConfig(
            http="http://127.0.0.1:7897",
            https="http://127.0.0.1:7897",
            exceptions=("localhost", "*.local"),
        )
        reader = lambda: mac_cfg
        env = {
            "HTTPS_PROXY": "http://envuser:envpass@10.0.0.2:8080",
            "ALL_PROXY": "socks5h://10.0.0.3:1080",
            "NO_PROXY": "127.0.0.1,internal.lan",
        }

        # 1. Explicit wins over everything
        r1 = resolve_proxy(
            explicit_proxy="socks5h://alice:s3cr3t@127.0.0.1:9050",
            config_proxy="http://127.0.0.1:3128",
            env=env,
            macos_proxy_reader=reader,
        )
        self.assertEqual(r1.source, "explicit")
        self.assertEqual(r1.url, "socks5h://alice:s3cr3t@127.0.0.1:9050")
        self.assertEqual(r1.redacted_url, "socks5h://***@127.0.0.1:9050")
        self.assertNotIn("s3cr3t", r1.redacted_url)

        # 2. Explicit "direct" disables config/env/macos
        r_direct = resolve_proxy(
            explicit_proxy="direct",
            config_proxy="http://127.0.0.1:3128",
            env=env,
            macos_proxy_reader=reader,
        )
        self.assertEqual(r_direct.source, "explicit")
        self.assertIsNone(r_direct.url)
        self.assertEqual(r_direct.proxies, {})

        # 3. Config wins over env & macos
        r2 = resolve_proxy(
            explicit_proxy=None,
            config_proxy="127.0.0.1:3128",
            env=env,
            macos_proxy_reader=reader,
        )
        self.assertEqual(r2.source, "config")
        self.assertEqual(r2.url, "http://127.0.0.1:3128")

        # 4. Env wins over macos
        r3 = resolve_proxy(env=env, macos_proxy_reader=reader)
        self.assertEqual(r3.source, "env")
        self.assertEqual(r3.url, "http://envuser:envpass@10.0.0.2:8080")
        self.assertEqual(r3.redacted_url, "http://***@10.0.0.2:8080")
        self.assertEqual(r3.no_proxy, ("127.0.0.1", "internal.lan"))

        # 5. macOS system proxy fallback
        r4 = resolve_proxy(env={}, macos_proxy_reader=reader)
        self.assertEqual(r4.source, "macos")
        self.assertEqual(r4.url, "http://127.0.0.1:7897")
        self.assertEqual(r4.no_proxy, ("localhost", "*.local"))

        # 6. Nothing configured
        r5 = resolve_proxy(env={}, macos_proxy_reader=lambda: SystemProxyConfig())
        self.assertEqual(r5.source, "none")
        self.assertIsNone(r5.url)

    def test_redaction_and_validation(self):
        self.assertEqual(
            redact_proxy_url("http://user:my_secret_pw@proxy.example.com:8080/path?token=xyz"),
            "http://***@proxy.example.com:8080/path?token=REDACTED",
        )
        self.assertEqual(redact_proxy_url("http://127.0.0.1:7897"), "http://127.0.0.1:7897")
        self.assertEqual(normalize_proxy_url("127.0.0.1:7897"), "http://127.0.0.1:7897")
        with self.assertRaises(ValueError):
            normalize_proxy_url("ftp://127.0.0.1:21")
        with self.assertRaises(ValueError):
            normalize_proxy_url("http://127.0.0.1:7897\nX-Injected: 1")

    def test_managed_process_group_reaps_grandchild_and_applies_low_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "grandchild.pid"
            # Spawn a parent process that launches a sleeping grandchild and records its PID.
            script = (
                "import subprocess, sys, time, pathlib\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
                f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
                "time.sleep(30)\n"
            )
            with ManagedProcessGroup([sys.executable, "-c", script]) as group:
                deadline = time.monotonic() + 5.0
                while not pid_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(pid_file.exists())
                grandchild_pid = int(pid_file.read_text().strip())
                parent_pid = group.pid
                assert parent_pid is not None
                # Both parent and grandchild are alive while inside context
                os.kill(parent_pid, 0)
                os.kill(grandchild_pid, 0)

            # After context exit, BOTH parent and grandchild must be gone.
            for pid in (parent_pid, grandchild_pid):
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    try:
                        os.kill(pid, 0)
                        time.sleep(0.02)
                    except ProcessLookupError:
                        break
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)

        # Verify polite background CPU priority (os.nice delta)
        parent_nice = os.nice(0)
        with ManagedProcessGroup(
            [sys.executable, "-c", "import os; print(os.nice(0))"],
            low_priority=True,
            nice_delta=10,
            text=True,
        ) as nice_group:
            assert nice_group.proc is not None
            stdout, _ = nice_group.proc.communicate(timeout=5.0)
            child_nice = int(stdout.strip())
            self.assertGreaterEqual(child_nice, min(19, parent_nice + 10))

        with self.assertRaises(ValueError):
            apply_low_priority_preexec(nice_delta=-1)
        with self.assertRaises(ValueError):
            apply_low_priority_preexec(nice_delta=20)


if __name__ == "__main__":
    unittest.main()
