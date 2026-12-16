"""What the Replies screen shows. Read-only: it reads the local database and sends and fetches nothing.

Replies come from the read-only inbox check (inbox.py). "Waiting" is a derived list, not a lead status: people you emailed at least
`inbox.followup_after_days` ago (default 7) who have not replied, bounced or opted out, and who have had fewer than `inbox.max_followups`
(default 2) follow-ups. A follow-up note is plain template text for you to read. The engine does not send follow-ups: it skips every lead
that is already contacted, on purpose, and v2.0.0 keeps that rule."""
from __future__ import annotations

import datetime as dt

from . import inbox
from .db import optout_key
from .draft import sender_block
from .util import normalize_email


def _days_since(iso: str) -> int | None:
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return max(0, (dt.datetime.now(dt.timezone.utc) - t).days)


def followup_text(cfg, lead, first_sent_at: str) -> str:
    when = (first_sent_at or "")[:10]
    who = (lead["name"] or "").split(" ")[0] if lead["name"] else ""
    offer = cfg["offer"]
    return (f"Subject: Re: my note of {when}\n\nHello{' ' + who if who else ''},\n\n"
            f"A short follow-up to the note I sent on {when}. If it is not relevant, no need to reply and I will not write again.\n\n"
            f"{sender_block(offer)}\n\n{cfg['draft'].get('opt_out_line', '')}\n")


def overview(store, cfg) -> dict:
    inbox.ensure(store)
    ic = cfg.get("inbox") or {}
    after, cap = int(ic.get("followup_after_days", 7)), int(ic.get("max_followups", 2))
    rows = store.db.execute("SELECT i.*, l.company AS company FROM inbound i LEFT JOIN leads l ON l.id=i.lead_id "
                            "WHERE i.kind IN ('reply','stop','maybe_stop','bounce') ORDER BY i.id DESC LIMIT 100").fetchall()
    items = [{"id": r["id"], "kind": r["kind"], "status": r["status"], "from": r["from_email"], "company": r["company"] or "", "subject": r["subject"],
              "snippet": r["snippet"], "at": r["received_at"], "reason": r["reason"]} for r in rows]
    answered = {normalize_email(r[0]) for r in store.db.execute("SELECT from_email FROM inbound WHERE kind IN ('reply','stop','maybe_stop')")}
    answered |= {normalize_email(r[0]) for r in store.db.execute("SELECT to_email FROM inbound WHERE kind='bounce'")}
    waiting = []
    for r in store.db.execute("SELECT to_email, lead_id, MIN(sent_at) a, MAX(sent_at) b, COUNT(*) n FROM sent_log WHERE result='sent' "
                              "GROUP BY to_email ORDER BY b").fetchall():
        em = normalize_email(r["to_email"] or "")
        d = _days_since(r["b"])
        if not em or em in answered or d is None or d < after or r["n"] - 1 >= cap:
            continue
        if store.db.execute("SELECT 1 FROM optouts WHERE key_hash IN (?,?)", (optout_key("email", em), optout_key("domain", em))).fetchone():
            continue
        lead = store.get_lead(r["lead_id"]) if r["lead_id"] else None
        if lead is None:
            continue
        waiting.append({"lead_id": lead["id"], "company": lead["company"] or lead["domain"] or "", "to": em, "days": d, "sent": r["n"],
                        "note": followup_text(cfg, lead, r["a"])})
    return {"enabled": bool((cfg.get("inbox") or {}).get("enabled")), "problems": inbox.problems(cfg), "last_check": store.get_meta("inbox_last_check", ""),
            "counts": inbox.needs(store), "items": items, "waiting": waiting[:50], "followup_after_days": after, "max_followups": cap}
