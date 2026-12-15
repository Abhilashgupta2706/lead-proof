"""robots.txt that cannot be read, the source named in plain drafts, and where a map address came from."""
import json

import pytest

from leadproof import compliance as comp
from leadproof import draft as draftmod
from leadproof.db import Store
from leadproof.fetch import Blocked, Fetcher, classify_fetch_error
from leadproof.runner import upsert_lead

PAGE = (200, {"Content-Type": "text/html"}, b"<p>fine page text here</p>")


@pytest.mark.parametrize("status,kind", [(500, "http_500"), (503, "http_503"), (429, "http_429")])
def test_a_server_error_on_robots_stops_the_fetch(net, status, kind):
    net.pages["https://e.example/robots.txt"] = (status, {}, b"")
    net.pages["https://e.example/ok"] = PAGE
    f = Fetcher(delay=0, transport=net, sleep=lambda s: None)
    for _ in range(2):
        with pytest.raises(RuntimeError) as e:
            f.get("https://e.example/ok")
        assert not isinstance(e.value, Blocked) and classify_fetch_error(str(e.value)) == kind
    assert net.calls == ["https://e.example/robots.txt"]      # asked once, the page never


def test_an_unreachable_robots_keeps_its_real_reason():
    def down(url, headers, timeout):
        raise TimeoutError()
    f = Fetcher(delay=0, transport=down, sleep=lambda s: None)
    with pytest.raises(RuntimeError) as e:
        f.get("https://t.example/")
    assert classify_fetch_error(str(e.value)) == "timeout"


def lead(store, **kw):
    c = {"email": "a@biz.example", "email_origin": "provided", "domain": "biz.example", "company": "Biz",
         "url": "https://biz.example/", "source": "osm", **kw}
    cfg = {"compliance": {"default_country": ""}, "budget": {"max_new_leads_per_run": 99}}
    return store.get_lead(upsert_lead(store, cfg, c, {"new_leads": 0, "new_listings": 0, "duplicates": 0, "capped": 0}))


def test_the_plain_draft_names_the_source_it_links_to():
    on_map = {"source": "osm", "url": "https://www.openstreetmap.org/node/1"}
    own_site = {"source": "osm", "url": "https://biz.example/"}
    assert draftmod.source_name(on_map) == "OpenStreetMap, a public map"
    assert draftmod.source_name(own_site) == "OpenStreetMap, a public map that lists your website"


def test_the_gate_refuses_a_saved_draft_that_calls_a_website_openstreetmap(cfg, store):
    l = lead(store)
    def rules(body):
        return {r["rule"] for r in comp.Gate(store, cfg).check_draft(l, "Hi", body).reasons}
    assert "source_wording" in rules("I found Biz on OpenStreetMap, a public map (https://biz.example/), so hello.")
    assert "source_wording" not in rules("I found Biz on OpenStreetMap, a public map (https://www.openstreetmap.org/node/1), so hello.")


def test_seeing_the_listed_address_on_the_site_makes_it_published(store):
    assert lead(store)["email_origin"] == "provided"
    assert lead(store, email_origin="published")["email_origin"] == "published"


def test_old_map_addresses_step_down_once(tmp_path):
    path = tmp_path / "leads.db"
    s = Store(path)
    lead(s, email_origin="published")
    lead(s, email="b@web.example", domain="web.example", url="https://web.example/", source="web", email_origin="published")
    s.db.execute("DELETE FROM meta WHERE key='osm_origin_fix'")
    s.db.commit(); s.close()
    s = Store(path)
    assert sorted((l["source"], l["email_origin"]) for l in s.all_leads()) == [("osm", "provided"), ("web", "published")]
    lead(s, email_origin="published"); s.close()
    assert {l["email_origin"] for l in Store(path).all_leads()} == {"published"}


def test_a_failed_read_does_not_make_a_second_lead_and_a_later_good_one_reuses_it(cfg, store):
    from leadproof.runner import ingest
    from leadproof.sources import Candidate
    def cand(**kw):
        return Candidate(source="osm", url="https://biz.example/", domain="biz.example", company="Biz", **kw)
    stats = {k: 0 for k in ("new_leads", "new_listings", "duplicates", "capped", "excluded", "off_icp", "opted_out_skipped", "evidence_added", "decision_makers",
                            "dropped_no_evidence", "ai_queued")}
    ingest(store, cfg, cand(text="", email="desk@biz.example", email_origin="provided", fetch_status="http_503"), stats)
    ingest(store, cfg, cand(text="Welcome to Biz, open daily.", email="hello@biz.example", email_origin="published"), stats)
    ingest(store, cfg, cand(text="", email="", fetch_status="http_429"), stats)
    assert [(l["email"], l["email_origin"], l["fetch_status"]) for l in store.all_leads()] == [("hello@biz.example", "published", "")]


def test_old_drafts_web_leads_and_queued_jobs_are_corrected_once(tmp_path):
    path = tmp_path / "leads.db"
    s = Store(path)
    a = lead(s, source="web", email_origin="published")
    s.log(a["id"], "provenance", '{"source": "osm", "url": "https://biz.example/"}')
    s.db.execute("INSERT INTO drafts (id,lead_id,subject,body) VALUES ('d',?,'Hi','I found Biz on OpenStreetMap, a public map (https://biz.example/).')", (a["id"],))
    s.db.execute("INSERT INTO ai_jobs (kind,key,payload) VALUES ('read','k',?)", (json.dumps({"cand": {"source": "osm", "email_origin": "published"}}),))
    s.db.execute("DELETE FROM meta WHERE key='osm_origin_fix'")
    s.db.commit(); s.close()
    s = Store(path)
    assert s.all_leads()[0]["email_origin"] == "provided"
    assert "a public map that lists your website (https://biz.example/)" in s.db.execute("SELECT body FROM drafts").fetchone()[0]
    assert '"email_origin": "provided"' in s.db.execute("SELECT payload FROM ai_jobs").fetchone()[0]


def test_two_branches_on_one_domain_stay_two_leads_and_a_blog_cannot_publish_an_address(cfg, store):
    from leadproof.runner import ingest
    from leadproof.sources import Candidate
    stats = {k: 0 for k in ("new_leads", "new_listings", "duplicates", "capped", "excluded", "off_icp", "opted_out_skipped", "evidence_added", "decision_makers",
                            "dropped_no_evidence", "ai_queued")}
    for city in ("pune", "mumbai"):
        ingest(store, cfg, Candidate(source="osm", url=f"https://chain.example/{city}", domain="chain.example", company=city, text="", email=f"{city}@chain.example",
                                     email_origin="provided", fetch_status="http_503"), stats)
    assert sorted(l["email"] for l in store.all_leads()) == ["mumbai@chain.example", "pune@chain.example"]
    store.add_lead({"email": "jane@gmail.example", "company": "Jane"}, source="csv", email_origin="provided")
    store.mark_published("jane@gmail.example", "blog.example")
    assert store.find_match(email="jane@gmail.example")["email_origin"] == "provided"
