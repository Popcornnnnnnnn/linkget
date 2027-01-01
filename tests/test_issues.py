import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from linkget import cli, issues, jobs, update


class IssueTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.enter_patch(patch.dict(os.environ, LINKGET_HOME=home.name))
        self.gh = self.enter_patch(patch.object(issues.subprocess, "run"))
        self.failure = {
            "schema_version": 1, "command": "download", "ok": False, "site": "Bilibili video",
            "task_id": "private", "reference": "https://private.example/?token=private",
            "error": {"category": "extractor_failure", "phase": "download",
                      "message": "Cookie: private", "next_step": "open /private/example"},
        }

    def enter_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_issue(self, source="-", *args):
        out = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(self.failure))), contextlib.redirect_stdout(out):
            code = cli.main(["issue", source, "--json", "--non-interactive", *args])
        result = json.loads(out.getvalue())
        self.assertEqual(result["exit_code"], code)
        self.assertNotIn("private", out.getvalue())
        self.assertFalse(any("private" in str(call.args) for call in self.gh.call_args_list))
        return result

    def test_local_preview_and_receipt_match_without_external_processes(self):
        journal = jobs.Journal.create(["https://www.bilibili.com/video/private?token=private"], object())
        journal.update(1, status="failed", failure=self.failure["error"])
        before = journal.path.read_bytes()
        result = self.run_issue(journal.identifier)
        self.assertEqual(result["status"], "draft")
        self.assertIn("extractor_failure, bilibili, download", result["title"])
        self.assertEqual(self.run_issue(), result)
        self.assertEqual(before, journal.path.read_bytes())
        self.gh.assert_not_called()
        tty = io.StringIO()
        tty.isatty = lambda: True
        self.assertFalse(update.should_check_updates(["issue", journal.identifier], env={}, stderr=tty))

    def test_failed_batch_uses_first_failure_and_drops_untrusted_labels(self):
        self.failure = dict(self.failure, command="batch", items=[
            {"status": "completed"}, dict(self.failure, status="failed", site="private",
                                         error={"category": "postprocessing", "phase": "private"})])
        del self.failure["error"]
        self.assertIn("batch failed (postprocessing, unspecified, unspecified)", self.run_issue()["title"])
        self.gh.assert_not_called()

    def test_nested_command_does_not_echo_subcommand_or_input(self):
        self.failure["command"] = "pan get private"
        self.assertIn("[CLI] pan failed", self.run_issue()["title"])
        self.gh.assert_not_called()

    def test_abbreviated_flag_cannot_authorize_publication(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["issue", "-", "--sub"])
        self.gh.assert_not_called()

    def test_invalid_or_successful_input_cannot_submit(self):
        for changes in ({"ok": True}, {"exit_code": 130}, {"command": "private"},
                        {"error": {"category": "private"}}, {"error": None}, {"schema_version": 2}):
            with patch.dict(self.failure, changes):
                self.assertFalse(self.run_issue("-", "--submit")["ok"])
        self.assertFalse(self.run_issue("private", "--submit")["ok"])
        self.gh.assert_not_called()

    def test_submit_reuses_open_issue_or_posts_only_preview(self):
        preview = self.run_issue()
        self.gh.return_value.stdout = "42\n"
        result = self.run_issue("-", "--submit")
        self.assertEqual(result["status"], "existing")
        self.assertEqual(result["url"], issues.ISSUES + "/42")
        self.assertEqual(self.gh.call_count, 1)
        search = self.gh.call_args.args[0]
        self.assertIn("--paginate", search)
        self.assertIn(preview["title"], search[-1])
        self.gh.side_effect = [subprocess.CompletedProcess([], 0, ""), subprocess.CompletedProcess([], 0, "43")]
        result = self.run_issue("-", "--submit")
        self.assertEqual(result["status"], "created")
        self.assertEqual(result["url"], issues.ISSUES + "/43")
        post = self.gh.call_args.args[0]
        self.assertIn("repos/Popcornnnnnnnn/linkget/issues", post)
        self.assertIn("title=" + preview["title"], post)
        self.assertIn("body=" + preview["body"], post)
        self.assertIn("POST", post)

    def test_lookup_failure_stops_and_uncertain_submission_never_retries(self):
        self.gh.side_effect = FileNotFoundError("private")
        self.assertIn("Nothing submitted", self.run_issue("-", "--submit")["error"]["message"])
        self.assertEqual(self.gh.call_count, 1)
        self.gh.side_effect = [subprocess.CompletedProcess([], 0, ""), subprocess.TimeoutExpired("private", 30)]
        result = self.run_issue("-", "--submit")
        self.assertIn("unconfirmed", result["error"]["message"])
        self.assertFalse(result["error"]["retryable"])
        self.assertEqual(self.gh.call_count, 3)
