"""Search API providers for the compulsory `search` source. Request building and response parsing only, no network here.

Both providers are paid APIs with a small free allowance. Keys are read from the environment or .env, never from the config.
Check each provider's current terms yourself, in particular whether you may store results: see docs/sources.md.
"""
from __future__ import annotations

import json
import os
from urllib.parse import quote_plus

from .config import load_env

DEFAULT_PROVIDER = "brave"
KEY_ENV = {"brave": "BRAVE_SEARCH_API_KEY", "serpapi": "SERPAPI_API_KEY"}
MAX_N = {"brave": 20, "serpapi": 20}

# Pages that are not a business's own site. Evidence from a directory, a social post or a forum is not about a company you can contact.
PLATFORMS = (
    "linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com", "youtube.com", "tiktok.com", "pinterest.com",
    "reddit.com", "quora.com", "medium.com", "wikipedia.org", "yelp.com", "glassdoor.com", "indeed.com", "ziprecruiter.com",
    "naukri.com", "clutch.co", "goodfirms.co", "g2.com", "capterra.com", "trustpilot.com", "crunchbase.com", "yellowpages.com",
    "justdial.com", "indiamart.com", "github.com", "stackoverflow.com", "google.com", "bing.com", "amazon.com", "ebay.com",
    "upwork.com", "fiverr.com", "freelancer.com", "wordpress.com", "blogspot.com", "wixsite.com", "substack.com",
)


class SearchKeyMissing(RuntimeError):
    pass


def is_platform(host: str) -> bool:
    h = (host or "").lower().lstrip(".")
    return any(h == p or h.endswith("." + p) for p in PLATFORMS)


def api_key(cfg, provider: str) -> str:
    name = KEY_ENV[provider]
    return os.environ.get(name) or load_env(cfg.root / ".env").get(name, "")


def search_specs(cfg) -> list:
    """Every `search` source in the config, global and per segment."""
    specs = [s for s in cfg.get("sources") or [] if (s or {}).get("type") == "search"]
    for sg in cfg.get("segments") or []:
        specs += [s for s in sg.get("sources") or [] if (s or {}).get("type") == "search"]
    return specs


def missing_keys(cfg) -> list[str]:
    need = {s.get("provider") or DEFAULT_PROVIDER for s in search_specs(cfg)}
    return sorted(KEY_ENV[p] for p in need if p in KEY_ENV and not api_key(cfg, p))


def build_request(provider: str, query: str, n: int, country: str, key: str):
    n = max(1, min(int(n), MAX_N[provider]))
    q = quote_plus(query)
    c = quote_plus(country.lower()) if country else ""
    if provider == "brave":
        url = f"https://api.search.brave.com/res/v1/web/search?q={q}&count={n}" + (f"&country={c}" if c else "")
        return url, {"X-Subscription-Token": key}
    if provider == "serpapi":
        url = f"https://serpapi.com/search.json?engine=google&q={q}&num={n}&api_key={quote_plus(key)}" + (f"&gl={c}" if c else "")
        return url, {}
    raise ValueError(f"unknown search provider {provider!r}")


def parse_response(provider: str, raw: str) -> list[dict]:
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as e:
        raise RuntimeError(f"{provider} returned invalid JSON: {e}") from e
    if provider == "brave":
        rows = [(r.get("title"), r.get("url"), r.get("description")) for r in (data.get("web") or {}).get("results") or []]
    else:
        if data.get("error"):
            raise RuntimeError(f"serpapi error: {str(data['error'])[:120]}")
        rows = [(r.get("title"), r.get("link"), r.get("snippet")) for r in data.get("organic_results") or []]
    return [{"title": t or "", "url": u or "", "snippet": s or ""} for t, u, s in rows if u]
