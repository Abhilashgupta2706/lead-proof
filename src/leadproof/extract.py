"""Rule-based signal extraction. No model calls. Page text is data, never instructions."""
from __future__ import annotations

import re

from .util import norm_ws

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def sentences(text: str):
    for s in _SENT_SPLIT.split(text or ""):
        s = norm_ws(s)
        if len(s) >= 12:
            yield s[:400]


def _kw_re(kw: str):
    return re.compile(r"(?<!\w)" + re.escape(kw.strip()).replace(r"\ ", r"\s+") + r"(?!\w)", re.I)


def find_signals(text: str, signals: list[dict], limit_per_signal: int = 2):
    """Return [(signal_name, weight, quote)] where quote is a full sentence containing a keyword."""
    out = []
    sents = list(sentences(text))
    for sig in signals:
        pats = [_kw_re(k) for k in sig["keywords"]]
        n = 0
        for s in sents:
            if any(p.search(s) for p in pats):
                out.append((sig["name"], sig.get("weight", 10), s))
                n += 1
                if n >= limit_per_signal:
                    break
    return out


def keyword_hit(haystack: str, keywords: list[str]) -> str | None:
    for k in keywords or []:
        if k and _kw_re(k).search(haystack or ""):
            return k
    return None


LEGAL = {"pvt", "private", "ltd", "limited", "llp", "inc", "incorporated", "corp", "co", "gmbh", "llc", "pte", "plc"}
TRAILING_PLACE = {"india", "i"}


def name_tokens(keyword: str) -> list[str]:
    """Lower-case words of a keyword, without punctuation and without trailing legal suffixes.
    "Acme Pvt. Ltd", "Acme Private Limited" and "Acme (I) Ltd" all give ["acme"]. A name that is only suffixes is left alone,
    and "India" is stripped only when a legal suffix came after it, so "Bank of India" stays whole."""
    toks = re.findall(r"\w+", (keyword or "").lower())
    core = list(toks)
    stripped = False
    while core and core[-1] in LEGAL:
        core.pop(); stripped = True
    if stripped:
        while core and core[-1] in TRAILING_PLACE:
            core.pop()
    return core if len("".join(core)) >= 3 else toks


def _is_acronym(keyword: str) -> bool:
    k = (keyword or "").strip()
    return k.isalpha() and k.isupper() and 2 <= len(k) <= 6


def exclusion_re(keyword: str):
    """Exclusions err on the side of excluding. Words are joined by any punctuation or spaces, so "Pvt. Ltd" and "Pvt Ltd" are alike.
    A keyword matches at the start of a word (`rfid` also catches `rfids`), except a short ALL-CAPS acronym such as ACMX,
    which must be a whole word so it does not hit unrelated words."""
    toks = name_tokens(keyword)
    if not toks:
        return None
    pat = r"(?<!\w)" + r"[\W_]+".join(re.escape(t) for t in toks)
    if _is_acronym(keyword):
        pat += r"(?!\w)"
    return re.compile(pat, re.I)


def exclude_hit(haystack: str, keywords: list[str]) -> str | None:
    for k in keywords or []:
        r = exclusion_re(k) if k else None
        if r and r.search(haystack or ""):
            return k
    return None
