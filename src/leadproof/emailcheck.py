"""Free email checks, no guessing and no mailbox probing: syntax, disposable domains, free providers, role addresses, and (optional) MX.

MX uses DNS over HTTPS (Cloudflare, JSON). Only the DOMAIN is sent, never the address. It is off unless email_check.mx is true.
A verdict never proves a mailbox exists; "ok" means only that the domain can receive mail.
"""
from __future__ import annotations

import json
from urllib.parse import quote

from .util import EMAIL_RE, ROLE_PREFIXES_DEFAULT, domain_of, is_role_address, normalize_email

FREE = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.in", "outlook.com", "hotmail.com", "live.com", "icloud.com", "aol.com",
        "proton.me", "protonmail.com", "rediffmail.com", "gmx.com", "zoho.com", "yandex.com"}
DISPOSABLE = {"mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com", "temp-mail.org", "yopmail.com", "trashmail.com",
              "sharklasers.com", "getnada.com", "throwawaymail.com", "dispostable.com", "maildrop.cc", "fakeinbox.com"}
DOH = "https://cloudflare-dns.com/dns-query?name={d}&type=MX"


def mx_status(domain: str, fetcher) -> str:
    """'has_mx', 'no_mx' or 'unknown' (lookup failed: never treated as bad)."""
    try:
        pg = fetcher.get(DOH.format(d=quote(domain)), check_robots=False, accept="application/dns-json")
        if pg.status >= 400:
            return "unknown"
        d = json.loads(pg.raw or "{}")
    except Exception:
        return "unknown"
    if d.get("Status") == 3:                      # NXDOMAIN
        return "no_mx"
    if d.get("Status") == 0:
        return "has_mx" if any(a.get("type") == 15 for a in d.get("Answer") or []) else "no_mx"
    return "unknown"


def check(email: str, mx: str = "unknown", role_prefixes=ROLE_PREFIXES_DEFAULT) -> tuple[str, str]:
    """Return (verdict, reason). verdict: ok | risky | invalid."""
    e = normalize_email(email)
    if not e or not EMAIL_RE.match(e):
        return "invalid", "not a valid address"
    dom = domain_of(e)
    if dom in DISPOSABLE:
        return "invalid", "disposable-address domain"
    if mx == "no_mx":
        return "invalid", "domain has no mail server (no MX record)"
    if dom in FREE:
        return "risky", "free mailbox provider (a person, not a company address)"
    if is_role_address(e, role_prefixes):
        return "risky", "role address (shared inbox)"
    return "ok", "domain can receive mail" if mx == "has_mx" else "syntax ok, MX not checked"
