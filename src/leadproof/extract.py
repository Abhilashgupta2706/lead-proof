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


def exclude_hit(haystack: str, keywords: list[str]) -> str | None:
    """Exclusions err on the side of excluding: a keyword matches at the start of a word, so `rfid` also catches `rfids`."""
    for k in keywords or []:
        if k and re.search(r"(?<!\w)" + re.escape(k.strip()).replace(r"\ ", r"\s+"), haystack or "", re.I):
            return k
    return None
