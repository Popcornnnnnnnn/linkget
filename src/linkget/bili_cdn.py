"""Clean-room Bilibili CDN candidate classifier and bounded 64KB Range ranker."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import http.client
import ipaddress
import re
import time
import urllib.error
import urllib.parse
import urllib.request

if __package__:
    from .fastdl import _build_opener, redact_text, redact_url
else:
    from fastdl import _build_opener, redact_text, redact_url

__all__ = [
    "DEFAULT_PROBE_BYTES",
    "DEFAULT_PROBE_TIMEOUT",
    "TIER_OFFICIAL",
    "TIER_PCDN",
    "TIER_SLOW_MIRROR",
    "TIER_UNKNOWN",
    "CdnClassification",
    "CandidateProbe",
    "classify_bilibili_cdn",
    "is_official_bilibili_cdn",
    "is_pcdn_url",
    "probe_bilibili_candidate",
    "rank_bilibili_candidates",
]

TIER_OFFICIAL = 0
TIER_SLOW_MIRROR = 1
TIER_UNKNOWN = 2
TIER_PCDN = 3

DEFAULT_PROBE_BYTES = 64 * 1024
DEFAULT_PROBE_TIMEOUT = 2.5
DEFAULT_MAX_PROBE_WORKERS = 6
_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
}

_OFFICIAL_UPOS_RE = re.compile(
    r"^upos-(?:sz|hz|bj|sh|gz|cd)-[a-z0-9-]+\.bilivideo\.(?:com|cn)$",
    re.IGNORECASE,
)
_OFFICIAL_CN_RE = re.compile(
    r"^cn-[a-z0-9-]+\.(?:bilivideo\.(?:com|cn)|hdslb\.com)$",
    re.IGNORECASE,
)
_SLOW_UPOS_MIRROR_RE = re.compile(
    r"(?:mirrorakam|mirror08[a-z0-9]*|mirror[a-z]+ov\d*|mirror[a-z]+o\d+|mirroraliov|mirrorcosov|mirrorhwov)",
    re.IGNORECASE,
)
_PCDN_HOST_RE = re.compile(
    r"(?:^|\.)(?:mcdn\.bilivideo\.(?:cn|com)|szbdyd\.com|pcdn\.[^.]+|[^.]*\.pcdn\.[^.]+|bcache\.[^.]+|cache\.bilivideo\.(?:cn|com))$",
    re.IGNORECASE,
)
_PCDN_LABEL_RE = re.compile(r"(?:^|[.-])(?:pcdn|mcdn|bcache)(?:[.-]|$)", re.IGNORECASE)
_CACHE_BILIVIDEO_RE = re.compile(r"^cache-[a-z0-9-]+\.bilivideo\.(?:cn|com)$", re.IGNORECASE)


@dataclass(frozen=True)
class CdnClassification:
    url: str
    host: str
    kind: str  # "official" | "slow_mirror" | "unknown" | "pcdn"
    tier: int
    is_official: bool
    is_pcdn: bool
    reason: str


@dataclass(frozen=True)
class CandidateProbe:
    url: str
    classification: CdnClassification
    probed: bool
    healthy: bool
    status_code: int | None = None
    bytes_read: int = 0
    elapsed_seconds: float | None = None
    throughput_bps: float = 0.0
    error: str | None = None


def _is_non_loopback_ip(host: str) -> bool:
    if not host:
        return False
    stripped = host.strip("[]")
    try:
        addr = ipaddress.ip_address(stripped)
    except ValueError:
        return False
    return not addr.is_loopback


def _extract_query_map(query: str) -> dict[str, str]:
    if not query:
        return {}
    result: dict[str, str] = {}
    for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True):
        result[k.strip().lower()] = v.strip().lower()
    return result


def classify_bilibili_cdn(url: str) -> CdnClassification:
    """Classify a Bilibili stream URL into official CDN, slow mirror, unknown, or PCDN."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Candidate URL must be a non-empty string.")
    cleaned = url.strip()
    parsed = urllib.parse.urlsplit(cleaned)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    qmap = _extract_query_map(parsed.query)

    # 1. Explicit PCDN / MCDN / edge-cache indicators (host, query, path, raw peer IP).
    if host == "szbdyd.com" or host.endswith(".szbdyd.com"):
        return CdnClassification(cleaned, host, "pcdn", TIER_PCDN, False, True, "szbdyd_pcdn_host")
    if host.endswith(".mcdn.bilivideo.cn") or host == "mcdn.bilivideo.cn" or host.endswith(".mcdn.bilivideo.com") or host == "mcdn.bilivideo.com":
        return CdnClassification(cleaned, host, "pcdn", TIER_PCDN, False, True, "mcdn_host")
    if _PCDN_HOST_RE.search(host) or _CACHE_BILIVIDEO_RE.match(host) or any(
        _PCDN_LABEL_RE.search(label) for label in host.split(".")
    ):
        return CdnClassification(cleaned, host, "pcdn", TIER_PCDN, False, True, "pcdn_or_cache_host")
    if qmap.get("os") in {"mcdn", "pcdn", "bcache"} or qmap.get("cdn") in {"mcdn", "pcdn", "bcache"} or qmap.get("mcdn") == "1":
        return CdnClassification(cleaned, host, "pcdn", TIER_PCDN, False, True, "pcdn_query_param")
    if "/pcdn/" in path or "/mcdn/" in path:
        return CdnClassification(cleaned, host, "pcdn", TIER_PCDN, False, True, "pcdn_path")
    if _is_non_loopback_ip(host):
        return CdnClassification(cleaned, host, "pcdn", TIER_PCDN, False, True, "peer_ip_host")

    # 2. Slow / overseas UPOS mirrors (preferred over PCDN, below primary official nodes).
    if host.endswith(".akamaized.net") or host == "akamaized.net":
        return CdnClassification(cleaned, host, "slow_mirror", TIER_SLOW_MIRROR, True, False, "akamai_mirror")
    if _SLOW_UPOS_MIRROR_RE.search(host):
        return CdnClassification(cleaned, host, "slow_mirror", TIER_SLOW_MIRROR, True, False, "slow_upos_mirror")

    # 3. Primary official Bilibili UPOS and regional CN CDN nodes.
    if _OFFICIAL_UPOS_RE.match(host):
        return CdnClassification(cleaned, host, "official", TIER_OFFICIAL, True, False, "official_upos")
    if _OFFICIAL_CN_RE.match(host):
        return CdnClassification(cleaned, host, "official", TIER_OFFICIAL, True, False, "official_cn_cdn")
    if host.endswith(".bilivideo.com") or host.endswith(".bilivideo.cn"):
        return CdnClassification(cleaned, host, "slow_mirror", TIER_SLOW_MIRROR, True, False, "generic_bilivideo_mirror")

    # 4. Other hosts (including local loopback test servers or custom relays).
    if qmap.get("os") == "upos":
        return CdnClassification(cleaned, host, "official", TIER_OFFICIAL, True, False, "upos_query_hint")
    return CdnClassification(cleaned, host, "unknown", TIER_UNKNOWN, False, False, "other_host")


def is_pcdn_url(url: str) -> bool:
    return classify_bilibili_cdn(url).is_pcdn


def is_official_bilibili_cdn(url: str) -> bool:
    return classify_bilibili_cdn(url).is_official


def probe_bilibili_candidate(
    url: str,
    *,
    probe_bytes: int = DEFAULT_PROBE_BYTES,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
    headers: Mapping[str, str] | None = None,
    proxy: str | Mapping[str, str] | None = None,
    classification: CdnClassification | None = None,
) -> CandidateProbe:
    """Issue a bounded HTTP Range probe (default 64KB, 2.5s timeout) and measure throughput."""
    if probe_bytes <= 0:
        raise ValueError("probe_bytes must be a positive integer.")
    if timeout <= 0:
        raise ValueError("timeout must be a positive number.")

    info = classification or classify_bilibili_cdn(url)
    parsed = urllib.parse.urlsplit(info.url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Unsupported candidate URL scheme: {redact_url(info.url)}")
    req_headers = dict(_DEFAULT_HEADERS)
    if headers:
        for k, v in headers.items():
            req_headers[str(k)] = str(v)
    req_headers["Range"] = f"bytes=0-{probe_bytes - 1}"
    req_headers.setdefault("Connection", "close")

    opener = _build_opener(info.url, proxy)
    req = urllib.request.Request(info.url, headers=req_headers, method="GET")
    started = time.monotonic()
    deadline = started + timeout
    bytes_read = 0
    status_code: int | None = None
    try:
        resp = opener.open(req, timeout=timeout)
        try:
            status_code = getattr(resp, "status", resp.getcode())
            if status_code not in (200, 206):
                elapsed = max(time.monotonic() - started, 1e-6)
                return CandidateProbe(
                    url=info.url,
                    classification=info,
                    probed=True,
                    healthy=False,
                    status_code=status_code,
                    bytes_read=0,
                    elapsed_seconds=elapsed,
                    throughput_bps=0.0,
                    error=f"HTTP {status_code}",
                )
            while bytes_read < probe_bytes:
                remaining_time = deadline - time.monotonic()
                if remaining_time <= 0:
                    raise TimeoutError("Probe exceeded timeout budget")
                fp = getattr(resp, "fp", None)
                sock = getattr(getattr(fp, "raw", None), "_sock", None)
                if sock is not None:
                    try:
                        sock.settimeout(remaining_time)
                    except OSError:
                        pass
                chunk = resp.read(min(16 * 1024, probe_bytes - bytes_read))
                if not chunk:
                    break
                bytes_read += len(chunk)
        finally:
            resp.close()
        elapsed = max(time.monotonic() - started, 1e-6)
        healthy = bytes_read > 0
        throughput = (bytes_read / elapsed) if healthy else 0.0
        return CandidateProbe(
            url=info.url,
            classification=info,
            probed=True,
            healthy=healthy,
            status_code=status_code,
            bytes_read=bytes_read,
            elapsed_seconds=elapsed,
            throughput_bps=throughput,
            error=None if healthy else "empty probe response",
        )
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        elapsed = max(time.monotonic() - started, 1e-6)
        return CandidateProbe(
            url=info.url,
            classification=info,
            probed=True,
            healthy=False,
            status_code=code,
            bytes_read=bytes_read,
            elapsed_seconds=elapsed,
            throughput_bps=0.0,
            error=f"HTTP {code} for {redact_url(info.url)}",
        )
    except (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError) as exc:
        elapsed = max(time.monotonic() - started, 1e-6)
        return CandidateProbe(
            url=info.url,
            classification=info,
            probed=True,
            healthy=False,
            status_code=status_code,
            bytes_read=bytes_read,
            elapsed_seconds=elapsed,
            throughput_bps=0.0,
            error=redact_text(str(exc)),
        )


def _dedupe_candidates(primary_url: str, backup_urls: Sequence[str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for raw in (primary_url, *backup_urls):
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned or cleaned in seen:
            continue
        parsed = urllib.parse.urlsplit(cleaned)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            continue
        seen.add(cleaned)
        ordered.append(cleaned)
    return ordered


def rank_bilibili_candidates(
    primary_url: str,
    backup_urls: Sequence[str] = (),
    *,
    probe: bool = False,
    probe_bytes: int = DEFAULT_PROBE_BYTES,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
    max_workers: int = DEFAULT_MAX_PROBE_WORKERS,
    headers: Mapping[str, str] | None = None,
    proxy: str | Mapping[str, str] | None = None,
    return_details: bool = False,
) -> list[str] | list[CandidateProbe]:
    """Rank Bilibili CDN URLs: official CDN before PCDN; optional bounded 64KB Range probes.

    Never drops all candidates even when only PCDN URLs exist or probes fail.
    """
    candidates = _dedupe_candidates(primary_url, backup_urls)
    if not candidates:
        return []

    indexed = [(idx, url, classify_bilibili_cdn(url)) for idx, url in enumerate(candidates)]

    if not probe:
        indexed.sort(key=lambda item: (item[2].tier, item[0]))
        if return_details:
            return [
                CandidateProbe(url=url, classification=cls, probed=False, healthy=True)
                for _, url, cls in indexed
            ]
        return [url for _, url, _ in indexed]

    worker_count = max(1, min(max_workers, len(indexed)))
    results_by_index: dict[int, CandidateProbe] = {}
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="bili-probe") as pool:
        futures = {
            pool.submit(
                probe_bilibili_candidate,
                url,
                probe_bytes=probe_bytes,
                timeout=timeout,
                headers=headers,
                proxy=proxy,
                classification=cls,
            ): idx
            for idx, url, cls in indexed
        }
        for future, idx in futures.items():
            results_by_index[idx] = future.result()

    # Order:
    # 1. Healthy non-PCDN nodes by (tier, fastest throughput first, lowest elapsed)
    # 2. Healthy PCDN nodes by (fastest throughput first, lowest elapsed)
    # 3. Unhealthy nodes last by (tier, original order) — preserved as fallback.
    def _sort_key(item: tuple[int, CandidateProbe]) -> tuple[int, int, float, float, int]:
        idx, result = item
        health_bucket = 0 if result.healthy else 1
        tier = result.classification.tier
        neg_speed = -result.throughput_bps if result.healthy else 0.0
        elapsed = result.elapsed_seconds if result.elapsed_seconds is not None else float("inf")
        return (health_bucket, tier, neg_speed, elapsed, idx)

    ordered = sorted(results_by_index.items(), key=_sort_key)
    ranked_probes = [probe_result for _, probe_result in ordered]
    if return_details:
        return ranked_probes
    return [item.url for item in ranked_probes]
