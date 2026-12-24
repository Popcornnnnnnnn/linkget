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

# yt-dlp names the extractor before its first request. The closed proxy port stops
# that request, so the question is answered locally in well under a second.
_ASK = ("--ignore-config", "--no-plugin-dirs", "--ies", "all,-generic", "--proxy", "http://127.0.0.1:9",
        "--retries", "0", "--extractor-retries", "0", "--socket-timeout", "2", "--no-warnings",
        "--simulate", "--no-playlist")
# Sites that check for an account first report an error under their name instead.
_NAMED = re.compile(r"^(?:\[(?P<name>[^\]]+)\] Extracting URL: |ERROR: \[(?P<refused>[^\]]+)\] )", re.M)

# Many news sites have an extractor for clips inside their stories. A story link keeps
# its text; the same site's video pages still count as videos.
_VIDEO_PATH = re.compile(r"video|watch|clip|episode|player|embed|/vod|/tv/|/live|podcast|/audio|/play/|/programmes/", re.I)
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


def page_without_video(url, messages):
    if HIDDEN_FROM_GUESTS in messages:
        return False
    # A story without a clip breaks an extractor that looks for one. On an address
    # that promises a video, the same message is a real failure.
    return bool(_NO_VIDEO.search(messages)) or (
        "Unable to extract" in messages and not _VIDEO_PATH.search(urlsplit(url).path)
        and urlsplit(url).hostname != "www.facebook.com")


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
    """Name the yt-dlp extractor for this URL, or None. Makes no network request."""
    tool = _ytdlp()
    if tool is None:
        return None
    try:
        result = run_process([tool, *_ASK, "--", url], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    found = _NAMED.search((result.stdout or "") + "\n" + (result.stderr or ""))
    name = found and (found["name"] or found["refused"])
    return name if name != "UnsupportedURL" else None


def is_video_page(url):
    return not reads_as_story(url) and extractor(url) is not None
