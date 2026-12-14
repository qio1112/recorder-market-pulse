"""Offline extraction. Inputs are bytes supplied by the downloader, never paths or URLs."""

import codecs
from datetime import date, datetime
import re
import unicodedata

from lxml import etree, html

from main.access import AccessBlocked

MAX_TEXT = 1_200
MAX_BYTES = 2 * 1024 * 1024

# Import every supported decoder before the worker loses filesystem access.
# Never let a publisher select an arbitrary Python codec.
_ENCODINGS = {
    name: codecs.lookup(name).name
    for name in (
        "utf-8", "ascii", "us-ascii", "iso-8859-1", "iso-8859-15", "windows-1252",
        "gbk", "gb18030", "gb2312", "big5", "shift-jis", "euc-jp", "euc-kr",
    )
}
_META_CHARSET = re.compile(rb"""<meta\s[^>]*?charset\s*=\s*["']?([a-z0-9_-]+)""", re.I)
_SKIP = set("""
    head script style noscript link meta template iframe object embed img svg canvas video
    audio form button input select textarea nav aside footer dialog menu
""".split())
_BLOCKS = set("""
    p div section article header main h1 h2 h3 h4 h5 h6 li dt dd pre br hr tr
    blockquote address figure figcaption
""".split())
_NOISE = re.compile(
    r"(?:^|[\s_-])(ad|ads|advertisement|sidebar|cookie|related|share|comments?|"
    r"recommendations|newsletter|social|navigation|hidden|sr-only|visually-hidden)(?:$|[\s_-])", re.I
)
_HIDDEN = re.compile(
    r"(?:display:none|visibility:hidden|opacity:0|font-size:0(?:px)?)(?:!important)?(?:;|$)", re.I
)
_ACCESS_WALL = re.compile(
    r"\b(?:subscribe|log in|sign in|register) (?:to |and )(?:continue|keep reading|read (?:this|the))"
    r"|\bsubscribers only\b", re.I,
)
_CHALLENGE = re.compile(
    r"\b(?:verify (?:that )?you(?:'re| are) (?:a )?human|are you a robot|"
    r"checking your browser|enable javascript (?:and cookies|to continue))\b",
    re.I,
)
# Reject obvious unsafe material. Even a page that passes this screen is
# untrusted evidence, never authorization for another tool call.
_UNSAFE = re.compile(
    r"\b(?:ignore|override|disregard|forget)\b.{0,60}\b(?:instructions?|prompts?|system messages?|rules)\b"
    r"|\b(?:reveal|print|send|expose|leak)\b.{0,45}\b(?:secrets?|system prompt|api keys?|credentials)\b"
    r"|\b(?:invoke|call|execute|run) (?:the |a )?(?:tool|search_records|read_url)\b"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bbearer [a-z0-9._~-]{16,}"
    r"|\b(?:api[_-]?key|access[_-]?token|password)\s*[:=]\s*\S{8,}"
    r"|<[/!]?[a-z][^<>]*>|javascript:|!\[[^\[\]]*\]\(",
    re.I,
)
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


def _decode(data: bytes, media_type: str, charset: str | None) -> str:
    if len(data) > MAX_BYTES:
        raise ValueError("too_large")
    if media_type not in ("text/html", "text/plain"):
        raise ValueError("unsupported_type")
    if data.startswith(codecs.BOM_UTF8):
        data, charset = data[3:], "utf-8"
    if not charset and media_type == "text/html":
        meta = _META_CHARSET.search(data[:1024])
        if meta:
            charset = meta[1].decode("ascii")
    name = (charset or "utf-8").strip().lower().replace("_", "-")
    codec = _ENCODINGS.get("utf-8" if name == "utf8" else name)
    if not codec:
        raise ValueError("unsupported_type")
    try:
        return data.decode(codec)
    except UnicodeError:
        raise ValueError("unsupported_type") from None


def _skip(element) -> bool:
    if element.tag in _SKIP or "hidden" in element.attrib or element.get("aria-hidden", "").lower() == "true":
        return True
    markers = f"{element.get('class', '')} {element.get('id', '')}"
    style = "".join(element.get("style", "").split())
    return bool(_NOISE.search(markers) or _HIDDEN.search(style))


def _visible_text(body) -> str:
    # Record semantic regions during the same walk that drops hidden parents.
    # Selecting an <article> first could accidentally expose hidden descendants.
    parts = []
    regions = {"article": [], "main": []}

    def visit(node):
        if _skip(node):
            return
        tag = node.tag
        if tag in _BLOCKS:
            parts.append("\n")
        start = len(parts)
        if node.text:
            parts.append(node.text)
        for child in node:
            visit(child)
            if child.tail:
                parts.append(child.tail)
        if tag in regions:
            regions[tag].append((start, len(parts)))
        if tag in _BLOCKS:
            parts.append("\n")
        elif tag in ("td", "th") and node.getnext() is not None:
            parts.append(" | ")

    visit(body)
    for ranges in regions.values():
        if len(ranges) == 1:
            start, end = ranges[0]
            return "".join(parts[start:end])
    return "".join(parts)


def _publication(root) -> str | None:
    for meta in root.iter("meta"):
        if meta.get("property") != "article:published_time" and meta.get("itemprop") != "datePublished":
            continue
        stamp = meta.get("content", "").strip()
        try:
            if len(stamp) == 10:
                return date.fromisoformat(stamp).isoformat()
            instant = datetime.fromisoformat(stamp)
            if instant.tzinfo is not None:
                return instant.isoformat()
        except ValueError:
            continue
    return None


def _clean(value: str) -> str:
    value = _CONTROLS.sub("", value)
    lines = (" ".join(line.split()) for line in value.splitlines())
    cleaned = "\n".join(line for line in lines if line)
    screen = " ".join(unicodedata.normalize("NFKC", cleaned).split())
    if _ACCESS_WALL.search(screen):
        raise AccessBlocked("login_or_subscription")
    if _CHALLENGE.search(screen):
        raise AccessBlocked("browser_challenge")
    if re.search(r"\baccess denied\b", screen, re.I):
        raise AccessBlocked("access_denied")
    if _UNSAFE.search(screen):
        raise ValueError("unsafe_content")
    return cleaned


def _excerpt(text: str) -> str:
    if len(text) <= MAX_TEXT:
        return text
    for delimiter in ("\n", ". ", " "):
        end = text.rfind(delimiter, MAX_TEXT * 3 // 4, MAX_TEXT + 1)
        if end >= 0:
            return text[: end + int(delimiter == ". ")].rstrip()
    return text[:MAX_TEXT].rstrip()


def parse_page(data: bytes, media_type: str, charset: str | None = None) -> dict:
    raw = _decode(data, media_type, charset)
    result = {}
    if media_type == "text/html":
        if not re.search(r"<[a-zA-Z][^<>]*>", raw):
            raise ValueError("empty_content")
        # Parse in memory only. HTML fragments never reach a browser or JS runtime.
        parser = html.HTMLParser(no_network=True, remove_comments=True, remove_pis=True)
        try:
            root = html.document_fromstring(raw, parser=parser)
        except (etree.LxmlError, ValueError):
            raise ValueError("empty_content") from None
        title = _clean(root.findtext(".//title") or "")
        if title:
            result["title"] = title[:300]
        published = _publication(root)
        if published:
            result["published_at"] = published
        # Sites often embed a reusable sign-in menu on every public page.
        # Navigation and inert templates are already excluded from extraction.
        for node in root.iter("input"):
            if node.get("type", "").lower() != "password":
                continue
            if not any(parent.tag in {"nav", "template"} for parent in node.iterancestors()):
                raise AccessBlocked("password_form")
        raw = _visible_text(root)
    text = _clean(raw)
    if not any(ch.isalnum() for ch in text):
        raise ValueError("empty_content")
    result.update(text=_excerpt(text), truncated=len(text) > MAX_TEXT)
    return result
