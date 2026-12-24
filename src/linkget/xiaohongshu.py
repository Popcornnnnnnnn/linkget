"""Download one Xiaohongshu note's original images or video."""

from http.cookiejar import MozillaCookieJar
from http.client import HTTPException
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener
import concurrent.futures
import hashlib
import time
import uuid

if __package__:
    from .transfers import TransferSet
    from .ownership import Writer
    from .links import MOBILE_UA
    from .progress import plan
    from .runtime import cancellation_check
    from .media import DownloadResult, reference
else:
    from transfers import TransferSet
    from ownership import Writer
    from links import MOBILE_UA
    from progress import plan
    from runtime import cancellation_check
    from media import DownloadResult, reference

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"


class BrowserRequired(RuntimeError):
    pass


def initial_state(html):
    match = re.search(r"window\.__INITIAL_STATE__\s*=\s*", html)
    if not match:
        return {}
    # SSR includes undefined and empty Maps and Sets in unrelated stores. Normalize only
    # these known literals, preserving strings and never executing page code.
    source = re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b|\bnew\s+(?:Map|Set)\s*\(\s*\[\s*\]\s*\)',
                    lambda token: (token[0] if token[0].startswith('"') else
                                   "null" if token[0] == "undefined" else
                                   "[]" if "Set" in token[0] else "{}"), html[match.end():])
    try:
        value = json.JSONDecoder().raw_decode(source)[0]
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def media_url(value):
    parsed = urlsplit(value or "")
    host = parsed.hostname or ""
    if (parsed.scheme not in {"http", "https"} or parsed.username or parsed.password
            or parsed.port not in {None, 80, 443}
            or not (host.endswith(".xhscdn.com") or host.endswith(".xiaohongshu.com"))):
        raise RuntimeError("Xiaohongshu returned an unsupported media source; nothing has been imported.")
    return parsed._replace(scheme="https").geturl()


def original_url(key, kind):
    if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+", key)
            or any(part in {"", ".", ".."} for part in key.split("/"))):
        raise RuntimeError(f"Xiaohongshu did not expose an original {kind} source. Refusing a potentially watermarked display version.")
    host = "sns-video-bd.xhscdn.com" if kind == "video" else "sns-img-bd.xhscdn.com"
    return "https://" + host + "/" + key


def image_key(item):
    if item.get("fileId"):
        return item["fileId"]
    variants = {entry.get("imageScene"): entry.get("url") for entry in item.get("infoList", [])}
    url = item.get("urlDefault") or variants.get("WB_DFT") or variants.get("H5_DTL") or item.get("url")
    if not url:
        return None
    parsed = urlsplit(media_url(url))
    path = parsed.path.lstrip("/").partition("!")[0]
    if parsed.hostname == "sns-img-bd.xhscdn.com":
        return path
    if (parsed.hostname or "").startswith("sns-webpic-"):
        # Display URLs prepend an expiry timestamp and signature to the file ID.
        match = re.fullmatch(r"\d{8,14}/[a-fA-F0-9]{32}/(.+)", path)
        if match:
            return match[1]
    return None


def display_image_url(item):
    """Largest exposed display rendition when its dimensions prove it larger."""
    entries = [entry for entry in item.get("infoList") or [] if isinstance(entry, dict) and entry.get("url")]
    if item.get("urlDefault"):
        entries.append({"url": item["urlDefault"]})
    sized = [entry for entry in entries if int(entry.get("width") or 0) * int(entry.get("height") or 0) > 0]
    if sized:
        return max(sized, key=lambda entry: int(entry["width"]) * int(entry["height"]))["url"]
    variants = {entry.get("imageScene"): entry.get("url") for entry in item.get("infoList") or []}
    return item.get("urlDefault") or variants.get("WB_DFT") or variants.get("H5_DTL") or item.get("url")


def note_media(note, prefer_original=True):
    if note.get("type") == "video":
        if not prefer_original:
            streams = ((note.get("video") or {}).get("media") or {}).get("stream") or {}
            variants = [entry for entries in streams.values() if isinstance(entries, list)
                        for entry in entries if isinstance(entry, dict) and entry.get("masterUrl")]
            if not variants:
                raise RuntimeError("Xiaohongshu did not expose a fallback video source.")
            best = max(variants, key=lambda entry: (entry.get("width", 0) * entry.get("height", 0), entry.get("videoBitrate", 0)))
            return [("video", media_url(best["masterUrl"]))]
        key = ((note.get("video") or {}).get("consumer") or {}).get("originVideoKey")
        return [("video", original_url(key, "video"))]
    images = note.get("imageList") or []
    if not images:
        raise RuntimeError("Xiaohongshu returned no photos in this note.")
    media = []
    for item in images:
        if not prefer_original:
            url = display_image_url(item)
            if not url:
                raise RuntimeError("Xiaohongshu returned an incomplete media set; nothing has been imported.")
            media.append(("image", media_url(url)))
        else:
            key = image_key(item)
            if not key:
                raise RuntimeError("Xiaohongshu returned an incomplete original image set; refusing display versions. Nothing has been imported.")
            media.append(("image", original_url(key, "image")))

        if item.get("livePhoto"):
            streams = item.get("stream") or {}
            variants = [entry for entries in streams.values() if isinstance(entries, list)
                        for entry in entries if isinstance(entry, dict) and entry.get("masterUrl")]
            if variants:
                best = max(variants, key=lambda entry: (entry.get("width", 0) * entry.get("height", 0), entry.get("videoBitrate", 0)))
                media.append(("video", media_url(best["masterUrl"])))
    return media


def extension(head, kind):
    if len(head) >= 12 and head[4:8] == b"ftyp":
        if kind == "video":
            return ".mp4"
        brands = {head[8:12]} | {head[i:i + 4] for i in range(16, min(len(head), int.from_bytes(head[:4], "big")), 4)}
        if brands & {b"avif", b"avis"}:
            return ".avif"
        if brands & {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs"}:
            return ".heic"
        if brands & {b"mif1", b"msf1"}:
            return ".heif"
    if kind == "image":
        if head.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if head.startswith((b"GIF87a", b"GIF89a")):
            return ".gif"
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return ".webp"
    raise RuntimeError("Xiaohongshu returned an unsupported format or a verification page; nothing has been imported.")


def download(url, directory, cookie_path=None):
    check_cancelled = cancellation_check()
    check_cancelled()
    note_id = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    jar = MozillaCookieJar(str(cookie_path) if cookie_path else None)
    if cookie_path:
        jar.load(ignore_discard=True)
    opener = build_opener(HTTPCookieProcessor(jar))

    def request(target, user_agent=USER_AGENT):
        return opener.open(Request(target, headers={"User-Agent": user_agent,
                                                    "Referer": "https://www.xiaohongshu.com/"}), timeout=20)
    try:
        with request(url) as response:
            state = initial_state(response.read(8_000_000).decode("utf-8", "replace"))
        notes = state.get("note", {}).get("noteDetailMap", {})
        note = (notes.get(note_id) or {}).get("note")
        if not isinstance(note, dict) or note.get("noteId", note_id) != note_id:
            # App shares can expose their media on the mobile page while the
            # desktop page redirects an anonymous request to /login.
            mobile_url = urlsplit(url)._replace(path="/discovery/item/" + note_id).geturl()
            with request(mobile_url, MOBILE_UA) as response:
                mobile = initial_state(response.read(8_000_000).decode("utf-8", "replace"))
            candidate = mobile.get("noteData", {}).get("data", {}).get("noteData")
            if isinstance(candidate, dict) and candidate.get("noteId") == note_id:
                note = candidate
        if not isinstance(note, dict) or note.get("noteId", note_id) != note_id:
            if state.get("user", {}).get("loggedIn") is False:
                raise BrowserRequired("This Xiaohongshu note was not available to the public request. Try your browser login or a fresh share link, keeping its access token.")
            raise RuntimeError("Xiaohongshu did not expose this note. Copy a fresh share link from the post and complete any website verification, then retry.")
        media, originals, source_notes, item_indexes = [], [], [], []
        items = [note] if note.get("type") == "video" else [dict(note, imageList=[item]) for item in note.get("imageList", [])]
        for item_index, item in enumerate(items):
            try:
                added = note_media(item)
                used_original = True
            except RuntimeError:
                added = note_media(item, prefer_original=False)
                used_original = False
            media.extend(added)
            originals.extend([used_original] * len(added))
            # Track actual outputs, including live photos with no video stream.
            source_notes.extend([item] * len(added))
            item_indexes.extend([item_index] * len(added))
        if not media:
            raise RuntimeError("Xiaohongshu returned no media.")
        batch_id = uuid.uuid4().hex
        acquired_at = time.time()

        def _download_one(index, kind, target, used_original):
            check_cancelled()
            try:
                response = request(target)
            except HTTPError as error:
                error.close()
                if not used_original or error.code not in {403, 404, 410}:
                    raise
                fallbacks = note_media(source_notes[index - 1], prefer_original=False)
                fallback = next((url for media_kind, url in fallbacks if media_kind == kind), target)
                if fallback == target:
                    raise
                response = request(fallback)
                target = fallback
                used_original = False
            with response:
                response_status = getattr(response, 'status', getattr(response, 'code', None))
                final_url = response.geturl() if hasattr(response, 'geturl') else None
                # Keep signed URLs out of result files. Only a real response URL
                # inside the existing media allowlist can establish provenance.
                final_host = None
                if final_url and urlsplit(final_url).scheme == 'https':
                    media_url(final_url)
                    final_host = urlsplit(final_url).hostname
                range_present = bool(response.headers.get('Content-Range'))
                expect(response)
                head = response.read(64)
                suffix = extension(head, kind)
                variant = "original" if used_original else "display"
                path = directory / f"xiaohongshu_{note_id}_{index:03d}_{variant}{suffix}"
                partial = path.with_suffix(suffix + ".part")
                count = len(head)
                checksum = hashlib.sha256(head)
                with Writer(partial) as output:
                    output.write(head)
                    while chunk := response.read(1024 * 1024):
                        check_cancelled()
                        count += len(chunk)
                        checksum.update(chunk)
                        output.write(chunk)
                    expected = response.headers.get("Content-Length")
                    if expected and count != int(expected):
                        raise RuntimeError("Xiaohongshu download was incomplete; partial files have been kept.")
                    proof = output.publish(path)
            transport = {'index': index, 'kind': kind, 'file': path.name,
                         'note_id': note.get('noteId'), 'batch_id': batch_id,
                         'media_url_sha256': hashlib.sha256(target.encode()).hexdigest(),
                         'final_url_sha256': hashlib.sha256(final_url.encode()).hexdigest() if final_url else None,
                         'final_host': final_host, 'http_status': response_status,
                         'range_present': range_present, 'expected_bytes': int(expected) if expected else None,
                         'actual_bytes': count, 'sha256': checksum.hexdigest(), 'variant': variant}
            return index, path.name, not used_original, proof, transport

        expect = plan(len(media))
        checkpoint = TransferSet(directory, 'xiaohongshu', note_id, media)
        def transfer(index, kind, target, used_original):
            try:
                reused = checkpoint.reuse(index)
                if reused is not None:
                    return index, *reused, None
                number, name, fallback, proof, transport = _download_one(index, kind, target, used_original)
                checkpoint.complete(index, directory / name, fallback, proof=proof)
                return number, name, fallback, transport
            except BaseException as error:
                checkpoint.failed(index, error)
                raise

        retained = 0
        outputs = {}
        transfers = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(transfer, index, kind, target, originals[index - 1]) for index, (kind, target) in enumerate(media, 1)]
            for future in concurrent.futures.as_completed(futures):
                index, name, fallback, transport = future.result()
                outputs[index] = name
                transfers[name] = transport
                if fallback:
                    retained += 1
        variants = {name: "fallback" if "_display." in name else
                    ("exposed_stream" if media[index - 1][0] == "video" else "web_original")
                    for index, name in outputs.items()}
        pairs = []
        for item_index, item in enumerate(items):
            if note.get("type") == "video" or not item["imageList"][0].get("livePhoto"):
                continue
            group = {kind: outputs[index] for index, (kind, _) in enumerate(media, 1) if item_indexes[index - 1] == item_index}
            if set(group) == {"image", "video"}:
                pairs.append((group["image"], group["video"]))
        missing = sum(bool(item.get("livePhoto")) for item in note.get("imageList", [])) - len(pairs) if note.get("type") != "video" else 0
        notes = ([f"Xiaohongshu: original unavailable for {retained} item(s); kept best exposed display sources, which may contain watermarks."] if retained else [])
        if missing:
            notes.append(f"Xiaohongshu: {missing} Live Photo motion track(s) were not exposed; still pictures were retained.")
        source_transport = {'schema': 'linkget.xiaohongshu.transport.v1',
                            'note_id': note.get('noteId'), 'requested_note_id': note_id,
                            'source_reference': reference(url), 'batch_id': batch_id,
                            'acquired_at': acquired_at, 'expected_count': len(media),
                            'files': {outputs[index]: transfers[outputs[index]] for index in sorted(outputs)}}
        return DownloadResult(notes, len(media), variants, pairs, missing,
                              {'title': note.get('title', ''), 'description': note.get('desc', ''),
                               'author': (note.get('user') or {}).get('nickname', '') if isinstance(note.get('user'), dict) else ''},
                              source_transport)
    except HTTPError as error:
        error.close()
        raise RuntimeError(f"Xiaohongshu request failed (HTTP {error.code}). Open a fresh share link in your browser and check access or verification.") from error
    except (URLError, OSError, HTTPException) as error:
        reason = error.reason if isinstance(error, URLError) else error
        detail = str(reason) or type(reason).__name__
        raise RuntimeError(f"Xiaohongshu download interrupted: {detail}. Partial files have been kept.") from error
