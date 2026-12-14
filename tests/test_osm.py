import json

from leadproof import osm
from leadproof.sources import OsmSource
from leadproof.runner import run_find

NOMI = json.dumps([{"boundingbox": ["18.4", "18.6", "73.7", "74.0"]}]).encode()


def overpass(*els):
    return json.dumps({"elements": [{"tags": t} for t in els]}).encode()


def test_osm_finds_sites_then_reads_them_like_any_page(cfg, store, fetcher, net):
    net.pages[osm.nominatim_url("Sampletown")] = (200, {"Content-Type": "application/json"}, NOMI)
    url = osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=clinic", 50)
    net.pages[url] = (200, {"Content-Type": "application/json"}, overpass(
        {"name": "Two Clinic Ltd", "website": "https://clinic-two.example/", "email": "front@clinic-two.example", "amenity": "clinic"},
        {"name": "Casino Doctor", "website": "https://casino-doc.example/", "amenity": "clinic"},
        {"name": "On Facebook", "website": "https://www.facebook.com/someclinic"},
        {"name": "No site", "amenity": "clinic"}))
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    run_find(cfg, store, fetcher)
    assert "https://casino-doc.example/" not in net.calls and not any("facebook" in c for c in net.calls)
    assert any(c.startswith("https://nominatim.openstreetmap.org/") for c in net.calls)
    leads = {l["domain"]: l for l in store.all_leads()}
    assert leads["clinic-two.example"]["source"] == "osm" and leads["clinic-two.example"]["company"] == "Two Clinic Ltd"
    assert store.evidence_for(leads["clinic-two.example"]["id"])      # a verbatim quote from the clinic's own page


def test_osm_tag_and_bbox_handling():
    import pytest
    with pytest.raises(ValueError):
        osm.overpass_url([1, 2, 3, 4], 'amenity=x"];out;//', 10)
    assert osm.parse_bbox(NOMI.decode()) == [18.4, 73.7, 18.6, 74.0] and osm.parse_bbox("[]") is None
    assert osm.parse_overpass(overpass({"website": "x.example", "name": "A"}))[0]["website"] == "https://x.example"



def test_overpass_gets_a_longer_timeout_than_ordinary_pages():
    from leadproof.fetch import Fetcher
    seen = []

    def transport(url, headers, timeout):
        seen.append(timeout)
        return 200, {"Content-Type": "application/json"}, b'{"elements": []}'

    f = Fetcher(transport=transport, sleep=lambda _: None)
    OsmSource().process({"type": "osm_query", "bbox": [1, 2, 3, 4], "tag": "amenity=clinic", "n": 5}, f, {})
    f.get("https://a.example/", check_robots=False)
    assert seen == [120, 20.0]
