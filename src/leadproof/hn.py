"""Hacker News through its official Algolia API (free, no key). Request building and response parsing only, no network here.

Only the monthly threads posted by the official `whoishiring` account are used ("Seeking freelancer?", "Who is hiring?"),
and only their top-level comments: people there publish a contact address so that it can be used to reply.
A comment is the page: its stripped text is what signals and quotes are checked against.
"""
from __future__ import annotations

import html
import json
import re
import time
from urllib.parse import quote_plus

BASE = "https://hn.algolia.com/api/v1/"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
HREF_RE = re.compile(r'href="([^"]+)"', re.I)


def threads_url(title_query: str, n: int = 6) -> str:
    return f"{BASE}search_by_date?query={quote_plus(title_query)}&tags=story,author_whoishiring&hitsPerPage={max(1, min(int(n), 20))}"


def comments_url(story_id, keyword: str = "", page: int = 0, per_page: int = 100) -> str:
    sid = int(story_id)
    return (f"{BASE}search_by_date?query={quote_plus(keyword)}&tags=comment,story_{sid}"
            f"&hitsPerPage={max(1, min(int(per_page), 100))}&page={max(0, int(page))}")


def parse_threads(raw: str, title_query: str, max_threads: int = 2, max_age_days: int = 70, now: float | None = None) -> list:
    """[{id, title}] of the newest threads whose title contains the query (case ignored), no older than max_age_days."""
    data = _load(raw)
    cutoff = (now if now is not None else time.time()) - max_age_days * 86400
    out = []
    for h in data.get("hits") or []:
        title = h.get("title") or ""
        if title_query.casefold() in title.casefold() and (h.get("created_at_i") or 0) >= cutoff and h.get("objectID"):
            out.append({"id": str(h["objectID"]), "title": title})
    return out[: max(1, int(max_threads))]


def clean(text_html: str) -> str:
    """Comment HTML to plain text. Links are kept as 'text (url)' so a company site in the comment is not lost."""
    s = text_html or ""
    s = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', lambda m: f"{html.unescape(re.sub('<[^>]+>', '', m.group(2)))} ({html.unescape(m.group(1))})", s, flags=re.S | re.I)
    s = re.sub(r"<p>|<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\r\f\v]+", " ", s)).strip()


def parse_comments(raw: str, story_id) -> list:
    """Top-level comments only: [{id, url, text, author, ts}]. Replies and deleted comments are skipped."""
    data = _load(raw)
    out = []
    for h in data.get("hits") or []:
        if str(h.get("parent_id")) != str(story_id) or not h.get("comment_text"):
            continue
        out.append({"id": str(h.get("objectID")), "url": f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                    "text": clean(h["comment_text"]), "author": h.get("author") or "", "ts": h.get("created_at_i") or 0})
    return out


def pages_in(raw: str) -> int:
    return int(_load(raw).get("nbPages") or 0)


def _load(raw: str) -> dict:
    try:
        d = json.loads(raw or "{}")
    except json.JSONDecodeError as e:
        raise RuntimeError(f"Hacker News API returned invalid JSON: {e}") from e
    if not isinstance(d, dict):
        raise RuntimeError("Hacker News API returned an unexpected answer")
    return d
