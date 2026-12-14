"""AI writes the subject and paragraph when a person approves a lead; the engine wraps it, the gate checks it, and sending waits for a person to read it."""
import json
import pytest

from leadproof import ai, compliance as comp, draft as draftmod, send as sendmod
from leadproof.db import draft_reviewed
from test_prospects import osm_run, by_name  # noqa: F401  (fixture)


def reply(subject="A quick hello from a Pune web studio", para="I build simple, fast websites for small clinics. If that could be useful, a short reply is welcome."):
    return {"content": [{"type": "text", "text": f"SUBJECT: {subject}\nPARAGRAPH: {para}"}]}


@pytest.fixture
def approved(osm_run, monkeypatch):
    cfg, store, _ = osm_run
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg["ai"]["provider"] = "anthropic"
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "test")
    comp.Gate(store, cfg).run_all()
    store.set_status(q["id"], "approved", "panel")
    return cfg, store, q


def tr(out, seen=None):
    def f(url, headers, payload):
        if seen is not None:
            seen.append(payload)
        return out
    return f


def test_ai_writes_subject_and_body_and_send_waits_for_a_person(approved):
    cfg, store, q = approved
    seen = []
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply(), seen))
    assert r["ai"] and r["passed"]
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert d["ai"] == 1 and d["subject"] == "A quick hello from a Pune web studio"
    assert "simple, fast websites" in d["body"] and "[[" not in d["body"] and "Sam Example" in d["body"] and "openstreetmap.org/node" in d["body"]
    assert not draft_reviewed(d)
    p = sendmod.plan(store, cfg)
    assert p["count"] == 0 and "not yet read" in str(p["skipped"])
    # the prompt carries business facts only: no person name, email or phone
    prompt = json.dumps(seen[0])
    assert "Quiet Clinic" in prompt and "quiet.example" not in prompt and "info@" not in prompt and "+00" not in prompt


def test_reading_it_unlocks_send_and_any_change_locks_it_again(approved):
    cfg, store, q = approved
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    store.mark_reviewed(d["id"])
    assert sendmod.plan(store, cfg)["count"] == 1
    store.db.execute("UPDATE drafts SET body=body||' x' WHERE id=?", (d["id"],)); store.db.commit()       # text changed behind the reviewed mark
    assert sendmod.plan(store, cfg)["count"] == 0


def test_person_edit_is_gated_and_marks_the_new_text_read(approved):
    cfg, store, q = approved
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    row = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    out = draftmod.edit_draft(store, cfg, row["id"], "My own subject", row["body"].replace("simple, fast", "plain, quick"))
    assert out["passed"] and draft_reviewed(store.db.execute("SELECT * FROM drafts WHERE id=?", (row["id"],)).fetchone())
    bad = draftmod.edit_draft(store, cfg, row["id"], "Hi", "No opt out here, Sam Example")          # lost the address and opt-out line
    assert not bad["passed"] and any(x["rule"] in ("opt_out_line", "postal_address") for x in bad["reasons"])
    assert store.db.execute("SELECT status FROM drafts WHERE id=?", (row["id"],)).fetchone()[0] == "blocked"


@pytest.mark.parametrize("bad", [
    reply(para="See https://example.com for more about us and what we build for clinics."),
    reply(para="I noticed your clinic could use a better website so I wrote this note to you."),
    reply(para="We build sites [[for you]] and small clinics in many places around town."),
    reply(para="We have helped 120 clinics grow their bookings by a lot over the years."),
    reply(para="We make websites for small clinics.​ Reply if useful."),
    reply(subject="Re: our call", para="We build websites for small clinics. A short reply is welcome."),
    reply(subject="URGENT offer", para="We build websites for small clinics. A short reply is welcome."),
    {"content": [{"type": "text", "text": "Here is an email for you."}]},
])
def test_unsafe_model_output_is_discarded_and_the_template_is_used(approved, bad):
    cfg, store, q = approved
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(bad))
    assert not r["ai"] and r["error"]
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert d["ai"] == 0 and draftmod.PLACEHOLDER in d["body"] and d["status"] == "blocked"


def test_sender_block_and_opt_out_cannot_be_repeated_by_the_model(approved):
    cfg, store, q = approved
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply(para="Sam Example builds websites for small clinics. A reply is welcome.")))
    assert not r["ai"] and "sender block" in r["error"]


def test_no_key_or_agent_provider_gives_a_clear_reason_and_the_plain_template(approved):
    cfg, store, q = approved
    cfg["ai"]["provider"] = "agent"
    r = draftmod.write_with_ai(store, cfg, q["id"])
    assert not r["ai"] and "agent" in r["error"]
    cfg["ai"]["provider"] = "anthropic"
    store.db.execute("DELETE FROM drafts"); store.db.commit()
    import os
    os.environ.pop("ANTHROPIC_API_KEY", None)
    cfg.root  # noqa
    r = draftmod.write_with_ai(store, cfg, q["id"])
    assert not r["ai"] and "ANTHROPIC_API_KEY" in r["error"]


def test_existing_draft_is_kept_unless_forced_and_a_new_one_supersedes(approved):
    cfg, store, q = approved
    first = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    again = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply("Another subject here")))
    assert again["kept"] and again["draft"] == first["draft"]
    new = draftmod.write_with_ai(store, cfg, q["id"], force=True, transport=tr(reply("Another subject here")))
    assert new["draft"] != first["draft"]
    assert store.db.execute("SELECT status FROM drafts WHERE id=?", (first["draft"],)).fetchone()[0] == "superseded"
    assert not draft_reviewed(store.db.execute("SELECT * FROM drafts WHERE id=?", (new["draft"],)).fetchone())


def test_ai_is_not_called_for_blocked_leads(osm_run, monkeypatch):
    cfg, store, _ = osm_run
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    cfg["ai"]["provider"] = "anthropic"
    q = by_name(store)["Quiet Clinic"]                                   # no Use anyway: the gate blocks it
    with pytest.raises(ValueError):
        draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    store.set_manual_use(q["id"], True, "t"); store.add_optout("domain", "quiet.example")
    with pytest.raises(ValueError):
        draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))


def test_only_panel_paths_mark_a_draft_as_read():
    import pathlib, re
    src = pathlib.Path(__file__).resolve().parents[1] / "src"
    callers = {p.name for p in src.rglob("*.py") if re.search(r"\.mark_reviewed\(", p.read_text(encoding="utf-8"))}
    assert callers == {"panel.py", "draft.py"}
    writers = {p.name for p in src.rglob("*.py") if re.search(r"reviewed_hash\s*=", p.read_text(encoding="utf-8"))}
    assert writers == {"db.py"}


def test_draft_provider_overrides_only_the_draft_call(osm_run, monkeypatch):
    cfg, store, _ = osm_run
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    cfg["ai"].update(provider="agent", draft_provider="anthropic", draft_model="claude-haiku-5-5")
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "t"); comp.Gate(store, cfg).run_all()
    seen = []
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply(), seen))
    assert r["ai"] and seen[0]["model"] == "claude-haiku-5-5"
    assert cfg["ai"]["provider"] == "agent"                     # judging stays on the free provider
    from leadproof import config as cfgmod
    cfg["ai"]["draft_provider"] = "nonsense"
    assert any("draft_provider" in e for e in cfgmod.validate(cfg))


def test_signature_lists_each_line_once_and_names_the_source_plainly(approved):
    cfg, store, q = approved
    cfg["offer"]["sender_company"] = cfg["offer"]["sender_name"]                    # trading name equal to the name
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    body = store.db.execute("SELECT body FROM drafts WHERE id=?", (r["draft"],)).fetchone()[0]
    assert body.count("Sam Example") == 1
    assert "on OpenStreetMap, a public map (https://www.openstreetmap.org/node/" in body
    assert draftmod.sender_block({"sender_name": "A", "sender_company": "B", "postal_address": "C"}) == "A\nB\nC"
    assert draftmod.sender_block({"sender_name": "A", "sender_company": "", "postal_address": "C"}) == "A\nC"


def test_template_fallback_says_why_and_the_card_reasons_are_live(approved):
    cfg, store, q = approved
    cfg["ai"]["provider"] = "agent"
    r = draftmod.write_with_ai(store, cfg, q["id"])
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert "AI did not write this" in d["note"] and "agent" in d["note"]
    from leadproof import panel
    v = panel._draft_view(store, q["id"], cfg)
    assert v["note"] == d["note"] and any(x.startswith("placeholder") for x in v["reasons"])
    cfg["offer"]["postal_address"] = "Somewhere Else 9"                              # config changed after the draft was made
    assert any(x.startswith("postal_address") for x in panel._draft_view(store, q["id"], cfg)["reasons"])


def test_panel_rereads_a_changed_config_file(tmp_path):
    from leadproof import config as cfgmod, panel
    (tmp_path / cfgmod.CONFIG_NAME).write_text("offer:\n  postal_address: 'Old Road 1'\n", encoding="utf-8")
    cfg = cfgmod.load(tmp_path, strict=False)
    st = panel.PanelState(cfg)
    assert st.cfg["offer"]["postal_address"] == "Old Road 1"
    import os, time
    p = tmp_path / cfgmod.CONFIG_NAME
    p.write_text("offer:\n  postal_address: 'New Road 2'\n", encoding="utf-8")
    os.utime(p, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
    assert st.cfg["offer"]["postal_address"] == "New Road 2"


def test_stale_closing_frame_is_refreshed_after_the_address_changes(approved):
    cfg, store, q = approved
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    store.mark_reviewed(r["draft"])
    cfg["offer"]["postal_address"] = "1 Example Street, Sampletown, 000000 411033"      # the longer address you set later
    cfg["draft"]["opt_out_line"] = 'Reply "stop" and I will not write again.'
    from leadproof import panel
    assert any(x.startswith("postal_address") for x in panel._draft_view(store, q["id"], cfg)["reasons"])
    out = draftmod.reframe_draft(store, cfg, r["draft"])
    row = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert out["passed"] and row["status"] == "ready" and row["body"].endswith('Reply "stop" and I will not write again.')
    assert "simple, fast websites" in row["body"] and row["body"].count("Sam Example") == 1
    assert not draft_reviewed(row)                                                       # text changed: read it again


def test_reframe_refuses_when_the_ending_was_edited(approved):
    cfg, store, q = approved
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    draftmod.edit_draft(store, cfg, r["draft"], "Hi", store.db.execute("SELECT body FROM drafts WHERE id=?", (r["draft"],)).fetchone()[0] + "\n\nPS: call me")
    with pytest.raises(ValueError, match="cannot tell"):
        draftmod.reframe_draft(store, cfg, r["draft"])


def test_saving_an_edit_rebuilds_the_closing_lines_from_the_current_config(approved):
    cfg, store, q = approved
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    old = store.db.execute("SELECT body FROM drafts WHERE id=?", (r["draft"],)).fetchone()[0]
    cfg["offer"]["postal_address"] = "1 Example Street, Sampletown, 000000 411033"
    mine = old.replace("I build simple, fast websites for small clinics.", "I'm a Pune developer and my own words go here.")
    out = draftmod.edit_draft(store, cfg, r["draft"], "My subject", mine)             # the box still holds the OLD address
    row = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert out["passed"] and "000000 411033" in row["body"] and "my own words go here" in row["body"]


def test_a_lead_without_an_email_never_gets_an_email_draft(osm_run, monkeypatch):
    cfg, store, _ = osm_run
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    cfg["ai"]["provider"] = "anthropic"
    q = by_name(store)["Phone Only Clinic"]                              # phone only
    store.set_manual_use(q["id"], True, "t"); comp.Gate(store, cfg).run_all()
    store.set_status(q["id"], "approved", "panel")
    with pytest.raises(draftmod.NoEmail):
        draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    assert draftmod.generate_all(store, cfg)["ready"] == 0
    assert store.db.execute("SELECT COUNT(*) FROM drafts WHERE lead_id=?", (q["id"],)).fetchone()[0] == 0
    from leadproof import panel
    store.db.execute("INSERT INTO drafts (id,lead_id,subject,body,status,created_at) VALUES ('d9',?, 'x','y','blocked','2026-12-14T00:00:00.000Z')", (q["id"],))
    store.db.commit()
    assert panel._draft_view(store, q["id"], cfg) is None                # an old stray draft is not shown either


def test_postal_address_reason_says_what_it_expects(approved):
    cfg, store, q = approved
    cfg["offer"]["postal_address"] = "Pune, MH, India 411033"
    cfg["offer"]["sender_company"] = ""
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    body = store.db.execute("SELECT body FROM drafts WHERE id=?", (r["draft"],)).fetchone()[0]
    assert r["passed"] and "Pune, MH, India 411033" in body                      # a brand-new draft carries the full address
    cfg["offer"]["postal_address"] = "Other Road 5"
    res = comp.Gate(store, cfg).check_draft(store.get_lead(q["id"]), "S", body)
    assert any("it expects: Other Road 5" in x["detail"] for x in res.reasons if x["rule"] == "postal_address")
