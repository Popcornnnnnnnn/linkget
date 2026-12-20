"""macOS native Vision QR code scanner with source-keyed Swift helper."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Callable, Sequence
from urllib.parse import parse_qs, urlsplit

if __package__:
    from . import read_store
else:
    import read_store


_URL_RE = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)
_MAGNET_RE = re.compile(r"magnet:\?xt=urn:(?:btih|btmh):[^\s<>\"']+", re.IGNORECASE)
_THUNDER_RE = re.compile(r"thunder://[A-Za-z0-9+/=_-]+", re.IGNORECASE)
_PASSCODE_RE = re.compile(
    r"(?:提取码|访问码|提取密码|密码|pwd|passcode|code)\s*[:：=]?\s*([A-Za-z0-9]{4,8})\b",
    re.IGNORECASE,
)

_PAN_HOST_PROVIDERS: dict[str, str] = {
    "pan.baidu.com": "baidu",
    "yun.baidu.com": "baidu",
    "pan.quark.cn": "quark",
    "www.123pan.com": "123pan",
    "123pan.com": "123pan",
    "www.123pan.cn": "123pan",
    "123pan.cn": "123pan",
    "www.123684.com": "123pan",
    "www.123865.com": "123pan",
    "www.123912.com": "123pan",
    "mega.nz": "mega",
    "mypikpak.com": "pikpak",
    "www.alipan.com": "alipan",
    "www.aliyundrive.com": "alipan",
}

_MINI_PROGRAM_SCHEMES: frozenset[str] = frozenset({"wxapp", "weixin", "alipays", "alipay", "snssdk1128", "douyin"})
_MINI_PROGRAM_HOST_PREFIXES: tuple[tuple[str, str], ...] = (
    ("u.wechat.com", "/"),
    ("servicewechat.com", "/"),
    ("wxaurl.cn", "/"),
    ("mp.weixin.qq.com", "/a/"),
    ("weixin.qq.com", "/g/"),
    ("weixin.qq.com", "/r/"),
    ("weixin.qq.com", "/q/"),
    ("qr.alipay.com", "/"),
)


@dataclass(frozen=True)
class QrPayload:
    """Decoded and classified QR code payload."""

    raw: str
    kind: str  # "url" | "magnet" | "thunder" | "pan_share" | "mini_program" | "text"
    url: str | None = None
    passcode: str | None = None
    provider: str | None = None
    supported: bool = True
    message: str | None = None
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": self.raw,
            "kind": self.kind,
            "url": self.url,
            "passcode": self.passcode,
            "provider": self.provider,
            "supported": self.supported,
            "message": self.message,
            "confidence": self.confidence,
        }


def _strip_trailing_punctuation(url: str) -> str:
    return url.rstrip(".,;:!?。，；：！？）】》'\"")


def _is_mini_program_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    if scheme in _MINI_PROGRAM_SCHEMES:
        return True
    host = (parsed.hostname or "").lower().rstrip(".")
    path = parsed.path or "/"
    for prefix_host, prefix_path in _MINI_PROGRAM_HOST_PREFIXES:
        if (host == prefix_host or host.endswith("." + prefix_host)) and path.startswith(prefix_path):
            return True
    return False


def _detect_pan_provider(url: str) -> str | None:
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if host in _PAN_HOST_PROVIDERS:
        return _PAN_HOST_PROVIDERS[host]
    for domain, provider in _PAN_HOST_PROVIDERS.items():
        if host.endswith("." + domain):
            return provider
    return None


def _extract_passcode(text: str, url: str) -> str | None:
    try:
        qs = parse_qs(urlsplit(url).query, keep_blank_values=False)
        for key in ("pwd", "code", "passcode"):
            vals = qs.get(key)
            if vals and re.fullmatch(r"[A-Za-z0-9]{4,8}", vals[0]):
                return vals[0]
    except ValueError:
        pass
    match = _PASSCODE_RE.search(text)
    if match:
        return match.group(1)
    return None


def classify_qr_payload(raw_text: str, *, confidence: float = 1.0) -> QrPayload:
    """Classify a decoded QR payload string into URL, magnet, thunder, pan share, or unsupported."""
    text = (raw_text or "").strip()
    conf = float(confidence) if isinstance(confidence, (int, float)) else 1.0
    if not text:
        return QrPayload(
            raw="",
            kind="text",
            supported=False,
            message="QR code payload was empty.",
            confidence=conf,
        )

    # Check app-only schemes before HTTP URL matching.
    first_token = text.split()[0]
    if "://" in first_token and _is_mini_program_url(first_token):
        return QrPayload(
            raw=text,
            kind="mini_program",
            url=first_token,
            supported=False,
            message="Mini-program or app-only QR code is not a direct media link and was skipped.",
            confidence=conf,
        )

    magnet = _MAGNET_RE.search(text)
    if magnet:
        return QrPayload(
            raw=text,
            kind="magnet",
            url=_strip_trailing_punctuation(magnet.group(0)),
            supported=True,
            confidence=conf,
        )

    thunder = _THUNDER_RE.search(text)
    if thunder:
        return QrPayload(
            raw=text,
            kind="thunder",
            url=thunder.group(0),
            supported=True,
            confidence=conf,
        )

    url_match = _URL_RE.search(text)
    if url_match:
        url = _strip_trailing_punctuation(url_match.group(0))
        if _is_mini_program_url(url):
            return QrPayload(
                raw=text,
                kind="mini_program",
                url=url,
                supported=False,
                message="WeChat/app mini-program QR code is not a direct media link and was skipped.",
                confidence=conf,
            )
        provider = _detect_pan_provider(url)
        if provider:
            passcode = _extract_passcode(text, url)
            return QrPayload(
                raw=text,
                kind="pan_share",
                url=url,
                passcode=passcode,
                provider=provider,
                supported=True,
                confidence=conf,
            )
        return QrPayload(
            raw=text,
            kind="url",
            url=url,
            supported=True,
            confidence=conf,
        )

    return QrPayload(
        raw=text,
        kind="text",
        url=None,
        supported=False,
        message="QR code contains plain text without a downloadable URL or magnet link.",
        confidence=conf,
    )


def _ensure_helper(*, cache_dir: Path | None = None) -> Path:
    if sys.platform != "darwin":
        raise RuntimeError("Native Vision QR scanning requires macOS.")
    source = Path(__file__).with_suffix(".swift")
    if not source.is_file():
        raise FileNotFoundError(f"Missing Swift Vision QR source: {source}")
    root = Path(cache_dir) if cache_dir is not None else (read_store.root() / "qr-tools")
    helper = root / ("qr-vision-" + read_store.digest(source)[:16])
    helper.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with read_store.lock(helper.with_suffix(".lock"), wait=True):
        if helper.is_symlink():
            raise ValueError(f"Refusing symlinked Vision QR helper: {helper}")
        if not helper.is_file():
            tmp_fd, tmp_name = tempfile.mkstemp(prefix=".qr-vision-", dir=str(helper.parent))
            os.close(tmp_fd)
            tmp_path = Path(tmp_name)
            try:
                subprocess.run(
                    [
                        "/usr/bin/swiftc",
                        str(source),
                        "-o",
                        str(tmp_path),
                        "-framework",
                        "Vision",
                        "-framework",
                        "AppKit",
                        "-framework",
                        "ImageIO",
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    stdin=subprocess.DEVNULL,
                )
                tmp_path.chmod(0o700)
                os.replace(tmp_path, helper)
            finally:
                tmp_path.unlink(missing_ok=True)
    return helper


def _parse_helper_output(raw_output: Any) -> list[QrPayload]:
    """Normalize either helper JSON dict or injectable runner list into deduplicated QrPayloads."""
    if isinstance(raw_output, dict):
        if not raw_output.get("ok", True):
            err = str(raw_output.get("error") or "qr_scan_failed")
            if err == "no_clipboard_image":
                raise ValueError("Clipboard does not contain an image.")
            raise RuntimeError(f"Vision QR scan failed: {err}")
        items = raw_output.get("codes") or []
    elif isinstance(raw_output, list):
        items = raw_output
    else:
        raise RuntimeError("Unexpected Vision QR helper response format.")

    payloads: list[QrPayload] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, QrPayload):
            classified = item
        elif isinstance(item, str):
            classified = classify_qr_payload(item)
        elif isinstance(item, dict):
            raw_val = str(item.get("payload") or "")
            conf = item.get("confidence", 1.0)
            classified = classify_qr_payload(raw_val, confidence=conf)
        else:
            continue
        dedup_key = classified.url or classified.raw
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        payloads.append(classified)
    return payloads


def _run_helper(
    helper_args: list[str],
    *,
    runner: Callable[[list[str]], Any] | None = None,
    timeout: float = 30.0,
    cache_dir: Path | None = None,
) -> list[QrPayload]:
    if runner is not None:
        return _parse_helper_output(runner(helper_args))
    helper = _ensure_helper(cache_dir=cache_dir)
    proc = subprocess.run(
        [str(helper), *helper_args],
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0 and not (proc.stdout or "").strip():
        detail = (proc.stderr or "").strip() or f"Vision QR helper exited with {proc.returncode}."
        raise RuntimeError(detail)
    try:
        parsed = json.loads(proc.stdout)
    except ValueError as error:
        raise RuntimeError("Vision QR helper returned unreadable JSON.") from error
    return _parse_helper_output(parsed)


def scan_qr_image(
    image_path: str | Path,
    *,
    runner: Callable[[list[str]], Any] | None = None,
    timeout: float = 30.0,
    cache_dir: Path | None = None,
) -> list[QrPayload]:
    """Decode and classify QR codes from a local image file via macOS Vision."""
    path = Path(image_path)
    if path.is_dir():
        raise ValueError(f"QR image path must be a file, not a directory: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"QR image file not found: {path}")
    return _run_helper(["--file", str(path)], runner=runner, timeout=timeout, cache_dir=cache_dir)


def scan_qr_clipboard(
    *,
    runner: Callable[[list[str]], Any] | None = None,
    timeout: float = 30.0,
    cache_dir: Path | None = None,
) -> list[QrPayload]:
    """Decode and classify QR codes directly from the macOS clipboard image in memory."""
    return _run_helper(["--clipboard"], runner=runner, timeout=timeout, cache_dir=cache_dir)


def extract_supported_links(payloads: Sequence[QrPayload]) -> list[QrPayload]:
    """Return only supported downloadable QR payloads (URLs, magnets, thunder, pan shares)."""
    return [item for item in payloads if item.supported and item.url]


def summarize_qr_scan(payloads: Sequence[QrPayload]) -> dict[str, Any]:
    """Build a JSON-serializable summary separating supported links from skipped QR codes."""
    supported = [item.to_dict() for item in payloads if item.supported]
    skipped = [item.to_dict() for item in payloads if not item.supported]
    return {
        "total": len(payloads),
        "supported_count": len(supported),
        "skipped_count": len(skipped),
        "supported": supported,
        "skipped": skipped,
    }
