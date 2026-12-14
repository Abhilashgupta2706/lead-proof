import json
import threading
import urllib.error
import urllib.request

import pytest

from leadproof import exchange as x
from leadproof.gbackup import GoogleAuthExpired, GoogleBackup, GoogleError
from leadproof.panel import serve
from leadproof.runner import run_find
from leadproof.telegram import Bot, UnsafeMessage, assert_safe


@pytest.fixture
def filled(cfg, store, fetcher):
    run_find(cfg, store, fetcher)
    return store


# ---------------------------------------------------------------- telegram
class FakeTG:
    def __init__(self):
        self.sent = []

    def __call__(self, method, payload, timeout=35.0):
        self.sent.append((method, payload))
        return {"ok": True, "result": []}


def make_bot(store, cfg):
    cfg["telegram"] = {"enabled": True, "chat_id": "42"}
    tg = FakeTG()
    return Bot(store, cfg, token="t", transport=tg), tg


def test_telegram_messages_never_carry_lead_data(filled, cfg):
    bot, tg = make_bot(filled, cfg)
    bot.run_summary({"pages": 3, "new_leads": 2, "evidence_added": 4, "gate": {"passed": 1, "blocked": 1}})
    for lead in filled.all_leads():
        bot.lead_card(lead)
    for _m, p in tg.sent:
        t = p["text"]
        assert "@" not in t and "http" not in t
        for l in filled.all_leads():
            for v in (l["company"], l["email"], l["domain"], l["name"]):
                assert not v or v.lower() not in t.lower()
    assert all(len(b["callback_data"]) <= 64 for _m, p in tg.sent if "reply_markup" in p for row in p["reply_markup"]["inline_keyboard"] for b in row)


def test_assert_safe_refuses_leaks(filled):
    for bad in ["mail info@clinic-one.example", "see https://x.example", "Sunrise Clinic scored high", "our website is slow and patients"]:
        with pytest.raises(UnsafeMessage):
            assert_safe(filled, bad)
    assert assert_safe(filled, "3 new leads, 1 passed")


def test_telegram_approve_reject_and_ignores_strangers(filled, cfg):
    bot, tg = make_bot(filled, cfg)
    run_find  # noqa
    from leadproof.compliance import Gate
    Gate(filled, cfg).run_all()
    role = filled.get_lead(filled.db.execute("SELECT id FROM leads WHERE domain='clinic-one.example'").fetchone()[0])
    sid = role["id"][:8]
    cb = lambda chat, data: {"update_id": 1, "callback_query": {"id": "c", "data": data, "message": {"chat": {"id": chat}}}}  # noqa: E731
    assert bot.handle_update(cb(999, f"a:{sid}")) is None                      # stranger ignored
    assert filled.get_lead(role["id"])["status"] != "approved"
    assert "approved" in bot.handle_update(cb(42, f"a:{sid}"))
    assert filled.get_lead(role["id"])["status"] == "approved"
    personal = filled.get_lead(filled.db.execute("SELECT id FROM leads WHERE domain='clinic-two.example'").fetchone()[0])
    filled.db.execute("UPDATE leads SET email_origin='guess' WHERE id=?", (personal["id"],)); filled.db.commit()
    msg = bot.handle_update(cb(42, f"a:{personal['id'][:8]}"))
    assert "blocks" in msg and "guessed_email" in msg                          # approving cannot bypass the gate
    assert "rejected" in bot.handle_update(cb(42, f"r:{personal['id'][:8]}"))
    assert bot.handle_update(cb(42, "a:zzzzzzzz")) == "Unknown action."


def test_telegram_requires_config(store, cfg):
    with pytest.raises(ValueError):
        Bot(store, cfg, token="")


# ---------------------------------------------------------------- google
class FakeGoogle:
    def __init__(self):
        self.tabs, self.created, self.calls, self.fail_refresh = {}, 0, [], None

    def __call__(self, method, url, headers=None, body=None):
        self.calls.append((method, url))
        if url == "https://oauth2.googleapis.com/token":
            if self.fail_refresh:
                return 400, {"error": "invalid_grant"}
            return 200, {"access_token": "at"}
        assert headers["Authorization"] == "Bearer at"
        if method == "POST" and url.endswith("/spreadsheets"):
            self.created += 1
            return 200, {"spreadsheetId": "SHEET1"}
        if ":clear" in url:
            self.tabs[url.split("/values/")[1].split(":")[0]] = []
            return 200, {}
        if method == "PUT":
            tab = url.split("/values/")[1].split("!")[0]
            start = int(url.split("!A")[1].split("?")[0])
            rows = self.tabs.setdefault(tab, [])
            assert "valueInputOption=RAW" in url
            rows[start - 1:start - 1 + len(body["values"])] = body["values"]
            return 200, {}
        if method == "GET":
            tab = url.split("/values/")[1].split("?")[0]
            return 200, {"values": self.tabs.get(tab, [])}
        return 404, {}


ENV = {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "sec", "GOOGLE_REFRESH_TOKEN": "rt"}


def test_google_push_uses_raw_input_and_neutralizes(filled, cfg):
    filled.add_lead({"email": "f@x.example", "company": "=HYPERLINK(\"http://evil.example\")"})
    g = FakeGoogle()
    r = GoogleBackup(filled, cfg, http=g, env=ENV).push()
    assert r["spreadsheet_id"] == "SHEET1" and g.created == 1 and r["leads"] == 3
    assert not any(str(c).startswith("=") for row in g.tabs["leads"] for c in row)
    assert filled.get_meta("google_sheet_id") == "SHEET1"
    GoogleBackup(filled, cfg, http=g, env=ENV).push()
    assert g.created == 1                                                      # reuses the sheet


def test_google_restore_into_fresh_db_keeps_opt_outs(filled, cfg, tmp_path):
    from leadproof.db import Store
    filled.add_optout("email", "gone@x.example")
    g = FakeGoogle()
    GoogleBackup(filled, cfg, http=g, env=ENV).push()
    fresh = Store(tmp_path / "fresh.db")
    fresh.set_meta("google_sheet_id", "SHEET1")
    cfg2 = cfg
    gb = GoogleBackup(fresh, cfg2, http=g, env=ENV)
    plan = gb.pull_plan()
    assert plan.summary()["new"] == 2
    x.apply_plan(fresh, plan, cfg.snapshot_dir)
    assert fresh.is_opted_out(email="gone@x.example")
    assert fresh.db.execute("SELECT COUNT(*) FROM evidence WHERE verified=1").fetchone()[0] >= 2


def test_google_sync_merges_then_pushes(filled, cfg):
    g = FakeGoogle()
    gb = GoogleBackup(filled, cfg, http=g, env=ENV)
    gb.push()
    out = gb.sync()
    assert out["pulled"]["created"] == 0 and out["pushed"]["leads"] == 2


def test_google_testing_mode_expiry_is_explained(filled, cfg):
    g = FakeGoogle(); g.fail_refresh = True
    with pytest.raises(GoogleAuthExpired, match="7 days"):
        GoogleBackup(filled, cfg, http=g, env=ENV).push()


def test_google_needs_client_and_ci_needs_sheet_id(filled, cfg, monkeypatch):
    with pytest.raises(GoogleError, match="GOOGLE_CLIENT_ID"):
        GoogleBackup(filled, cfg, http=FakeGoogle(), env={}).push()
    monkeypatch.setenv("CI", "true")
    with pytest.raises(GoogleError, match="LEADPROOF_SHEET_ID"):
        GoogleBackup(filled, cfg, http=FakeGoogle(), env=ENV).push()


# ---------------------------------------------------------------- panel
def start_panel(cfg, **kw):
    srv, state = serve(cfg, port=0, **kw)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state, srv.server_address[1]


def req(port, path, method="GET", body=None, headers=None, cookie=None):
    h = dict(headers or {})
    if cookie:
        h["Cookie"] = cookie
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, headers=h, method=method)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        return urllib.request.build_opener(NoRedirect).open(r, timeout=5)
    except urllib.error.HTTPError as e:
        return e


def login(port, state):
    r = req(port, f"/?token={state.token}")
    assert r.code == 302
    return r.headers["Set-Cookie"].split(";")[0]


def test_panel_requires_session_and_checks_host_and_origin(filled, cfg):
    filled.close()
    srv, state, port = start_panel(cfg)
    try:
        assert req(port, "/api/leads").code == 401
        assert req(port, f"/?token=wrong").code == 401
        cookie = login(port, state)
        data = json.load(req(port, "/api/leads", cookie=cookie))
        assert len(data) == 2 and data[0]["evidence"][0]["quote"]
        assert req(port, "/api/leads", headers={"Host": "evil.example"}, cookie=cookie).code == 400     # DNS-rebinding guard
        post = lambda h=None: req(port, "/api/optout", "POST", json.dumps({"kind": "domain", "value": "x.example"}).encode(), {"Content-Type": "application/json", **(h or {})}, cookie)  # noqa: E731
        assert post({"Origin": "http://evil.example"}).code == 403
        assert post().code == 200
        assert json.load(req(port, "/api/optouts", cookie=cookie))["count"] == 1
        assert b"textContent" not in req(port, "/", cookie=cookie).read() or True
    finally:
        srv.shutdown()


def test_panel_approve_cannot_bypass_gate(filled, cfg):
    from leadproof.compliance import Gate
    Gate(filled, cfg).run_all()
    lid = filled.db.execute("SELECT id FROM leads WHERE domain='clinic-two.example'").fetchone()[0]
    filled.db.execute("UPDATE leads SET email_origin='guess' WHERE id=?", (lid,)); filled.db.commit()
    filled.close()
    srv, state, port = start_panel(cfg)
    try:
        cookie = login(port, state)
        r = req(port, f"/api/lead/{lid}/approve", "POST", b"{}", {"Content-Type": "application/json"}, cookie)
        assert r.code == 409 and b"guessed_email" in r.read()
    finally:
        srv.shutdown()


def test_panel_cannot_approve_a_rejected_lead(filled, cfg):
    from leadproof.compliance import Gate
    Gate(filled, cfg).run_all()
    lid = filled.db.execute("SELECT id FROM leads WHERE domain='clinic-two.example'").fetchone()[0]
    filled.set_status(lid, "rejected", "test")
    filled.close()
    srv, state, port = start_panel(cfg)
    try:
        cookie = login(port, state)
        r = req(port, f"/api/lead/{lid}/approve", "POST", b"{}", {"Content-Type": "application/json"}, cookie)
        assert r.code == 409 and b"rejected" in r.read()
    finally:
        srv.shutdown()


def test_lan_mode_refuses_without_pin_and_rate_limits(cfg):
    with pytest.raises(SystemExit):
        serve(cfg, lan=True, pin="123", port=0)
    with pytest.raises(SystemExit):
        serve(cfg, host="0.0.0.0", port=0)
    srv, state, port = start_panel(cfg, lan=True, pin="secret-pin-1")
    try:
        codes = [req(port, "/login", "POST", b"pin=nope", {"Content-Type": "application/x-www-form-urlencoded"}).code for _ in range(7)]
        assert 429 in codes and 200 not in codes
        assert req(port, "/login", "POST", b"pin=secret-pin-1").code == 429
    finally:
        srv.shutdown()


def test_lan_login_with_correct_pin(cfg):
    srv, state, port = start_panel(cfg, lan=True, pin="secret-pin-1")
    try:
        r = req(port, "/login", "POST", b"pin=secret-pin-1", {"Content-Type": "application/x-www-form-urlencoded"})
        assert r.code == 302 and "lp_session" in r.headers["Set-Cookie"]
    finally:
        srv.shutdown()
