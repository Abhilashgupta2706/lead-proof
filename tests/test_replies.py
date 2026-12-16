"""The Replies screen's data: stored replies, stop suggestions, and who is still waiting. Read-only."""
import datetime as dt

from test_send import ready  # noqa: F401  (fixture)

from leadproof import inbox, replies


def iso(days_ago):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def add_sent(store, lead, days_ago, n=1):
    for i in range(n):
        store.db.execute("INSERT INTO sent_log (batch_id,draft_id,lead_id,to_email,sent_at,message_id,result) VALUES (1,'d',?,?,?,?,'sent')",
                         (lead["id"], lead["email"], iso(days_ago - i), f"<m{i}@x>"))
    store.db.commit()


def test_waiting_list_follows_the_rules(ready):
    cfg, store = ready
    a, b = store.all_leads()[:2]
    inbox.ensure(store)
    add_sent(store, a, 10)                                     # 10 days, no reply: waiting
    add_sent(store, b, 2)                                      # 2 days: too soon
    o = replies.overview(store, cfg)
    assert [w["to"] for w in o["waiting"]] == [a["email"]] and o["waiting"][0]["days"] >= 10
    assert cfg["draft"]["opt_out_line"] in o["waiting"][0]["note"] and cfg["offer"]["postal_address"] in o["waiting"][0]["note"]
    store.db.execute("INSERT INTO inbound (message_id,from_email,to_email,lead_id,kind,status) VALUES ('m1',?,?,?,'reply','new')", (a["email"], a["email"], a["id"]))
    store.db.commit()
    o = replies.overview(store, cfg)
    assert o["waiting"] == [] and o["items"][0]["kind"] == "reply" and o["counts"]["new_replies"] == 1


def test_a_lead_that_has_had_enough_follow_ups_or_opted_out_is_not_waiting(ready):
    cfg, store = ready
    a, b = store.all_leads()[:2]
    add_sent(store, a, 20, n=3)                                # 3 sends = first + 2 follow-ups: done
    add_sent(store, b, 20)
    store.add_optout("email", b["email"], source="test")
    assert replies.overview(store, cfg)["waiting"] == []


def test_the_overview_changes_nothing(ready):
    cfg, store = ready
    before = [store.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("leads", "drafts", "sent_log", "optouts", "send_batches")]
    replies.overview(store, cfg)
    assert before == [store.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("leads", "drafts", "sent_log", "optouts", "send_batches")]
