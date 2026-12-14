"""Built-in buying cues that a business's OWN website can show, as quotable sentences. No model, no cost.

Every cue is a phrase that must appear verbatim in the fetched page, so it goes through the same quote check as any signal.
Absence ("no online booking") cannot be quoted, so it is not detected; the cue is the page saying the process is manual or old.
Switch them on with `signals_builtin: [names]` globally or in a segment. Weights are modest on purpose.
A keyword that starts with `re:` is a regular expression (used for old copyright years).

BOOSTERS are cues that are true of many healthy sites too (a footer year nobody updated). They add a few points to a lead that
already has a real cue, but they are never enough on their own to create a lead, and a draft never quotes them.
"""
from __future__ import annotations

CUES = {
    "phone-only-booking": {"weight": 25, "keywords": [
        "call to book", "call us to book", "call to schedule", "call to make an appointment", "book by phone", "book your appointment by phone",
        "appointments by phone", "phone to book", "call us to schedule", "to book an appointment call", "to make an appointment call"]},
    "outdated-site": {"weight": 20, "keywords": [
        "best viewed in internet explorer", "best viewed with", "flash player required",
        "this site is not mobile friendly"]},
    "placeholder-page": {"weight": 8, "keywords": ["under construction", "coming soon"]},
    "stale-copyright": {"weight": 8, "keywords": [r"re:(?:©|&copy;|copyright)\s*(?:19\d\d|200\d|201[0-8])\b"]},
    "manual-forms": {"weight": 20, "keywords": [
        "download the form", "print and fill", "fill out and email", "fill in and email", "email us the completed form", "send us a fax", "fax us",
        "fax the form"]},
    "hiring-tech": {"weight": 30, "keywords": [
        "hiring a web developer", "hiring a developer", "looking for a web developer", "looking for a developer", "we are hiring developers",
        "hiring a software engineer", "hiring an it manager", "looking for an it manager"]},
}


BOOSTERS = frozenset({"stale-copyright", "placeholder-page"})


def expand(cfg_signals: list, names: list) -> list:
    """Return the cue signals for `names`, skipping any name the user already defined themselves."""
    have = {s.get("name") for s in cfg_signals or []}
    names = list(names or [])
    if "outdated-site" in names:      # these two used to be part of outdated-site; they are boosters now and ride along
        names += [b for b in ("stale-copyright", "placeholder-page") if b not in names]
    return [{"name": n, "keywords": list(CUES[n]["keywords"]), "weight": CUES[n]["weight"]} for n in names if n in CUES and n not in have]
