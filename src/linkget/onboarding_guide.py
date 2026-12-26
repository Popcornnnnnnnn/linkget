"""Zero-jargon bilingual (ZH + EN) user onboarding, guided setup wizards, and error doctor.

Clean-Room MIT, stdlib-first, macOS-first. Shared foundation for CLI, TUI,
macOS Menu Bar, Raycast, and MCP surfaces.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import errno
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

if __package__:
    from . import (
        accounts,
        agent_output,
        failures,
        gdrive_backup,
        isolated_browser,
        pan_client,
        proxy_net,
        secure_store,
        weixin_channels,
    )
else:
    import accounts  # type: ignore[no-redef]
    import agent_output  # type: ignore[no-redef]
    import failures  # type: ignore[no-redef]
    import gdrive_backup  # type: ignore[no-redef]
    import isolated_browser  # type: ignore[no-redef]
    import pan_client  # type: ignore[no-redef]
    import proxy_net  # type: ignore[no-redef]
    import secure_store  # type: ignore[no-redef]
    import weixin_channels  # type: ignore[no-redef]

SUPPORTED_LANGS: tuple[str, ...] = ("zh", "en")
SETUP_TOPICS: tuple[str, ...] = (
    "weixin",
    "bilibili",
    "telegram",
    "gdrive",
    "pan",
    "menubar",
)

WEIXIN_YUANBAO_SECRET_NAME = "weixin_yuanbao_hy_token"
TELEGRAM_CREDS_SECRET_NAME = "telegram_api_credentials"
GDRIVE_TOKEN_SECRET_NAME = "gdrive_oauth_token"

YUANBAO_LOGIN_URL = "https://yuanbao.tencent.com"
TELEGRAM_APPS_URL = "https://my.telegram.org/apps"
GOOGLE_CLOUD_CONSOLE_URL = "https://console.cloud.google.com/"

_TOPIC_ALIASES: dict[str, str] = {
    "weixin": "weixin",
    "wechat": "weixin",
    "channels": "weixin",
    "yuanbao": "weixin",
    "sph": "weixin",
    "bilibili": "bilibili",
    "bili": "bilibili",
    "telegram": "telegram",
    "tg": "telegram",
    "gdrive": "gdrive",
    "google-drive": "gdrive",
    "google_drive": "gdrive",
    "cloud": "gdrive",
    "pan": "pan",
    "baidu": "pan",
    "quark": "pan",
    "pan123": "pan",
    "123pan": "pan",
    "pikpak": "pan",
    "mega": "pan",
    "menubar": "menubar",
    "menu-bar": "menubar",
    "menu_bar": "menubar",
    "app": "menubar",
}

_OVERSEAS_HOSTS: frozenset[str] = frozenset(
    {
        "youtube.com",
        "youtu.be",
        "music.youtube.com",
        "x.com",
        "twitter.com",
        "t.me",
        "telegram.org",
        "telegram.me",
        "mega.nz",
        "mega.co.nz",
        "mypikpak.com",
        "pikpak.me",
        "instagram.com",
        "tiktok.com",
        "reddit.com",
        "redd.it",
        "pixiv.net",
        "pinterest.com",
        "accounts.google.com",
        "googleapis.com",
        "drive.google.com",
    }
)

_SITE_HOST_TO_AUTH: dict[str, str] = {
    "x.com": "x",
    "twitter.com": "x",
    "instagram.com": "instagram",
    "bilibili.com": "bilibili",
    "b23.tv": "bilibili",
    "tiktok.com": "tiktok",
    "douyin.com": "douyin",
    "iesdouyin.com": "douyin",
    "xiaohongshu.com": "xiaohongshu",
    "xhslink.com": "xiaohongshu",
    "weibo.com": "weibo",
    "weibo.cn": "weibo",
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "reddit.com": "reddit",
    "kuaishou.com": "kuaishou",
    "lofter.com": "lofter",
    "pixiv.net": "pixiv",
    "pinterest.com": "pinterest",
}

_TELEGRAM_API_ID_RE = re.compile(r"^\d{1,12}$")
_TELEGRAM_API_HASH_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_FLOOD_WAIT_RE = re.compile(r"flood[_\s-]*wait[_\s:-]*(\d{1,6})", re.I)

_HEADER_LINE_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|set-cookie|cookie)\s*:\s*[^\r\n]+"
)
_EXTRA_SECRET_KV_RE = re.compile(
    r"(?i)\b("
    r"hy_token|hy_user|hy_source|sessdata|bili_jct|dedeuserid|bduss|(?:bd)?stoken|bdclnd|randsk|sekey|api_hash|"
    r"access_token|refresh_token|client_secret|auth_token|id_token|"
    r"code_verifier|password|passwd|secret|token|cookie|set-cookie|"
    r"authorization|proxy-authorization"
    r")\b\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s&,;}\]]+)"
)
_BEARER_BASIC_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{4,}")
_URL_RE = re.compile(r"https?://[^\s<>'\"`]+", re.I)
_MEGA_FRAGMENT_RE = re.compile(r"(https?://(?:www\.)?mega\.(?:nz|co\.nz)/[^\s#]+)#[^\s<>'\"`]+", re.I)
_PROXY_AUTH_RE = re.compile(r"((?:https?|socks[45]h?)://)([^:@/\s]+):([^@/\s]+)@", re.I)
_JSON_SECRET_RE = re.compile(
    r'(?i)"(hy_token|hy_user|hy_source|api_hash|access_token|refresh_token|client_secret|sessdata|bduss|(?:bd)?stoken|bdclnd|randsk|sekey|password|cookie|authorization)"\s*:\s*"[^"]*"'
)

DIAGNOSIS_CODES: tuple[str, ...] = (
    "proxy_gfw_timeout",
    "weixin_hy_token_missing",
    "weixin_hy_token_expired",
    "bilibili_vip_or_4k_login",
    "douyin_rate_limit_captcha",
    "drm_encrypted_video",
    "photos_copy_items_unchecked",
    "photos_library_unavailable",
    "telegram_flood_wait",
    "telegram_api_credentials_missing",
    "telegram_private_dm_refused",
    "baidu_drive_full",
    "baidu_copy_refused",
    "baidu_captcha_or_svip_slow",
    "pan_passcode_required",
    "ytdlp_outdated_extractor",
    "gdrive_test_user_blocked",
    "gdrive_auth_missing_or_expired",
    "missing_dependency_tool",
    "disk_space_or_permission",
    "browser_not_found_or_permission",
    "generic_login_required_or_expired",
    "no_media_found",
    "media_unavailable_or_deleted",
    "generic_rate_limit",
    "generic_network_error",
    "unknown_error",
)

__all__ = [
    "DIAGNOSIS_CODES",
    "GDRIVE_TOKEN_SECRET_NAME",
    "GOOGLE_CLOUD_CONSOLE_URL",
    "GuideStep",
    "HumanDiagnosis",
    "LocalizedText",
    "SETUP_GUIDES",
    "SETUP_TOPICS",
    "SUPPORTED_LANGS",
    "SetupGuide",
    "TELEGRAM_APPS_URL",
    "TELEGRAM_CREDS_SECRET_NAME",
    "WEIXIN_YUANBAO_SECRET_NAME",
    "WeixinYuanbaoLoginResult",
    "YUANBAO_LOGIN_URL",
    "default_secret_store_root",
    "detect_environment",
    "detect_pan_engine_telegram_builtin",
    "explain_error_for_human",
    "get_setup_guide",
    "import_weixin_yuanbao_from_profile",
    "list_setup_guides",
    "load_gdrive_token",
    "load_telegram_credentials",
    "load_weixin_yuanbao_cookies",
    "load_weixin_yuanbao_token",
    "login_weixin_yuanbao_browser",
    "normalize_lang",
    "redact_sensitive_text",
    "render_setup_guide_text",
    "run_feature_wizard",
    "run_first_run_setup",
    "save_gdrive_token",
    "save_telegram_credentials",
    "validate_gdrive_client_json",
    "validate_telegram_credentials",
]


def normalize_lang(lang: str | None) -> str:
    """Normalize a language tag to ``'zh'`` or ``'en'`` (defaults to ``'zh'``)."""
    if not isinstance(lang, str) or not lang.strip():
        return "zh"
    lowered = lang.strip().lower()
    if lowered.startswith("en"):
        return "en"
    return "zh"


def default_secret_store_root() -> Path:
    """Return LinkGet's encrypted secret-store directory honoring LINKGET_HOME."""
    return accounts.directory().parent / "secure_sessions"


def _default_pan_binary_path() -> Path:
    return accounts.directory().parent / "bin" / "linkget-pan"


def _peel_url_suffix(raw: str) -> tuple[str, str]:
    end = len(raw)
    while end > 0:
        ch = raw[end - 1]
        if ch in ".,;:":
            end -= 1
        elif ch == ")" and raw[:end].count(")") > raw[:end].count("("):
            end -= 1
        elif ch == "]" and raw[:end].count("]") > raw[:end].count("["):
            end -= 1
        elif ch == "}" and raw[:end].count("}") > raw[:end].count("{"):
            end -= 1
        else:
            break
    return raw[:end], raw[end:]


def redact_sensitive_text(text: str, *, extra_secrets: Sequence[str] = ()) -> str:
    """Scrub cookies, tokens, API hashes, proxy credentials, and URL query/keys."""
    result = str(text or "")
    for secret in extra_secrets:
        if isinstance(secret, str) and len(secret) >= 3:
            result = result.replace(secret, "[REDACTED]")
    result = _JSON_SECRET_RE.sub(r'"\1": "[REDACTED]"', result)
    result = _HEADER_LINE_RE.sub(r"\1: [REDACTED]", result)
    result = _PROXY_AUTH_RE.sub(r"\1***:***@", result)
    result = _MEGA_FRAGMENT_RE.sub(r"\1#[REDACTED]", result)
    result = _EXTRA_SECRET_KV_RE.sub(r"\1=[REDACTED]", result)
    result = _BEARER_BASIC_RE.sub(r"\1 [REDACTED]", result)

    def _clean_url(match: re.Match[str]) -> str:
        trimmed, suffix = _peel_url_suffix(match.group(0))
        if not trimmed:
            return "[REDACTED_URL]" + suffix
        try:
            parsed = urlsplit(trimmed)
            port = parsed.port
        except ValueError:
            return "[REDACTED_URL]" + suffix
        host = parsed.hostname or ""
        if not host:
            return "[REDACTED_URL]" + suffix
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{port}" if port is not None else host
        if parsed.username is not None or parsed.password is not None:
            netloc = f"***@{netloc}"
        query = "[REDACTED]" if parsed.query else ""
        fragment = "[REDACTED]" if parsed.fragment else ""
        return urlunsplit((parsed.scheme, netloc, parsed.path, query, fragment)) + suffix

    result = _URL_RE.sub(_clean_url, result)
    return result


@dataclass(frozen=True)
class LocalizedText:
    """Bilingual ZH + EN text pair."""

    zh: str
    en: str

    def get(self, lang: str = "zh") -> str:
        return self.en if normalize_lang(lang) == "en" else self.zh

    def to_dict(self) -> dict[str, str]:
        return {"zh": self.zh, "en": self.en}


@dataclass(frozen=True)
class GuideStep:
    """Single actionable step inside a setup guide."""

    number: int
    title: LocalizedText
    detail: LocalizedText
    action_url: str | None = None
    command: str | None = None
    tip: LocalizedText | None = None

    def to_dict(self, lang: str | None = None) -> dict[str, Any]:
        if lang is None:
            return {
                "number": self.number,
                "title": self.title.to_dict(),
                "detail": self.detail.to_dict(),
                "action_url": self.action_url,
                "command": self.command,
                "tip": self.tip.to_dict() if self.tip else None,
            }
        chosen = normalize_lang(lang)
        return {
            "number": self.number,
            "title": self.title.get(chosen),
            "detail": self.detail.get(chosen),
            "action_url": self.action_url,
            "command": self.command,
            "tip": self.tip.get(chosen) if self.tip else None,
        }


@dataclass(frozen=True)
class SetupGuide:
    """Unified bilingual setup guide shared by CLI, TUI, Menu Bar, and Raycast."""

    topic: str
    title: LocalizedText
    summary: LocalizedText
    estimated_time: LocalizedText
    difficulty: str  # "easy" | "moderate"
    requires_api_registration: bool
    zero_f12: bool
    expiry_note: LocalizedText
    quick_command: str
    docs_url: str | None
    notes: tuple[LocalizedText, ...]
    steps: tuple[GuideStep, ...]

    def to_dict(self, lang: str | None = None) -> dict[str, Any]:
        if lang is None:
            return {
                "topic": self.topic,
                "title": self.title.to_dict(),
                "summary": self.summary.to_dict(),
                "estimated_time": self.estimated_time.to_dict(),
                "difficulty": self.difficulty,
                "requires_api_registration": self.requires_api_registration,
                "zero_f12": self.zero_f12,
                "expiry_note": self.expiry_note.to_dict(),
                "quick_command": self.quick_command,
                "docs_url": self.docs_url,
                "notes": [note.to_dict() for note in self.notes],
                "steps": [step.to_dict(None) for step in self.steps],
            }
        chosen = normalize_lang(lang)
        return {
            "topic": self.topic,
            "lang": chosen,
            "title": self.title.get(chosen),
            "summary": self.summary.get(chosen),
            "estimated_time": self.estimated_time.get(chosen),
            "difficulty": self.difficulty,
            "requires_api_registration": self.requires_api_registration,
            "zero_f12": self.zero_f12,
            "expiry_note": self.expiry_note.get(chosen),
            "quick_command": self.quick_command,
            "docs_url": self.docs_url,
            "notes": [note.get(chosen) for note in self.notes],
            "steps": [step.to_dict(chosen) for step in self.steps],
        }


SETUP_GUIDES: dict[str, SetupGuide] = {
    "weixin": SetupGuide(
        topic="weixin",
        title=LocalizedText(
            zh="微信视频号（腾讯元宝免 F12 自动登录）",
            en="WeChat Channels (Zero-F12 Automatic Yuanbao Login)",
        ),
        summary=LocalizedText(
            zh="全程无需按 F12 找 Cookie！在弹出的隔离浏览器窗口用微信扫一扫登录腾讯元宝后关闭窗口，LinkGet 会自动抓取 hy_token 并使用 macOS 钥匙串加密保存。",
            en="No F12 or cookie hunting! Scan the WeChat QR code in the popup browser window, then close it — LinkGet captures and Keychain-encrypts hy_token automatically.",
        ),
        estimated_time=LocalizedText(zh="约 20 秒", en="~20 seconds"),
        difficulty="easy",
        requires_api_registration=False,
        zero_f12=True,
        expiry_note=LocalizedText(
            zh="登录态通常可维持数周；失效后再次运行 `linkget setup weixin` 重新扫码即可。",
            en="Usually stays valid for several weeks; re-run `linkget setup weixin` anytime if it expires.",
        ),
        quick_command="linkget setup weixin",
        docs_url=YUANBAO_LOGIN_URL,
        notes=(
            LocalizedText(
                zh="LinkGet 使用独立的隔离浏览器配置目录，不会读取或改动你的日常 Chrome/Edge/Brave 个人资料。",
                en="LinkGet uses an isolated browser profile and never touches your personal Chrome/Edge/Brave data.",
            ),
            LocalizedText(
                zh="抓取到的 hy_token 只保存在本地加密存储中（macOS Keychain 主密钥保护），绝不以明文落盘。",
                en="The captured hy_token is encrypted at rest with a macOS Keychain master key and never saved in plaintext.",
            ),
        ),
        steps=(
            GuideStep(
                number=1,
                title=LocalizedText(
                    zh="启动一键登录向导",
                    en="Start the one-command login wizard",
                ),
                detail=LocalizedText(
                    zh="运行 `linkget setup weixin`，LinkGet 会自动弹出独立的腾讯元宝登录窗口（无需任何 F12 操作）。",
                    en="Run `linkget setup weixin`. LinkGet opens a dedicated isolated browser window at Tencent Yuanbao (zero F12 needed).",
                ),
                action_url=YUANBAO_LOGIN_URL,
                command="linkget setup weixin",
            ),
            GuideStep(
                number=2,
                title=LocalizedText(
                    zh="用微信扫一扫登录腾讯元宝",
                    en="Scan the QR code with WeChat",
                ),
                detail=LocalizedText(
                    zh="在弹出的浏览器窗口中点击登录，用手机微信扫码并确认，等待页面进入元宝主界面。",
                    en="Click Sign In in the popup window, scan the QR code with WeChat on your phone, and wait until the Yuanbao home screen loads.",
                ),
            ),
            GuideStep(
                number=3,
                title=LocalizedText(
                    zh="直接关闭该浏览器窗口",
                    en="Close the popup browser window",
                ),
                detail=LocalizedText(
                    zh="登录成功后直接关闭这个弹出窗口；LinkGet 会自动读取 hy_token 并加密存入 macOS 钥匙串。",
                    en="Simply close the popup window after signing in. LinkGet automatically captures `hy_token` and encrypts it with macOS Keychain.",
                ),
                tip=LocalizedText(
                    zh="之后直接粘贴微信视频号分享链接即可下载视频或图文。",
                    en="Afterward, paste any WeChat Channels share link directly into LinkGet.",
                ),
            ),
        ),
    ),
    "bilibili": SetupGuide(
        topic="bilibili",
        title=LocalizedText(
            zh="B 站 15 秒电视端扫码登录（解锁 4K / HDR / 杜比 / 私有收藏夹）",
            en="Bilibili 15-Second TV QR Sign-In (4K / HDR / Dolby / Private Favorites)",
        ),
        summary=LocalizedText(
            zh="手机 B 站扫码 15 秒完成登录，无需复制 Cookie，支持 4K/HDR/杜比视界（需大会员）与私有收藏夹下载，有效期约 180 天。",
            en="Sign in with the Bilibili mobile app in 15 seconds — no cookies to copy. Unlocks 4K/HDR/Dolby (with VIP) and private favorites for ~180 days.",
        ),
        estimated_time=LocalizedText(zh="约 15 秒", en="~15 seconds"),
        difficulty="easy",
        requires_api_registration=False,
        zero_f12=True,
        expiry_note=LocalizedText(
            zh="TV 端登录凭据有效期约 180 天，到期后重新扫码一次即可。",
            en="TV QR sessions typically remain valid for ~180 days before needing a quick rescan.",
        ),
        quick_command="linkget auth bilibili --qr",
        docs_url="https://www.bilibili.com",
        notes=(
            LocalizedText(
                zh="扫码时手机端提示登录「云视听小电视」属于 B 站官方 TV 登录接口的正常现象，请放心点击确认。",
                en="Your Bilibili app will show a '云视听小电视' (Cloud TV) sign-in prompt — this is normal for the official TV QR flow.",
            ),
            LocalizedText(
                zh="普通 1080P 及以下公开视频无需登录也能直接下载；仅 4K/HDR/杜比或私有收藏夹需要登录。",
                en="Public videos up to 1080p work without signing in; sign in only when you need 4K/HDR/Dolby or private favorites.",
            ),
        ),
        steps=(
            GuideStep(
                number=1,
                title=LocalizedText(
                    zh="在终端显示 B 站登录二维码",
                    en="Display the Bilibili login QR code",
                ),
                detail=LocalizedText(
                    zh="运行 `linkget auth bilibili --qr`，终端会直接渲染一枚高清二维码。",
                    en="Run `linkget auth bilibili --qr` to render a scannable QR code directly in your terminal.",
                ),
                command="linkget auth bilibili --qr",
            ),
            GuideStep(
                number=2,
                title=LocalizedText(
                    zh="使用手机 B 站 App 扫码并确认",
                    en="Scan and confirm in the Bilibili mobile app",
                ),
                detail=LocalizedText(
                    zh="打开手机 B 站扫一扫，看到「云视听小电视」登录确认提示时点击确认即可（这是正常的官方 TV 端授权）。",
                    en="Scan with the Bilibili app and tap Confirm when prompted for '云视听小电视' (official TV client login).",
                ),
                tip=LocalizedText(
                    zh="登录成功后自动保存，约 180 天内免重复扫码。",
                    en="Saved automatically once confirmed — valid for roughly 180 days.",
                ),
            ),
        ),
    ),
    "telegram": SetupGuide(
        topic="telegram",
        title=LocalizedText(
            zh="Telegram 频道 / 群组 / 收藏夹下载配置",
            en="Telegram Channels / Groups / Saved Messages Setup",
        ),
        summary=LocalizedText(
            zh="若当前 LinkGet 引擎已内置编译期凭据，可 0 步骤直接扫码登录；否则 2 分钟引导获取专属 api_id / api_hash 并加密保存，仅支持公开/已加入频道、群组、Bot 与 Saved Messages（严格拒绝 1 对 1 私聊）。",
            en="Zero-step QR login if your pan-engine binary includes built-in credentials; otherwise a plain-language 2-minute wizard for api_id / api_hash encrypted via Keychain. Read-only for channels, groups, bots, and Saved Messages (1:1 private DMs are refused).",
        ),
        estimated_time=LocalizedText(
            zh="内置凭据 0 分钟 / 自建凭据约 2 分钟",
            en="0 min (built-in) / ~2 min (own API keys)",
        ),
        difficulty="moderate",
        requires_api_registration=True,
        zero_f12=True,
        expiry_note=LocalizedText(
            zh="api_id 与 api_hash 永久有效；扫码登录会话长期有效（除非在 Telegram 设备列表中手动注销）。",
            en="api_id and api_hash do not expire; QR login sessions stay active unless revoked from Telegram Devices.",
        ),
        quick_command="linkget setup telegram",
        docs_url=TELEGRAM_APPS_URL,
        notes=(
            LocalizedText(
                zh="重要提醒 1：登录 my.telegram.org 的验证码会发送到你的 Telegram App 内（官方 Telegram 聊天窗），不会发手机短信！",
                en="Important #1: The login code for my.telegram.org arrives inside your Telegram app (official 'Telegram' chat), NOT via SMS!",
            ),
            LocalizedText(
                zh="重要提醒 2：填写 App title 时不要包含 'Telegram' 字样（例如填 MyMediaHelper），否则官方页面会直接报错。",
                en="Important #2: Do NOT include the word 'Telegram' in App title (use e.g. MyMediaHelper), or my.telegram.org will reject the form.",
            ),
            LocalizedText(
                zh="隐私承诺：LinkGet 严格拒绝读取 1 对 1 私人好友聊天，只处理频道、群组、Bot 与 Saved Messages。",
                en="Privacy guarantee: LinkGet strictly refuses 1:1 private friend DMs and only reads channels, groups, bots, and Saved Messages.",
            ),
        ),
        steps=(
            GuideStep(
                number=1,
                title=LocalizedText(
                    zh="检查是否已有内置凭据（有则直接跳过第 2–4 步）",
                    en="Check for built-in credentials (skips steps 2–4 if present)",
                ),
                detail=LocalizedText(
                    zh="运行 `linkget setup telegram`。若检测到 pan-engine 已内置官方编译期凭据，将直接跳转到扫码登录。",
                    en="Run `linkget setup telegram`. If your pan-engine binary already includes built-in credentials, you jump straight to QR login.",
                ),
                command="linkget setup telegram",
            ),
            GuideStep(
                number=2,
                title=LocalizedText(
                    zh="打开 my.telegram.org 并用手机号登录",
                    en="Open my.telegram.org and sign in with your phone number",
                ),
                detail=LocalizedText(
                    zh="在浏览器打开 https://my.telegram.org/apps ，输入带国际区号的手机号（如 +86...）。验证码会发到你的 Telegram App 内，不是手机短信！",
                    en="Open https://my.telegram.org/apps and enter your phone number with country code (e.g. +1...). Check your Telegram app chat for the login code — it is NOT sent by SMS!",
                ),
                action_url=TELEGRAM_APPS_URL,
            ),
            GuideStep(
                number=3,
                title=LocalizedText(
                    zh="创建桌面应用获取 api_id 与 api_hash",
                    en="Create a Desktop app to get api_id and api_hash",
                ),
                detail=LocalizedText(
                    zh="进入 API development tools：App title 填任意不含 'Telegram' 的名称（如 MyMediaHelper），Short name 填 mymediahelper，Platform 选 Desktop，点击 Create application。",
                    en="Open API development tools: set App title to any name WITHOUT 'Telegram' (e.g. MyMediaHelper), Short name to mymediahelper, Platform to Desktop, then click Create application.",
                ),
                action_url=TELEGRAM_APPS_URL,
                tip=LocalizedText(
                    zh="如果提示 Error，先确认代理正常、名称不含 Telegram，且不要短时间内反复提交。",
                    en="If the form returns 'Error', verify your proxy, remove 'Telegram' from the title, and avoid rapid retries.",
                ),
            ),
            GuideStep(
                number=4,
                title=LocalizedText(
                    zh="把 api_id 和 api_hash 交给 LinkGet 校验并加密保存",
                    en="Validate and Keychain-encrypt api_id and api_hash",
                ),
                detail=LocalizedText(
                    zh="将纯数字的 App api_id 和 32 位十六进制的 App api_hash 粘贴到向导中，LinkGet 会自动校验格式并用钥匙串加密存储。",
                    en="Paste the numeric App api_id and 32-char hex App api_hash into the wizard. LinkGet validates both and stores them encrypted via Keychain.",
                ),
                command="linkget setup telegram",
            ),
            GuideStep(
                number=5,
                title=LocalizedText(
                    zh="扫码登录 Telegram",
                    en="Sign in with Telegram QR code",
                ),
                detail=LocalizedText(
                    zh="运行 `linkget tg login --qr`，用手机 Telegram（设置 → 设备 → 关联桌面设备）扫码即可开始扫描和下载频道媒体。",
                    en="Run `linkget tg login --qr` and scan from Telegram mobile (Settings → Devices → Link Desktop Device).",
                ),
                command="linkget tg login --qr",
            ),
        ),
    ),
    "gdrive": SetupGuide(
        topic="gdrive",
        title=LocalizedText(
            zh="Google Drive 自动备份配置（最小权限 drive.file）",
            en="Google Drive Backup Setup (Minimal drive.file Scope)",
        ),
        summary=LocalizedText(
            zh="6 步白话指南配置 Google Drive 个人备份。LinkGet 仅申请最小权限 `drive.file`，只能读写自己上传到 LinkGet/ 目录的文件，绝无法访问你云盘里的其他私人文件。",
            en="6-step plain-language setup for Google Drive backup. LinkGet requests only minimal `drive.file` scope — it can never see your other Drive files.",
        ),
        estimated_time=LocalizedText(zh="约 3–5 分钟（仅首次）", en="~3–5 minutes (one-time)"),
        difficulty="moderate",
        requires_api_registration=True,
        zero_f12=True,
        expiry_note=LocalizedText(
            zh="测试模式下刷新令牌有效期通常为 7 天（重新授权只需点击一次浏览器确认）；若在后台点击 Publish 即可长期有效。",
            en="In Testing mode, refresh tokens expire after ~7 days (1-click browser re-auth); publishing your personal app keeps tokens long-lived.",
        ),
        quick_command="linkget setup gdrive",
        docs_url=GOOGLE_CLOUD_CONSOLE_URL,
        notes=(
            LocalizedText(
                zh="最容易漏掉的一步：一定要在 OAuth consent screen → Test users 里添加你自己的 Gmail 邮箱，否则登录时会报错 403 access_denied！",
                en="Most common gotcha: you MUST add your own Gmail address under OAuth consent screen → Test users, or Google blocks login with 403 access_denied!",
            ),
            LocalizedText(
                zh="创建凭据类型必须选择「Desktop app（桌面应用）」，不要选 Web application。",
                en="Choose 'Desktop app' when creating the OAuth Client ID — do NOT pick Web application.",
            ),
        ),
        steps=(
            GuideStep(
                number=1,
                title=LocalizedText(
                    zh="打开 Google Cloud Console 并新建项目",
                    en="Open Google Cloud Console and create a project",
                ),
                detail=LocalizedText(
                    zh="访问 https://console.cloud.google.com/ ，点击左上角项目下拉菜单，新建一个免费项目（例如命名为 LinkGet Backup）。",
                    en="Visit https://console.cloud.google.com/ and create a free project (e.g. 'LinkGet Backup').",
                ),
                action_url=GOOGLE_CLOUD_CONSOLE_URL,
            ),
            GuideStep(
                number=2,
                title=LocalizedText(
                    zh="启用 Google Drive API",
                    en="Enable the Google Drive API",
                ),
                detail=LocalizedText(
                    zh="在左侧菜单进入「APIs & Services → Library（API 库）」，搜索「Google Drive API」并点击 Enable（启用）。",
                    en="Go to APIs & Services → Library, search for 'Google Drive API', and click Enable.",
                ),
                action_url=GOOGLE_CLOUD_CONSOLE_URL,
            ),
            GuideStep(
                number=3,
                title=LocalizedText(
                    zh="配置 OAuth 同意屏幕（选择 External）",
                    en="Configure OAuth consent screen (External)",
                ),
                detail=LocalizedText(
                    zh="进入「OAuth consent screen」，个人 Gmail 账号选择 External，填写应用名称（如 LinkGet）和你的邮箱后保存继续。",
                    en="Open OAuth consent screen, choose External for personal Gmail, enter an app name (e.g. LinkGet) and your email, then save.",
                ),
                action_url=GOOGLE_CLOUD_CONSOLE_URL,
            ),
            GuideStep(
                number=4,
                title=LocalizedText(
                    zh="把你自己的 Gmail 加入 Test users（关键步骤！）",
                    en="Add your own Gmail to Test users (Crucial!)",
                ),
                detail=LocalizedText(
                    zh="在 Test users（测试用户）页面点击 Add users，填入你将要登录的 Gmail 邮箱并保存。漏掉这步会导致 Google 提示 403 access_denied。",
                    en="Under Test users, click Add users and add the Gmail address you will sign in with. Skipping this causes Google's 403 access_denied error.",
                ),
                tip=LocalizedText(
                    zh="只给自己用完全不需要提交 Google 审核。",
                    en="Personal use does not require Google app verification.",
                ),
            ),
            GuideStep(
                number=5,
                title=LocalizedText(
                    zh="创建「Desktop app」客户端并下载 client JSON",
                    en="Create a 'Desktop app' OAuth Client and download JSON",
                ),
                detail=LocalizedText(
                    zh="进入「Credentials → Create Credentials → OAuth client ID」，应用类型选 Desktop app，创建完成后点击 Download JSON 保存到本地。",
                    en="Go to Credentials → Create Credentials → OAuth client ID, select Desktop app, then click Download JSON.",
                ),
                action_url=GOOGLE_CLOUD_CONSOLE_URL,
            ),
            GuideStep(
                number=6,
                title=LocalizedText(
                    zh="导入 JSON 并完成本地 PKCE 浏览器授权",
                    en="Import the JSON and complete local PKCE authorization",
                ),
                detail=LocalizedText(
                    zh="运行 `linkget setup gdrive --client-secret ~/Downloads/client_secret.json`（或 `linkget cloud setup --client-secret ...`），LinkGet 会自动校验 JSON 结构、发起 PKCE 授权并将令牌加密保存。",
                    en="Run `linkget setup gdrive --client-secret ~/Downloads/client_secret.json` (or `linkget cloud setup --client-secret ...`). LinkGet validates the JSON schema, starts PKCE auth, and stores the token encrypted.",
                ),
                command="linkget cloud setup --client-secret ~/Downloads/client_secret.json",
            ),
        ),
    ),
    "pan": SetupGuide(
        topic="pan",
        title=LocalizedText(
            zh="网盘下载（百度 / 夸克 / 123 / PikPak / Mega — 零 API 注册！）",
            en="Cloud Drives (Baidu / Quark / 123Pan / PikPak / Mega — Zero API Registration!)",
        ),
        summary=LocalizedText(
            zh="全系网盘无需申请任何开发者 API！百度/夸克/123 网盘直接终端扫码登录，PikPak 支持 OAuth（图片与 2 分钟内短视频免登录），Mega.nz 完全免登录直接下载。",
            en="Zero developer API registration required! Scan a terminal QR code for Baidu/Quark/123Pan, use OAuth for PikPak (images & <=120s videos need no login), and download Mega.nz links with zero login.",
        ),
        estimated_time=LocalizedText(zh="约 15 秒", en="~15 seconds"),
        difficulty="easy",
        requires_api_registration=False,
        zero_f12=True,
        expiry_note=LocalizedText(
            zh="各网盘会话均加密保存在本地，失效时再次运行对应 `linkget pan login <网盘>` 扫码即可。",
            en="Sessions are stored locally; if one expires, simply re-run `linkget pan login <provider>`.",
        ),
        quick_command="linkget pan login baidu",
        docs_url=None,
        notes=(
            LocalizedText(
                zh="Mega.nz 分享链接请完整保留末尾的 `#解密密钥` 片段，无需任何账号即可本地解密下载。",
                en="Keep the trailing `#key` fragment on Mega.nz links — LinkGet decrypts them locally with zero login.",
            ),
            LocalizedText(
                zh="Homebrew 已自带传输引擎。若提示缺少引擎，运行 `linkget install-menubar` 安装内置引擎的 App；源码用户运行 `linkget pan build`。",
                en="Homebrew installs the transfer engine. If it is missing, run `linkget install-menubar` to add the app, which includes it; in a source checkout, run `linkget pan build`.",
            ),
        ),
        steps=(
            GuideStep(
                number=1,
                title=LocalizedText(
                    zh="确保本地传输引擎已就绪",
                    en="Ensure the local transfer engine is ready",
                ),
                detail=LocalizedText(
                    zh="运行 `linkget pan providers` 查看各网盘支持状态；网盘传输需要本地引擎 `linkget-pan`。",
                    en="Run `linkget pan providers` to check readiness; transfers need the local `linkget-pan` engine.",
                ),
                command="linkget pan providers",
            ),
            GuideStep(
                number=2,
                title=LocalizedText(
                    zh="百度 / 夸克 / 123 网盘：终端一键扫码",
                    en="Baidu / Quark / 123Pan: one-command terminal QR scan",
                ),
                detail=LocalizedText(
                    zh="按需运行 `linkget pan login baidu`、`linkget pan login quark` 或 `linkget pan login pan123`，用对应官方 App 扫码确认，无需复制 Cookie。",
                    en="Run `linkget pan login baidu`, `linkget pan login quark`, or `linkget pan login pan123` and scan with the official mobile app.",
                ),
                command="linkget pan login baidu",
            ),
            GuideStep(
                number=3,
                title=LocalizedText(
                    zh="PikPak（OAuth）与 Mega.nz（零登录）",
                    en="PikPak (OAuth) and Mega.nz (zero login)",
                ),
                detail=LocalizedText(
                    zh="Mega.nz 直接粘贴链接即可下载；PikPak 图片和 ≤120 秒视频免登录，下载大视频运行 `linkget pan login pikpak`。",
                    en="Paste Mega.nz links directly with no login. PikPak images & <=120s videos need no login; run `linkget pan login pikpak` for larger videos.",
                ),
                command="linkget pan login pikpak",
            ),
        ),
    ),
    "menubar": SetupGuide(
        topic="menubar",
        title=LocalizedText(
            zh="macOS 菜单栏应用（一键安装）",
            en="macOS Menu Bar App (One-Command Install)",
        ),
        summary=LocalizedText(
            zh="一条命令把 LinkGet 菜单栏应用安装到 `~/Applications/LinkGet.app`，随时从剪贴板下载、查看进度与历史记录。",
            en="Install the LinkGet menu bar app to `~/Applications/LinkGet.app` in one command for clipboard downloads, progress, and history.",
        ),
        estimated_time=LocalizedText(zh="约 1 分钟", en="~1 minute"),
        difficulty="easy",
        requires_api_registration=False,
        zero_f12=True,
        expiry_note=LocalizedText(
            zh="需要 macOS 13 或更高版本。预编译应用仅支持 Apple Silicon；Intel Mac 请在源码目录中运行同一命令。",
            en="Needs macOS 13 or later. The prebuilt app is for Apple Silicon; on Intel, run the same command from a source checkout.",
        ),
        quick_command="linkget install-menubar && open ~/Applications/LinkGet.app",
        docs_url=None,
        notes=(
            LocalizedText(
                zh="通知权限提示：首次启动后会弹出系统通知权限请求，请点击「允许」；如误点拒绝，可在「系统设置 → 通知 → LinkGet」中重新开启。",
                en="macOS Notification permission: click Allow on first launch (or enable later in System Settings → Notifications → LinkGet).",
            ),
            LocalizedText(
                zh="命令不会覆盖已有应用。更新时先退出并移走旧的 `LinkGet.app`，再重新运行。",
                en="The command never overwrites an existing app. To update, quit and move the old `LinkGet.app` away, then run it again.",
            ),
        ),
        steps=(
            GuideStep(
                number=1,
                title=LocalizedText(zh="安装应用", en="Install the app"),
                detail=LocalizedText(
                    zh="Homebrew 和 wheel 安装会下载同版本的应用并核对校验值；在源码目录中则直接构建（需要 `xcode-select --install`）。",
                    en="Homebrew and wheel installs download the app for the same version and check its checksum. A source checkout builds it (needs `xcode-select --install`).",
                ),
                command="linkget install-menubar",
            ),
            GuideStep(
                number=2,
                title=LocalizedText(zh="打开应用", en="Open the app"),
                detail=LocalizedText(
                    zh="打开后，LinkGet 图标会出现在菜单栏。",
                    en="The LinkGet icon then appears in the menu bar.",
                ),
                command="open ~/Applications/LinkGet.app",
            ),
            GuideStep(
                number=3,
                title=LocalizedText(
                    zh="开启系统通知与开机自启（可选）",
                    en="Allow notifications & optional Login Item",
                ),
                detail=LocalizedText(
                    zh="在系统弹窗中允许通知（或在「系统设置 → 通知 → LinkGet」打开），可在「通用 → 登录项」添加开机自启。",
                    en="Allow notifications in System Settings → Notifications → LinkGet, and optionally add it under General → Login Items.",
                ),
            ),
        ),
    ),
}


def _installed_app() -> Path:
    """The installed app, or where install-menubar would put it. LinkGetMenuBar.app is its earlier name."""
    home = Path.home() / "Applications"
    candidates = [folder / name for folder in (home, Path("/Applications")) for name in ("LinkGet.app", "LinkGetMenuBar.app")]
    return next((path for path in candidates if path.exists()), candidates[0])


def get_setup_guide(topic: str) -> SetupGuide:
    """Look up a setup guide by canonical topic name or common alias."""
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError(f"Unknown setup topic: {topic!r}. Choose from: {', '.join(SETUP_TOPICS)}.")
    canonical = _TOPIC_ALIASES.get(topic.strip().lower())
    if canonical is None or canonical not in SETUP_GUIDES:
        raise ValueError(f"Unknown setup topic: {topic!r}. Choose from: {', '.join(SETUP_TOPICS)}.")
    return SETUP_GUIDES[canonical]


def list_setup_guides(*, lang: str | None = None) -> list[dict[str, Any]]:
    """Serialize all 6 setup guides in canonical order (bilingual when lang=None)."""
    return [SETUP_GUIDES[topic].to_dict(lang=lang) for topic in SETUP_TOPICS]


def render_setup_guide_text(topic: str, *, lang: str = "zh") -> str:
    """Render a human-friendly plain-language setup guide for CLI/TUI display."""
    chosen = normalize_lang(lang)
    guide = get_setup_guide(topic)
    lines = [
        f"=== {guide.title.get(chosen)} ===",
        guide.summary.get(chosen),
        "",
        f"{'预计耗时' if chosen == 'zh' else 'Estimated time'}: {guide.estimated_time.get(chosen)}",
        f"{'快速命令' if chosen == 'zh' else 'Quick command'}: {guide.quick_command}",
    ]
    if guide.docs_url:
        lines.append(f"{'打开链接' if chosen == 'zh' else 'Open link'}: {guide.docs_url}")
    lines.append("")
    lines.append("步骤：" if chosen == "zh" else "Steps:")
    for step in guide.steps:
        lines.append(f"  {step.number}. {step.title.get(chosen)}")
        lines.append(f"     {step.detail.get(chosen)}")
        if step.action_url:
            lines.append(f"     URL: {step.action_url}")
        if step.command:
            lines.append(f"     $ {step.command}")
        if step.tip:
            prefix = "提示" if chosen == "zh" else "Tip"
            lines.append(f"     [{prefix}] {step.tip.get(chosen)}")
    if guide.notes:
        lines.append("")
        lines.append("注意事项：" if chosen == "zh" else "Notes:")
        for note in guide.notes:
            lines.append(f"  - {note.get(chosen)}")
    lines.append(f"  - {guide.expiry_note.get(chosen)}")
    return "\n".join(lines)


@dataclass(frozen=True)
class WeixinYuanbaoLoginResult:
    """Result of Zero-F12 WeChat Channels login via isolated Yuanbao browser."""

    ok: bool
    browser: str
    secret_name: str
    stored_path: str | None
    cookie_count: int
    has_hy_token: bool
    message: str
    diagnosis: dict[str, Any] | None = None
    has_hy_user: bool = False
    has_hy_source: bool = False
    account_state: str = "missing"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "browser": self.browser,
            "secret_name": self.secret_name,
            "stored_path": self.stored_path,
            "cookie_count": self.cookie_count,
            "has_hy_token": self.has_hy_token,
            "has_hy_user": self.has_hy_user,
            "has_hy_source": self.has_hy_source,
            "account_state": self.account_state,
            "message": self.message,
            "diagnosis": self.diagnosis,
        }


def _extract_named_cookie(
    cookies: Sequence[isolated_browser.BrowserCookie], target_name: str
) -> str | None:
    fallback: str | None = None
    lowered = target_name.lower()
    for cookie in cookies:
        if not isinstance(cookie.name, str) or not isinstance(cookie.value, str):
            continue
        val = cookie.value.strip()
        if not val:
            continue
        if cookie.name == target_name:
            return val
        if cookie.name.lower() == lowered and fallback is None:
            fallback = val
    return fallback


def _extract_hy_token(cookies: Sequence[isolated_browser.BrowserCookie]) -> str | None:
    return _extract_named_cookie(cookies, "hy_token")


def _extract_yuanbao_cookie_bundle(
    cookies: Sequence[isolated_browser.BrowserCookie],
) -> dict[str, Any]:
    hy_token = _extract_named_cookie(cookies, "hy_token")
    hy_user = _extract_named_cookie(cookies, "hy_user")
    hy_source = _extract_named_cookie(cookies, "hy_source")
    cookie_map: dict[str, str] = {}
    if hy_token:
        cookie_map["hy_token"] = hy_token
    if hy_user:
        cookie_map["hy_user"] = hy_user
    if hy_source:
        cookie_map["hy_source"] = hy_source
    cookie_header = "; ".join(f"{k}={v}" for k, v in cookie_map.items())
    return {
        "hy_token": hy_token,
        "hy_user": hy_user,
        "hy_source": hy_source,
        "cookies": cookie_map,
        "cookie_header": cookie_header,
    }


def _yuanbao_account_state(
    bundle: Mapping[str, Any],
    account_check_fn: Callable[[Mapping[str, Any]], str] | None,
) -> str:
    if not bundle["hy_token"]:
        return "missing"
    return (account_check_fn or weixin_channels.check_yuanbao_account)(bundle["cookies"])


def _yuanbao_not_signed_in(
    bundle: Mapping[str, Any],
    account: str,
    *,
    cookies: Sequence[isolated_browser.BrowserCookie],
    browser_name: str,
    secret_name: str,
    chosen: str,
) -> WeixinYuanbaoLoginResult:
    """Nothing was saved: explain whether the scan is missing or could not be confirmed."""
    if account == "unverified":
        message = (
            "暂时无法向腾讯元宝确认登录状态，没有保存。请检查网络后重试。"
            if chosen == "zh"
            else "Could not confirm the sign-in with Tencent Yuanbao, so nothing was saved. Check the network and try again."
        )
    else:
        message = (
            "没有完成微信扫码，视频号仍未登录。请运行 `linkget setup weixin`，扫码成功后窗口会自动关闭。"
            if chosen == "zh"
            else "The WeChat QR sign-in was not completed, so WeChat Channels is still signed out. Run `linkget setup weixin`; the window closes on its own after the scan."
        )
    diagnosis = explain_error_for_human("weixin_hy_token_missing", url=YUANBAO_LOGIN_URL, lang=chosen)
    return WeixinYuanbaoLoginResult(
        ok=False,
        browser=browser_name,
        secret_name=secret_name,
        stored_path=None,
        cookie_count=len(cookies),
        has_hy_token=bool(bundle["hy_token"]),
        message=message,
        diagnosis=diagnosis.to_dict(),
        has_hy_user=bool(bundle["hy_user"]),
        has_hy_source=bool(bundle["hy_source"]),
        account_state=account,
    )


def _save_yuanbao_bundle(
    bundle: Mapping[str, Any],
    *,
    cookies: Sequence[isolated_browser.BrowserCookie],
    browser_name: str,
    source: str,
    secret_store: secure_store.SecretStore | None,
    secret_store_root: str | Path | None,
    key_provider: secure_store.KeyProvider | None,
    secret_name: str,
    chosen: str,
    on_status: Callable[[str], None] | None,
) -> WeixinYuanbaoLoginResult:
    hy_token = bundle.get("hy_token")
    hy_user = bundle.get("hy_user")
    hy_source = bundle.get("hy_source")
    cookie_map = dict(bundle.get("cookies") or {})
    cookie_header = str(bundle.get("cookie_header") or "")

    store = secret_store or secure_store.SecretStore(
        secret_store_root or default_secret_store_root(),
        key_provider=key_provider,
    )
    payload = {
        "hy_token": hy_token,
        "hy_user": hy_user,
        "hy_source": hy_source,
        "cookies": cookie_map,
        "cookie_header": cookie_header,
        "source": source,
        "browser": browser_name,
        "domain": "yuanbao.tencent.com",
        "saved_at": int(time.time()),
    }
    stored_path = store.save_secret(
        secret_name,
        json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )
    msg = (
        "已自动捕获腾讯元宝登录凭据并通过钥匙串加密保存！现在可直接下载微信视频号链接。"
        if chosen == "zh"
        else "Captured Tencent Yuanbao session bundle and saved it encrypted via Keychain! You can now download WeChat Channels links."
    )
    if on_status is not None:
        on_status(msg)
    return WeixinYuanbaoLoginResult(
        ok=True,
        browser=browser_name,
        secret_name=secret_name,
        stored_path=str(stored_path),
        cookie_count=len(cookies),
        has_hy_token=bool(hy_token),
        message=msg,
        diagnosis=None,
        has_hy_user=bool(hy_user),
        has_hy_source=bool(hy_source),
        account_state="valid",
    )


def import_weixin_yuanbao_from_profile(
    *,
    browser: str = "auto",
    profile_base_dir: str | Path | None = None,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = WEIXIN_YUANBAO_SECRET_NAME,
    domains: Sequence[str] = ("yuanbao.tencent.com",),
    lang: str = "zh",
    read_cookies_fn: Callable[..., list[isolated_browser.BrowserCookie]] | None = None,
    account_check_fn: Callable[[Mapping[str, Any]], str] | None = None,
    on_status: Callable[[str], None] | None = None,
) -> WeixinYuanbaoLoginResult:
    """Import and encrypt existing Yuanbao cookies from the isolated browser profile without opening a window."""
    chosen = normalize_lang(lang)
    cookie_reader = read_cookies_fn or isolated_browser.read_cookies_via_cdp
    raw_cookies = list(
        cookie_reader(
            tuple(domains),
            browser=browser,
            profile_base_dir=profile_base_dir,
        )
    )
    cookies = isolated_browser.filter_cookies_by_domains(raw_cookies, tuple(domains))
    bundle = _extract_yuanbao_cookie_bundle(cookies)
    account = _yuanbao_account_state(bundle, account_check_fn)
    if account != "valid":
        return _yuanbao_not_signed_in(
            bundle, account, cookies=cookies, browser_name=browser, secret_name=secret_name, chosen=chosen,
        )
    return _save_yuanbao_bundle(
        bundle,
        cookies=cookies,
        browser_name=browser,
        source="isolated_browser_profile_import",
        secret_store=secret_store,
        secret_store_root=secret_store_root,
        key_provider=key_provider,
        secret_name=secret_name,
        chosen=chosen,
        on_status=on_status,
    )


def login_weixin_yuanbao_browser(
    *,
    browser: str = "auto",
    profile_base_dir: str | Path | None = None,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = WEIXIN_YUANBAO_SECRET_NAME,
    login_url: str = YUANBAO_LOGIN_URL,
    domains: Sequence[str] = ("yuanbao.tencent.com",),
    poll_interval: float = 1.2,
    timeout_seconds: float = 180.0,
    wait_for_close: bool = True,
    lang: str = "zh",
    launch_fn: Callable[..., isolated_browser.BrowserSession] | None = None,
    read_cookies_fn: Callable[..., list[isolated_browser.BrowserCookie]] | None = None,
    live_read_cookies_fn: Callable[..., list[isolated_browser.BrowserCookie]] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    monotonic_fn: Callable[[], float] | None = None,
    account_check_fn: Callable[[Mapping[str, Any]], str] | None = None,
    on_status: Callable[[str], None] | None = None,
) -> WeixinYuanbaoLoginResult:
    """Open an isolated Yuanbao window and save the session once Yuanbao confirms the account.

    Polls the running browser over loopback CDP, so nobody has to copy cookies or quit
    the browser. A guest identity is never saved.
    """
    chosen = normalize_lang(lang)
    launcher = launch_fn or isolated_browser.launch_login_window
    cookie_reader = read_cookies_fn or isolated_browser.read_cookies_via_cdp

    def _notify(zh_msg: str, en_msg: str) -> None:
        if on_status is not None:
            on_status(en_msg if chosen == "en" else zh_msg)

    _notify(
        "正在打开腾讯元宝隔离登录窗口，请用微信扫码登录；没看到二维码就点右上角「登录」。确认登录后会自动加密保存并关闭窗口...",
        "Opening isolated Tencent Yuanbao window — scan the WeChat QR code, or click Log In at the top right if you do not see one. LinkGet saves and closes the window after the sign-in...",
    )
    session = launcher(
        login_url,
        browser=browser,
        profile_base_dir=profile_base_dir,
    )
    browser_name = getattr(session, "browser", browser)
    cdp_port = getattr(session, "cdp_port", None)
    cookies: list[isolated_browser.BrowserCookie] = []
    account = "missing"

    def _read_live() -> list[isolated_browser.BrowserCookie]:
        if live_read_cookies_fn is not None:
            raw = live_read_cookies_fn(tuple(domains), cdp_port=cdp_port, browser=browser_name)
        elif read_cookies_fn is not None:
            raw = read_cookies_fn(tuple(domains), browser=browser_name, profile_base_dir=profile_base_dir)
        else:
            raw = isolated_browser.read_cookies_from_cdp_port(cdp_port, tuple(domains), timeout=2.0)
        return isolated_browser.filter_cookies_by_domains(raw, tuple(domains))

    live_browser = live_read_cookies_fn is None and read_cookies_fn is None
    try:
        if wait_for_close:
            cookies, account = isolated_browser.wait_for_account(
                session,
                _read_live,
                lambda found: _extract_yuanbao_cookie_bundle(found)["cookies"],
                lambda found: _yuanbao_account_state(_extract_yuanbao_cookie_bundle(found), account_check_fn),
                poll_interval=poll_interval,
                timeout=timeout_seconds,
                page_open=(lambda: isolated_browser.has_open_page(cdp_port)) if live_browser else None,
                sleep=sleep_fn or time.sleep,
                clock=monotonic_fn or time.monotonic,
            )
    finally:
        session.close()

    if account != "valid":
        # The scan may have finished just before the window closed.
        raw_cookies = cookie_reader(tuple(domains), browser=browser_name, profile_base_dir=profile_base_dir)
        cookies = isolated_browser.filter_cookies_by_domains(raw_cookies, tuple(domains))
        account = _yuanbao_account_state(_extract_yuanbao_cookie_bundle(cookies), account_check_fn)
    bundle = _extract_yuanbao_cookie_bundle(cookies)
    if account != "valid":
        return _yuanbao_not_signed_in(
            bundle, account, cookies=cookies, browser_name=browser_name, secret_name=secret_name, chosen=chosen,
        )

    return _save_yuanbao_bundle(
        bundle,
        cookies=cookies,
        browser_name=browser_name,
        source="isolated_browser_cdp",
        secret_store=secret_store,
        secret_store_root=secret_store_root,
        key_provider=key_provider,
        secret_name=secret_name,
        chosen=chosen,
        on_status=on_status,
    )


def load_weixin_yuanbao_cookies(
    *,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = WEIXIN_YUANBAO_SECRET_NAME,
) -> dict[str, str] | None:
    """Load the decrypted Yuanbao cookie bundle (``hy_token``, ``hy_user``, ``hy_source``) from ``SecretStore``."""
    store = secret_store or secure_store.SecretStore(
        secret_store_root or default_secret_store_root(),
        key_provider=key_provider,
    )
    raw = store.load_secret(secret_name)
    if raw is None:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, Mapping):
        return None
    result: dict[str, str] = {}
    nested = parsed.get("cookies")
    if isinstance(nested, Mapping):
        for key in ("hy_token", "hy_user", "hy_source"):
            val = nested.get(key)
            if isinstance(val, str) and val.strip():
                result[key] = val.strip()
    for key in ("hy_token", "hy_user", "hy_source"):
        val = parsed.get(key)
        if isinstance(val, str) and val.strip():
            result[key] = val.strip()
    if not result.get("hy_token"):
        return None
    return result


def weixin_env_cookies(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Yuanbao cookies from the environment. They override the saved ones."""
    source = os.environ if env is None else env
    names = {
        "hy_token": "LINKGET_YUANBAO_HY_TOKEN",
        "hy_user": "LINKGET_YUANBAO_HY_USER",
        "hy_source": "LINKGET_YUANBAO_HY_SOURCE",
    }
    values = {cookie: (source.get(name) or "").strip() for cookie, name in names.items()}
    return {cookie: value for cookie, value in values.items() if value}


def load_weixin_yuanbao_token(
    *,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = WEIXIN_YUANBAO_SECRET_NAME,
) -> str | None:
    """Load the decrypted Yuanbao ``hy_token`` from ``SecretStore``, or ``None`` if absent."""
    bundle = load_weixin_yuanbao_cookies(
        secret_store=secret_store,
        secret_store_root=secret_store_root,
        key_provider=key_provider,
        secret_name=secret_name,
    )
    return bundle.get("hy_token") if bundle else None


def validate_telegram_credentials(api_id: str | int, api_hash: str) -> tuple[int, str]:
    """Validate Telegram ``api_id`` (positive digits) and ``api_hash`` (32-char hex)."""
    if isinstance(api_id, bool):
        raise ValueError("Telegram api_id must be a positive integer (digits only).")
    if isinstance(api_id, int):
        if api_id <= 0:
            raise ValueError("Telegram api_id must be a positive integer (digits only).")
        parsed_id = api_id
    elif isinstance(api_id, str):
        cleaned_id = api_id.strip()
        if not _TELEGRAM_API_ID_RE.fullmatch(cleaned_id):
            raise ValueError("Telegram api_id must contain digits only (from https://my.telegram.org/apps).")
        parsed_id = int(cleaned_id)
        if parsed_id <= 0:
            raise ValueError("Telegram api_id must be a positive integer.")
    else:
        raise ValueError("Telegram api_id must be a positive integer (digits only).")

    if not isinstance(api_hash, str):
        raise ValueError("Telegram api_hash must be a 32-character hexadecimal string.")
    cleaned_hash = api_hash.strip()
    if not _TELEGRAM_API_HASH_RE.fullmatch(cleaned_hash):
        raise ValueError("Telegram api_hash must be exactly 32 hexadecimal characters (0-9, a-f).")
    return parsed_id, cleaned_hash.lower()


def save_telegram_credentials(
    api_id: str | int,
    api_hash: str,
    *,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = TELEGRAM_CREDS_SECRET_NAME,
) -> dict[str, Any]:
    """Validate and save Telegram ``api_id`` + ``api_hash`` encrypted in ``SecretStore``."""
    parsed_id, parsed_hash = validate_telegram_credentials(api_id, api_hash)
    store = secret_store or secure_store.SecretStore(
        secret_store_root or default_secret_store_root(),
        key_provider=key_provider,
    )
    payload = {
        "api_id": parsed_id,
        "api_hash": parsed_hash,
        "saved_at": int(time.time()),
    }
    stored_path = store.save_secret(secret_name, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    return {
        "ok": True,
        "api_id": parsed_id,
        "api_hash_masked": f"****{parsed_hash[-4:]}",
        "secret_name": secret_name,
        "stored_path": str(stored_path),
    }


def load_telegram_credentials(
    *,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = TELEGRAM_CREDS_SECRET_NAME,
) -> dict[str, Any] | None:
    """Load decrypted Telegram credentials from ``SecretStore``, or ``None`` if absent."""
    store = secret_store or secure_store.SecretStore(
        secret_store_root or default_secret_store_root(),
        key_provider=key_provider,
    )
    candidate_names = [secret_name]
    if secret_name == TELEGRAM_CREDS_SECRET_NAME:
        candidate_names.append("pan_telegram")
    for candidate in candidate_names:
        raw = store.load_secret(candidate)
        if raw is None:
            continue
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(parsed, Mapping):
            continue
        try:
            parsed_id, parsed_hash = validate_telegram_credentials(
                parsed.get("api_id"),  # type: ignore[arg-type]
                parsed.get("api_hash"),  # type: ignore[arg-type]
            )
        except ValueError:
            continue
        return {"api_id": parsed_id, "api_hash": parsed_hash}
    return None


def _parse_builtin_probe_result(raw: Mapping[str, Any] | str | None) -> bool:
    if raw is None:
        return False
    if isinstance(raw, Mapping):
        for key in (
            "telegram_builtin_credentials",
            "builtin_telegram_credentials",
            "has_builtin_credentials",
            "telegram_builtin",
        ):
            if raw.get(key) is True:
                return True
        tg_block = raw.get("telegram")
        if isinstance(tg_block, Mapping):
            for key in ("builtin_credentials", "has_builtin_credentials", "builtin"):
                if tg_block.get(key) is True:
                    return True
        return False
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return False
        try:
            parsed = json.loads(text)
            if isinstance(parsed, Mapping):
                return _parse_builtin_probe_result(parsed)
        except json.JSONDecodeError:
            pass
        return bool(
            re.search(
                r"(?i)\b(?:telegram_builtin_credentials|builtin_telegram_credentials|telegram_builtin|builtin_tg)\s*[:=]\s*(?:true|1|yes)\b",
                text,
            )
        )
    return False


def detect_pan_engine_telegram_builtin(
    *,
    binary_path: str | Path | None = None,
    probe_fn: Callable[[Path], Mapping[str, Any] | str | None] | None = None,
    env: Mapping[str, str] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Detect whether the local ``linkget-pan`` binary has build-time Telegram credentials.

    If built-in credentials are present, the Telegram wizard skips ``my.telegram.org``
    registration and routes the user straight to 0-step QR login.
    """
    env_map = os.environ if env is None else env
    env_flag = str(env_map.get("LINKGET_TG_BUILTIN_CREDENTIALS") or "").strip().lower()
    if env_flag in {"1", "true", "yes"}:
        return {
            "available": True,
            "binary_found": bool(binary_path and Path(binary_path).is_file()),
            "binary_path": str(binary_path) if binary_path else None,
            "skip_api_wizard": True,
            "source": "env_override",
        }

    resolved_bin: Path | None = None
    if binary_path is not None:
        candidate = Path(binary_path).expanduser()
        if candidate.is_file():
            resolved_bin = candidate
    else:
        default_bin = _default_pan_binary_path()
        if default_bin.is_file():
            resolved_bin = default_bin
        else:
            try:
                resolved_bin = pan_client.locate_pan_binary(auto_build=False)
            except pan_client.PanBinaryNotFoundError:
                pass

    if resolved_bin is None:
        return {
            "available": False,
            "binary_found": False,
            "binary_path": None,
            "skip_api_wizard": False,
            "source": "none",
        }

    has_builtin = False
    if probe_fn is not None:
        try:
            has_builtin = _parse_builtin_probe_result(probe_fn(resolved_bin))
        except Exception:
            has_builtin = False
    else:
        exec_fn = runner or subprocess.run
        try:
            proc = exec_fn(
                [str(resolved_bin), "--version"],
                capture_output=True,
                text=True,
                timeout=3.0,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
            has_builtin = _parse_builtin_probe_result(combined)
        except (OSError, subprocess.SubprocessError):
            has_builtin = False

    return {
        "available": has_builtin,
        "binary_found": True,
        "binary_path": str(resolved_bin),
        "skip_api_wizard": has_builtin,
        "source": "pan_engine_builtin" if has_builtin else "none",
    }


def validate_gdrive_client_json(
    path_or_data: str | Path | Mapping[str, Any],
    *,
    allow_loopback: bool = False,
) -> dict[str, Any]:
    """Validate a Google Desktop OAuth ``client_secret.json`` file or parsed dict."""
    warnings: list[str] = []
    if isinstance(path_or_data, Mapping):
        raw = dict(path_or_data)
        source_path: Path | None = None
    else:
        source_path = Path(path_or_data).expanduser()
        if source_path.is_symlink():
            raise ValueError("Refusing to read a symbolic link for OAuth client JSON.")
        if not source_path.is_file():
            raise FileNotFoundError(f"Google OAuth client JSON file not found: {source_path}")
        if source_path.stat().st_size > 1024 * 1024:
            raise ValueError("OAuth client JSON file is unexpectedly large (>1 MiB).")
        try:
            raw = json.loads(source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Invalid OAuth client JSON syntax: {error}") from None

    if not isinstance(raw, Mapping):
        raise ValueError("OAuth client JSON root must be a JSON object.")
    if "web" in raw and "installed" not in raw:
        raise ValueError(
            "This JSON is a 'Web application' OAuth client. Please create a 'Desktop app' "
            "OAuth Client ID in Google Cloud Console and download that JSON instead."
        )

    client_type = "installed" if isinstance(raw.get("installed"), Mapping) else "flat"
    node = raw.get("installed") if client_type == "installed" else raw
    if not isinstance(node, Mapping):
        raise ValueError("OAuth client JSON is missing the 'installed' desktop client object.")

    client_id = str(node.get("client_id") or "").strip()
    if not client_id or any(ord(ch) < 32 or ord(ch) == 127 for ch in client_id):
        raise ValueError("OAuth client JSON is missing a valid 'client_id'.")
    if not client_id.endswith(".apps.googleusercontent.com"):
        warnings.append(
            "client_id does not end with '.apps.googleusercontent.com'; double-check it came from Google Cloud Console."
        )

    raw_secret = node.get("client_secret")
    has_secret = isinstance(raw_secret, str) and bool(raw_secret.strip())
    if has_secret and any(ord(ch) < 32 or ord(ch) == 127 for ch in str(raw_secret)):
        raise ValueError("OAuth client_secret contains control characters.")

    auth_uri = gdrive_backup.validate_google_url(
        str(node.get("auth_uri") or gdrive_backup.DEFAULT_AUTH_URI),
        allowed_hosts=frozenset({"accounts.google.com"}),
        allow_loopback=allow_loopback,
    )
    token_uri = gdrive_backup.validate_google_url(
        str(node.get("token_uri") or gdrive_backup.DEFAULT_TOKEN_URI),
        allowed_hosts=frozenset({"oauth2.googleapis.com"}),
        allow_loopback=allow_loopback,
    )

    redirects: list[str] = []
    raw_redirects = node.get("redirect_uris")
    if isinstance(raw_redirects, list):
        for uri in raw_redirects:
            if isinstance(uri, str) and uri.strip():
                parsed = urlsplit(uri.strip())
                if parsed.scheme == "http" and (parsed.hostname or "").lower() in gdrive_backup.LOOPBACK_HOSTS:
                    redirects.append(uri.strip())
    if not redirects:
        redirects = ["http://127.0.0.1"]

    if source_path is not None:
        # Cross-check with gdrive_backup's canonical loader.
        gdrive_backup.load_oauth_client_config(source_path, allow_loopback=allow_loopback)

    return {
        "valid": True,
        "client_type": client_type,
        "client_id": client_id,
        "has_client_secret": has_secret,
        "auth_uri": auth_uri,
        "token_uri": token_uri,
        "redirect_uris": redirects,
        "warnings": warnings,
    }


def save_gdrive_token(
    token_payload: Mapping[str, Any],
    *,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = GDRIVE_TOKEN_SECRET_NAME,
) -> dict[str, Any]:
    """Encrypt and persist a Google Drive OAuth token payload in ``SecretStore``."""
    if not isinstance(token_payload, Mapping):
        raise ValueError("Google Drive token payload must be a mapping.")
    access_token = str(token_payload.get("access_token") or "").strip()
    if not access_token:
        raise ValueError("Google Drive token payload is missing 'access_token'.")
    sanitized_record = {
        "access_token": access_token,
        "refresh_token": str(token_payload.get("refresh_token") or "").strip() or None,
        "token_type": str(token_payload.get("token_type") or "Bearer"),
        "scope": str(token_payload.get("scope") or gdrive_backup.GDRIVE_SCOPE),
        "expires_at": token_payload.get("expires_at"),
        "saved_at": int(time.time()),
    }
    store = secret_store or secure_store.SecretStore(
        secret_store_root or default_secret_store_root(),
        key_provider=key_provider,
    )
    stored_path = store.save_secret(
        secret_name,
        json.dumps(sanitized_record, ensure_ascii=False).encode("utf-8"),
    )
    return {
        "ok": True,
        "secret_name": secret_name,
        "stored_path": str(stored_path),
        "scope": sanitized_record["scope"],
        "has_refresh_token": bool(sanitized_record["refresh_token"]),
    }


def load_gdrive_token(
    *,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    secret_name: str = GDRIVE_TOKEN_SECRET_NAME,
) -> dict[str, Any] | None:
    """Load decrypted Google Drive OAuth token payload from ``SecretStore``, or ``None`` if absent."""
    store = secret_store or secure_store.SecretStore(
        secret_store_root or default_secret_store_root(),
        key_provider=key_provider,
    )
    raw = store.load_secret(secret_name)
    if raw is None:
        return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return dict(parsed) if isinstance(parsed, Mapping) else None


_TOOL_SPECS: tuple[tuple[str, bool, LocalizedText, str], ...] = (
    (
        "ffmpeg",
        True,
        LocalizedText(zh="音视频无损封装、弹幕烧录与音频提取", en="Video/audio muxing, danmaku burn-in, audio extraction"),
        "brew install ffmpeg",
    ),
    (
        "yt-dlp",
        True,
        LocalizedText(zh="主流视频网站核心下载引擎", en="Core video & audio extractor"),
        "brew install yt-dlp",
    ),
    (
        "gallery-dl",
        False,
        LocalizedText(zh="X/Instagram/Pixiv 等高清图集抓取", en="High-res image galleries (X, Instagram, Pixiv)"),
        "brew install gallery-dl",
    ),
    (
        "deno",
        False,
        LocalizedText(zh="YouTube 等现代站点 JS 挑战运行时", en="JavaScript challenge runtime for YouTube/modern sites"),
        "brew install deno",
    ),
    (
        "go",
        False,
        LocalizedText(zh="按需编译网盘 / BT / Telegram 传输引擎", en="Build pan-engine for cloud drives, BitTorrent & Telegram"),
        "brew install go",
    ),
    (
        "swift",
        False,
        LocalizedText(zh="构建 macOS 菜单栏应用与实况照片配对", en="Build macOS Menu Bar app & native Live Photo pairing"),
        "xcode-select --install",
    ),
)


def detect_environment(
    *,
    which_fn: Callable[[str], str | None] | None = None,
    scutil_output: str | None = None,
    macos_proxy_reader: Callable[[], proxy_net.SystemProxyConfig] | None = None,
    env: Mapping[str, str] | None = None,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    pan_binary_path: str | Path | None = None,
    pan_builtin_probe_fn: Callable[[Path], Mapping[str, Any] | str | None] | None = None,
    preferences_fn: Callable[[], Mapping[str, Any]] | None = None,
    menubar_app_path: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect local tools, macOS system proxy, destination defaults, and account readiness offline."""
    resolver = which_fn or shutil.which
    env_map = os.environ if env is None else env
    prefs_loader = preferences_fn or accounts.preferences
    try:
        prefs = dict(prefs_loader() or {})
    except Exception:
        prefs = {}

    if macos_proxy_reader is not None:
        sys_proxy = macos_proxy_reader()
        proxy_reader = lambda: sys_proxy
    elif scutil_output is not None:
        sys_proxy = proxy_net.read_macos_system_proxy(scutil_output=scutil_output)
        proxy_reader = lambda: sys_proxy
    else:
        sys_proxy = proxy_net.read_macos_system_proxy()
        proxy_reader = lambda: sys_proxy

    effective_proxy = proxy_net.resolve_proxy(
        config_proxy=prefs.get("proxy") if isinstance(prefs.get("proxy"), str) else None,
        env=env_map,
        macos_proxy_reader=proxy_reader,
    )

    tools: dict[str, dict[str, Any]] = {}
    missing_required: list[str] = []
    for name, required, purpose, install_hint in _TOOL_SPECS:
        found = resolver(name)
        installed = bool(found)
        if required and not installed:
            missing_required.append(name)
        tools[name] = {
            "installed": installed,
            "path": found,
            "required": required,
            "purpose": purpose.to_dict(),
            "install_command": install_hint,
        }

    store = secret_store or secure_store.SecretStore(
        secret_store_root or default_secret_store_root(),
        key_provider=key_provider,
    )
    # list_secrets() inspects .lgk filenames only and never triggers a Keychain dialog.
    stored_secrets = set(store.list_secrets())

    def usable_secret(name: str) -> bool:
        return name in stored_secrets and accounts.rejected_state(store.root_dir / f"{name}.lgk") is None

    tg_builtin = detect_pan_engine_telegram_builtin(
        binary_path=pan_binary_path,
        probe_fn=pan_builtin_probe_fn,
        env=env_map,
    )
    # The first saved copy is the one downloads use, so only that one counts.
    bili_session = next(
        (store.root_dir / f"{name}.lgk" for name in accounts._secret_candidates("bilibili.com") if name in stored_secrets),
        accounts.path_for("bilibili.com"),
    )

    menubar_target = Path(menubar_app_path) if menubar_app_path is not None else _installed_app()
    gdrive_token_file = accounts.directory().parent / "gdrive" / "token.json"

    readiness: dict[str, dict[str, Any]] = {
        "weixin": {
            "ready": (
                usable_secret(WEIXIN_YUANBAO_SECRET_NAME)
                or bool(str(env_map.get("LINKGET_YUANBAO_HY_TOKEN") or "").strip())
            ),
            "quick_command": SETUP_GUIDES["weixin"].quick_command,
        },
        "bilibili": {
            "ready": bili_session.is_file() and accounts.rejected_state(bili_session) is None,
            "quick_command": SETUP_GUIDES["bilibili"].quick_command,
        },
        "telegram": {
            "ready": (tg_builtin["available"] or TELEGRAM_CREDS_SECRET_NAME in stored_secrets),
            "builtin_credentials": tg_builtin["available"],
            "skip_api_wizard": tg_builtin["skip_api_wizard"],
            "quick_command": "linkget tg login --qr" if tg_builtin["available"] else SETUP_GUIDES["telegram"].quick_command,
        },
        "gdrive": {
            "ready": (
                (usable_secret(GDRIVE_TOKEN_SECRET_NAME) if GDRIVE_TOKEN_SECRET_NAME in stored_secrets
                 else gdrive_token_file.is_file() and accounts.rejected_state(gdrive_token_file) is None)
                or bool(str(env_map.get("LINKGET_GDRIVE_ACCESS_TOKEN") or "").strip())
            ),
            "client_configured": bool(prefs.get("gdrive_client_secret")),
            "quick_command": SETUP_GUIDES["gdrive"].quick_command,
        },
        "pan": {
            "ready": bool(tg_builtin["binary_found"]),
            "binary_found": bool(tg_builtin["binary_found"]),
            "go_available": tools["go"]["installed"],
            "quick_command": "linkget pan login baidu" if tg_builtin["binary_found"] else pan_client.helper_setup_command(),
        },
        "menubar": {
            "ready": menubar_target.exists(),
            "installed_path": str(menubar_target) if menubar_target.exists() else None,
            "swift_available": tools["swift"]["installed"],
            "quick_command": f"open {shlex.quote(str(menubar_target))}" if menubar_target.exists() else SETUP_GUIDES["menubar"].quick_command,
        },
    }

    destination = prefs.get("destination")
    if not isinstance(destination, dict) or destination.get("mode") not in {"photos", "cwd", "folder"}:
        destination = {"mode": "photos" if sys.platform == "darwin" else "cwd"}

    return {
        "platform": sys.platform,
        "proxy": {
            "detected": bool(effective_proxy.url),
            "source": effective_proxy.source,
            "redacted_url": effective_proxy.redacted_url,
            "macos_system_proxy": {
                "http": proxy_net.redact_proxy_url(sys_proxy.http),
                "https": proxy_net.redact_proxy_url(sys_proxy.https),
                "socks": proxy_net.redact_proxy_url(sys_proxy.socks),
                "pac_url": proxy_net.redact_proxy_url(sys_proxy.pac_url),
            },
        },
        "tools": tools,
        "missing_required_tools": missing_required,
        "destination": destination,
        "accounts": readiness,
        "ready": len(missing_required) == 0,
    }


def _can_prompt(non_interactive: bool, as_json: bool, input_fn: Callable[[str], str] | None) -> bool:
    if non_interactive or as_json:
        return False
    if input_fn is not None:
        return True
    try:
        return bool(sys.stdin.isatty())
    except Exception:
        return False


def run_first_run_setup(
    *,
    lang: str = "zh",
    non_interactive: bool = False,
    as_json: bool = False,
    default_destination: str | None = None,
    folder_path: str | Path | None = None,
    input_fn: Callable[[str], str] | None = None,
    output_fn: Callable[[str], None] | None = None,
    apply_preferences: bool = True,
    set_preferences_fn: Callable[..., Any] | None = None,
    env_kwargs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run LinkGet's first-run onboarding wizard (never blocks when non-interactive or JSON)."""
    chosen = normalize_lang(lang)
    interactive = _can_prompt(non_interactive, as_json, input_fn)
    env_info = detect_environment(**dict(env_kwargs or {}))
    destination = dict(env_info["destination"])
    pref_writer = set_preferences_fn or accounts.set_preferences
    printer = output_fn or (lambda _line: None)
    actions_taken: list[str] = []

    if default_destination is not None:
        mode = default_destination.strip().lower()
        if mode == "photos":
            destination = {"mode": "photos"}
        elif mode == "folder":
            resolved = str(Path(folder_path or (Path.home() / "Downloads")).expanduser().resolve())
            destination = {"mode": "folder", "path": resolved}
        elif mode == "cwd":
            destination = {"mode": "cwd"}
        else:
            raise ValueError("default_destination must be 'photos', 'folder', or 'cwd'.")
        if apply_preferences:
            pref_writer(destination=destination, setup=True)
            actions_taken.append(f"saved_destination:{destination['mode']}")
    elif interactive:
        reader = input_fn or input
        printer(
            "欢迎使用 LinkGet！正在检测本机环境..."
            if chosen == "zh"
            else "Welcome to LinkGet! Checking your local environment..."
        )
        proxy_label = env_info["proxy"]["redacted_url"] or (
            "未检测到系统代理（访问海外站点时可开启代理或使用 --proxy）"
            if chosen == "zh"
            else "No system proxy detected (enable VPN/proxy or pass --proxy for overseas sites)"
        )
        printer(f"{'代理状态' if chosen == 'zh' else 'Proxy'}: {proxy_label}")
        prompt = (
            "选择默认保存位置：[1] macOS 照片图库（推荐） / [2] 本地文件夹（默认 ~/Downloads）[1]: "
            if chosen == "zh"
            else "Choose default destination: [1] macOS Photos (recommended) / [2] Local folder (default ~/Downloads) [1]: "
        )
        answer = (reader(prompt) or "").strip()
        if answer == "2" or answer.lower() == "folder":
            folder_prompt = (
                "输入默认保存文件夹路径 [~/Downloads]: "
                if chosen == "zh"
                else "Enter default download folder path [~/Downloads]: "
            )
            raw_folder = (reader(folder_prompt) or "").strip() or "~/Downloads"
            destination = {"mode": "folder", "path": str(Path(raw_folder).expanduser().resolve())}
        else:
            destination = {"mode": "photos"}
        if apply_preferences:
            pref_writer(destination=destination, setup=True)
            actions_taken.append(f"saved_destination:{destination['mode']}")

    recommended_actions: list[dict[str, Any]] = []
    for tool_name in env_info["missing_required_tools"]:
        install_cmd = env_info["tools"][tool_name]["install_command"]
        recommended_actions.append(
            {
                "code": f"install_{tool_name}",
                "priority": "required",
                "title": (
                    f"安装必需工具：{tool_name}" if chosen == "zh" else f"Install required tool: {tool_name}"
                ),
                "command": install_cmd,
            }
        )
    if not env_info["proxy"]["detected"]:
        recommended_actions.append(
            {
                "code": "proxy_hint",
                "priority": "optional",
                "title": (
                    "如需下载 YouTube/X/Telegram/Mega，请开启系统代理或在命令中添加 --proxy"
                    if chosen == "zh"
                    else "Enable macOS System Proxy or pass --proxy for YouTube/X/Telegram/Mega"
                ),
                "command": "linkget --proxy http://127.0.0.1:7890 <URL>",
            }
        )
    accounts_info = env_info["accounts"]
    app_adds_helper = not accounts_info["menubar"]["ready"] and accounts_info["pan"]["quick_command"] == "linkget install-menubar"
    for topic in SETUP_TOPICS:
        if topic == "pan" and app_adds_helper:
            continue  # The menubar action below installs the same app.
        if not accounts_info[topic]["ready"]:
            guide = SETUP_GUIDES[topic]
            recommended_actions.append(
                {
                    "code": f"setup_{topic}",
                    "priority": "optional",
                    "title": guide.title.get(chosen),
                    "command": accounts_info[topic]["quick_command"],
                }
            )

    return {
        "schema_version": agent_output.SCHEMA_VERSION,
        "ok": True,
        "command": "setup",
        "mode": "interactive" if interactive else "non_interactive",
        "lang": chosen,
        "ready": env_info["ready"],
        "destination": destination,
        "actions_taken": actions_taken,
        "environment": env_info,
        "recommended_actions": recommended_actions,
        "guides": list_setup_guides(lang=chosen),
    }


def run_feature_wizard(
    topic: str,
    *,
    lang: str = "zh",
    non_interactive: bool = False,
    as_json: bool = False,
    client_secret_path: str | Path | None = None,
    api_id: str | int | None = None,
    api_hash: str | None = None,
    browser: str = "auto",
    profile_base_dir: str | Path | None = None,
    secret_store: secure_store.SecretStore | None = None,
    secret_store_root: str | Path | None = None,
    key_provider: secure_store.KeyProvider | None = None,
    launch_fn: Callable[..., isolated_browser.BrowserSession] | None = None,
    read_cookies_fn: Callable[..., list[isolated_browser.BrowserCookie]] | None = None,
    pan_binary_path: str | Path | None = None,
    pan_builtin_probe_fn: Callable[[Path], Mapping[str, Any] | str | None] | None = None,
    input_fn: Callable[[str], str] | None = None,
    output_fn: Callable[[str], None] | None = None,
    set_preferences_fn: Callable[..., Any] | None = None,
    pkce_builder: Callable[[gdrive_backup.OAuthClientConfig], gdrive_backup.PkceAuthRequest] | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run a per-feature setup wizard for any of the 6 topics without blocking in non-interactive/JSON mode."""
    chosen = normalize_lang(lang)
    guide = get_setup_guide(topic)
    canonical = guide.topic
    interactive = _can_prompt(non_interactive, as_json, input_fn)
    printer = output_fn or (lambda _line: None)
    pref_writer = set_preferences_fn or accounts.set_preferences

    env_info = detect_environment(
        env=env,
        secret_store=secret_store,
        secret_store_root=secret_store_root,
        key_provider=key_provider,
        pan_binary_path=pan_binary_path,
        pan_builtin_probe_fn=pan_builtin_probe_fn,
    )
    readiness = env_info["accounts"][canonical]

    base: dict[str, Any] = {
        "schema_version": agent_output.SCHEMA_VERSION,
        "ok": True,
        "command": f"setup {canonical}",
        "topic": canonical,
        "mode": "interactive" if interactive else "non_interactive",
        "lang": chosen,
        "ready": readiness["ready"],
        "readiness": readiness,
        "guide": guide.to_dict(lang=chosen),
        "actions_taken": [],
        "next_command": readiness["quick_command"],
    }

    if canonical == "weixin":
        if interactive or (launch_fn is not None and not non_interactive):
            login_res = login_weixin_yuanbao_browser(
                browser=browser,
                profile_base_dir=profile_base_dir,
                secret_store=secret_store,
                secret_store_root=secret_store_root,
                key_provider=key_provider,
                lang=chosen,
                launch_fn=launch_fn,
                read_cookies_fn=read_cookies_fn,
                on_status=printer,
            )
            base["ok"] = login_res.ok
            base["ready"] = login_res.ok
            base["login_result"] = login_res.to_dict()
            if login_res.ok:
                base["actions_taken"].append("saved_weixin_hy_token_encrypted")
                base["next_command"] = "linkget <WEIXIN_CHANNELS_URL>"
        return base

    if canonical == "telegram":
        builtin = detect_pan_engine_telegram_builtin(
            binary_path=pan_binary_path,
            probe_fn=pan_builtin_probe_fn,
            env=env,
        )
        base["builtin_credentials"] = builtin
        if builtin["available"]:
            base["ready"] = True
            base["skip_api_wizard"] = True
            base["message"] = (
                "检测到 pan-engine 已内置编译期 Telegram 凭据，无需手动申请 api_id，可直接扫码登录！"
                if chosen == "zh"
                else "Built-in Telegram credentials detected in pan-engine — skip API registration and go straight to QR login!"
            )
            base["next_command"] = "linkget tg login --qr"
            return base

        base["skip_api_wizard"] = False
        provided_id = api_id
        provided_hash = api_hash
        if (provided_id is None or provided_hash is None) and interactive:
            reader = input_fn or input
            printer(render_setup_guide_text("telegram", lang=chosen))
            provided_id = (reader("请输入 App api_id（纯数字）: " if chosen == "zh" else "Enter App api_id (digits): ") or "").strip()
            provided_hash = (reader("请输入 App api_hash（32 位十六进制）: " if chosen == "zh" else "Enter App api_hash (32-char hex): ") or "").strip()

        if provided_id is not None and provided_hash is not None:
            saved = save_telegram_credentials(
                provided_id,
                provided_hash,
                secret_store=secret_store,
                secret_store_root=secret_store_root,
                key_provider=key_provider,
            )
            base["ready"] = True
            base["credentials_saved"] = saved
            base["actions_taken"].append("saved_telegram_credentials_encrypted")
            base["next_command"] = "linkget tg login --qr"
        return base

    if canonical == "gdrive":
        chosen_client_path = client_secret_path
        if chosen_client_path is None and interactive:
            reader = input_fn or input
            printer(render_setup_guide_text("gdrive", lang=chosen))
            raw_path = (
                reader(
                    "请输入下载的 Google Desktop client_secret.json 路径（留空仅查看指南）: "
                    if chosen == "zh"
                    else "Enter path to downloaded Google Desktop client_secret.json (blank to skip): "
                )
                or ""
            ).strip()
            if raw_path:
                chosen_client_path = Path(raw_path)

        if chosen_client_path is not None:
            raw_client_path = Path(chosen_client_path).expanduser()
            validation = validate_gdrive_client_json(raw_client_path)
            resolved_path = raw_client_path.resolve()
            cfg = gdrive_backup.load_oauth_client_config(resolved_path)
            pkce_fn = pkce_builder or gdrive_backup.build_pkce_auth_request
            pkce = pkce_fn(cfg)
            pref_writer(gdrive_client_secret=str(resolved_path))
            base["client_validation"] = validation
            base["authorization_url"] = pkce.auth_url
            base["scope"] = gdrive_backup.GDRIVE_SCOPE
            base["actions_taken"].append("validated_gdrive_client_json")
            base["next_command"] = f"linkget cloud setup --client-secret {resolved_path}"
        return base

    if canonical == "bilibili":
        base["next_command"] = "linkget auth bilibili --qr"
        return base

    if canonical == "pan":
        base["next_command"] = readiness["quick_command"]
        return base

    if canonical == "menubar":
        base["next_command"] = readiness["quick_command"]
        return base

    return base


@dataclass(frozen=True)
class HumanDiagnosis:
    """Plain-language, credential-safe diagnosis for an error or failure category."""

    code: str
    title: str
    plain_reason: str
    steps: list[str]
    suggested_command: str | None
    docs_url: str | None
    retryable: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "title": self.title,
            "plain_reason": self.plain_reason,
            "steps": list(self.steps),
            "suggested_command": self.suggested_command,
            "docs_url": self.docs_url,
            "retryable": self.retryable,
        }


def _host_from_url(url: str | None) -> str:
    if not isinstance(url, str) or not url.strip():
        return ""
    try:
        return (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return ""


def _host_matches(host: str, candidates: Sequence[str] | frozenset[str]) -> bool:
    if not host:
        return False
    for domain in candidates:
        if host == domain or host.endswith("." + domain):
            return True
    return False


def _infer_auth_site(url: str | None, text: str) -> str | None:
    host = _host_from_url(url)
    for domain, site in _SITE_HOST_TO_AUTH.items():
        if host == domain or host.endswith("." + domain):
            return site
    lowered = text.lower()
    for domain, site in _SITE_HOST_TO_AUTH.items():
        if domain in lowered:
            return site
    return None


def _detect_missing_tool_name(text: str) -> str | None:
    lowered = text.lower()
    if "linkget-pan" in lowered or "panbinarynotfounderror" in lowered or "pan-engine binary" in lowered:
        return "linkget-pan"
    for tool in ("ffmpeg", "ffprobe", "yt-dlp", "gallery-dl", "exiftool", "deno", "swiftc", "swift", "go"):
        if re.search(rf"(?<![a-z0-9_-]){re.escape(tool)}(?![a-z0-9_-])", lowered):
            return tool
    return None


def _make_diagnosis(
    *,
    code: str,
    title: LocalizedText,
    plain_reason: LocalizedText,
    steps: Sequence[LocalizedText],
    suggested_command: str | None,
    docs_url: str | None,
    retryable: bool,
    lang: str,
) -> HumanDiagnosis:
    chosen = normalize_lang(lang)
    return HumanDiagnosis(
        code=code,
        title=redact_sensitive_text(title.get(chosen)),
        plain_reason=redact_sensitive_text(plain_reason.get(chosen)),
        steps=[redact_sensitive_text(step.get(chosen)) for step in steps],
        suggested_command=redact_sensitive_text(suggested_command) if suggested_command else None,
        docs_url=docs_url,
        retryable=bool(retryable),
    )


def explain_error_for_human(
    error_or_category: BaseException | failures.Failure | str,
    *,
    url: str | None = None,
    lang: str = "zh",
) -> HumanDiagnosis:
    """Translate an exception, Failure, category code, or error string into plain-language guidance.

    Always redacts tokens, cookies, API hashes, and credentials before returning.
    """
    chosen = normalize_lang(lang)
    host = _host_from_url(url)

    # Extract raw classification signals safely without ever echoing raw secrets.
    category_hint = ""
    raw_text = ""
    exc_type_name = ""
    errno_val: int | None = None

    if isinstance(error_or_category, failures.Failure):
        category_hint = error_or_category.category.strip().lower()
        raw_text = f"{error_or_category.category} {error_or_category.label} {error_or_category.message}"
    elif isinstance(error_or_category, BaseException):
        exc_type_name = type(error_or_category).__name__
        raw_text = f"{exc_type_name}: {error_or_category}"
        if isinstance(error_or_category, OSError):
            errno_val = error_or_category.errno
        classified = failures.classify(error_or_category)
        category_hint = classified.category.strip().lower()
    else:
        raw_text = str(error_or_category or "")
        stripped = raw_text.strip().lower()
        if stripped in DIAGNOSIS_CODES:
            category_hint = stripped
        else:
            classified = failures.classify(raw_text)
            category_hint = classified.category.strip().lower()

    safe_text = redact_sensitive_text(raw_text)
    lowered = safe_text.lower()

    # 1. Explicit exact diagnosis code or Photos verification pending
    if (
        category_hint in {"photos_copy_items_unchecked", "photos_verification_pending"}
        or isinstance(error_or_category, failures.PhotosVerificationPending)
        or "copy items to the photos library" in lowered
        or "managed-copy verification is pending" in lowered
        or "将项目拷贝到“照片”图库" in raw_text
    ):
        return _make_diagnosis(
            code="photos_copy_items_unchecked",
            title=LocalizedText(
                zh="macOS「照片」未开启“拷贝项目到照片图库”",
                en="macOS Photos 'Copy items to the Photos library' is unchecked",
            ),
            plain_reason=LocalizedText(
                zh="LinkGet 已安全下载原文件，但检测到 macOS「照片」没有把文件托管拷贝进图库，因此保留了临时原件以防误删丢失。",
                en="LinkGet downloaded your media safely, but macOS Photos did not copy it into the managed library. Staged originals were kept so nothing is lost.",
            ),
            steps=(
                LocalizedText(
                    zh="打开 macOS「照片」App → 菜单栏「照片 → 设置（⌘,）→ 通用」。",
                    en="Open macOS Photos → Settings (⌘,) → General.",
                ),
                LocalizedText(
                    zh="勾选「导入：将项目拷贝到“照片”图库」。",
                    en="Check 'Importing: Copy items to the Photos library'.",
                ),
                LocalizedText(
                    zh="回到终端运行恢复命令重新完成导入（原文件仍在，无需重下）。",
                    en="Re-run recovery to finish importing (originals are preserved; no re-download needed).",
                ),
            ),
            suggested_command="linkget recover",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 2. Photos library unavailable / multiple libraries / automation permission
    if (
        category_hint == "photos_library_unavailable"
        or "open photos library" in lowered
        or "photos library is unavailable" in lowered
        or "single open photos library" in lowered
    ):
        return _make_diagnosis(
            code="photos_library_unavailable",
            title=LocalizedText(
                zh="无法访问当前打开的 macOS「照片」图库",
                en="macOS Photos library is unavailable",
            ),
            plain_reason=LocalizedText(
                zh="「照片」App 尚未启动、没有选中主图库，或系统未授予终端自动化访问权限。已下载的原文件已完整保留。",
                en="The Photos app is closed, has no system library open, or lacks Automation permission. Your downloaded files were preserved.",
            ),
            steps=(
                LocalizedText(
                    zh="先手动打开一次 macOS「照片」App，确认图库可以正常浏览。",
                    en="Open the macOS Photos app once and verify your library loads.",
                ),
                LocalizedText(
                    zh="检查「系统设置 → 隐私与安全性 → 自动化」中是否允许终端控制「照片」。",
                    en="Check System Settings → Privacy & Security → Automation to allow your terminal to control Photos.",
                ),
                LocalizedText(
                    zh="也可以改为直接保存到本地文件夹：`linkget config --folder ~/Downloads`。",
                    en="Or switch your default destination to a local folder: `linkget config --folder ~/Downloads`.",
                ),
            ),
            suggested_command="linkget config --folder ~/Downloads",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 3. Telegram private 1:1 DM policy refusal
    if (
        category_hint == "telegram_private_dm_refused"
        or "private 1:1 telegram dms are refused" in lowered
        or ("private_dm" in lowered and ("telegram" in lowered or "tg" in lowered or "-32005" in lowered))
        or "tg://user" in lowered
    ):
        return _make_diagnosis(
            code="telegram_private_dm_refused",
            title=LocalizedText(
                zh="出于隐私保护，LinkGet 拒绝访问 Telegram 1 对 1 私人聊天",
                en="Telegram 1:1 private DMs are refused for privacy",
            ),
            plain_reason=LocalizedText(
                zh="LinkGet 遵循严格的只读隐私边界：只支持 Telegram 频道、群组、Bot 和你自己的 Saved Messages（收藏夹），不会读取任何私人好友聊天。",
                en="By design, LinkGet only reads Telegram channels, groups, bots, and your Saved Messages — it strictly refuses 1:1 private friend chats.",
            ),
            steps=(
                LocalizedText(
                    zh="如需保存私人聊天里的文件，请先在 Telegram 里把它转发到你自己的「Saved Messages（收藏夹）」。",
                    en="To download a file from a private chat, forward it to your own 'Saved Messages' in Telegram first.",
                ),
                LocalizedText(
                    zh="然后用 `linkget tg scan saved` 扫描并下载即可。",
                    en="Then scan and download from Saved Messages with `linkget tg scan saved`.",
                ),
            ),
            suggested_command="linkget tg scan saved",
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 3a. Baidu would not copy the shared file into the user's own drive, the first step for most accounts.
    # Its reply can hold any words, so this comes before the checks that look for one.
    if category_hint == "baidu_drive_full" or "netdisk is out of space" in lowered:
        return _make_diagnosis(
            code="baidu_drive_full",
            title=LocalizedText(zh="你的百度网盘空间不够", en="Your Baidu Netdisk is full"),
            plain_reason=LocalizedText(
                zh="普通账号下载分享的文件时，要先把它临时存到自己的网盘，现在剩余空间放不下。下载结束后会自动删掉这份临时文件。",
                en="Without SVIP, a shared file is first copied to your own drive, and there is not enough room. The copy is deleted after the download.",
            ),
            steps=(
                LocalizedText(
                    zh="在百度网盘里删掉一些文件，并清空回收站。",
                    en="Delete some files in Baidu Netdisk and empty its recycle bin.",
                ),
                LocalizedText(zh="然后重试。", en="Then try again."),
            ),
            suggested_command="linkget pan get <URL>",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )
    if category_hint == "baidu_copy_refused" or "refused to copy the shared file" in lowered:
        said = failures.redact(error_or_category).partition("your drive ")[2].strip()
        return _make_diagnosis(
            code="baidu_copy_refused",
            title=LocalizedText(zh="百度网盘不让转存这个文件", en="Baidu Netdisk refused to copy this file"),
            plain_reason=LocalizedText(
                zh="普通账号下载分享的文件时，要先把它临时存到自己的网盘，百度拒绝了这一步。" + (f"百度的回复：{said}" if said else ""),
                en="Without SVIP, a shared file is first copied to your own drive, and Baidu refused that step." + (f" Baidu's reply: {said}" if said else ""),
            ),
            steps=(
                LocalizedText(zh="过几分钟再试一次。", en="Try again in a few minutes."),
                LocalizedText(
                    zh="还是不行，就在浏览器里打开这个分享，看看能不能手动保存到网盘。",
                    en="If it still fails, open the share in a browser and check whether you can save it to your drive there.",
                ),
            ),
            suggested_command="linkget pan get <URL>",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 4. Telegram FLOOD_WAIT / Too many attempts
    flood_match = _FLOOD_WAIT_RE.search(safe_text)
    if (
        category_hint == "telegram_flood_wait"
        or flood_match is not None
        or "too many attempts" in lowered
        or "phone_number_flood" in lowered
    ):
        wait_secs = flood_match.group(1) if flood_match else None
        wait_zh = f"大约 {wait_secs} 秒" if wait_secs else "几分钟"
        wait_en = f"about {wait_secs} seconds" if wait_secs else "a few minutes"
        return _make_diagnosis(
            code="telegram_flood_wait",
            title=LocalizedText(
                zh="Telegram 触发临时限流（请求过于频繁）",
                en="Telegram temporary rate limit (FLOOD_WAIT / Too many attempts)",
            ),
            plain_reason=LocalizedText(
                zh=f"Telegram 服务器要求暂停请求 {wait_zh}，通常是短时间内多次请求验证码或高频拉取消息导致的。",
                en=f"Telegram asked this client to pause for {wait_en} due to frequent login or download requests.",
            ),
            steps=(
                LocalizedText(
                    zh=f"请先耐心等待 {wait_zh}，期间不要重复点击登录或发验证码。",
                    en=f"Wait {wait_en} without retrying login or requesting another code.",
                ),
                LocalizedText(
                    zh="优先使用二维码登录（`linkget tg login --qr`），比短信/手机号登录更不容易触发限流。",
                    en="Prefer QR login (`linkget tg login --qr`), which rarely triggers phone flood limits.",
                ),
                LocalizedText(
                    zh="已下载的数据分片会自动保留，等待结束后重新运行原命令即可续传。",
                    en="Partial downloads are preserved automatically — re-run your command after waiting to resume.",
                ),
            ),
            suggested_command="linkget tg login --qr",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 5. Telegram missing/invalid API credentials
    if (
        category_hint == "telegram_api_credentials_missing"
        or "api_id and api_hash are required" in lowered
        or "api_id_invalid" in lowered
        or "api_id_published_flood" in lowered
        or ("telegram" in lowered and ("api_id" in lowered or "api_hash" in lowered))
    ):
        return _make_diagnosis(
            code="telegram_api_credentials_missing",
            title=LocalizedText(
                zh="缺少或无效的 Telegram API 凭据（api_id / api_hash）",
                en="Missing or invalid Telegram API credentials (api_id / api_hash)",
            ),
            plain_reason=LocalizedText(
                zh="当前 pan-engine 没有内置 Telegram 应用凭据，或已填的 api_id / api_hash 格式不正确。",
                en="Your pan-engine binary does not have built-in Telegram credentials, or the saved api_id / api_hash is invalid.",
            ),
            steps=(
                LocalizedText(
                    zh="运行 `linkget setup telegram`，按白话向导打开 https://my.telegram.org/apps 获取 api_id 和 api_hash。",
                    en="Run `linkget setup telegram` and follow the guided steps at https://my.telegram.org/apps.",
                ),
                LocalizedText(
                    zh="注意：验证码发到 Telegram App 聊天里（不是短信），App title 不能包含 'Telegram'。",
                    en="Remember: the verification code arrives inside the Telegram app (not SMS), and App title cannot contain 'Telegram'.",
                ),
            ),
            suggested_command="linkget setup telegram",
            docs_url=TELEGRAM_APPS_URL,
            retryable=False,
            lang=chosen,
        )

    # 6. WeChat Channels / Yuanbao hy_token expired vs missing
    is_weixin = (
        _host_matches(host, ("weixin.qq.com", "channels.weixin.qq.com", "yuanbao.tencent.com"))
        or "yuanbao" in lowered
        or "hy_token" in lowered
        or "weixin" in lowered
        or "channelsauthrequirederror" in lowered
    )
    if category_hint == "weixin_hy_token_expired" or (
        is_weixin
        and any(tok in lowered for tok in ("expired", "invalid token", "401", "403", "失效", "过期"))
    ):
        return _make_diagnosis(
            code="weixin_hy_token_expired",
            title=LocalizedText(
                zh="腾讯元宝登录态（hy_token）已过期",
                en="Tencent Yuanbao session (hy_token) has expired",
            ),
            plain_reason=LocalizedText(
                zh="此前保存的微信视频号解析凭据已失效，需要重新微信扫码刷新（无需按 F12）。",
                en="Your previously captured Yuanbao hy_token has expired and needs a quick WeChat QR refresh (zero F12).",
            ),
            steps=(
                LocalizedText(
                    zh="运行 `linkget setup weixin`，在弹出的窗口用微信扫码登录腾讯元宝后关闭窗口。",
                    en="Run `linkget setup weixin`, scan the WeChat QR code in the popup window, then close it.",
                ),
                LocalizedText(
                    zh="LinkGet 会自动更新并加密保存新的 hy_token，之后重试下载即可。",
                    en="LinkGet refreshes and Keychain-encrypts the new hy_token automatically, then retry your download.",
                ),
            ),
            suggested_command="linkget setup weixin",
            docs_url=YUANBAO_LOGIN_URL,
            retryable=False,
            lang=chosen,
        )

    if (
        category_hint == "weixin_hy_token_missing"
        or isinstance(error_or_category, weixin_channels.ChannelsAuthRequiredError)
        or (is_weixin and any(tok in lowered for tok in ("missing", "required", "login", "auth", "未登录", "hy_token")))
    ):
        return _make_diagnosis(
            code="weixin_hy_token_missing",
            title=LocalizedText(
                zh="微信视频号需要先完成腾讯元宝一键扫码登录",
                en="WeChat Channels needs a 1-click Tencent Yuanbao QR login",
            ),
            plain_reason=LocalizedText(
                zh="下载微信视频号需要腾讯元宝的 `hy_token` 登录态。你完全不需要按 F12 找 Cookie，LinkGet 可以自动捕获并加密保存。",
                en="Downloading WeChat Channels requires a Tencent Yuanbao `hy_token`. No F12 cookie hunting needed — LinkGet captures and Keychain-encrypts it for you.",
            ),
            steps=(
                LocalizedText(
                    zh="运行 `linkget setup weixin`，等待弹出独立浏览器窗口。",
                    en="Run `linkget setup weixin` to open the isolated Yuanbao login window.",
                ),
                LocalizedText(
                    zh="用手机微信扫码登录腾讯元宝，进入主界面后直接关闭该窗口。",
                    en="Scan the WeChat QR code, wait for the Yuanbao home page, then close the window.",
                ),
                LocalizedText(
                    zh="重新粘贴微信视频号链接下载。",
                    en="Retry your WeChat Channels download.",
                ),
            ),
            suggested_command="linkget setup weixin",
            docs_url=YUANBAO_LOGIN_URL,
            retryable=False,
            lang=chosen,
        )

    # 7. Bilibili 4K / HDR / Dolby / VIP / private favorites
    is_bili = _host_matches(host, ("bilibili.com", "b23.tv")) or "bilibili" in lowered or "bili" in lowered
    if category_hint == "bilibili_vip_or_4k_login" or (
        is_bili
        and any(
            tok in lowered
            for tok in ("4k", "hdr", "dolby", "1080p60", "vip", "大会员", "sessdata", "-101", "-10403", "login", "登录", "private", "收藏夹")
        )
    ):
        return _make_diagnosis(
            code="bilibili_vip_or_4k_login",
            title=LocalizedText(
                zh="B 站高画质（4K / HDR / 杜比）或私有内容需要扫码登录",
                en="Bilibili 4K / HDR / Dolby or private content requires sign-in",
            ),
            plain_reason=LocalizedText(
                zh="B 站要求登录后才能获取 1080P60+、4K、HDR、杜比视界（需大会员账号）以及私有收藏夹内容。",
                en="Bilibili requires a signed-in account for 1080p60+, 4K, HDR, Dolby Vision (VIP required), and private favorites.",
            ),
            steps=(
                LocalizedText(
                    zh="运行 `linkget auth bilibili --qr`，用手机 B 站扫码 15 秒完成登录。",
                    en="Run `linkget auth bilibili --qr` and scan with the Bilibili app (~15 seconds).",
                ),
                LocalizedText(
                    zh="手机端提示「云视听小电视」为官方 TV 端登录正常现象，点击确认即可（有效期约 180 天）。",
                    en="Tap Confirm on the '云视听小电视' prompt (normal official TV QR login, valid ~180 days).",
                ),
                LocalizedText(
                    zh="如果账号本身不是大会员，可改用 `--quality 1080p` 下载最高免费画质。",
                    en="Without a VIP account, pass `--quality 1080p` for the highest free tier.",
                ),
            ),
            suggested_command="linkget auth bilibili --qr",
            docs_url="https://www.bilibili.com",
            retryable=False,
            lang=chosen,
        )

    # 8. Douyin rate-limit / slider captcha
    is_douyin = _host_matches(host, ("douyin.com", "iesdouyin.com")) or "douyin" in lowered or "iesdouyin" in lowered
    if category_hint == "douyin_rate_limit_captcha" or (
        is_douyin
        and any(
            tok in lowered
            for tok in ("captcha", "verify", "slider", "滑块", "验证", "rate", "429", "频繁", "fresh cookies", "blocked", "风控")
        )
    ):
        return _make_diagnosis(
            code="douyin_rate_limit_captcha",
            title=LocalizedText(
                zh="抖音触发访问频率限制或滑块验证",
                en="Douyin rate limit or verification challenge triggered",
            ),
            plain_reason=LocalizedText(
                zh="抖音对未登录或高频请求会弹出人机滑块验证，导致临时无法直接解析视频。",
                en="Douyin temporarily challenged this request with a slider/anti-bot check or rate limit.",
            ),
            steps=(
                LocalizedText(
                    zh="先在浏览器中打开一次该抖音链接，如有滑块验证请手动滑过。",
                    en="Open the Douyin link once in your browser and complete any slider verification.",
                ),
                LocalizedText(
                    zh="稍等 30–60 秒后重试；若频繁出现，运行 `linkget auth douyin` 关联你的登录态。",
                    en="Wait 30–60 seconds and retry; if it keeps happening, run `linkget auth douyin` to save a verified session.",
                ),
            ),
            suggested_command="linkget auth douyin",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 9. DRM encrypted video
    if category_hint == "drm_encrypted_video" or any(
        tok in lowered for tok in ("drm protected", "widevine", "fairplay", "playready", "encrypted with drm", "is drm", "cenc")
    ):
        return _make_diagnosis(
            code="drm_encrypted_video",
            title=LocalizedText(
                zh="该视频受 DRM 数字版权加密保护，无法下载",
                en="This video is DRM-protected and cannot be downloaded",
            ),
            plain_reason=LocalizedText(
                zh="视频流使用了 Widevine / FairPlay 等硬件级版权加密，LinkGet 遵循合规原则且技术上无法直接解密 DRM 内容。",
                en="The stream uses hardware DRM (Widevine/FairPlay/PlayReady). LinkGet cannot and does not bypass DRM protection.",
            ),
            steps=(
                LocalizedText(
                    zh="请改用该平台官方 App 内置的离线缓存功能。",
                    en="Use the platform's official app for offline playback.",
                ),
                LocalizedText(
                    zh="如果你只需保存同页面的普通预告片或图文简介，可尝试复制公开预览链接。",
                    en="If you only need a public trailer or page notes, try the public preview link instead.",
                ),
            ),
            suggested_command=None,
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 10. Google Drive 403 access_denied (Test Users missing)
    is_gdrive = (
        _host_matches(host, ("accounts.google.com", "googleapis.com", "drive.google.com"))
        or "gdrive" in lowered
        or "google drive" in lowered
        or "googleusercontent" in lowered
        or isinstance(error_or_category, gdrive_backup.GDriveError)
    )
    if category_hint == "gdrive_test_user_blocked" or (
        ("access_denied" in lowered and (is_gdrive or "google" in lowered or "test user" in lowered or "verification" in lowered))
        or "has not completed the google verification" in lowered
        or "app has not been verified" in lowered
    ):
        return _make_diagnosis(
            code="gdrive_test_user_blocked",
            title=LocalizedText(
                zh="Google Drive 拦截登录：尚未把你的 Gmail 加入「Test users」",
                en="Google blocked Drive sign-in: your Gmail is missing from Test users",
            ),
            plain_reason=LocalizedText(
                zh="在 Google Cloud 测试模式下，只有被明确加入「Test users（测试用户）」列表的 Gmail 账号才能完成 OAuth 授权。",
                en="In Google Cloud Testing mode, only Gmail addresses explicitly listed under 'Test users' are allowed to sign in.",
            ),
            steps=(
                LocalizedText(
                    zh="打开 https://console.cloud.google.com/ → APIs & Services → OAuth consent screen。",
                    en="Open https://console.cloud.google.com/ → APIs & Services → OAuth consent screen.",
                ),
                LocalizedText(
                    zh="在「Test users（测试用户）」区域点击 Add users，把你正在登录的 Gmail 邮箱添加进去并保存。",
                    en="Under 'Test users', click Add users, add your own Gmail address, and save.",
                ),
                LocalizedText(
                    zh="回到终端重新运行 `linkget setup gdrive` 完成授权。",
                    en="Re-run `linkget setup gdrive` to complete authorization.",
                ),
            ),
            suggested_command="linkget setup gdrive",
            docs_url=GOOGLE_CLOUD_CONSOLE_URL,
            retryable=False,
            lang=chosen,
        )

    # 11. Google Drive auth missing or expired
    if (
        category_hint == "gdrive_auth_missing_or_expired"
        or isinstance(error_or_category, gdrive_backup.GDriveAuthError)
        or (is_gdrive and any(tok in lowered for tok in ("not authenticated", "invalid_grant", "401", "token", "unauthorized", "expired")))
    ):
        return _make_diagnosis(
            code="gdrive_auth_missing_or_expired",
            title=LocalizedText(
                zh="Google Drive 未授权或登录令牌已过期",
                en="Google Drive is not authorized or token expired",
            ),
            plain_reason=LocalizedText(
                zh="尚未完成 Google Drive 授权，或测试模式的刷新令牌已满 7 天自动过期。",
                en="Google Drive has not been authorized yet, or the Testing-mode refresh token expired after 7 days.",
            ),
            steps=(
                LocalizedText(
                    zh="运行 `linkget setup gdrive` 查看 6 步白话向导并重新完成本地 PKCE 浏览器授权。",
                    en="Run `linkget setup gdrive` to follow the 6-step guide and re-authorize via local PKCE.",
                ),
                LocalizedText(
                    zh="若已有 client_secret.json，可直接执行 `linkget cloud setup --client-secret /path/to/client_secret.json`。",
                    en="If you already have client_secret.json, run `linkget cloud setup --client-secret /path/to/client_secret.json`.",
                ),
            ),
            suggested_command="linkget setup gdrive",
            docs_url=GOOGLE_CLOUD_CONSOLE_URL,
            retryable=False,
            lang=chosen,
        )

    # 12. Cloud drive passcode required / wrong
    if (
        category_hint == "pan_passcode_required"
        or "panpasscoderequirederror" in lowered
        or "-32004" in lowered
        or "提取码" in raw_text
        or ("passcode" in lowered and any(tok in lowered for tok in ("required", "invalid", "wrong", "missing")))
    ):
        return _make_diagnosis(
            code="pan_passcode_required",
            title=LocalizedText(
                zh="网盘分享链接需要提取码（或提取码有误）",
                en="Cloud share link requires a valid passcode",
            ),
            plain_reason=LocalizedText(
                zh="该网盘分享设置了 4 位提取码，当前命令里没有提供或提取码不匹配。",
                en="This cloud share is protected by an extraction passcode that was missing or incorrect.",
            ),
            steps=(
                LocalizedText(
                    zh="复制完整分享口令（含提取码）直接粘贴，或在命令中显式加上 `--passcode XXXX`。",
                    en="Paste the full share text including the passcode, or pass `--passcode XXXX` explicitly.",
                ),
                LocalizedText(
                    zh="检查提取码是否区分大小写或多了空格。",
                    en="Double-check the passcode for typos or extra spaces.",
                ),
            ),
            suggested_command='linkget pan get "<URL>" --passcode <CODE>',
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 13. Baidu Netdisk captcha / SVIP throttling / auth
    is_baidu = _host_matches(host, ("pan.baidu.com", "yun.baidu.com")) or "baidu" in lowered or "bduss" in lowered
    if category_hint == "baidu_captcha_or_svip_slow" or (
        is_baidu
        and any(
            tok in lowered
            for tok in ("captcha", "vcode", "-20", "-6", "svip", "slow", "限速", "验证码", "throttle", "rate", "403")
        )
    ):
        return _make_diagnosis(
            code="baidu_captcha_or_svip_slow",
            title=LocalizedText(
                zh="百度网盘触发验证码、登录失效或非 SVIP 限速",
                en="Baidu Netdisk captcha, session check, or non-SVIP speed limit",
            ),
            plain_reason=LocalizedText(
                zh="百度网盘可能要求刷新扫码登录、临时触发图形验证码，或对普通非 SVIP 账号限制单线程下载速度。",
                en="Baidu Netdisk requested a captcha/fresh sign-in, or is throttling download speed for non-SVIP accounts.",
            ),
            steps=(
                LocalizedText(
                    zh="运行 `linkget pan login baidu` 重新扫码刷新百度网盘登录态。",
                    en="Run `linkget pan login baidu` to refresh your Baidu Netdisk session via QR scan.",
                ),
                LocalizedText(
                    zh="若触发图形验证码（vcode），稍等 1–2 分钟后重试，避免同时并发过多大文件。",
                    en="If a captcha (vcode) triggered, wait 1–2 minutes and avoid launching many large transfers at once.",
                ),
                LocalizedText(
                    zh="如仅是下载慢，属于普通账号官方限速，登录 SVIP 账号可自动启用高速直链。",
                    en="If downloads are merely slow, Baidu throttles free accounts; signing into an SVIP account unlocks high-speed direct links.",
                ),
            ),
            suggested_command="linkget pan login baidu",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 14. Proxy / GFW timeout on overseas sites
    is_overseas = _host_matches(host, _OVERSEAS_HOSTS) or any(
        d in lowered
        for d in ("youtube", "youtu.be", "x.com", "twitter", "t.me", "telegram", "mega.nz", "pikpak", "instagram", "tiktok", "reddit", "pixiv")
    )
    is_network_or_proxy = (
        category_hint in {"proxy_gfw_timeout", "network"}
        or any(
            tok in lowered
            for tok in (
                "timed out",
                "timeout",
                "connection reset",
                "connection refused",
                "proxyerror",
                "socks",
                "eof occurred in violation of protocol",
                "ssl",
                "tls",
                "could not resolve",
                "name resolution",
                "network is unreachable",
                "remotedisconnected",
                "gfw",
            )
        )
    )
    if category_hint == "proxy_gfw_timeout" or (is_overseas and is_network_or_proxy) or "proxyerror" in lowered or "socks" in lowered:
        return _make_diagnosis(
            code="proxy_gfw_timeout",
            title=LocalizedText(
                zh="海外站点连接超时或代理不通",
                en="Connection timed out or proxy unreachable for overseas site",
            ),
            plain_reason=LocalizedText(
                zh="访问 YouTube / X / Telegram / Mega / PikPak 等海外站点时需要可用的网络代理；当前可能未开启系统代理，或代理端口不可达。",
                en="Sites like YouTube, X, Telegram, Mega, and PikPak need a working proxy/VPN in restricted networks, or the configured proxy port is unreachable.",
            ),
            steps=(
                LocalizedText(
                    zh="确认你的代理客户端（如 Clash / Surge / Shadowrocket）已开启「系统代理」或 TUN 模式。",
                    en="Make sure your proxy/VPN app has System Proxy or TUN mode turned on.",
                ),
                LocalizedText(
                    zh="运行 `linkget setup --json` 确认 LinkGet 是否已自动识别到 macOS 系统代理。",
                    en="Run `linkget setup --json` to check whether LinkGet detected your macOS System Proxy.",
                ),
                LocalizedText(
                    zh="也可以直接指定本地代理端口重试：`linkget --proxy http://127.0.0.1:7890 <链接>`。",
                    en="Or pass a local proxy explicitly: `linkget --proxy http://127.0.0.1:7890 <URL>`.",
                ),
            ),
            suggested_command="linkget --proxy http://127.0.0.1:7890 <URL>",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 15. Outdated yt-dlp / broken upstream extractor
    # Guard: yt-dlp bot/cookie prompts include a github.com/yt-dlp/yt-dlp/wiki/FAQ link;
    # never misclassify login/cookie challenges as an outdated extractor.
    _is_cookie_or_bot_prompt = any(
        tok in lowered
        for tok in ("sign in to confirm", "not a bot", "--cookies-from-browser", "pass cookies")
    )
    if (
        not _is_cookie_or_bot_prompt
        and (
            category_hint in {"ytdlp_outdated_extractor", "extractor_failure"}
            or ("403" in lowered and ("googlevideo" in lowered or _host_matches(host, ("youtube.com", "youtu.be"))))
            or any(
                tok in lowered
                for tok in (
                    "unable to extract",
                    "signature extraction failed",
                    "nsig extraction failed",
                    "requested format is not available",
                    "update yt-dlp",
                    "upgrade yt-dlp",
                    "yt-dlp is outdated",
                    "outdated yt-dlp",
                    "extractor error",
                    "extractor failed",
                    "github.com/yt-dlp",
                )
            )
        )
    ):
        return _make_diagnosis(
            code="ytdlp_outdated_extractor",
            title=LocalizedText(
                zh="网站页面已改版，需要更新下载引擎（yt-dlp）",
                en="Site changed its format — update the download engine (yt-dlp)",
            ),
            plain_reason=LocalizedText(
                zh="视频网站近期更新了加密签名或页面结构，本机当前版本的 yt-dlp 提取器已过时。",
                en="The website updated its player signature or page layout and your local yt-dlp extractor is out of date.",
            ),
            steps=(
                LocalizedText(
                    zh="运行 `linkget upgrade --engines` 一键更新内置提取引擎（自动校验完整性并支持回滚）。",
                    en="Run `linkget upgrade --engines` to safely update the extractor engine (verified with automatic rollback).",
                ),
                LocalizedText(
                    zh="如果使用 Homebrew 安装，也可以运行 `brew upgrade yt-dlp` 后重试。",
                    en="If installed via Homebrew, you can also run `brew upgrade yt-dlp` and retry.",
                ),
            ),
            suggested_command="linkget upgrade --engines",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 16. Missing dependency tool / pan-engine binary
    missing_tool = _detect_missing_tool_name(safe_text)
    if (
        category_hint == "missing_dependency_tool"
        or (
            missing_tool is not None
            and not _is_cookie_or_bot_prompt
            and any(tok in lowered for tok in ("not found", "missing", "need ", "needs ", "no such file", "not installed", "not built"))
        )
    ):
        tool_label = missing_tool or "ffmpeg"
        if tool_label == "linkget-pan":
            install_cmd = pan_client.helper_setup_command()
        elif tool_label in {"swift", "swiftc"}:
            install_cmd = "xcode-select --install"
        elif tool_label == "ffprobe":
            install_cmd = "brew install ffmpeg"
        else:
            install_cmd = f"brew install {tool_label}"
        return _make_diagnosis(
            code="missing_dependency_tool",
            title=LocalizedText(
                zh=f"缺少本机依赖工具：{tool_label}",
                en=f"Missing local tool: {tool_label}",
            ),
            plain_reason=LocalizedText(
                zh=f"当前功能需要本机工具 `{tool_label}` 配合完成，但系统 PATH 中尚未找到它。",
                en=f"This action requires `{tool_label}`, which was not found on your system yet.",
            ),
            steps=(
                LocalizedText(
                    zh=f"运行 `{install_cmd}` 一键安装或构建缺失组件。",
                    en=f"Run `{install_cmd}` to install or build the missing component.",
                ),
                LocalizedText(
                    zh="安装完成后重新运行刚才的 LinkGet 命令即可。",
                    en="Re-run your LinkGet command once installation finishes.",
                ),
            ),
            suggested_command=install_cmd,
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 17. Disk space full or destination permission error
    if (
        category_hint == "disk_space_or_permission"
        or errno_val in {errno.ENOSPC, errno.EDQUOT, errno.EACCES, errno.EROFS}
        or any(
            tok in lowered
            for tok in ("no space left on device", "disk full", "cannot write to the destination", "permission denied", "read-only file system")
        )
    ):
        return _make_diagnosis(
            code="disk_space_or_permission",
            title=LocalizedText(
                zh="磁盘空间不足或目标文件夹无写入权限",
                en="Disk space full or destination folder is not writable",
            ),
            plain_reason=LocalizedText(
                zh="所选保存目录剩余空间不够，或当前用户没有该目录的写入权限。已完成的原件不会被误删。",
                en="The selected destination ran out of free disk space or is not writable. Already-saved files remain intact.",
            ),
            steps=(
                LocalizedText(
                    zh="清理磁盘空间，或换一个有写入权限的保存目录（例如 `--folder ~/Downloads`）。",
                    en="Free up disk space or choose a writable folder (e.g. `--folder ~/Downloads`).",
                ),
                LocalizedText(
                    zh="检查 macOS「系统设置 → 隐私与安全性 → 文件与文件夹」是否允许终端访问目标目录。",
                    en="Check macOS System Settings → Privacy & Security → Files & Folders for terminal write access.",
                ),
            ),
            suggested_command="linkget config --folder ~/Downloads",
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 18. Browser not found or browser cookie permission error
    if (
        category_hint in {"browser_not_found_or_permission", "browser_state"}
        or isinstance(error_or_category, (isolated_browser.BrowserNotFoundError, failures.BrowserReadError))
        or "no supported browser executable found" in lowered
        or "operation not permitted" in lowered
        or ("browser" in lowered and "permission" in lowered)
    ):
        return _make_diagnosis(
            code="browser_not_found_or_permission",
            title=LocalizedText(
                zh="未找到支持的浏览器，或系统阻止读取浏览器登录态",
                en="Supported browser not found or browser access blocked",
            ),
            plain_reason=LocalizedText(
                zh="LinkGet 隔离登录需要安装 Chrome、Edge 或 Brave，或者 macOS 隐私权限阻止读取系统浏览器的 Cookie 数据库。",
                en="Isolated login requires Chrome, Edge, or Brave, or macOS privacy permissions blocked reading your system browser cookies.",
            ),
            steps=(
                LocalizedText(
                    zh="确认已安装 Google Chrome、Microsoft Edge 或 Brave 浏览器中的任意一款。",
                    en="Make sure Google Chrome, Microsoft Edge, or Brave is installed.",
                ),
                LocalizedText(
                    zh="优先使用免系统权限的扫码登录（如 `linkget auth bilibili --qr`）或独立窗口登录（`--browser-login`）。",
                    en="Prefer QR login (e.g. `linkget auth bilibili --qr`) or isolated browser login (`--browser-login`) which needs no Full Disk Access.",
                ),
            ),
            suggested_command="linkget doctor",
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 19. General login required / expired
    if category_hint in {"generic_login_required_or_expired", "login_required", "login_expired"} or _is_cookie_or_bot_prompt:
        site = _infer_auth_site(url, safe_text) or "<SITE>"
        cmd = f"linkget auth {site}" if site != "bilibili" else "linkget auth bilibili --qr"
        return _make_diagnosis(
            code="generic_login_required_or_expired",
            title=LocalizedText(
                zh="该链接需要登录账号（或当前登录态已过期）",
                en="Sign-in required or saved login expired",
            ),
            plain_reason=LocalizedText(
                zh="目标网站限制了游客访问（例如受限帖子、年龄限制、仅关注者可见或登录态已过期）。",
                en="The website requires an authenticated account for this post, or your saved session expired.",
            ),
            steps=(
                LocalizedText(
                    zh=f"运行 `{cmd}` 重新连接该站点登录态（不会导出其他无关网站）。",
                    en=f"Run `{cmd}` to connect or refresh just this site (other sites are untouched).",
                ),
                LocalizedText(
                    zh="连接成功后重新运行下载命令。",
                    en="Retry your download once connected.",
                ),
            ),
            suggested_command=cmd,
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # Reachable post without photos, video or audio
    if category_hint == "no_media_found" or failures.NO_MEDIA.search(raw_text):
        return _make_diagnosis(
            code="no_media_found",
            title=LocalizedText(
                zh="没有找到可保存的图片、视频或音频",
                en="No photos, video or audio found",
            ),
            plain_reason=LocalizedText(
                zh="链接可以访问，但里面没有可下载的媒体，通常是因为帖子只有文字。",
                en="The link opens, but it has no media to download. The post is probably text only.",
            ),
            steps=(
                LocalizedText(
                    zh="打开原帖，确认里面有图片、视频或音频。",
                    en="Open the post and check that it has photos, video or audio.",
                ),
                LocalizedText(
                    zh="如果媒体在它引用或回复的另一条帖子里，请复制那条帖子的链接。",
                    en="If the media is in another post it quotes or replies to, copy that post's link.",
                ),
            ),
            suggested_command=None,
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 20. Media unavailable / deleted / 404
    if (
        category_hint in {"media_unavailable_or_deleted", "unavailable"}
        or isinstance(error_or_category, weixin_channels.ChannelsNotFoundError)
        or any(tok in lowered for tok in ("404", "410", "video unavailable", "has been deleted", "post is deleted", "not found"))
    ):
        return _make_diagnosis(
            code="media_unavailable_or_deleted",
            title=LocalizedText(
                zh="内容已被删除、设为私密或分享链接已失效",
                en="Content was deleted, made private, or the share link expired",
            ),
            plain_reason=LocalizedText(
                zh="源站返回内容不存在或不可见，通常是作者删除了作品、改成了仅自己可见，或短链已过期。",
                en="The source server reported this post does not exist or is no longer public.",
            ),
            steps=(
                LocalizedText(
                    zh="先在手机或浏览器中打开原链接，确认内容还能正常播放或浏览。",
                    en="Open the original link in your browser or phone app to confirm it is still viewable.",
                ),
                LocalizedText(
                    zh="如果是转发的短链接，请重新从原 App 点击「分享 → 复制链接」获取最新完整地址。",
                    en="If it was a short share link, copy a fresh full link from the app and try again.",
                ),
            ),
            suggested_command=None,
            docs_url=None,
            retryable=False,
            lang=chosen,
        )

    # 21. Generic rate limit (429)
    if category_hint in {"generic_rate_limit", "rate_limit"} or "429" in lowered or "too many requests" in lowered:
        return _make_diagnosis(
            code="generic_rate_limit",
            title=LocalizedText(
                zh="请求过于频繁，触发网站临时限流（HTTP 429）",
                en="Too many requests — temporary site rate limit (HTTP 429)",
            ),
            plain_reason=LocalizedText(
                zh="短时间内向同一网站发起了较多请求，服务器要求稍作等待后再继续。",
                en="The website temporarily slowed down requests from your connection.",
            ),
            steps=(
                LocalizedText(
                    zh="等待 1–3 分钟后重试即可，已下载的文件会自动跳过不会重复下载。",
                    en="Wait 1–3 minutes and retry; already-downloaded files are skipped automatically.",
                ),
                LocalizedText(
                    zh="批量下载时可适当降低并发或分批执行。",
                    en="When batch-downloading, process smaller batches to stay under site limits.",
                ),
            ),
            suggested_command=None,
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # 22. Generic network error (domestic or unspecified host)
    if category_hint in {"generic_network_error", "network"} or is_network_or_proxy:
        return _make_diagnosis(
            code="generic_network_error",
            title=LocalizedText(
                zh="网络连接不稳定或请求超时",
                en="Network connection unstable or timed out",
            ),
            plain_reason=LocalizedText(
                zh="与目标服务器的网络连接中断或超时，通常是 Wi-Fi 波动、DNS 异常或代理切换所致。",
                en="The connection to the remote server dropped or timed out due to Wi-Fi, DNS, or proxy instability.",
            ),
            steps=(
                LocalizedText(
                    zh="检查当前网络是否正常，稍等片刻后直接重试（支持断点续传）。",
                    en="Check your internet connection and retry (partial downloads resume automatically).",
                ),
                LocalizedText(
                    zh="如果开了全局代理访问国内站点反而变慢，可加 `--proxy direct` 直连重试。",
                    en="If a proxy is slowing down a local site, retry with `--proxy direct`.",
                ),
            ),
            suggested_command="linkget --proxy direct <URL>",
            docs_url=None,
            retryable=True,
            lang=chosen,
        )

    # Fallback: unknown error (always redacted!)
    return _make_diagnosis(
        code="unknown_error",
        title=LocalizedText(
            zh="遇到未归类的错误",
            en="Something unexpected went wrong",
        ),
        plain_reason=LocalizedText(
            zh="LinkGet 暂时无法自动判定具体原因，但已保留所有已下载的文件，且诊断信息已自动脱敏。",
            en="LinkGet could not pinpoint the exact cause automatically. Your downloaded files were preserved and diagnostics were redacted.",
        ),
        steps=(
            LocalizedText(
                zh="运行 `linkget doctor` 检查浏览器、登录态与依赖环境。",
                en="Run `linkget doctor` to check browser, sessions, and local tools.",
            ),
            LocalizedText(
                zh="尝试更新提取引擎 `linkget upgrade --engines` 后再重试。",
                en="Try updating the extractor engine with `linkget upgrade --engines` and retry.",
            ),
        ),
        suggested_command="linkget doctor",
        docs_url=None,
        retryable=False,
        lang=chosen,
    )
