"""Finding the files a web page links to: what File > Grab links from a page shows.

A page is read the way a browser would fetch it (with any login saved for its site), and every link and
media address in it is listed: `<a href>`, `<img>`, `<video>`, `<audio>`, `<source>`, `<embed>` and
`<object>`. Links to other pages on the same site can be followed a few levels deep. Only what's in the
page's HTML is found: links a page builds with JavaScript aren't there to find.
"""

from __future__ import annotations

import html.parser
import posixpath
import re
import threading
import urllib.parse
from dataclasses import dataclass
from typing import Callable

from .categories import OTHER, category_for
from .engine import http
from .engine.errors import DownloadError
from .util import guess_filename

PAGE_EXTENSIONS = {"", "html", "htm", "shtml", "xhtml", "php", "asp", "aspx", "jsp", "cfm", "cgi", "pl"}
MAX_PAGE_BYTES = 4 * 1024 * 1024  # more of a page than this isn't read
MAX_PAGES = 200  # pages read in one search, at most
MAX_DEPTH = 3

# tag -> the attributes that hold an address
_ADDRESSES = {"a": ("href",), "area": ("href",), "img": ("src",), "video": ("src", "poster"), "audio": ("src",),
              "source": ("src",), "track": ("src",), "embed": ("src",), "object": ("data",), "iframe": ("src",)}


@dataclass
class Found:
    url: str
    page: str  # the page it was found on (sent as the Referer when it's downloaded)
    text: str  # the link's words, if any
    is_page: bool  # a web page rather than a file
    category: str  # Video, Music, … ("Page" for pages)

    @property
    def name(self) -> str:
        return guess_filename(self.url)

    @property
    def extension(self) -> str:
        return posixpath.splitext(urllib.parse.urlsplit(self.url).path)[1][1:].lower()


class _Links(html.parser.HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.links: list[tuple[str, str, bool]] = []  # (address as written, link text, from <a>/<area>/<iframe>)
        self._open: list[int] = []  # indexes of <a> links still collecting their text

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base" and attrs.get("href"):
            self.base = urllib.parse.urljoin(self.base, attrs["href"].strip())
            return
        for name in _ADDRESSES.get(tag, ()):
            value = (attrs.get(name) or "").strip()
            if value:
                self.links.append((value, attrs.get("title") or attrs.get("alt") or "", tag in ("a", "area",
                                                                                               "iframe")))
                if tag == "a":
                    self._open.append(len(self.links) - 1)
        if tag in ("img", "source") and attrs.get("srcset"):
            for part in attrs["srcset"].split(","):
                address = part.strip().split(" ")[0]
                if address:
                    self.links.append((address, attrs.get("alt") or "", False))

    def handle_endtag(self, tag):
        if tag == "a" and self._open:
            self._open.pop()

    def handle_data(self, data):
        text = " ".join(data.split())
        if text and self._open:
            i = self._open[-1]
            address, words, navigable = self.links[i]
            self.links[i] = (address, (words + " " + text).strip()[:200], navigable)


def links_in(page: str, page_url: str) -> list[tuple[str, str, bool]]:
    """Every address in a page, made absolute: [(url, link text, could be a page)]. Only http(s); no
    duplicates; without the part after #."""
    parser = _Links(page_url)
    try:
        parser.feed(page)
        parser.close()
    except Exception:  # html.parser copes with nearly anything; never let a strange page stop the search
        pass
    out, seen = [], set()
    for address, text, navigable in parser.links:
        try:
            url = urllib.parse.urldefrag(urllib.parse.urljoin(parser.base, address))[0]
            scheme = urllib.parse.urlsplit(url).scheme.lower()
        except ValueError:
            continue
        if scheme in ("http", "https") and url not in seen:
            seen.add(url)
            out.append((url, text, navigable))
    return out


def classify(url: str, navigable: bool) -> tuple[bool, str]:
    """(is a page, category) from the address alone: a name with a file's extension is a file."""
    ext = posixpath.splitext(urllib.parse.urlsplit(url).path)[1][1:].lower()
    if ext in PAGE_EXTENSIONS:
        return navigable, "Page" if navigable else OTHER
    return False, category_for(guess_filename(url))


def _charset(content_type: str, head: bytes) -> str:
    m = re.search(r"charset=([\w.:-]+)", content_type or "", re.I) or \
        re.search(rb"<meta[^>]+charset=[\"']?([\w.:-]+)", head[:4096], re.I)
    if m:
        name = m.group(1)
        name = name.decode("ascii", "replace") if isinstance(name, bytes) else name
        try:
            "".encode(name)
            return name
        except LookupError:
            pass
    return "utf-8"


class NotAPage(DownloadError):
    pass


def read_page(url: str, headers: dict, opts: http.TransportOptions,
              creds: http.Credentials | None = None) -> tuple[str, str]:
    """(the page's text, its address after redirects). NotAPage if the address is a file."""
    stream = http.open_stream(url, headers, opts, creds=creds)
    try:
        content_type = stream.headers.get("Content-Type", "") or ""
        if content_type and not re.match(r"\s*(text/html|application/xhtml\+xml)", content_type, re.I):
            raise NotAPage(f"That address is a file ({content_type.split(';')[0].strip()}), not a web page: "
                           "add it as a download instead")
        data = b""
        while len(data) < MAX_PAGE_BYTES:
            chunk = stream.read(256 * 1024)
            if not chunk:
                break
            data += chunk
        return data.decode(_charset(content_type, data), "replace"), stream.url or url
    finally:
        stream.close()


def grab(url: str, headers_for: Callable[[str], tuple[dict, http.Credentials]], opts: http.TransportOptions,
         depth: int = 0, stop: threading.Event | None = None,
         progress: Callable[[int, int], None] | None = None, max_pages: int = MAX_PAGES) -> tuple[list[Found], list[str]]:
    """The files (and pages) linked from `url`, following links to pages on the same site `depth` levels
    deep. headers_for(url) gives the request headers and credentials for an address. Returns (found,
    problems): a page that can't be read is noted and skipped, unless it's the first one (then its error
    is raised)."""
    depth = max(0, min(MAX_DEPTH, depth))
    start_host = (urllib.parse.urlsplit(url).hostname or "").lower()
    queue: list[tuple[str, int]] = [(url, 0)]
    visited: set[str] = set()
    found: dict[str, Found] = {}
    problems: list[str] = []
    pages = 0
    while queue and pages < max_pages:
        if stop is not None and stop.is_set():
            break
        page_url, level = queue.pop(0)
        if page_url in visited:
            continue
        visited.add(page_url)
        headers, creds = headers_for(page_url)
        try:
            text, real_url = read_page(page_url, headers, opts, creds)
        except DownloadError as e:
            if pages == 0 and page_url == url:
                raise
            problems.append(f"{page_url}: {e}")
            continue
        pages += 1
        visited.add(real_url)
        for link, words, navigable in links_in(text, real_url):
            is_page, category = classify(link, navigable)
            if is_page:
                same_site = (urllib.parse.urlsplit(link).hostname or "").lower() == start_host
                if level < depth and same_site and link not in visited:
                    queue.append((link, level + 1))
            if link not in found and link not in visited:
                found[link] = Found(link, real_url, words, is_page, category)
        if progress is not None:
            progress(pages, sum(1 for f in found.values() if not f.is_page))
    # A page that was itself read isn't "found" as a link to download.
    return [f for f in found.values() if f.url not in visited], problems
