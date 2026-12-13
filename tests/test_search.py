import json

import pytest

from leadproof import config as cfgmod
from leadproof import search_providers as sp
from leadproof.runner import run_find


def brave(results):
    return json.dumps({"web": {"results": [{"title": t, "url": u, "description": d} for t, u, d in results]}}).encode()


def test_search_results_are_fetched_and_only_page_text_is_evidence(cfg, store, fetcher, net):
    net.search_body = brave([
        ("Two Clinic", "https://clinic-two.example/", "snippet says our website is slow"),
        ("Sunrise on LinkedIn", "https://www.linkedin.com/company/sunrise", "our website is slow"),
        ("Casino clinic", "https://casino-clinic.example/", "a casino"),
    ])
    cfg["sources"] = [{"type": "search", "queries": ["q"]}]
    run_find(cfg, store, fetcher)
    assert "https://www.linkedin.com/company/sunrise" not in net.calls and "https://casino-clinic.example/" not in net.calls
    assert "https://clinic-two.example/" in net.calls
    leads = {l["domain"]: l for l in store.all_leads()}
    assert leads["clinic-two.example"]["source"] == "search"
    quotes = [e["quote"] for e in store.evidence_for(leads["clinic-two.example"]["id"])]
    assert quotes and all("snippet" not in q for q in quotes)


def test_missing_key_skips_search_but_other_sources_still_run(cfg, store, fetcher, net, monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY")
    monkeypatch.setattr(sp, "load_env", lambda p: {})
    stats = run_find(cfg, store, fetcher)
    assert stats["search_skipped_no_key"] == ["BRAVE_SEARCH_API_KEY"]
    assert not any("api.search.brave.com" in c for c in net.calls) and "https://clinic-two.example/" in net.calls


def test_search_and_osm_config_validation(cfg):
    cfg["sources"] = [{"type": "web", "urls": ["https://a.example/"]}]
    assert cfgmod.validate(cfg) == []                       # search is optional
    cfg["sources"] = [{"type": "osm", "places": []}]
    assert any("places" in e for e in cfgmod.validate(cfg))
    cfg["sources"] = [{"type": "osm", "places": ["Pune, India"], "tags": ['amenity=dentist"]']}]
    assert any("key=value" in e for e in cfgmod.validate(cfg))
    cfg["sources"] = [{"type": "web", "urls": ["https://a.example/"]}]
    cfg["sources"].append({"type": "search", "queries": []})
    assert any("non-empty queries" in e for e in cfgmod.validate(cfg))
    cfg["sources"][1] = {"type": "search", "queries": ["x"], "provider": "bing"}
    assert any("provider must be" in e for e in cfgmod.validate(cfg))
    for t in ("hn", "feed"):
        cfg["sources"] = [{"type": t, "queries": ["x"], "urls": ["https://a.example/f"]}]
        assert any("type must be one of" in e for e in cfgmod.validate(cfg))


def test_provider_requests_and_parsing():
    url, h = sp.build_request("brave", "dental clinic", 50, "in", "KEY")
    assert "count=20" in url and "q=dental+clinic" in url and "country=in" in url and h == {"X-Subscription-Token": "KEY"}
    url, h = sp.build_request("serpapi", "a b", 5, "", "KEY")
    assert url.startswith("https://serpapi.com/search.json?engine=google&q=a+b&num=5&api_key=KEY") and h == {}
    raw = json.dumps({"organic_results": [{"title": "T", "link": "https://x.example/", "snippet": "S"}, {"title": "no link"}]})
    assert sp.parse_response("serpapi", raw) == [{"title": "T", "url": "https://x.example/", "snippet": "S"}]
    with pytest.raises(RuntimeError):
        sp.parse_response("serpapi", json.dumps({"error": "Invalid API key"}))


def test_platform_denylist_matches_subdomains_only_on_dot_boundary():
    assert sp.is_platform("www.linkedin.com") and sp.is_platform("in.indeed.com") and not sp.is_platform("notlinkedin.com.example")


def test_the_key_is_never_stored_or_logged(cfg, store, fetcher, net):
    cfg["sources"] = [{"type": "search", "queries": ["q"]}]
    run_find(cfg, store, fetcher)
    dump = " ".join(str(tuple(r)) for r in store.db.execute("SELECT * FROM tasks")) + " ".join(
        str(tuple(r)) for r in store.db.execute("SELECT * FROM provenance"))
    assert "test-key-not-real" not in dump
