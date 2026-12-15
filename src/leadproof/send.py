"""Optional sending over your own SMTP account. OFF by default. Nothing here runs unless you enable it and approve a batch.

What always applies before a message leaves:
  * sending.enabled is true and the kill switch is off,
  * the batch was approved with its hash, and no draft changed since,
  * inside the send window if you configured one (none by default), under the daily cap (with a warm-up ramp),
  * the compliance gate is run again for each draft, the opt-out ledger (which holds your stop list) is checked again,
  * the body contains your opt-out line and postal address, whatever the rule packs say,
  * random spacing between messages; every attempt is logged to SQLite.
SMTP credentials are read from the environment or `.env` only. They are never written to the config, the database or any log.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from .compliance import Gate
from .config import load_env
from .db import draft_reviewed
from .util import normalize_email, now_iso, norm_ws

PRESETS = {
    "gmail": {"host": "smtp.gmail.com", "port": 587, "security": "starttls"},
    "outlook": {"host": "smtp-mail.outlook.com", "port": 587, "security": "starttls"},
    "custom": {"host": "", "port": 587, "security": "starttls"},
}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class SendError(RuntimeError):
    pass


class Ticket:
    """Proof that a person clicked Send in the panel. Only panel.py creates one (tests enforce that), it is bound to one batch and
    one approved hash, expires after two minutes and works once. The CLI, skills and agents have no way to obtain one."""

    def __init__(self, batch_id: int, approved_hash: str, ttl: float = 120.0):
        self.batch_id, self.approved_hash, self.expires, self.used = batch_id, approved_hash, time.time() + ttl, False

    def consume(self, batch_id: int, approved_hash: str) -> None:
        if self.used or time.time() > self.expires or (batch_id, approved_hash) != (self.batch_id, self.approved_hash):
            raise SendError("confirmation expired, used or for another batch. Click Send in the panel again.")
        self.used = True


def _issue_ticket(batch_id: int, approved_hash: str, ttl: float = 120.0) -> Ticket:
    """Called only from panel.py after the CSRF check and the typed confirmation."""
    return Ticket(batch_id, approved_hash, ttl)


# ---------- settings and secrets
def smtp_settings(cfg) -> dict:
    sc = cfg.get("sending") or {}
    base = dict(PRESETS.get(sc.get("preset", "gmail"), PRESETS["custom"]))
    env = {**load_env(cfg.root / ".env")}
    import os
    get = lambda k, d="": os.environ.get(k) or env.get(k, d)  # noqa: E731
    host = get("SMTP_HOST") or base["host"]
    port = int(get("SMTP_PORT") or base["port"])
    sec = (get("SMTP_SECURITY") or base["security"]).lower()
    user, pw = get("SMTP_USER"), get("SMTP_PASSWORD")
    return {"host": host, "port": port, "security": sec, "user": user, "password": pw, "from": get("SMTP_FROM") or user}


def problems(cfg) -> list[str]:
    s, out = smtp_settings(cfg), []
    if not (cfg.get("sending") or {}).get("enabled"):
        out.append("sending.enabled is false (sending is off)")
    if not s["host"]:
        out.append("SMTP_HOST is not set (preset 'custom' needs it)")
    if s["security"] not in ("starttls", "ssl", "none"):
        out.append("SMTP_SECURITY must be starttls, ssl or none")
    if s["security"] == "none" and s["host"] not in ("localhost", "127.0.0.1", "::1"):
        out.append("SMTP_SECURITY none is allowed only for localhost (credentials would travel unencrypted)")
    if s["user"] and not s["password"]:
        out.append("SMTP_USER is set but SMTP_PASSWORD is missing")
    if not s["from"]:
        out.append("SMTP_USER (or SMTP_FROM) is not set")
    o = cfg["offer"]
    for k in ("sender_name", "postal_address"):
        if not o.get(k):
            out.append(f"offer.{k} is empty (every email must carry it)")
    if not norm_ws(cfg["draft"].get("opt_out_line", "")):
        out.append("draft.opt_out_line is empty (every email must carry it)")
    return out


def _scrub(msg: str, s: dict) -> str:
    for secret in (s.get("password"), s.get("user")):
        if secret:
            msg = msg.replace(secret, "***")
    return msg[:200]


def connect(cfg, factory=None):
    """Open and authenticate an SMTP connection. `factory` lets tests use a local server."""
    s = smtp_settings(cfg)
    ctx = ssl.create_default_context()
    try:
        if factory:
            c = factory(s["host"], s["port"])
        elif s["security"] == "ssl":
            c = smtplib.SMTP_SSL(s["host"], s["port"], timeout=30, context=ctx)
        else:
            c = smtplib.SMTP(s["host"], s["port"], timeout=30)
        c.ehlo()
        if s["security"] == "starttls" and not factory:
            c.starttls(context=ctx)
            c.ehlo()
        if s["user"]:
            c.login(s["user"], s["password"])
    except smtplib.SMTPAuthenticationError:
        raise SendError("SMTP login refused. For Gmail and Outlook use an APP PASSWORD (needs 2-step verification), not your account password.") from None
    except (smtplib.SMTPException, OSError) as e:
        raise SendError(f"could not connect to the mail server: {_scrub(str(e), s)}") from None
    return c


# ---------- kill switch, caps, window
def killed(store) -> str:
    return store.get_meta("send_killed", "") or ""


def kill(store, reason: str):
    store.set_meta("send_killed", f"{now_iso()} {reason}")


def resume(store):
    store.set_meta("send_killed", "")
    store.set_meta("send_failures", "0")


def _tz(cfg):
    from zoneinfo import ZoneInfo
    sc = cfg["sending"]
    return ZoneInfo(sc.get("timezone") or (sc.get("window") or {}).get("timezone") or "UTC")


def in_window(cfg, now: dt.datetime | None = None) -> tuple[bool, str]:
    w = cfg["sending"].get("window")
    if not w:                                   # no window configured: any time is fine (the owner knows their own hours)
        return True, ""
    now = (now or dt.datetime.now(_tz(cfg))).astimezone(_tz(cfg))
    hm = lambda t: dt.time(*map(int, t.split(":")))  # noqa: E731
    days = [d.lower()[:3] for d in w.get("days", DAYS)]
    ok = DAYS[now.weekday()] in days and hm(w.get("start", "09:00")) <= now.time().replace(second=0, microsecond=0) < hm(w.get("end", "17:00"))
    return ok, "" if ok else f"outside the send window ({w.get('start')}-{w.get('end')} {w.get('timezone', 'UTC')} on {', '.join(days)})"


def window_label(cfg) -> str:
    return in_window(cfg)[1] or ("open now" if cfg["sending"].get("window") else "any time")


def sent_today(store, cfg, now=None) -> int:
    tz = _tz(cfg)
    today = (now or dt.datetime.now(tz)).astimezone(tz).date()
    n = 0
    for r in store.db.execute("SELECT sent_at FROM sent_log WHERE result='sent'"):
        t = dt.datetime.strptime(r["sent_at"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=dt.timezone.utc).astimezone(tz)
        n += int(t.date() == today)
    return n


def effective_cap(store, cfg, now=None) -> int:
    """daily_cap, but ramped up from warmup_start by warmup_step per day since the first send: new sending accounts need it."""
    sc = cfg["sending"]
    first = store.db.execute("SELECT MIN(sent_at) FROM sent_log WHERE result='sent'").fetchone()[0]
    if not first:
        return min(sc["daily_cap"], sc["warmup_start"])
    tz = _tz(cfg)
    d0 = dt.datetime.strptime(first, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=dt.timezone.utc).astimezone(tz).date()
    days = ((now or dt.datetime.now(tz)).astimezone(tz).date() - d0).days
    return min(sc["daily_cap"], sc["warmup_start"] + sc["warmup_step"] * max(days, 0))


# ---------- batches
def _entry(store, d):
    lead = store.get_lead(d["lead_id"])
    return lead, {"draft_id": d["id"], "lead_id": d["lead_id"], "to": normalize_email(lead["email"]), "subject": d["subject"], "body": d["body"]}


def batch_hash(entries: list[dict]) -> str:
    return hashlib.sha256(json.dumps(sorted(entries, key=lambda e: e["draft_id"]), sort_keys=True).encode()).hexdigest()[:16]


def hard_check(cfg, d_subject: str, body: str) -> list[str]:
    """Checks that apply to every outgoing email regardless of rule pack."""
    out = []
    nb = norm_ws(body).casefold()
    if norm_ws(cfg["draft"].get("opt_out_line", "")).casefold() not in nb:
        out.append("opt-out line missing")
    if norm_ws(cfg["offer"].get("postal_address", "")).casefold() not in nb:
        out.append("postal address missing")
    if not (d_subject or "").strip():
        out.append("subject empty")
    from .draft import has_placeholder
    if has_placeholder(body) or has_placeholder(d_subject):
        out.append("unfilled [[ ]] slot")
    return out


def plan(store, cfg, limit: int = 100, only_approved: bool = False, only_drafts=None) -> dict:
    from . import dnscheck
    gate = Gate(store, cfg)
    entries, skipped, seen = [], [], set()
    dns_cache: dict = {}
    # fetchall: an open cursor pins a read snapshot, and a write after another connection committed then fails at once with "database is locked"
    for d in store.db.execute("SELECT * FROM drafts WHERE status='ready' ORDER BY created_at DESC").fetchall():
        lead, e = _entry(store, d)
        if lead is None or lead["id"] in seen:
            continue
        if only_drafts is not None and d["id"] not in only_drafts:
            continue
        if only_approved and lead["status"] != "approved":
            skipped.append((d["id"][:8], "lead not approved by a person"))
            continue
        if lead["status"] in ("contacted", "rejected", "suppressed") or not e["to"]:
            skipped.append((d["id"][:8], "lead not sendable"))
            continue
        dnscheck.refresh_lead(store, cfg, lead["id"], dns_cache)        # a domain can die or recover since approval: look again now
        lead = store.get_lead(lead["id"])
        why = hard_check(cfg, d["subject"], d["body"])
        if not draft_reviewed(d):
            why.append("AI-written text not yet read by a person")
        res = gate.check_draft(lead, d["subject"], d["body"])
        if why or not res.passed:
            skipped.append((d["id"][:8], ", ".join(why + [r["rule"] for r in res.reasons])))
            continue
        seen.add(lead["id"])
        entries.append(e)
        if len(entries) >= limit:
            break
    if not entries:
        return {"batch": None, "count": 0, "skipped": skipped}
    h = batch_hash(entries)
    cur = store.db.execute("INSERT INTO send_batches (hash, draft_ids, created_at) VALUES (?,?,?)", (h, json.dumps([e["draft_id"] for e in entries]), now_iso()))
    store.db.commit()
    return {"batch": cur.lastrowid, "hash": h, "count": len(entries), "skipped": skipped, "entries": entries}


def overview(store, cfg, now=None) -> dict:
    """What the Send tab shows, read-only (no network, no batch made): drafts that need the owner's read, drafts ready to send,
    drafts that cannot be sent and why, and the log of what was sent, refused or failed."""
    gate = Gate(store, cfg)
    review, ready, blocked, seen = [], [], [], set()
    for d in store.db.execute("SELECT * FROM drafts WHERE status IN ('ready','blocked') ORDER BY created_at DESC").fetchall():   # fetchall: see plan()
        lead, e = _entry(store, d)
        if lead is None or lead["id"] in seen or lead["status"] in ("contacted", "rejected", "suppressed"):
            continue
        seen.add(lead["id"])
        row = {"draft_id": d["id"], "lead_id": lead["id"], "company": lead["company"] or lead["domain"] or "", "to": e["to"], "subject": d["subject"],
               "body": d["body"], "ai": bool(d["ai"]), "note": d["note"] or "", "approved": lead["status"] == "approved"}
        if not e["to"]:
            continue
        why = hard_check(cfg, d["subject"], d["body"])
        res = gate.check_draft(lead, d["subject"], d["body"])
        if lead["mail_dns"] in ("nxdomain", "no_mail"):
            why.append("the email domain cannot receive mail")
        why += [r["rule"] + ": " + r["detail"] for r in res.reasons]
        if not draft_reviewed(d):
            review.append({**row, "reasons": why})
        elif why:
            blocked.append({**row, "reasons": why})
        else:
            ready.append(row)
    auto_batches = set()
    for r in store.db.execute("SELECT detail FROM provenance WHERE action='auto_send_batch'"):
        try:
            auto_batches.add(int(json.loads(r["detail"]).get("batch", 0)))
        except (ValueError, TypeError):
            pass
    from .db import optout_key
    bounced = {r[0] for r in store.db.execute("SELECT key_hash FROM optouts WHERE source='bounce'")}
    sent = []
    for r in store.db.execute("SELECT l.*, d.subject AS subject, b.company AS company FROM sent_log l LEFT JOIN drafts d ON d.id=l.draft_id "
                              "LEFT JOIN leads b ON b.id=l.lead_id ORDER BY l.id DESC LIMIT 200"):
        sent.append({"at": r["sent_at"], "to": r["to_email"], "subject": r["subject"] or "", "company": r["company"] or "", "result": r["result"], "detail": r["detail"] or "",
                     "batch": r["batch_id"], "mode": "auto" if r["batch_id"] in auto_batches else "manual",
                     "bounced": optout_key("email", r["to_email"]) in bounced})
    return {"review": review, "ready": ready, "blocked": blocked, "sent": sent}


def current_entries(store, batch) -> list[dict]:
    out = []
    for did in json.loads(batch["draft_ids"]):
        d = store.db.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone()
        if d is None:
            continue
        _lead, e = _entry(store, d)
        out.append(e)
    return out


def approve(store, batch_id: int, given_hash: str) -> None:
    b = store.db.execute("SELECT * FROM send_batches WHERE id=?", (batch_id,)).fetchone()
    if b is None:
        raise SendError("no such batch")
    now_h = batch_hash(current_entries(store, b))
    if given_hash != now_h:
        raise SendError(f"hash does not match the batch as it is now ({now_h}). Run `send show {batch_id}`, read it, and approve that hash.")
    store.db.execute("UPDATE send_batches SET approved_hash=?, approved_at=?, state='approved' WHERE id=?", (now_h, now_iso(), batch_id))
    store.db.commit()


# ---------- automatic mode (off unless sending.mode is auto AND a person armed it in the panel)
ARM_KEY = "auto_armed"


def arm_state(store, now: dt.datetime | None = None) -> dict | None:
    """The live arming, or None. An arming is a time-boxed permission created only by a person in the panel."""
    raw = store.get_meta(ARM_KEY, "")
    if not raw:
        return None
    try:
        a = json.loads(raw)
        until = dt.datetime.strptime(a["until"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=dt.timezone.utc)
    except (ValueError, KeyError):
        return None
    return a if (now or dt.datetime.now(dt.timezone.utc)) < until else None


def _issue_arm(store, cfg, days: int, now: dt.datetime | None = None) -> dict:
    """Called only from panel.py after the CSRF check and a typed phrase. Nothing else can arm automatic sending."""
    sc = cfg["sending"]
    if sc.get("mode") != "auto":
        raise SendError("sending.mode is 'manual'. Set sending.mode: auto in your config first.")
    days = int(days)
    if not 1 <= days <= int(sc.get("auto_max_days", 7)):
        raise SendError(f"arm for 1 to {sc.get('auto_max_days', 7)} days")
    until = ((now or dt.datetime.now(dt.timezone.utc)) + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    a = {"until": until, "armed_at": now_iso(), "days": days}
    store.set_meta(ARM_KEY, json.dumps(a))
    store.log("", "auto_armed", json.dumps(a))
    return a


def disarm(store) -> None:
    """Safe from anywhere: it only removes permission."""
    store.set_meta(ARM_KEY, "")
    store.log("", "auto_disarmed", "")


def auto_run(store, cfg, factory=None, sleep=time.sleep, now=None, rng=random) -> dict:
    """One automatic pass, for a scheduler. Sends only when ALL hold: sending.mode is auto, sending.enabled, a person armed it in the
    panel and the arming has not expired, the kill switch is off, and the window and daily cap allow it. It sends only to leads a person
    approved, re-runs the gate and the opt-out ledger for every message, and stops at sending.auto_max_per_run."""
    sc = cfg["sending"]
    if sc.get("mode") != "auto":
        raise SendError("sending.mode is 'manual': automatic sending is off.")
    if not sc.get("enabled"):
        raise SendError("sending is off (sending.enabled: false)")
    a = arm_state(store, now)
    if a is None:
        raise SendError("automatic sending is not armed (or the arming expired). A person arms it in the panel, Send tab.")
    if killed(store):
        raise SendError(f"kill switch is on: {killed(store)}")
    ok, why = in_window(cfg, now)
    if not ok:
        raise SendError(why)
    left = effective_cap(store, cfg, now) - sent_today(store, cfg, now)
    limit = min(int(sc.get("auto_max_per_run", 10)), left)
    if limit <= 0:
        return {"sent": 0, "skipped": 0, "failed": 0, "stopped": "daily cap reached", "auto": True}
    p = plan(store, cfg, limit=limit, only_approved=True)
    if not p["batch"]:
        return {"sent": 0, "skipped": len(p["skipped"]), "failed": 0, "stopped": "nothing approved and ready", "auto": True}
    approve(store, p["batch"], p["hash"])
    store.log("", "auto_send_batch", json.dumps({"batch": p["batch"], "count": p["count"], "armed_until": a["until"]}))
    st = run(store, cfg, p["batch"], factory=factory, sleep=sleep, now=now, rng=rng, ticket=Ticket(p["batch"], p["hash"]))
    st["auto"] = True
    return st


# ---------- bounces
def record_bounce(store, cfg, email: str, detail: str = "") -> dict:
    email = normalize_email(email)
    store.add_optout("email", email, source="bounce", note=detail[:100])
    store.apply_optouts()
    store.db.execute("INSERT INTO sent_log (sent_at, to_email, result, detail) VALUES (?,?,?,?)", (now_iso(), email, "bounce", detail[:200]))
    store.db.commit()
    return check_bounce_rate(store)


def check_bounce_rate(store) -> dict:
    rows = store.db.execute("SELECT result FROM sent_log WHERE result IN ('sent','bounce') ORDER BY id DESC LIMIT 20").fetchall()
    b = sum(1 for r in rows if r["result"] == "bounce")
    tripped = b >= 2 and b / max(len(rows), 1) >= 0.10
    if tripped and not killed(store):
        kill(store, f"bounce rate {b}/{len(rows)} in the last 20 messages")
    return {"bounces": b, "of": len(rows), "kill_switch": bool(killed(store))}


# ---------- build and send
def build_message(cfg, to: str, subject: str, body: str) -> EmailMessage:
    s, o = smtp_settings(cfg), cfg["offer"]
    m = EmailMessage()
    m["From"] = formataddr((o.get("sender_name", ""), s["from"]))
    m["To"] = to
    m["Subject"] = subject
    m["Date"] = dt.datetime.now(dt.timezone.utc)
    m["Message-ID"] = make_msgid(domain=s["from"].split("@")[-1] or None)
    if o.get("reply_to"):
        m["Reply-To"] = o["reply_to"]
        m["List-Unsubscribe"] = f"<mailto:{o['reply_to']}?subject=stop>"
    m.set_content(body)
    return m          # EmailMessage refuses newlines in headers, so a draft cannot inject headers


def run(store, cfg, batch_id: int, dry_run: bool = False, factory=None, sleep=time.sleep, now=None, rng=random, ticket: Ticket | None = None) -> dict:
    stats = {"sent": 0, "skipped": 0, "failed": 0, "stopped": ""}
    dns_run_cache: dict = {}
    sc = cfg["sending"]
    if not sc.get("enabled"):
        raise SendError("sending is off (sending.enabled: false)")
    if killed(store):
        raise SendError(f"kill switch is on: {killed(store)}. Fix the cause, then `send resume`.")
    prob = [p for p in problems(cfg) if not p.startswith("sending.enabled")]
    if prob:
        raise SendError("; ".join(prob))
    ok, why = in_window(cfg, now)
    if not ok:
        raise SendError(why)
    b = store.db.execute("SELECT * FROM send_batches WHERE id=?", (batch_id,)).fetchone()
    if b is None:
        raise SendError("no such batch")
    entries = current_entries(store, b)
    if not b["approved_hash"]:
        raise SendError("batch is not approved. `send show` then `send approve --hash ...`")
    if batch_hash(entries) != b["approved_hash"]:
        raise SendError("a draft changed after approval. Show the batch again and re-approve it.")
    if not dry_run:
        if ticket is None:
            raise SendError("sending can only be started by a person clicking Send in the panel, or by automatic mode a person armed there. There is no other route.")
        ticket.consume(batch_id, b["approved_hash"])
    gate = Gate(store, cfg)
    cap = effective_cap(store, cfg, now) - sent_today(store, cfg, now)
    stats["cap_left_today"] = max(cap, 0)
    conn = None
    if not dry_run and cap > 0:
        conn = connect(cfg, factory)
    try:
        for i, e in enumerate(entries):
            lead = store.get_lead(e["lead_id"])
            d = store.db.execute("SELECT * FROM drafts WHERE id=?", (e["draft_id"],)).fetchone()
            if d["status"] == "sent" or lead["status"] == "contacted":
                stats["skipped"] += 1
                continue
            if killed(store):
                stats["stopped"] = "kill switch"
                break
            if not in_window(cfg, now)[0] and not dry_run and now is None:
                stats["stopped"] = "send window closed"
                break
            if stats["sent"] >= cap:
                stats["stopped"] = "daily cap reached"
                break
            # re-check everything right before the message leaves, the domain included
            from . import dnscheck
            dnscheck.refresh_lead(store, cfg, lead["id"], dns_run_cache)
            lead = store.get_lead(lead["id"])
            why = hard_check(cfg, d["subject"], d["body"])
            if not draft_reviewed(d):
                why.append("AI-written text not yet read by a person")
            res = gate.check_draft(lead, d["subject"], d["body"])
            if store.is_opted_out(e["to"], lead["domain"]) or why or not res.passed:
                stats["skipped"] += 1
                store.db.execute("INSERT INTO sent_log (batch_id,draft_id,lead_id,to_email,sent_at,result,detail) VALUES (?,?,?,?,?,?,?)",
                                 (batch_id, d["id"], lead["id"], e["to"], now_iso(), "refused", ", ".join(why + [r["rule"] for r in res.reasons]) or "opted out"))
                store.db.commit()
                continue
            if dry_run:
                stats["sent"] += 1
                continue
            msg = build_message(cfg, e["to"], d["subject"], d["body"])
            try:
                conn.send_message(msg)
            except smtplib.SMTPRecipientsRefused as ex:
                stats["failed"] += 1
                record_bounce(store, cfg, e["to"], "recipient refused at send time")
                continue
            except (smtplib.SMTPException, OSError) as ex:
                stats["failed"] += 1
                n = int(store.get_meta("send_failures", "0") or 0) + 1
                store.set_meta("send_failures", n)
                store.db.execute("INSERT INTO sent_log (batch_id,draft_id,lead_id,to_email,sent_at,result,detail) VALUES (?,?,?,?,?,?,?)",
                                 (batch_id, d["id"], lead["id"], e["to"], now_iso(), "failed", _scrub(str(ex), smtp_settings(cfg))))
                store.db.commit()
                if n >= int(sc.get("max_failures", 3)):
                    kill(store, f"{n} consecutive send failures")
                    stats["stopped"] = "kill switch (repeated failures)"
                    break
                continue
            store.set_meta("send_failures", 0)
            store.db.execute("INSERT INTO sent_log (batch_id,draft_id,lead_id,to_email,sent_at,message_id,result) VALUES (?,?,?,?,?,?,?)",
                             (batch_id, d["id"], lead["id"], e["to"], now_iso(), msg["Message-ID"], "sent"))
            store.db.execute("UPDATE drafts SET status='sent' WHERE id=?", (d["id"],))
            store.mark_contacted(e["to"], "send", commit=False)
            store.db.commit()
            store.set_status(lead["id"], "contacted", f"email sent in batch {batch_id}")
            stats["sent"] += 1
            if i < len(entries) - 1 and stats["sent"] < cap:
                sleep(rng.uniform(float(sc["min_gap_seconds"]), float(sc["max_gap_seconds"])))
    finally:
        if conn is not None:
            try:
                conn.quit()
            except Exception:
                pass
    left = [x for x in current_entries(store, b) if store.db.execute("SELECT status FROM drafts WHERE id=?", (x["draft_id"],)).fetchone()["status"] != "sent"]
    store.db.execute("UPDATE send_batches SET state=? WHERE id=?", ("sent" if not left else "partial", batch_id))
    store.db.commit()
    stats["dry_run"] = dry_run
    return stats
