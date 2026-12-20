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
from . import inbox as inboxmod
from . import errors
from . import jobs as jobsmod
from . import replies as repliesmod
from . import report
from . import resetops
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
        self.job_confirms: dict = {}      # one-time token -> (session id, kind, payload, expires) for purge and Start fresh
        self.jobs = jobsmod.JobManager(lambda: self.cfg, lambda: bool(self.send_job["running"]))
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

        def _local_ok(self, post: bool):
            """Running commands is a local, human action: never on --lan, and every POST needs this session's CSRF token."""
            if state.lan:
                self._send(403, {"error": "running commands is only available on the local panel, not --lan"})
                return False
            if post and not hmac.compare_digest(self.headers.get("X-LP-CSRF", ""), state.sessions.get(self._sid(), "x")):
                self._send(403, {"error": "missing or wrong CSRF token. Reload the panel."})
                return False
            return True

        def _take_confirm(self, body, kind):
            held = state.job_confirms.pop(str(body.get("token", "")), None)      # single use, whatever happens next
            if held is None or held[0] != self._sid() or held[1] != kind or time.time() > held[3]:
                self._send(409, {"error": "confirmation expired or invalid. Start again."})
                return None
            return held[2]

        def _commands_view(self):
            segs = [sg["name"] for sg in (state.cfg.get("segments") or []) if sg.get("name")]
            out = []
            for k, sp in jobsmod.REGISTRY.items():
                fields = [{**f, "choices": segs if f["kind"] == "segments" else f["choices"]} for f in sp["fields"]]
                out.append({"key": k, "title": sp["title"], "help": sp["help"], "tier": sp["tier"], "group": sp["group"], "cost": sp["cost"], "phrase": sp["phrase"], "fields": fields})
            return out, segs

        def _home(self, st):
            cfg = state.cfg
            q = lambda sql: st.db.execute(sql).fetchone()[0]  # noqa: E731
            by = {r[0]: r[1] for r in st.db.execute("SELECT status, COUNT(*) FROM leads GROUP BY status")}
            inboxmod.ensure(st)
            ov = sendmod.overview(st, cfg)
            run_row = st.db.execute("SELECT MAX(finished_at) FROM runs WHERE ok=1").fetchone()[0]
            last_backup = st.get_meta("last_backup", "")
            return {"version": __import__("leadproof").build_label(), "leads": by, "total": sum(by.values()),
                    "to_read": len(ov["review"]), "ready_to_send": len(ov["ready"]), "sent_total": q("SELECT COUNT(*) FROM sent_log WHERE result='sent'"),
                    "new_replies": q("SELECT COUNT(*) FROM inbound WHERE kind='reply' AND status='new'"),
                    "suggested_optouts": q("SELECT COUNT(*) FROM inbound WHERE status='suggest_optout'"),
                    "contacted_ledger": st.contacted_count(), "optouts": len(st.optouts()),
                    "last_run": run_row or st.get_meta("last_success", ""), "last_backup": last_backup,
                    "inbox_enabled": bool((cfg.get("inbox") or {}).get("enabled")), "kill_switch": sendmod.killed(st) or None,
                    "running": state.jobs.running() and state.jobs.view(state.jobs.running())}

        def do_GET(self):
            self._guarded(self._do_GET)

        def _guarded(self, fn):
            try:
                return fn()
            except (BrokenPipeError, ConnectionResetError):
                return None
            except Exception as e:       # a failure inside a request ends as a plain message in the page, never a dropped connection
                try:
                    return self._send(500, {"error": errors.format_error(e).replace("Problem: ", "", 1).replace("\nWhat to do: ", " What to do: ")})
                except Exception:
                    return None

        def _do_GET(self):
            if not self._host_ok():
                return self._send(400, {"error": "The panel was opened with an address it does not accept. Open the address printed in the terminal where you started it (it starts with http://127.0.0.1)."})
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/" and not state.lan and q.get("token", [""])[0] and hmac.compare_digest(q["token"][0], state.token):
                return self._start_session()
            if not self._authed():
                if state.lan and u.path == "/":
                    return self._send(200, login, "text/html; charset=utf-8")
                return self._send(401, {"error": "You are not signed in to the panel. Open the full address printed in the terminal window where you started it (it carries a one-time token), or start `leadproof ui` again."})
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
                        return self._send(404, {"error": "That batch no longer exists. Open the Send tab and plan a new one."})
                    ents = sendmod.current_entries(st, b)
                    return self._send(200, {"id": b["id"], "hash": sendmod.batch_hash(ents), "state": b["state"], "approved": bool(b["approved_hash"]),
                                            "changed_since_approval": bool(b["approved_hash"]) and sendmod.batch_hash(ents) != b["approved_hash"],
                                            "messages": [{"to": e["to"], "subject": e["subject"], "body": e["body"]} for e in ents]})
                if u.path in ("/api/commands", "/api/home", "/api/replies", "/api/jobs") or u.path.startswith("/api/jobs/"):
                    if not self._local_ok(False):
                        return
                    if u.path == "/api/commands":
                        cmds, segs = self._commands_view()
                        return self._send(200, {"csrf": state.sessions[self._sid()], "commands": cmds, "segments": segs})
                    if u.path == "/api/home":
                        return self._send(200, self._home(st))
                    if u.path == "/api/replies":
                        return self._send(200, repliesmod.overview(st, state.cfg))
                    if u.path == "/api/jobs":
                        return self._send(200, {"jobs": state.jobs.list(), "running": bool(state.jobs.running())})
                    j = state.jobs.jobs.get(u.path.rsplit("/", 1)[-1])
                    return self._send(200, state.jobs.view(j, full=True)) if j else self._send(404, {"error": "That job is no longer in the list. Start it again."})
                if u.path == "/api/report":
                    return self._send(200, {**report.build(st), "engine": __import__("leadproof").build_info()})
                if u.path == "/api/optouts":
                    return self._send(200, {"count": len(st.optouts())})
                if u.path == "/api/about":
                    a = state.cfg.get("about") or {}
                    ok = lambda x: isinstance(x, str) and x.startswith("https://")
                    return self._send(200, {"show": a.get("show", True) is not False, "author": str(a.get("author") or ""),
                                            "links": [{"label": str(x.get("label", ""))[:40], "url": x["url"]} for x in (a.get("links") or []) if isinstance(x, dict) and ok(x.get("url"))],
                                            "bio": str(a.get("bio") or "")[:400],
                                            "used": [{"name": str(x.get("name", ""))[:60], "url": x["url"], "text": str(x.get("text", ""))[:500], "how": str(x.get("how", ""))[:400],
                                                      "install": [str(i)[:200] for i in (x.get("install") or [])][:6]}
                                                     for x in (a.get("used") or []) if isinstance(x, dict) and ok(x.get("url"))][:6],
                                            "projects": [{"name": str(x.get("name", ""))[:60], "url": x["url"], "text": str(x.get("text", ""))[:300]}
                                                         for x in (a.get("projects") or []) if isinstance(x, dict) and ok(x.get("url"))][:12],
                                            "engine": __import__("leadproof").build_info()})
                if u.path == "/api/rules":
                    return self._send(200, effective_rules(state.cfg["compliance"]["packs"], state.cfg["compliance"]))
                return self._send(404, {"error": "not found"})
            finally:
                st.close()

        def _post_run(self, st, body):
            """Jobs, Start fresh and the inbox buttons. Each is a person's click; none of them can send mail."""
            if not self._local_ok(True):
                return
            cfg, sid = state.cfg, self._sid()
            segs = [sg["name"] for sg in (cfg.get("segments") or []) if sg.get("name")]
            try:
                if self.path == "/api/jobs/confirm":          # step 1 of a confirm-tier command: show what will run, get a token
                    key = str(body.get("key", ""))
                    spec = jobsmod.REGISTRY.get(key)
                    if spec is None or spec["tier"] != "confirm":
                        return self._send(400, {"error": "that command does not need a confirmation"})
                    argv = jobsmod.build_argv(key, body.get("values"), segs)
                    tok = secrets.token_urlsafe(24)
                    state.job_confirms[tok] = (sid, "job", (key, body.get("values") or {}), time.time() + 120)
                    return self._send(200, {"token": tok, "phrase": spec["phrase"], "shown": "leadproof " + " ".join(argv)})
                if self.path == "/api/jobs":
                    key = str(body.get("key", ""))
                    spec = jobsmod.REGISTRY.get(key)
                    if spec is None:
                        return self._send(400, {"error": "that command cannot be run from the panel"})
                    values = body.get("values") or {}
                    if spec["tier"] == "confirm":
                        if str(body.get("phrase", "")).strip() != spec["phrase"]:
                            state.job_confirms.pop(str(body.get("token", "")), None)
                            return self._send(409, {"error": f"type exactly: {spec['phrase']}"})
                        held = self._take_confirm(body, "job")
                        if held is None:
                            return
                        if held != (key, values):
                            return self._send(409, {"error": "the command changed after you confirmed it. Start again."})
                    return self._send(200, state.jobs.start(key, values, segs))
                m = re.fullmatch(r"/api/jobs/([0-9a-f]{6,32})/cancel", self.path)
                if m:
                    return self._send(200, state.jobs.cancel(m.group(1)))
                if self.path == "/api/reset/plan":
                    level = str(body.get("level", ""))
                    resetops.check_allowed(cfg, st, level)
                    counts = st.reset_counts(level)
                    if state.jobs.running() or state.send_job["running"]:
                        return self._send(409, {"error": "a job or a send is running. Wait for it to finish first."})
                    tok = secrets.token_urlsafe(24)
                    phrase = resetops.phrase_for(level, counts)
                    state.job_confirms[tok] = (sid, "reset", (level, phrase), time.time() + 180)
                    return self._send(200, {"token": tok, "phrase": phrase, "level": level, "counts": counts})
                if self.path == "/api/reset/run":
                    held = self._take_confirm(body, "reset")
                    if held is None:
                        return
                    level, phrase = held
                    resetops.check_allowed(cfg, st, level)
                    with state.jobs.lock:                    # no job can start between the checks and the reset
                        if state.jobs.running() or state.send_job["running"]:
                            return self._send(409, {"error": "a job or a send is running. Wait for it to finish first."})
                        if str(body.get("phrase", "")).strip() != phrase:
                            return self._send(409, {"error": f"type exactly: {phrase}"})
                        if resetops.phrase_for(level, st.reset_counts(level)) != phrase:
                            return self._send(409, {"error": "your leads changed since you asked. Start again."})
                        res = resetops.execute(cfg, st, level)
                        state.jobs.clear_history()
                    return self._send(200, {"ok": True, **res})
                if self.path in ("/api/inbox/confirm", "/api/inbox/dismiss"):
                    iid = int(body.get("id", 0))
                    ok = inboxmod.confirm_optout(st, iid) if self.path.endswith("confirm") else inboxmod.dismiss(st, iid)
                    return self._send(200 if ok else 404, {"ok": bool(ok)})
                return self._send(404, {"error": "not found"})
            except (jobsmod.JobError, resetops.ResetError) as e:
                return self._send(409, {"error": str(e)})
            except (ValueError, TypeError):
                return self._send(400, {"error": "The panel could not understand that request. Reload the page and try again; if it repeats, restart the panel."})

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
                    return self._send(404, {"error": "That batch no longer exists. Open the Send tab and plan a new one."})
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
                    if state.jobs.running():
                        return self._send(409, {"error": "a job is running. Wait for it to finish, then send."})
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
                pr, fx = errors.explain(e)
                return {"ai": False, "error": f"{pr} {fx}"}

        def do_POST(self):
            self._guarded(self._do_POST)

        def _do_POST(self):
            if not self._host_ok() or not self._origin_ok():
                return self._send(403, {"error": "The panel refused a request that came from another website or address. Close other tabs, reload this page from the address printed in the terminal, and try again."})
            n = int(self.headers.get("Content-Length") or 0)
            if n > 20000:
                return self._send(413, {"error": "That is too much data for one request. Try a smaller selection."})
            raw = self.rfile.read(n)
            if self.path == "/login" and state.lan:
                if state.rate_limited():
                    return self._send(429, {"error": "Too many wrong PIN attempts. Wait a minute and try again."})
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
                return self._send(400, {"error": "The panel could not read what the page sent. Reload the page and try again."})
            st = self._store()
            try:
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/(use-anyway|undo-use-anyway)", self.path)
                if m:                       # the owner's own click: waives only the 'verified quote' rule for this one lead
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "That lead no longer exists. Reload the page; it may have been removed by a reset."})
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
                        return self._send(404, {"error": "That lead no longer exists. Reload the page; it may have been removed by a reset."})
                    r = dnscheck.refresh_lead(st, state.cfg, lead["id"])
                    Gate(st, state.cfg).run_all()
                    return self._send(200, {"ok": True, **r})
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/ai-draft", self.path)
                if m:                       # the owner asks for a (new) AI-written draft; it replaces an unsent one and needs reading again
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "That lead no longer exists. Reload the page; it may have been removed by a reset."})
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
                        return self._send(404, {"error": "That draft no longer exists. Reload the page and write it again."})
                    except ValueError as e:
                        return self._send(409, {"error": str(e)})
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/opening", self.path)
                if m:                       # the owner's own words for a 'Use anyway' draft; only this route fills the slot
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "That lead no longer exists. Reload the page; it may have been removed by a reset."})
                    try:
                        r = draftmod.set_opening(st, Gate(st, state.cfg), lead["id"], str(body.get("text", "")))
                    except ValueError as e:
                        return self._send(409, {"error": str(e)})
                    return self._send(200, {"ok": True, **r})
                m = re.fullmatch(r"/api/lead/([0-9a-f]{6,32})/(approve|reject)", self.path)
                if m:
                    lead = st.get_lead(m.group(1))
                    if lead is None:
                        return self._send(404, {"error": "That lead no longer exists. Reload the page; it may have been removed by a reset."})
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
                if self.path.startswith(("/api/jobs", "/api/reset/", "/api/inbox/")):
                    return self._post_run(st, body)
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
