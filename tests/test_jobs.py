"""Run from the panel: the allowed-command list, the argument builder, the job runner, confirmations, Start fresh, and the already-contacted ledger."""
import json
import re
import sys
import threading
import time
from pathlib import Path

import pytest

from leadproof import jobs, panel, resetops
from leadproof.cli import build_parser
from leadproof.compliance import Gate
from test_send import MON_NOON, approved, ready, smtp  # noqa: F401  (fixtures)
from test_send_ui_only import Client

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "leadproof"


def parser_pairs():
    """(command, action or None, parser) for every subcommand the CLI has."""
    out = []
    for name, sp in build_parser()._subparsers._group_actions[0].choices.items():
        acts = [a for a in sp._actions if a.dest == "action" and a.choices]
        if acts:
            out += [(name, x, sp) for x in acts[0].choices]
        else:
            out.append((name, None, sp))
    return out


# ---- the list cannot drift from the CLI
def test_every_cli_command_and_action_is_decided():
    for name, action, _sp in parser_pairs():
        key = f"{name} {action}" if action else name
        assert key in jobs.REGISTRY or (name, action) in jobs.NEVER or name in jobs.EXCLUDED, f"decide whether `{key}` may run from the panel (jobs.py)"


def test_the_lists_only_name_real_commands_and_never_overlap():
    pairs = {(n, a) for n, a, _ in parser_pairs()}
    names = {n for n, _, _ in parser_pairs()}
    assert set(jobs.EXCLUDED) <= names
    assert jobs.NEVER <= pairs
    for key in jobs.REGISTRY:
        head = key.split(" ")
        assert (head[0], head[1] if len(head) > 1 else None) in pairs, key
        assert (head[0], head[1] if len(head) > 1 else None) not in jobs.NEVER and head[0] not in jobs.EXCLUDED, key


def test_every_field_is_a_real_flag_and_none_is_dangerous():
    sps = {n: sp for n, _a, sp in parser_pairs()}
    for key, spec in jobs.REGISTRY.items():
        sp = sps[key.split(" ")[0]]
        for f in spec["fields"]:
            assert f["flag"] not in jobs.BAD_FLAGS
            if f["flag"]:
                assert f["flag"] in sp._option_string_actions, (key, f["flag"])
            if f["choices"] and f["kind"] == "choice":
                a = sp._option_string_actions[f["flag"]]
                assert not a.choices or set(f["choices"]) <= set(a.choices)


def test_the_things_that_send_or_lift_a_stop_are_not_runnable():
    for bad in ("send auto", "send resume", "send disarm", "send test", "send bounce", "optout reconsent", "reset", "erase", "import", "ui", "telegram", "init"):
        assert bad not in jobs.REGISTRY
    assert not any(k.startswith(("send run", "send approve")) for k in jobs.REGISTRY)


def test_jobs_module_has_no_mail_code():
    t = (SRC / "jobs.py").read_text()
    assert not re.search(r"smtplib|send_message|sendmail|_issue_ticket|\bsend\.run\(|import send\b|from \. import send", t)


# ---- argument builder
def test_blank_optional_fields_are_left_out_and_values_are_checked():
    assert jobs.build_argv("run", {}, ["a"]) == ["run"]
    assert jobs.build_argv("run", {"dry_run": True, "segment": ["a"], "no_backup": False}, ["a", "b"]) == ["run", "--dry-run", "--segment", "a"]
    assert jobs.build_argv("leads", {"status": "approved", "limit": "5"}) == ["leads", "--status", "approved", "--limit", "5"]
    assert jobs.build_argv("optout add", {"value": "x@y.example", "note": "asked"}) == ["optout", "add", "--note", "asked", "x@y.example"]


@pytest.mark.parametrize("key,vals", [
    ("run", {"segment": ["nope"]}), ("run", {"unknown": 1}), ("run", {"dry_run": "yes"}), ("leads", {"status": "bogus"}), ("leads", {"limit": 0}),
    ("leads", {"limit": "x"}), ("optout add", {"value": "--yes"}), ("optout add", {}), ("optout add", {"value": "a\nb"}), ("optout add", {"value": "x" * 300}),
    ("send auto", {}), ("reset", {}), ("run --yes", {}), ("", {})])
def test_bad_values_are_refused(key, vals):
    with pytest.raises(jobs.JobError):
        jobs.build_argv(key, vals, ["a"])


# ---- through the real panel
FAKE = "import sys, time\nprint('ARGS', *sys.argv[1:])\nprint('SECRET-IS', __import__('os').environ.get('IMAP_PASSWORD', ''))\nif 'run' in sys.argv: time.sleep(30)\n"


@pytest.fixture
def pan(ready, tmp_path, monkeypatch):
    cfg, store = ready
    fake = tmp_path / "fake_runner.py"
    fake.write_text(FAKE)
    monkeypatch.setenv("LEADPROOF_JOB_RUNNER", json.dumps([sys.executable, str(fake)]))
    monkeypatch.setenv("IMAP_PASSWORD", "hunter2-hunter2")
    monkeypatch.setattr(resetops, "default_backup_dir", lambda: tmp_path / "backups")
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cl = Client(srv, state)
    csrf = cl.call("GET", "/api/commands")[1]["csrf"]
    yield cl, csrf, cfg, store, state
    state.jobs.procs and [p.kill() for p in list(state.jobs.procs.values())]
    srv.shutdown(); srv.server_close()


def wait_job(cl, jid, until=("done", "failed", "cancelled", "timed out")):
    for _ in range(100):
        j = cl.call("GET", f"/api/jobs/{jid}")[1]
        if j["status"] in until:
            return j
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_commands_endpoint_lists_the_allowed_commands_and_needs_a_session(pan):
    cl, csrf, *_ = pan
    st, d = cl.call("GET", "/api/commands")
    assert st == 200 and {c["key"] for c in d["commands"]} == set(jobs.REGISTRY)
    assert any(c["key"] == "run" for c in d["commands"])


def test_a_job_runs_with_the_checked_arguments_and_secrets_are_masked(pan):
    cl, csrf, *_ = pan
    assert cl.call("POST", "/api/jobs", {"key": "doctor"})[0] == 403               # no CSRF token
    st, j = cl.call("POST", "/api/jobs", {"key": "leads", "values": {"status": "approved"}}, csrf)
    assert st == 200
    j = wait_job(cl, j["id"])
    assert j["status"] == "done" and j["exit"] == 0
    assert "ARGS leads --status approved" in j["text"]
    assert "hunter2" not in j["text"] and "SECRET-IS ***" in j["text"]


def test_unlisted_and_bad_requests_never_start_a_process(pan):
    cl, csrf, _cfg, _st, state = pan
    for key in ("send auto", "reset", "send resume", "bogus"):
        assert cl.call("POST", "/api/jobs", {"key": key}, csrf)[0] == 400
    assert cl.call("POST", "/api/jobs", {"key": "run", "values": {"segment": ["nope"]}}, csrf)[0] == 409
    assert not state.jobs.jobs


def test_only_one_job_at_a_time_and_a_job_can_be_stopped(pan):
    cl, csrf, *_ = pan
    st, j = cl.call("POST", "/api/jobs", {"key": "run", "values": {"dry_run": True}}, csrf)
    assert st == 200 and j["status"] == "running"
    st, again = cl.call("POST", "/api/jobs", {"key": "doctor"}, csrf)
    assert st == 409 and "another job is running" in again["error"]
    assert cl.call("POST", f"/api/jobs/{j['id']}/cancel", {}, csrf)[0] == 200
    assert wait_job(cl, j["id"])["status"] == "cancelled"
    assert cl.call("POST", "/api/jobs", {"key": "doctor"}, csrf)[0] == 200


def test_a_confirm_command_needs_the_token_and_the_typed_phrase_once(pan):
    cl, csrf, *_ = pan
    assert cl.call("POST", "/api/jobs", {"key": "purge"}, csrf)[0] == 409                  # no phrase
    st, c = cl.call("POST", "/api/jobs/confirm", {"key": "purge"}, csrf)
    assert st == 200 and c["phrase"] == "PURGE" and "purge" in c["shown"]
    assert cl.call("POST", "/api/jobs", {"key": "purge", "token": c["token"], "phrase": "purge now"}, csrf)[0] == 409   # wrong phrase burns the token
    assert cl.call("POST", "/api/jobs", {"key": "purge", "token": c["token"], "phrase": "PURGE"}, csrf)[0] == 409       # single use
    c = cl.call("POST", "/api/jobs/confirm", {"key": "purge"}, csrf)[1]
    st, j = cl.call("POST", "/api/jobs", {"key": "purge", "token": c["token"], "phrase": "PURGE"}, csrf)
    assert st == 200 and wait_job(cl, j["id"])["status"] == "done"
    assert cl.call("POST", "/api/jobs/confirm", {"key": "doctor"}, csrf)[0] == 400         # a safe command has nothing to confirm


def test_jobs_are_not_offered_on_the_lan_panel(ready):
    import http.client
    cfg, store = ready
    srv, state = panel.serve(cfg, port=0, lan=True, pin="123456")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
        c.request("POST", "/login", body="pin=123456", headers={"Content-Type": "application/x-www-form-urlencoded"})
        r = c.getresponse(); r.read()
        cookie = r.getheader("Set-Cookie").split(";")[0]
        for path in ("/api/commands", "/api/home", "/api/jobs"):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
            c.request("GET", path, headers={"Cookie": cookie}); r = c.getresponse(); r.read()
            assert r.status == 403, path
    finally:
        srv.shutdown(); srv.server_close()


def test_a_panel_restart_marks_a_running_job_interrupted(pan):
    cl, csrf, cfg, store, state = pan
    d = Path(cfg.data_dir) / "runtime" / "jobs"
    d.mkdir(parents=True, exist_ok=True)
    (d / "abc123abc123.json").write_text(json.dumps({"id": "abc123abc123", "key": "run", "title": "Find leads", "status": "running", "started": "2026-01-01T00:00:00Z",
                                                     "ended": "", "exit": None, "shown": "leadproof run", "text": "x"}))
    mgr = jobs.JobManager(lambda: cfg)
    assert mgr.jobs["abc123abc123"]["status"] == "interrupted"


# ---- Start fresh
def sent_one(cl, store):
    """Send one of the two ready drafts through the real panel flow (a person's clicks), against the fake SMTP server."""
    csrf = cl.call("GET", "/api/send")[1]["csrf"]
    pick = cl.call("GET", "/api/send/overview")[1]["ready"][0]["draft_id"]
    plan = cl.call("POST", "/api/send/plan", {"drafts": [pick]}, csrf)[1]
    h = cl.call("GET", f"/api/send/batch/{plan['batch']}")[1]["hash"]
    cl.call("POST", "/api/send/approve", {"batch": plan["batch"], "hash": h}, csrf)
    tok = cl.call("POST", "/api/send/confirm", {"batch": plan["batch"]}, csrf)[1]["token"]
    assert cl.call("POST", "/api/send/run", {"batch": plan["batch"], "token": tok, "phrase": "SEND 1"}, csrf)[0] == 200
    for _ in range(100):
        if not cl.call("GET", "/api/send")[1]["job"]["running"]:
            return
        time.sleep(0.1)


@pytest.fixture
def pan_sent(ready, smtp, tmp_path, monkeypatch):
    cfg, store = ready
    cfg["sending"]["window"] = {"timezone": "UTC", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "start": "00:00", "end": "23:59"}
    monkeypatch.setattr(resetops, "default_backup_dir", lambda: tmp_path / "backups")
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cl = Client(srv, state)
    sent_one(cl, store)
    csrf = cl.call("GET", "/api/commands")[1]["csrf"]
    yield cl, csrf, cfg, store, state, tmp_path
    srv.shutdown(); srv.server_close()


def test_sending_writes_the_already_contacted_ledger(pan_sent):
    cl, csrf, cfg, store, state, tmp = pan_sent
    sent = store.db.execute("SELECT to_email FROM sent_log WHERE result='sent'").fetchone()[0]
    assert store.is_contacted(sent) and store.contacted_count() == 1
    assert not store.is_contacted("someone.else@elsewhere.example")


def test_hard_reset_from_the_panel_needs_token_and_phrase_with_the_count_and_keeps_the_ledger(pan_sent):
    cl, csrf, cfg, store, state, tmp = pan_sent
    sent = store.db.execute("SELECT to_email FROM sent_log WHERE result='sent'").fetchone()[0]
    n = store.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    assert cl.call("POST", "/api/reset/plan", {"level": "hard"})[0] == 403                       # no CSRF
    assert cl.call("POST", "/api/reset/plan", {"level": "nope"}, csrf)[0] == 409
    st, p = cl.call("POST", "/api/reset/plan", {"level": "hard"}, csrf)
    assert st == 200 and p["phrase"] == f"HARD RESET {n}" and p["counts"]["sent_log"] == 1
    assert cl.call("POST", "/api/reset/run", {"token": p["token"], "phrase": "HARD RESET"}, csrf)[0] == 409       # wrong phrase burns the token
    assert cl.call("POST", "/api/reset/run", {"token": p["token"], "phrase": p["phrase"]}, csrf)[0] == 409       # single use
    assert store.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == n                                    # nothing happened yet
    p = cl.call("POST", "/api/reset/plan", {"level": "hard"}, csrf)[1]
    st, r = cl.call("POST", "/api/reset/run", {"token": p["token"], "phrase": p["phrase"]}, csrf)
    assert st == 200 and Path(r["backup"]).is_file() and r["contacted_kept"] == 1
    assert store.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0 and store.db.execute("SELECT COUNT(*) FROM sent_log").fetchone()[0] == 0
    assert store.is_contacted(sent) and store.contacted_count() == 1                                              # the memory survived the reset


def test_the_backup_is_a_readable_zip_with_the_database(pan_sent):
    import zipfile
    cl, csrf, cfg, store, state, tmp = pan_sent
    p = cl.call("POST", "/api/reset/plan", {"level": "soft"}, csrf)[1]
    r = cl.call("POST", "/api/reset/run", {"token": p["token"], "phrase": p["phrase"]}, csrf)[1]
    with zipfile.ZipFile(r["backup"]) as z:
        assert "leadproof.db" in z.namelist() and z.testzip() is None


def test_a_hard_reset_is_refused_while_automatic_sending_is_on(pan_sent):
    cl, csrf, cfg, store, state, tmp = pan_sent
    cfg["sending"]["mode"] = "auto"
    assert cl.call("POST", "/api/reset/plan", {"level": "hard"}, csrf)[0] == 409
    cfg["sending"]["mode"] = "manual"


def test_a_lead_found_again_after_a_hard_reset_is_blocked_by_the_gate(pan_sent):
    cl, csrf, cfg, store, state, tmp = pan_sent
    sent = store.db.execute("SELECT to_email FROM sent_log WHERE result='sent'").fetchone()[0]
    p = cl.call("POST", "/api/reset/plan", {"level": "hard"}, csrf)[1]
    cl.call("POST", "/api/reset/run", {"token": p["token"], "phrase": p["phrase"]}, csrf)
    lid = store.add_lead({"email": sent, "domain": sent.split("@")[1], "company": "Found again"}, source="web", email_origin="published")
    res = Gate(store, cfg).evaluate(store.get_lead(lid))
    assert "already_contacted" in [r["rule"] for r in res.reasons]


def test_the_gate_blocks_an_address_in_the_ledger_unless_that_lead_is_the_contacted_one(ready):
    cfg, store = ready
    lead = store.all_leads()[0]
    assert "already_contacted" not in [r["rule"] for r in Gate(store, cfg).evaluate(lead).reasons]
    store.mark_contacted(lead["email"], "test")
    assert "already_contacted" in [r["rule"] for r in Gate(store, cfg).evaluate(lead).reasons]
    store.db.execute("UPDATE leads SET status='contacted' WHERE id=?", (lead["id"],)); store.db.commit()
    assert "already_contacted" not in [r["rule"] for r in Gate(store, cfg).evaluate(store.get_lead(lead["id"])).reasons]


def test_the_ledger_is_keyed_survives_every_reset_level_and_is_erased_with_a_person(ready, tmp_path, monkeypatch):
    cfg, store = ready
    monkeypatch.setattr(resetops, "default_backup_dir", lambda: tmp_path / "b")
    a, b = store.all_leads()[0], store.all_leads()[1]
    store.mark_contacted(a["email"], "test"); store.mark_contacted(b["email"], "test")
    h = store.contacted_hash(a["email"])
    assert h != __import__("leadproof.db", fromlist=["x"]).optout_key("email", a["email"]) and len(h) == 64
    for level in ("reset", "soft", "hard"):
        resetops.execute(cfg, store, level)
        assert store.contacted_count() == 2
    store.erase_lead(a["id"]) if store.get_lead(a["id"]) else None
    store.db.execute("DELETE FROM contacted WHERE key_hash=?", (h,))
    assert store.forget_contacted(b["email"]) and store.contacted_count() == 0


def test_a_database_from_before_2_0_gets_its_ledger_from_the_sent_log(ready):
    cfg, store = ready
    store.db.execute("INSERT INTO sent_log (to_email, sent_at, result) VALUES ('old.person@x.example','2026-01-01T00:00:00Z','sent')")
    store.db.execute("DELETE FROM meta WHERE key='contacted_backfill'")      # what a database made before 2.0.0 looks like
    store.db.commit()
    from leadproof.db import Store
    fresh = Store(cfg.db_path)                       # the next time the database is opened
    assert fresh.is_contacted("Old.Person@X.example") and fresh.contacted_count() == 1


def test_the_command_line_still_refuses_a_hard_reset_without_a_terminal(ready, capsys, monkeypatch):
    from leadproof import cli
    cfg, store = ready
    monkeypatch.setattr(cli, "_open", lambda a: (cfg, store))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    rc = cli.main(["reset", "--hard"])
    assert rc == 2 and "typing" in capsys.readouterr().err
    from leadproof.db import Store
    assert Store(cfg.db_path).db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] > 0


def test_backup_zip_takes_no_folder_from_the_panel():
    assert jobs.REGISTRY["backup zip"]["fields"] == []
    with pytest.raises(jobs.JobError):
        jobs.build_argv("backup zip", {"backup_dir": "/var/www"})


def test_telegram_and_google_push_are_skipped_by_default_in_find_leads():
    f = {x["name"]: x for x in jobs.REGISTRY["run"]["fields"]}
    assert f["no_notify"]["default"] and f["no_backup"]["default"] and f["dry_run"]["default"]


def test_job_output_is_cut_on_disk_and_forgotten_after_a_reset(pan_sent):
    cl, csrf, cfg, store, state, tmp = pan_sent
    j = {"id": "aaaaaaaaaaaa", "key": "leads", "title": "List leads", "status": "done", "started": "2026-01-01T00:00:00Z", "ended": "x", "exit": 0, "shown": "leadproof leads",
         "text": "jane@example.invalid\n" * 5000}
    state.jobs.jobs[j["id"]] = j
    state.jobs._save(j)
    f = Path(cfg.data_dir) / "runtime" / "jobs" / "aaaaaaaaaaaa.json"
    assert f.is_file() and len(json.loads(f.read_text())["text"]) <= 20000
    p = cl.call("POST", "/api/reset/plan", {"level": "soft"}, csrf)[1]
    assert cl.call("POST", "/api/reset/run", {"token": p["token"], "phrase": p["phrase"]}, csrf)[0] == 200
    assert not f.exists() and "aaaaaaaaaaaa" not in state.jobs.jobs


def test_reading_the_gate_never_writes_so_it_cannot_hit_a_locked_database(ready):
    """The Send overview runs the gate while it reads; the gate must not write (a write mid-read fails with 'database is locked')."""
    from leadproof import send
    from leadproof.db import Store
    cfg, store = ready
    other = Store(cfg.db_path)
    cur = store.db.execute("SELECT * FROM drafts")          # an open read, like the panel's, with another connection committing meanwhile
    cur.fetchone()
    other.set_meta("x", "1")
    seen = []
    store.db.set_trace_callback(lambda q: seen.append(q.split()[0].upper()) if q else None)
    send.overview(store, cfg)
    for l in store.all_leads():
        store.is_contacted(l["email"])
    store.db.set_trace_callback(None)
    assert not {"INSERT", "UPDATE", "DELETE", "REPLACE"} & set(seen), seen


def test_two_connections_reading_and_writing_do_not_lock_the_panel_home(pan_sent):
    cl, csrf, cfg, store, state, tmp = pan_sent
    from leadproof.db import Store
    stop = threading.Event()
    errs = []

    def writer():
        s2 = Store(cfg.db_path)
        i = 0
        while not stop.is_set():
            s2.set_meta("noise", i); i += 1
            time.sleep(0.005)
    t = threading.Thread(target=writer); t.start()
    try:
        for _ in range(40):
            st, h = cl.call("GET", "/api/home")
            if st != 200:
                errs.append((st, h))
            st, o = cl.call("GET", "/api/send/overview")
            if st != 200:
                errs.append((st, o))
    finally:
        stop.set(); t.join()
    assert not errs, errs[:2]
