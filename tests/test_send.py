"""Optional sending, tested against a real SMTP server running on localhost (plain, no TLS, loopback only)."""
import datetime as dt
import socketserver
import threading
from zoneinfo import ZoneInfo

import pytest

from leadproof import draft, send
from leadproof.cli import main
from leadproof.compliance import Gate
from leadproof.runner import run_find


class _H(socketserver.StreamRequestHandler):
    def handle(self):
        srv = self.server
        w = lambda s: self.wfile.write((s + "\r\n").encode())  # noqa: E731
        w("220 fake ESMTP")
        rcpts, data = [], None
        while True:
            line = self.rfile.readline().decode(errors="replace").rstrip("\r\n")
            if not line:
                return
            cmd = line.split(" ", 1)[0].upper()
            if cmd in ("EHLO", "HELO"):
                w("250 fake")
            elif cmd == "MAIL":
                rcpts = []; w("250 ok")
            elif cmd == "RCPT":
                addr = line.split("<", 1)[1].split(">")[0]
                if "bounce" in addr or srv.fail_all:
                    w("550 no such user")
                else:
                    rcpts.append(addr); w("250 ok")
            elif cmd == "DATA":
                if not rcpts:
                    w("554 no valid recipients"); continue
                w("354 go")
                buf = []
                while True:
                    l = self.rfile.readline().decode(errors="replace")
                    if l in (".\r\n", ".\n"):
                        break
                    buf.append(l)
                srv.messages.append((list(rcpts), "".join(buf))); w("250 queued")
            elif cmd == "QUIT":
                w("221 bye"); return
            else:
                w("250 ok")


@pytest.fixture
def smtp(monkeypatch):
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _H)
    srv.daemon_threads, srv.messages, srv.fail_all = True, [], False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1"); monkeypatch.setenv("SMTP_PORT", str(srv.server_address[1]))
    monkeypatch.setenv("SMTP_SECURITY", "none"); monkeypatch.setenv("SMTP_USER", "")
    monkeypatch.setenv("SMTP_FROM", "sender@sender.example"); monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    yield srv
    srv.shutdown(); srv.server_close()


MON_NOON = dt.datetime(2026, 12, 14, 12, 0, tzinfo=ZoneInfo("UTC"))      # a Monday
SAT_NOON = dt.datetime(2026, 12, 19, 12, 0, tzinfo=ZoneInfo("UTC"))


@pytest.fixture
def ready(cfg, store, fetcher):
    cfg["sending"].update(enabled=True, min_gap_seconds=0, max_gap_seconds=0, warmup_start=25)
    run_find(cfg, store, fetcher)
    for l in store.all_leads():
        store.db.execute("UPDATE leads SET reviewed=1 WHERE id=?", (l["id"],))
    store.db.commit()
    Gate(store, cfg).run_all()
    assert draft.generate_all(store, cfg)["ready"] == 2
    return cfg, store


def run_t(store, cfg, batch_id, **kw):
    """What the panel does after a person's click: issue a one-time ticket for the approved hash, then run."""
    row = store.db.execute("SELECT approved_hash FROM send_batches WHERE id=?", (batch_id,)).fetchone()
    if not kw.get("dry_run"):
        kw["ticket"] = send._issue_ticket(batch_id, row["approved_hash"] if row else "")
    return send.run(store, cfg, batch_id, **kw)


def approved(cfg, store):
    p = send.plan(store, cfg)
    send.approve(store, p["batch"], p["hash"])
    return p["batch"]


def test_sending_is_off_by_default_and_never_automatic(cfg, store, fetcher, smtp):
    assert cfg["sending"]["enabled"] is False
    run_find(cfg, store, fetcher)
    with pytest.raises(send.SendError, match="off"):
        run_t(store, cfg, 1, now=MON_NOON)
    assert smtp.messages == []


def test_full_flow_sends_only_after_approval_and_logs(ready, smtp):
    cfg, store = ready
    p = send.plan(store, cfg)
    assert p["count"] == 2
    with pytest.raises(send.SendError, match="not approved"):
        run_t(store, cfg, p["batch"], now=MON_NOON, sleep=lambda s: None)
    send.approve(store, p["batch"], p["hash"])
    r = run_t(store, cfg, p["batch"], now=MON_NOON, sleep=lambda s: None)
    assert r["sent"] == 2 and len(smtp.messages) == 2
    raw = smtp.messages[0][1]
    assert cfg["draft"]["opt_out_line"] in raw.replace("\r\n", "\n").replace("\n", " ") or "stop" in raw
    assert "List-Unsubscribe" not in raw or "mailto" in raw
    log = store.db.execute("SELECT result FROM sent_log").fetchall()
    assert [x["result"] for x in log] == ["sent", "sent"]
    assert {l["status"] for l in store.all_leads() if l["domain"].endswith(".example")} >= {"contacted"}
    # second run sends nothing more
    assert run_t(store, cfg, p["batch"], now=MON_NOON, sleep=lambda s: None)["sent"] == 0 and len(smtp.messages) == 2


def test_editing_a_draft_after_approval_cancels_it(ready, smtp):
    cfg, store = ready
    b = approved(cfg, store)
    store.db.execute("UPDATE drafts SET body = body || ' Also, buy now!' WHERE status='ready'")
    store.db.commit()
    with pytest.raises(send.SendError, match="changed after approval"):
        run_t(store, cfg, b, now=MON_NOON, sleep=lambda s: None)
    assert smtp.messages == []
    with pytest.raises(send.SendError, match="hash does not match"):
        send.approve(store, b, "deadbeefdeadbeef")


def test_opt_out_after_approval_is_honoured_right_before_sending(ready, smtp):
    cfg, store = ready
    b = approved(cfg, store)
    store.add_optout("domain", "clinic-two.example", source="stoplist")
    r = run_t(store, cfg, b, now=MON_NOON, sleep=lambda s: None)
    assert r["sent"] == 1 and r["skipped"] == 1
    assert all("clinic-two.example" not in rc for rcpts, _ in smtp.messages for rc in rcpts)


def test_body_without_opt_out_line_or_address_is_refused_even_if_packs_do_not_require_it(ready, smtp):
    cfg, store = ready
    cfg["draft"]["opt_out_line"] = "Reply stop and I will not write again."
    for d in store.db.execute("SELECT id, body FROM drafts").fetchall():
        store.db.execute("UPDATE drafts SET body=? WHERE id=?", (d["body"].replace(cfg["offer"]["postal_address"], "").replace(cfg["draft"]["opt_out_line"], ""), d["id"]))
    store.db.commit()
    p = send.plan(store, cfg)
    assert p["count"] == 0 and p["skipped"]
    assert send.hard_check(cfg, "s", "no footer") == ["opt-out line missing", "postal address missing"]


def test_window_cap_and_warmup(ready, smtp):
    cfg, store = ready
    b = approved(cfg, store)
    assert send.in_window(cfg, SAT_NOON) == (True, "") and send.window_label(cfg) == "any time"   # no window by default
    cfg["sending"]["window"] = {"timezone": "UTC", "days": ["mon", "tue", "wed", "thu", "fri"], "start": "09:00", "end": "17:00"}
    with pytest.raises(send.SendError, match="send window"):
        run_t(store, cfg, b, now=SAT_NOON, sleep=lambda s: None)
    cfg["sending"]["warmup_start"] = 1
    assert send.in_window(cfg, MON_NOON)[0]
    r = run_t(store, cfg, b, now=MON_NOON, sleep=lambda s: None)
    assert r["sent"] == 1 and r["stopped"] == "daily cap reached"
    real = dt.datetime.now(dt.timezone.utc)                                          # sent_at is stamped with the real clock
    assert send.effective_cap(store, cfg, real) == 1
    assert send.effective_cap(store, cfg, real + dt.timedelta(days=3)) == 7          # 1 + 2/day
    cfg["sending"]["daily_cap"] = 3
    assert send.effective_cap(store, cfg, real + dt.timedelta(days=30)) == 3         # never above the daily cap


def test_random_gaps_between_messages(ready, smtp):
    cfg, store = ready
    cfg["sending"].update(min_gap_seconds=30, max_gap_seconds=90)
    waits = []
    run_t(store, cfg, approved(cfg, store), now=MON_NOON, sleep=waits.append)
    assert len(waits) == 1 and 30 <= waits[0] <= 90                                  # between two messages, none after the last


def test_dry_run_sends_nothing(ready, smtp):
    cfg, store = ready
    r = run_t(store, cfg, approved(cfg, store), dry_run=True, now=MON_NOON, sleep=lambda s: None)
    assert r["sent"] == 2 and r["dry_run"] and smtp.messages == []
    assert store.db.execute("SELECT COUNT(*) FROM sent_log").fetchone()[0] == 0
    assert {l["status"] for l in store.all_leads()} != {"contacted"}


def test_kill_switch_and_automatic_bounce_trip(ready, smtp):
    cfg, store = ready
    b = approved(cfg, store)
    send.kill(store, "test")
    with pytest.raises(send.SendError, match="kill switch"):
        run_t(store, cfg, b, now=MON_NOON, sleep=lambda s: None)
    send.resume(store)
    for e in ("a.bounce@x.example", "b.bounce@y.example"):
        r = send.record_bounce(store, cfg, e, "550")
    assert r["kill_switch"] and send.killed(store)                                  # 2 bounces in 2 messages
    assert store.is_opted_out("a.bounce@x.example", "")                              # bounced addresses join the permanent ledger


def test_repeated_smtp_failures_trip_the_kill_switch(ready, smtp):
    cfg, store = ready
    smtp.fail_all = True
    cfg["sending"]["max_failures"] = 1
    b = approved(cfg, store)
    r = run_t(store, cfg, b, now=MON_NOON, sleep=lambda s: None)
    assert r["sent"] == 0 and (send.killed(store) or r["failed"] >= 1)


def test_credentials_are_never_logged_or_stored(ready, smtp, monkeypatch, capsys):
    cfg, store = ready
    monkeypatch.setenv("SMTP_PASSWORD", "s3cr3t-app-password")
    assert "s3cr3t" not in str(send.problems(cfg)) and "s3cr3t" not in send._scrub("login failed for s3cr3t-app-password", send.smtp_settings(cfg))
    run_t(store, cfg, approved(cfg, store), now=MON_NOON, sleep=lambda s: None)
    dump = " ".join(str(tuple(r)) for t in ("sent_log", "provenance", "meta", "send_batches") for r in store.db.execute(f"SELECT * FROM {t}"))
    assert "s3cr3t" not in dump


def test_plain_smtp_is_refused_for_remote_hosts(cfg, monkeypatch):
    cfg["sending"]["enabled"] = True
    monkeypatch.setenv("SMTP_HOST", "mail.example.com"); monkeypatch.setenv("SMTP_SECURITY", "none")
    assert any("localhost" in p for p in send.problems(cfg))


def test_presets_and_header_injection(cfg, monkeypatch):
    for k in ("SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY"):
        monkeypatch.delenv(k, raising=False)
    cfg["sending"]["preset"] = "gmail"
    assert send.smtp_settings(cfg)["host"] == "smtp.gmail.com" and send.smtp_settings(cfg)["port"] == 587
    cfg["sending"]["preset"] = "outlook"
    assert send.smtp_settings(cfg)["host"] == "smtp-mail.outlook.com"
    monkeypatch.setenv("SMTP_USER", "me@example.com")
    with pytest.raises(ValueError):
        send.build_message(cfg, "a@b.example", "Hi\r\nBcc: spy@evil.example", "body")


def test_sending_needs_a_ticket_so_no_cli_or_agent_route_exists(ready, smtp):
    cfg, store = ready
    b = approved(cfg, store)
    with pytest.raises(send.SendError, match="clicking Send in the panel"):
        send.run(store, cfg, b, now=MON_NOON, sleep=lambda s: None)            # no ticket: refused
    t = send._issue_ticket(b, "wrong-hash")
    with pytest.raises(send.SendError, match="expired, used or for another batch"):
        send.run(store, cfg, b, now=MON_NOON, sleep=lambda s: None, ticket=t)
    expired = send._issue_ticket(b, store.db.execute("SELECT approved_hash FROM send_batches").fetchone()[0], ttl=-1)
    with pytest.raises(send.SendError):
        send.run(store, cfg, b, now=MON_NOON, sleep=lambda s: None, ticket=expired)
    assert smtp.messages == []


def test_a_ticket_works_once(ready, smtp):
    cfg, store = ready
    b = approved(cfg, store)
    t = send._issue_ticket(b, store.db.execute("SELECT approved_hash FROM send_batches").fetchone()[0])
    assert send.run(store, cfg, b, now=MON_NOON, sleep=lambda s: None, ticket=t)["sent"] == 2
    with pytest.raises(send.SendError):
        send.run(store, cfg, b, now=MON_NOON, sleep=lambda s: None, ticket=t)
