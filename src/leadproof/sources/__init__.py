"""Source adapters. Each declares how it gets data, so the gate can refuse terms-violating ones.

A source turns a config entry into tasks (plan) and a task into candidates (process).
Add your own by registering a class in REGISTRY.
"""
from __future__ import annotations

import re

import csv
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
import ipaddress
from urllib.parse import urldefrag, urljoin, urlparse

from .. import hn
from .. import osm
from .. import search_providers as sp
from ..extract import exclude_hit
from ..fetch import Blocked, Fetcher, classify_fetch_error, html_to_page
from ..emailcheck import FREE as FREE_MAIL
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
    email_page: str = ""        # the page of the site that showed the address, when it was not the first one
    listing: bool = False         # a directory record with no website of its own: its URL is not the business's domain
    fetch_status: str = ""        # '' = page read; else why the business's own website could not be read (see fetch.classify_fetch_error)


@dataclass
class Result:
    candidates: list = field(default_factory=list)
    new_tasks: list = field(default_factory=list)
    error: str = ""               # the task failed but still produced a candidate (a map listing whose website could not be read)
    blocked: bool = False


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


# Addresses on a page that are never the business's own contact (platform and tooling noise).
_NOISE_MAIL = ("wixpress.com", "sentry.io", "sentry-next.wixpress.com", "example.com", "example.org", "domain.com", "yourdomain.com", "email.com",
               "godaddy.com", "wordpress.com", "wordpress.org", "w3.org", "schema.org", "google.com", "googlemail.com", "facebook.com", "cloudflare.com")


def site_email(emails, host: str) -> str:
    """The business's address from its own page. An address on the site's own domain wins. Otherwise a page often shows the
    practice's address on a sister domain (thewhitearch.com shows an address on another domain), so one address on a
    different non-platform domain is taken, but only when it is the only such address: two make it a guess between a business
    and an agency or a plugin, and then none is used."""
    own = [e for e in emails if domain_of(e) == host or domain_of(e).endswith("." + host) or host.endswith("." + domain_of(e))]
    if own:
        return own[0]
    other = list(dict.fromkeys(e for e in emails if domain_of(e) and not any(domain_of(e) == n or domain_of(e).endswith("." + n) for n in _NOISE_MAIL)))
    return other[0] if len(other) == 1 else ""


CONTACT_PATH = re.compile(r"/(contact|contact-us|contactus|about|about-us|aboutus|reach-us|appointments?)(/|\.\w+)?$", re.I)


def _variants(url: str, kind: str, why: str = "") -> list:
    """Other spellings of a site address worth one try when the first one cannot be reached: the same host with or without www,
    and, only when the certificate itself was refused, plain http (tried last). Evidence is checked against the text fetched."""
    p = urlparse(url)
    try:
        if not p.hostname or p.port or ipaddress.ip_address(p.hostname):
            return []
    except ValueError:
        pass
    host = p.hostname[4:] if p.hostname.startswith("www.") else "www." + p.hostname
    toggled = p._replace(netloc=host).geturl()
    if kind == "ssl":
        return [toggled, p._replace(scheme="http").geturl()] if "certificate" in why.lower() else [toggled]
    return [toggled] if kind == "dns" else []


def get_site(fetcher: Fetcher, url: str):
    """fetcher.get, plus up to two other spellings when the site's name does not resolve (dns) or its certificate is refused (ssl).
    Every try goes through the fetcher (robots.txt, delay). A robots.txt refusal on a variant is final, and a variant that answers with
    an HTTP error proves the name resolves, so that error is reported instead of dns or ssl."""
    try:
        return fetcher.get(url)
    except Exception as first:
        kind = classify_fetch_error(str(first))
        if isinstance(first, Blocked) or kind not in ("dns", "ssl"):
            raise
        answered = 0
        for alt in _variants(url, kind, str(first)):
            try:
                pg = fetcher.get(alt)
            except Blocked:
                raise
            except Exception:
                continue
            if pg.status < 400:
                return pg
            answered = pg.status
        if answered:
            raise RuntimeError(f"HTTP {answered}")
        raise first


def contact_emails(fetcher: Fetcher, pg, limit: int) -> dict:
    """{address: page url} for addresses on the site's own domain shown on up to `limit` contact or about pages that the page itself links
    to (same scheme, host and port only, found in its links, never guessed). A page that was redirected elsewhere is ignored. Failures are
    ignored: this is a bonus read."""
    base = urlparse(pg.url)
    host, seen, found = domain_of(pg.url), {urldefrag(pg.url)[0]}, {}
    for href in pg.links:
        u = urldefrag(urljoin(pg.url, href))[0]
        q = urlparse(u)
        if (len(seen) > limit or q.scheme != base.scheme or q.port != base.port or domain_of(u) != host or u in seen
                or not CONTACT_PATH.search(q.path)):
            continue
        seen.add(u)
        try:
            sub_pg = fetcher.get(u)
        except Exception:
            continue
        final = urlparse(sub_pg.final_url or u)
        if sub_pg.status >= 400 or final.scheme != base.scheme or domain_of(sub_pg.final_url or u) != host:
            continue
        for e in sub_pg.emails:
            if domain_of(e) == host or domain_of(e).endswith("." + host):
                found.setdefault(e, u)
    return found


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
        pg = get_site(fetcher, task["url"])
        if pg.status >= 400:
            raise RuntimeError(f"HTTP {pg.status}")
        host = domain_of(pg.url)
        emails = pg.emails
        email = site_email(emails, host)
        limit = int(cfg["budget"].get("max_extra_pages_per_site", 2))
        page_of = {}
        if not email and limit > 0:           # no address on the page itself: look at its own contact or about page
            page_of = contact_emails(fetcher, pg, limit)
            emails = list(dict.fromkeys(emails + list(page_of)))
            email = site_email(emails, host)
        return Result([Candidate(
            source="web", url=pg.url, text=pg.text, title=pg.title, domain=host, company=_company_from_title(pg.title, host),
            email=email, email_origin="published" if email else "none", emails_seen=emails, terms_status="public-pages",
            email_page=page_of.get(email, ""))])


class OsmSource:
    """Businesses from OpenStreetMap (free, no key). OSM only finds names and websites; the business's own site is then read like any
    other page, so evidence still has to be a verbatim quote from that page."""
    name, terms_status = "osm", "open-data"

    def plan(self, spec):
        return [{"type": "osm_geo", "place": p, "tags": list(spec.get("tags") or osm.DEFAULT_TAGS), "n": int(spec.get("max_results", 50)),
                 "servers": list(spec.get("overpass_servers") or [])}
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
            return Result(new_tasks=[{"type": "osm_query", "bbox": box, "tag": tg, "n": task["n"], "place": task["place"], "servers": task.get("servers") or []} for tg in task["tags"]])
        if t == "osm_query":
            raw = osm.fetch_overpass(fetcher, task["bbox"], task["tag"], task["n"], task.get("servers"))   # tries each server, then once more after a pause
            excl = _exclusions(cfg, task.get("segment", ""))
            out, seen, listed = [], set(), []
            for b in osm.parse_overpass(raw):
                host = domain_of(b["website"])
                if exclude_hit(" ".join([b["text"], b["website"], b["name"]]), excl):
                    continue
                if not host or sp.is_platform(host):
                    # No website of its own: keep the listing itself as a prospect (no page to read, so no evidence).
                    if b["name"] and b["id"]:
                        listed.append(Candidate(source="osm", url=f"https://www.openstreetmap.org/{b['id']}", text="", title=b["text"], company=b["name"],
                                                email=normalize_email(b["email"]), email_origin="provided" if b["email"] else "none",
                                                phone=b["phone"], terms_status="open-data", notes_addr=b["address"], listing=True))
                    continue
                if host in seen:
                    continue
                seen.add(host)
                out.append({"type": "web", "url": b["website"], "osm_name": b["name"], "osm_email": b["email"], "osm_phone": b["phone"]})
            return Result(listed, out)
        try:
            res = _WEB.process(task, fetcher, cfg)       # the business's own website
        except Exception as e:
            # The map says this business has a website, so keep the listing (name, phone, any address on the map) and say why the site was not read.
            return _keep_listing(task, str(e), isinstance(e, Blocked))
        for c in res.candidates:
            c.source, c.terms_status = "osm", "public-pages"
            if task.get("osm_name"):
                c.company = task["osm_name"]
            c.phone = c.phone or task.get("osm_phone", "")
            if not c.email and task.get("osm_email"):
                c.email = normalize_email(task["osm_email"])
                c.email_origin = "published" if c.email in c.emails_seen else "provided"   # published = seen on the business's page
        return res


def _keep_listing(task, why: str, blocked: bool) -> Result:
    site = task["url"]
    mail = normalize_email(task.get("osm_email", ""))
    return Result([Candidate(source="osm", url=site, text="", company=task.get("osm_name", ""), email=mail, email_origin="provided" if mail else "none",
                             phone=task.get("osm_phone", ""), domain=domain_of(site), terms_status="open-data", fetch_status=classify_fetch_error(why))],
                  error=why, blocked=blocked)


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
        if pg.status in (401, 402, 403, 422):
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


class SourceProblem(RuntimeError):
    """A source failed for a reason it can explain: `fix` says what the person can do."""
    def __init__(self, msg: str, fix: str):
        super().__init__(msg)
        self.fix = fix


class HnSource:
    """Stated needs from the official monthly Hacker News threads (free, no key, official API). A comment is the page: the quote must be
    a verbatim part of the comment, which is checked like any page. A comment is kept only if it shows a business's own website or an
    address on a business domain, because a bare thread link or a free-mail address is not a company you can identify."""
    name, terms_status = "hn", "official-api"

    def plan(self, spec):
        return [{"type": "hn_threads", "title": t, "max_threads": int(spec.get("max_threads", 2)), "days": int(spec.get("days", 70)),
                 "keywords": list(spec.get("keywords") or []), "first_line": [x.casefold() for x in spec.get("first_line_contains") or []],
                 "n": int(spec.get("max_results", 100))} for t in spec["threads"]]

    def process(self, task, fetcher: Fetcher, cfg) -> Result:
        t = task["type"]
        if t == "hn_threads":
            pg = fetcher.get(hn.threads_url(task["title"]), check_robots=False, accept="application/json")
            if pg.status >= 400:
                raise RuntimeError(f"Hacker News API HTTP {pg.status}")
            found = hn.parse_threads(pg.raw, task["title"], task["max_threads"], task["days"])
            if not found:
                raise SourceProblem(f"no Hacker News thread posted in the last {task['days']} days has a title like {task['title']!r}",
                                    "That monthly thread is not being posted any more, or has a different title. Open https://news.ycombinator.com/user?id=whoishiring to see what is "
                                    "current, then change `threads` in the hn source (or remove the source). The other sources still ran.")
            return Result(new_tasks=[{"type": "hn_comments", "story": f["id"], "kw": kw, "page": 0, "first_line": task["first_line"], "n": task["n"]}
                                     for f in found for kw in (task["keywords"] or [""])])
        pg = fetcher.get(hn.comments_url(task["story"], task["kw"], task["page"]), check_robots=False, accept="application/json")
        if pg.status >= 400:
            raise RuntimeError(f"Hacker News API HTTP {pg.status}")
        excl = _exclusions(cfg, task.get("segment", ""))
        out = []
        for c in hn.parse_comments(pg.raw, task["story"])[: task["n"]]:
            first = c["text"].split("\n", 1)[0].casefold()
            if task["first_line"] and not any(x in first for x in task["first_line"]):
                continue                          # for example 'seeking work' posts by freelancers in the same thread
            cand = _hn_candidate(c, excl)
            if cand:
                out.append(cand)
        return Result(out)


def _hn_candidate(c: dict, excl: list):
    text = c["text"]
    if exclude_hit(text, excl):
        return None
    emails = [normalize_email(e) for e in hn.EMAIL_RE.findall(text)]
    emails = [e for e in dict.fromkeys(emails) if e]
    site = ""
    for m in re.findall(r"\((https?://[^)\s]+)\)|(https?://[^\s)]+)", text):
        u = m[0] or m[1]
        if domain_of(u) and not sp.is_platform(domain_of(u)) and domain_of(u) not in FREE_MAIL and "ycombinator.com" not in domain_of(u):
            site = domain_of(u)
            break
    biz = [e for e in emails if domain_of(e) not in FREE_MAIL and not sp.is_platform(domain_of(e))]
    domain = site or (domain_of(biz[0]) if biz else "")
    if not domain:
        return None
    own = [e for e in emails if domain_of(e) == domain or domain_of(e).endswith("." + domain)]
    email = (own or biz or [""])[0]
    first = text.split("\n", 1)[0]
    company = re.split(r"\s*[|:\u2013\u2014]\s*", first)[0].strip()[:80] or domain
    return Candidate(source="hn", url=c["url"], text=text, title=first[:120], company=company, email=email, email_origin="published" if email else "none",
                     domain=domain, terms_status="official-api", emails_seen=emails)


_WEB = WebSource()


REGISTRY = {"osm": OsmSource(), "hn": HnSource(), "search": SearchSource(), "web": WebSource(), "csv": CsvSource()}
