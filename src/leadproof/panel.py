"""Local panel. Standard library only. Bound to 127.0.0.1 by default.

Defences: random session token, Host header check (DNS rebinding), Origin check on POST,
no CORS, text rendered with textContent only. `--lan` refuses to start without a PIN.
"""
from __future__ import annotations

import hmac
import http.server
import json
import re
import secrets
import socketserver
import sys
import time
from http import cookies
from importlib import resources
from urllib.parse import parse_qs, urlparse

import threading

from . import dnscheck
from . import draft as draftmod
from . import report
from . import send as sendmod
from .compliance import Gate, effective_rules
from .db import Store, draft_reviewed, optout_key


class PanelState:
    def __init__(self, cfg, pin: str | None = None, lan: bool = False):
        self._cfg, self.lan, self.pin = cfg, lan, pin
        self._stamp = self._stamps()
        self.token = secrets.token_urlsafe(24)
        self.sessions: dict = {}          # session id -> CSRF token for that session
        self.confirms: dict = {}          # one-time confirm token -> (session id, batch id, approved hash, expires)
        self.send_job: dict = {"running": False, "result": None}
        self.fails: list = []

    def _stamps(self):
        from .config import CONFIG_NAME
        root = getattr(self._cfg, "root", None)
        out = []
        for n in ((CONFIG_NAME,) if root else ()):
            try:
                out.append((root / n).stat().st_mtime_ns)
            except OSError:
                out.append(None)
        return tuple(out)

    @property
    def cfg(self):
        """The config as it is on disk now. `lp.py` rewrites the config each time it runs, so a panel started earlier would otherwise keep
        checking drafts against an old postal address or opt-out line. A broken file keeps the config already in memory."""
        stamp = self._stamps()
        if stamp != self._stamp:
            try:
                from . import config as cfgmod
                self._cfg = cfgmod.load(self._cfg.root)
            except Exception:
                pass
            self._stamp = stamp
        return self._cfg

    @cfg.setter
    def cfg(self, value):
        self._cfg = value
        self._stamp = self._stamps()

    def rate_limited(self) -> bool:
        now = time.time()
        self.fails = [t for t in self.fails if now - t < 60]
        return len(self.fails) >= 5


def _draft_view(st, lead_id, cfg):
    """The draft as it stands now. The reasons come from checking the current text against the current config, not from the stored result."""
    lead = st.get_lead(lead_id)
    d = draftmod.current_draft(st, lead_id)
    if d is None or not (lead["email"] or "").strip() or lead["mail_dns"] in ("nxdomain", "no_mail"):
        return None                                   # no email address: no email draft is shown or sent
    res = Gate(st, cfg).check_draft(lead, d["subject"], d["body"])
    why = [f'{r["rule"]}: {r["detail"]}' for r in res.reasons] + ["send check: " + w for w in sendmod.hard_check(cfg, d["subject"], d["body"])]
    return {"id": d["id"], "subject": d["subject"], "body": d["body"], "status": d["status"], "ai": bool(d["ai"]), "reviewed": draft_reviewed(d),
            "note": d["note"] if "note" in d.keys() else "", "reasons": why}


def make_handler(state: PanelState):
    html = resources.files("leadproof").joinpath("panel/index.html").read_bytes()
    login = (b"<!doctype html><meta name=viewport content='width=device-width'><title>LeadProof</title>"
             b"<form method=post action=/login style='font:16px system-ui;max-width:320px;margin:20vh auto'>"
             b"<p>LeadProof PIN</p><input name=pin type=password autofocus style='width:100%;padding:8px'>"
             b"<button style='margin-top:8px;padding:8px 14px'>Open</button></form>")

    class H(http.server.BaseHTTPRequestHandler):
        server_version = "LeadProof"

        def log_message(self, *a):
            pass

        def _store(self):
            return Store(state.cfg.db_path)  # per request: sqlite connections are thread-bound

        def _send(self, code, body, ctype="application/json", extra=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self):
            if state.lan:
                return True
            host = (self.headers.get("Host") or "").lower()
            port = self.server.server_address[1]
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _authed(self):
            c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
            s = c.get("lp_session")
            return bool(s and s.value in state.sessions)

        def _origin_ok(self):
            o = self.headers.get("Origin")
            if not o:
                return True
            return urlparse(o).netloc == (self.headers.get("Host") or "")

        def _start_session(self, location="/"):
            sid = secrets.token_urlsafe(24)
            state.sessions[sid] = secrets.token_urlsafe(24)
            self._send(302, b"", "text/plain", {"Location": location, "Set-Cookie": f"lp_session={sid}; HttpOnly; SameSite=Strict; Path=/"})

        def _sid(self):
            c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
            s = c.get("lp_session")
            return s.value if s and s.value in state.sessions else ""

        def _send_ok(self, post: bool):
            """Sending is a local, human action: loopback only unless sending.allow_lan, and every POST needs this session's CSRF token."""
            if state.lan and not (state.cfg.get("sending") or {}).get("allow_lan"):
                self._send(403, {"error": "sending is only available on the local panel, not --lan (sending.allow_lan: true overrides)"})
                return False
            if post and not hmac.compare_digest(self.headers.get("X-LP-CSRF", ""), state.sessions.get(self._sid(), "x")):
                self._send(403, {"error": "missing or wrong CSRF token. Reload the panel."})
                return False
            return True

        def do_GET(self):
            if not self._host_ok():
                return self._send(400, {"error": "bad host"})
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/" and not state.lan and q.get("token", [""])[0] and hmac.compare_digest(q["token"][0], state.token):
                return self._start_session()
            if not self._authed():
                if state.lan and u.path == "/":
                    return self._send(200, login, "text/html; charset=utf-8")
                return self._send(401, {"error": "open the URL printed by `leadproof ui`"})
            st = self._store()
            try:
                if u.path == "/":
                    return self._send(200, html, "text/html; charset=utf-8")
                if u.path == "/api/leads":
                    gate = {r["lead_id"]: r for r in st.db.execute("SELECT * FROM gate_results")}
                    out = []
                    for l in st.all_leads():
                        g = gate.get(l["id"])
                        out.append({**{k: l[k] for k in ("id", "email", "domain", "company", "name", "country", "segment", "status", "score", "phone", "notes", "url", "source", "manual_use", "mail_dns", "site_dns", "fetch_status")},
                                    "prospect": not any(e["verified"] for e in st.evidence_for(l["id"])),
                                    "draft": _draft_view(st, l["id"], state.cfg),
                                    "score_detail": json.loads(l["score_detail"] or "[]"),
                                    "gate": {"passed": bool(g["passed"]), "channel": g["channel"], "reasons": json.loads(g["reasons"])} if g else None,
                                    "evidence": [{"quote": e["quote"], "source_url": e["source_url"], "verified": e["verified"]} for e in st.evidence_for(l["id"])]})
                    return self._send(200, out)
                if u.path == "/api/send":
                    if not self._send_ok(False):
                        return
                    cfg = state.cfg
                    rows = st.db.execute("SELECT id, hash, state, approved_hash, draft_ids, created_at FROM send_batches ORDER BY id DESC LIMIT 10").fetchall()
                    return self._send(200, {
                        "mode": cfg["sending"].get("mode", "manual"), "armed": sendmod.arm_state(st),
                        "enabled": bool(cfg["sending"]["enabled"]), "kill_switch": sendmod.killed(st) or None,
                        "problems": sendmod.problems(cfg), "sent_today": sendmod.sent_today(st, cfg), "cap_today": sendmod.effective_cap(st, cfg),
                        "window": sendmod.window_label(cfg), "job": state.send_job,
                        "csrf": state.sessions[self._sid()],
                        "batches": [{"id": r["id"], "state": r["state"], "count": len(json.loads(r["draft_ids"])), "approved": bool(r["approved_hash"]),
                                     "created_at": r["created_at"]} for r in rows]})
                if u.path == "/api/send/overview":
                    if not self._send_ok(False):
                        return
                    return self._send(200, sendmod.overview(st, state.cfg))
                m = re.fullmatch(r"/api/send/batch/(\d+)", u.path)
                if m:
                    if not self._send_ok(False):
                        return
                    b = st.db.execute("SELECT * FROM send_batches WHERE id=?", (int(m.group(1)),)).fetchone()
                    if b is None:
                        return self._send(404, {"error": "no such batch"})
                    ents = sendmod.current_entries(st, b)
                    return self._send(200, {"id": b["id"], "hash": sendmod.batch_hash(ents), "state": b["state"], "approved": bool(b["approved_hash"]),
                                            "changed_since_approval": bool(b["approved_hash"]) and sendmod.batch_hash(ents) != b["approved_hash"],
                                            "messages": [{"to": e["to"], "subject": e["subject"], "body": e["body"]} for e in ents]})
                if u.path == "/api/report":
                    return self._send(200, {**report.build(st), "engine": __import__("leadproof").build_info()})
                if u.path == "/api/optouts":
                    return self._send(200, {"count": len(st.optouts())})
                if u.path == "/api/about":
                    a = state.cfg.get("about") or {}
                    ok = lambda x: isinstance(x, str) and x.startswith("https://")
                    return self._send(200, {"show": a.get("show", True) is not False, "author": str(a.get("author") or ""),
                                            "links": [{"label": str(x.get("label", ""))[:40], "url": x["url"]} for x in (a.get("links") or []) if isinstance(x, dict) and ok(x.get("url"))],
                                            "credits": [str(c)[:300] for c in (a.get("credits") or [])],
                                            "bio": str(a.get("bio") or "")[:400],
                                            "projects": [{"name": str(x.get("name", ""))[:60], "url": x["url"], "text": str(x.get("text", ""))[:300]}
                                                         for x in (a.get("projects") or []) if isinstance(x, dict) and ok(x.get("url"))][:12],
                                            "skill": ({"name": str(sk.get("name", ""))[:60], "url": sk["url"], "text": str(sk.get("text", ""))[:500],
                                                       "install": [str(i)[:200] for i in (sk.get("install") or [])][:6]}
                                                      if isinstance(sk := a.get("skill"), dict) and ok(sk.get("url")) else None),
                                            "engine": __import__("leadproof").build_info()})
                if u.path == "/api/rules":
                    return self._send(200, effective_rules(state.cfg["compliance"]["packs"], state.cfg["compliance"]))
                return self._send(404, {"error": "not found"})
            finally:
                st.close()

        def _post_send(self, st, body):
            if not self._send_ok(True):
                return
            cfg, act, sid = state.cfg, self.path[len("/api/send/"):], self._sid()
            try:
                if act == "plan":
                    ids = body.get("drafts")
                    r = sendmod.plan(st, cfg, only_drafts=set(map(str, ids)) if isinstance(ids, list) else None)
                    return self._send(200, {k: v for k, v in r.items() if k != "entries"})
                if act == "arm":
                    days = int(body.get("days", 0))
                    if str(body.get("phrase", "")).strip() != f"ARM {days} DAYS":
                        return self._send(409, {"error": f"type exactly: ARM {days} DAYS"})
                    return self._send(200, {"ok": True, "armed": sendmod._issue_arm(st, cfg, days)})
                if act == "disarm":
                    sendmod.disarm(st)
                    return self._send(200, {"ok": True})
                if act in ("stop", "resume"):
                    sendmod.kill(st, "stopped in the panel") if act == "stop" else sendmod.resume(st)
                    return self._send(200, {"ok": True})
                bid = int(body.get("batch", 0))
                b = st.db.execute("SELECT * FROM send_batches WHERE id=?", (bid,)).fetchone()
                if b is None:
                    return self._send(404, {"error": "no such batch"})
                ents = sendmod.current_entries(st, b)
                now_h = sendmod.batch_hash(ents)
                if act == "approve":
                    sendmod.approve(st, bid, str(body.get("hash", "")))
                    return self._send(200, {"ok": True, "hash": now_h})
                if act == "dryrun":
                    return self._send(200, sendmod.run(st, cfg, bid, dry_run=True))
                if act == "confirm":
                    if not b["approved_hash"] or b["approved_hash"] != now_h:
                        return self._send(409, {"error": "approve the batch first (it is not approved, or a draft changed after approval)"})
                    tok = secrets.token_urlsafe(24)
                    state.confirms[tok] = (sid, bid, b["approved_hash"], time.time() + 120)
                    return self._send(200, {"token": tok, "count": len(ents), "phrase": f"SEND {len(ents)}"})
                if act == "run":
                    tok = str(body.get("token", ""))
                    held = state.confirms.pop(tok, None)            # single use
                    if held is None or held[0] != sid or held[1] != bid or time.time() > held[3]:
                        return self._send(409, {"error": "confirmation expired or invalid. Click Send again."})
                    if str(body.get("phrase", "")).strip() != f"SEND {len(ents)}":
                        return self._send(409, {"error": f"type exactly: SEND {len(ents)}"})
                    if state.send_job["running"]:
                        return self._send(409, {"error": "a send is already running"})
                    ticket = sendmod._issue_ticket(bid, held[2])

                    def work():
                        s2 = Store(cfg.db_path)
                        try:
                            state.send_job["result"] = sendmod.run(s2, cfg, bid, ticket=ticket)
                        except sendmod.SendError as e:
                            state.send_job["result"] = {"error": str(e)}
                        finally:
                            state.send_job["running"] = False
                            s2.close()
                    state.send_job.update(running=True, result=None, batch=bid)
                    threading.Thread(target=work, daemon=True).start()
                    return self._send(200, {"started": True})
                return self._send(404, {"error": "not found"})
            except sendmod.SendError as e:
                return self._send(409, {"error": str(e)})

        def _ai_draft(self, st, lead_id, force, raise_errors=False):
            """AI step after Approve: never blocks or undoes the approval; any problem is reported and the plain template is used."""
            try:
                return draftmod.write_with_ai(st, state.cfg, lead_id, force=force)
            except draftmod.NoEmail as e:
                if raise_errors:
                    raise
                return {"ai": False, "no_email": True, "error": ""}
            except (ValueError, KeyError) as e:
                if raise_errors:
                    raise ValueError(str(e))
                return {"ai": False, "error": str(e)}
            except Exception as e:                      # a provider or network problem must never break the click
                return {"ai": False, "error": f"AI step failed: {type(e).__name__}"}

        def do_POST(self):
            if not self._host_ok() or not self._origin_ok():
                return self._send(403, {"error": "forbidden origin"})
            n = int(self.headers.get("Content-Length") or 0)
            if n > 20000:
                return self._send(413, {"error": "too large"})
            raw = self.rfile.read(n)
            if self.path == "/login" and state.lan:
                if state.rate_limited():
                    return self._send(429, {"error": "too many attempts, wait a minute"})
                pin = parse_qs(raw.decode()).get("pin", [""])[0]
                if state.pin and hmac.compare_digest(pin, state.pin):
                    return self._start_session()
                state.fails.append(time.time())
                return self._send(401, {"error": "wrong PIN"})
            if not self._authed():
                return self._send(401, {"error": "not signed in"})
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                return self._send(400, {"error": "bad json"})
            st = self._store()
            try:
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/(use-anyway|undo-use-anyway)", self.path)
                if m:                       # the owner's own click: waives only the 'verified quote' rule for this one lead
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "no such lead"})
                    if lead["status"] in ("rejected", "suppressed", "contacted"):
                        return self._send(409, {"error": f"this lead is {lead['status']}"})
                    on = m.group(2) == "use-anyway"
                    st.set_manual_use(lead["id"], on, "panel")
                    if not on and lead["status"] in ("gated", "approved"):
                        st.set_status(lead["id"], "new", "no-evidence waiver withdrawn")
                    Gate(st, state.cfg).run_all()
                    return self._send(200, {"ok": True})
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/recheck-domain", self.path)
                if m:
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "no such lead"})
                    r = dnscheck.refresh_lead(st, state.cfg, lead["id"])
                    Gate(st, state.cfg).run_all()
                    return self._send(200, {"ok": True, **r})
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/ai-draft", self.path)
                if m:                       # the owner asks for a (new) AI-written draft; it replaces an unsent one and needs reading again
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "no such lead"})
                    try:
                        return self._send(200, {"ok": True, "draft": self._ai_draft(st, lead["id"], force=True, raise_errors=True)})
                    except ValueError as e:
                        return self._send(409, {"error": str(e)})
                m = re.fullmatch(r"/api/draft/([0-9a-f]{6,32})/(edit|review|reframe)", self.path)
                if m:                       # a person's own edit or "I have read this": the only writers of a draft's reviewed mark
                    try:
                        if m.group(2) == "review":
                            st.mark_reviewed(m.group(1), "panel")
                            return self._send(200, {"ok": True})
                        if m.group(2) == "reframe":
                            return self._send(200, {"ok": True, **draftmod.reframe_draft(st, state.cfg, m.group(1))})
                        r = draftmod.edit_draft(st, state.cfg, m.group(1), str(body.get("subject", "")), str(body.get("body", "")))
                        return self._send(200, {"ok": True, **r})
                    except KeyError:
                        return self._send(404, {"error": "no such draft"})
                    except ValueError as e:
                        return self._send(409, {"error": str(e)})
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/opening", self.path)
                if m:                       # the owner's own words for a 'Use anyway' draft; only this route fills the slot
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "no such lead"})
                    try:
                        r = draftmod.set_opening(st, Gate(st, state.cfg), lead["id"], str(body.get("text", "")))
                    except ValueError as e:
                        return self._send(409, {"error": str(e)})
                    return self._send(200, {"ok": True, **r})
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/(approve|reject)", self.path)
                if m:
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "no such lead"})
                    if m.group(2) == "reject":
                        st.set_status(lead["id"], "rejected", "panel")
                        return self._send(200, {"ok": True})
                    if lead["status"] == "rejected":
                        return self._send(409, {"error": "this lead was rejected; it cannot be approved"})
                    st.db.execute("UPDATE leads SET reviewed=1 WHERE id=?", (lead["id"],)); st.db.commit()
                    dnscheck.refresh_lead(st, state.cfg, lead["id"])            # look at the domain again at the moment of approval
                    res = Gate(st, state.cfg).evaluate(st.get_lead(lead["id"]))
                    if res.passed:
                        st.set_status(lead["id"], "approved", "panel")
                        out = {"ok": True}
                        if (state.cfg.get("ai") or {}).get("draft_on_approve", True):
                            out["draft"] = self._ai_draft(st, lead["id"], force=False)
                        return self._send(200, out)
                    return self._send(409, {"error": "reviewed, but the gate still blocks it: " + ", ".join(r["rule"] for r in res.reasons)})
                if self.path.startswith("/api/send/"):
                    return self._post_send(st, body)
                if self.path == "/api/optout":
                    kind, val = body.get("kind"), (body.get("value") or "").strip()
                    if kind not in ("email", "domain") or not val:
                        return self._send(400, {"error": "need kind (email|domain) and value"})
                    try:
                        st.add_optout(kind, val, source="panel")
                    except ValueError as e:
                        return self._send(400, {"error": str(e)})
                    st.apply_optouts()
                    return self._send(200, {"ok": True})
                return self._send(404, {"error": "not found"})
            finally:
                st.close()

    return H


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second panel bind the same port while the first keeps answering, so the browser reaches the
    # OLD process (old code, old token) and a fresh start looks like it changed nothing. Off there: a second start fails loudly.
    allow_reuse_address = sys.platform != "win32"


def serve(cfg, *, lan: bool = False, pin: str | None = None, host: str | None = None, port: int | None = None):
    if lan and not (pin and len(pin) >= 6):
        raise SystemExit("--lan needs a PIN of at least 6 characters (set LEADPROOF_PANEL_PIN in .env). Refusing to start without one.")
    state = PanelState(cfg, pin, lan)
    host = "0.0.0.0" if lan else (host or cfg["panel"]["host"])
    if not lan and host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("The panel only binds to localhost unless you pass --lan with a PIN.")
    port = port if port is not None else cfg["panel"]["port"]
    try:
        srv = Server((host, port), make_handler(state))
    except OSError as e:
        raise SystemExit(f"Cannot start the panel on port {port}: {e}. An older panel is probably still running. Close its PowerShell window "
                         "(or press Ctrl+C there), then start again.") from None
    return srv, state
