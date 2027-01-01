"""Build a public issue from fixed labels only. GitHub access requires --submit."""
import argparse
import json
import os
import subprocess
import sys
from urllib.parse import urlsplit

if __package__:
    from . import accounts, agent_output, jobs
    from .version import VERSION
else:
    import accounts, agent_output, jobs
    from version import VERSION


REPO = "Popcornnnnnnnn/linkget"
ISSUES = f"https://github.com/{REPO}/issues"
COMMANDS = (
    "download batch retry recover inspect sniff list record comments read pan tg bt cloud sync auth "
    "doctor config logout clean compare qr history search folders info setup guide upgrade"
).split()
CATEGORIES = (
    "rate_limit network login_required login_expired website_check access_refused unavailable "
    "unsupported browser_state postprocessing extractor_failure photos_verification_pending unknown"
).split()
PHASES = ("download", "save", "import", "postprocess", "pair")
SITES = (*accounts.SITES, "vimeo", "dailymotion", "wechat", "zhihu", "toutiao", "soundcloud", "bandcamp")


class SubmissionError(Exception):
    """Safe to display without exposing GitHub CLI output."""


def _failure(source):
    if source == "-":
        if sys.stdin.isatty():
            raise ValueError
        result = json.load(sys.stdin)
        if (not isinstance(result, dict) or result.get("schema_version") != 1
                or result.get("ok") is not False or result.get("exit_code") == 130
                or not isinstance(result.get("command"), str)):
            raise ValueError
        command = result["command"].partition(" ")[0]
        if command not in COMMANDS:
            raise ValueError
        if command != "batch" or result.get("error"):
            return command, result.get("site"), result.get("error")
        rows = result.get("items")
    else:
        rows = jobs.Journal.load(source).data["items"]
        command = "batch" if len(rows) > 1 else "download"
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and row.get("status") == "failed":
                if source == "-":
                    return command, row.get("site"), row.get("error")
                host = urlsplit(row["input"]).hostname or ""
                site = next((name for name, domain in accounts.SITES.items()
                             if host == domain or host.endswith("." + domain)), None)
                return command, site, row.get("failure")
    raise ValueError


def draft(source):
    command, site, error = _failure(source)
    if not isinstance(error, dict) or error.get("category") not in CATEGORIES:
        raise ValueError
    # Never forward the original message, URL, log, diagnostic text or task ID.
    site = site.lower() if isinstance(site, str) else ""
    if site in ("bilibili video", "bilibili audio", "bilibili post", "x article", "youtube music"):
        site = site.split()[0]
    if site not in SITES:
        site = "unspecified"
    phase = error.get("phase") if error.get("phase") in PHASES else "unspecified"
    category = error["category"]
    title = f"[CLI] {command} failed ({category}, {site}, {phase})"
    body = (f"Running `linkget {command if command != 'download' else 'URL'}` returned `{category}`.\n\n"
            f"- Site: {site}\n- Phase: {phase}\n- Reporting CLI: {VERSION}\n"
            f"- Platform: {sys.platform}, Python {sys.version_info.major}.{sys.version_info.minor}\n\n"
            "LinkGet omitted the source, paths and raw errors for privacy.")
    return {"title": title, "body": body}


def _github(*args):
    # Use gh's existing github.com credentials and never pass through its output on errors.
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", *args], stdin=subprocess.DEVNULL,
        capture_output=True, text=True, check=True, timeout=30,
        env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"},
    )
    return result.stdout.strip()


def submit(report):
    endpoint = f"repos/{REPO}/issues"
    try:
        # Look at open issues directly so a recent report need not be indexed by search yet.
        matches = _github(f"{endpoint}?state=open&per_page=100", "--paginate", "--jq",
                          f'.[] | select(.pull_request == null and .title == {json.dumps(report["title"])}) | .number')
        if matches:
            number = int(matches.splitlines()[0])
            return "existing", f"{ISSUES}/{number}"
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SubmissionError("Could not check open issues. Check gh auth status on github.com. Nothing submitted.") from None
    try:
        number = int(_github(endpoint, "--method", "POST", "--raw-field", "title=" + report["title"],
                             "--raw-field", "body=" + report["body"], "--jq", ".number"))
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SubmissionError(f"Submission unconfirmed. Check {ISSUES} before retrying.") from None
    return "created", f"{ISSUES}/{number}"


def main(argv):
    parser = argparse.ArgumentParser(prog="linkget issue", allow_abbrev=False,
                                     description=f"Preview a bug report locally. Only --submit posts publicly to {ISSUES}.")
    parser.add_argument("source", metavar="TASK_ID", help="failed download task from linkget tasks, or - for failed --json output on stdin")
    parser.add_argument("--submit", action="store_true", help="reuse a matching open issue or publish via authenticated GitHub CLI")
    parser.add_argument("--json", action="store_true", help="print structured output")
    parser.add_argument("--non-interactive", action="store_true", help="accepted for scripts, never prompts")
    args = parser.parse_args(argv)
    result = {"schema_version": agent_output.SCHEMA_VERSION, "command": "issue", "ok": True,
              "exit_code": 0, "status": "draft", "url": ISSUES}
    try:
        result.update(draft(args.source))
        if args.submit:
            result["status"], result["url"] = submit(result)
    except (ValueError, OSError, RecursionError, SubmissionError) as exc:
        message = (str(exc) if isinstance(exc, SubmissionError) else
                   "Use a failed download task ID or pipe a failed LinkGet JSON result with an error category to linkget issue -.")
        result.update(ok=False, exit_code=1, status="error", error={"message": message, "retryable": False})
    if args.json:
        agent_output.emit(result)
    elif not result["ok"]:
        print(result["error"]["message"], file=sys.stderr)
    elif args.submit:
        print(result["status"], result["url"])
    else:
        print(f"{result['title']}\n\n{result['body']}\n\nLocal draft only. Use --submit to publish to {ISSUES}.")
    return result["exit_code"]
