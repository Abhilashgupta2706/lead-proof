"""Optional Telegram bot. Carries counts and short lead ids only. Never names, emails, quotes or URLs.

Why: Telegram messages pass through a third party, so personal data must not travel in them.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

from .compliance import Gate
from .report import build as build_report
from .util import short_id

API = "https://api.telegram.org/bot{token}/{method}"


class UnsafeMessage(ValueError):
    pass


def assert_safe(store, text: str) -> str:
    """Refuse any outgoing text that contains something that looks like personal data."""
    if "@" in text or re.search(r"https?://|www\.|\.(com|org|net|io|in|co)\b", text, re.I):
        raise UnsafeMessage("message contains an address-like string")
    low = text.casefold()
    for r in store.db.execute("SELECT name, company, email, domain FROM leads"):
        for v in (r["name"], r["company"], r["email"], r["domain"]):
            if v and len(v) >= 3 and v.casefold() in low:
                raise UnsafeMessage("message contains lead data")
    for r in store.db.execute("SELECT quote FROM evidence"):
        words = r["quote"].casefold().split()
        for i in range(max(1, len(words) - 3)):  # any 4-word run copied from a quote
            if len(words) >= 4 and " ".join(words[i:i + 4]) in " ".join(low.split()):
                raise UnsafeMessage("message contains a quote")
    return text


def _http(method: str, token: str, payload: dict, timeout: float = 35.0) -> dict:
    req = urllib.request.Request(API.format(token=token, method=method), data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class Bot:
    def __init__(self, store, cfg, token: str | None = None, transport=None):
        self.store, self.cfg = store, cfg
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = str(cfg["telegram"].get("chat_id") or "")
        self.call = transport or (lambda m, p, timeout=35.0: _http(m, self.token, p, timeout))
        if not (self.token and self.chat_id):
            raise ValueError("Telegram needs TELEGRAM_BOT_TOKEN in .env and telegram.chat_id in the config.")

    def send(self, text: str, buttons=None):
        assert_safe(self.store, text)
        p = {"chat_id": self.chat_id, "text": text}
        if buttons:
            p["reply_markup"] = {"inline_keyboard": buttons}
        return self.call("sendMessage", p)

    def run_summary(self, stats: dict):
        g = stats.get("gate", {})
        text = (f"LeadProof run finished. pages {stats.get('pages', 0)}, new leads {stats.get('new_leads', 0)}, "
                f"evidence {stats.get('evidence_added', 0)}, passed gate {g.get('passed', 0)}, blocked {g.get('blocked', 0)}, "
                f"errors {stats.get('errors', 0)}.")
        return self.send(text)

    def lead_card(self, lead):
        n = len(self.store.evidence_for(lead["id"]))
        sid = short_id(lead["id"])
        text = f"Lead {sid}: score {int(lead['score'])}, {n} evidence, status {lead['status']}. Open the panel to read it."
        return self.send(text, [[{"text": "Approve", "callback_data": f"a:{sid}"}, {"text": "Reject", "callback_data": f"r:{sid}"}]])

    def send_pending_cards(self, limit: int = 10) -> int:
        sent = 0
        for lead in self.store.all_leads("gated")[:limit]:
            if self.store.get_meta(f"tg_card_{lead['id']}"):
                continue
            self.lead_card(lead)
            self.store.set_meta(f"tg_card_{lead['id']}", "1")
            sent += 1
        return sent

    # ---- inbound
    def handle_update(self, upd: dict) -> str | None:
        cq = upd.get("callback_query")
        msg = upd.get("message")
        chat = str(((cq or {}).get("message") or {}).get("chat", {}).get("id") or (msg or {}).get("chat", {}).get("id") or "")
        if chat != self.chat_id:
            return None  # ignore everyone but the configured chat
        if cq:
            data = cq.get("data", "")
            m = re.fullmatch(r"([ar]):([0-9a-f]{8})", data)
            reply = "Unknown action."
            if m:
                reply = self.decide(m.group(1), m.group(2))
            try:
                self.call("answerCallbackQuery", {"callback_query_id": cq["id"], "text": reply[:180]})
            except Exception:
                pass
            return reply
        if msg and (msg.get("text") or "").strip().lower().split("@")[0] in ("/status", "/start"):
            r = build_report(self.store)
            self.send(f"Leads {r['leads_total']}, with evidence {r['with_verified_evidence']}, passed gate {r['passed_gate']}, "
                      f"approved {r['approved']}, opt-outs {r['optouts']}, stale {'yes' if r['stale'] else 'no'}.")
            return "status"
        return None

    def decide(self, act: str, sid: str) -> str:
        lead = self.store.get_lead(sid)
        if lead is None:
            return f"Lead {sid} not found."
        if act == "r":
            self.store.set_status(lead["id"], "rejected", "via telegram")
            return f"Lead {sid} rejected."
        self.store.db.execute("UPDATE leads SET reviewed=1 WHERE id=?", (lead["id"],))
        self.store.db.commit()
        res = Gate(self.store, self.cfg).evaluate(self.store.get_lead(lead["id"]))
        if res.passed:
            self.store.set_status(lead["id"], "approved", "via telegram")
            return f"Lead {sid} approved."
        return f"Lead {sid} reviewed but the gate still blocks it: " + ", ".join(r["rule"] for r in res.reasons)

    def poll_once(self, timeout: int = 25) -> int:
        offset = int(self.store.get_meta("tg_offset", "0"))
        res = self.call("getUpdates", {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]}, timeout + 10)
        n = 0
        for u in res.get("result", []):
            self.handle_update(u)
            offset = max(offset, u["update_id"] + 1)
            n += 1
        self.store.set_meta("tg_offset", offset)
        return n
