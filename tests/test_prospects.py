"""Prospects: businesses kept without a verified quote, ranked below evidenced leads, blocked by the gate
unless the owner clicks 'use anyway' (which waives only the quote rule)."""
import json

import pytest

from leadproof import compliance as comp, draft as draftmod, osm, send as sendmod
from leadproof.runner import run_find

NOMI = json.dumps([{"boundingbox": ["18.4", "18.6", "73.7", "74.0"]}]).encode()
H = {"Content-Type": "application/json"}


def overpass(*els):
    return json.dumps({"elements": [{"type": "node", "id": 100 + i, "tags": t} for i, t in enumerate(els)]}).encode()


@pytest.fixture
def osm_run(cfg, store, fetcher, net):
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50)] = (200, H, overpass(
        {"name": "Quiet Clinic", "amenity": "clinic", "phone": "+00 000 0000", "addr:street": "Example Road", "email": "info@quiet.example"},
        {"name": "Phone Only Clinic", "amenity": "clinic", "phone": "+00 111 1111"},
        {"name": "Social Clinic", "amenity": "clinic", "website": "https://www.facebook.com/socialclinic"},
        {"name": "Casino Clinic", "amenity": "clinic"}))   # excluded by keyword below
    cfg["icp"]["exclude_keywords"] = ["casino"]
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    stats = run_find(cfg, store, fetcher)
    return cfg, store, stats


def by_name(store):
    return {l["company"]: l for l in store.all_leads()}


def test_listings_without_a_website_are_kept_as_prospects(osm_run):
    cfg, store, stats = osm_run
    leads = by_name(store)
    assert set(leads) == {"Quiet Clinic", "Phone Only Clinic", "Social Clinic"} and stats["prospects"] == 3
    q = leads["Quiet Clinic"]
    assert not store.evidence_for(q["id"]) and q["notes"] == "Example Road" and q["email_origin"] == "published"
    assert 0 < q["score"] <= 40 and leads["Phone Only Clinic"]["score"] < q["score"]
    assert q["url"].startswith("https://www.openstreetmap.org/node/")


def test_rerun_does_not_duplicate_prospects(osm_run, fetcher, store):
    cfg, _s, _ = osm_run
    run_find(cfg, store, fetcher, refetch=True)
    assert len(store.all_leads()) == 3


def test_a_prospect_is_blocked_by_the_gate_and_never_planned(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    res = comp.Gate(store, cfg).evaluate(q)
    assert not res.passed and "evidence" in {r["rule"] for r in res.reasons}
    assert draftmod.generate_all(store, cfg)["ready"] == 0
    store.db.execute("INSERT INTO drafts (id,lead_id,subject,body,status,created_at) VALUES ('d1',?, 'Hi','x','ready','2026-12-14T00:00:00.000Z')", (q["id"],))
    store.db.commit()
    assert sendmod.plan(store, cfg)["count"] == 0


def test_use_anyway_waives_only_the_quote_rule(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "test")
    gate = comp.Gate(store, cfg)
    assert gate.evaluate(store.get_lead(q["id"])).passed
    stats = gate.run_all()
    assert stats["passed_manual"] == 1
    assert draftmod.generate_all(store, cfg)["blocked"] == 1                 # blocked until the owner writes the opening line
    d = store.db.execute("SELECT * FROM drafts").fetchone()
    assert "openstreetmap.org/node" in d["body"] and "Sam Example" in d["body"] and draftmod.PLACEHOLDER in d["body"]


def test_waiver_does_not_lift_opt_out_stoplist_or_guessed_email(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "test")
    gate = comp.Gate(store, cfg)
    store.db.execute("UPDATE leads SET email_origin='guess' WHERE id=?", (q["id"],)); store.db.commit()
    assert "guessed_email" in {r["rule"] for r in gate.evaluate(store.get_lead(q["id"])).reasons}
    store.db.execute("UPDATE leads SET email_origin='published' WHERE id=?", (q["id"],)); store.db.commit()
    store.add_optout("domain", "quiet.example")
    assert "opt_out" in {r["rule"] for r in gate.evaluate(store.get_lead(q["id"])).reasons}


def test_waiver_is_tied_to_the_address_and_reset_by_reconsent(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "test")
    store.db.execute("UPDATE leads SET email='other@quiet.example' WHERE id=?", (q["id"],)); store.db.commit()
    assert not comp.Gate(store, cfg).evaluate(store.get_lead(q["id"])).passed       # address changed after the owner's click
    store.set_manual_use(q["id"], True, "test")
    store.add_optout("domain", "quiet.example")
    store.reconsent("domain", "quiet.example", "owner confirmed in writing")
    assert store.get_lead(q["id"])["manual_use"] == 0


def test_manual_use_has_one_writer(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    with pytest.raises(ValueError):
        store.update_fields(q["id"], {}, manual_use=1)
    from leadproof import exchange
    assert "manual_use" not in exchange.LEAD_COLS


def test_draft_with_a_quote_still_needs_the_quote_for_a_waived_lead(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "test")
    store.add_evidence(q["id"], "our website is slow", q["url"], "h", signal="slow-site", verified=1)
    r = comp.Gate(store, cfg).check_draft(store.get_lead(q["id"]), "Hello", "Sam Example")
    assert "quote" in {x["rule"] for x in r.reasons}


def test_only_the_panel_route_calls_set_manual_use():
    import pathlib, re
    src = pathlib.Path(__file__).resolve().parents[1] / "src"
    callers = {p.name for p in src.rglob("*.py") if re.search(r"\.set_manual_use\(", p.read_text(encoding="utf-8"))}
    assert callers == {"panel.py"}


def test_a_task_that_failed_three_times_is_retried_by_refetch_and_after_the_stale_period(cfg, store, fetcher, net):
    """A map query that timed out three times was stuck for ever, so the upgrade showed no prospects on an old database."""
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    url = osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50)
    net.pages[url] = (504, H, b"")
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    for _ in range(4):
        run_find(cfg, store, fetcher)
    assert net.calls.count(url) == 6                      # three runs, each trying the server twice (two rounds); the cap still holds between runs
    net.pages[url] = (200, H, overpass({"name": "Quiet Clinic", "amenity": "clinic"}))
    assert run_find(cfg, store, fetcher, refetch=True)["prospects"] == 1

    store.db.execute("UPDATE tasks SET state='pending', attempts=3, done_at='' WHERE state='done'")   # as older versions left them
    store.db.commit()
    before = net.calls.count(url)
    run_find(cfg, store, fetcher)
    assert net.calls.count(url) == before + 1


def test_search_for_the_chosen_segment_runs_before_an_old_page_queue(cfg, store, fetcher, net):
    """A page cap of 1 used to be spent on whatever old page task came first; the map search must go first and only the chosen segment runs."""
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    cfg["segments"] = [{"name": "firms", "keywords": ["clinic"], "sources": [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]},
                       {"name": "other", "keywords": ["clinic"], "sources": [{"type": "web", "urls": ["https://old.example/"]}]}]
    store.enqueue("web", "other|https://old.example/", {"type": "web", "url": "https://old.example/", "segment": "other"})
    store.enqueue("osm", "firms|osm_geo:Sampletown#amenity=clinic", {"type": "osm_geo", "place": "Sampletown", "tags": ["amenity=clinic"], "n": 5, "segment": "firms"})
    cfg["budget"]["max_pages_per_run"] = 1
    run_find(cfg, store, fetcher, only_segments={"firms"})
    assert any("nominatim" in c for c in net.calls) and not any("old.example" in c for c in net.calls)


def test_a_run_says_which_fetch_failed_and_why(cfg, store, fetcher, net):
    cfg["sources"] = [{"type": "osm", "places": ["Nowhereville"], "tags": ["amenity=clinic"]}]
    net.pages[osm.nominatim_url("Nowhereville")] = (200, H, b"[]")
    stats = run_find(cfg, store, fetcher)
    assert stats["errors"] == 1 and "place not found" in stats["failures"][0]["error"] and "osm_geo" in stats["failures"][0]["target"]


def test_overpass_falls_back_to_the_next_server(cfg, store, fetcher, net):
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    first, second = osm.DEFAULT_SERVERS[:2]
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=first)] = (502, H, b"")
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=second)] = (200, H, overpass({"name": "Quiet Clinic", "amenity": "clinic"}))
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    stats = run_find(cfg, store, fetcher)
    assert stats["prospects"] == 1 and stats["errors"] == 0 and "notice" not in stats


def test_overpass_servers_come_from_the_config_and_a_total_failure_says_so(cfg, store, fetcher, net):
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    mine = "https://overpass.mine.example/api/interpreter"
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=mine)] = (502, H, b"")
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"], "overpass_servers": [mine, "http://insecure.example/x"]}]
    stats = run_find(cfg, store, fetcher)
    assert stats["errors"] == 1 and "overpass.mine.example: HTTP 502" in stats["failures"][0]["error"]
    assert "every server" in stats["notice"] and not any("insecure.example" in c for c in net.calls)
    assert not any(srv.split("/")[2] in c for c in net.calls for srv in osm.DEFAULT_SERVERS if "private.coffee" in c)


def test_run_reports_progress_lines_and_stays_silent_without_a_callback(cfg, store, fetcher, net):
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50)] = (200, H, overpass({"name": "Quiet Clinic", "amenity": "clinic"}))
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    lines = []
    run_find(cfg, store, fetcher, progress=lines.append)
    text = "\n".join(lines)
    assert "Starting" in text and "Searching map" in text and "Fetching done" in text
    assert run_find(cfg, store, fetcher)["errors"] == 0   # no callback: still works


def test_cli_run_prints_progress_on_stderr_and_json_on_stdout(cfg, store, fetcher, net, capsys, monkeypatch):
    from leadproof import cli
    def fake(cfg_, store_, **kw):
        kw["progress"]("  hello progress") if kw.get("progress") else None
        return {"ok": True}
    monkeypatch.setattr(cli, "run_find", fake, raising=False)
    root = str(cfg.root) if hasattr(cfg, "root") else str(cfg.data_dir.parent)
    store.close()
    cli.main(["-c", root, "run"])
    out, err = capsys.readouterr()
    assert "hello progress" in err and "hello progress" not in out and json.loads(out)["ok"] is True
    cli.main(["-c", root, "run", "--quiet"])
    out, err = capsys.readouterr()
    assert "hello progress" not in err and json.loads(out)["ok"] is True


@pytest.mark.parametrize("body", [b"", b"<html>busy</html>", b'{"version": 0.6}', b'{"elements": [], "remark": "runtime error: Query timed out"}'])
def test_overpass_200_with_a_useless_body_falls_through_to_the_next_server(cfg, store, fetcher, net, body):
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    first, second = osm.DEFAULT_SERVERS[:2]
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=first)] = (200, H, body)
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=second)] = (200, H, overpass({"name": "Quiet Clinic", "amenity": "clinic"}))
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    stats = run_find(cfg, store, fetcher)
    assert stats["prospects"] == 1 and stats["errors"] == 0


def test_overpass_all_useless_bodies_are_reported_with_the_start_of_the_body(cfg, store, fetcher, net):
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    for srv in osm.DEFAULT_SERVERS:
        net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=srv)] = (200, H, b"<html>busy</html>")
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    stats = run_find(cfg, store, fetcher)
    assert stats["errors"] == 1 and "not JSON (starts: <html>busy</html>)" in stats["failures"][0]["error"]


def test_overpass_answer_with_old_data_is_skipped_for_the_next_server(cfg, store, fetcher, net):
    net.pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    first, second = osm.DEFAULT_SERVERS[:2]
    old = json.dumps({"osm3s": {"timestamp_osm_base": "2022-01-29T00:00:00Z"}, "elements": [{"type": "node", "id": 1, "tags": {"name": "Old Clinic", "amenity": "clinic"}}]}).encode()
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=first)] = (200, H, old)
    net.pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50, server=second)] = (200, H, overpass({"name": "Quiet Clinic", "amenity": "clinic"}))
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    run_find(cfg, store, fetcher)
    assert set(by_name(store)) == {"Quiet Clinic"}


def _approved_waived(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    store.set_manual_use(q["id"], True, "test")
    comp.Gate(store, cfg).run_all()
    store.set_status(q["id"], "approved", "panel")           # what the panel's Approve does
    return cfg, store, q


def test_approved_use_anyway_lead_gets_a_placeholder_draft(osm_run):
    cfg, store, q = _approved_waived(osm_run)
    assert draftmod.generate_all(store, cfg)["blocked"] == 1
    d = store.db.execute("SELECT * FROM drafts").fetchone()
    assert draftmod.PLACEHOLDER in d["body"] and d["status"] == "blocked"
    assert "placeholder" in d["gate"] and "Sam Example" in d["body"]
    assert sendmod.plan(store, cfg)["count"] == 0                     # never plannable while the slot is open
    assert draftmod.generate_all(store, cfg)["skipped"] >= 1           # regenerating never overwrites


def test_opening_line_fills_slot_and_makes_draft_ready(osm_run):
    cfg, store, q = _approved_waived(osm_run)
    draftmod.generate_all(store, cfg)
    gate = comp.Gate(store, cfg)
    for bad in ("short", "see https://x.example for more info", "[[x]] a long enough line here", "a" * 500):
        with pytest.raises(ValueError):
            draftmod.set_opening(store, gate, q["id"], bad)
    r = draftmod.set_opening(store, gate, q["id"], "I run a small studio in Pune and noticed your clinic is not online yet.")
    assert r["passed"]
    d = store.db.execute("SELECT * FROM drafts").fetchone()
    assert d["status"] == "ready" and "[[" not in d["body"] and "small studio in Pune" in d["body"]
    assert sendmod.plan(store, cfg)["count"] == 1


def test_placeholder_detection_resists_tricks_and_applies_to_every_lead(osm_run):
    cfg, store, q = _approved_waived(osm_run)
    for t in ("[[X]]", "[​[x]​]", "［［x］］", "[\n[ x ]\n]"):
        assert draftmod.has_placeholder(t), t
    r = comp.Gate(store, cfg).check_draft(store.get_lead(q["id"]), "Hello", "Sam Example [[WRITE]]")
    assert "placeholder" in {x["rule"] for x in r.reasons}


def test_no_quote_draft_needs_a_use_anyway_pick(osm_run):
    cfg, store, _ = osm_run
    q = by_name(store)["Quiet Clinic"]
    with pytest.raises(ValueError):
        draftmod.render(cfg, store.get_lead(q["id"]), None)


def test_only_the_panel_route_fills_the_opening():
    import pathlib, re
    src = pathlib.Path(__file__).resolve().parents[1] / "src"
    callers = {p.name for p in src.rglob("*.py") if re.search(r"\bset_opening\(", p.read_text(encoding="utf-8")) and p.name != "draft.py"}
    assert callers == {"panel.py"}


def test_second_panel_cannot_share_the_port(osm_run):
    cfg, store, _ = osm_run
    from leadproof import panel
    srv, _st = panel.serve(cfg, port=0)
    port = srv.server_address[1]
    try:
        with pytest.raises(SystemExit, match="older panel"):
            panel.serve(cfg, port=port)
    finally:
        srv.server_close()
