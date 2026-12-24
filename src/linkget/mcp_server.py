"""Thin stdlib JSON-RPC 2.0 stdio MCP server exposing core linkget capabilities."""
import contextlib
import io
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import accounts, agent_output, engines, links, media_limits, naming, onboarding_guide, quality as quality_mod, read_store, read_tasks, runtime, video_sites
    from .version import VERSION
else:
    import accounts, agent_output, engines, links, media_limits, naming, onboarding_guide, quality as quality_mod, read_store, read_tasks, runtime, video_sites
    from version import VERSION

DEFAULT_PROTOCOL = '2024-11-05'
SUPPORTED_PROTOCOLS = {'2024-11-05', '2025-03-26', '2025-06-18'}
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
BROWSERS = {'auto', 'none', 'chrome', 'firefox', 'safari', 'edge', 'brave'}
AUDIO_FORMATS = {'mp3', 'm4a', 'flac', 'wav', 'opus'}
CODEC_OPTIONS = set(quality_mod.VALID_CODEC_PREFERENCES)
SUBFOLDER_OPTIONS = set(naming.SUBFOLDER_MODES)
READ_RESERVED = {
    'status', 'wait', 'show', 'logs', 'cancel', 'batch',
    'translate', 'summarize', 'recover', 'retry', 'config', 'doctor', 'help', '_worker',
}
TASK_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')

TOOLS = [
    {
        'name': 'inspect_url',
        'description': 'Side-effect-free URL or local media file inspection: routing, audio/read support, required tools, session state, destination preview, and optional remote metadata.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url_or_path': {'type': 'string', 'description': 'Supported media/article URL or existing local media file path'},
                'save_as': {'type': 'string', 'enum': list(engines.SAVE_TYPES), 'description': 'Choose the output type. Video mode in MCP accepts sites LinkGet or yt-dlp knows.'},
                'audio': {'type': 'boolean', 'default': False, 'description': 'Check effective audio download mode'},
                'article': {'type': 'boolean', 'default': False, 'description': 'Inspect URL as an offline article archive'},
                'no_network': {'type': 'boolean', 'default': False, 'description': 'Skip short-link expansion and remote metadata probe'},
                'browser': {'type': 'string', 'enum': ['auto', 'none', 'chrome', 'firefox', 'safari', 'edge', 'brave'], 'default': 'auto'},
            },
            'required': ['url_or_path'],
        },
    },
    {
        'name': 'download_media',
        'description': 'Download media, audio, or an offline article archive to an explicit destination folder with optional clipping and safety caps.',
        'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': 'Single supported post, article, video, or music URL'},
                'save_as': {'type': 'string', 'enum': list(engines.SAVE_TYPES), 'description': 'Choose the output type. Video mode in MCP accepts sites LinkGet or yt-dlp knows.'},
                'folder': {'type': 'string', 'description': 'Explicit destination directory path (required in MCP mode)'},
                'audio': {'type': 'boolean', 'default': False, 'description': 'Extract/download audio only'},
                'audio_format': {'type': 'string', 'enum': ['mp3', 'm4a', 'flac', 'wav', 'opus'], 'description': 'Optional audio output format (implies audio)'},
                'article': {'type': 'boolean', 'default': False, 'description': 'Treat an X post URL as an offline article archive'},
                'no_assets': {'type': 'boolean', 'default': False, 'description': 'Article downloads only: skip downloading embedded images and videos'},
                'clip': {'type': 'string', 'description': 'Optional time range START-END (e.g. 0:30-2:00)'},
                'clip_accurate': {'type': 'boolean', 'default': False, 'description': 'Use frame-accurate re-encoding when clipping with clip'},
                'max_duration': {'type': 'string', 'description': 'Maximum duration cap (e.g. 10m, 90s)'},
                'max_size': {'type': 'string', 'description': 'Maximum size cap (e.g. 100MB, 1.5GB)'},
                'quality': {'type': 'string', 'description': 'Target quality preset or format ID (e.g. best, 4k, 1080p, 720p, audio)'},
                'codec': {'type': 'string', 'enum': ['compat', 'size', 'quality', 'h264', 'h265', 'av1', 'vp9'], 'description': 'Codec selection strategy or explicit video codec'},
                'allow_hdr': {'type': 'boolean', 'default': True, 'description': 'Allow HDR/Dolby Vision streams (false excludes HDR)'},
                'save_cover': {'type': 'boolean', 'default': False, 'description': 'Save cover artwork alongside downloaded video'},
                'embed_cover': {'type': 'boolean', 'default': False, 'description': 'Embed cover artwork into downloaded video'},
                'save_subs': {'type': 'boolean', 'default': False, 'description': 'Save selected subtitle .srt files alongside downloaded video'},
                'embed_subs': {'type': 'boolean', 'default': False, 'description': 'Embed selected subtitle tracks into downloaded video'},
                'gif': {'type': 'boolean', 'default': False, 'description': 'Convert downloaded video to animated GIF'},
                'items': {'type': 'string', 'description': '1-based gallery item selection (e.g. 1,3-5)'},
                'subfolder': {'type': 'string', 'enum': list(naming.SUBFOLDER_MODES), 'description': 'Organize folder saves by none, site, or site-author'},
                'filename_template': {'type': 'string', 'description': 'Filename template or preset (default, title_quality, author_title, date_title)'},
                'connections': {'type': 'integer', 'minimum': 1, 'maximum': 32, 'description': 'Concurrent HTTP range connections (1 to 32)'},
                'fragment_threads': {'type': 'integer', 'minimum': 1, 'maximum': 32, 'description': 'Concurrent HLS/DASH fragment threads (1 to 32)'},
                'browser': {'type': 'string', 'enum': ['auto', 'none', 'chrome', 'firefox', 'safari', 'edge', 'brave'], 'default': 'auto'},
            },
            'required': ['url', 'folder'],
        },
    },
    {
        'name': 'sniff_media',
        'description': 'Sniff direct video, audio, HLS, and DASH media stream URLs from a public web page (static HTML/manifest + optional headless CDP inspection).',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': 'Public HTTP/HTTPS web page URL to sniff for media streams'},
                'allow_dynamic': {'type': 'boolean', 'default': True, 'description': 'Allow headless browser CDP fallback when static HTML has no streams'},
            },
            'required': ['url'],
        },
    },
    {
        'name': 'list_collection',
        'description': 'List and filter entries from a playlist, channel, Bilibili space/favlist/season/multi-P, or Douyin collection without downloading.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': 'Collection, playlist, space, or multi-part HTTP/HTTPS URL'},
                'select': {'type': 'string', 'description': 'Optional 1-based item range (e.g. 1,3-5)'},
                'after_current': {'type': 'boolean', 'default': False, 'description': 'Select entries from current episode onward'},
                'filter': {'type': 'string', 'description': 'Optional case-insensitive title keyword filter'},
            },
            'required': ['url'],
        },
    },
    {
        'name': 'fetch_comments',
        'description': 'Fetch and optionally export Bilibili or YouTube video comments (HTML, XLSX, CSV, Markdown).',
        'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': 'Bilibili or YouTube HTTP/HTTPS video URL'},
                'sort': {'type': 'string', 'enum': ['hot', 'time'], 'default': 'hot', 'description': 'Sort order for comments'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 1000, 'default': 100, 'description': 'Maximum top-level comments to fetch'},
                'replies': {'type': 'boolean', 'default': True, 'description': 'Include comment replies'},
                'format': {'type': 'string', 'description': 'Optional comma-separated export formats (html,xlsx,csv,md)'},
                'folder': {'type': 'string', 'description': 'Optional output folder for exported files'},
            },
            'required': ['url'],
        },
    },
    {
        'name': 'scan_qr',
        'description': 'Decode QR codes from a local image file or the macOS clipboard using Apple Vision and classify detected links.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'image_path': {'type': 'string', 'description': 'Local image file path containing a QR code (mutually exclusive with clipboard)'},
                'clipboard': {'type': 'boolean', 'default': False, 'description': 'Scan QR code directly from the macOS clipboard'},
            },
        },
    },
    {
        'name': 'search_library',
        'description': 'Full-text FTS5 search across the local SQLite media library.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': 'Full-text search query'},
                'site': {'type': 'string', 'description': 'Optional site filter'},
                'folder_name': {'type': 'string', 'description': 'Optional custom library folder filter'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500, 'default': 50},
            },
            'required': ['query'],
        },
    },
    {
        'name': 'get_history',
        'description': 'List recent parsed and downloaded media items from the local SQLite library.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'site': {'type': 'string', 'description': 'Optional site filter'},
                'folder_name': {'type': 'string', 'description': 'Optional custom library folder filter'},
                'status': {'type': 'string', 'description': 'Optional status filter (e.g. completed, parsed)'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500, 'default': 50},
            },
        },
    },
    {
        'name': 'record_live',
        'description': 'Record a live stream to a fragmented crash-safe MP4 file in an explicit destination folder.',
        'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': 'Live stream HTTP/HTTPS URL'},
                'folder': {'type': 'string', 'description': 'Explicit destination directory path'},
                'max_duration': {'type': 'string', 'description': 'Optional maximum recording duration (e.g. 30m, 1h)'},
            },
            'required': ['url', 'folder'],
        },
    },
    {
        'name': 'pan_providers',
        'description': 'List all supported cloud drive, BitTorrent/Magnet, Telegram, and direct transfer providers with auth capabilities.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {},
        },
    },
    {
        'name': 'pan_detect',
        'description': 'Detect cloud drive (Baidu/Quark/123Pan/Mega/PikPak), BitTorrent/Magnet/Thunder, or Telegram links and passcodes from text.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'text': {'type': 'string', 'description': 'URL, magnet URI, thunder URI, or share text to classify'},
                'all_links': {'type': 'boolean', 'default': False, 'description': 'Return all detected links instead of only the first match'},
            },
            'required': ['text'],
        },
    },
    {
        'name': 'pan_parse_share',
        'description': 'Parse a cloud share URL, .torrent file, magnet URI, thunder URI, or read-only Telegram link via pan-engine.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'target': {'type': 'string', 'description': 'Share URL, magnet URI, thunder URI, Telegram URL, or local .torrent file path'},
                'passcode': {'type': 'string', 'description': 'Optional share extraction passcode'},
                'fetch_remote': {'type': 'boolean', 'default': False, 'description': 'Fetch live remote share metadata when supported'},
            },
            'required': ['target'],
        },
    },
    {
        'name': 'batch_download',
        'description': 'Download multiple posts, videos, audio tracks, or offline article archives concurrently into an explicit destination folder.',
        'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'urls': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'minItems': 1,
                    'maxItems': 50,
                    'description': 'List of supported HTTP/HTTPS post, article, video, or music URLs (1 to 50)',
                },
                'folder': {'type': 'string', 'description': 'Explicit destination directory path (required in MCP mode)'},
                'save_as': {'type': 'string', 'enum': list(engines.SAVE_TYPES), 'description': 'Choose the output type. Video mode in MCP accepts sites LinkGet or yt-dlp knows.'},
                'audio': {'type': 'boolean', 'default': False, 'description': 'Extract/download audio only'},
                'audio_format': {'type': 'string', 'enum': ['mp3', 'm4a', 'flac', 'wav', 'opus'], 'description': 'Optional audio output format (implies audio)'},
                'article': {'type': 'boolean', 'default': False, 'description': 'Treat X post URLs as offline article archives'},
                'no_assets': {'type': 'boolean', 'default': False, 'description': 'Article downloads only: skip downloading embedded images and videos'},
                'jobs': {'type': 'integer', 'minimum': 1, 'maximum': 8, 'description': 'Maximum concurrent downloads (1 to 8)'},
                'browser': {'type': 'string', 'enum': ['auto', 'none', 'chrome', 'firefox', 'safari', 'edge', 'brave'], 'default': 'auto'},
            },
            'required': ['urls', 'folder'],
        },
    },
    {
        'name': 'read_content',
        'description': 'Extract transcripts, subtitles, OCR, video keyframes, or X/web/WeChat/Toutiao articles.',
        'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url_or_path': {'type': 'string', 'description': 'Post/video/article URL or local media file path'},
                'folder': {'type': 'string', 'description': 'Optional new output folder path'},
                'frames': {'type': 'boolean', 'default': False, 'description': 'Extract video keyframes into frames/'},
                'max_frames': {'type': 'integer', 'minimum': 1, 'maximum': 60, 'default': 12},
                'frame_ocr': {'type': 'boolean', 'default': False, 'description': 'Run macOS Vision OCR on extracted keyframes'},
                'no_assets': {'type': 'boolean', 'default': False, 'description': 'Article reads: skip downloading embedded images and videos'},
                'language': {'type': 'string', 'description': 'Whisper language code or auto'},
                'subtitles': {'type': 'string', 'enum': ['auto', 'never', 'only'], 'default': 'auto'},
                'browser': {'type': 'string', 'enum': ['auto', 'none', 'chrome', 'firefox', 'safari', 'edge', 'brave'], 'default': 'auto'},
                'background': {'type': 'boolean', 'default': False, 'description': 'Submit asynchronously and return a task_id instead of running synchronously'},
            },
            'required': ['url_or_path'],
        },
    },
    {
        'name': 'get_task',
        'description': 'Inspect download or background read tasks, optionally loading completed read content.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'task_id': {'type': 'string', 'description': 'Specific download or read task ID; omit to list recent tasks'},
                'kind': {'type': 'string', 'enum': ['all', 'download', 'read'], 'default': 'all'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 20},
                'include_content': {'type': 'boolean', 'default': False, 'description': 'When task_id is a completed read task, include content.json'},
            },
        },
    },
    {
        'name': 'retry_task',
        'description': 'Retry unfinished download items from the latest or specified download task.',
        'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': True},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'task_id': {'type': 'string', 'description': 'Optional download task ID; omit to retry the latest unfinished task'},
                'redownload': {'type': 'boolean', 'default': False, 'description': 'Download unfinished items again instead of reusing complete staged media'},
                'jobs': {'type': 'integer', 'minimum': 1, 'maximum': 8, 'description': 'Maximum concurrent retry downloads (1 to 8)'},
            },
        },
    },
    {
        'name': 'clean_stages',
        'description': 'Preview or remove old completed temporary staging folders while preserving active, incomplete, and user folders.',
        'annotations': {'readOnlyHint': False, 'destructiveHint': True, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'older_than': {'type': 'string', 'default': '7d', 'description': 'Minimum age of completed temporary stages (e.g. 7d, 24h, 0s)'},
                'apply': {'type': 'boolean', 'default': False, 'description': 'Delete eligible completed stages (false runs a read-only dry-run preview)'},
            },
        },
    },
    {
        'name': 'doctor',
        'description': 'Inspect installed local tools, browser controller selection, and optional destination writability.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'folder': {'type': 'string', 'description': 'Optional folder path to test writability'},
                'probe_browser': {'type': 'string', 'enum': ['neo', 'chrome']},
                'check_session': {'type': 'string', 'description': 'Optional saved site session to check without browser export'},
            },
        },
    },
    {
        'name': 'get_setup_guide',
        'description': 'Return zero-jargon bilingual (zh/en) step-by-step setup guides and environment readiness for weixin, bilibili, telegram, gdrive, pan, or menubar.',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'topic': {
                    'type': 'string',
                    'enum': list(onboarding_guide.SETUP_TOPICS),
                    'description': 'Optional setup topic (omit to list all guides)',
                },
                'lang': {
                    'type': 'string',
                    'enum': list(onboarding_guide.SUPPORTED_LANGS),
                    'default': 'zh',
                    'description': 'Preferred output language (zh or en)',
                },
            },
        },
    },
    {
        'name': 'diagnose_error',
        'description': 'Translate a raw error message or category into a credential-redacted plain-language diagnosis with actionable recovery steps (zh/en).',
        'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
        'inputSchema': {
            'type': 'object',
            'properties': {
                'error': {'type': 'string', 'description': 'Raw error message or LinkGet error category'},
                'url': {'type': 'string', 'description': 'Optional URL associated with the failure for site-specific guidance'},
                'lang': {
                    'type': 'string',
                    'enum': list(onboarding_guide.SUPPORTED_LANGS),
                    'default': 'zh',
                    'description': 'Preferred output language (zh or en)',
                },
            },
            'required': ['error'],
        },
    },
]


class _RPCError(Exception):
    def __init__(self, code, message, data=None, *, framed=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.framed = framed


def _cli_module():
    if __package__:
        from . import cli
    else:
        import cli
    return cli


def _run_cli_json(argv, *, command=None):
    cli = _cli_module()
    cmd_name = command or (argv[0] if argv else 'cli')
    saved_modes = runtime.snapshot_modes()
    out_buf, err_buf = io.StringIO(), io.StringIO()
    code = 1
    try:
        runtime.set_non_interactive(True)
        runtime.set_json_mode(True)
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = cli.main(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        if not out_buf.getvalue().strip():
            msg = err_buf.getvalue().strip() or f'CLI exited with code {code}.'
            return agent_output.error_payload(cmd_name, ValueError(msg), exit_code=code)
    except Exception as error:
        return agent_output.error_payload(cmd_name, error, exit_code=1)
    finally:
        runtime.restore_modes(saved_modes)

    raw_out = out_buf.getvalue().strip()
    if raw_out:
        for line in reversed(raw_out.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                continue
    msg = err_buf.getvalue().strip() or f'Command finished with exit code {code} and no JSON output.'
    return agent_output.error_payload(cmd_name, RuntimeError(msg), exit_code=code or 1)


def _require_str(args, key):
    val = args.get(key)
    if not isinstance(val, str) or not val.strip() or '\x00' in val:
        raise _RPCError(-32602, f'Argument "{key}" must be a non-empty string.')
    return val.strip()


def _optional_str(args, key):
    if key not in args or args[key] is None:
        return None
    val = args[key]
    if not isinstance(val, str) or not val.strip() or '\x00' in val:
        raise _RPCError(-32602, f'Argument "{key}" must be a non-empty string.')
    return val.strip()


def _require_bool(args, key, default=False):
    if key not in args or args[key] is None:
        return default
    val = args[key]
    if not isinstance(val, bool):
        raise _RPCError(-32602, f'Argument "{key}" must be a boolean.')
    return val


def _optional_enum(args, key, allowed):
    if key not in args or args[key] is None:
        return None
    val = args[key]
    if not isinstance(val, str) or val not in allowed:
        raise _RPCError(-32602, f'Argument "{key}" must be one of: {", ".join(sorted(allowed))}.')
    return val


def _safe_target(target, *, reject_read_reserved=False):
    expanded = Path(target).expanduser()
    if expanded.is_symlink():
        raise _RPCError(-32602, 'Symbolic links are not permitted for url_or_path.')
    if expanded.exists():
        return str(expanded.resolve())
    if target.startswith('-'):
        raise _RPCError(-32602, 'Argument "url_or_path" must be a valid URL or existing local file path.')
    if reject_read_reserved and target.lower() in READ_RESERVED:
        raise _RPCError(-32602, 'Argument "url_or_path" must be a URL or existing local file path, not a read subcommand.')
    return target


def _save_type_args(arguments, url):
    mode = _optional_enum(arguments, 'save_as', engines.SAVE_TYPES)
    if mode == 'video':
        try:
            _, _, domain = engines.route_video(url, no_network=True)
        except ValueError as error:
            raise _RPCError(-32602, str(error)) from error
        if domain is None and not links.is_short_link(url) and not video_sites.is_video_page(url):
            raise _RPCError(-32602, 'This page is not on a video site LinkGet knows. Use the LinkGet CLI to try it anyway.')
    return ['--as', mode] if mode else []


def _call_tool(name, arguments):
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise _RPCError(-32602, 'Tool arguments must be a JSON object.')

    if name == 'inspect_url':
        target = _safe_target(_require_str(arguments, 'url_or_path'))
        argv = ['inspect', target, '--non-interactive', '--json']
        argv.extend(_save_type_args(arguments, target))
        if _require_bool(arguments, 'audio'):
            argv.append('--audio')
        if _require_bool(arguments, 'article'):
            argv.append('--article')
        if _require_bool(arguments, 'no_network'):
            argv.append('--no-network')
        browser = _optional_enum(arguments, 'browser', BROWSERS)
        if browser:
            argv.append(f'--browser={browser}')
        return _run_cli_json(argv, command='inspect')

    if name == 'download_media':
        url = _require_str(arguments, 'url')
        if not url.startswith(('http://', 'https://')):
            raise _RPCError(-32602, 'Argument "url" must start with http:// or https://.')
        folder = _require_str(arguments, 'folder')
        clip = _optional_str(arguments, 'clip')
        if clip:
            try:
                media_limits.parse_clip(clip)
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        max_duration = _optional_str(arguments, 'max_duration')
        if max_duration:
            try:
                media_limits.parse_duration(max_duration)
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        max_size = _optional_str(arguments, 'max_size')
        if max_size:
            try:
                media_limits.parse_size(max_size)
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        req_quality = _optional_str(arguments, 'quality')
        if req_quality:
            try:
                req_quality = quality_mod.QualityPreference(quality=req_quality).quality
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        req_codec = _optional_enum(arguments, 'codec', CODEC_OPTIONS)
        allow_hdr = _require_bool(arguments, 'allow_hdr', default=True)
        clip_accurate = _require_bool(arguments, 'clip_accurate', default=False)
        if clip_accurate and not clip:
            raise _RPCError(-32602, 'Argument "clip_accurate" requires "clip".')
        save_cover = _require_bool(arguments, 'save_cover', default=False)
        embed_cover = _require_bool(arguments, 'embed_cover') if ('embed_cover' in arguments and arguments['embed_cover'] is not None) else None
        save_subs = _require_bool(arguments, 'save_subs') if ('save_subs' in arguments and arguments['save_subs'] is not None) else None
        embed_subs = _require_bool(arguments, 'embed_subs') if ('embed_subs' in arguments and arguments['embed_subs'] is not None) else None
        gif = _require_bool(arguments, 'gif', default=False)
        items = _optional_str(arguments, 'items')
        if items:
            try:
                naming.parse_item_selection(items)
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        subfolder = _optional_enum(arguments, 'subfolder', SUBFOLDER_OPTIONS)
        filename_template = _optional_str(arguments, 'filename_template')
        if filename_template:
            if filename_template.startswith('-') or any(ord(ch) < 32 or ord(ch) == 127 for ch in filename_template):
                raise _RPCError(-32602, 'Argument "filename_template" contains invalid characters.')
            try:
                tpl = naming.FILENAME_TEMPLATES.get(filename_template, filename_template)
                naming.render_filename(tpl, {'title': 'sample', 'author': 'author', 'site': 'site'}, 'mp4')
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        connections = arguments.get('connections')
        if connections is not None and (type(connections) is not int or not 1 <= connections <= 32):
            raise _RPCError(-32602, 'Argument "connections" must be an integer between 1 and 32.')
        fragment_threads = arguments.get('fragment_threads')
        if fragment_threads is not None and (type(fragment_threads) is not int or not 1 <= fragment_threads <= 32):
            raise _RPCError(-32602, 'Argument "fragment_threads" must be an integer between 1 and 32.')
        argv = [url, f'--folder={folder}', '--non-interactive', '--json']
        argv.extend(_save_type_args(arguments, url))
        if _require_bool(arguments, 'audio'):
            argv.append('--audio')
        audio_format = _optional_enum(arguments, 'audio_format', AUDIO_FORMATS)
        if audio_format:
            argv.append(f'--audio-format={audio_format}')
        if _require_bool(arguments, 'article'):
            argv.append('--article')
        if _require_bool(arguments, 'no_assets'):
            argv.append('--no-assets')
        if clip:
            argv.append(f'--clip={clip}')
        if clip_accurate:
            argv.append('--clip-accurate')
        if max_duration:
            argv.append(f'--max-duration={max_duration}')
        if max_size:
            argv.append(f'--max-size={max_size}')
        if req_quality:
            argv.append(f'--quality={req_quality}')
        if req_codec:
            argv.append(f'--codec={req_codec}')
        if not allow_hdr:
            argv.append('--no-hdr')
        if save_cover:
            argv.append('--save-cover')
        if embed_cover is not None:
            argv.append('--embed-cover' if embed_cover else '--no-embed-cover')
        if save_subs is not None:
            argv.append('--save-subs' if save_subs else '--no-save-subs')
        if embed_subs is not None:
            argv.append('--embed-subs' if embed_subs else '--no-embed-subs')
        if gif:
            argv.append('--gif')
        if items:
            argv.append(f'--items={items}')
        if subfolder:
            argv.append(f'--subfolder={subfolder}')
        if filename_template:
            argv.append(f'--filename-template={filename_template}')
        if connections is not None:
            argv.append(f'--connections={connections}')
        if fragment_threads is not None:
            argv.append(f'--fragment-threads={fragment_threads}')
        browser = _optional_enum(arguments, 'browser', BROWSERS)
        if browser:
            argv.append(f'--browser={browser}')
        return _run_cli_json(argv, command='download')

    if name == 'sniff_media':
        url = _require_str(arguments, 'url')
        if not url.startswith(('http://', 'https://')):
            raise _RPCError(-32602, 'Argument "url" must start with http:// or https://.')
        argv = ['sniff', url, '--non-interactive', '--json']
        if not _require_bool(arguments, 'allow_dynamic', default=True):
            argv.append('--no-dynamic')
        return _run_cli_json(argv, command='sniff')

    if name == 'list_collection':
        url = _require_str(arguments, 'url')
        if not url.startswith(('http://', 'https://')):
            raise _RPCError(-32602, 'Argument "url" must start with http:// or https://.')
        argv = ['list', url, '--non-interactive', '--json']
        select_spec = _optional_str(arguments, 'select')
        if select_spec:
            try:
                naming.parse_item_selection(select_spec)
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
            argv.append(f'--select={select_spec}')
        if _require_bool(arguments, 'after_current', default=False):
            argv.append('--after-current')
        keyword = _optional_str(arguments, 'filter')
        if keyword:
            if keyword.startswith('-'):
                raise _RPCError(-32602, 'Argument "filter" must not start with "-".')
            argv.append(f'--filter={keyword}')
        return _run_cli_json(argv, command='list')

    if name == 'fetch_comments':
        url = _require_str(arguments, 'url')
        if not url.startswith(('http://', 'https://')):
            raise _RPCError(-32602, 'Argument "url" must start with http:// or https://.')
        sort = _optional_enum(arguments, 'sort', {'hot', 'time'})
        limit = arguments.get('limit')
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 1000):
            raise _RPCError(-32602, 'Argument "limit" must be an integer between 1 and 1000.')
        replies = _require_bool(arguments, 'replies', default=True)
        fmt = _optional_str(arguments, 'format')
        if fmt:
            for part in fmt.split(','):
                if part.strip().lower() not in {'html', 'xlsx', 'csv', 'md'}:
                    raise _RPCError(-32602, f'Unsupported export format: {part.strip()!r}.')
        folder = _optional_str(arguments, 'folder')
        argv = ['comments', url, '--non-interactive', '--json']
        if sort:
            argv.append(f'--sort={sort}')
        if limit is not None:
            argv.append(f'--limit={limit}')
        if not replies:
            argv.append('--no-replies')
        if fmt:
            argv.append(f'--format={fmt}')
        if folder:
            argv.append(f'--folder={folder}')
        return _run_cli_json(argv, command='comments')

    if name == 'scan_qr':
        image_path = _optional_str(arguments, 'image_path')
        clipboard = _require_bool(arguments, 'clipboard', default=False)
        if bool(image_path) == clipboard:
            raise _RPCError(-32602, 'Provide either "image_path" or "clipboard": true (not both).')
        argv = ['qr', '--non-interactive', '--json']
        if clipboard:
            argv.append('--clipboard')
        else:
            safe_img = _safe_target(image_path)
            argv.append(safe_img)
        return _run_cli_json(argv, command='qr')

    if name == 'search_library':
        query = _require_str(arguments, 'query')
        site = _optional_str(arguments, 'site')
        folder_name = _optional_str(arguments, 'folder_name')
        limit = arguments.get('limit')
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 500):
            raise _RPCError(-32602, 'Argument "limit" must be an integer between 1 and 500.')
        argv = ['search', '--non-interactive', '--json']
        if site:
            if site.startswith('-'):
                raise _RPCError(-32602, 'Argument "site" must not start with "-".')
            argv.append(f'--site={site}')
        if folder_name:
            if folder_name.startswith('-'):
                raise _RPCError(-32602, 'Argument "folder_name" must not start with "-".')
            argv.append(f'--folder-name={folder_name}')
        if limit is not None:
            argv.append(f'--limit={limit}')
        argv.extend(['--', query])
        return _run_cli_json(argv, command='search')

    if name == 'get_history':
        site = _optional_str(arguments, 'site')
        folder_name = _optional_str(arguments, 'folder_name')
        status_filter = _optional_str(arguments, 'status')
        limit = arguments.get('limit')
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 500):
            raise _RPCError(-32602, 'Argument "limit" must be an integer between 1 and 500.')
        argv = ['history', '--non-interactive', '--json']
        if site:
            if site.startswith('-'):
                raise _RPCError(-32602, 'Argument "site" must not start with "-".')
            argv.append(f'--site={site}')
        if folder_name:
            if folder_name.startswith('-'):
                raise _RPCError(-32602, 'Argument "folder_name" must not start with "-".')
            argv.append(f'--folder-name={folder_name}')
        if status_filter:
            if status_filter.startswith('-'):
                raise _RPCError(-32602, 'Argument "status" must not start with "-".')
            argv.append(f'--status={status_filter}')
        if limit is not None:
            argv.append(f'--limit={limit}')
        return _run_cli_json(argv, command='history')

    if name == 'record_live':
        url = _require_str(arguments, 'url')
        if not url.startswith(('http://', 'https://')):
            raise _RPCError(-32602, 'Argument "url" must start with http:// or https://.')
        folder = _require_str(arguments, 'folder')
        max_duration = _optional_str(arguments, 'max_duration')
        if max_duration:
            try:
                media_limits.parse_duration(max_duration)
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        argv = ['record', url, f'--folder={folder}', '--non-interactive', '--json']
        if max_duration:
            argv.append(f'--max-duration={max_duration}')
        return _run_cli_json(argv, command='record')

    if name == 'pan_providers':
        return _run_cli_json(['pan', 'providers', '--non-interactive', '--json'], command='pan providers')

    if name == 'pan_detect':
        text = _require_str(arguments, 'text')
        argv = ['pan', 'detect', '--non-interactive', '--json']
        if _require_bool(arguments, 'all_links', default=False):
            argv.append('--all')
        argv.extend(['--', text])
        return _run_cli_json(argv, command='pan detect')

    if name == 'pan_parse_share':
        target = _safe_target(_require_str(arguments, 'target'))
        passcode = _optional_str(arguments, 'passcode')
        fetch_remote = _require_bool(arguments, 'fetch_remote', default=False)
        argv = ['pan', 'parse', '--non-interactive', '--json']
        if passcode:
            if passcode.startswith('-'):
                raise _RPCError(-32602, 'Argument "passcode" must not start with "-".')
            argv.append(f'--passcode={passcode}')
        if fetch_remote:
            argv.append('--fetch-remote')
        argv.extend(['--', target])
        return _run_cli_json(argv, command='pan parse')

    if name == 'batch_download':
        raw_urls = arguments.get('urls')
        if not isinstance(raw_urls, list) or not 1 <= len(raw_urls) <= 50:
            raise _RPCError(-32602, 'Argument "urls" must be a non-empty array of 1 to 50 URLs.')
        urls = []
        for idx, raw_url in enumerate(raw_urls, 1):
            if not isinstance(raw_url, str) or not raw_url.strip() or '\x00' in raw_url:
                raise _RPCError(-32602, f'Argument "urls[{idx}]" must be a non-empty URL string.')
            cleaned = raw_url.strip()
            if not cleaned.startswith(('http://', 'https://')):
                raise _RPCError(-32602, f'Argument "urls[{idx}]" must start with http:// or https://.')
            urls.append(cleaned)
        folder = _require_str(arguments, 'folder')
        jobs = arguments.get('jobs')
        if jobs is not None and (type(jobs) is not int or not 1 <= jobs <= 8):
            raise _RPCError(-32602, 'Argument "jobs" must be an integer between 1 and 8.')
        save_type_flags = []
        for target_url in urls:
            save_type_flags = _save_type_args(arguments, target_url)
        argv = ['batch', *urls, f'--folder={folder}', '--non-interactive', '--json']
        argv.extend(save_type_flags)
        if _require_bool(arguments, 'audio'):
            argv.append('--audio')
        audio_format = _optional_enum(arguments, 'audio_format', AUDIO_FORMATS)
        if audio_format:
            argv.append(f'--audio-format={audio_format}')
        if _require_bool(arguments, 'article'):
            argv.append('--article')
        if _require_bool(arguments, 'no_assets'):
            argv.append('--no-assets')
        if jobs is not None:
            argv.append(f'--jobs={jobs}')
        browser = _optional_enum(arguments, 'browser', BROWSERS)
        if browser:
            argv.append(f'--browser={browser}')
        return _run_cli_json(argv, command='batch')

    if name == 'read_content':
        target = _safe_target(_require_str(arguments, 'url_or_path'), reject_read_reserved=True)
        argv = ['read', target, '--non-interactive', '--json']
        if not _require_bool(arguments, 'background'):
            argv.append('--foreground')
        folder = _optional_str(arguments, 'folder')
        if folder:
            argv.append(f'--folder={folder}')
        if _require_bool(arguments, 'frames'):
            argv.append('--frames')
        if 'max_frames' in arguments and arguments['max_frames'] is not None:
            if type(arguments['max_frames']) is not int or not 1 <= arguments['max_frames'] <= 60:
                raise _RPCError(-32602, 'max_frames must be an integer between 1 and 60.')
            argv.append(f"--max-frames={arguments['max_frames']}")
        if _require_bool(arguments, 'frame_ocr'):
            argv.append('--frame-ocr')
        if _require_bool(arguments, 'no_assets'):
            argv.append('--no-assets')
        language = _optional_str(arguments, 'language')
        if language:
            if language.startswith('-'):
                raise _RPCError(-32602, 'Argument "language" must not start with "-".')
            argv.append(f'--language={language}')
        subtitles = _optional_enum(arguments, 'subtitles', {'auto', 'never', 'only'})
        if subtitles:
            argv.append(f'--subtitles={subtitles}')
        browser = _optional_enum(arguments, 'browser', BROWSERS)
        if browser:
            argv.append(f'--browser={browser}')
        return _run_cli_json(argv)

    if name == 'get_task':
        argv = ['tasks', '--non-interactive', '--json']
        task_id = _optional_str(arguments, 'task_id')
        if task_id:
            if not TASK_ID_RE.fullmatch(task_id):
                raise _RPCError(-32602, 'Argument "task_id" contains unsupported characters.')
            argv.append(task_id)
        kind = _optional_enum(arguments, 'kind', {'all', 'download', 'read'})
        if kind in {'download', 'read'}:
            argv.append(f'--kind={kind}')
        limit = arguments.get('limit')
        if limit is not None:
            if type(limit) is not int or not 1 <= limit <= 100:
                raise _RPCError(-32602, 'limit must be an integer between 1 and 100.')
            argv.append(f'--limit={limit}')
        include_content = _require_bool(arguments, 'include_content')
        payload = _run_cli_json(argv)
        if include_content and task_id:
            for row in payload.get('tasks', []):
                if row.get('kind') == 'read' and row.get('status') == 'completed' and row.get('outputs'):
                    out_dir = Path(row['outputs'][0])
                    if not out_dir.is_symlink() and out_dir.is_dir():
                        content_file = out_dir / 'content.json'
                        if not content_file.is_symlink() and content_file.is_file():
                            try:
                                row['content'] = read_store.read_json(content_file)
                            except (OSError, ValueError):
                                row['content_error'] = 'Could not read saved content.json.'
        return payload

    if name == 'retry_task':
        task_id = _optional_str(arguments, 'task_id')
        if task_id and not TASK_ID_RE.fullmatch(task_id):
            raise _RPCError(-32602, 'Argument "task_id" contains unsupported characters.')
        jobs = arguments.get('jobs')
        if jobs is not None and (type(jobs) is not int or not 1 <= jobs <= 8):
            raise _RPCError(-32602, 'Argument "jobs" must be an integer between 1 and 8.')
        argv = ['retry']
        if task_id:
            argv.append(task_id)
        if _require_bool(arguments, 'redownload'):
            argv.append('--redownload')
        if jobs is not None:
            argv.append(f'--jobs={jobs}')
        argv.extend(['--non-interactive', '--json'])
        return _run_cli_json(argv, command='retry')

    if name == 'clean_stages':
        older_than = _optional_str(arguments, 'older_than')
        if older_than is not None:
            if older_than.startswith('-'):
                raise _RPCError(-32602, 'Argument "older_than" must not start with "-".')
            try:
                media_limits.parse_age(older_than)
            except ValueError as error:
                raise _RPCError(-32602, str(error)) from error
        apply_clean = _require_bool(arguments, 'apply', default=False)
        argv = [
            'clean',
            f"--older-than={older_than or '7d'}",
            '--apply' if apply_clean else '--dry-run',
            '--non-interactive',
            '--json',
        ]
        return _run_cli_json(argv, command='clean')

    if name == 'doctor':
        argv = ['doctor', '--non-interactive', '--json']
        folder = _optional_str(arguments, 'folder')
        if folder:
            argv.append(f'--folder={folder}')
        probe_browser = _optional_enum(arguments, 'probe_browser', {'neo', 'chrome'})
        if probe_browser:
            argv.append(f'--probe-browser={probe_browser}')
        check_session = _optional_enum(arguments, 'check_session', set(accounts.SITES))
        if check_session:
            argv.append(f'--check-session={check_session}')
        return _run_cli_json(argv)

    if name == 'get_setup_guide':
        topic = _optional_enum(arguments, 'topic', set(onboarding_guide.SETUP_TOPICS))
        lang = _optional_enum(arguments, 'lang', set(onboarding_guide.SUPPORTED_LANGS)) or 'zh'
        if topic:
            guide = onboarding_guide.get_setup_guide(topic)
            return {
                'schema_version': agent_output.SCHEMA_VERSION,
                'ok': True,
                'command': 'get_setup_guide',
                'lang': lang,
                'topic': guide.topic,
                'guide': guide.to_dict(lang=lang),
            }
        guides = onboarding_guide.list_setup_guides(lang=lang)
        return {
            'schema_version': agent_output.SCHEMA_VERSION,
            'ok': True,
            'command': 'get_setup_guide',
            'lang': lang,
            'count': len(guides),
            'guides': guides,
        }

    if name == 'diagnose_error':
        raw_error = _require_str(arguments, 'error')
        url = _optional_str(arguments, 'url')
        lang = _optional_enum(arguments, 'lang', set(onboarding_guide.SUPPORTED_LANGS)) or 'zh'
        diag = onboarding_guide.explain_error_for_human(raw_error, url=url, lang=lang)
        return {
            'schema_version': agent_output.SCHEMA_VERSION,
            'ok': True,
            'command': 'diagnose_error',
            'lang': lang,
            'diagnosis': diag.to_dict(),
        }

    raise _RPCError(-32602, f'Unknown tool: {name}')


def _read_message(stream):
    while True:
        raw_line = stream.readline()
        if not raw_line:
            return None, False
        if not raw_line.strip():
            continue
        stripped = raw_line.lstrip()
        if stripped.startswith((b'{', b'[')) or not re.match(rb'^[A-Za-z0-9-]+\s*:', stripped):
            try:
                return json.loads(raw_line.decode('utf-8')), False
            except (UnicodeDecodeError, ValueError) as error:
                raise _RPCError(-32700, f'Parse error: {error}') from error
        headers = {}
        line = raw_line
        while True:
            text = line.decode('ascii', errors='replace').strip()
            if not text:
                break
            if ':' in text:
                k, v = text.split(':', 1)
                headers[k.strip().lower()] = v.strip()
            line = stream.readline()
            if not line:
                return None, True
        length_str = headers.get('content-length')
        if not length_str or not re.fullmatch(r'\d+', length_str):
            raise _RPCError(-32700, 'Missing or invalid Content-Length header.', framed=True)
        length = int(length_str)
        if length <= 0 or length > MAX_MESSAGE_BYTES:
            raise _RPCError(-32600, 'Message length out of bounds.', framed=True)
        body = stream.read(length)
        if len(body) != length:
            return None, True
        try:
            return json.loads(body.decode('utf-8')), True
        except (UnicodeDecodeError, ValueError) as error:
            raise _RPCError(-32700, f'Parse error: {error}', framed=True) from error


def _write_message(stream, payload, *, framed=False):
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if framed:
        header = f'Content-Length: {len(raw)}\r\n\r\n'.encode('ascii')
        stream.write(header + raw)
    else:
        stream.write(raw + b'\n')
    stream.flush()


def handle_request(message):
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
        raise _RPCError(-32600, 'Invalid JSON-RPC 2.0 request.')
    method = message.get('method')
    if not isinstance(method, str) or not method:
        raise _RPCError(-32600, 'Missing JSON-RPC method.')
    has_id = 'id' in message
    req_id = message.get('id')
    if has_id and req_id is not None and (isinstance(req_id, bool) or not isinstance(req_id, (str, int, float))):
        raise _RPCError(-32600, 'Invalid JSON-RPC id.')
    params = message.get('params')

    if method == 'notifications/initialized' or not has_id:
        return None
    if method == 'initialize':
        client_proto = params.get('protocolVersion') if isinstance(params, dict) else None
        proto = client_proto if client_proto in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'result': {
                'protocolVersion': proto,
                'capabilities': {'tools': {'listChanged': False}},
                'serverInfo': {'name': 'linkget', 'version': VERSION},
            },
        }
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': req_id, 'result': {'tools': TOOLS}}
    if method == 'tools/call':
        if not isinstance(params, dict) or not isinstance(params.get('name'), str):
            raise _RPCError(-32602, 'tools/call requires params.name.')
        payload = _call_tool(params['name'], params.get('arguments'))
        text = json.dumps(payload, ensure_ascii=False)
        return {
            'jsonrpc': '2.0',
            'id': req_id,
            'result': {
                'content': [{'type': 'text', 'text': text}],
                'structuredContent': payload,
                'isError': not bool(payload.get('ok')),
            },
        }
    raise _RPCError(-32601, f'Method not found: {method}')


def serve(in_stream=None, out_stream=None):
    reader = in_stream if in_stream is not None else sys.stdin.buffer
    writer = out_stream if out_stream is not None else sys.stdout.buffer
    framed = False
    while True:
        has_id = False
        req_id = None
        try:
            message, msg_framed = _read_message(reader)
            framed = msg_framed if message is not None else framed
            if message is None:
                return 0
            if isinstance(message, dict) and 'id' in message:
                has_id = True
                req_id = message.get('id')
            response = handle_request(message)
            if response is not None:
                _write_message(writer, response, framed=msg_framed)
        except _RPCError as error:
            reply_framed = error.framed if error.framed is not None else framed
            if error.framed is not None:
                framed = error.framed
            if has_id or error.code in {-32700, -32600}:
                _write_message(
                    writer,
                    {'jsonrpc': '2.0', 'id': req_id if has_id else None, 'error': {'code': error.code, 'message': error.message}},
                    framed=reply_framed,
                )
        except (KeyboardInterrupt, EOFError):
            return 0
        except Exception as error:
            if has_id:
                _write_message(
                    writer,
                    {'jsonrpc': '2.0', 'id': req_id, 'error': {'code': -32603, 'message': f'Internal error: {error}'}},
                    framed=framed,
                )
