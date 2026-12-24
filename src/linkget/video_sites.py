"""Ask the installed yt-dlp which sites it knows, so new extractors need no list here."""
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from .runtime import run_process
else:
    from runtime import run_process

# yt-dlp matches addresses against its own list. This makes no network request.
_ASK = ("--ignore-config", "--no-plugin-dirs", "--list-extractors")

# Many news sites have an extractor for clips inside their stories. A story link keeps
# its text; the same site's video pages still count as videos.
_VIDEO_PATH = re.compile(
    r"/(?:videos?|video-clips?|watch|clips?|episodes?|player|embed|vod|tv|live|podcasts?|audio|play|programmes|av)(?:/|$)", re.I)
_STORY_PATH = re.compile(
    r"/(?:news|articles?|artikel|story|stories|blogs?|noticias?|nyheter|opinion|politics|clanek|recipes?|guides?)(?:/|$)"
    r"|/(?:19|20)\d\d/\d\d?(?:/|$)|/(?:19|20)\d\d-\d\d-\d\d/", re.I)
_STORY_HOSTS = (
    "bbc.com", "bbc.co.uk", "bostonglobe.com", "businessinsider.com", "buzzfeed.com", "genius.com", "inc.com",
    "nytimes.com", "slideshare.net", "substack.com", "theguardian.com", "theverge.com",
    "washingtonpost.com", "wsj.com",
)

_NO_VIDEO = re.compile(
    r"No video formats found|No (?:video|media)(?:/audio)? (?:content )?(?:was )?found|There(?:'s| is) no video"
    r"|does(?: not|n't) (?:contain|have) (?:a |any )?(?:video|media)|Unsupported URL", re.I)
# yt-dlp ends every sign-in refusal with this advice.
NEEDS_ACCOUNT = "to provide account credentials"
# Facebook gives the same answer for a private post and a removed one.
HIDDEN_FROM_GUESTS = "without being logged-in"


def page_without_video(messages):
    """True only when the site said so. yt-dlp asks for a bug report when it cannot tell."""
    return (bool(_NO_VIDEO.search(messages)) and HIDDEN_FROM_GUESTS not in messages
            and not re.search(r"please report this issue|HTTP Error|Unable to (?:download|extract)", messages))


def members_only(site):
    return f"Login required: {site} shows this only to its own members. LinkGet cannot sign in to {site}."


class PageWithoutVideo(RuntimeError):
    """The site is known, but this page holds no video."""


class AudioOnlySource(RuntimeError):
    """The site returned sound without a picture."""


def _ytdlp():
    return shutil.which("yt-dlp") or next(
        (path for path in ("/opt/homebrew/bin/yt-dlp", "/usr/local/bin/yt-dlp") if Path(path).is_file()), None)


def reads_as_story(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if _VIDEO_PATH.search(parsed.path) or host.startswith(("video.", "videos.", "tv.")):
        return False
    return bool(_STORY_PATH.search(parsed.path)) or any(
        host == name or host.endswith("." + name) for name in _STORY_HOSTS)


@lru_cache(maxsize=1024)
def extractor(url):
    """Name a working yt-dlp extractor for this URL, or None. Makes no network request."""
    tool = _ytdlp()
    if tool is None:
        return None
    try:
        result = run_process([tool, *_ASK, "--", url], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    name = None
    # Each extractor's name is followed by the indented addresses it takes.
    for line in (result.stdout or "").splitlines():
        if not line.startswith("  "):
            name = line.strip()
        elif (name and line.strip() == url and name != "generic"
              and not name.endswith((":shortener", "(CURRENTLY BROKEN)"))):
            return name
    return None


def is_video_page(url):
    return not reads_as_story(url) and extractor(url) is not None
