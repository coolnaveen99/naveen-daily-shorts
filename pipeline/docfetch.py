"""Fetch an official doc page and reduce it to plain text for grounding.

Stdlib only. Keeps <pre>/<code> blocks so exact commands survive.
"""

from __future__ import annotations

import html
import re
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
FETCH_TIMEOUT = 20
MAX_BYTES = 3_000_000
DEFAULT_MAX_CHARS = 12_000
MIN_CHARS = 400

_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe", "template"}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6",
    "tr", "table", "br", "pre", "blockquote", "dd", "dt", "main",
}


class DocFetchError(Exception):
    """The official source could not be fetched or had too little text."""


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._pre = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if tag == "pre":
            self._pre += 1
            self.parts.append("\n```\n")
        elif tag == "code" and not self._pre:
            self.parts.append("`")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        if tag in {"h1", "h2", "h3", "h4"}:
            self.parts.append("## ")
        if tag == "li":
            self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag == "pre":
            self._pre = max(0, self._pre - 1)
            self.parts.append("\n```\n")
        elif tag == "code" and not self._pre:
            self.parts.append("`")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        self.parts.append(data)


def html_to_text(raw: str) -> str:
    parser = _TextExtractor()
    parser.feed(raw)
    parser.close()
    text = "".join(parser.parts)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    # Drop empty nav bullets / bare headings left by menus.
    lines = [ln for ln in text.split("\n") if ln.strip() not in {"-", "##", "|", "Skip to main content"}]
    text = "\n".join(lines)
    # Microsoft/Apple split key combos and menu paths across tags: "key\n+ V", "Start\n> Settings".
    text = re.sub(r"\n{2,}", "\n\n", text)
    text = re.sub(r"\n\n?(?=[+>](?: |\n|$))", " ", text)
    text = re.sub(r"\n(?=[.,;:)])", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def fetch_doc_text(url: str, max_chars: int = DEFAULT_MAX_CHARS, opener=None, anchor: str | None = None) -> str:
    """Return trimmed plain text of an official doc page, or raise DocFetchError.

    With `anchor`, the window starts just before its first occurrence, so long
    pages still pass the relevant section to Gemini.
    """
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain,*/*", "Accept-Language": "en-US,en;q=0.9"})
    try:
        open_fn = opener or urllib.request.urlopen
        with open_fn(req, timeout=FETCH_TIMEOUT) as resp:
            status = getattr(resp, "status", 200)
            if status and status >= 400:
                raise DocFetchError(f"HTTP {status} for {url}")
            ctype = (resp.headers.get("Content-Type") or "").lower() if getattr(resp, "headers", None) else ""
            body = resp.read(MAX_BYTES)
    except DocFetchError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DocFetchError(f"Could not fetch {url}: {exc}") from exc
    raw = body.decode("utf-8", errors="replace")
    if "html" in ctype or re.search(r"<html|<body|<div", raw[:5000], re.I):
        text = html_to_text(raw)
    else:  # markdown / plain text (e.g. raw GitHub README)
        text = raw.strip()
    if len(text) < MIN_CHARS:
        raise DocFetchError(f"Only {len(text)} chars of text at {url}")
    if anchor:
        idx = text.lower().find(anchor.lower())
        if idx < 0:
            raise DocFetchError(f"Anchor {anchor!r} not found at {url}")
        text = text[max(0, idx - 300):]
    return text[:max_chars]
