"""Polite fetcher: honest User-Agent, robots.txt, per-host delay, size cap, text only."""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib import robotparser
from urllib.parse import urlparse

from . import __version__
from .util import EMAIL_FIND_RE, now_iso

USER_AGENT = f"LeadProof/{__version__} (+https://github.com/Abhilashgupta2706/lead-proof)"
MAX_BYTES = 2_000_000
TEXT_TYPES = ("text/", "application/xhtml", "application/xml", "application/json", "application/dns-json", "application/rss", "application/atom")


class Blocked(Exception):
    """Raised when robots.txt or a content rule forbids the fetch."""


FETCH_LABELS = {
    "dns": "website does not resolve (the domain does not exist or has no address)",
    "robots": "the site's robots.txt asks not to be read",
    "ssl": "the site's security certificate is invalid or expired",
    "timeout": "the site did not answer in time",
    "network": "the connection to the internet failed",
    "other": "the site could not be read",
}


def classify_fetch_error(message: str) -> str:
    """Short, stable kind for a failed fetch: dns, robots, ssl, timeout, http_<code> or other. Only the error text is read."""
    m = (message or "").lower()
    if "robots.txt" in m:
        return "robots"
    if any(x in m for x in ("getaddrinfo", "name or service not known", "nodename nor servname", "no address associated", "temporary failure in name resolution")):
        return "dns"
    if "certificate" in m or "ssl" in m:
        return "ssl"
    if "timed out" in m or "timeout" in m:
        return "timeout"
    if any(x in m for x in ("connection refused", "network is unreachable", "no route to host", "tunnel connection failed", "proxy", "connection reset",
                            "connection aborted", "urlopen error", "remote end closed", "winerror 100", "winerror 1006", "errno 11001")):
        return "network"
    hit = re.search(r"\bhttp (\d{3})\b", m)
    if hit:
        return "http_" + hit.group(1)
    return "other"


def describe_fetch_failure(kind: str) -> str:
    if kind.startswith("http_"):
        return f"the site answered with an error (HTTP {kind[5:]})"
    return FETCH_LABELS.get(kind, FETCH_LABELS["other"])


@dataclass
class Page:
    url: str
    status: int
    text: str = ""
    title: str = ""
    emails: list = field(default_factory=list)
    links: list = field(default_factory=list)
    raw: str = ""
    content_type: str = ""
    fetched_at: str = ""
    final_url: str = ""        # where the request ended after redirects, when the transport says


def decode_cfemail(hexstr: str) -> str:
    """Decode a Cloudflare-protected address (first byte is the XOR key)."""
    try:
        b = bytes.fromhex(hexstr.strip())
        if len(b) < 2:
            return ""
        return "".join(chr(c ^ b[0]) for c in b[1:])
    except ValueError:
        return ""


class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "blockquote"}

    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base, self.parts, self.title, self.emails, self.links = base, [], "", [], []
        self._skip, self._in_title = 0, False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.parts.append("\n")
        cf = a.get("data-cfemail")
        if cf:
            addr = decode_cfemail(cf)
            if EMAIL_FIND_RE.fullmatch(addr):
                self.emails.append(addr.lower())
        if tag == "a" and a.get("href"):
            href = a["href"].strip()
            if "email-protection#" in href:
                addr = decode_cfemail(href.split("email-protection#", 1)[1])
                if EMAIL_FIND_RE.fullmatch(addr):
                    self.emails.append(addr.lower())
            elif href.lower().startswith("mailto:"):
                addr = href[7:].split("?", 1)[0].strip()
                if EMAIL_FIND_RE.fullmatch(addr):
                    self.emails.append(addr.lower())
            else:
                self.links.append(href)

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if not self._skip:
            self.parts.append(data)


def html_to_page(url: str, html: str) -> Page:
    p = _TextParser(url)
    p.feed(html)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.parts))
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    emails = list(dict.fromkeys(p.emails + [m.lower() for m in EMAIL_FIND_RE.findall(text)]))
    return Page(url=url, status=200, text=text, title=re.sub(r"\s+", " ", p.title).strip(), emails=emails,
                links=p.links, raw=html, fetched_at=now_iso())


def default_transport(url: str, headers: dict, timeout: float):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {**dict(r.headers), "X-Final-Url": r.geturl()}, r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), b""


class Fetcher:
    def __init__(self, delay: float = 2.0, transport=None, sleep=time.sleep, timeout: float = 20.0):
        self.delay, self.transport, self.sleep, self.timeout = delay, transport or default_transport, sleep, timeout
        self._robots: dict = {}
        self._last: dict = {}
        self.fetch_count = 0
        self.progress = lambda msg: None      # the runner replaces this so slow fetches can tell the user what they are waiting for

    def _wait(self, host: str):
        last = self._last.get(host)
        if last is not None:
            gap = self.delay - (time.monotonic() - last)
            if gap > 0:
                self.sleep(gap)
        self._last[host] = time.monotonic()

    def _robots_for(self, url: str):
        u = urlparse(url)
        key = f"{u.scheme}://{u.netloc}"
        if key not in self._robots:
            rp = robotparser.RobotFileParser()
            self._wait(u.netloc)
            try:
                status, _, body = self.transport(key + "/robots.txt", {"User-Agent": USER_AGENT}, self.timeout)
            except Exception as e:
                status, body, why = 0, b"", str(e) or type(e).__name__
            else:
                why = f"HTTP {status}" if status == 429 or status >= 500 else ""
            if why:    # rules that cannot be read are not "no rules" (RFC 9309 2.3.1.4; 429 is held to the same, stricter than the RFC)
                # no "robots.txt" in the text: classify_fetch_error must still see dns, ssl, timeout or the HTTP code, so it is retried
                self._robots[key] = f"could not check crawl rules: {why}"
                raise RuntimeError(self._robots[key])
            if status == 200:
                rp.parse(body.decode("utf-8", "replace").splitlines())
            elif status in (401, 403):
                rp.parse(["User-agent: *", "Disallow: /"])
            else:  # 404 and other 4xx mean no restrictions published
                rp.parse([])
            self._robots[key] = rp
        if isinstance(self._robots[key], str):
            raise RuntimeError(self._robots[key])
        return self._robots[key]

    def allowed(self, url: str) -> bool:
        return self._robots_for(url).can_fetch(USER_AGENT, url)

    def get(self, url: str, *, check_robots: bool = True, accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5",
            headers: dict | None = None, timeout: float | None = None) -> Page:
        if urlparse(url).scheme not in ("http", "https"):
            raise Blocked(f"only http and https are fetched: {url}")
        if check_robots and not self.allowed(url):
            raise Blocked(f"robots.txt disallows {url}")
        self._wait(urlparse(url).netloc)
        status, headers, body = self.transport(url, {"User-Agent": USER_AGENT, "Accept": accept, **(headers or {})}, timeout or self.timeout)
        self.fetch_count += 1
        ctype = (headers.get("Content-Type") or headers.get("content-type") or "").lower()
        if status >= 400:
            return Page(url=url, status=status, content_type=ctype, fetched_at=now_iso())
        if ctype and not ctype.startswith(TEXT_TYPES):
            raise Blocked(f"non-text content type {ctype}")
        if len(body) > MAX_BYTES:
            raise Blocked("response larger than 2 MB")
        raw = body.decode("utf-8", "replace")
        if "html" in ctype or "<html" in raw[:2000].lower() or not ctype:
            pg = html_to_page(url, raw)
        else:
            pg = Page(url=url, status=status, text=raw, raw=raw, fetched_at=now_iso())
        pg.status, pg.content_type, pg.final_url = status, ctype, headers.get("X-Final-Url", "")
        return pg
