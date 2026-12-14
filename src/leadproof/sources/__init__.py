"""Source adapters. Each declares how it gets data, so the gate can refuse terms-violating ones.

A source turns a config entry into tasks (plan) and a task into candidates (process).
Add your own by registering a class in REGISTRY.
"""
from __future__ import annotations

import re

import csv
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .. import osm
from .. import search_providers as sp
from ..extract import exclude_hit
from ..fetch import Blocked, Fetcher, html_to_page
from ..util import domain_of, normalize_email

TERMS = ("open-data", "official-api", "public-pages", "user-supplied", "terms-violating")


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
    notes_addr: str = ""
    listing: bool = False         # a directory record with no website of its own: its URL is not the business's domain


@dataclass
class Result:
    candidates: list = field(default_factory=list)
    new_tasks: list = field(default_factory=list)


def _alnum(s: str) -> str:
    return "".join(ch for ch in (s or "").casefold() if ch.isalnum())


_SLOGAN_START = {"explore", "welcome", "home", "discover", "best", "top", "find", "book", "your", "contact", "about", "get", "learn",
                 "see", "visit", "shop", "buy", "call", "we", "our", "the", "a", "an"}


def _company_from_title(title: str, domain: str) -> str:
    """A page title is often a slogan ("Explore the Luxurious"). A title part that matches the site's domain name wins. A lone short
    title that does not read like a slogan is kept. Anything else falls back to the bare domain, which is at least true."""
    host = (domain or "").lower().removeprefix("www.")
    label = _alnum(host.split(".")[0])
    raw = (title or "").strip()
    parts = [p.strip() for p in re.split(r"\s+[|\u2013\u2014:\-]+\s+|\s*::\s*", raw) if p.strip()]
    best = None
    for p in parts:
        n = _alnum(p)
        if len(n) >= 3 and len(label) >= 3 and (n in label or label in n):
            if best is None or len(n) > len(_alnum(best)):
                best = p
    if best:
        return best
    keep = [p for p in parts if len(p.split()) <= 5 and p.split()[0].casefold() not in _SLOGAN_START]
    return keep[-1] if keep else (host or raw)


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


class OsmSource:
    """Businesses from OpenStreetMap (free, no key). OSM only finds names and websites; the business's own site is then read like any
    other page, so evidence still has to be a verbatim quote from that page."""
    name, terms_status = "osm", "open-data"

    def plan(self, spec):
        return [{"type": "osm_geo", "place": p, "tags": list(spec.get("tags") or osm.DEFAULT_TAGS), "n": int(spec.get("max_results", 50))}
                for p in spec["places"]]

    def process(self, task, fetcher: Fetcher, cfg) -> Result:
        t = task["type"]
        if t == "osm_geo":
            pg = fetcher.get(osm.nominatim_url(task["place"]), check_robots=False, accept="application/json")
            if pg.status >= 400:
                raise RuntimeError(f"Nominatim HTTP {pg.status}")
            box = osm.parse_bbox(pg.raw)
            if not box:
                raise RuntimeError(f"place not found: {task['place']!r}")
            return Result(new_tasks=[{"type": "osm_query", "bbox": box, "tag": tg, "n": task["n"], "place": task["place"]} for tg in task["tags"]])
        if t == "osm_query":
            pg = fetcher.get(osm.overpass_url(task["bbox"], task["tag"], task["n"]), check_robots=False, accept="application/json",
                             timeout=60)  # public Overpass often needs 30-40 s
            if pg.status >= 400:
                raise RuntimeError(f"Overpass HTTP {pg.status}")
            excl = _exclusions(cfg, task.get("segment", ""))
            out, seen, listed = [], set(), []
            for b in osm.parse_overpass(pg.raw):
                host = domain_of(b["website"])
                if exclude_hit(" ".join([b["text"], b["website"], b["name"]]), excl):
                    continue
                if not host or sp.is_platform(host):
                    # No website of its own: keep the listing itself as a prospect (no page to read, so no evidence).
                    if b["name"] and b["id"]:
                        listed.append(Candidate(source="osm", url=f"https://www.openstreetmap.org/{b['id']}", text="", title=b["text"], company=b["name"],
                                                email=normalize_email(b["email"]), email_origin="published" if b["email"] else "none",
                                                phone=b["phone"], terms_status="open-data", notes_addr=b["address"], listing=True))
                    continue
                if host in seen:
                    continue
                seen.add(host)
                out.append({"type": "web", "url": b["website"], "osm_name": b["name"], "osm_email": b["email"], "osm_phone": b["phone"]})
            return Result(listed, out)
        res = _WEB.process(task, fetcher, cfg)           # the business's own website
        for c in res.candidates:
            c.source, c.terms_status = "osm", "public-pages"
            if task.get("osm_name"):
                c.company = task["osm_name"]
            c.phone = c.phone or task.get("osm_phone", "")
            if not c.email and task.get("osm_email"):
                c.email, c.email_origin = normalize_email(task["osm_email"]), "published"
        return res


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


def _exclusions(cfg, segment: str) -> list:
    excl = list((cfg.get("icp") or {}).get("exclude_keywords") or [])
    for sg in cfg.get("segments") or []:
        if sg.get("name") == segment:
            excl += list(sg.get("exclude_keywords") or [])
    return excl


class SearchSource:
    """Open-web discovery through a paid search API (the key is compulsory). The API only finds URLs.
    Every result is then fetched like a hand-picked page (robots.txt, exclusions, signals, verified quotes, gate),
    so a snippet from the search engine is never used as evidence."""
    name, terms_status = "search", "public-pages"

    def plan(self, spec):
        prov = spec.get("provider") or sp.DEFAULT_PROVIDER
        return [{"type": "search", "query": q, "provider": prov, "n": int(spec.get("max_results", 10)), "country": spec.get("country", "")}
                for q in spec["queries"]]

    def process(self, task, fetcher: Fetcher, cfg) -> Result:
        if task["type"] == "web":                       # a result URL found by an earlier search task
            res = _WEB.process(task, fetcher, cfg)
            for c in res.candidates:
                c.source = "search"
            return res
        key = sp.api_key(cfg, task["provider"])
        if not key:
            raise sp.SearchKeyMissing(f"{sp.KEY_ENV[task['provider']]} is not set")
        url, headers = sp.build_request(task["provider"], task["query"], task["n"], task.get("country", ""), key)
        pg = fetcher.get(url, check_robots=False, accept="application/json", headers=headers)
        if pg.status in (401, 403):
            raise sp.SearchKeyMissing(f"{task['provider']} refused the key (HTTP {pg.status})")
        if pg.status >= 400:
            raise RuntimeError(f"search API HTTP {pg.status}")
        hits = sp.parse_response(task["provider"], pg.raw)
        excl = _exclusions(cfg, task.get("segment", ""))
        out, seen = [], set()
        for h in hits:
            u, host = h["url"], domain_of(h["url"])
            if not u.startswith(("http://", "https://")) or sp.is_platform(host) or host in seen:
                continue
            if exclude_hit(" ".join([h["title"], h["snippet"], u]), excl):   # cheap early drop; ingest() checks the full page again
                continue
            seen.add(host)
            out.append({"type": "web", "url": u})
        return Result(new_tasks=out)


_WEB = WebSource()


REGISTRY = {"osm": OsmSource(), "search": SearchSource(), "web": WebSource(), "csv": CsvSource()}
