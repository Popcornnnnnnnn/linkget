"""Clean-room dark interactive terminal TUI and searchable offline help (G31a).

Uses Textual when installed and falls back cleanly to a pure-stdlib dark ANSI
interactive renderer with zero required third-party runtime dependencies.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import importlib.util
import json
import os
import re
import sys
import urllib.parse

__all__ = [
    "BUILTIN_HELP_TOPICS",
    "CODEC_OPTIONS",
    "DESTINATIONS",
    "HAS_TEXTUAL",
    "QUALITY_OPTIONS",
    "SAVE_MODES",
    "SUBFOLDER_OPTIONS",
    "TUI_TABS",
    "HelpTopic",
    "LibraryRecord",
    "PickerItem",
    "PickerState",
    "QueueItem",
    "QuickSaveForm",
    "TuiAction",
    "TuiController",
    "TuiError",
    "TuiNonInteractiveError",
    "TuiState",
    "build_cli_args_from_state",
    "compress_index_selection",
    "create_textual_app",
    "ensure_interactive_tty",
    "extract_input_targets",
    "format_help_results",
    "redact_display_url",
    "render_ansi_screen",
    "run_tui",
    "search_help_topics",
]

HAS_TEXTUAL = importlib.util.find_spec("textual") is not None

TUI_TABS = ("save", "picker", "queue", "library", "help")
SAVE_MODES = ("auto", "photo", "video", "audio", "article", "read", "sniff", "record")
DESTINATIONS = ("photos", "folder")
QUALITY_OPTIONS = ("best", "4k", "1080p", "720p", "audio")
CODEC_OPTIONS = ("compat", "size", "quality", "h264", "h265", "av1", "vp9")
SUBFOLDER_OPTIONS = ("none", "site", "site-author")

_TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})
_URL_TOKEN_RE = re.compile(r"(?:https?://|magnet:\?|thunder://)[^\s'\"<>]+", re.IGNORECASE)
_SENSITIVE_PARAM_PARTS = (
    "token",
    "auth",
    "sig",
    "secret",
    "pass",
    "key",
    "cookie",
    "sess",
    "cred",
    "policy",
    "ticket",
    "pwd",
    "upsig",
    "hy_token",
)

# Dark-theme ANSI palette (256-color / truecolor safe fallbacks).
_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_BG_DARK = "\x1b[48;5;234m"
_BG_HEADER = "\x1b[48;5;236m"
_BG_ACTIVE = "\x1b[48;5;24m"
_FG_TEXT = "\x1b[38;5;252m"
_FG_MUTED = "\x1b[38;5;244m"
_FG_CYAN = "\x1b[38;5;81m"
_FG_GREEN = "\x1b[38;5;114m"
_FG_AMBER = "\x1b[38;5;221m"
_FG_RED = "\x1b[38;5;203m"
_FG_WHITE = "\x1b[38;5;255m"


class TuiError(RuntimeError):
    """Base error for LinkGet terminal TUI operations."""


class TuiNonInteractiveError(TuiError):
    """Raised when interactive TUI launch is attempted in a non-interactive environment."""


@dataclass
class QuickSaveForm:
    raw_input: str = ""
    mode: str = "auto"
    destination: str = "photos"
    folder_path: str = ""
    quality: str = "best"
    codec: str = "compat"
    allow_hdr: bool = True
    save_cover: bool = False
    embed_cover: bool = False
    save_subs: bool = False
    embed_subs: bool = False
    sub_langs: str = "zh,orig"
    gif: bool = False
    gif_max_size: str = "1MB"
    gif_original: bool = False
    danmaku: bool = False
    burn_danmaku: bool = False
    items: str = ""
    subfolder: str = "none"
    filename_template: str = "default"
    proxy: str = ""
    upload_gdrive: bool = False
    no_pcdn: bool = False
    clip_accurate: bool = False


@dataclass
class PickerItem:
    index: int
    title: str
    url: str
    duration_seconds: float | None = None
    available: bool = True
    selected: bool = False
    extra: str = ""


@dataclass
class PickerState:
    collection_title: str = ""
    source_url: str = ""
    items: list[PickerItem] = field(default_factory=list)
    filter_query: str = ""
    cursor: int = 0
    current_index: int | None = None


@dataclass
class QueueItem:
    task_id: str
    label: str
    url: str
    status: str = "active"  # active | paused | completed | failed | cancelled
    progress_percent: float = 0.0
    speed_bps: float = 0.0
    eta_seconds: float | None = None
    error: str | None = None


@dataclass(frozen=True)
class LibraryRecord:
    item_id: str
    title: str
    site: str
    url: str
    status: str = "completed"
    folder: str = ""
    author: str = ""
    saved_path: str = ""
    created_at: str = ""
    notes: str = ""


@dataclass(frozen=True)
class HelpTopic:
    topic_id: str
    title: str
    category: str
    summary: str
    keywords: tuple[str, ...]
    commands: tuple[str, ...] = ()
    troubleshooting: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "topic_id": self.topic_id,
            "title": self.title,
            "category": self.category,
            "summary": self.summary,
            "keywords": list(self.keywords),
            "commands": list(self.commands),
            "troubleshooting": list(self.troubleshooting),
        }


@dataclass(frozen=True)
class TuiAction:
    kind: str
    payload: dict[str, object] = field(default_factory=dict)


@dataclass
class TuiState:
    active_tab: str = "save"
    save_form: QuickSaveForm = field(default_factory=QuickSaveForm)
    picker: PickerState = field(default_factory=PickerState)
    queue: list[QueueItem] = field(default_factory=list)
    queue_cursor: int = 0
    library_query: str = ""
    library_site_filter: str = ""
    library_folder_filter: str = ""
    library_records: list[LibraryRecord] = field(default_factory=list)
    library_cursor: int = 0
    library_show_detail: bool = False
    help_query: str = ""
    help_cursor: int = 0
    status_message: str = "Ready. Press 1-5 to switch tabs, q to quit."
    last_error: str | None = None
    should_quit: bool = False


BUILTIN_HELP_TOPICS: tuple[HelpTopic, ...] = (
    HelpTopic(
        topic_id="proxy",
        title="Proxy & Network Routing",
        category="network",
        summary=(
            "Configure HTTP/HTTPS/SOCKS5 proxies with precedence: --proxy > config > "
            "HTTPS_PROXY/ALL_PROXY > macOS System Proxy (scutil --proxy)."
        ),
        keywords=("proxy", "socks5", "http", "https", "scutil", "macos", "direct", "network", "代理", "网络"),
        commands=(
            "linkget URL --proxy socks5h://127.0.0.1:7897",
            "linkget URL --proxy direct",
            "linkget config --proxy http://127.0.0.1:7897",
        ),
        troubleshooting=(
            "Use --proxy direct to bypass both environment and macOS system proxies.",
            "Credentials in proxy URLs are redacted automatically in logs and error output.",
        ),
    ),
    HelpTopic(
        topic_id="login",
        title="Isolated Login, Cookies & Keychain Secret Store",
        category="auth",
        summary=(
            "Sign in via LinkGet's isolated Chrome/Edge/Brave profile or Bilibili QR login; "
            "cookies are encrypted at rest with a macOS Keychain master key."
        ),
        keywords=("login", "cookie", "cookies", "keychain", "auth", "qr", "browser", "isolated", "登录", "扫码", "钥匙串"),
        commands=(
            "linkget auth login bilibili",
            "linkget auth qr bilibili",
            "linkget doctor --json",
        ),
        troubleshooting=(
            "Never point LinkGet at your daily browser profile; use the isolated profile so sessions stay clean.",
            "Ephemeral cookie files passed to extractors are stored in 0o700 temp dirs and wiped immediately on exit.",
        ),
    ),
    HelpTopic(
        topic_id="weixin-channels",
        title="WeChat Channels (视频号)",
        category="sites",
        summary=(
            "Download WeChat Channels share links (weixin.qq.com/sph/... and channels.weixin.qq.com/...) "
            "for both videos and photo galleries using your hy_token session."
        ),
        keywords=("weixin", "wechat", "channels", "sph", "hy_token", "yuanbao", "视频号", "微信"),
        commands=(
            "linkget https://weixin.qq.com/sph/EXAMPLE",
            "linkget inspect https://weixin.qq.com/sph/EXAMPLE --json",
        ),
        troubleshooting=(
            "If ChannelsAuthRequiredError appears, refresh your hy_token cookie; LinkGet never bypasses auth or DRM.",
            "Duplicate posts shared under different short codes are deduplicated by stable author+timestamp ID.",
        ),
    ),
    HelpTopic(
        topic_id="bilibili",
        title="Bilibili VIP, CDN Ranking, Collections & Danmaku",
        category="sites",
        summary=(
            "Prioritize official upos-sz/cn CDN nodes over slow PCDN mirrors, pick episodes from "
            "UP spaces/favorites/seasons, render ASS danmaku, and export comments."
        ),
        keywords=("bilibili", "bili", "pcdn", "upos", "vip", "4k", "danmaku", "ass", "comments", "b站", "弹幕", "评论", "合集"),
        commands=(
            "linkget https://www.bilibili.com/video/BV1xx411c7mD --no-pcdn --quality 4k",
            "linkget https://www.bilibili.com/video/BV1xx411c7mD --danmaku",
            "linkget https://space.bilibili.com/12345 --items 1-5",
        ),
        troubleshooting=(
            "Use --no-pcdn to probe and rank official Bilibili CDN nodes ahead of mcdn/szbdyd PCDN mirrors.",
            "Danmaku burning refuses HDR videos by default to avoid washed-out colors; export .ass sidecar instead.",
        ),
    ),
    HelpTopic(
        topic_id="pan-bt-tg",
        title="Cloud Drives (Pan), BitTorrent/Magnet, Thunder & Telegram",
        category="transfers",
        summary=(
            "Download from Baidu/Quark/123Pan/Mega/PikPak share links, BitTorrent magnets/.torrent files, "
            "thunder:// links, and Telegram channels via the Go transfer engine."
        ),
        keywords=("pan", "baidu", "quark", "123pan", "mega", "pikpak", "torrent", "magnet", "bt", "thunder", "telegram", "tg", "网盘", "磁力", "迅雷"),
        commands=(
            "linkget 'magnet:?xt=urn:btih:...' --to ~/Downloads",
            "linkget 'https://pan.baidu.com/s/...' --to ~/Downloads",
            "linkget 'https://t.me/channel/123' --to ~/Downloads",
        ),
        troubleshooting=(
            "Private torrents strictly disable DHT, PEX, and public tracker injection.",
            "Cloud staging copies are only cleaned when their cryptographic ownership receipt matches the task.",
        ),
    ),
    HelpTopic(
        topic_id="photos",
        title="macOS Photos Import & Ownership Verification",
        category="destinations",
        summary=(
            "Import verified photos, videos, and Live Photos into macOS Photos with immutable FileProof "
            "receipts and safe --redownload recovery."
        ),
        keywords=("photos", "livephoto", "fileproof", "ownership", "redownload", "receipt", "cleanup", "相册", "实况"),
        commands=(
            "linkget URL --to photos",
            "linkget retry TASK_ID --redownload",
            "linkget clean",
        ),
        troubleshooting=(
            "LinkGet never deletes shared originals or unverified staging files when a receipt check fails.",
            "Use --to /path/to/folder to save directly to Finder folders with optional --subfolder and templates.",
        ),
    ),
    HelpTopic(
        topic_id="mcp-agent",
        title="MCP Server & Non-Interactive Agent Automation",
        category="automation",
        summary=(
            "Run LinkGet from AI agents and scripts using --non-interactive --json or the built-in "
            "MCP server tools (download_media, sniff_media, read_content)."
        ),
        keywords=("mcp", "agent", "json", "non-interactive", "automation", "cli", "script", "raycast", "自动化"),
        commands=(
            "linkget inspect URL --non-interactive --json",
            "linkget sniff URL --non-interactive --json",
            "linkget mcp",
        ),
        troubleshooting=(
            "Interactive TUI refuses to start when --non-interactive, LINKGET_NON_INTERACTIVE=1, or non-TTY I/O is detected.",
            "Always pass --json in automation pipelines for stable schema_version=1 payloads.",
        ),
    ),
    HelpTopic(
        topic_id="quick-save",
        title="Quality, Codec, Cover, Subtitles, X GIF & Clipping",
        category="media",
        summary=(
            "Control resolution/codec/HDR preferences, save or embed covers & bilingual subtitles, "
            "compress X/Twitter videos to <=1MB GIFs, and cut frame-accurate clips."
        ),
        keywords=("quality", "codec", "hdr", "cover", "subtitle", "subs", "gif", "clip", "accurate", "items", "subfolder", "template", "画质", "字幕", "封面"),
        commands=(
            "linkget URL --quality 1080p --codec compat --no-hdr",
            "linkget URL --embed-cover --embed-subs --sub-langs zh,orig",
            "linkget URL --gif --gif-max-size 1MB",
        ),
        troubleshooting=(
            "Use --codec compat (H.264/AAC) for maximum macOS QuickTime and Photos compatibility.",
            "Use --clip-accurate when exact frame boundaries matter more than stream-copy speed.",
        ),
    ),
    HelpTopic(
        topic_id="tui-shortcuts",
        title="TUI Keyboard Navigation & Shortcuts",
        category="tui",
        summary=(
            "Navigate tabs (1-5 or Tab), filter and multi-select collection items, manage live queue "
            "tasks, inspect library records, and search help without leaving the keyboard."
        ),
        keywords=("tui", "shortcut", "shortcuts", "keys", "keyboard", "picker", "queue", "help", "快捷键"),
        commands=(
            "linkget tui",
            "linkget help --search proxy",
        ),
        troubleshooting=(
            "Picker keys: j/k or Up/Down move, Space toggles item, a selects all, i inverts, c selects after current, / filters.",
            "Queue keys: x cancels active/paused task, r retries failed/cancelled task, p pauses/resumes.",
        ),
    ),
)


def redact_display_url(url: str) -> str:
    """Redact credentials and sensitive query parameter values for TUI display."""
    if not isinstance(url, str) or not url.strip():
        return ""
    cleaned = url.strip()
    if cleaned.lower().startswith(("magnet:", "thunder://")):
        return cleaned
    try:
        parts = urllib.parse.urlsplit(cleaned)
    except ValueError:
        return "<invalid-url>"
    netloc = parts.netloc
    if "@" in netloc:
        _, host = netloc.rsplit("@", 1)
        netloc = f"***@{host}"
    query = ""
    if parts.query:
        pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        redacted = [
            (
                k,
                "REDACTED"
                if any(part in k.lower() for part in _SENSITIVE_PARAM_PARTS)
                else v,
            )
            for k, v in pairs
        ]
        query = urllib.parse.urlencode(redacted, doseq=True)
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, query, ""))


_TRAILING_URL_PUNCT = ".,);]}>\"'。，！？）】》」』"


def extract_input_targets(raw_input: str) -> list[str]:
    """Extract deduplicated http(s), magnet, or thunder targets from multi-line or share text."""
    if not isinstance(raw_input, str) or not raw_input.strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _URL_TOKEN_RE.finditer(raw_input):
        token = match.group(0).rstrip(_TRAILING_URL_PUNCT)
        if token and token not in seen:
            seen.add(token)
            found.append(token)
    if not found:
        for line in raw_input.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("-") and stripped not in seen:
                seen.add(stripped)
                found.append(stripped)
    return found


def compress_index_selection(indices: Sequence[int]) -> str:
    """Compress positive 1-based indices into a compact range spec like '1-3,5,7-9'."""
    unique = sorted({int(i) for i in indices if int(i) > 0})
    if not unique:
        return ""
    ranges: list[str] = []
    start = prev = unique[0]
    for idx in unique[1:]:
        if idx == prev + 1:
            prev = idx
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = idx
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)


def _validate_safe_cli_value(name: str, value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty.")
    if cleaned.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"Unsafe CLI option value for {name}: {value!r}")
    return cleaned


def _validate_safe_path_value(name: str, value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty.")
    if cleaned.startswith("-") or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"Unsafe path value for {name}: {value!r}")
    return cleaned


def build_cli_args_from_state(state: TuiState) -> list[str]:
    """Build injection-safe `linkget` CLI argv from the current Quick Save form state."""
    form = state.save_form
    targets = extract_input_targets(form.raw_input)
    if not targets:
        raise ValueError("Enter at least one URL, share text, magnet, or pan link before saving.")

    mode = form.mode if form.mode in SAVE_MODES else "auto"
    if mode == "read":
        args = ["read"]
        if form.danmaku:
            args.append("--danmaku")
        if form.proxy.strip():
            args.extend(["--proxy", _validate_safe_cli_value("proxy", form.proxy)])
        args.append("--")
        args.extend(targets)
        return args

    if mode == "sniff":
        args = ["sniff"]
        if form.proxy.strip():
            args.extend(["--proxy", _validate_safe_cli_value("proxy", form.proxy)])
        args.append("--")
        args.append(targets[0])
        return args

    if mode == "record":
        args = ["record"]
        if form.folder_path.strip():
            args.extend(["--to", _validate_safe_path_value("folder_path", form.folder_path)])
        if form.proxy.strip():
            args.extend(["--proxy", _validate_safe_cli_value("proxy", form.proxy)])
        args.append("--")
        args.append(targets[0])
        return args

    args: list[str] = []
    if mode in {"photo", "video", "article"}:
        args.extend(["--as", mode])
    elif mode == "audio":
        args.append("--audio")

    if form.destination == "folder" and form.folder_path.strip():
        args.extend(["--to", _validate_safe_path_value("folder_path", form.folder_path)])
    elif form.destination == "photos":
        args.extend(["--to", "photos"])

    if form.quality and form.quality != "best":
        args.extend(["--quality", _validate_safe_cli_value("quality", form.quality)])
    if form.codec and form.codec != "compat":
        args.extend(["--codec", _validate_safe_cli_value("codec", form.codec)])
    if not form.allow_hdr:
        args.append("--no-hdr")
    if form.no_pcdn:
        args.append("--no-pcdn")
    if form.clip_accurate:
        args.append("--clip-accurate")
    if form.save_cover:
        args.append("--save-cover")
    if form.embed_cover:
        args.append("--embed-cover")
    if form.save_subs:
        args.append("--save-subs")
    if form.embed_subs:
        args.append("--embed-subs")
    if (form.save_subs or form.embed_subs) and form.sub_langs.strip():
        args.extend(["--sub-langs", _validate_safe_cli_value("sub_langs", form.sub_langs)])
    if form.gif:
        args.append("--gif")
        if form.gif_original:
            args.append("--gif-original")
        elif form.gif_max_size.strip():
            args.extend(["--gif-max-size", _validate_safe_cli_value("gif_max_size", form.gif_max_size)])
    if form.danmaku:
        args.append("--danmaku")
    if form.burn_danmaku:
        args.append("--burn-danmaku")
    if form.items.strip():
        args.extend(["--items", _validate_safe_cli_value("items", form.items)])
    if form.subfolder and form.subfolder != "none":
        args.extend(["--subfolder", _validate_safe_cli_value("subfolder", form.subfolder)])
    if form.filename_template and form.filename_template != "default":
        args.extend(["--filename-template", _validate_safe_cli_value("filename_template", form.filename_template)])
    if form.proxy.strip():
        args.extend(["--proxy", _validate_safe_cli_value("proxy", form.proxy)])
    if form.upload_gdrive:
        args.append("--upload-gdrive")

    args.append("--")
    args.extend(targets)
    return args


def search_help_topics(
    query: str = "",
    *,
    topics: Sequence[HelpTopic] = BUILTIN_HELP_TOPICS,
) -> list[HelpTopic]:
    """Search curated offline help topics across titles, keywords, summaries, and commands."""
    cleaned = (query or "").strip().lower()
    if not cleaned:
        return list(topics)

    terms = [part for part in re.split(r"\s+", cleaned) if part]
    scored: list[tuple[int, int, HelpTopic]] = []
    for idx, topic in enumerate(topics):
        tid = topic.topic_id.lower()
        title = topic.title.lower()
        category = topic.category.lower()
        kw_blob = " ".join(k.lower() for k in topic.keywords)
        body_blob = " ".join(
            [
                topic.summary.lower(),
                " ".join(c.lower() for c in topic.commands),
                " ".join(t.lower() for t in topic.troubleshooting),
            ]
        )
        full = f"{tid} {title} {category} {kw_blob} {body_blob}"
        if not all(term in full for term in terms):
            continue
        score = 0
        for term in terms:
            if term == tid or term in topic.keywords:
                score += 10
            elif term in title or term in category:
                score += 6
            elif term in kw_blob:
                score += 4
            else:
                score += 2
        scored.append((-score, idx, topic))

    scored.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in scored]


def format_help_results(topics: Sequence[HelpTopic], *, as_json: bool = False) -> str:
    """Format help search results for `linkget help --search QUERY`."""
    if as_json:
        return json.dumps(
            {
                "schema_version": 1,
                "count": len(topics),
                "topics": [t.to_dict() for t in topics],
            },
            ensure_ascii=False,
            indent=2,
        )
    if not topics:
        return "No matching help topics found. Try keywords like: proxy, login, bilibili, channels, pan, photos, mcp."
    blocks: list[str] = []
    for topic in topics:
        lines = [f"[{topic.topic_id}] {topic.title} ({topic.category})", f"  {topic.summary}"]
        for cmd in topic.commands:
            lines.append(f"  $ {cmd}")
        for tip in topic.troubleshooting:
            lines.append(f"  * {tip}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def ensure_interactive_tty(
    *,
    non_interactive: bool = False,
    env: Mapping[str, str] | None = None,
    stdin: object | None = None,
    stdout: object | None = None,
) -> None:
    """Guard against launching an interactive TUI in scripts, CI, or non-TTY pipes."""
    env_map = os.environ if env is None else env
    if non_interactive:
        raise TuiNonInteractiveError(
            "Interactive TUI is disabled when --non-interactive is set. "
            "Use direct CLI flags with --json instead (for example: linkget inspect URL --non-interactive --json)."
        )
    if str(env_map.get("LINKGET_NON_INTERACTIVE", "")).strip().lower() in _TRUTHY_ENV:
        raise TuiNonInteractiveError(
            "Interactive TUI is disabled because LINKGET_NON_INTERACTIVE is set. "
            "Use CLI flags with --json for automation."
        )
    if str(env_map.get("TERM", "")).strip().lower() == "dumb":
        raise TuiNonInteractiveError(
            "Interactive TUI cannot start on TERM=dumb. Use standard CLI flags with --json instead."
        )
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    in_tty = bool(getattr(in_stream, "isatty", lambda: False)())
    out_tty = bool(getattr(out_stream, "isatty", lambda: False)())
    if not (in_tty and out_tty):
        raise TuiNonInteractiveError(
            "Interactive TUI requires a TTY on stdin and stdout. "
            "For scripts or AI agents, pass --non-interactive --json with standard CLI commands."
        )


class TuiController:
    """Deterministic MVC controller for all 5 LinkGet TUI tabs and actions."""

    def __init__(
        self,
        state: TuiState | None = None,
        *,
        on_submit: Callable[[list[str]], str | None] | None = None,
        on_qr_scan: Callable[[], Sequence[str]] | None = None,
        on_library_search: Callable[[str, str, str], Sequence[LibraryRecord]] | None = None,
        on_queue_cancel: Callable[[QueueItem], None] | None = None,
        on_queue_retry: Callable[[QueueItem], None] | None = None,
    ):
        self.state = state or TuiState()
        self._on_submit = on_submit
        self._on_qr_scan = on_qr_scan
        self._on_library_search = on_library_search
        self._on_queue_cancel = on_queue_cancel
        self._on_queue_retry = on_queue_retry

    # --- Navigation ---

    def select_tab(self, tab: str) -> None:
        if tab not in TUI_TABS:
            raise ValueError(f"Unknown TUI tab: {tab!r}")
        self.state.active_tab = tab
        self.state.last_error = None
        self.state.status_message = f"Switched to {tab} tab."

    def next_tab(self) -> str:
        idx = (TUI_TABS.index(self.state.active_tab) + 1) % len(TUI_TABS)
        self.select_tab(TUI_TABS[idx])
        return self.state.active_tab

    def prev_tab(self) -> str:
        idx = (TUI_TABS.index(self.state.active_tab) - 1) % len(TUI_TABS)
        self.select_tab(TUI_TABS[idx])
        return self.state.active_tab

    # --- Quick Save tab ---

    def set_input(self, raw_text: str) -> list[str]:
        self.state.save_form.raw_input = str(raw_text)
        targets = extract_input_targets(self.state.save_form.raw_input)
        self.state.status_message = f"Detected {len(targets)} target(s)."
        self.state.last_error = None
        return targets

    def cycle_mode(self) -> str:
        cur = self.state.save_form.mode
        idx = (SAVE_MODES.index(cur) + 1) % len(SAVE_MODES) if cur in SAVE_MODES else 0
        self.state.save_form.mode = SAVE_MODES[idx]
        self.state.status_message = f"Mode: {self.state.save_form.mode}"
        return self.state.save_form.mode

    def cycle_destination(self) -> str:
        cur = self.state.save_form.destination
        idx = (DESTINATIONS.index(cur) + 1) % len(DESTINATIONS) if cur in DESTINATIONS else 0
        self.state.save_form.destination = DESTINATIONS[idx]
        self.state.status_message = f"Destination: {self.state.save_form.destination}"
        return self.state.save_form.destination

    def cycle_quality(self) -> str:
        cur = self.state.save_form.quality
        idx = (QUALITY_OPTIONS.index(cur) + 1) % len(QUALITY_OPTIONS) if cur in QUALITY_OPTIONS else 0
        self.state.save_form.quality = QUALITY_OPTIONS[idx]
        self.state.status_message = f"Quality: {self.state.save_form.quality}"
        return self.state.save_form.quality

    def cycle_codec(self) -> str:
        cur = self.state.save_form.codec
        idx = (CODEC_OPTIONS.index(cur) + 1) % len(CODEC_OPTIONS) if cur in CODEC_OPTIONS else 0
        self.state.save_form.codec = CODEC_OPTIONS[idx]
        self.state.status_message = f"Codec: {self.state.save_form.codec}"
        return self.state.save_form.codec

    def cycle_subfolder(self) -> str:
        cur = self.state.save_form.subfolder
        idx = (SUBFOLDER_OPTIONS.index(cur) + 1) % len(SUBFOLDER_OPTIONS) if cur in SUBFOLDER_OPTIONS else 0
        self.state.save_form.subfolder = SUBFOLDER_OPTIONS[idx]
        self.state.status_message = f"Subfolder layout: {self.state.save_form.subfolder}"
        return self.state.save_form.subfolder

    def toggle_option(self, field_name: str) -> bool:
        allowed = {
            "allow_hdr",
            "save_cover",
            "embed_cover",
            "save_subs",
            "embed_subs",
            "gif",
            "gif_original",
            "danmaku",
            "burn_danmaku",
            "upload_gdrive",
            "no_pcdn",
            "clip_accurate",
        }
        if field_name not in allowed:
            raise ValueError(f"Unknown toggle option: {field_name!r}")
        new_value = not bool(getattr(self.state.save_form, field_name))
        setattr(self.state.save_form, field_name, new_value)
        self.state.status_message = f"{field_name} = {'on' if new_value else 'off'}"
        return new_value

    def trigger_clipboard_qr(self) -> list[str]:
        if self._on_qr_scan is None:
            self.state.last_error = "Clipboard QR scanner is not connected in this session."
            return []
        try:
            links = [str(item).strip() for item in self._on_qr_scan() if str(item).strip()]
        except Exception as exc:
            self.state.last_error = f"QR scan failed: {exc}"
            return []
        if not links:
            self.state.status_message = "No supported links found in clipboard QR image."
            return []
        existing = self.state.save_form.raw_input.strip()
        self.state.save_form.raw_input = f"{existing}\n" + "\n".join(links) if existing else "\n".join(links)
        self.state.last_error = None
        self.state.status_message = f"Scanned {len(links)} link(s) from clipboard QR."
        return links

    def submit_quick_save(self) -> TuiAction:
        argv = build_cli_args_from_state(self.state)
        task_id = f"task-{len(self.state.queue) + 1}"
        if self._on_submit is not None:
            custom_id = self._on_submit(argv)
            if custom_id:
                task_id = custom_id
        targets = extract_input_targets(self.state.save_form.raw_input)
        label = targets[0] if len(targets) == 1 else f"{targets[0]} (+{len(targets) - 1} more)"
        self.state.queue.append(
            QueueItem(
                task_id=task_id,
                label=redact_display_url(label),
                url=targets[0],
                status="active",
                progress_percent=0.0,
            )
        )
        self.state.last_error = None
        self.state.status_message = f"Queued {task_id}: linkget {' '.join(argv[:4])}..."
        return TuiAction(kind="submit", payload={"task_id": task_id, "argv": argv})

    # --- Collection / Gallery Picker tab ---

    def load_picker_items(
        self,
        items: Sequence[PickerItem],
        *,
        title: str = "",
        source_url: str = "",
        current_index: int | None = None,
    ) -> None:
        self.state.picker = PickerState(
            collection_title=title,
            source_url=source_url,
            items=list(items),
            filter_query="",
            cursor=0,
            current_index=current_index,
        )
        self.state.status_message = f"Loaded {len(items)} item(s) into picker."

    def visible_picker_items(self) -> list[PickerItem]:
        query = self.state.picker.filter_query.strip().lower()
        if not query:
            return list(self.state.picker.items)
        return [
            item
            for item in self.state.picker.items
            if query in item.title.lower()
            or query in item.url.lower()
            or query == str(item.index)
        ]

    def _clamp_picker_cursor(self) -> list[PickerItem]:
        visible = self.visible_picker_items()
        if not visible:
            self.state.picker.cursor = 0
        else:
            self.state.picker.cursor = max(0, min(self.state.picker.cursor, len(visible) - 1))
        return visible

    def picker_move(self, delta: int) -> int:
        visible = self._clamp_picker_cursor()
        if not visible:
            return 0
        self.state.picker.cursor = max(0, min(self.state.picker.cursor + delta, len(visible) - 1))
        return self.state.picker.cursor

    def picker_set_filter(self, query: str) -> list[PickerItem]:
        self.state.picker.filter_query = str(query)
        self.state.picker.cursor = 0
        visible = self._clamp_picker_cursor()
        self.state.status_message = f"Picker filter '{self.state.picker.filter_query}': {len(visible)} match(es)."
        return visible

    def picker_toggle(self) -> bool:
        visible = self._clamp_picker_cursor()
        if not visible:
            return False
        item = visible[self.state.picker.cursor]
        if not item.available:
            self.state.status_message = f"Item #{item.index} is unavailable."
            return False
        item.selected = not item.selected
        self.state.status_message = f"Item #{item.index} {'selected' if item.selected else 'deselected'}."
        return item.selected

    def picker_select_all(self) -> int:
        visible = self._clamp_picker_cursor()
        count = 0
        for item in visible:
            if item.available:
                item.selected = True
                count += 1
        self.state.status_message = f"Selected {count} visible item(s)."
        return count

    def picker_select_none(self) -> None:
        for item in self.visible_picker_items():
            item.selected = False
        self.state.status_message = "Cleared visible selection."

    def picker_invert(self) -> int:
        visible = self._clamp_picker_cursor()
        selected_count = 0
        for item in visible:
            if item.available:
                item.selected = not item.selected
                if item.selected:
                    selected_count += 1
        self.state.status_message = f"Inverted selection ({selected_count} visible selected)."
        return selected_count

    def picker_select_after_current(self) -> int:
        visible = self._clamp_picker_cursor()
        if not visible:
            return 0
        anchor = self.state.picker.current_index
        if anchor is None:
            anchor = visible[self.state.picker.cursor].index
        count = 0
        for item in visible:
            if item.available and item.index >= anchor:
                item.selected = True
                count += 1
            else:
                item.selected = False
        self.state.status_message = f"Selected {count} item(s) from #{anchor} onward."
        return count

    def picker_selection_spec(self) -> str:
        chosen = [item.index for item in self.state.picker.items if item.selected and item.available]
        return compress_index_selection(chosen)

    def picker_apply_to_quick_save(self) -> str:
        spec = self.picker_selection_spec()
        self.state.save_form.items = spec
        if self.state.picker.source_url and not self.state.save_form.raw_input.strip():
            self.state.save_form.raw_input = self.state.picker.source_url
        self.state.active_tab = "save"
        self.state.status_message = f"Applied selection --items {spec or '(none)'} to Quick Save."
        return spec

    # --- Live Queue tab ---

    def queue_move(self, delta: int) -> int:
        if not self.state.queue:
            self.state.queue_cursor = 0
            return 0
        self.state.queue_cursor = max(0, min(self.state.queue_cursor + delta, len(self.state.queue) - 1))
        return self.state.queue_cursor

    def selected_queue_item(self) -> QueueItem | None:
        if not self.state.queue:
            return None
        self.state.queue_cursor = max(0, min(self.state.queue_cursor, len(self.state.queue) - 1))
        return self.state.queue[self.state.queue_cursor]

    def queue_cancel(self) -> TuiAction | None:
        item = self.selected_queue_item()
        if item is None or item.status not in {"active", "paused"}:
            self.state.status_message = "No active or paused task selected to cancel."
            return None
        item.status = "cancelled"
        item.speed_bps = 0.0
        item.eta_seconds = None
        if self._on_queue_cancel is not None:
            self._on_queue_cancel(item)
        self.state.status_message = f"Cancelled task {item.task_id}."
        return TuiAction(kind="queue_cancel", payload={"task_id": item.task_id})

    def queue_retry(self) -> TuiAction | None:
        item = self.selected_queue_item()
        if item is None or item.status not in {"failed", "cancelled"}:
            self.state.status_message = "Only failed or cancelled tasks can be retried."
            return None
        item.status = "active"
        item.error = None
        if self._on_queue_retry is not None:
            self._on_queue_retry(item)
        self.state.status_message = f"Retrying task {item.task_id}."
        return TuiAction(kind="queue_retry", payload={"task_id": item.task_id})

    def queue_toggle_pause(self) -> TuiAction | None:
        item = self.selected_queue_item()
        if item is None or item.status not in {"active", "paused"}:
            return None
        item.status = "paused" if item.status == "active" else "active"
        if item.status == "paused":
            item.speed_bps = 0.0
            item.eta_seconds = None
        self.state.status_message = f"Task {item.task_id} -> {item.status}."
        return TuiAction(kind="queue_pause_toggle", payload={"task_id": item.task_id, "status": item.status})

    # --- Library & Search tab ---

    def library_search(
        self,
        query: str,
        *,
        site: str | None = None,
        folder: str | None = None,
    ) -> list[LibraryRecord]:
        self.state.library_query = str(query)
        if site is not None:
            self.state.library_site_filter = str(site)
        if folder is not None:
            self.state.library_folder_filter = str(folder)
        self.state.library_cursor = 0
        if self._on_library_search is not None:
            self.state.library_records = list(
                self._on_library_search(
                    self.state.library_query,
                    self.state.library_site_filter,
                    self.state.library_folder_filter,
                )
            )
        results = self.visible_library_records()
        self.state.status_message = f"Library search: {len(results)} result(s)."
        return results

    def visible_library_records(self) -> list[LibraryRecord]:
        q = self.state.library_query.strip().lower()
        site = self.state.library_site_filter.strip().lower()
        folder = self.state.library_folder_filter.strip().lower()
        out: list[LibraryRecord] = []
        for rec in self.state.library_records:
            if site and rec.site.lower() != site:
                continue
            if folder and rec.folder.lower() != folder:
                continue
            if q:
                haystack = f"{rec.title} {rec.site} {rec.author} {rec.url} {rec.folder} {rec.notes}".lower()
                if not all(term in haystack for term in q.split()):
                    continue
            out.append(rec)
        return out

    def library_move(self, delta: int) -> int:
        visible = self.visible_library_records()
        if not visible:
            self.state.library_cursor = 0
            return 0
        self.state.library_cursor = max(0, min(self.state.library_cursor + delta, len(visible) - 1))
        return self.state.library_cursor

    def selected_library_record(self) -> LibraryRecord | None:
        visible = self.visible_library_records()
        if not visible:
            return None
        self.state.library_cursor = max(0, min(self.state.library_cursor, len(visible) - 1))
        return visible[self.state.library_cursor]

    def library_toggle_detail(self) -> bool:
        self.state.library_show_detail = not self.state.library_show_detail
        return self.state.library_show_detail

    # --- Help tab ---

    def help_search(self, query: str) -> list[HelpTopic]:
        self.state.help_query = str(query)
        self.state.help_cursor = 0
        matches = search_help_topics(self.state.help_query)
        self.state.status_message = f"Help search '{self.state.help_query}': {len(matches)} topic(s)."
        return matches

    def help_move(self, delta: int) -> int:
        matches = search_help_topics(self.state.help_query)
        if not matches:
            self.state.help_cursor = 0
            return 0
        self.state.help_cursor = max(0, min(self.state.help_cursor + delta, len(matches) - 1))
        return self.state.help_cursor

    # --- Unified Key Dispatcher ---

    def handle_key(self, key: str) -> TuiAction | None:
        """Handle a single normalized key press deterministically."""
        if key == "q":
            self.state.should_quit = True
            return TuiAction(kind="quit")
        if key in {"1", "2", "3", "4", "5"}:
            self.select_tab(TUI_TABS[int(key) - 1])
            return TuiAction(kind="tab", payload={"tab": self.state.active_tab})
        if key == "\t":
            return TuiAction(kind="tab", payload={"tab": self.next_tab()})
        if key == "shift+tab":
            return TuiAction(kind="tab", payload={"tab": self.prev_tab()})

        tab = self.state.active_tab
        if tab == "save":
            if key == "m":
                return TuiAction(kind="mode", payload={"mode": self.cycle_mode()})
            if key == "d":
                return TuiAction(kind="destination", payload={"destination": self.cycle_destination()})
            if key == "v":
                return TuiAction(kind="quality", payload={"quality": self.cycle_quality()})
            if key == "c":
                return TuiAction(kind="codec", payload={"codec": self.cycle_codec()})
            if key == "h":
                return TuiAction(kind="toggle", payload={"field": "allow_hdr", "value": self.toggle_option("allow_hdr")})
            if key == "g":
                return TuiAction(kind="toggle", payload={"field": "gif", "value": self.toggle_option("gif")})
            if key == "b":
                return TuiAction(kind="toggle", payload={"field": "danmaku", "value": self.toggle_option("danmaku")})
            if key == "s":
                return TuiAction(kind="toggle", payload={"field": "save_subs", "value": self.toggle_option("save_subs")})
            if key == "o":
                return TuiAction(kind="toggle", payload={"field": "save_cover", "value": self.toggle_option("save_cover")})
            if key == "f":
                return TuiAction(kind="subfolder", payload={"subfolder": self.cycle_subfolder()})
            if key == "k":
                links = self.trigger_clipboard_qr()
                return TuiAction(kind="qr_scan", payload={"links": links})
            if key in {"\r", "\n", "enter"}:
                try:
                    return self.submit_quick_save()
                except ValueError as exc:
                    self.state.last_error = str(exc)
                    return None
        elif tab == "picker":
            if key in {"j", "down"}:
                self.picker_move(1)
            elif key in {"k", "up"}:
                self.picker_move(-1)
            elif key == " ":
                self.picker_toggle()
            elif key == "a":
                self.picker_select_all()
            elif key == "n":
                self.picker_select_none()
            elif key == "i":
                self.picker_invert()
            elif key == "c":
                self.picker_select_after_current()
            elif key in {"\r", "\n", "enter"}:
                spec = self.picker_apply_to_quick_save()
                return TuiAction(kind="picker_apply", payload={"items": spec})
        elif tab == "queue":
            if key in {"j", "down"}:
                self.queue_move(1)
            elif key in {"k", "up"}:
                self.queue_move(-1)
            elif key == "x":
                return self.queue_cancel()
            elif key == "r":
                return self.queue_retry()
            elif key == "p":
                return self.queue_toggle_pause()
        elif tab == "library":
            if key in {"j", "down"}:
                self.library_move(1)
            elif key in {"k", "up"}:
                self.library_move(-1)
            elif key in {"\r", "\n", "enter"}:
                return TuiAction(kind="library_detail", payload={"open": self.library_toggle_detail()})
        elif tab == "help":
            if key in {"j", "down"}:
                self.help_move(1)
            elif key in {"k", "up"}:
                self.help_move(-1)
        return None


def _fmt_speed(bps: float) -> str:
    if bps <= 0:
        return "--"
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.1f} KB/s"
    return f"{bps:.0f} B/s"


def _fmt_eta(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(round(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _progress_bar(percent: float, width: int = 16) -> str:
    clamped = max(0.0, min(100.0, float(percent)))
    filled = int(round((clamped / 100.0) * width))
    return "[" + ("█" * filled) + ("░" * (width - filled)) + f"] {clamped:5.1f}%"


def _truncate(text: str, max_len: int) -> str:
    if max_len <= 0:
        return ""
    if len(text) <= max_len:
        return text
    if max_len == 1:
        return "…"
    return text[: max_len - 1] + "…"


def render_ansi_screen(
    state: TuiState,
    *,
    width: int = 96,
    height: int = 24,
    color: bool = True,
) -> str:
    """Render a crisp dark-mode terminal frame for the current TuiState (pure stdlib)."""
    w = max(60, int(width))
    inner = w - 4

    def style(code: str, text: str) -> str:
        return f"{code}{text}{_RESET}" if color else text

    tab_labels = {
        "save": "1 Quick Save",
        "picker": "2 Picker",
        "queue": "3 Queue",
        "library": "4 Library",
        "help": "5 Help",
    }
    tabs_rendered = []
    for tab in TUI_TABS:
        label = f" {tab_labels[tab]} "
        if tab == state.active_tab:
            tabs_rendered.append(style(f"{_BG_ACTIVE}{_FG_WHITE}{_BOLD}", label))
        else:
            tabs_rendered.append(style(f"{_BG_HEADER}{_FG_MUTED}", label))

    lines: list[str] = []
    border = "─" * (w - 2)
    lines.append(style(f"{_BG_DARK}{_FG_CYAN}{_BOLD}", f"┌{border}┐"))
    header = _truncate(" LinkGet · Dark Terminal TUI", inner)
    lines.append(style(f"{_BG_HEADER}{_FG_CYAN}{_BOLD}", f"│ {header:<{inner}} │"))
    tab_bar = " ".join(tabs_rendered)
    lines.append(f"│ {tab_bar}")
    lines.append(style(f"{_BG_DARK}{_FG_MUTED}", f"├{border}┤"))

    body: list[str] = []
    if state.active_tab == "save":
        form = state.save_form
        targets = extract_input_targets(form.raw_input)
        preview = redact_display_url(targets[0]) if targets else "(paste URL, share text, magnet, or pan link)"
        if len(targets) > 1:
            preview = f"{preview} (+{len(targets) - 1} more)"
        body.append(style(f"{_FG_CYAN}{_BOLD}", "Quick Save & Paste"))
        body.append(f"  Input       : {_truncate(preview, inner - 16)}")
        body.append(f"  Mode [m]    : {form.mode:<10}  Dest [d] : {form.destination} {form.folder_path}".rstrip())
        body.append(
            f"  Quality [v] : {form.quality:<10}  Codec [c]: {form.codec:<8}  HDR [h]: {'on' if form.allow_hdr else 'off'}"
        )
        toggles = (
            f"Cover[o]={'on' if form.save_cover else 'off'}  "
            f"Subs[s]={'on' if form.save_subs else 'off'}  "
            f"GIF[g]={'on' if form.gif else 'off'}  "
            f"Danmaku[b]={'on' if form.danmaku else 'off'}  "
            f"Subfolder[f]={form.subfolder}"
        )
        body.append(f"  Options     : {_truncate(toggles, inner - 16)}")
        if form.items:
            body.append(f"  Items       : {form.items}")
        body.append(style(_FG_MUTED, "  Actions     : [Enter] Save  [k] Scan Clipboard QR  [p] Paste URL"))
    elif state.active_tab == "picker":
        pk = state.picker
        title = pk.collection_title or "Collection / Gallery Picker"
        body.append(style(f"{_FG_CYAN}{_BOLD}", f"{title}  (filter: '{pk.filter_query}')"))
        visible = TuiController(state).visible_picker_items()
        if not visible:
            body.append(style(_FG_MUTED, "  No matching items. Press / to change filter."))
        else:
            for idx, item in enumerate(visible[: max(5, height - 10)]):
                pointer = ">" if idx == pk.cursor else " "
                mark = "[x]" if item.selected else "[ ]"
                if not item.available:
                    mark = "[-]"
                row = f" {pointer} {mark} #{item.index:>3}  {_truncate(item.title, inner - 18)}"
                if idx == pk.cursor:
                    body.append(style(f"{_BG_ACTIVE}{_FG_WHITE}", row))
                elif not item.available:
                    body.append(style(_FG_MUTED, row))
                else:
                    body.append(style(_FG_TEXT, row))
        spec = TuiController(state).picker_selection_spec() or "(none)"
        body.append(style(_FG_GREEN, f"  Selected: --items {spec}"))
        body.append(style(_FG_MUTED, "  Keys: [Space] Toggle  [a] All  [n] None  [i] Invert  [c] After-Current  [/] Filter  [Enter] Apply"))
    elif state.active_tab == "queue":
        body.append(style(f"{_FG_CYAN}{_BOLD}", f"Live Queue ({len(state.queue)} task(s))"))
        if not state.queue:
            body.append(style(_FG_MUTED, "  Queue is empty. Submit a link from Tab 1 (Quick Save)."))
        else:
            for idx, item in enumerate(state.queue[: max(5, height - 10)]):
                pointer = ">" if idx == state.queue_cursor else " "
                bar = _progress_bar(item.progress_percent, width=14)
                status_color = {
                    "active": _FG_CYAN,
                    "completed": _FG_GREEN,
                    "paused": _FG_AMBER,
                    "failed": _FG_RED,
                    "cancelled": _FG_MUTED,
                }.get(item.status, _FG_TEXT)
                row = (
                    f" {pointer} [{item.status:<9}] {bar}  "
                    f"{_fmt_speed(item.speed_bps):>9}  ETA {_fmt_eta(item.eta_seconds)}  "
                    f"{_truncate(item.label, max(12, inner - 56))}"
                )
                body.append(style(f"{_BG_ACTIVE}{_FG_WHITE}" if idx == state.queue_cursor else status_color, row))
                if item.error:
                    body.append(style(_FG_RED, f"     ! {_truncate(item.error, inner - 8)}"))
        body.append(style(_FG_MUTED, "  Keys: [j/k] Select  [p] Pause/Resume  [x] Cancel  [r] Retry"))
    elif state.active_tab == "library":
        ctrl = TuiController(state)
        visible = ctrl.visible_library_records()
        filter_info = f"query='{state.library_query}'"
        if state.library_site_filter:
            filter_info += f" site={state.library_site_filter}"
        if state.library_folder_filter:
            filter_info += f" folder={state.library_folder_filter}"
        body.append(style(f"{_FG_CYAN}{_BOLD}", f"Library & Search ({len(visible)} match(es))  [{filter_info}]"))
        if not visible:
            body.append(style(_FG_MUTED, "  No matching library entries."))
        else:
            for idx, rec in enumerate(visible[: max(4, height - 12)]):
                pointer = ">" if idx == state.library_cursor else " "
                row = f" {pointer} [{rec.site:<10}] {_truncate(rec.title, inner - 32)}  ({rec.status})"
                body.append(style(f"{_BG_ACTIVE}{_FG_WHITE}" if idx == state.library_cursor else _FG_TEXT, row))
            if state.library_show_detail:
                sel = ctrl.selected_library_record()
                if sel is not None:
                    body.append(style(_FG_AMBER, f"  Detail: {sel.title} | Author: {sel.author or '-'} | Folder: {sel.folder or '-'}"))
                    body.append(style(_FG_MUTED, f"  URL   : {_truncate(redact_display_url(sel.url), inner - 10)}"))
                    if sel.saved_path:
                        body.append(style(_FG_MUTED, f"  Path  : {_truncate(sel.saved_path, inner - 10)}"))
        body.append(style(_FG_MUTED, "  Keys: [j/k] Select  [Enter] Toggle Detail  [/] Search"))
    else:  # help
        matches = search_help_topics(state.help_query)
        body.append(style(f"{_FG_CYAN}{_BOLD}", f"Searchable Built-in Help ({len(matches)} topic(s))  query='{state.help_query}'"))
        if not matches:
            body.append(style(_FG_MUTED, "  No matching help topics. Try: proxy, login, bilibili, channels, pan, photos, mcp."))
        else:
            cursor = max(0, min(state.help_cursor, len(matches) - 1))
            for idx, topic in enumerate(matches[:6]):
                pointer = ">" if idx == cursor else " "
                row = f" {pointer} [{topic.topic_id:<15}] {_truncate(topic.title, inner - 24)}"
                body.append(style(f"{_BG_ACTIVE}{_FG_WHITE}" if idx == cursor else _FG_TEXT, row))
            selected = matches[cursor]
            body.append(style(_FG_GREEN, f"  Summary: {_truncate(selected.summary, inner - 11)}"))
            if selected.commands:
                body.append(style(_FG_AMBER, f"  Example: {_truncate(selected.commands[0], inner - 11)}"))
        body.append(style(_FG_MUTED, "  Keys: [j/k] Select  [/] Search Help  [q] Quit"))

    for line in body:
        lines.append(f"│ {line}")

    lines.append(style(f"{_BG_DARK}{_FG_MUTED}", f"├{border}┤"))
    footer_msg = state.last_error or state.status_message
    footer_style = f"{_BG_HEADER}{_FG_RED}{_BOLD}" if state.last_error else f"{_BG_HEADER}{_FG_TEXT}"
    lines.append(style(footer_style, f"│ {_truncate(footer_msg, inner):<{inner}} │"))
    lines.append(style(f"{_BG_DARK}{_FG_CYAN}{_BOLD}", f"└{border}┘"))
    return "\n".join(lines)


def create_textual_app(controller: TuiController | None = None):
    """Build a Textual dark-mode App wrapper bound to TuiController when `textual` is installed."""
    if not HAS_TEXTUAL:
        raise RuntimeError("Optional dependency 'textual' is not installed; use the stdlib dark ANSI TUI.")

    from textual.app import App, ComposeResult  # type: ignore[import-not-found]
    from textual.widgets import Footer, Header, Static  # type: ignore[import-not-found]

    ctrl = controller or TuiController()

    class TextualLinkGetApp(App):
        TITLE = "LinkGet"
        SUB_TITLE = "Dark Interactive Terminal TUI"
        CSS = """
        Screen {
            background: #12161f;
            color: #e6edf3;
        }
        #canvas {
            padding: 1 2;
        }
        """
        BINDINGS = [
            ("1", "switch_tab('save')", "Quick Save"),
            ("2", "switch_tab('picker')", "Picker"),
            ("3", "switch_tab('queue')", "Queue"),
            ("4", "switch_tab('library')", "Library"),
            ("5", "switch_tab('help')", "Help"),
            ("q", "quit", "Quit"),
        ]

        def __init__(self):
            super().__init__()
            self.controller = ctrl

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static(render_ansi_screen(self.controller.state, color=False), id="canvas")
            yield Footer()

        def action_switch_tab(self, tab: str) -> None:
            self.controller.select_tab(tab)
            self.query_one("#canvas", Static).update(
                render_ansi_screen(self.controller.state, color=False)
            )

    return TextualLinkGetApp()


def run_tui(
    controller: TuiController | None = None,
    *,
    non_interactive: bool = False,
    prefer_textual: bool = True,
    env: Mapping[str, str] | None = None,
    stdin: object | None = None,
    stdout: object | None = None,
    key_reader: Callable[[], str] | None = None,
) -> TuiState:
    """Launch the dark interactive TUI after enforcing non-interactive / TTY guardrails."""
    ensure_interactive_tty(
        non_interactive=non_interactive,
        env=env,
        stdin=stdin,
        stdout=stdout,
    )
    ctrl = controller or TuiController()

    if prefer_textual and HAS_TEXTUAL and key_reader is None:
        app = create_textual_app(ctrl)
        app.run()
        return ctrl.state

    out_stream = sys.stdout if stdout is None else stdout
    in_stream = sys.stdin if stdin is None else stdin

    def _default_key_reader() -> str:
        ch = in_stream.read(1)  # type: ignore[attr-defined]
        if not ch:
            return "q"
        if ch == "\x1b":
            nxt = in_stream.read(1)  # type: ignore[attr-defined]
            if nxt == "[":
                code = in_stream.read(1)  # type: ignore[attr-defined]
                return {"A": "up", "B": "down", "Z": "shift+tab"}.get(code, "")
        return ch

    reader = key_reader or _default_key_reader

    # Pure-stdlib interactive ANSI loop (uses termios cbreak when attached to a real TTY).
    old_tty_attrs = None
    fd = None
    if key_reader is None:
        try:
            import termios
            import tty

            fd = in_stream.fileno()  # type: ignore[attr-defined]
            old_tty_attrs = termios.tcgetattr(fd)
            tty.setcbreak(fd)
        except Exception:
            old_tty_attrs = None
            fd = None

    try:
        while not ctrl.state.should_quit:
            frame = "\x1b[2J\x1b[H" + render_ansi_screen(ctrl.state, color=True) + "\n"
            out_stream.write(frame)  # type: ignore[attr-defined]
            out_stream.flush()  # type: ignore[attr-defined]
            key = reader()
            if not key:
                break
            ctrl.handle_key(key)
    finally:
        if old_tty_attrs is not None and fd is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, old_tty_attrs)
            except Exception:
                pass
    return ctrl.state
