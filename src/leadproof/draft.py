"""Drafts. LeadProof never sends. A draft is text that passed the gate and quotes real evidence."""
from __future__ import annotations

import json

import re
import unicodedata

from .compliance import Gate, waived
from .config import segment_settings
from .site_cues import BOOSTERS
from .db import LISTING_HOSTS
from .util import domain_of, new_id, norm_ws, now_iso

DEFAULT_TEMPLATE = """Hi {first_name},

I found this on {source_url}: "{quote}"

{offer_line}

{sender_block}

{opt_out_line}"""

NO_QUOTE_AI_TEMPLATE = """Hi {first_name},

{paragraph}

I found {company} on {source_name} ({source_url}).

If it is not relevant, no reply is needed.

{sender_block}

{opt_out_line}"""

PAGE_DROPPED = "A version based on their website was dropped because its wording could not be backed up. This one only says what you offer and where the address came from."
AI_FAILED = "The AI did not write this one, so it uses your fixed template. Read it, and write your own opening line."
PLACEHOLDER = "[[WRITE YOUR OWN OPENING LINE]]"

NO_QUOTE_TEMPLATE = """Hi {first_name},

{placeholder}

I found {company} on {source_name} ({source_url}).

{offer_line}

If it is not relevant, no reply is needed.

{sender_block}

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


def sender_block(offer) -> str:
    """Name, trading name, your own signature lines (offer.signature_lines, e.g. a portfolio link) and postal address, one per line, each once."""
    lines, seen = [], set()
    extra = [str(x) for x in (offer.get("signature_lines") or [])]
    for v in (offer.get("sender_name", ""), offer.get("sender_company", ""), *extra, offer.get("postal_address", "")):
        v = (v or "").strip()
        if v and norm_ws(v).casefold() not in seen:
            seen.add(norm_ws(v).casefold())
            lines.append(v)
    return "\n".join(lines)


def source_name(lead) -> str:
    if not (lead["source"] or "").startswith("osm"):
        return "a public listing"
    if domain_of(lead["url"]) in LISTING_HOSTS:
        return "OpenStreetMap, a public map"
    return "OpenStreetMap, a public map that lists your website"      # the link that follows is the business's own site


def render(cfg, lead, evidence, offer_override: str | None = None, paragraph: str | None = None) -> tuple[str, str]:
    """evidence None = a lead the owner picked by hand with no verified quote: a plain, honest introduction that makes no claim about them."""
    offer, d = cfg["offer"], cfg["draft"]
    if evidence is None and not waived(lead):
        raise ValueError("no verified quote and no 'Use anyway' pick: a draft would have nothing to stand on")
    tpl = (NO_QUOTE_AI_TEMPLATE if paragraph else NO_QUOTE_TEMPLATE) if evidence is None else (d.get("template") or DEFAULT_TEMPLATE)
    evidence = evidence or {"source_url": lead["url"] or lead["domain"], "quote": ""}
    first = (lead["name"] or "").split(" ")[0] if lead["name"] else "there"
    vals = {
        "first_name": first, "company": lead["company"] or lead["domain"], "source_url": evidence["source_url"],
        "quote": norm_ws(evidence["quote"]), "offer_line": offer_override or segment_settings(cfg, lead["segment"])["offer_line"] or offer.get("description") or offer.get("name") or "",
        "sender_name": offer.get("sender_name", ""), "sender_company": offer.get("sender_company", ""),
        "postal_address": offer.get("postal_address", ""), "sender_block": sender_block(offer), "source_name": source_name(lead), "opt_out_line": d.get("opt_out_line", ""), "placeholder": PLACEHOLDER, "paragraph": paragraph or "",
    }
    return DEFAULT_SUBJECT.format(**vals), tpl.format(**vals)


def save_draft(store, gate: Gate, lead, subject: str, body: str, ai: bool = False, note: str = "") -> dict:
    res = gate.check_draft(lead, subject, body)
    did = new_id()
    store.db.execute("INSERT INTO drafts (id,lead_id,subject,body,status,created_at,gate,ai,reviewed_hash,note) VALUES (?,?,?,?,?,?,?,?,'',?)",
                     (did, lead["id"], subject, body, "ready" if res.passed else "blocked", now_iso(), json.dumps(res.as_dict()), 1 if ai else 0, note[:300]))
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
        if lead["id"] in have or not (lead["email"] or "").strip():
            stats["skipped"] += 1
            continue
        base = gate.evaluate(lead)             # before any model call: no email, a dead domain or any other block means no tokens spent
        if not base.passed or base.channel != "email":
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
        r = save_draft(store, gate, lead, subj, body, ai=override is not None)
        stats["ready" if r["passed"] else "blocked"] += 1
    return stats


class NoEmail(ValueError):
    """A lead with no email address: no email draft is ever written for it."""


OPEN_STATUSES = ("ready", "blocked")


def current_draft(store, lead_id: str):
    return store.db.execute("SELECT * FROM drafts WHERE lead_id=? AND status IN ('ready','blocked') ORDER BY created_at DESC, rowid DESC LIMIT 1", (lead_id,)).fetchone()


def page_text(store, cfg, lead_id: str) -> str:
    """The saved text of the lead's own website, if the find run read it (kept only for map listings without a verified quote)."""
    from . import evidence as ev_
    for r in store.db.execute("SELECT detail FROM provenance WHERE lead_id=? AND action='prospect' ORDER BY id DESC", (lead_id,)):
        try:
            h = json.loads(r["detail"]).get("snapshot", "")
        except ValueError:
            continue
        if h:
            return ev_.load_snapshot(cfg.snapshot_dir, h) or ""
    return ""


def write_with_ai(store, cfg, lead_id: str, force: bool = False, transport=None) -> dict:
    """The panel's step after Approve (or its 'Write with AI' button): the model writes the subject and one paragraph, the engine wraps
    them in the fixed template (greeting, source line, sender block, address, opt-out line) and the gate checks the result. The draft is
    marked AI-written and unreadable-by-send until a person has read it. Any AI problem falls back to the plain template and says why.
    Never sends. Without force an existing unsent draft is left alone."""
    from . import ai
    lead = store.get_lead(lead_id)
    if lead is None:
        raise KeyError(lead_id)
    if lead["status"] in ("rejected", "suppressed", "contacted"):
        raise ValueError(f"this lead is {lead['status']}")
    if not (lead["email"] or "").strip():
        raise NoEmail("this lead has no email address, so there is nothing to draft: call or message it instead")
    gate = Gate(store, cfg)
    base = gate.evaluate(lead)
    if not base.passed:
        raise ValueError("the gate blocks this lead: " + ", ".join(r["rule"] for r in base.reasons))
    ev = [e for e in store.evidence_for(lead_id) if e["verified"] and e["signal"] not in BOOSTERS]
    if not ev and not waived(lead):
        raise ValueError("no verified quote and no 'Use anyway' pick")
    cur = current_draft(store, lead_id)
    if cur is not None and not force:
        return {"ai": bool(cur["ai"]), "draft": cur["id"], "kept": True, "error": ""}
    seg = segment_settings(cfg, lead["segment"])
    offer_line = seg["offer_line"] or cfg["offer"].get("description") or cfg["offer"].get("name") or ""
    cfg = ai.draft_cfg(cfg)                 # ai.draft_provider / ai.draft_model, so judging can stay on a free provider
    subject = para = None
    err = fact = ""
    page = "" if ev else page_text(store, cfg, lead_id)        # a lead with a saved page of its own site: the model may use what that page says
    try:
        ai.preflight(cfg)
        lang = cfg["draft"].get("language", "en")
        try:
            subject, para, fact = ai.compose(cfg, lead, ev[0] if ev else None, offer_line, seg["tone"], lang, transport, page=page, want_fact=True)
        except ai.AIError as e:
            if not page:
                raise
            store.log(lead_id, "draft_page_rejected", str(e)[:200])     # the exact reason stays in the log; the card gets a plain sentence
            err = PAGE_DROPPED     # one retry without the page: plain, makes no claim about the site
            subject, para, fact = ai.compose(cfg, lead, None, offer_line, seg["tone"], lang, transport, want_fact=True)
    except ai.AIError as e:
        err = str(e)
    if cur is not None:
        if para is None:
            return {"ai": bool(cur["ai"]), "draft": cur["id"], "kept": True, "error": err}      # keep what is there; nothing replaced
        store.db.execute("UPDATE drafts SET status='superseded' WHERE lead_id=? AND status IN ('ready','blocked')", (lead_id,))
    if para is None:
        subj, body = render(cfg, lead, ev[0] if ev else None)
        r = save_draft(store, gate, lead, subj, body, ai=False, note=AI_FAILED if err else "")
        return {"ai": False, "draft": r["id"], "kept": False, "error": err}
    subj, body = render(cfg, lead, ev[0] if ev else None, offer_override=None if not ev else para, paragraph=None if ev else para)
    note = f"Based on this line from their site: \u201c{fact}\u201d" if fact else (err or "")
    r = save_draft(store, gate, lead, subject, body, ai=True, note=note)
    return {"ai": True, "draft": r["id"], "kept": False, "error": "", "passed": r["passed"]}


def edit_draft(store, cfg, draft_id: str, subject: str, body: str) -> dict:
    """A person's edit of a draft's subject and body, from the panel. Re-runs the gate and the send-time checks on the new text. The
    person has just read it, so the text is marked reviewed (bound to exactly this subject and body)."""
    from .send import hard_check
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
    if d is None:
        raise KeyError(draft_id)
    if d["status"] not in OPEN_STATUSES:
        raise ValueError(f"this draft is {d['status']} and can no longer be edited")
    lead = store.get_lead(d["lead_id"])
    subject = re.sub(r"\s+", " ", subject or "").strip()
    body = (body or "").replace("\r\n", "\n").strip()
    if not subject or len(subject) > 150:
        raise ValueError("the subject needs 1 to 150 characters")
    if not body or len(body) > 6000:
        raise ValueError("the body needs 1 to 6000 characters")
    body = _reframed(cfg, body) or body       # the closing lines always come from the current config, so an old address cannot be saved back
    res = Gate(store, cfg).check_draft(lead, subject, body)
    why = hard_check(cfg, subject, body)
    ok = res.passed and not why
    store.db.execute("UPDATE drafts SET subject=?, body=?, status=?, gate=? WHERE id=?",
                     (subject, body, "ready" if ok else "blocked", json.dumps(res.as_dict()), d["id"]))
    store.db.commit()
    store.mark_reviewed(d["id"], "panel edit")
    return {"id": d["id"], "passed": ok, "reasons": res.reasons + [{"rule": "send_check", "detail": w} for w in why]}


def _reframed(cfg, body: str) -> str | None:
    """body with its last two paragraphs (sender block, opt-out line) rebuilt from the current config, or None when the ending does not have
    the shape the template makes. Everything above those two paragraphs, the owner's own text included, is left alone."""
    offer = cfg["offer"]
    who = norm_ws(offer.get("sender_name", "")).casefold()
    paras = (body or "").replace("\r\n", "\n").rstrip().split("\n\n")
    if len(paras) < 3 or not who or who not in norm_ws(paras[-2]).casefold() or len(paras[-2].splitlines()) > 5 or len(paras[-1].splitlines()) > 3:
        return None
    paras[-2] = sender_block(offer)
    paras[-1] = cfg["draft"].get("opt_out_line", "").strip()
    return "\n\n".join(paras)


def reframe_draft(store, cfg, draft_id: str) -> dict:
    """Bring a draft's closing frame (name, trading name, postal address, opt-out line) up to date with the current config after you changed
    the address or opt-out line. Your own text is untouched. The text changes, so an AI-written draft must be read again."""
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
    if d is None:
        raise KeyError(draft_id)
    if d["status"] not in OPEN_STATUSES:
        raise ValueError(f"this draft is {d['status']}")
    body = _reframed(cfg, d["body"])
    if body is None:
        raise ValueError("the end of this draft was edited, so I cannot tell which lines are the sender block; fix it by hand or use Write again with AI")
    return edit_draft_text(store, cfg, d, body)


def edit_draft_text(store, cfg, d, body: str) -> dict:
    """Save new body text for a draft (same subject), re-run the gate, and leave it unread."""
    from .send import hard_check
    lead = store.get_lead(d["lead_id"])
    res = Gate(store, cfg).check_draft(lead, d["subject"], body)
    why = hard_check(cfg, d["subject"], body)
    ok = res.passed and not why
    store.db.execute("UPDATE drafts SET body=?, status=?, gate=? WHERE id=?", (body, "ready" if ok else "blocked", json.dumps(res.as_dict()), d["id"]))
    store.log(d["lead_id"], "draft", "closing frame refreshed from the current config")
    store.db.commit()
    return {"id": d["id"], "passed": ok, "reasons": res.reasons + [{"rule": "send_check", "detail": w} for w in why]}
