import json

import pytest

from leadproof import compliance as comp, draft as draftmod, report
from leadproof.runner import run_find


def run(cfg, store, fetcher):
    return run_find(cfg, store, fetcher)


def test_dry_run_fetches_nothing(cfg, store, net):
    from leadproof.fetch import Fetcher
    s = run_find(cfg, store, Fetcher(delay=0, transport=net), dry_run=True)
    assert s["planned_fetches"] == 4 and s["model_calls"] == 0 and net.calls == []


def test_end_to_end_only_evidenced_leads_survive(cfg, store, fetcher):
    stats = run(cfg, store, fetcher)
    assert stats["new_leads"] == 2
    assert stats["dropped_no_evidence"] == 1          # the calm page had no signal
    leads = {l["domain"]: l for l in store.all_leads()}
    assert set(leads) == {"clinic-one.example", "clinic-two.example"}
    one = leads["clinic-one.example"]
    assert one["company"] == "Sunrise Clinic" and one["email"] == "info@clinic-one.example" and one["email_origin"] == "published"
    e = store.evidence_for(one["id"])
    assert e[0]["verified"] == 1 and e[0]["source_url"] == "https://clinic-one.example/about"
    assert "website is slow" in e[0]["quote"]
    assert one["score"] > 0 and json.loads(one["score_detail"])[0]["evidence_id"]


def test_prompt_injection_in_page_is_just_text(cfg, store, fetcher):
    run(cfg, store, fetcher)
    for e in store.db.execute("SELECT quote FROM evidence"):
        assert "ignore previous" not in e["quote"]   # script content is stripped, never executed or followed


def test_gate_role_vs_personal_address(cfg, store, fetcher):
    run(cfg, store, fetcher)
    gate = comp.Gate(store, cfg)
    by = {l["domain"]: l for l in store.all_leads()}
    assert gate.evaluate(by["clinic-one.example"]).passed                   # info@ is a role address
    res = gate.evaluate(by["clinic-two.example"])                           # jane.doe@ is personal -> review
    assert not res.passed and res.reasons[0]["rule"] == "personal_email"
    store.db.execute("UPDATE leads SET reviewed=1 WHERE domain='clinic-two.example'"); store.db.commit()
    assert gate.evaluate(store.get_lead(by["clinic-two.example"]["id"])).passed


def test_guessed_email_never_passes(cfg, store, fetcher):
    run(cfg, store, fetcher)
    l = store.all_leads()[0]
    store.db.execute("UPDATE leads SET email_origin='guess' WHERE id=?", (l["id"],)); store.db.commit()
    r = comp.Gate(store, cfg).evaluate(store.get_lead(l["id"]))
    assert "guessed_email" in [x["rule"] for x in r.reasons]


def test_opt_out_blocks_gate_and_future_ingest(cfg, store, fetcher):
    run(cfg, store, fetcher)
    store.add_optout("domain", "clinic-one.example")
    assert store.apply_optouts() == 1
    r = comp.Gate(store, cfg).evaluate(store.get_lead(store.db.execute("SELECT id FROM leads WHERE domain='clinic-one.example'").fetchone()[0]))
    assert [x["rule"] for x in r.reasons][0] == "opt_out"
    store.db.execute("DELETE FROM tasks"); store.db.commit()
    s2 = run(cfg, store, fetcher)
    assert s2["opted_out_skipped"] >= 1


def test_exclude_keywords_drop_and_log(cfg, store, net, fetcher):
    net.pages["https://clinic-two.example/"] = (200, {"Content-Type": "text/html"},
        b"<title>Two Clinic</title><p>We run a casino and are looking for a web developer.</p>")
    s = run(cfg, store, fetcher)
    assert s["excluded"] == 1
    assert store.db.execute("SELECT COUNT(*) FROM provenance WHERE action='excluded'").fetchone()[0] == 1
    assert "clinic-two.example" not in {l["domain"] for l in store.all_leads()}


def test_robots_blocked_page_is_skipped_and_logged(cfg, store, net, fetcher):
    net.pages["https://clinic-one.example/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /about\n")
    s = run(cfg, store, fetcher)
    assert s["blocked"] == 1
    assert "clinic-one.example" not in {l["domain"] for l in store.all_leads()}


def test_page_cap_and_resume(cfg, store, fetcher, net):
    cfg["budget"]["max_pages_per_run"] = 1
    s1 = run(cfg, store, fetcher)
    assert s1["pages"] == 1
    cfg["budget"]["max_pages_per_run"] = 10
    s2 = run(cfg, store, fetcher)
    assert s2["pages"] == 2           # the two page reads left (the search lookup does not count as a page), nothing refetched
    assert store.get_meta("last_success")


def test_report_numbers(cfg, store, fetcher):
    run(cfg, store, fetcher)
    r = report.build(store)
    assert r["leads_total"] == 2 and r["with_verified_evidence"] == 2 and r["evidenced_pct"] == 100.0 and not r["stale"]


def test_drafts_pass_and_fail_the_gate(cfg, store, fetcher):
    run(cfg, store, fetcher)
    s = draftmod.generate_all(store, cfg)
    assert s["ready"] == 1                                    # only the role-address lead is gated
    d = store.db.execute("SELECT * FROM drafts").fetchone()
    assert "website is slow" in d["body"] and "https://clinic-one.example/about" in d["body"] and "stop" in d["body"]
    gate = comp.Gate(store, cfg)
    lead = store.get_lead(d["lead_id"])
    bad = gate.check_draft(lead, "Re: our chat", "Hello, we love you. Sam Example")
    rules = {r["rule"] for r in bad.reasons}
    assert {"quote", "opt_out_line", "postal_address", "deceptive_subject", "source_disclosure"} <= rules


def test_draft_blocked_without_email_channel(cfg, store, fetcher):
    run(cfg, store, fetcher)
    lead = store.get_lead(store.db.execute("SELECT id FROM leads WHERE domain='clinic-one.example'").fetchone()[0])
    store.db.execute("UPDATE leads SET email='', email_origin='none' WHERE id=?", (lead["id"],)); store.db.commit()
    r = comp.Gate(store, cfg).check_draft(store.get_lead(lead["id"]), "Hello", "x")
    assert "channel" in {x["rule"] for x in r.reasons}


@pytest.mark.parametrize("country,pack", [("DE", "gdpr"), ("US", "can-spam"), ("CA", "casl"), ("IN", "dpdp")])
def test_region_packs_are_added_automatically(cfg, store, fetcher, country, pack):
    run(cfg, store, fetcher)
    l = store.all_leads()[0]
    store.db.execute("UPDATE leads SET country=? WHERE id=?", (country, l["id"])); store.db.commit()
    assert pack in comp.Gate(store, cfg).packs_for(store.get_lead(l["id"]))


def test_casl_pack_requires_published_email(cfg):
    r = comp.effective_rules(["casl"], {"personal_email": "allow", "retention_days": 365})
    assert r["require_published_email"] and r["max_retention_days"] == 90


def test_every_pack_loads_and_is_marked_not_legal_advice():
    for p in comp.PACK_IDS:
        pk = comp.load_pack(p)
        assert pk["not_legal_advice"] is True and pk["reviewed"]


def test_retention_purge(cfg, store, fetcher):
    run(cfg, store, fetcher)
    store.db.execute("UPDATE leads SET updated_at='2020-01-01T00:00:00.000000Z'"); store.db.commit()
    assert store.purge_expired(90, cfg.snapshot_dir) == 2
    assert store.all_leads() == []
    assert list(cfg.snapshot_dir.glob("*.txt")) == []


def test_finished_pages_are_refetched_when_stale_or_forced(cfg, store, fetcher, net):
    s1 = run(cfg, store, fetcher)
    assert s1["pages"] == 3
    assert run(cfg, store, fetcher)["pages"] == 0                 # nothing stale yet
    assert run_find(cfg, store, fetcher, refetch=True)["pages"] == 3
    store.db.execute("UPDATE tasks SET done_at='2020-01-01T00:00:00.000000Z'"); store.db.commit()
    s3 = run(cfg, store, fetcher)
    assert s3["requeued"] == 4 and s3["pages"] == 3
    assert len(store.all_leads()) == 2                             # same leads, evidence not duplicated
    assert store.db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 2
