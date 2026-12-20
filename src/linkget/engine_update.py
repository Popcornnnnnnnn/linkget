"""Clean-room managed engine wheel hot-update, staging, and SHA-256 integrity verification (G25)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
import hashlib
import hmac
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

DEFAULT_PYPI_BASE = "https://pypi.org"
DEFAULT_DENO_RELEASE_API = "https://api.github.com/repos/denoland/deno/releases/latest"
MANAGED_PACKAGES: tuple[str, ...] = ("yt-dlp", "yt-dlp-ejs", "gallery-dl")
UPDATE_CHANNELS: tuple[str, ...] = ("stable", "nightly")
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})

MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_WHEEL_BYTES = 100 * 1024 * 1024
MAX_WHEEL_FILES = 10_000
MAX_WHEEL_UNCOMPRESSED_BYTES = 250 * 1024 * 1024

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PEP440_RE = re.compile(
    r"^(?:(?P<epoch>\d+)!)?"
    r"(?P<release>\d+(?:\.\d+)*)"
    r"(?:[-_.]?(?P<pre_type>a|alpha|b|beta|c|rc)[-_.]?(?P<pre_num>\d*))?"
    r"(?:[-_.]?(?:post)[-_.]?(?P<post_num>\d*))?"
    r"(?:[-_.]?(?:dev)[-_.]?(?P<dev_num>\d*))?$",
    re.IGNORECASE,
)
_PRE_ORDER = {"a": 1, "alpha": 1, "b": 2, "beta": 2, "c": 3, "rc": 3}

__all__ = [
    "DEFAULT_DENO_RELEASE_API",
    "DEFAULT_PYPI_BASE",
    "DenoReleaseInfo",
    "EngineResolution",
    "EngineUpdateError",
    "IntegrityError",
    "MANAGED_PACKAGES",
    "OverrideVerificationReport",
    "PackageReleaseInfo",
    "StagedOverrideResult",
    "UPDATE_CHANNELS",
    "activate_pending_overrides",
    "check_deno_release",
    "check_package_update",
    "check_ytdlp_bundle_updates",
    "install_wheel_override",
    "is_prerelease",
    "parse_version_key",
    "resolve_engine_override_path",
    "resolve_pypi_mirror",
    "verify_binary_sha256",
    "verify_override_integrity",
]


class EngineUpdateError(RuntimeError):
    """Base error for managed engine update operations."""


class IntegrityError(EngineUpdateError):
    """Raised when a wheel, binary, or staged override fails SHA-256 verification."""


@dataclass(frozen=True)
class PackageReleaseInfo:
    package: str
    version: str
    wheel_filename: str
    wheel_url: str
    sha256: str
    channel: str
    update_available: bool


@dataclass(frozen=True)
class StagedOverrideResult:
    package: str
    version: str
    wheel_sha256: str
    staged_dir: Path
    activated: bool
    file_count: int


@dataclass(frozen=True)
class OverrideVerificationReport:
    valid: bool
    active_packages: dict[str, str]
    errors: tuple[str, ...]
    active_paths: tuple[Path, ...]


@dataclass(frozen=True)
class EngineResolution:
    source: str  # "override" or "system"
    paths: tuple[Path, ...]
    versions: dict[str, str]
    fallback_reason: str | None = None


@dataclass(frozen=True)
class DenoReleaseInfo:
    version: str
    arch: str
    asset_name: str
    asset_url: str
    sha256: str
    update_available: bool


class _SafeRedirectHandler(HTTPRedirectHandler):
    def __init__(self, *, allow_loopback: bool) -> None:
        super().__init__()
        self._allow_loopback = allow_loopback

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_http_url(newurl, allow_loopback=self._allow_loopback)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_http_url(url: str, *, allow_loopback: bool = False) -> str:
    if not isinstance(url, str) or not url.strip() or _has_control_chars(url):
        raise ValueError("URL must be a valid non-empty string.")
    raw = url.strip()
    parsed = urlsplit(raw)
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL must not contain embedded credentials.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("URL is missing a hostname.")
    if allow_loopback and host in LOOPBACK_HOSTS:
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Loopback URL must use http or https.")
        return raw
    if parsed.scheme != "https":
        raise ValueError(f"Update URL must use https: {raw!r}")
    if host in LOOPBACK_HOSTS:
        raise ValueError(f"Loopback URL rejected without allow_loopback=True: {host!r}")
    return raw


def resolve_pypi_mirror(
    mirror_url: str | None = None,
    *,
    config_mirror: str | None = None,
    env: Mapping[str, str] | None = None,
    allow_loopback: bool = False,
) -> str:
    """Resolve PyPI mirror base URL: explicit > config > LINKGET_PYPI_MIRROR > pypi.org."""
    env_map = os.environ if env is None else env
    chosen = (
        (mirror_url or "").strip()
        or (config_mirror or "").strip()
        or str(env_map.get("LINKGET_PYPI_MIRROR") or "").strip()
        or DEFAULT_PYPI_BASE
    )
    return _validate_http_url(chosen, allow_loopback=allow_loopback).rstrip("/")


def _default_fetcher(url: str, *, max_bytes: int, allow_loopback: bool, timeout: float) -> bytes:
    validated = _validate_http_url(url, allow_loopback=allow_loopback)
    opener = build_opener(_SafeRedirectHandler(allow_loopback=allow_loopback))
    req = Request(
        validated,
        headers={"User-Agent": "linkget-engine-update/1.0", "Accept": "*/*"},
        method="GET",
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = resp.read(max_bytes + 1)
    except (HTTPError, URLError, HTTPException, TimeoutError, OSError) as error:
        raise EngineUpdateError(f"Download failed for {urlsplit(validated).hostname}: {error}") from None
    if len(data) > max_bytes:
        raise EngineUpdateError(f"Response exceeded maximum allowed size ({max_bytes} bytes).")
    return data


def _fetch_bytes(
    url: str,
    *,
    fetcher: Callable[[str], bytes] | None,
    max_bytes: int,
    allow_loopback: bool,
    timeout: float,
) -> bytes:
    validated = _validate_http_url(url, allow_loopback=allow_loopback)
    if fetcher is not None:
        data = fetcher(validated)
        if not isinstance(data, (bytes, bytearray)):
            raise EngineUpdateError("Custom fetcher must return bytes.")
        if len(data) > max_bytes:
            raise EngineUpdateError(f"Fetched payload exceeded maximum allowed size ({max_bytes} bytes).")
        return bytes(data)
    return _default_fetcher(
        validated, max_bytes=max_bytes, allow_loopback=allow_loopback, timeout=timeout
    )


def parse_version_key(version: str) -> tuple[Any, ...]:
    """Parse a PEP-440-style version string into a comparable ordering tuple."""
    text = str(version or "").strip().lstrip("vV")
    match = _PEP440_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"Unsupported version string: {version!r}")

    epoch = int(match.group("epoch") or 0)
    release = tuple(int(part) for part in match.group("release").split("."))
    pre_type = match.group("pre_type")
    pre_num = int(match.group("pre_num") or 0) if pre_type else 0
    post_raw = match.group("post_num")
    dev_raw = match.group("dev_num")

    # PEP 440 ordering within same release: dev < pre (a < b < rc) < final < post
    if pre_type is None and dev_raw is not None and post_raw is None:
        stage = (0, int(dev_raw or 0), 0, 0)
    elif pre_type is not None:
        pre_rank = _PRE_ORDER[pre_type.lower()]
        dev_flag = 0 if dev_raw is not None else 1
        dev_num = int(dev_raw or 0) if dev_raw is not None else 0
        stage = (1, pre_rank, pre_num, dev_flag, dev_num)
    elif post_raw is not None:
        stage = (3, int(post_raw or 0), 0, 0)
    else:
        stage = (2, 0, 0, 0)

    return (epoch, release, stage)


def is_prerelease(version: str) -> bool:
    """Return True if ``version`` is a dev/alpha/beta/rc pre-release."""
    try:
        key = parse_version_key(version)
    except ValueError:
        return True
    return key[2][0] < 2


def _select_pure_wheel(files: list[Any]) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_score = -1
    for entry in files:
        if not isinstance(entry, Mapping):
            continue
        if entry.get("yanked") is True:
            continue
        filename = str(entry.get("filename") or "").strip()
        if not filename.endswith(".whl"):
            continue
        if entry.get("packagetype") not in {None, "bdist_wheel"}:
            continue
        url = str(entry.get("url") or "").strip()
        digests = entry.get("digests") if isinstance(entry.get("digests"), Mapping) else {}
        sha256 = str(digests.get("sha256") or entry.get("sha256") or "").strip().lower()
        if not url or not _SHA256_RE.fullmatch(sha256):
            continue
        lower_name = filename.lower()
        if "py3-none-any.whl" in lower_name:
            score = 3
        elif "none-any.whl" in lower_name:
            score = 2
        else:
            continue
        if score > best_score:
            best_score = score
            best = {"filename": filename, "url": url, "sha256": sha256}
    return best


def check_package_update(
    package: str,
    *,
    channel: str = "stable",
    current_version: str | None = None,
    mirror_url: str | None = None,
    config_mirror: str | None = None,
    env: Mapping[str, str] | None = None,
    fetcher: Callable[[str], bytes] | None = None,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> PackageReleaseInfo:
    """Query PyPI JSON API (or configured mirror) for the latest verified wheel of ``package``."""
    if package not in MANAGED_PACKAGES:
        raise ValueError(f"Unsupported managed package {package!r}; expected one of {MANAGED_PACKAGES}.")
    if channel not in UPDATE_CHANNELS:
        raise ValueError(f"Unsupported update channel {channel!r}; expected one of {UPDATE_CHANNELS}.")

    base = resolve_pypi_mirror(
        mirror_url, config_mirror=config_mirror, env=env, allow_loopback=allow_loopback
    )
    api_url = f"{base}/pypi/{package}/json"
    raw = _fetch_bytes(
        api_url,
        fetcher=fetcher,
        max_bytes=MAX_JSON_BYTES,
        allow_loopback=allow_loopback,
        timeout=timeout,
    )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise EngineUpdateError(f"PyPI metadata for {package!r} was not valid JSON.") from None
    if not isinstance(payload, Mapping) or not isinstance(payload.get("releases"), Mapping):
        raise EngineUpdateError(f"PyPI metadata for {package!r} is missing 'releases'.")

    candidates: list[tuple[tuple[Any, ...], str, dict[str, Any]]] = []
    for ver, file_list in payload["releases"].items():
        if not isinstance(ver, str) or not isinstance(file_list, list):
            continue
        try:
            ver_key = parse_version_key(ver)
        except ValueError:
            continue
        if channel == "stable" and is_prerelease(ver):
            continue
        wheel = _select_pure_wheel(file_list)
        if wheel is None:
            continue
        candidates.append((ver_key, ver, wheel))

    if not candidates:
        raise EngineUpdateError(
            f"No verified pure-Python wheel release found for {package!r} on channel {channel!r}."
        )

    candidates.sort(key=lambda item: item[0], reverse=True)
    best_key, best_version, best_wheel = candidates[0]

    update_available = True
    if current_version:
        try:
            update_available = best_key > parse_version_key(current_version)
        except ValueError:
            update_available = best_version != current_version

    return PackageReleaseInfo(
        package=package,
        version=best_version,
        wheel_filename=best_wheel["filename"],
        wheel_url=best_wheel["url"],
        sha256=best_wheel["sha256"],
        channel=channel,
        update_available=update_available,
    )


def check_ytdlp_bundle_updates(
    *,
    channel: str = "stable",
    current_versions: Mapping[str, str] | None = None,
    mirror_url: str | None = None,
    config_mirror: str | None = None,
    env: Mapping[str, str] | None = None,
    fetcher: Callable[[str], bytes] | None = None,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> dict[str, PackageReleaseInfo]:
    """Check updates for paired ``yt-dlp`` and ``yt-dlp-ejs`` packages together."""
    versions = current_versions or {}
    return {
        pkg: check_package_update(
            pkg,
            channel=channel,
            current_version=versions.get(pkg),
            mirror_url=mirror_url,
            config_mirror=config_mirror,
            env=env,
            fetcher=fetcher,
            allow_loopback=allow_loopback,
            timeout=timeout,
        )
        for pkg in ("yt-dlp", "yt-dlp-ejs")
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65_536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_binary_sha256(binary_path: Path, expected_sha256: str) -> bool:
    """Verify that a binary file on disk matches its expected 64-hex SHA-256 digest."""
    expected = str(expected_sha256 or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected):
        raise ValueError("expected_sha256 must be a valid 64-character hex digest.")
    target = Path(binary_path)
    if target.is_dir() or not target.is_file():
        raise FileNotFoundError(f"Binary file not found: {target}")
    actual = _sha256_file(target)
    return hmac.compare_digest(actual, expected)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.stem}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _safe_extract_wheel(wheel_path: Path, target_dir: Path) -> dict[str, str]:
    """Safely extract wheel archive with zip-slip, symlink, and zip-bomb guards."""
    target_dir.mkdir(parents=True, exist_ok=True)
    root_resolved = target_dir.resolve()
    file_hashes: dict[str, str] = {}
    total_uncompressed = 0

    with zipfile.ZipFile(wheel_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_WHEEL_FILES:
            raise IntegrityError(f"Wheel contains too many entries ({len(infos)}).")

        for info in infos:
            name = info.filename
            if not name or "\x00" in name or name.startswith(("/", "\\")):
                raise IntegrityError(f"Unsafe wheel entry path: {name!r}")
            rel = Path(name)
            if rel.is_absolute() or ".." in rel.parts:
                raise IntegrityError(f"Path traversal detected in wheel entry: {name!r}")

            # Reject symlinks encoded in Unix external attributes.
            unix_mode = info.external_attr >> 16
            if stat.S_ISLNK(unix_mode):
                raise IntegrityError(f"Symlink entry forbidden inside wheel: {name!r}")

            if info.is_dir():
                continue

            total_uncompressed += info.file_size
            if total_uncompressed > MAX_WHEEL_UNCOMPRESSED_BYTES:
                raise IntegrityError("Wheel uncompressed size exceeded safety ceiling.")

            dest = (root_resolved / rel).resolve()
            if not dest.is_relative_to(root_resolved):
                raise IntegrityError(f"Wheel entry escapes target directory: {name!r}")
            dest.parent.mkdir(parents=True, exist_ok=True)

            digest = hashlib.sha256()
            with zf.open(info, "r") as src_stream, dest.open("wb") as dst_stream:
                while True:
                    chunk = src_stream.read(65_536)
                    if not chunk:
                        break
                    digest.update(chunk)
                    dst_stream.write(chunk)

            rel_posix = dest.relative_to(root_resolved).as_posix()
            file_hashes[rel_posix] = digest.hexdigest()

    if not file_hashes:
        raise IntegrityError("Wheel archive extracted zero files.")
    return file_hashes


def _replace_directory_atomic(staged_dir: Path, target_dir: Path) -> None:
    """Replace ``target_dir`` with ``staged_dir`` safely with rollback on failure."""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    backup_dir: Path | None = None
    if target_dir.exists() or target_dir.is_symlink():
        backup_dir = target_dir.parent / f".{target_dir.name}.old.{os.getpid()}"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        os.replace(target_dir, backup_dir)
    try:
        os.replace(staged_dir, target_dir)
    except BaseException:
        if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
            os.replace(backup_dir, target_dir)
        raise
    else:
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)


def install_wheel_override(
    release: PackageReleaseInfo,
    overrides_root: Path,
    *,
    fetcher: Callable[[str], bytes] | None = None,
    activate_now: bool = False,
    allow_loopback: bool = False,
    timeout: float = 60.0,
) -> StagedOverrideResult:
    """Download, verify SHA-256 before extraction, and stage a wheel override in ``pending/``.

    Leaves ``active/`` untouched while the current process is running unless
    ``activate_now=True`` is explicitly requested. Deletes the downloaded wheel
    immediately and raises ``IntegrityError`` on any SHA-256 mismatch.
    """
    if release.package not in MANAGED_PACKAGES:
        raise ValueError(f"Unsupported managed package: {release.package!r}")
    expected_sha = release.sha256.strip().lower()
    if not _SHA256_RE.fullmatch(expected_sha):
        raise IntegrityError("Release metadata has an invalid SHA-256 digest.")

    root = Path(overrides_root)
    downloads_dir = root / "downloads"
    pending_root = root / "pending"
    downloads_dir.mkdir(parents=True, exist_ok=True)
    pending_root.mkdir(parents=True, exist_ok=True)

    wheel_bytes = _fetch_bytes(
        release.wheel_url,
        fetcher=fetcher,
        max_bytes=MAX_WHEEL_BYTES,
        allow_loopback=allow_loopback,
        timeout=timeout,
    )

    tmp_wheel: Path | None = None
    temp_extract_dir: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=downloads_dir,
            prefix=f".{release.package}-",
            suffix=".whl.tmp",
            delete=False,
        ) as handle:
            tmp_wheel = Path(handle.name)
            handle.write(wheel_bytes)
            handle.flush()
            os.fsync(handle.fileno())

        actual_sha = _sha256_file(tmp_wheel)
        if not hmac.compare_digest(actual_sha, expected_sha):
            tmp_wheel.unlink(missing_ok=True)
            tmp_wheel = None
            raise IntegrityError(
                f"SHA-256 mismatch for {release.wheel_filename}: "
                f"expected {expected_sha[:12]}..., got {actual_sha[:12]}...; wheel deleted."
            )

        temp_extract_dir = Path(
            tempfile.mkdtemp(dir=pending_root, prefix=f".stage-{release.package}-")
        )
        file_hashes = _safe_extract_wheel(tmp_wheel, temp_extract_dir)

        pkg_manifest = {
            "package": release.package,
            "version": release.version,
            "wheel_filename": release.wheel_filename,
            "wheel_sha256": actual_sha,
            "files": file_hashes,
        }
        _atomic_write_json(temp_extract_dir / ".pending_manifest.json", pkg_manifest)

        pending_pkg_dir = pending_root / release.package
        _replace_directory_atomic(temp_extract_dir, pending_pkg_dir)
        temp_extract_dir = None

        activated = False
        if activate_now:
            activate_pending_overrides(root)
            activated = True

        return StagedOverrideResult(
            package=release.package,
            version=release.version,
            wheel_sha256=actual_sha,
            staged_dir=(root / "active" / release.package) if activated else pending_pkg_dir,
            activated=activated,
            file_count=len(file_hashes),
        )
    finally:
        if tmp_wheel is not None:
            try:
                tmp_wheel.unlink(missing_ok=True)
            except OSError:
                pass
        if temp_extract_dir is not None and temp_extract_dir.exists():
            shutil.rmtree(temp_extract_dir, ignore_errors=True)


def _verify_package_dir(pkg_dir: Path, record: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    files = record.get("files")
    if not isinstance(files, Mapping) or not files:
        return [f"{pkg_dir.name}: manifest entry has no recorded files."]
    if not pkg_dir.is_dir() or pkg_dir.is_symlink():
        return [f"{pkg_dir.name}: package directory is missing or is a symlink."]

    root_resolved = pkg_dir.resolve()
    expected_rel_paths: set[str] = set()
    for rel_path, expected_hash in files.items():
        if not isinstance(rel_path, str) or not isinstance(expected_hash, str):
            errors.append(f"{pkg_dir.name}: malformed manifest file record.")
            continue
        expected_clean = expected_hash.strip().lower()
        if not _SHA256_RE.fullmatch(expected_clean):
            errors.append(f"{pkg_dir.name}/{rel_path}: invalid recorded SHA-256.")
            continue
        candidate = root_resolved / rel_path
        if candidate.is_symlink() or not candidate.is_file():
            errors.append(f"{pkg_dir.name}/{rel_path}: missing or symlinked file.")
            continue
        if not candidate.resolve().is_relative_to(root_resolved):
            errors.append(f"{pkg_dir.name}/{rel_path}: path escapes package root.")
            continue
        actual_hash = _sha256_file(candidate)
        if not hmac.compare_digest(actual_hash, expected_clean):
            errors.append(f"{pkg_dir.name}/{rel_path}: SHA-256 mismatch (tampered or corrupted).")
            continue
        expected_rel_paths.add(rel_path)

    # Detect unexpected injected files inside the active override directory.
    for existing in root_resolved.rglob("*"):
        if existing.is_dir():
            continue
        rel_posix = existing.relative_to(root_resolved).as_posix()
        if rel_posix == ".pending_manifest.json" or "/__pycache__/" in f"/{rel_posix}" or rel_posix.endswith(".pyc"):
            continue
        if rel_posix not in expected_rel_paths:
            errors.append(f"{pkg_dir.name}/{rel_posix}: unexpected unverified file detected.")

    return errors


def _load_manifest(overrides_root: Path) -> dict[str, Any]:
    manifest_path = Path(overrides_root) / "manifest.json"
    if not manifest_path.is_file():
        return {"schema_version": 1, "packages": {}}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise IntegrityError(f"Override manifest.json is unreadable: {error}") from None
    if not isinstance(data, dict) or not isinstance(data.get("packages"), dict):
        raise IntegrityError("Override manifest.json has invalid structure.")
    return data


def activate_pending_overrides(overrides_root: Path) -> dict[str, str]:
    """Verify staged ``pending/`` packages and atomically swap them into ``active/``."""
    root = Path(overrides_root)
    pending_root = root / "pending"
    active_root = root / "active"
    if not pending_root.is_dir():
        return {}

    manifest = _load_manifest(root)
    activated: dict[str, str] = {}

    for pkg in MANAGED_PACKAGES:
        pending_pkg = pending_root / pkg
        if not pending_pkg.is_dir():
            continue
        pending_manifest_path = pending_pkg / ".pending_manifest.json"
        if not pending_manifest_path.is_file():
            raise IntegrityError(f"Staged pending package {pkg!r} is missing .pending_manifest.json.")
        try:
            record = json.loads(pending_manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise IntegrityError(f"Pending manifest for {pkg!r} is unreadable: {error}") from None
        if not isinstance(record, Mapping):
            raise IntegrityError(f"Pending manifest for {pkg!r} is invalid.")

        errors = _verify_package_dir(pending_pkg, record)
        if errors:
            raise IntegrityError(f"Pending override {pkg!r} failed integrity check: {'; '.join(errors)}")

        pending_manifest_path.unlink(missing_ok=True)
        active_root.mkdir(parents=True, exist_ok=True)
        _replace_directory_atomic(pending_pkg, active_root / pkg)

        manifest["packages"][pkg] = {
            "version": str(record.get("version") or ""),
            "wheel_filename": str(record.get("wheel_filename") or ""),
            "wheel_sha256": str(record.get("wheel_sha256") or ""),
            "files": dict(record["files"]),
        }
        activated[pkg] = manifest["packages"][pkg]["version"]

    if activated:
        _atomic_write_json(root / "manifest.json", manifest)
    return activated


def verify_override_integrity(
    overrides_root: Path, *, packages: Iterable[str] | None = None
) -> OverrideVerificationReport:
    """Verify every recorded active override file against ``manifest.json`` SHA-256 hashes."""
    root = Path(overrides_root)
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        return OverrideVerificationReport(
            valid=False,
            active_packages={},
            errors=("manifest.json not found",),
            active_paths=(),
        )
    try:
        manifest = _load_manifest(root)
    except IntegrityError as error:
        return OverrideVerificationReport(
            valid=False,
            active_packages={},
            errors=(str(error),),
            active_paths=(),
        )

    pkg_records = manifest.get("packages", {})
    selected = list(packages) if packages is not None else list(pkg_records.keys())
    if not selected:
        return OverrideVerificationReport(
            valid=False,
            active_packages={},
            errors=("No active override packages recorded.",),
            active_paths=(),
        )

    all_errors: list[str] = []
    versions: dict[str, str] = {}
    active_paths: list[Path] = []
    active_root = root / "active"

    for pkg in selected:
        record = pkg_records.get(pkg)
        if not isinstance(record, Mapping):
            all_errors.append(f"{pkg}: missing from manifest.json")
            continue
        pkg_dir = active_root / pkg
        pkg_errors = _verify_package_dir(pkg_dir, record)
        if pkg_errors:
            all_errors.extend(pkg_errors)
        else:
            versions[pkg] = str(record.get("version") or "")
            active_paths.append(pkg_dir)

    return OverrideVerificationReport(
        valid=(len(all_errors) == 0 and len(active_paths) > 0),
        active_packages=versions,
        errors=tuple(all_errors),
        active_paths=tuple(active_paths),
    )


def resolve_engine_override_path(
    overrides_root: Path,
    *,
    fallback_path: Path | None = None,
    activate_pending: bool = True,
) -> EngineResolution:
    """Activate staged overrides if valid, verify integrity, or fall back to system engines."""
    root = Path(overrides_root)
    fallback_tuple = (Path(fallback_path),) if fallback_path is not None else ()

    if activate_pending:
        try:
            activate_pending_overrides(root)
        except IntegrityError as error:
            return EngineResolution(
                source="system",
                paths=fallback_tuple,
                versions={},
                fallback_reason=f"Pending override rejected: {error}",
            )

    report = verify_override_integrity(root)
    if report.valid:
        return EngineResolution(
            source="override",
            paths=report.active_paths,
            versions=report.active_packages,
            fallback_reason=None,
        )

    reason = "; ".join(report.errors) if report.errors else "No verified overrides installed."
    return EngineResolution(
        source="system",
        paths=fallback_tuple,
        versions={},
        fallback_reason=reason,
    )


def check_deno_release(
    *,
    arch: str = "aarch64-apple-darwin",
    current_version: str | None = None,
    api_url: str = DEFAULT_DENO_RELEASE_API,
    fetcher: Callable[[str], bytes] | None = None,
    allow_loopback: bool = False,
    timeout: float = 20.0,
) -> DenoReleaseInfo:
    """Check latest Deno release metadata and extract expected SHA-256 for ``arch``."""
    raw = _fetch_bytes(
        api_url,
        fetcher=fetcher,
        max_bytes=MAX_JSON_BYTES,
        allow_loopback=allow_loopback,
        timeout=timeout,
    )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise EngineUpdateError("Deno release metadata was not valid JSON.") from None
    if not isinstance(payload, Mapping):
        raise EngineUpdateError("Deno release metadata root must be a JSON object.")

    tag = str(payload.get("tag_name") or "").strip()
    version = tag.lstrip("vV")
    if not version:
        raise EngineUpdateError("Deno release metadata is missing tag_name.")

    assets = payload.get("assets")
    if not isinstance(assets, list):
        raise EngineUpdateError("Deno release metadata is missing assets.")

    target_name = f"deno-{arch}.zip"
    target_asset: Mapping[str, Any] | None = None
    sha_asset: Mapping[str, Any] | None = None
    for asset in assets:
        if not isinstance(asset, Mapping):
            continue
        name = str(asset.get("name") or "").strip()
        if name == target_name:
            target_asset = asset
        elif name in {f"{target_name}.sha256sum", "SHASUMS256.txt"}:
            sha_asset = asset

    if target_asset is None:
        raise EngineUpdateError(f"Deno release {version} has no asset named {target_name!r}.")
    asset_url = str(target_asset.get("browser_download_url") or "").strip()
    if not asset_url:
        raise EngineUpdateError(f"Deno asset {target_name!r} is missing download URL.")

    sha256 = ""
    raw_digest = str(target_asset.get("digest") or "").strip().lower()
    if raw_digest.startswith("sha256:"):
        candidate = raw_digest.split(":", 1)[1].strip()
        if _SHA256_RE.fullmatch(candidate):
            sha256 = candidate

    if not sha256 and sha_asset is not None:
        sha_url = str(sha_asset.get("browser_download_url") or "").strip()
        if sha_url:
            sha_text = _fetch_bytes(
                sha_url,
                fetcher=fetcher,
                max_bytes=128 * 1024,
                allow_loopback=allow_loopback,
                timeout=timeout,
            ).decode("utf-8", errors="ignore")
            for line in sha_text.splitlines():
                parts = line.strip().split()
                if len(parts) >= 1 and _SHA256_RE.fullmatch(parts[0].lower()):
                    if len(parts) == 1 or target_name in parts[-1]:
                        sha256 = parts[0].lower()
                        break

    if not _SHA256_RE.fullmatch(sha256):
        raise IntegrityError(f"Deno release {version} did not provide a valid SHA-256 digest.")

    update_available = True
    if current_version:
        try:
            update_available = parse_version_key(version) > parse_version_key(current_version)
        except ValueError:
            update_available = version != current_version.lstrip("vV")

    return DenoReleaseInfo(
        version=version,
        arch=arch,
        asset_name=target_name,
        asset_url=asset_url,
        sha256=sha256,
        update_available=update_available,
    )
