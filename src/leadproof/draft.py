"""Drafts. LeadProof never sends. A draft is text that passed the gate and quotes real evidence."""
from __future__ import annotations

import json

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

NO_QUOTE_TEMPLATE = """Hi {first_name},

I came across {company} in a public listing ({source_url}). I have not read anything of yours that shows you need help, so this is a plain introduction.

{offer_line}

If it is not relevant, no reply is needed.

{sender_name}
{sender_company}
{postal_address}

{opt_out_line}"""

DEFAULT_SUBJECT = "A question about {company}"


def render(cfg, lead, evidence, offer_override: str | None = None) -> tuple[str, str]:
    """evidence None = a lead the owner picked by hand with no verified quote: a plain, honest introduction that makes no claim about them."""
    offer, d = cfg["offer"], cfg["draft"]
    tpl = NO_QUOTE_TEMPLATE if evidence is None else (d.get("template") or DEFAULT_TEMPLATE)
    evidence = evidence or {"source_url": lead["url"] or lead["domain"], "quote": ""}
    first = (lead["name"] or "").split(" ")[0] if lead["name"] else "there"
    vals = {
        "first_name": first, "company": lead["company"] or lead["domain"], "source_url": evidence["source_url"],
        "quote": norm_ws(evidence["quote"]), "offer_line": offer_override or segment_settings(cfg, lead["segment"])["offer_line"] or offer.get("description") or offer.get("name") or "",
        "sender_name": offer.get("sender_name", ""), "sender_company": offer.get("sender_company", ""),
        "postal_address": offer.get("postal_address", ""), "opt_out_line": d.get("opt_out_line", ""),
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
    for lead in store.all_leads("gated"):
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
