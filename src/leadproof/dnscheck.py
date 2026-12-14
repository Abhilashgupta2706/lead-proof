"""Will an email to this address bounce because its domain is dead? Checked with plain DNS, never by contacting a mailbox.

Mail: DNS-over-HTTPS (Cloudflare, then Google) for MX. Only the DOMAIN is sent, never the address, no client subnet. Verdicts:
  ok        the domain has a mail server (MX), or no MX but an address record (RFC 5321 implicit MX)
  nxdomain  the domain does not exist. Only when BOTH providers say so in the same check
  no_mail   the domain exists but has no MX (or a null MX) and no A/AAAA record, answered cleanly
  unknown   anything else (a provider failed, SERVFAIL, timeout, rate limit). Never blocks anything
Site: the local resolver only (nothing leaves the machine). Informational, it never blocks.
An MX that points at a host that does not resolve still counts as ok here; this cannot prove a mailbox exists."""
from __future__ import annotations

import json
import re
import socket
import urllib.parse
import urllib.request

from .util import domain_of

PROVIDERS = ("https://cloudflare-dns.com/dns-query", "https://dns.google/resolve")
HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
FREE_SKIP = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.in", "outlook.com", "hotmail.com", "live.com", "icloud.com", "aol.com",
             "proton.me", "protonmail.com", "rediffmail.com", "gmx.com", "zoho.com", "yandex.com"}
BLOCKING = ("nxdomain", "no_mail")
LABEL = {"nxdomain": "Domain does not exist: email will bounce", "no_mail": "No mail server for this domain: email will bounce",
         "unknown": "Domain could not be checked"}


def _ascii(domain: str) -> str | None:
    d = (domain or "").strip().strip(".").lower()
    try:
        d = d.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return d if HOST_RE.match(d) else None


def http_json(url: str, timeout: float = 5.0):
    """One DoH GET. Returns the parsed JSON, or None on any failure (network, non-200, not JSON)."""
    req = urllib.request.Request(url, headers={"Accept": "application/dns-json", "User-Agent": "dns-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                return None
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _query(provider: str, name: str, rtype: str, get):
    """(rcode, answers) or None when the provider could not give a usable answer (SERVFAIL, REFUSED, odd body, failure)."""
    d = get(f"{provider}?name={urllib.parse.quote(name)}&type={rtype}")
    if not isinstance(d, dict) or "Status" not in d:
        return None
    if d["Status"] not in (0, 3):
        return None
    return d["Status"], [a for a in (d.get("Answer") or []) if isinstance(a, dict)]


def _provider_verdict(provider: str, name: str, get) -> str:
    mx = _query(provider, name, "MX", get)
    if mx is None:
        return "unknown"
    rcode, ans = mx
    if rcode == 3:
        return "nxdomain"
    records = [str(a.get("data", "")).strip() for a in ans if a.get("type") == 15]
    real = [r for r in records if r and not re.match(r"^0\s+\.?$", r)]
    if real:
        return "ok"
    for t in ("A", "AAAA"):                         # no usable MX: mail goes to the address record (RFC 5321 5.1)
        q = _query(provider, name, t, get)
        if q is None:
            return "unknown"
        if q[0] == 3:
            return "nxdomain"
        if any(a.get("type") in (1, 28) for a in q[1]):
            return "ok"
    return "no_mail"


def mail_status(domain: str, get=None) -> str:
    get = get or http_json
    name = _ascii(domain)
    if name is None or name in FREE_SKIP:
        return "unknown" if name is None else "ok"
    verdicts = [_provider_verdict(p, name, get) for p in PROVIDERS]
    if "ok" in verdicts:
        return "ok"
    if all(v == "nxdomain" for v in verdicts):
        return "nxdomain"
    if all(v in ("no_mail", "nxdomain") for v in verdicts):
        return "no_mail" if "no_mail" in verdicts else "unknown"
    return "unknown"


def site_status(domain: str, resolve=None) -> str:
    resolve = resolve or socket.getaddrinfo
    name = _ascii(domain)
    if name is None or name in FREE_SKIP:
        return ""
    try:
        resolve(name, 80)
        return "ok"
    except socket.gaierror as e:
        return "nxdomain" if e.errno in (getattr(socket, "EAI_NONAME", -2), getattr(socket, "EAI_NODATA", -5)) else "unknown"
    except Exception:
        return "unknown"


def enabled(cfg) -> bool:
    return bool((cfg.get("email_check") or {}).get("dns", True))


def refresh_lead(store, cfg, lead_id: str, cache: dict | None = None) -> dict:
    """Re-check one lead's mail and site domains now and store the result. Never deletes the address and never sends anything."""
    if not enabled(cfg):
        return {"mail": "", "site": ""}
    cache = cache if cache is not None else {}
    lead = store.get_lead(lead_id)
    mail = site = ""
    if lead["email"]:
        dom = domain_of(lead["email"])
        if ("m", dom) not in cache:
            m = mail_status(dom)
            if m == "unknown":
                import time as _t
                _t.sleep(0.5)
                m = mail_status(dom)
            cache[("m", dom)] = m
        mail = cache[("m", dom)]
    if lead["domain"]:
        site = cache.setdefault(("s", lead["domain"]), site_status(lead["domain"]))
    store.set_dns(lead_id, mail, site)
    return {"mail": mail, "site": site}


def refresh_all(store, cfg, only_unchecked: bool = False, cache: dict | None = None) -> dict:
    cache = cache if cache is not None else {}
    n = {"checked": 0, "blocked": 0}
    for lead in store.all_leads():
        if lead["status"] in ("suppressed", "contacted", "rejected") or not (lead["email"] or lead["domain"]):
            continue
        if only_unchecked and (lead["dns_checked_at"] or "") and "unknown" not in (lead["mail_dns"] or "", lead["site_dns"] or ""):
            continue
        r = refresh_lead(store, cfg, lead["id"], cache)
        n["checked"] += 1
        n["blocked"] += r["mail"] in BLOCKING
    return n
