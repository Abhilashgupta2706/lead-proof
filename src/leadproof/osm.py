"""OpenStreetMap discovery: Nominatim (place -> bounding box) and Overpass (businesses with tags in that box).

Written for LeadProof from the public API documentation. Usage policies this follows:
- Nominatim: at most 1 request a second, an identifying User-Agent (LeadProof's own, no personal data), no bulk or repeated queries.
  https://operations.osmfoundation.org/policies/nominatim/
- Overpass: light, sequential queries with a server-side timeout and a result limit. https://wiki.openstreetmap.org/wiki/Overpass_API
Data is ODbL: attribute "OpenStreetMap contributors" wherever you republish it. Only the business's own website is read afterwards.
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote

NOMINATIM = "https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&q={q}"
OVERPASS = "https://overpass-api.de/api/interpreter?data={data}"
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


def overpass_url(bbox, tag: str, limit: int, need_website: bool = False) -> str:
    if not TAG_RE.match(tag):
        raise ValueError(f"osm tag must look like key=value, got {tag!r}")
    k, v = tag.split("=", 1)
    s, w, n, e = bbox
    site = '["website"]' if need_website else ""
    q = f'[out:json][timeout:25];nwr["{k}"="{v}"]{site}({s},{w},{n},{e});out tags center {int(limit)};'
    return OVERPASS.format(data=quote(q))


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
