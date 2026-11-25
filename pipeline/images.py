#!/usr/bin/env python3
"""Collect full-screen background photos for Naveen Daily Shorts.

Priority: official page images (og:image, in-page photos, image_urls), then
Wikimedia Commons / Openverse CC-licensed photos, then Pexels or Pixabay only
when a free API key is already in the environment. Never Google Images.
If nothing usable is found, the renderer keeps the existing colour template.
"""

from __future__ import annotations

import hashlib
import html as htmlmod
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import numpy as np

from pipeline.common import WORK_DIR

USER_AGENT = (
    "NaveenDailyShorts/1.0 (https://www.youtube.com/@naveendailyofficial; "
    "educational YouTube Shorts; image credits on screen)"
)
FETCH_TIMEOUT = 15
MAX_HTML_BYTES = 3_000_000
MAX_IMAGE_BYTES = 8_000_000
MIN_SIDE = 400
MIN_LONG_SIDE = 640
MAX_ASPECT = 3.2
MIN_BACKGROUNDS, MAX_BACKGROUNDS = 2, 4
OVERSIZE = 1.18

SKIP_URL = re.compile(
    r"(favicon|sprite|1x1|pixel\.|tracking|analytics|apple-touch|/icons?/|"
    r"icon-\d|blank\.gif|spacer|wordpress/footer|badge\.svg|data:image)",
    re.I,
)
SKIP_EXT = re.compile(r"\.(svg|ico|gif|bmp|tif|tiff|avif|heic)(?:$|\?)", re.I)
ALLOWED_LICENSES = re.compile(
    r"\b(cc0|cc[-\s]?by(?:[-\s]?sa)?(?:\s|$)|public domain|pdm|pd[- ]mark)\b",
    re.I,
)
BLOCKED_LICENSES = re.compile(
    r"(fair use|non-?free|all rights reserved|[-\s]nd\b|non-?commercial|[-\s]nc\b)",
    re.I,
)
STOPWORDS = {
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "with", "your",
    "how", "from", "this", "that", "into", "over", "under", "short", "shorts",
    "free", "using", "use", "new", "daily", "official", "guide", "tutorial",
}


def credit_label(img: dict) -> str:
    credit = (img.get("credit") or img.get("source") or "").strip()
    if not credit:
        return ""
    if credit.lower().startswith("image:"):
        return credit
    return f"Image: {credit}"


def image_credit_lines(images: list[dict]) -> list[str]:
    out: list[str] = []
    for img in images or []:
        line = credit_label(img)
        if line and line not in out:
            out.append(line)
    return out


def append_image_credits(description: str, images: list[dict]) -> str:
    lines = image_credit_lines(images)
    if not lines:
        return description or ""
    block = "\n".join(lines)
    if block in (description or ""):
        return description
    text = description or ""
    # Insert just before the trailing hashtag line when we can.
    parts = text.rsplit("\n", 1)
    if len(parts) == 2 and parts[1].startswith("#"):
        return parts[0].rstrip() + "\n\n" + block + "\n" + parts[1]
    return text.rstrip() + "\n\n" + block


def keywords_from(*parts: str, limit: int = 6) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for part in parts:
        for tok in re.findall(r"[A-Za-z][A-Za-z0-9+\-.]{1,}", part or ""):
            low = tok.lower().strip(".-")
            if not low or low in STOPWORDS or low in seen:
                continue
            seen.add(low)
            tokens.append(tok)
            if len(tokens) >= limit:
                return tokens
    return tokens


# ---------------------------------------------------------------------------
# HTTP and URL helpers
# ---------------------------------------------------------------------------

def _request(url: str, timeout: int = FETCH_TIMEOUT) -> tuple[bytes, str, str]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200) or 200
        if status >= 400:
            raise OSError(f"HTTP {status} for {url}")
        ctype = (resp.headers.get("Content-Type") or "").lower()
        final = getattr(resp, "url", url) or url
        body = resp.read(MAX_IMAGE_BYTES + 1)
    return body, ctype, final


def absolute_url(src: str, base: str) -> str:
    src = htmlmod.unescape((src or "").strip())
    if not src:
        return ""
    if src.startswith("//"):
        src = "https:" + src
    if base:
        src = urllib.parse.urljoin(base, src)
    parsed = urllib.parse.urlparse(src)
    if parsed.scheme not in {"http", "https"}:
        return ""
    return src


def _looks_skippable(url: str) -> bool:
    if not url or SKIP_URL.search(url) or SKIP_EXT.search(url):
        return True
    return False


def _largest_srcset(srcset: str, base: str) -> str:
    best_url, best_w = "", -1
    for part in (srcset or "").split(","):
        bits = part.strip().split()
        if not bits:
            continue
        url = absolute_url(bits[0], base)
        width = 0
        if len(bits) > 1 and bits[1].endswith("w"):
            try:
                width = int(bits[1][:-1])
            except ValueError:
                width = 0
        if url and width >= best_w:
            best_url, best_w = url, width
    return best_url


# ---------------------------------------------------------------------------
# HTML extraction
# ---------------------------------------------------------------------------

class _ImageExtractor(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.og: list[str] = []
        self.page: list[str] = []

    def _add(self, bucket: list[str], url: str) -> None:
        url = absolute_url(url, self.base)
        if url and url not in bucket and not _looks_skippable(url):
            bucket.append(url)

    def handle_starttag(self, tag, attrs):
        attrs = {k.lower(): v for k, v in attrs if v}
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            if key in {"og:image", "og:image:url", "twitter:image", "twitter:image:src"}:
                self._add(self.og, attrs.get("content") or "")
        elif tag == "link" and (attrs.get("rel") or "").lower() in {"image_src", "apple-touch-icon"}:
            if (attrs.get("rel") or "").lower() == "image_src":
                self._add(self.og, attrs.get("href") or "")
        elif tag == "img":
            w = h = 0
            try:
                w = int(re.sub(r"\D", "", attrs.get("width") or "") or "0")
                h = int(re.sub(r"\D", "", attrs.get("height") or "") or "0")
            except ValueError:
                pass
            if (w and w < 200) or (h and h < 200):
                return
            src = _largest_srcset(attrs.get("srcset") or "", self.base) or attrs.get("src") or ""
            self._add(self.page, src)


def extract_image_urls(raw_html: str, page_url: str) -> list[dict]:
    """Return og:image first, then in-page photos, each with an official-site credit."""
    parser = _ImageExtractor(page_url)
    try:
        parser.feed(raw_html or "")
        parser.close()
    except Exception:  # noqa: BLE001
        pass
    host = urllib.parse.urlparse(page_url).netloc.lstrip("www.") or "source"
    out: list[dict] = []
    seen: set[str] = set()
    for kind, urls in (("og", parser.og), ("page", parser.page)):
        for url in urls:
            key = url.split("?")[0].lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"url": url, "credit": host, "kind": kind, "license": "official"})
    return out


# ---------------------------------------------------------------------------
# Download and validate
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Reject typographic / document backgrounds (Wikipedia pages, scans, code dumps)
# ---------------------------------------------------------------------------

_TEXT_BG_META = re.compile(
    r"(?i)("
    r"wikipedia|wikisource|wikibooks|wiktionary|wikiquote|mediawiki|"
    r"screenshot|screencap|screen.?grab|screen.?shot|"
    r"scanned?\s+(?:page|text|document|book)|"
    r"document\s+scan|book\s+page|manuscript|typescript|"
    r"newspaper\s+page|article\s+page|full[\s-]text|"
    r"books?\s+from\s+the\s+|pdf[\s-]page|"
    r"typograph(?:y|ic)|text.?heavy|"
    r"user'?s?\s+guide\b|guida\s+allo"
    r")"
)


def looks_text_metadata(*parts: str) -> bool:
    """True when a title, credit, or URL points at a document or wiki page."""
    blob = " ".join(str(p or "") for p in parts)
    return bool(_TEXT_BG_META.search(blob))


def is_text_heavy_image(im) -> bool:
    """Detect document pages, Wikipedia screenshots, code dumps, typographic covers.

    Works on the source photo (not a composited Short frame). Looks for many
    glyph-like ink runs arranged in rows on a relatively flat field.
    """
    from PIL import Image, ImageFilter

    if im is None:
        return False
    try:
        rgb = im.convert("RGB")
    except Exception:  # noqa: BLE001
        return False
    w, h = rgb.size
    if w < 40 or h < 40:
        return False
    # Ignore a thin outer margin so frames and borders do not dominate.
    crop = rgb.crop((int(w * 0.05), int(h * 0.05), int(w * 0.95), int(h * 0.95)))
    target_w = 320
    target_h = max(120, int(crop.height * target_w / max(1, crop.width)))
    small = crop.resize((target_w, target_h), Image.Resampling.BILINEAR)
    gray = small.convert("L")
    arr = np.asarray(gray, dtype=np.float32)
    # Fine detail that disappears under a modest blur is typically type, not scenery.
    blur = np.asarray(gray.filter(ImageFilter.GaussianBlur(radius=2.4)), dtype=np.float32)
    fine_frac = float((np.abs(arr - blur) > 14).mean())
    chroma = float((np.asarray(small, dtype=np.float32).max(axis=2)
                    - np.asarray(small, dtype=np.float32).min(axis=2)).mean())

    def _row_fraction(gray_arr: np.ndarray) -> float:
        mean = float(gray_arr.mean())
        candidates = (gray_arr < mean - 18, gray_arr > mean + 18)
        best = 0.0
        for ink in candidates:
            frac = float(ink.mean())
            if not (0.03 <= frac <= 0.42):
                continue
            flips = np.abs(np.diff(ink.astype(np.int8), axis=1)).sum(axis=1)
            inkf = ink.mean(axis=1)
            rows = (flips >= 8) & (inkf > 0.04) & (inkf < 0.55)
            # Prefer clustered line-like runs over a scattered window grid.
            clustered = 0
            run = 0
            for flag in rows:
                if flag:
                    run += 1
                    if run == 2:
                        clustered += 1
                else:
                    run = 0
            best = max(best, float(rows.mean()) * (1.0 + 0.15 * min(clustered, 8)))
        return best

    text_rows = _row_fraction(arr)
    # Conservative on chroma so detailed photographs (shops, desks, buildings)
    # are not mistaken for type. Wikipedia pages, scans and code dumps are
    # nearly monochrome; typographic covers are usually low-to-mid chroma.
    if chroma < 18 and fine_frac >= 0.10 and text_rows >= 0.20:
        return True
    # Very dense body text (a wiki article or document) even with a slight tint.
    if fine_frac >= 0.35 and text_rows >= 0.25 and chroma < 28:
        return True
    return False


def soften_text_background(im):
    """Last-resort blur and darken when a text-heavy photo cannot be replaced."""
    from PIL import Image, ImageFilter, ImageEnhance

    out = im.convert("RGB").filter(ImageFilter.GaussianBlur(radius=18))
    out = ImageEnhance.Brightness(out).enhance(0.42)
    return out


def _image_ok(path: Path) -> bool:

    try:
        from PIL import Image

        with Image.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            heavy = is_text_heavy_image(im)
    except Exception:  # noqa: BLE001
        return False
    if min(w, h) < MIN_SIDE or max(w, h) < MIN_LONG_SIDE:
        return False
    if max(w, h) / max(1, min(w, h)) > MAX_ASPECT:
        return False
    if heavy:
        return False
    return True


def download_image(url: str, dest: Path, get_fn=_request) -> Path | None:
    try:
        body, ctype, _final = get_fn(url)
    except Exception as exc:  # noqa: BLE001
        print(f"Image download failed ({url}): {exc}; skipping it", flush=True)
        return None
    if "html" in ctype or "json" in ctype or "text/" in ctype:
        return None
    if len(body) < 8_000 or len(body) > MAX_IMAGE_BYTES:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    if not _image_ok(dest):
        try:
            dest.unlink()
        except OSError:
            pass
        return None
    return dest


def prepare_cover(im, width: int, height: int):
    """Scale-and-crop a photo to exactly width x height (cover)."""
    from PIL import Image

    im = im.convert("RGB")
    scale = max(width / im.size[0], height / im.size[1])
    nw = max(width, int(im.size[0] * scale + 0.5))
    nh = max(height, int(im.size[1] * scale + 0.5))
    im = im.resize((nw, nh), Image.Resampling.LANCZOS)
    x = (nw - width) // 2
    y = (nh - height) // 2
    return im.crop((x, y, x + width, y + height))


# ---------------------------------------------------------------------------
# Fallback search: Wikimedia Commons, Openverse, optional stock APIs
# ---------------------------------------------------------------------------

def _license_ok(text: str) -> bool:
    blob = text or ""
    if BLOCKED_LICENSES.search(blob) and not re.search(r"\bcc0\b|\bpublic domain\b", blob, re.I):
        return False
    return bool(ALLOWED_LICENSES.search(blob))


def _strip_tags(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", htmlmod.unescape(text)).strip()


def search_commons(query: str, limit: int = 6, get_fn=_request) -> list[dict]:
    if not query.strip():
        return []
    qs = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": "6",
        "gsrlimit": str(limit),
        "prop": "imageinfo",
        "iiprop": "url|size|extmetadata|mime",
        "iiurlwidth": "1920",
    })
    url = "https://commons.wikimedia.org/w/api.php?" + qs
    try:
        body, _ctype, _final = get_fn(url)
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        print(f"Wikimedia search failed ({query!r}): {exc}", flush=True)
        return []
    pages = ((data.get("query") or {}).get("pages") or {})
    out: list[dict] = []
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        mime = (info.get("mime") or "").lower()
        if not mime.startswith("image/") or "svg" in mime:
            continue
        meta = info.get("extmetadata") or {}
        license_name = _strip_tags((meta.get("LicenseShortName") or {}).get("value") or "")
        artist = _strip_tags((meta.get("Artist") or {}).get("value") or "")
        if not _license_ok(license_name):
            continue
        file_url = info.get("thumburl") or info.get("url")
        if not file_url:
            continue
        title = page.get("title") or ""
        desc = _strip_tags((meta.get("ImageDescription") or {}).get("value") or "")
        cats = _strip_tags((meta.get("Categories") or {}).get("value") or "")
        obj = _strip_tags((meta.get("ObjectName") or {}).get("value") or "")
        who = artist or "Wikimedia Commons"
        credit = f"Wikimedia Commons / {who} ({license_name})" if license_name else f"Wikimedia Commons / {who}"
        if looks_text_metadata(title, desc, cats, obj, credit, file_url):
            continue
        out.append({
            "url": file_url,
            "credit": credit,
            "kind": "commons",
            "license": license_name or "CC",
            "title": title,
        })
    return out


def search_openverse(query: str, limit: int = 6, get_fn=_request) -> list[dict]:
    if not query.strip():
        return []
    qs = urllib.parse.urlencode({
        "q": query,
        "license": "cc0,pdm,by,by-sa",
        "page_size": str(limit),
        "mature": "false",
    })
    url = "https://api.openverse.org/v1/images/?" + qs
    try:
        body, _ctype, _final = get_fn(url)
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        print(f"Openverse search failed ({query!r}): {exc}", flush=True)
        return []
    out: list[dict] = []
    for item in data.get("results") or []:
        file_url = item.get("url") or item.get("thumbnail")
        if not file_url:
            continue
        license_name = " ".join(
            p for p in ("CC", (item.get("license") or "").upper(), str(item.get("license_version") or "")) if p
        ).strip()
        if item.get("license") in {"cc0", "pdm"}:
            license_name = "CC0" if item.get("license") == "cc0" else "Public Domain"
        creator = item.get("creator") or "Openverse"
        credit = f"Openverse / {creator} ({license_name})"
        title = item.get("title") or ""
        tags = item.get("tags") or []
        tag_text = " ".join(
            (tag if isinstance(tag, str) else str((tag or {}).get("name") or ""))
            for tag in (tags if isinstance(tags, list) else [tags])
        )
        if looks_text_metadata(title, tag_text, credit, file_url, creator):
            continue
        out.append({
            "url": file_url,
            "credit": credit,
            "kind": "openverse",
            "license": license_name,
            "title": title,
        })
    return out


def search_stock(query: str, limit: int = 4, get_fn=_request) -> list[dict]:
    """Pexels or Pixabay only when a free API key is already present. Skip otherwise."""
    out: list[dict] = []
    pexels = os.environ.get("PEXELS_API_KEY") or ""
    pixabay = os.environ.get("PIXABAY_API_KEY") or ""
    if pexels:
        qs = urllib.parse.urlencode({"query": query, "per_page": str(limit), "orientation": "portrait"})
        url = "https://api.pexels.com/v1/search?" + qs
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT, "Authorization": pexels}
            )
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                data = json.loads(resp.read(1_000_000).decode("utf-8", "replace"))
            for photo in data.get("photos") or []:
                src = (photo.get("src") or {}).get("large2x") or (photo.get("src") or {}).get("large")
                if not src:
                    continue
                photographer = photo.get("photographer") or "Pexels"
                out.append({
                    "url": src,
                    "credit": f"Pexels / {photographer}",
                    "kind": "pexels",
                    "license": "Pexels License",
                })
        except Exception as exc:  # noqa: BLE001
            print(f"Pexels search failed: {exc}", flush=True)
    if pixabay and len(out) < limit:
        qs = urllib.parse.urlencode({
            "key": pixabay, "q": query, "image_type": "photo",
            "per_page": str(limit), "safesearch": "true",
        })
        url = "https://pixabay.com/api/?" + qs
        try:
            body, _ctype, _final = get_fn(url)
            data = json.loads(body.decode("utf-8", "replace"))
            for photo in data.get("hits") or []:
                src = photo.get("largeImageURL") or photo.get("webformatURL")
                if not src:
                    continue
                user = photo.get("user") or "Pixabay"
                out.append({
                    "url": src,
                    "credit": f"Pixabay / {user}",
                    "kind": "pixabay",
                    "license": "Pixabay License",
                })
        except Exception as exc:  # noqa: BLE001
            print(f"Pixabay search failed: {exc}", flush=True)
    return out[:limit]


# ---------------------------------------------------------------------------
# Collect, assign, attach
# ---------------------------------------------------------------------------

def _cache_name(url: str, slug: str, idx: int) -> str:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    ext = ".jpg"
    path = urllib.parse.urlparse(url).path.lower()
    for candidate in (".png", ".webp", ".jpeg", ".jpg"):
        if path.endswith(candidate):
            ext = ".jpg" if candidate == ".jpeg" else candidate
            break
    return f"{slug or 'bg'}-{idx}-{digest}{ext}"


def collect_backgrounds(
    *,
    page_urls: list[str] | None = None,
    explicit_urls: list[str] | None = None,
    keywords: list[str] | None = None,
    cache_dir: Path | None = None,
    slug: str = "bg",
    min_count: int = MIN_BACKGROUNDS,
    max_count: int = MAX_BACKGROUNDS,
    get_fn=_request,
    html_get_fn=None,
) -> list[dict]:
    """Download 2-4 usable photos, official sources first, CC search as fallback."""
    cache_dir = cache_dir or (WORK_DIR / "backgrounds")
    cache_dir.mkdir(parents=True, exist_ok=True)
    html_get_fn = html_get_fn or get_fn
    candidates: list[dict] = []

    for url in explicit_urls or []:
        if isinstance(url, dict):
            candidates.append(url)
            continue
        abs_url = absolute_url(str(url), "")
        if abs_url and not _looks_skippable(abs_url):
            host = urllib.parse.urlparse(abs_url).netloc.lstrip("www.") or "source"
            candidates.append({"url": abs_url, "credit": host, "kind": "explicit", "license": "official"})

    for page in page_urls or []:
        if not page:
            continue
        try:
            body, ctype, final = html_get_fn(page)
            raw = body[:MAX_HTML_BYTES].decode("utf-8", "replace")
            if "html" in (ctype or "") or "<html" in raw[:2000].lower() or "<meta" in raw[:4000].lower():
                candidates.extend(extract_image_urls(raw, final or page))
        except Exception as exc:  # noqa: BLE001
            print(f"Could not scan images on {page}: {exc}", flush=True)

    # Wikimedia search ANDs every term, so keep queries short and try a few.
    queries: list[str] = []
    flat = keywords_from(*(keywords or []))
    if flat:
        queries.append(" ".join(flat[:3]))
    for phrase in keywords or []:
        phrase = " ".join(str(phrase).split())
        if phrase and phrase not in queries:
            queries.append(phrase)
    # Prefer real photographs over typographic or document hits.
    photo_queries = []
    for query in queries:
        photo = f"{query} photograph"
        if photo not in queries and photo not in photo_queries:
            photo_queries.append(photo)
    queries.extend(photo_queries)
    found: list[dict] = []
    seen_urls: set[str] = set()

    def _take(cands: list[dict]) -> None:
        for item in cands:
            if len(found) >= max_count:
                return
            url = item.get("url") or ""
            key = url.split("?")[0].lower()
            if not url or key in seen_urls:
                continue
            if looks_text_metadata(url, item.get("credit") or "", item.get("title") or ""):
                continue
            dest = cache_dir / _cache_name(url, slug, len(found))
            if dest.exists() and _image_ok(dest):
                path = dest
            else:
                path = download_image(url, dest, get_fn=get_fn)
            if not path:
                continue
            seen_urls.add(key)
            rec = dict(item)
            rec["path"] = str(path)
            found.append(rec)

    _take(candidates)
    if len(found) < min_count:
        for query in queries:
            if len(found) >= min_count:
                break
            _take(search_commons(query, limit=6, get_fn=get_fn))
            if len(found) < min_count:
                _take(search_openverse(query, limit=6, get_fn=get_fn))
        if len(found) < min_count and queries:
            _take(search_stock(queries[0], limit=4, get_fn=get_fn))

    print(
        f"Background images: {len(found)} ready"
        + (f" ({', '.join(img.get('kind') or '?' for img in found)})" if found else " (will use colour template)"),
        flush=True,
    )
    return found[:max_count]


def assign_backgrounds(scenes: list[dict], images: list[dict]) -> list[dict]:
    """Give each scene a photo so adjacent beats prefer a different image."""
    if not scenes or not images:
        return scenes
    n = len(images)
    for i, scene in enumerate(scenes):
        idx = i % n
        if i and n > 1 and idx == (i - 1) % n:
            idx = (idx + 1) % n
        img = images[idx]
        scene["background"] = img.get("path") or ""
        scene["image_credit"] = credit_label(img)
    return scenes


def attach_backgrounds(script: dict, *, cache_dir: Path | None = None, get_fn=_request,
                       min_count: int = MIN_BACKGROUNDS, max_count: int = MAX_BACKGROUNDS) -> dict:
    """No-op photo attach: Shorts and long videos use cartoon presenters on navy, not photos.

    collect_backgrounds() is still available for tests and one-off tools.
    """
    from pipeline.presenters import strip_backgrounds
    return strip_backgrounds(script)


def _legacy_attach_backgrounds(script: dict, *, cache_dir: Path | None = None, get_fn=_request,
                       min_count: int = MIN_BACKGROUNDS, max_count: int = MAX_BACKGROUNDS) -> dict:
    """Unused: previous official/CC photo attach path, kept for tests that import helpers."""
    page_urls = list(script.get("source_urls") or [])
    if script.get("source_url") and script["source_url"] not in page_urls:
        page_urls.insert(0, script["source_url"])
    explicit = []
    for item in script.get("image_urls") or []:
        explicit.append(item)
    for item in script.get("images") or []:
        if item.get("url") and not item.get("path"):
            explicit.append(item)
        elif item.get("path"):
            # already downloaded official screenshot
            explicit.append({
                "url": item.get("url") or item["path"],
                "path": item["path"],
                "credit": item.get("credit") or "",
                "kind": item.get("kind") or "explicit",
                "license": item.get("license") or "official",
            })
    words = keywords_from(
        script.get("brand") or "",
        script.get("headline") or "",
        script.get("title") or "",
        script.get("tutorial_id") or "",
    )
    existing = [img for img in (script.get("images") or []) if img.get("path") and Path(img["path"]).exists()]
    images = existing[:] if existing else []
    if len(images) < min_count:
        fetched = collect_backgrounds(
            page_urls=page_urls,
            explicit_urls=explicit if not existing else [e for e in explicit if e.get("url")],
            keywords=words,
            cache_dir=cache_dir,
            slug=script.get("slug") or script.get("tutorial_id") or "bg",
            get_fn=get_fn,
            min_count=min_count,
            max_count=max_count,
        )
        seen = {img.get("path") for img in images}
        for img in fetched:
            if img.get("path") not in seen:
                images.append(img)
                seen.add(img.get("path"))
            if len(images) >= max_count:
                break
    images = images[:max_count]
    if images:
        script["images"] = images
        assign_backgrounds(script.get("scenes") or [], images)
        script["description"] = append_image_credits(script.get("description") or "", images)
    return script
