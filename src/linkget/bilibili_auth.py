"""Bilibili TV & Web QR login, token refresh, and terminal QR rendering (G17)."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

if __package__:
    from .runtime import check_batch_cancelled
else:
    from runtime import check_batch_cancelled

__all__ = [
    "BILIBILI_API_BASE",
    "BILIBILI_PASSPORT_BASE",
    "BILIBILI_TV_APPKEY",
    "BILIBILI_TV_PASSPORT_BASE",
    "BiliAuthError",
    "BiliAuthResult",
    "QrPollState",
    "QrSession",
    "login_bilibili_qr",
    "poll_bilibili_qr",
    "redact_auth_secrets",
    "refresh_bilibili_token",
    "render_qr_ascii",
    "request_bilibili_qr",
    "sign_bilibili_tv_params",
]

BILIBILI_TV_PASSPORT_BASE = "https://passport.snm0516.aisee.tv"
BILIBILI_PASSPORT_BASE = "https://passport.bilibili.com"
BILIBILI_API_BASE = "https://api.bilibili.com"
BILIBILI_TV_APPKEY = "4409e2ce8ffd12b8"
_DEFAULT_TV_APPSEC = "59b43e04ad6965f34319062b478f83dd"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
)

_ALLOWED_AUTH_HOSTS = frozenset({
    "passport.snm0516.aisee.tv",
    "passport.bilibili.com",
    "api.bilibili.com",
})

_SECRET_QUERY_RE = re.compile(
    r"([?&](?:SESSDATA|bili_jct|DedeUserID__ckMd5|access_token|access_key|refresh_token|auth_code|qrcode_key|appsec|sign)=)[^&#\s\"']+",
    re.IGNORECASE,
)
_SECRET_COOKIE_RE = re.compile(
    r"((?:SESSDATA|bili_jct|DedeUserID__ckMd5|sid|buvid3)=)[^;\s\"',]+",
    re.IGNORECASE,
)
_SECRET_JSON_RE = re.compile(
    r'("(?:access_token|refresh_token|auth_code|qrcode_key|SESSDATA|bili_jct|appsec)"\s*:\s*")[^"]+(")',
    re.IGNORECASE,
)


class BiliAuthError(RuntimeError):
    """Raised on Bilibili authentication or token refresh failures (always secret-redacted)."""


@dataclass(frozen=True)
class QrSession:
    """Pending Bilibili QR login session."""

    auth_code: str
    qr_url: str
    mode: str = "tv"
    expires_at: float | None = None

    def __repr__(self) -> str:
        return f"QrSession(mode={self.mode!r}, auth_code='<redacted>', expires_at={self.expires_at!r})"


@dataclass(frozen=True)
class BiliAuthResult:
    """Authenticated Bilibili session tokens, cookies, and account metadata."""

    cookies: dict[str, str]
    access_token: str = ""
    refresh_token: str = ""
    mid: int | None = None
    uname: str = ""
    vip_label: str = ""
    expires_at: float | None = None

    def __repr__(self) -> str:
        return (
            f"BiliAuthResult(mid={self.mid!r}, uname={self.uname!r}, "
            f"vip_label={self.vip_label!r}, cookies=<{len(self.cookies)} redacted>, "
            f"access_token={'<redacted>' if self.access_token else ''!r}, "
            f"refresh_token={'<redacted>' if self.refresh_token else ''!r}, "
            f"expires_at={self.expires_at!r})"
        )

    def to_cookie_header(self) -> str:
        """Format cookies into an HTTP `Cookie` header string."""
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items() if k and v)


@dataclass(frozen=True)
class QrPollState:
    """Result of a single QR poll request (`waiting`, `scanned`, `expired`, or `confirmed`)."""

    status: str
    result: BiliAuthResult | None = None
    message: str = ""


# ---------------------------------------------------------------------------
# Secret Redaction & TV App Signing
# ---------------------------------------------------------------------------


def redact_auth_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """Scrub tokens, cookies, auth codes, and explicit secret values from text."""
    redacted = str(text)
    redacted = _SECRET_QUERY_RE.sub(r"\1<redacted>", redacted)
    redacted = _SECRET_COOKIE_RE.sub(r"\1<redacted>", redacted)
    redacted = _SECRET_JSON_RE.sub(r"\1<redacted>\2", redacted)
    for secret in secrets:
        if isinstance(secret, str) and len(secret) >= 4:
            redacted = redacted.replace(secret, "<redacted>")
    return redacted


def sign_bilibili_tv_params(
    params: Mapping[str, Any],
    *,
    appkey: str = BILIBILI_TV_APPKEY,
    appsec: str = _DEFAULT_TV_APPSEC,
    ts: int | None = None,
) -> dict[str, str]:
    """Compute Bilibili TV-client MD5 `sign` over sorted URL-encoded parameters."""
    cleaned: dict[str, str] = {}
    for key, value in params.items():
        if value is None or key == "sign":
            continue
        cleaned[str(key)] = str(value)
    cleaned["appkey"] = str(appkey)
    cleaned["ts"] = str(int(time.time()) if ts is None else int(ts))
    sorted_pairs = sorted(cleaned.items(), key=lambda pair: pair[0])
    encoded = urlencode(sorted_pairs)
    signature = hashlib.md5((encoded + str(appsec)).encode("utf-8")).hexdigest()
    result = dict(sorted_pairs)
    result["sign"] = signature
    return result


# ---------------------------------------------------------------------------
# Internal HTTP Transport
# ---------------------------------------------------------------------------


def _validate_auth_url(url: str, *, allow_custom_base: bool) -> None:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise BiliAuthError("Unsupported authentication URL scheme.")
    if parsed.username or parsed.password:
        raise BiliAuthError("Authentication URL must not embed credentials.")
    if not allow_custom_base:
        if parsed.scheme.lower() != "https" or parsed.hostname.lower() not in _ALLOWED_AUTH_HOSTS:
            raise BiliAuthError(f"Disallowed Bilibili auth host: {parsed.hostname}")


def _http_json_request(
    url: str,
    *,
    method: str = "GET",
    form_data: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    allow_custom_base: bool = False,
    secrets: Iterable[str] = (),
) -> tuple[dict[str, Any], list[str]]:
    _validate_auth_url(url, allow_custom_base=allow_custom_base)
    req_headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    body: bytes | None = None
    if form_data is not None:
        body = urlencode(sorted(form_data.items())).encode("utf-8")
        req_headers["Content-Type"] = "application/x-www-form-urlencoded"

    secret_list = [s for s in secrets if s]
    fetch = opener or urlopen
    check_batch_cancelled()
    request = Request(url, data=body, headers=req_headers, method=method)
    try:
        with fetch(request, timeout=timeout) as response:
            final_url = getattr(response, "geturl", lambda: url)()
            if final_url:
                _validate_auth_url(final_url, allow_custom_base=allow_custom_base)
            raw = response.read(4 * 1024 * 1024)
            set_cookies: list[str] = []
            resp_headers = getattr(response, "headers", None)
            if resp_headers is not None:
                if hasattr(resp_headers, "get_all"):
                    set_cookies = list(resp_headers.get_all("Set-Cookie") or ())
                elif isinstance(resp_headers, Mapping):
                    val = resp_headers.get("Set-Cookie")
                    if isinstance(val, str):
                        set_cookies = [val]
                    elif isinstance(val, list):
                        set_cookies = [str(v) for v in val]
    except HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(4096).decode("utf-8", errors="replace")
        except OSError:
            pass
        status_code = exc.code
        exc.close()
        msg = f"Bilibili auth HTTP {status_code}" + (f": {detail}" if detail else "")
        raise BiliAuthError(redact_auth_secrets(msg, secret_list)) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise BiliAuthError(redact_auth_secrets(f"Bilibili auth network error: {exc}", secret_list)) from None

    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except ValueError as exc:
        raise BiliAuthError(redact_auth_secrets(f"Bilibili auth returned invalid JSON: {exc}", secret_list)) from None
    if not isinstance(payload, dict):
        raise BiliAuthError("Bilibili auth returned unexpected non-object JSON payload.")
    return payload, set_cookies


def _parse_cookie_info(data: Mapping[str, Any], set_cookies: Sequence[str] = ()) -> dict[str, str]:
    cookies: dict[str, str] = {}
    cookie_info = data.get("cookie_info")
    if isinstance(cookie_info, Mapping):
        for entry in cookie_info.get("cookies") or ():
            if isinstance(entry, Mapping):
                name = str(entry.get("name") or "").strip()
                value = str(entry.get("value") or "").strip()
                if name and value:
                    cookies[name] = value

    # Web QR poll also embeds cookies in Set-Cookie headers and/or data.url query params
    for header in set_cookies:
        first_pair = header.split(";", 1)[0].strip()
        if "=" in first_pair:
            name, value = first_pair.split("=", 1)
            if name.strip() and value.strip():
                cookies[name.strip()] = value.strip()

    redirect_url = data.get("url")
    if isinstance(redirect_url, str) and "?" in redirect_url:
        qs = parse_qs(urlsplit(redirect_url).query)
        for key in ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid"):
            vals = qs.get(key)
            if vals and vals[0] and key not in cookies:
                cookies[key] = vals[0]
    return cookies


def _fetch_account_profile(
    cookies: Mapping[str, str],
    *,
    nav_base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 10.0,
) -> tuple[int | None, str, str]:
    """Best-effort fetch of `(mid, uname, vip_label)` from `/x/web-interface/nav`."""
    if not cookies:
        return None, "", ""
    cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items() if k and v)
    api_base = (nav_base_url or BILIBILI_API_BASE).rstrip("/")
    try:
        payload, _ = _http_json_request(
            f"{api_base}/x/web-interface/nav",
            method="GET",
            headers={"Cookie": cookie_header, "Referer": "https://www.bilibili.com/"},
            opener=opener,
            timeout=timeout,
            allow_custom_base=nav_base_url is not None,
            secrets=cookies.values(),
        )
    except BiliAuthError:
        return None, "", ""
    if payload.get("code") != 0:
        return None, "", ""
    data = payload.get("data") or {}
    mid_val = data.get("mid")
    mid = int(mid_val) if isinstance(mid_val, int) else (int(mid_val) if isinstance(mid_val, str) and mid_val.isdigit() else None)
    uname = str(data.get("uname") or "")
    vip_label = str(((data.get("vip_label") or {}).get("text")) or "")
    if not vip_label and data.get("vipStatus") == 1:
        vip_label = "大会员"
    return mid, uname, vip_label


# ---------------------------------------------------------------------------
# QR Login & Token Refresh
# ---------------------------------------------------------------------------


def request_bilibili_qr(
    *,
    mode: str = "tv",
    appkey: str = BILIBILI_TV_APPKEY,
    appsec: str = _DEFAULT_TV_APPSEC,
    base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
) -> QrSession:
    """Create a Bilibili TV or Web QR login session."""
    norm_mode = mode.strip().lower()
    if norm_mode not in {"tv", "web"}:
        raise ValueError(f"mode must be 'tv' or 'web', got {mode!r}")

    allow_custom = base_url is not None
    if norm_mode == "tv":
        api_base = (base_url or BILIBILI_TV_PASSPORT_BASE).rstrip("/")
        signed = sign_bilibili_tv_params({"local_id": "0"}, appkey=appkey, appsec=appsec)
        payload, _ = _http_json_request(
            f"{api_base}/x/passport-tv-login/qrcode/auth_code",
            method="POST",
            form_data=signed,
            opener=opener,
            timeout=timeout,
            allow_custom_base=allow_custom,
            secrets=(appsec,),
        )
        if payload.get("code") != 0:
            raise BiliAuthError(
                redact_auth_secrets(
                    f"Failed to request Bilibili TV QR (code {payload.get('code')}): {payload.get('message', '')}",
                    (appsec,),
                )
            )
        data = payload.get("data") or {}
        qr_url = str(data.get("url") or "").strip()
        auth_code = str(data.get("auth_code") or "").strip()
    else:
        api_base = (base_url or BILIBILI_PASSPORT_BASE).rstrip("/")
        payload, _ = _http_json_request(
            f"{api_base}/x/passport-login/web/qrcode/generate",
            method="GET",
            headers={"Referer": "https://www.bilibili.com/"},
            opener=opener,
            timeout=timeout,
            allow_custom_base=allow_custom,
        )
        if payload.get("code") != 0:
            raise BiliAuthError(
                redact_auth_secrets(
                    f"Failed to request Bilibili Web QR (code {payload.get('code')}): {payload.get('message', '')}"
                )
            )
        data = payload.get("data") or {}
        qr_url = str(data.get("url") or "").strip()
        auth_code = str(data.get("qrcode_key") or "").strip()

    if not qr_url or not auth_code:
        raise BiliAuthError("Bilibili QR response is missing qr_url or auth_code.")
    return QrSession(auth_code=auth_code, qr_url=qr_url, mode=norm_mode, expires_at=time.time() + 180.0)


def _build_auth_result(
    data: Mapping[str, Any],
    set_cookies: Sequence[str],
    *,
    nav_base_url: str | None,
    opener: Callable[..., Any] | None,
    timeout: float,
    fetch_profile: bool = True,
) -> BiliAuthResult:
    token_info = data.get("token_info") if isinstance(data.get("token_info"), Mapping) else data
    cookies = _parse_cookie_info(data, set_cookies)
    access_token = str(token_info.get("access_token") or "")
    refresh_token = str(token_info.get("refresh_token") or data.get("refresh_token") or "")

    raw_mid = token_info.get("mid") or data.get("mid") or cookies.get("DedeUserID")
    mid: int | None = None
    if isinstance(raw_mid, int):
        mid = raw_mid
    elif isinstance(raw_mid, str) and raw_mid.isdigit():
        mid = int(raw_mid)

    expires_in = token_info.get("expires_in")
    expires_at = (time.time() + float(expires_in)) if isinstance(expires_in, (int, float)) and expires_in > 0 else None

    uname = str(data.get("uname") or "")
    vip_label = str(data.get("vip_label") or "")
    if fetch_profile and cookies and (not uname or not vip_label):
        nav_mid, nav_uname, nav_vip = _fetch_account_profile(
            cookies,
            nav_base_url=nav_base_url,
            opener=opener,
            timeout=min(timeout, 10.0),
        )
        if mid is None:
            mid = nav_mid
        if not uname:
            uname = nav_uname
        if not vip_label:
            vip_label = nav_vip

    return BiliAuthResult(
        cookies=cookies,
        access_token=access_token,
        refresh_token=refresh_token,
        mid=mid,
        uname=uname,
        vip_label=vip_label,
        expires_at=expires_at,
    )


def poll_bilibili_qr(
    session: QrSession,
    *,
    appkey: str = BILIBILI_TV_APPKEY,
    appsec: str = _DEFAULT_TV_APPSEC,
    base_url: str | None = None,
    nav_base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    fetch_profile: bool = True,
) -> QrPollState:
    """Poll a pending Bilibili TV or Web QR session once and return its `QrPollState`."""
    allow_custom = base_url is not None
    secrets = (session.auth_code, appsec)

    if session.mode == "tv":
        api_base = (base_url or BILIBILI_TV_PASSPORT_BASE).rstrip("/")
        signed = sign_bilibili_tv_params(
            {"auth_code": session.auth_code, "local_id": "0"},
            appkey=appkey,
            appsec=appsec,
        )
        payload, set_cookies = _http_json_request(
            f"{api_base}/x/passport-tv-login/qrcode/poll",
            method="POST",
            form_data=signed,
            opener=opener,
            timeout=timeout,
            allow_custom_base=allow_custom,
            secrets=secrets,
        )
        code = payload.get("code")
        msg = redact_auth_secrets(str(payload.get("message") or ""), secrets)
        if code == 86039:
            return QrPollState(status="waiting", message=msg or "Waiting for scan")
        if code == 86090:
            return QrPollState(status="scanned", message=msg or "Scanned; waiting for confirmation")
        if code == 86038:
            return QrPollState(status="expired", message=msg or "QR code expired")
        if code == 0:
            data = payload.get("data") or {}
            result = _build_auth_result(
                data,
                set_cookies,
                nav_base_url=nav_base_url,
                opener=opener,
                timeout=timeout,
                fetch_profile=fetch_profile,
            )
            return QrPollState(status="confirmed", result=result, message="Login confirmed")
        raise BiliAuthError(f"Unexpected Bilibili TV QR poll code {code}: {msg}")

    # Web QR poll
    api_base = (base_url or BILIBILI_PASSPORT_BASE).rstrip("/")
    query = urlencode({"qrcode_key": session.auth_code})
    payload, set_cookies = _http_json_request(
        f"{api_base}/x/passport-login/web/qrcode/poll?{query}",
        method="GET",
        headers={"Referer": "https://www.bilibili.com/"},
        opener=opener,
        timeout=timeout,
        allow_custom_base=allow_custom,
        secrets=secrets,
    )
    if payload.get("code") != 0:
        raise BiliAuthError(
            redact_auth_secrets(
                f"Bilibili Web QR poll failed (code {payload.get('code')}): {payload.get('message', '')}",
                secrets,
            )
        )
    data = payload.get("data") or {}
    sub_code = data.get("code")
    msg = redact_auth_secrets(str(data.get("message") or ""), secrets)
    if sub_code == 86101:
        return QrPollState(status="waiting", message=msg or "Waiting for scan")
    if sub_code == 86090:
        return QrPollState(status="scanned", message=msg or "Scanned; waiting for confirmation")
    if sub_code == 86038:
        return QrPollState(status="expired", message=msg or "QR code expired")
    if sub_code == 0:
        result = _build_auth_result(
            data,
            set_cookies,
            nav_base_url=nav_base_url,
            opener=opener,
            timeout=timeout,
            fetch_profile=fetch_profile,
        )
        return QrPollState(status="confirmed", result=result, message="Login confirmed")
    raise BiliAuthError(f"Unexpected Bilibili Web QR poll status code {sub_code}: {msg}")


def login_bilibili_qr(
    *,
    mode: str = "tv",
    poll_interval: float = 2.0,
    max_wait_seconds: float = 180.0,
    on_qr: Callable[[QrSession, str], None] | None = None,
    on_status: Callable[[QrPollState], None] | None = None,
    appkey: str = BILIBILI_TV_APPKEY,
    appsec: str = _DEFAULT_TV_APPSEC,
    base_url: str | None = None,
    nav_base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    fetch_profile: bool = True,
) -> BiliAuthResult:
    """Run a full Bilibili QR login flow until confirmed, expired, or timed out."""
    session = request_bilibili_qr(
        mode=mode,
        appkey=appkey,
        appsec=appsec,
        base_url=base_url,
        opener=opener,
    )
    if on_qr is not None:
        on_qr(session, render_qr_ascii(session.qr_url))

    deadline = time.monotonic() + max(1.0, float(max_wait_seconds))
    last_status: str | None = None

    while time.monotonic() <= deadline:
        check_batch_cancelled()
        state = poll_bilibili_qr(
            session,
            appkey=appkey,
            appsec=appsec,
            base_url=base_url,
            nav_base_url=nav_base_url,
            opener=opener,
            fetch_profile=fetch_profile,
        )
        if on_status is not None and state.status != last_status:
            on_status(state)
        last_status = state.status
        if state.status == "confirmed" and state.result is not None:
            return state.result
        if state.status == "expired":
            raise BiliAuthError("Bilibili QR login expired before confirmation.")
        sleep_fn(max(0.0, float(poll_interval)))

    raise BiliAuthError("Bilibili QR login timed out waiting for confirmation.")


def refresh_bilibili_token(
    access_token: str,
    refresh_token: str,
    *,
    appkey: str = BILIBILI_TV_APPKEY,
    appsec: str = _DEFAULT_TV_APPSEC,
    base_url: str | None = None,
    nav_base_url: str | None = None,
    opener: Callable[..., Any] | None = None,
    timeout: float = 15.0,
    fetch_profile: bool = True,
) -> BiliAuthResult:
    """Refresh a Bilibili TV OAuth2 token pair and return updated `BiliAuthResult`."""
    if not isinstance(access_token, str) or not access_token.strip():
        raise ValueError("access_token cannot be empty.")
    if not isinstance(refresh_token, str) or not refresh_token.strip():
        raise ValueError("refresh_token cannot be empty.")

    secrets = (access_token, refresh_token, appsec)
    api_base = (base_url or BILIBILI_PASSPORT_BASE).rstrip("/")
    signed = sign_bilibili_tv_params(
        {"access_token": access_token.strip(), "refresh_token": refresh_token.strip()},
        appkey=appkey,
        appsec=appsec,
    )
    payload, set_cookies = _http_json_request(
        f"{api_base}/api/v2/oauth2/refresh_token",
        method="POST",
        form_data=signed,
        opener=opener,
        timeout=timeout,
        allow_custom_base=base_url is not None,
        secrets=secrets,
    )
    if payload.get("code") != 0:
        msg = redact_auth_secrets(str(payload.get("message") or ""), secrets)
        raise BiliAuthError(f"Bilibili token refresh failed (code {payload.get('code')}): {msg}")

    data = payload.get("data") or {}
    result = _build_auth_result(
        data,
        set_cookies,
        nav_base_url=nav_base_url,
        opener=opener,
        timeout=timeout,
        fetch_profile=fetch_profile,
    )
    if not result.access_token and not result.cookies:
        raise BiliAuthError("Bilibili token refresh response returned no updated credentials.")
    return result


# ---------------------------------------------------------------------------
# Clean-Room Pure-Python Terminal QR Renderer (ISO/IEC 18004 Versions 1-9, ECC-L)
# ---------------------------------------------------------------------------

# (version, total_data_cw, ec_cw_per_block, num_blocks, alignment_centers)
_QR_L_SPECS: tuple[tuple[int, int, int, int, tuple[int, ...]], ...] = (
    (1, 19, 7, 1, ()),
    (2, 34, 10, 1, (6, 18)),
    (3, 55, 15, 1, (6, 22)),
    (4, 80, 20, 1, (6, 26)),
    (5, 108, 26, 1, (6, 30)),
    (6, 136, 18, 2, (6, 34)),
    (7, 156, 20, 2, (6, 22, 38)),
    (8, 194, 24, 2, (6, 24, 42)),
    (9, 232, 30, 2, (6, 26, 46)),
)

# Precomputed format bits for ECC-L (01) + Mask 0 (000) -> 0x77C4
_QR_FORMAT_L_MASK0 = 0x77C4


def _gf_mul(a: int, b: int) -> int:
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1D
        b >>= 1
    return res


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    root = 1
    for _ in range(degree):
        nxt = [0] * (len(poly) + 1)
        for i, coeff in enumerate(poly):
            nxt[i] ^= coeff
            nxt[i + 1] ^= _gf_mul(coeff, root)
        poly = nxt
        root = _gf_mul(root, 2)
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        for i in range(ec_len):
            rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _qr_version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def _encode_qr_matrix(payload: bytes) -> list[list[bool]] | None:
    """Encode `payload` as a Version 1-9 ECC-L QR boolean matrix, or None if too large."""
    chosen = None
    for spec in _QR_L_SPECS:
        # Byte mode overhead: 4-bit mode + 8-bit length + 4-bit terminator = 2 bytes
        if len(payload) <= spec[1] - 2:
            chosen = spec
            break
    if chosen is None:
        return None

    version, total_data_cw, ec_cw, num_blocks, align_centers = chosen
    size = 17 + 4 * version

    # Build bit stream: mode 0100 (byte), 8-bit length, payload bytes, terminator, pad bytes
    bits: list[int] = []

    def push_bits(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)
    push_bits(len(payload), 8)
    for byte in payload:
        push_bits(byte, 8)
    capacity_bits = total_data_cw * 8
    push_bits(0, min(4, capacity_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    data_cw = [
        sum(bits[i + b] << (7 - b) for b in range(8))
        for i in range(0, len(bits), 8)
    ]
    pad_cycle = (0xEC, 0x11)
    pad_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_cycle[pad_idx & 1])
        pad_idx += 1

    # Split into equal blocks (all v1..v9 ECC-L have uniform block sizes) and compute RS ECC
    block_len = total_data_cw // num_blocks
    data_blocks = [data_cw[i * block_len : (i + 1) * block_len] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(block, ec_cw) for block in data_blocks]

    codewords: list[int] = []
    for i in range(block_len):
        for block in data_blocks:
            codewords.append(block[i])
    for i in range(ec_cw):
        for block in ec_blocks:
            codewords.append(block[i])

    # Initialize matrix and reserved function-pattern mask
    matrix = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            matrix[r][c] = dark
            reserved[r][c] = True

    # Finder patterns + separators
    for fr, fc in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_fn(r, c, in_outer and (on_border or in_center))

    # Timing patterns
    for i in range(8, size - 8):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Alignment patterns
    for ar in align_centers:
        for ac in align_centers:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_fn(ar + dr, ac + dc, dark)

    # Reserve format info & dark module
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(size - 8, size):
        reserved[8][i] = True
        reserved[i][8] = True
    set_fn(size - 8, 8, True)

    # Version info for v7..v9
    if version >= 7:
        vbits = _qr_version_bits(version)
        for i in range(18):
            dark = bool((vbits >> i) & 1)
            r, c = i // 3, size - 11 + (i % 3)
            set_fn(r, c, dark)
            set_fn(c, r, dark)

    # Place data bits in upward/downward 2-column zigzag with mask 0 ((r + c) % 2 == 0)
    bit_stream = [(cw >> shift) & 1 for cw in codewords for shift in range(7, -1, -1)]
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    bit = bit_stream[bit_idx] if bit_idx < len(bit_stream) else 0
                    bit_idx += 1
                    if (r + c) % 2 == 0:
                        bit ^= 1
                    matrix[r][c] = bool(bit)
        upward = not upward
        col -= 2

    # Write format bits (ECC-L, Mask 0)
    for i in range(15):
        dark = bool((_QR_FORMAT_L_MASK0 >> i) & 1)
        if i < 6:
            matrix[i][8] = dark
        elif i < 8:
            matrix[i + 1][8] = dark
        else:
            matrix[size - 15 + i][8] = dark
        if i < 8:
            matrix[8][size - 1 - i] = dark
        elif i < 9:
            matrix[8][15 - i] = dark
        else:
            matrix[8][14 - i] = dark

    return matrix


def render_qr_ascii(url: str) -> str:
    """Render `url` as a compact Unicode half-block terminal QR code (with clean URL fallback)."""
    text = (url or "").strip()
    if not text:
        raise ValueError("QR URL cannot be empty.")

    matrix = _encode_qr_matrix(text.encode("utf-8"))
    if matrix is None:
        border = "+" + "-" * (len(text) + 2) + "+"
        return f"{border}\n| {text} |\n{border}"

    quiet = 2
    size = len(matrix)
    padded_width = size + 2 * quiet
    padded: list[list[bool]] = [[False] * padded_width for _ in range(quiet)]
    for row in matrix:
        padded.append([False] * quiet + list(row) + [False] * quiet)
    padded.extend([[False] * padded_width for _ in range(quiet)])

    lines: list[str] = []
    for r in range(0, len(padded), 2):
        top = padded[r]
        bot = padded[r + 1] if r + 1 < len(padded) else [False] * padded_width
        chars = []
        for t, b in zip(top, bot):
            if t and b:
                chars.append("█")
            elif t:
                chars.append("▀")
            elif b:
                chars.append("▄")
            else:
                chars.append(" ")
        lines.append("".join(chars))
    return "\n".join(lines)
