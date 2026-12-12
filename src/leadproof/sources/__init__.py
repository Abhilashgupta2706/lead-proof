"""Source adapters. Each declares how it gets data, so the gate can refuse terms-violating ones.

A source turns a config entry into tasks (plan) and a task into candidates (process).
Add your own by registering a class in REGISTRY.
"""
from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import quote_plus, urlparse

from ..fetch import Blocked, Fetcher, html_to_page
from ..util import domain_of, normalize_email

TERMS = ("official-api", "public-pages", "public-feed", "user-supplied", "terms-violating")


@dataclass
class Candidate:
    source: str
    url: str
    text: str
    title: str = ""
    company: str = ""
    name: str = ""
    email: str = ""
    email_origin: str = "none"
    country: str = ""
    phone: str = ""
    domain: str = ""
    terms_status: str = "public-pages"
    emails_seen: list = field(default_factory=list)
    segment: str = ""


@dataclass
class Result:
    candidates: list = field(default_factory=list)
    new_tasks: list = field(default_factory=list)


def _company_from_title(title: str, domain: str) -> str:
    t = (title or "").strip()
    for sep in (" | ", " - ", " – ", " — ", " :: "):
        if sep in t:
            parts = [p.strip() for p in t.split(sep) if p.strip()]
            if parts:
                t = parts[-1] if len(parts[-1]) >= 3 else parts[0]
                break
    return t or domain


class WebSource:
    name, terms_status = "web", "public-pages"

    def plan(self, spec):
        tasks = [{"type": "web", "url": u} for u in spec.get("urls", [])]
        if spec.get("sitemap"):
            s = spec["sitemap"]
            url = s if s.startswith("http") else f"https://{s}/sitemap.xml"
            tasks.append({"type": "sitemap", "url": url, "limit": int(spec.get("max_pages", 20))})
        return tasks

    def process(self, task, fetcher: Fetcher, cfg) -> Result:
        if task["type"] == "sitemap":
            pg = fetcher.get(task["url"], accept="application/xml,text/xml,*/*")
            urls = []
            try:
                root = ET.fromstring(pg.raw)
                urls = [e.text.strip() for e in root.iter() if e.tag.endswith("}loc") or e.tag == "loc" if e.text]
            except ET.ParseError:
                pass
            host = urlparse(task["url"]).netloc
            urls = [u for u in urls if urlparse(u).netloc == host][: task["limit"]]
            return Result(new_tasks=[{"type": "web", "url": u} for u in urls])
        pg = fetcher.get(task["url"])
        if pg.status >= 400:
            raise RuntimeError(f"HTTP {pg.status}")
        host = domain_of(pg.url)
        own = [e for e in pg.emails if domain_of(e) == host or domain_of(e).endswith("." + host)]
        email = own[0] if own else ""
        return Result([Candidate(
            source="web", url=pg.url, text=pg.text, title=pg.title, domain=host, company=_company_from_title(pg.title, host),
            email=email, email_origin="published" if email else "none", emails_seen=pg.emails, terms_status="public-pages")])


class CsvSource:
    name, terms_status = "csv", "user-supplied"

    def plan(self, spec):
        tasks = []
        with open(spec["path"], newline="", encoding="utf-8-sig") as fh:
            for i, row in enumerate(csv.DictReader(fh)):
                row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                tasks.append({"type": "csvrow", "row": row, "n": i, "file": spec["path"]})
        return tasks

    def process(self, task, fetcher: Fetcher, cfg) -> Result:
        r = task["row"]
        url = r.get("url") or r.get("website") or ""
        text, title = "", ""
        if url.startswith(("http://", "https://")):
            pg = fetcher.get(url)
            if pg.status < 400:
                text, title = pg.text, pg.title
        email = normalize_email(r.get("email", ""))
        return Result([Candidate(
            source="csv", url=url, text=text, title=title, company=r.get("company", "") or r.get("organization", ""),
            name=r.get("name", ""), email=email, email_origin="provided" if email else "none", country=r.get("country", ""),
            phone=r.get("phone", ""), domain=domain_of(r.get("domain") or url or email), terms_status="user-supplied")])


class HNSource:
    """Hacker News through the official Algolia search API (hn.algolia.com/api)."""
    name, terms_status = "hn", "official-api"
    BASE = "https://hn.algolia.com/api/v1/search_by_date?tags=comment&hitsPerPage={n}&query={q}"

    def plan(self, spec):
        return [{"type": "hn", "query": q, "n": int(spec.get("max_results", 20))} for q in spec["queries"]]

    def process(self, task, fetcher: Fetcher, cfg) -> Result:
        pg = fetcher.get(self.BASE.format(n=task["n"], q=quote_plus(task["query"])), check_robots=False, accept="application/json")
        data = json.loads(pg.raw or "{}")
        out = []
        for h in data.get("hits", []):
            text = html_to_page("", h.get("comment_text") or "").text
            if not text:
                continue
            out.append(Candidate(
                source="hn", url=f"https://news.ycombinator.com/item?id={h.get('objectID')}", text=text,
                name=h.get("author") or "", company="", terms_status="official-api", title=h.get("story_title") or ""))
        return Result(out)


class FeedSource:
    """RSS or Atom feeds: job boards, subreddit RSS, blogs. Public feeds published for syndication."""
    name, terms_status = "feed", "public-feed"

    def plan(self, spec):
        return [{"type": "feed", "url": u} for u in spec["urls"]]

    def process(self, task, fetcher: Fetcher, cfg) -> Result:
        pg = fetcher.get(task["url"], accept="application/rss+xml,application/atom+xml,application/xml,text/xml")
        if pg.status >= 400:
            raise RuntimeError(f"HTTP {pg.status}")
        out = []
        try:
            root = ET.fromstring(pg.raw)
        except ET.ParseError as e:
            raise RuntimeError(f"feed is not valid XML: {e}") from e
        for it in root.iter():
            tag = it.tag.split("}")[-1]
            if tag not in ("item", "entry"):
                continue
            def g(n):
                for c in it:
                    if c.tag.split("}")[-1] == n:
                        return (c.text or "").strip() or c.attrib.get("href", "")
                return ""
            link = g("link") or g("guid")
            body = html_to_page("", g("description") or g("summary") or g("content")).text
            title = g("title")
            out.append(Candidate(source="feed", url=link, text=(title + ". " + body).strip(), title=title,
                                 domain=domain_of(link), company="", terms_status="public-feed"))
        return Result(out)


REGISTRY = {"web": WebSource(), "csv": CsvSource(), "hn": HNSource(), "feed": FeedSource()}
