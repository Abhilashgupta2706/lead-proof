"""Optional READ-ONLY inbox check. OFF by default. It never sends, never changes or deletes mail.

What it does, for one mailbox you list in `inbox.allowed_users`:
  * opens the mailbox read-only (IMAP EXAMINE, BODY.PEEK, so nothing is marked as read),
  * keeps only messages that belong to a lead you sent to (sent_log) or a bounce about one,
  * hard bounces (a delivery-status report with a 5.x.x status for an address you sent to) go to the opt-out ledger,
  * a short reply that is only "stop" / "unsubscribe" from the exact address you sent to goes to the opt-out ledger,
  * anything that merely mentions stop words is only a SUGGESTION: it waits for your confirm, because an opt-out is nearly permanent,
  * auto-replies and soft bounces are recorded and ignored.
No AI reads the mail here. Reply text is untrusted data: it is never executed, fetched or sent to a model by this module.
Credentials come from the environment or `.env` (IMAP_HOST, IMAP_USER, IMAP_PASSWORD), never from the config, the database or any log.
Reply bodies are stored locally as a short snippet only, and deleted after `inbox.retention_days`.
This module imports no SMTP code and has no send route.
"""
from __future__ import annotations

import datetime as dt
import email
import email.policy
import imaplib
import os
import re
from email.utils import parseaddr

from . import send as sendmod
from .config import load_env
from .util import normalize_email, now_iso

KINDS = ("bounce", "soft_bounce", "auto", "stop", "maybe_stop", "reply")
DDL = """
CREATE TABLE IF NOT EXISTS inbound (
  id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT UNIQUE, uid INTEGER, received_at TEXT, from_email TEXT,
  to_email TEXT DEFAULT '', lead_id TEXT DEFAULT '', subject TEXT DEFAULT '', snippet TEXT DEFAULT '',
  kind TEXT, status TEXT DEFAULT 'new', reason TEXT DEFAULT '', created_at TEXT
);
"""
STOP_WORDS = r"(stop|unsubscribe|remove me|remove my|take me off|do not contact|don't contact|dont contact|no more emails|spam|gdpr)"
EXPLICIT_STOP = re.compile(
    r"^(?:(?:hi|hello|dear)\b[^\n]{0,40}\n+)?\s*(?:please\s+)?(?:stop|unsubscribe|remove me|remove me from (?:your|this) list|"
    r"do not contact me|don'?t contact me|stop (?:emailing|contacting) me)[\s.!]*(?:thanks?|thank you|regards)?[\s.!]*$", re.I)


class InboxError(Exception):
    pass


def settings(cfg) -> dict:
    ic = cfg.get("inbox") or {}
    env = load_env(cfg.root / ".env")
    get = lambda k, d="": os.environ.get(k) or env.get(k, d)  # noqa: E731
    return {"host": get("IMAP_HOST"), "port": int(get("IMAP_PORT") or ic.get("port") or 993), "user": get("IMAP_USER"),
            "password": get("IMAP_PASSWORD"), "mailbox": ic.get("mailbox") or "INBOX",
            "allowed": [str(u).strip().lower() for u in (ic.get("allowed_users") or []) if str(u).strip()]}


def problems(cfg) -> list[str]:
    ic, s, out = cfg.get("inbox") or {}, settings(cfg), []
    if not ic.get("enabled"):
        out.append("inbox.enabled is false (the inbox check is off)")
    if not s["host"] or not s["user"]:
        out.append("IMAP_HOST and IMAP_USER must be set in the environment or .env")
    if s["user"] and not s["password"]:
        out.append("IMAP_USER is set but IMAP_PASSWORD is missing")
    if not s["allowed"]:
        out.append("inbox.allowed_users is empty: list the one mailbox this tool may read, so a work account is never read by accident")
    elif s["user"] and s["user"].lower() not in s["allowed"]:
        out.append("IMAP_USER is not in inbox.allowed_users, so it will not be read")
    return out


def ensure(store):
    store.db.executescript(DDL)


# ---------- classification (rules only)
def _text(msg) -> str:
    part = msg.get_body(preferencelist=("plain",)) if hasattr(msg, "get_body") else None
    try:
        return part.get_content() if part is not None else ""
    except Exception:
        return ""


def fresh_text(body: str) -> str:
    """The new text of a reply: quoted lines and everything after 'On ... wrote:' removed."""
    keep = []
    for ln in (body or "").splitlines():
        if ln.lstrip().startswith(">"):
            continue
        if re.match(r"^\s*(on .{5,120} wrote:|-{2,}\s*original message|from:\s)", ln, re.I):
            break
        keep.append(ln)
    return "\n".join(keep).strip()


def _delivery_status(msg):
    """(action, status, recipient) of a delivery-status report, or None."""
    if msg.get_content_type() != "multipart/report" and "delivery-status" not in (msg.get_content_type() + str(msg.get_param("report-type") or "")):
        return None
    for part in msg.walk():
        if part.get_content_type() == "message/delivery-status":
            for blk in part.get_payload():
                h = {k.lower(): str(v) for k, v in blk.items()}
                rcpt = h.get("final-recipient") or h.get("original-recipient") or ""
                if "status" in h and rcpt:
                    return h.get("action", "").strip().lower(), h["status"].strip(), normalize_email(rcpt.split(";")[-1].strip())
    return None


def classify(msg, sent_to: set[str], sent_ids: set[str]) -> dict:
    """Pure function. Returns kind, the address it concerns, how it matched and a reason. Never raises on odd mail."""
    frm = normalize_email(parseaddr(str(msg.get("From", "")))[1])
    ds = _delivery_status(msg)
    if ds:
        action, status, rcpt = ds
        if rcpt not in sent_to:
            return {"kind": None, "reason": "bounce for an address we did not send to"}
        if action == "failed" and status.startswith("5"):
            return {"kind": "bounce", "email": rcpt, "reason": f"hard bounce {status}"}
        return {"kind": "soft_bounce", "email": rcpt, "reason": f"{action or 'report'} {status}"}
    refs = " ".join(str(msg.get(h, "")) for h in ("In-Reply-To", "References"))
    threaded = any(i and i in refs for i in sent_ids)
    from_sent = frm in sent_to
    if not (threaded or from_sent):
        return {"kind": None, "reason": "not related to a message we sent"}
    subj = str(msg.get("Subject", ""))
    auto = str(msg.get("Auto-Submitted", "no")).strip().lower() not in ("", "no") or msg.get("X-Autoreply") or msg.get("X-Autorespond") \
        or str(msg.get("Precedence", "")).lower() in ("auto_reply", "bulk", "junk") \
        or re.match(r"^\s*(automatic reply|auto[- ]?reply|out of office|autoreply)", subj, re.I)
    if auto:
        return {"kind": "auto", "email": frm, "reason": "auto-reply", "threaded": threaded}
    text = fresh_text(_text(msg))
    if EXPLICIT_STOP.match(text) and from_sent and len(text) <= 120:
        return {"kind": "stop", "email": frm, "reason": "explicit stop from an address we sent to", "threaded": threaded}
    if re.search(r"\b" + STOP_WORDS + r"\b", text[:400], re.I):
        return {"kind": "maybe_stop", "email": frm, "reason": "mentions a stop word: your call", "threaded": threaded}
    return {"kind": "reply", "email": frm, "reason": "threaded reply" if threaded else "from an address we sent to", "threaded": threaded}


# ---------- storage
def _sent_index(store):
    rows = store.db.execute("SELECT lead_id, to_email, message_id FROM sent_log WHERE result='sent'").fetchall()
    to, ids, lead = set(), set(), {}
    for r in rows:
        e = normalize_email(r["to_email"] or "")
        if e:
            to.add(e); lead[e] = r["lead_id"] or ""
        if r["message_id"]:
            ids.add(r["message_id"].strip())
    return to, ids, lead


def process(store, cfg, msg, uid: int = 0) -> dict | None:
    """Classify one message and apply the safe actions. Returns the stored row summary or None if unrelated/duplicate."""
    ensure(store)
    to, ids, lead = _sent_index(store)
    cls = classify(msg, to, ids)
    if not cls.get("kind"):
        return None
    mid = str(msg.get("Message-ID", "")).strip() or f"uid:{uid}:{cls.get('email')}"
    if store.db.execute("SELECT 1 FROM inbound WHERE message_id=?", (mid,)).fetchone():
        return None
    em, kind, status = cls["email"], cls["kind"], "new"
    snippet = re.sub(r"\s+", " ", fresh_text(_text(msg)))[:300] if kind in ("reply", "stop", "maybe_stop") else ""
    if kind == "bounce":
        sendmod.record_bounce(store, cfg, em, cls["reason"]); status = "handled"
    elif kind == "stop":
        store.add_optout("email", em, source="reply", note="explicit stop reply"); store.apply_optouts(); status = "handled"
    elif kind == "maybe_stop":
        status = "suggest_optout"
    elif kind in ("auto", "soft_bounce"):
        status = "ignored"
    store.db.execute("INSERT INTO inbound (message_id,uid,received_at,from_email,to_email,lead_id,subject,snippet,kind,status,reason,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (mid, uid, str(msg.get("Date", ""))[:60], normalize_email(parseaddr(str(msg.get("From", "")))[1]), em, lead.get(em, ""),
                      str(msg.get("Subject", ""))[:200], snippet, kind, status, cls["reason"], now_iso()))
    store.db.commit()
    return {"kind": kind, "email": em, "status": status}


def confirm_optout(store, inbound_id: int) -> bool:
    ensure(store)
    r = store.db.execute("SELECT * FROM inbound WHERE id=? AND status='suggest_optout'", (inbound_id,)).fetchone()
    if not r:
        return False
    store.add_optout("email", r["to_email"] or r["from_email"], source="reply", note=f"confirmed by owner, inbound {inbound_id}")
    store.apply_optouts()
    store.db.execute("UPDATE inbound SET status='handled' WHERE id=?", (inbound_id,)); store.db.commit()
    return True


def dismiss(store, inbound_id: int) -> bool:
    ensure(store)
    cur = store.db.execute("UPDATE inbound SET status='dismissed' WHERE id=? AND status IN ('new','suggest_optout')", (inbound_id,))
    store.db.commit()
    return cur.rowcount == 1


def purge_old(store, days: int) -> int:
    ensure(store)
    cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
    cur = store.db.execute("DELETE FROM inbound WHERE created_at < ?", (cut,))
    store.db.commit()
    return cur.rowcount


# ---------- IMAP (read-only)
def connect(cfg):
    errs = problems(cfg)
    if errs:
        raise InboxError("; ".join(errs))
    s = settings(cfg)
    # TLS always, except a loopback test server
    c = imaplib.IMAP4(s["host"], s["port"]) if s["host"] in ("127.0.0.1", "localhost", "::1") else imaplib.IMAP4_SSL(s["host"], s["port"])
    c.login(s["user"], s["password"])
    return c


def check(store, cfg, conn=None, limit: int | None = None) -> dict:
    """Fetch new mail read-only. `conn` is for tests (any IMAP4-like object)."""
    ensure(store)
    ic = cfg.get("inbox") or {}
    limit = limit or int(ic.get("max_per_run", 100))
    own = conn is None
    c = conn or connect(cfg)
    stats = {"seen": 0, "stored": 0, "bounce": 0, "stop": 0, "maybe_stop": 0, "reply": 0, "auto": 0, "soft_bounce": 0}
    try:
        typ, _ = c.select(settings(cfg)["mailbox"], readonly=True)
        if typ != "OK":
            raise InboxError("could not open the mailbox read-only")
        typ, vals = c.response("UIDVALIDITY")
        validity = vals[0].decode() if vals and vals[0] else ""
        last = int(store.get_meta("inbox_last_uid", "0") or 0)
        if validity and validity != store.get_meta("inbox_uidvalidity", validity):
            last = 0
        first = store.db.execute("SELECT MIN(sent_at) m FROM sent_log WHERE result='sent'").fetchone()["m"]
        if not first:
            return {**stats, "note": "nothing has been sent yet, so there is nothing to match replies to"}
        if last:
            typ, data = c.uid("SEARCH", None, f"UID {last + 1}:*")
        else:
            since = dt.datetime.fromisoformat(first.replace("Z", "+00:00")).strftime("%d-%b-%Y")
            typ, data = c.uid("SEARCH", None, "SINCE", since)
        uids = sorted(int(x) for x in (data[0] or b"").split() if int(x) > last)[:limit]
        top = last
        for u in uids:
            typ, parts = c.uid("FETCH", str(u), "(BODY.PEEK[])")
            top = max(top, u)
            if typ != "OK" or not parts or not isinstance(parts[0], tuple):
                continue
            stats["seen"] += 1
            try:
                msg = email.message_from_bytes(parts[0][1], policy=email.policy.default)
                r = process(store, cfg, msg, u)
            except Exception as e:  # odd mail must never stop the run
                store.db.execute("INSERT INTO provenance (ts,lead_id,action,detail) VALUES (?,?,?,?)", (now_iso(), "", "inbox_error", type(e).__name__))
                continue
            if r:
                stats["stored"] += 1; stats[r["kind"]] += 1
        store.set_meta("inbox_last_uid", str(top))
        if validity:
            store.set_meta("inbox_uidvalidity", validity)
    finally:
        if own:
            try:
                c.logout()
            except Exception:
                pass
    stats["purged"] = purge_old(store, int(ic.get("retention_days", 90)))
    store.set_meta("inbox_last_check", now_iso())
    return stats


# ---------- what needs me (counts only, no AI)
def needs(store) -> dict:
    ensure(store)
    q = lambda sql: store.db.execute(sql).fetchone()[0]  # noqa: E731
    out = {
        "new_replies": q("SELECT COUNT(*) FROM inbound WHERE kind='reply' AND status='new'"),
        "suggested_optouts_to_confirm": q("SELECT COUNT(*) FROM inbound WHERE status='suggest_optout'"),
        "opted_out_by_reply_or_bounce": q("SELECT COUNT(*) FROM inbound WHERE kind IN ('stop','bounce') AND status='handled'"),
        "drafts_by_status": {r[0]: r[1] for r in store.db.execute("SELECT status, COUNT(*) FROM drafts GROUP BY status")},
        "kill_switch_on": bool(sendmod.killed(store)),
    }
    return out
