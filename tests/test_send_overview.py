"""What the Send tab shows: needs-read, ready, blocked, and the sent log. Reading it never sends and never makes a batch."""
import time

from test_send import MON_NOON, ready, smtp  # noqa: F401  (fixtures)
from test_send_ui_only import Client, ui  # noqa: F401  (fixtures)

from leadproof import send


def test_overview_lists_ready_drafts_and_makes_no_batch(ready):
    cfg, store = ready
    o = send.overview(store, cfg)
    assert len(o["ready"]) == 2 and not o["review"] and not o["blocked"] and not o["sent"]
    assert {"draft_id", "to", "subject", "body", "company"} <= set(o["ready"][0])
    assert store.db.execute("SELECT COUNT(*) FROM send_batches").fetchone()[0] == 0


def test_an_unread_ai_draft_is_listed_as_needing_a_read_and_not_ready(ready):
    cfg, store = ready
    did = store.db.execute("SELECT id FROM drafts LIMIT 1").fetchone()[0]
    store.db.execute("UPDATE drafts SET ai=1, reviewed_hash='' WHERE id=?", (did,))
    store.db.commit()
    o = send.overview(store, cfg)
    assert [r["draft_id"] for r in o["review"]] == [did] and len(o["ready"]) == 1


def test_a_draft_that_fails_a_check_is_listed_as_blocked_with_the_reason(ready):
    cfg, store = ready
    did = store.db.execute("SELECT id FROM drafts LIMIT 1").fetchone()[0]
    store.db.execute("UPDATE drafts SET body='hello' WHERE id=?", (did,))
    store.db.commit()
    o = send.overview(store, cfg)
    assert len(o["blocked"]) == 1 and any("opt-out" in r or "postal" in r for r in o["blocked"][0]["reasons"])


def test_plan_can_take_only_the_ticked_drafts(ready):
    cfg, store = ready
    ids = [r["draft_id"] for r in send.overview(store, cfg)["ready"]]
    p = send.plan(store, cfg, only_drafts={ids[0]})
    assert p["count"] == 1 and p["entries"][0]["draft_id"] == ids[0]


def test_sent_log_shows_manual_mode_result_and_subject(ui):
    cl, cfg, store, smtp = ui
    csrf = cl.call("GET", "/api/send")[1]["csrf"]
    o = cl.call("GET", "/api/send/overview")[1]
    pick = o["ready"][0]["draft_id"]
    st, plan = cl.call("POST", "/api/send/plan", {"drafts": [pick]}, csrf)
    assert st == 200 and plan["count"] == 1
    b = plan["batch"]
    h = cl.call("GET", f"/api/send/batch/{b}")[1]["hash"]
    cl.call("POST", "/api/send/approve", {"batch": b, "hash": h}, csrf)
    tok = cl.call("POST", "/api/send/confirm", {"batch": b}, csrf)[1]["token"]
    assert cl.call("POST", "/api/send/run", {"batch": b, "token": tok, "phrase": "SEND 1"}, csrf)[0] == 200
    for _ in range(100):
        if not cl.call("GET", "/api/send")[1]["job"]["running"]:
            break
        time.sleep(0.1)
    o = cl.call("GET", "/api/send/overview")[1]
    assert len(o["sent"]) == 1 and o["sent"][0]["result"] == "sent" and o["sent"][0]["mode"] == "manual" and o["sent"][0]["subject"]
    assert len(o["ready"]) == 1                                  # the other draft is still waiting; Approve and Prepare never sent it
