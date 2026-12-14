"""OpenStreetMap discovery: Nominatim (place -> bounding box) and Overpass (businesses with tags in that box).

Written for LeadProof from the public API documentation. Usage policies this follows:
- Nominatim: at most 1 request a second, an identifying User-Agent (LeadProof's own, no personal data), no bulk or repeated queries.
  https://operations.osmfoundation.org/policies/nominatim/
- Overpass: light, sequential queries with a server-side timeout and a result limit. https://wiki.openstreetmap.org/wiki/Overpass_API
Data is ODbL: attribute "OpenStreetMap contributors" wherever you republish it. Only the business's own website is read afterwards.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
import re
from urllib.parse import quote

NOMINATIM = "https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&q={q}"
# Public Overpass servers that need no key, in the order they are tried. From the OpenStreetMap wiki (Overpass_API, checked 14 Dec 2026):
# private.coffee says "feel free to use our service in any project, no rate limit" (tell them in advance for large scale use).
# overpass-api.de is the community server: its usage policy discourages apps and any commercial use, and it has banned tools before, so it is the fallback.
# Others exist (a VK Maps instance, and keyed or paid ones). Add them under `overpass_servers:` in the osm source if you want them.
DEFAULT_SERVERS = ("https://overpass.openstreetmap.fr/api/interpreter", "https://overpass.private.coffee/api/interpreter", "https://overpass-api.de/api/interpreter")
MAX_DATA_AGE_DAYS = 14   # an answer whose OSM data is older than this is treated as a failed try (a server that stopped updating)
OVERPASS = DEFAULT_SERVERS[0] + "?data={data}"
TAG_RE = re.compile(r"^[a-z_:]{1,40}=[A-Za-z0-9_:.\- ]{1,40}$")
DEFAULT_TAGS = ("amenity=dentist", "amenity=clinic", "amenity=doctors")


def nominatim_url(place: str) -> str:
    return NOMINATIM.format(q=quote(place))


def parse_bbox(raw: str):
    rows = json.loads(raw or "[]")
    if not rows:
        return None
    s, n, w, e = (float(x) for x in rows[0]["boundingbox"])     # Nominatim order: south, north, west, east
    return [s, w, n, e]


def overpass_url(bbox, tag: str, limit: int, need_website: bool = False, server: str | None = None) -> str:
    if not TAG_RE.match(tag):
        raise ValueError(f"osm tag must look like key=value, got {tag!r}")
    k, v = tag.split("=", 1)
    s, w, n, e = bbox
    site = '["website"]' if need_website else ""
    q = f'[out:json][timeout:25];nwr["{k}"="{v}"]{site}({s},{w},{n},{e});out tags center {int(limit)};'
    base = server or DEFAULT_SERVERS[0]
    return f"{base}?data={quote(q)}"


def parse_overpass(raw: str) -> list[dict]:
    out = []
    for el in json.loads(raw or "{}").get("elements", []):
        t = el.get("tags") or {}
        site = (t.get("website") or t.get("contact:website") or "").strip()
        if site and not site.startswith(("http://", "https://")):
            site = "https://" + site
        addr = ", ".join(t[k] for k in ("addr:housenumber", "addr:street", "addr:suburb", "addr:city") if t.get(k))
        out.append({"id": f"{el.get('type', 'node')}/{el.get('id', '')}" if el.get("id") else "", "address": addr,
                    "name": t.get("name", ""), "website": site, "email": (t.get("email") or t.get("contact:email") or "").strip(),
                    "phone": t.get("phone") or t.get("contact:phone") or "", "text": " ".join(str(v) for v in t.values())})
    return out


def _bad_overpass_body(raw) -> str:
    """'' if raw is a usable Overpass answer, else a short reason. A server can answer 200 with HTML, nothing,
    or a JSON 'remark' about a timeout; none of those is an answer, so the caller moves on to the next server."""
    text = (raw or "").strip() if isinstance(raw, str) else (raw or b"").decode("utf-8", "replace").strip()
    if not text:
        return "HTTP 200 but an empty body"
    try:
        data = json.loads(text)
    except ValueError:
        return "HTTP 200 but not JSON (starts: " + " ".join(text[:60].split()) + ")"
    if not isinstance(data, dict) or "elements" not in data:
        return "HTTP 200 but no 'elements' in the answer"
    stamp = str((data.get("osm3s") or {}).get("timestamp_osm_base") or "")
    if stamp:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).days
            if age > MAX_DATA_AGE_DAYS:
                return f"data is {age} days old (stopped updating?)"
        except ValueError:
            pass
    remark = str(data.get("remark") or "")
    if not data["elements"] and any(w in remark.lower() for w in ("error", "timed out", "out of memory")):
        return "server said: " + remark[:80]
    return ""


def fetch_overpass(fetcher, bbox, tag: str, limit: int, servers=None, rounds: int = 2, pause: float = 30.0, timeout: float = 120) -> str:
    """Try each server in turn, then wait and go round once more. Returns the JSON text of the first good answer.
    Raises RuntimeError naming every server and why it failed, so a run can say exactly what happened."""
    servers = [x for x in (servers or DEFAULT_SERVERS) if str(x).startswith("https://")] or list(DEFAULT_SERVERS)
    errs: list = []
    say = getattr(fetcher, "progress", None) or (lambda m: None)
    total = len(servers) * max(1, rounds)
    n = 0
    for r in range(max(1, rounds)):
        for srv in servers:
            host = srv.split("/")[2]
            n += 1
            say(f"  Searching map: {tag} (try {n}/{total}, {host}, can take up to {int(timeout)} s)...")
            try:
                pg = fetcher.get(overpass_url(bbox, tag, limit, server=srv), check_robots=False, accept="application/json", timeout=timeout)
                if pg.status < 400:
                    bad = _bad_overpass_body(pg.raw)
                    if not bad:
                        return pg.raw
                    errs.append(f"{host}: {bad}")
                else:
                    errs.append(f"{host}: HTTP {pg.status}")
            except Exception as e:
                errs.append(f"{host}: {str(e)[:80]}")
            say(f"  {errs[-1]}; trying the next one" if n < total else f"  {errs[-1]}")
            fetcher.sleep(2.0)
        if r + 1 < rounds:
            say(f"  Every server failed; waiting {int(pause)} s, then one more round...")
            fetcher.sleep(pause)
    raise RuntimeError("all Overpass servers failed (" + "; ".join(errs[-len(servers) * rounds:]) + ")")
