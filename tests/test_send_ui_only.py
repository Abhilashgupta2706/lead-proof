"""The hard rule: email can only be sent by a person clicking Send in the local panel. These tests prove there is no other route."""
import ast
import http.client
import json
import re
import threading
from pathlib import Path

import pytest

from leadproof import panel
from leadproof.cli import build_parser
from test_send import MON_NOON, approved, ready, smtp  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "leadproof"


def py_files():
    return [p for p in SRC.rglob("*.py")]


def test_smtp_send_calls_exist_only_in_send_py():
    for p in py_files():
        tree = ast.parse(p.read_text())
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and n.attr in ("send_message", "sendmail", "send_mail"):
                assert p.name == "send.py", f"{p.name} can send email"


def test_only_the_panel_starts_a_send_or_issues_a_ticket():
    for p in py_files():
        t = p.read_text()
        if p.name not in ("send.py", "panel.py"):
            assert "_issue_ticket" not in t, p.name
            assert not re.search(r"\b(sendmod|send)\.run\(", t), f"{p.name} starts a send"
    assert "ticket=" in (SRC / "panel.py").read_text()


def test_the_command_line_has_no_approve_or_run_for_send():
    sub = build_parser()._subparsers._group_actions[0].choices["send"]
    choices = set(sub._actions[-1].choices) if hasattr(sub._actions[-1], "choices") and sub._actions[-1].choices else set()
    actions = [a for a in sub._actions if a.dest == "action"][0].choices
    assert not ({"run", "approve", "confirm", "now"} & set(actions)), actions
    for flag in ("--hash", "--yes", "--force", "--confirm"):
        assert flag not in sub._option_string_actions


def test_no_other_mode_can_send_email():
    for f in (ROOT / "modes").rglob("*"):
        if f.is_file() and f.suffix in (".gs", ".js", ".html", ".yml", ".py"):
            t = f.read_text(errors="ignore")
            assert not re.search(r"MailApp|GmailApp|sendEmail|smtplib|nodemailer|sendmail", t), f"{f} could send email"
    assert "smtplib" not in (SRC / "telegram.py").read_text()


def test_every_skill_and_agents_md_state_the_rule():
    for f in (ROOT / "skills").glob("*/SKILL.md"):
        t = f.read_text()
        assert "never send" in t.lower() or "never sends" in t.lower(), f"{f.parent.name} must say it never sends email"
        assert not re.search(r"leadproof send (run|approve)", t)
    a = (ROOT / "AGENTS.md").read_text().lower()
    assert "never send" in a and "click" in a


# ---- through the real panel server
class Client:
    def __init__(self, srv, state):
        self.port, self.cookie, self.csrf, self._token = srv.server_address[1], "", "", state.token
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        c.request("GET", f"/?token={state.token}")
        r = c.getresponse(); r.read()
        self.cookie = r.getheader("Set-Cookie").split(";")[0]

    def call(self, method, path, body=None, csrf=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        h = {"Cookie": self.cookie, "Content-Type": "application/json"}
        if csrf is not None:
            h["X-LP-CSRF"] = csrf
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")


@pytest.fixture
def ui(ready, smtp):
    cfg, store = ready
    cfg["sending"]["window"] = {"timezone": "UTC", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "start": "00:00", "end": "23:59"}
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield Client(srv, state), cfg, store, smtp
    srv.shutdown(); srv.server_close()


def test_panel_flow_needs_csrf_approval_confirmation_and_a_typed_phrase(ui):
    cl, cfg, store, smtp = ui
    st, info = cl.call("GET", "/api/send")
    assert st == 200 and info["csrf"] and info["enabled"]
    csrf = info["csrf"]
    assert cl.call("POST", "/api/send/plan", {})[0] == 403                          # no CSRF token
    assert cl.call("POST", "/api/send/plan", {}, csrf="wrong")[0] == 403
    st, plan = cl.call("POST", "/api/send/plan", {}, csrf)
    assert st == 200 and plan["count"] == 2
    b = plan["batch"]
    assert cl.call("POST", "/api/send/confirm", {"batch": b}, csrf)[0] == 409       # not approved yet
    assert cl.call("POST", "/api/send/approve", {"batch": b, "hash": "nope"}, csrf)[0] == 409
    st, bat = cl.call("GET", f"/api/send/batch/{b}")
    assert cl.call("POST", "/api/send/approve", {"batch": b, "hash": bat["hash"]}, csrf)[0] == 200
    st, dry = cl.call("POST", "/api/send/dryrun", {"batch": b}, csrf)
    assert st == 200 and dry["dry_run"] and smtp.messages == []
    st, conf = cl.call("POST", "/api/send/confirm", {"batch": b}, csrf)
    assert conf["phrase"] == "SEND 2"
    assert cl.call("POST", "/api/send/run", {"batch": b, "token": conf["token"], "phrase": "send 2"}, csrf)[0] == 409   # wrong phrase burns the token
    assert cl.call("POST", "/api/send/run", {"batch": b, "token": conf["token"], "phrase": "SEND 2"}, csrf)[0] == 409   # token is single use
    assert smtp.messages == []
    st, conf = cl.call("POST", "/api/send/confirm", {"batch": b}, csrf)
    assert cl.call("POST", "/api/send/run", {"batch": b, "token": conf["token"], "phrase": "SEND 2"}, csrf)[0] == 200
    for _ in range(100):
        st, info = cl.call("GET", "/api/send")
        if not info["job"]["running"]:
            break
        import time; time.sleep(0.1)
    assert info["job"]["result"]["sent"] == 2 and len(smtp.messages) == 2


def test_another_session_cannot_reuse_a_confirmation(ui):
    cl, cfg, store, smtp = ui
    csrf = cl.call("GET", "/api/send")[1]["csrf"]
    b = cl.call("POST", "/api/send/plan", {}, csrf)[1]["batch"]
    h = cl.call("GET", f"/api/send/batch/{b}")[1]["hash"]
    cl.call("POST", "/api/send/approve", {"batch": b, "hash": h}, csrf)
    tok = cl.call("POST", "/api/send/confirm", {"batch": b}, csrf)[1]["token"]
    other = Client.__new__(Client); other.port = cl.port
    # a second login (a different session) with its own CSRF token
    import http.client as hc
    c = hc.HTTPConnection("127.0.0.1", cl.port); c.request("GET", "/?token=" + ui_state_token(cl)); r = c.getresponse(); r.read()
    other.cookie = r.getheader("Set-Cookie").split(";")[0]
    csrf2 = other.call("GET", "/api/send")[1]["csrf"]
    assert csrf2 != csrf
    assert other.call("POST", "/api/send/run", {"batch": b, "token": tok, "phrase": "SEND 2"}, csrf2)[0] == 409
    assert smtp.messages == []


def ui_state_token(cl):
    # the panel prints its token URL on start; tests read it from the live state
    return cl._token


def test_sending_is_refused_on_the_lan_panel_by_default(ready, smtp):
    cfg, store = ready
    srv, state = panel.serve(cfg, lan=True, pin="123456", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
        c.request("POST", "/login", body="pin=123456", headers={"Content-Type": "application/x-www-form-urlencoded"})
        r = c.getresponse(); r.read()
        cookie = r.getheader("Set-Cookie").split(";")[0]
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
        c.request("GET", "/api/send", headers={"Cookie": cookie})
        assert c.getresponse().status == 403
    finally:
        srv.shutdown(); srv.server_close()
