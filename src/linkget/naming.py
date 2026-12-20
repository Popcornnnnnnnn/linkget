"""Clean-room gallery item selection, subfolder layout, and filename templating."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import os
from pathlib import Path
import re
from typing import Any, TypeVar
import unicodedata

T = TypeVar("T")

SUBFOLDER_MODES: tuple[str, ...] = ("none", "site", "site-author")

FILENAME_TEMPLATES: dict[str, str] = {
    "default": "{title}",
    "title_quality": "{title}_{quality}",
    "author_title": "{author}_{title}",
    "date_title": "{date}_{title}",
}

SUPPORTED_TEMPLATE_FIELDS: frozenset[str] = frozenset(
    {"title", "author", "site", "quality", "date", "id", "index"}
)

MAX_COMPONENT_BYTES = 200
MAX_FILENAME_BYTES = 255
MAX_SELECTION_ITEMS = 100_000
MAX_ALLOCATION_ATTEMPTS = 100_000

_SINGLE_INDEX_RE = re.compile(r"^[0-9]+$", re.ASCII)
_RANGE_INDEX_RE = re.compile(r"^([0-9]+)\s*-\s*([0-9]+)$", re.ASCII)
_UNSAFE_COMPONENT_RE = re.compile(r'[/\\:*?"<>|]')
_WHITESPACE_RE = re.compile(r"\s+")
_MULTI_DOT_RE = re.compile(r"\.{2,}")
_PURE_SEPARATOR_RE = re.compile(r"^[\s_-]+$")
_VALID_EXT_RE = re.compile(r"^[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)?$", re.ASCII)
_PARTIAL_DOWNLOAD_SUFFIXES = frozenset(
    {".part", ".tmp", ".temp", ".download", ".crdownload", ".ytdl"}
)
_BIDI_CONTROL_CHARS = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)

__all__ = [
    "FILENAME_TEMPLATES",
    "MAX_COMPONENT_BYTES",
    "SUBFOLDER_MODES",
    "SUPPORTED_TEMPLATE_FIELDS",
    "allocate_unique_path",
    "find_existing_indexed_files",
    "parse_item_selection",
    "render_filename",
    "resolve_output_directory",
    "sanitize_path_component",
    "select_gallery_items",
]


def _validate_positive_int(value: Any, name: str, *, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    minimum = 0 if allow_zero else 1
    if value < minimum:
        bound = "non-negative" if allow_zero else "1 or greater"
        raise ValueError(f"{name} must be {bound}, got {value}.")
    return value


def parse_item_selection(spec: str, total: int | None = None) -> tuple[int, ...]:
    """Parse a 1-based gallery item selection string into sorted unique indices.

    Accepts comma-separated positive integers and inclusive ranges such as
    ``"1,3-5,8"``. Raises ``ValueError`` on empty, malformed, zero, negative,
    reversed, oversized, or out-of-range specifications.
    """
    if not isinstance(spec, str):
        raise ValueError("Item selection specification must be a string.")
    if total is not None:
        _validate_positive_int(total, "total", allow_zero=True)

    stripped = spec.strip()
    if not stripped:
        raise ValueError("Item selection specification cannot be empty.")

    selected: set[int] = set()
    for raw_token in stripped.split(","):
        token = raw_token.strip()
        if not token:
            raise ValueError(f"Empty item selection token in {spec!r}.")

        single_match = _SINGLE_INDEX_RE.fullmatch(token)
        if single_match is not None:
            index = int(token)
            if index < 1:
                raise ValueError(f"Item index must be 1 or greater, got {index}.")
            if total is not None:
                if total == 0:
                    raise ValueError("Cannot select items from an empty gallery.")
                if index > total:
                    raise ValueError(
                        f"Item index {index} is out of range (1..{total})."
                    )
            selected.add(index)
            if len(selected) > MAX_SELECTION_ITEMS:
                raise ValueError(
                    f"Item selection exceeds maximum allowed count ({MAX_SELECTION_ITEMS})."
                )
            continue

        range_match = _RANGE_INDEX_RE.fullmatch(token)
        if range_match is not None:
            start = int(range_match.group(1))
            end = int(range_match.group(2))
            if start < 1 or end < 1:
                raise ValueError(
                    f"Item range indices must be 1 or greater, got {token!r}."
                )
            if start > end:
                raise ValueError(f"Reversed item range {token!r} is not allowed.")
            if total is not None:
                if total == 0:
                    raise ValueError("Cannot select items from an empty gallery.")
                if end > total:
                    raise ValueError(
                        f"Item range {token!r} is out of range (1..{total})."
                    )
            span = end - start + 1
            if span > MAX_SELECTION_ITEMS or len(selected) + span > MAX_SELECTION_ITEMS:
                raise ValueError(
                    f"Item selection exceeds maximum allowed count ({MAX_SELECTION_ITEMS})."
                )
            selected.update(range(start, end + 1))
            continue

        raise ValueError(f"Invalid item selection token: {token!r}.")

    return tuple(sorted(selected))


def select_gallery_items(
    items: Sequence[T], spec: str | None
) -> list[tuple[int, T]]:
    """Select gallery items while preserving their original 1-based indices.

    When ``spec`` is ``None``, returns all items with their 1-based indices.
    Otherwise validates ``spec`` against ``len(items)`` and returns the chosen
    ``(original_1based_index, item)`` pairs in ascending index order.
    """
    if spec is None:
        return [(index, item) for index, item in enumerate(items, start=1)]
    indices = parse_item_selection(spec, total=len(items))
    return [(index, items[index - 1]) for index in indices]


def find_existing_indexed_files(
    directory: Path, stem: str, indices: Iterable[int]
) -> dict[int, Path]:
    """Locate already-downloaded indexed files matching ``<stem>_<index>[.ext]``.

    Matches zero-padded or unpadded 1-based indices (for example ``_03.jpg``,
    ``_003.png``, or ``_3.webp``), ignores subdirectories, symlinks, and
    temporary partial-download suffixes, and normalizes Unicode to NFC so
    macOS decomposed filenames match cleanly.
    """
    if not isinstance(stem, str) or not stem.strip():
        raise ValueError("stem must be a non-empty string.")
    if "/" in stem or "\\" in stem or "\x00" in stem:
        raise ValueError(f"stem must not contain path separators or NUL: {stem!r}.")

    target_indices: set[int] = set()
    for index in indices:
        target_indices.add(_validate_positive_int(index, "index"))

    if not target_indices:
        return {}

    root = Path(directory)
    if not root.is_dir():
        return {}

    normalized_stem = unicodedata.normalize("NFC", stem)
    pattern = re.compile(
        rf"^{re.escape(normalized_stem)}_0*([1-9][0-9]*)(?:\.[^.]+)?$"
    )

    found: dict[int, Path] = {}
    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        if entry.is_symlink() or not entry.is_file():
            continue
        if entry.suffix.lower() in _PARTIAL_DOWNLOAD_SUFFIXES:
            continue
        normalized_name = unicodedata.normalize("NFC", entry.name)
        match = pattern.fullmatch(normalized_name)
        if match is None:
            continue
        idx = int(match.group(1))
        if idx in target_indices and idx not in found:
            found[idx] = entry

    return found


def _strip_control_chars(text: str) -> str:
    chars: list[str] = []
    for ch in text:
        if ch in {"\r", "\n", "\t"}:
            chars.append(" ")
        elif ch == "\x00" or ch in _BIDI_CONTROL_CHARS or unicodedata.category(ch) == "Cc":
            continue
        else:
            chars.append(ch)
    return "".join(chars)


def _truncate_utf8(text: str, max_chars: int, max_bytes: int) -> str:
    if len(text) > max_chars:
        text = text[:max_chars]
    encoded = text.encode("utf-8")
    if len(encoded) > max_bytes:
        text = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return text.strip(" .")


def _clean_component_raw(value: str) -> str:
    text = unicodedata.normalize("NFC", value)
    text = _strip_control_chars(text)
    text = _UNSAFE_COMPONENT_RE.sub(" ", text)
    text = _MULTI_DOT_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text)
    text = text.strip(" .")
    if text in {"", ".", ".."}:
        return ""
    return text


def sanitize_path_component(
    value: str, max_length: int = 120, fallback: str = "untitled"
) -> str:
    """Sanitize a single path component safely for macOS/cross-platform filesystems.

    Removes path separators, NUL/control/BiDi characters, Windows/macOS unsafe
    characters (``:*?"<>|``), leading/trailing dots and spaces, and ``.``/``..``
    traversal tokens. Preserves Unicode/CJK characters and enforces both
    ``max_length`` (characters) and a ``<= 200``-byte UTF-8 ceiling.
    """
    _validate_positive_int(max_length, "max_length")

    raw = "" if value is None else str(value)
    cleaned = _clean_component_raw(raw)
    if cleaned:
        cleaned = _truncate_utf8(cleaned, max_length, MAX_COMPONENT_BYTES)
        if cleaned and cleaned not in {".", ".."}:
            return cleaned

    fb_raw = "untitled" if fallback is None else str(fallback)
    fb_clean = _clean_component_raw(fb_raw)
    if fb_clean:
        fb_clean = _truncate_utf8(fb_clean, max_length, MAX_COMPONENT_BYTES)
        if fb_clean and fb_clean not in {".", ".."}:
            return fb_clean

    return _truncate_utf8("untitled", max_length, MAX_COMPONENT_BYTES) or "u"


def resolve_output_directory(
    base_dir: Path,
    subfolder_mode: str,
    *,
    site: str | None = None,
    author: str | None = None,
) -> Path:
    """Resolve an output directory under ``base_dir`` according to ``subfolder_mode``.

    Supported modes:
    - ``"none"``: ``base_dir.resolve()``
    - ``"site"``: ``base_dir.resolve() / <site>`` (missing site falls back to ``"unknown"``)
    - ``"site-author"``: ``base_dir.resolve() / <site> / <author>`` (missing site
      or author falls back to ``"unknown"``)

    Neutralizes path traversal attempts in ``site`` / ``author`` and verifies that
    the resolved directory cannot escape ``base_dir`` (including via symlinks).
    """
    if subfolder_mode not in SUBFOLDER_MODES:
        raise ValueError(
            f"Unsupported subfolder mode {subfolder_mode!r}; expected one of {SUBFOLDER_MODES}."
        )

    base_resolved = Path(base_dir).resolve()
    if subfolder_mode == "none":
        return base_resolved

    parts: list[str] = [sanitize_path_component(site or "", fallback="unknown")]
    if subfolder_mode == "site-author":
        parts.append(sanitize_path_component(author or "", fallback="unknown"))

    candidate = base_resolved
    for part in parts:
        if "/" in part or "\\" in part or "\x00" in part or part in {".", ".."}:
            raise ValueError(f"Unsafe subfolder component: {part!r}.")
        candidate = candidate / part

    resolved = candidate.resolve()
    if resolved == base_resolved or not resolved.is_relative_to(base_resolved):
        raise ValueError(
            f"Resolved output directory {resolved} escapes base directory {base_resolved}."
        )
    return resolved


def _parse_template(pattern: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    length = len(pattern)
    literal_start = 0

    while pos < length:
        ch = pattern[pos]
        if ch == "{":
            if pos > literal_start:
                tokens.append(("literal", pattern[literal_start:pos]))
            end = pattern.find("}", pos + 1)
            if end == -1:
                raise ValueError(f"Unclosed '{{' in filename template: {pattern!r}.")
            nested = pattern.find("{", pos + 1, end)
            if nested != -1:
                raise ValueError(f"Nested '{{' in filename template: {pattern!r}.")
            field = pattern[pos + 1 : end]
            if field not in SUPPORTED_TEMPLATE_FIELDS:
                raise ValueError(
                    f"Unsupported or unsafe template placeholder: {{{field}}}."
                )
            tokens.append(("field", field))
            pos = end + 1
            literal_start = pos
        elif ch == "}":
            raise ValueError(f"Unmatched '}}' in filename template: {pattern!r}.")
        else:
            pos += 1

    if literal_start < length:
        tokens.append(("literal", pattern[literal_start:]))

    return tokens


def _normalize_extension(ext: str) -> str:
    if ext is None:
        return ""
    if not isinstance(ext, str):
        raise ValueError("File extension must be a string.")
    trimmed = ext.strip()
    if not trimmed or trimmed == ".":
        return ""
    if "/" in trimmed or "\\" in trimmed or "\x00" in trimmed or ".." in trimmed:
        raise ValueError(f"Unsafe file extension: {ext!r}.")
    cleaned = trimmed.lstrip(".")
    if not cleaned or len(cleaned) > 20 or _VALID_EXT_RE.fullmatch(cleaned) is None:
        raise ValueError(f"Invalid file extension: {ext!r}.")
    return f".{cleaned}"


def _format_index(index: int | None, total: int | None) -> str:
    if index is not None:
        _validate_positive_int(index, "index")
    if total is not None:
        _validate_positive_int(total, "total")
    if index is not None and total is not None and index > total:
        raise ValueError(f"Item index {index} exceeds total {total}.")
    if index is None:
        return ""
    width = max(2, len(str(total)) if total is not None else 2)
    return f"{index:0{width}d}"


def _assemble_tokens(
    tokens: list[tuple[str, str]], values: Mapping[str, str]
) -> str:
    pieces: list[str] = []
    pending_sep = ""
    had_empty_field = False

    for kind, content in tokens:
        if kind == "literal":
            if _PURE_SEPARATOR_RE.fullmatch(content):
                if pieces and not pending_sep:
                    pending_sep = content
            else:
                if pending_sep and pieces:
                    pieces.append(pending_sep)
                pending_sep = ""
                pieces.append(content)
        else:
            value = values.get(content, "")
            if value:
                if pending_sep and pieces:
                    pieces.append(pending_sep)
                pending_sep = ""
                pieces.append(value)
            else:
                had_empty_field = True

    combined = "".join(pieces)
    if had_empty_field:
        combined = combined.strip(" _-")
    return combined


def render_filename(
    template: str,
    metadata: Mapping[str, Any],
    ext: str,
    *,
    index: int | None = None,
    total: int | None = None,
) -> str:
    """Render a safe filename from a preset name or custom template string.

    Uses a strict single-pass placeholder parser (never ``str.format`` or
    ``str.format_map``) so attribute access, indexing, format-spec, and
    second-order template injections are rejected or neutralized. When ``index``
    is provided and ``{index}`` does not appear in the template, ``_<index>`` is
    appended before ``ext`` while keeping the original sequence number intact.
    """
    if not isinstance(template, str) or not template.strip():
        raise ValueError("Template must be a non-empty string.")
    if not isinstance(metadata, Mapping):
        raise ValueError("metadata must be a mapping.")

    pattern = FILENAME_TEMPLATES.get(template, template)
    tokens = _parse_template(pattern)
    normalized_ext = _normalize_extension(ext)
    index_str = _format_index(index, total)

    has_index_placeholder = any(
        kind == "field" and name == "index" for kind, name in tokens
    )

    values: dict[str, str] = {}
    for field in SUPPORTED_TEMPLATE_FIELDS:
        if field == "index":
            values[field] = index_str
        else:
            raw_val = metadata.get(field)
            values[field] = (
                "" if raw_val is None else _clean_component_raw(str(raw_val))
            )

    suffix_index = f"_{index_str}" if (index_str and not has_index_placeholder) else ""
    max_stem_bytes = MAX_COMPONENT_BYTES - len(suffix_index.encode("utf-8"))
    max_stem_chars = 120 - len(suffix_index)

    # If {index} is embedded inside the template, shrink the longest text field(s)
    # before truncation so the index marker is never clipped off.
    if has_index_placeholder and index_str:
        rendered_raw = _clean_component_raw(_assemble_tokens(tokens, values))
        shrinkable = [
            f
            for f in ("title", "author", "site", "quality", "date", "id")
            if values.get(f)
        ]
        while (
            len(rendered_raw) > max_stem_chars
            or len(rendered_raw.encode("utf-8")) > max_stem_bytes
        ) and shrinkable:
            longest = max(shrinkable, key=lambda f: len(values[f].encode("utf-8")))
            excess_chars = max(0, len(rendered_raw) - max_stem_chars)
            excess_bytes = max(0, len(rendered_raw.encode("utf-8")) - max_stem_bytes)
            current = values[longest]
            target_chars = max(1, len(current) - max(excess_chars, 1))
            target_bytes = max(1, len(current.encode("utf-8")) - max(excess_bytes, 1))
            shrunk = _truncate_utf8(current, target_chars, target_bytes)
            if shrunk == current:
                shrinkable.remove(longest)
                continue
            values[longest] = shrunk
            rendered_raw = _clean_component_raw(_assemble_tokens(tokens, values))

    assembled = _assemble_tokens(tokens, values)
    stem = sanitize_path_component(
        assembled,
        max_length=max(1, max_stem_chars),
        fallback="untitled",
    )
    stem = _truncate_utf8(stem, max(1, max_stem_chars), max(1, max_stem_bytes)) or "untitled"

    full_stem = f"{stem}{suffix_index}"
    return f"{full_stem}{normalized_ext}"


def allocate_unique_path(directory: Path, filename: str) -> Path:
    """Return a non-overwriting file path inside ``directory``.

    Returns ``directory / filename`` when unoccupied; otherwise appends
    ``" (2)"``, ``" (3)"``, etc. before the file extension. Treats existing
    symlinks (including dangling symlinks) as occupied and rejects unsafe or
    multi-segment ``filename`` values.
    """
    if not isinstance(filename, str) or not filename.strip() or filename in {".", ".."}:
        raise ValueError(f"Invalid filename: {filename!r}.")
    if "/" in filename or "\\" in filename or "\x00" in filename:
        raise ValueError(f"Filename must not contain path separators or NUL: {filename!r}.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in filename):
        raise ValueError(f"Filename must not contain control characters: {filename!r}.")
    if Path(filename).name != filename:
        raise ValueError(f"Filename must be a single path component: {filename!r}.")
    if len(filename.encode("utf-8")) > MAX_FILENAME_BYTES:
        raise ValueError(
            f"Filename exceeds maximum byte length ({MAX_FILENAME_BYTES}): {filename!r}."
        )

    root = Path(directory)
    root_resolved = root.resolve()

    def _safe_candidate(name: str) -> Path:
        candidate = root / name
        resolved_parent = candidate.parent.resolve()
        if resolved_parent != root_resolved:
            raise ValueError(f"Candidate path {candidate} escapes directory {root}.")
        return candidate

    candidate = _safe_candidate(filename)
    if not os.path.lexists(candidate):
        return candidate

    parsed = Path(filename)
    stem = parsed.stem
    suffix = parsed.suffix
    suffix_bytes = len(suffix.encode("utf-8"))

    for counter in range(2, MAX_ALLOCATION_ATTEMPTS + 2):
        tag = f" ({counter})"
        tag_bytes = len(tag.encode("utf-8"))
        allowed_stem_bytes = MAX_FILENAME_BYTES - suffix_bytes - tag_bytes
        if allowed_stem_bytes < 1:
            raise ValueError(f"File extension is too long to allocate unique name: {filename!r}.")
        candidate_stem = stem
        if len(candidate_stem.encode("utf-8")) > allowed_stem_bytes:
            candidate_stem = _truncate_utf8(
                candidate_stem, len(candidate_stem), allowed_stem_bytes
            ) or "file"
        candidate_name = f"{candidate_stem}{tag}{suffix}"
        candidate = _safe_candidate(candidate_name)
        if not os.path.lexists(candidate):
            return candidate

    raise RuntimeError(
        f"Could not allocate a unique filename for {filename!r} in {root} "
        f"after {MAX_ALLOCATION_ATTEMPTS} attempts."
    )
