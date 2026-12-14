"""Drafts. LeadProof never sends. A draft is text that passed the gate and quotes real evidence."""
from __future__ import annotations

import json

import re
import unicodedata

from .compliance import Gate, waived
from .config import segment_settings
from .site_cues import BOOSTERS
from .util import new_id, norm_ws, now_iso

DEFAULT_TEMPLATE = """Hi {first_name},

I found this on {source_url}: "{quote}"

{offer_line}

{sender_name}
{sender_company}
{postal_address}

{opt_out_line}"""

PLACEHOLDER = "[[WRITE YOUR OWN OPENING LINE]]"

NO_QUOTE_TEMPLATE = """Hi {first_name},

{placeholder}

I came across {company} in a public listing ({source_url}), so this is a plain introduction.

{offer_line}

If it is not relevant, no reply is needed.

{sender_name}
{sender_company}
{postal_address}

{opt_out_line}"""

OPENING_MIN, OPENING_MAX = 15, 400


def has_placeholder(text: str) -> bool:
    """True while a draft still holds an unfilled slot. Unicode-normalised, zero-width and spacing tricks removed, so a split or
    look-alike token cannot slip through. Any '[[' or ']]' counts: a real email has no reason to contain either."""
    t = unicodedata.normalize("NFKC", text or "")
    t = re.sub(r"[\u200b-\u200f\u2060\ufeff\s]+", "", t)
    return "[[" in t or "]]" in t


def clean_opening(text: str) -> str:
    """The owner's own opening line, validated. Plain text only: no links (they would be an unverified claim source), no braces
    or brackets, one paragraph, bounded length. Raises ValueError with a plain reason."""
    t = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()
    if len(t) < OPENING_MIN:
        raise ValueError(f"write at least {OPENING_MIN} characters, in your own words")
    if len(t) > OPENING_MAX:
        raise ValueError(f"keep it under {OPENING_MAX} characters")
    if re.search(r"[\[\]{}<>]", t) or re.search(r"(https?:|www\.|\w\.(com|in|org|net|co)\b)", t, re.I):
        raise ValueError("no links or brackets: say it in plain words (the source link is added for you)")
    return t


def set_opening(store, gate: Gate, lead_id: str, text: str) -> dict:
    """Fill the owner's opening line into the lead's unsent placeholder draft and re-run the gate. Called only by the panel route
    after a person's click: no CLI command, skill, AI job or import calls it. Editing changes the text, so any batch approval of
    the old text no longer matches and sending needs a fresh approval."""
    lead = store.get_lead(lead_id)
    if lead is None:
        raise KeyError(lead_id)
    if not waived(lead):
        raise ValueError("this lead is not a 'Use anyway' pick")
    row = None
    for d in store.db.execute("SELECT * FROM drafts WHERE lead_id=? ORDER BY created_at DESC", (lead_id,)):
        if PLACEHOLDER in (d["body"] or ""):
            row = d
            break
    if row is None:
        raise ValueError("no draft is waiting for an opening line")
    opening = clean_opening(text)
    body = row["body"].replace(PLACEHOLDER, opening, 1)
    res = gate.check_draft(lead, row["subject"], body)
    store.db.execute("UPDATE drafts SET body=?, status=?, gate=? WHERE id=?",
                     (body, "ready" if res.passed else "blocked", json.dumps(res.as_dict()), row["id"]))
    store.log(lead_id, "draft", "opening line written by owner; " + ("ready" if res.passed else "blocked: " + ",".join(r["rule"] for r in res.reasons)))
    store.db.commit()
    return {"id": row["id"], "passed": res.passed, "reasons": res.reasons}


def needs_opening(store, lead_id: str) -> bool:
    return any(PLACEHOLDER in (d["body"] or "") for d in store.db.execute("SELECT body FROM drafts WHERE lead_id=?", (lead_id,)))


DEFAULT_SUBJECT = "A question about {company}"


def render(cfg, lead, evidence, offer_override: str | None = None) -> tuple[str, str]:
    """evidence None = a lead the owner picked by hand with no verified quote: a plain, honest introduction that makes no claim about them."""
    offer, d = cfg["offer"], cfg["draft"]
    if evidence is None and not waived(lead):
        raise ValueError("no verified quote and no 'Use anyway' pick: a draft would have nothing to stand on")
    tpl = NO_QUOTE_TEMPLATE if evidence is None else (d.get("template") or DEFAULT_TEMPLATE)
    evidence = evidence or {"source_url": lead["url"] or lead["domain"], "quote": ""}
    first = (lead["name"] or "").split(" ")[0] if lead["name"] else "there"
    vals = {
        "first_name": first, "company": lead["company"] or lead["domain"], "source_url": evidence["source_url"],
        "quote": norm_ws(evidence["quote"]), "offer_line": offer_override or segment_settings(cfg, lead["segment"])["offer_line"] or offer.get("description") or offer.get("name") or "",
        "sender_name": offer.get("sender_name", ""), "sender_company": offer.get("sender_company", ""),
        "postal_address": offer.get("postal_address", ""), "opt_out_line": d.get("opt_out_line", ""), "placeholder": PLACEHOLDER,
    }
    return DEFAULT_SUBJECT.format(**vals), tpl.format(**vals)


def save_draft(store, gate: Gate, lead, subject: str, body: str) -> dict:
    res = gate.check_draft(lead, subject, body)
    did = new_id()
    store.db.execute("INSERT INTO drafts (id,lead_id,subject,body,status,created_at,gate) VALUES (?,?,?,?,?,?,?)",
                     (did, lead["id"], subject, body, "ready" if res.passed else "blocked", now_iso(), json.dumps(res.as_dict())))
    store.log(lead["id"], "draft", "ready" if res.passed else "blocked: " + ",".join(r["rule"] for r in res.reasons))
    store.db.commit()
    return {"id": did, "passed": res.passed, "reasons": res.reasons}


def generate_all(store, cfg, limit: int = 50, use_ai: bool = False, transport=None) -> dict:
    """use_ai: the model writes the personalised paragraph; everything else, and the gate, stay rule-based."""
    from . import ai
    if use_ai:
        ai.preflight(cfg)
    gate = Gate(store, cfg)
    stats = {"ready": 0, "blocked": 0, "skipped": 0, "ai_used": 0, "ai_failed": 0}
    calls = 0
    max_calls = int(cfg["budget"].get("max_ai_calls_per_run", 50))
    have = {r[0] for r in store.db.execute("SELECT DISTINCT lead_id FROM drafts")}
    for lead in [*store.all_leads("gated"), *store.all_leads("approved")]:
        if lead["id"] in have:
            stats["skipped"] += 1
            continue
        if stats["ready"] + stats["blocked"] >= limit:
            break
        ev = [e for e in store.evidence_for(lead["id"]) if e["verified"] and e["signal"] not in BOOSTERS]   # never quote a footer year
        if not ev and not waived(lead):
            stats["skipped"] += 1
            continue
        override = None
        if ev and use_ai and calls < max_calls:
            seg = segment_settings(cfg, lead["segment"])
            base = seg["offer_line"] or cfg["offer"].get("description") or cfg["offer"].get("name") or ""
            calls += 1
            try:
                override = ai.paragraph(cfg, lead, ev[0], base, seg["tone"], cfg["draft"].get("language", "en"), transport)
                stats["ai_used"] += 1
            except ai.AIConfigError:
                raise
            except ai.AIError as e:
                stats["ai_failed"] += 1
                stats["last_ai_error"] = str(e)
        subj, body = render(cfg, lead, ev[0] if ev else None, override)
        r = save_draft(store, gate, lead, subj, body)
        stats["ready" if r["passed"] else "blocked"] += 1
    return stats
