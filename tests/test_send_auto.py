"""Automatic mode: off by default, needs sending.mode: auto AND a person arming it in the panel. Tested against the loopback fake SMTP server."""
import datetime as dt
import re
import threading
from pathlib import Path

import pytest

from leadproof import panel, send
from leadproof.cli import main
from test_send import MON_NOON, ready, smtp  # noqa: F401  (fixtures)
from test_send_ui_only import Client

SRC = Path(send.__file__).parent
FUTURE = MON_NOON + dt.timedelta(days=3)


def auto_cfg(cfg):
    cfg["sending"].update(mode="auto", enabled=True, auto_max_per_run=10)
    cfg["sending"]["window"] = {"timezone": "UTC", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], "start": "00:00", "end": "23:59"}
    return cfg


def arm(store, cfg, days=1):
    return send._issue_arm(store, cfg, days, now=MON_NOON)


def approve_all(store):
    for l in store.all_leads():
        store.set_status(l["id"], "approved", "test")


def test_manual_is_the_default_and_auto_refuses(ready, smtp):
    cfg, store = ready
    assert cfg["sending"]["mode"] == "manual"
    with pytest.raises(send.SendError, match="manual"):
        send.auto_run(store, cfg)
    with pytest.raises(send.SendError, match="manual"):
        send._issue_arm(store, cfg, 1)
    assert smtp.messages == []


def test_auto_mode_without_arming_sends_nothing(ready, smtp):
    cfg, store = ready
    auto_cfg(cfg); approve_all(store)
    with pytest.raises(send.SendError, match="not armed"):
        send.auto_run(store, cfg)
    assert smtp.messages == []


def test_armed_auto_sends_only_to_approved_leads_and_rechecks_optouts(ready, smtp):
    cfg, store = ready
    auto_cfg(cfg)
    arm(store, cfg)
    r = send.auto_run(store, cfg, now=MON_NOON)
    assert r["sent"] == 0 and "approved" in r["stopped"] and smtp.messages == []          # nobody approved yet
    leads = store.all_leads()
    for l in leads:
        store.set_status(l["id"], "approved", "test")
    store.add_optout("email", leads[0]["email"] or "x@none.example", source="test")      # opt-out lands after approval, before sending
    store.apply_optouts()
    r = send.auto_run(store, cfg, now=MON_NOON, sleep=lambda s: None)
    assert r["auto"] and r["sent"] <= 1 and all(leads[0]["email"] not in rc for rc, _ in smtp.messages)
    assert len(smtp.messages) == r["sent"]
    again = send.auto_run(store, cfg, now=MON_NOON, sleep=lambda s: None)               # nothing left, no repeats
    assert again["sent"] == 0 and len(smtp.messages) == r["sent"]


def test_per_run_limit_kill_switch_window_and_expiry(ready, smtp):
    cfg, store = ready
    auto_cfg(cfg); approve_all(store)
    cfg["sending"]["auto_max_per_run"] = 1
    arm(store, cfg, 1)
    with pytest.raises(send.SendError, match="not armed"):
        send.auto_run(store, cfg, now=FUTURE)                                           # arming expired after a day
    send.kill(store, "test")
    with pytest.raises(send.SendError, match="kill switch"):
        send.auto_run(store, cfg, now=MON_NOON)
    send.resume(store)
    r = send.auto_run(store, cfg, now=MON_NOON, sleep=lambda s: None)
    assert r["sent"] == 1 and len(smtp.messages) == 1
    cfg["sending"]["window"] = {"timezone": "UTC", "days": ["sun"], "start": "00:00", "end": "01:00"}
    with pytest.raises(send.SendError, match="window"):
        send.auto_run(store, cfg, now=MON_NOON)


def test_arming_is_bounded_and_disarm_works(ready):
    cfg, store = ready
    auto_cfg(cfg)
    with pytest.raises(send.SendError):
        send._issue_arm(store, cfg, 0)
    with pytest.raises(send.SendError):
        send._issue_arm(store, cfg, 8)                                                  # auto_max_days is 7
    arm(store, cfg, 7)
    assert send.arm_state(store)
    send.disarm(store)
    assert send.arm_state(store) is None


def test_only_the_panel_can_arm_and_the_cli_cannot(ready):
    for p in SRC.rglob("*.py"):
        if p.name not in ("send.py", "panel.py"):
            assert "_issue_arm" not in p.read_text(), p.name
    cfg, store = ready
    assert main(["--config", str(cfg.root), "send", "auto"]) == 3                        # manual mode: refused, exit 3


def test_panel_arm_needs_csrf_and_the_typed_phrase(ready, smtp):
    cfg, store = ready
    auto_cfg(cfg)
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cl = Client(srv, state)
        csrf = cl.call("GET", "/api/send")[1]["csrf"]
        assert cl.call("POST", "/api/send/arm", {"days": 1, "phrase": "ARM 1 DAYS"})[0] == 403          # no CSRF
        assert cl.call("POST", "/api/send/arm", {"days": 1, "phrase": "yes"}, csrf)[0] == 409           # wrong phrase
        assert send.arm_state(store) is None
        assert cl.call("POST", "/api/send/arm", {"days": 1, "phrase": "ARM 1 DAYS"}, csrf)[0] == 200
        assert send.arm_state(store)
        assert cl.call("GET", "/api/send")[1]["armed"]
        assert cl.call("POST", "/api/send/disarm", {}, csrf)[0] == 200 and send.arm_state(store) is None
    finally:
        srv.shutdown(); srv.server_close()
    assert smtp.messages == []
