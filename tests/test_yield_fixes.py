"""Live-run bugs: map listings used the lead cap up, sites that could not be read vanished, a sister-domain address was ignored,
and lookups used the page cap. Fixtures use .example domains."""
import json
import urllib.error

import pytest

from leadproof import osm
from leadproof.fetch import Fetcher, classify_fetch_error
from leadproof.runner import run_find

NOMI = json.dumps([{"boundingbox": ["18.4", "18.6", "73.7", "74.0"]}]).encode()
H = {"Content-Type": "application/json"}
HT = {"Content-Type": "text/html"}


def overpass(*els):
    return json.dumps({"elements": [{"type": "node", "id": 100 + i, "tags": t} for i, t in enumerate(els)]}).encode()


class Net:
    def __init__(self, pages, errors):
        self.pages, self.errors = pages, errors

    def __call__(self, url, headers, timeout):
        same_site = url.replace("://www.", "://").replace("http://", "https://", 1)      # the www and http spellings of a dead site are dead too
        for key, exc in self.errors.items():
            if same_site.startswith(key):
                raise exc
        return self.pages.get(url, (404, {}, b""))


def setup(cfg, store, tags, pages, errors, cap=None, pages_cap=None):
    pages[osm.nominatim_url("Sampletown")] = (200, H, NOMI)
    pages[osm.overpass_url([18.4, 73.7, 18.6, 74.0], "amenity=dentist", 50)] = (200, H, overpass(*tags))
    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=dentist"]}]
    cfg["icp"]["keywords"] = ["dental"]            # 'dentist' and 'doctors' do not contain 'dental': the old filter threw them away
    if cap:
        cfg["budget"]["max_new_leads_per_run"] = cap
    if pages_cap:
        cfg["budget"]["max_pages_per_run"] = pages_cap
    return run_find(cfg, store, Fetcher(delay=0, transport=Net(pages, errors), sleep=lambda s: None))


SITE = b"<html><head><title>The White Arch | Dentist</title></head><body><p>Laser and microscope enhanced dental practice in Pune.</p><p>Call +91 96231 92319 or write to contact@sister-clinic.example</p></body></html>"


def leads(store):
    return {l["company"]: l for l in store.all_leads()}


def test_listings_do_not_use_up_the_cap_for_businesses_with_a_website(cfg, store):
    tags = [{"name": f"Listing {i}", "amenity": "dentist", "phone": f"+00 000 00{i}"} for i in range(5)]
    tags += [{"name": "Arch Dental", "amenity": "dentist", "website": "https://arch.example/"}]
    s = setup(cfg, store, tags, {"https://arch.example/": (200, HT, SITE)}, {}, cap=3)
    by = leads(store)
    assert "Arch Dental" in by                       # was dropped as 'capped' because the listings came first
    assert sum(1 for n in by if n.startswith("Listing")) == 3 and s["capped"] == 2


def test_segment_keywords_are_not_asked_of_map_results(cfg, store):
    tags = [{"name": "Dr Doe", "amenity": "dentist", "phone": "+00 1"}, {"name": "Dr Roe", "amenity": "dentist", "phone": "+00 2"}]
    s = setup(cfg, store, tags, {}, {})
    assert s["off_icp"] == 0 and len(store.all_leads()) == 2


def test_an_address_on_a_sister_domain_is_taken_when_it_is_the_only_one(cfg, store):
    tags = [{"name": "Arch Dental", "amenity": "dentist", "website": "https://arch.example/"}]
    setup(cfg, store, tags, {"https://arch.example/": (200, HT, SITE)}, {})
    a = leads(store)["Arch Dental"]
    assert a["email"] == "contact@sister-clinic.example" and a["domain"] == "arch.example"


def test_two_foreign_addresses_are_not_guessed_between(cfg, store):
    page = SITE.replace(b"</body>", b"<p>Site by agency@webshop.example</p></body>")
    setup(cfg, store, [{"name": "Arch Dental", "amenity": "dentist", "website": "https://arch.example/"}], {"https://arch.example/": (200, HT, page)}, {})
    assert leads(store)["Arch Dental"]["email"] == ""


def test_platform_noise_addresses_are_ignored(cfg, store):
    page = SITE.replace(b"contact@sister-clinic.example", b"abc123@sentry.io")
    setup(cfg, store, [{"name": "Arch Dental", "amenity": "dentist", "website": "https://arch.example/"}], {"https://arch.example/": (200, HT, page)}, {})
    assert leads(store)["Arch Dental"]["email"] == ""


@pytest.mark.parametrize("exc,pages,kind", [
    (urllib.error.URLError(OSError(11001, "getaddrinfo failed")), {}, "dns"),
    (urllib.error.URLError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate has expired"), {}, "ssl"),
    (None, {"https://gone.example/": (404, {}, b"")}, "http_404"),
    (None, {"https://gone.example/robots.txt": (200, {}, b"User-agent: *\nDisallow: /\n")}, "robots"),
])
def test_a_site_that_cannot_be_read_is_kept_with_the_reason(cfg, store, exc, pages, kind):
    errors = {"https://gone.example/": exc} if exc else {}
    s = setup(cfg, store, [{"name": "Gone Dental", "amenity": "dentist", "website": "https://gone.example/", "phone": "+00 5", "email": "hello@gone.example"}], dict(pages), errors)
    g = leads(store)["Gone Dental"]
    assert g["domain"] == "gone.example" and g["phone"] == "+00 5" and g["email"] == "hello@gone.example"
    assert g["fetch_status"] == kind
    assert s["failures"][0]["kind"] == kind and not store.evidence_for(g["id"])


def test_a_dead_site_scores_like_no_website_and_a_robots_block_like_a_working_one(cfg, store):
    tags = [{"name": "Dead", "amenity": "dentist", "website": "https://dead.example/"}, {"name": "Robots", "amenity": "dentist", "website": "https://robots.example/"}]
    setup(cfg, store, tags, {"https://robots.example/robots.txt": (200, {}, b"User-agent: *\nDisallow: /\n")},
          {"https://dead.example/": urllib.error.URLError(OSError(11001, "getaddrinfo failed"))})
    by = leads(store)
    assert "prospect:website_does_not_resolve" in by["Dead"]["score_detail"] and "prospect:website_listed" in by["Robots"]["score_detail"]


def test_a_later_good_read_clears_the_reason(cfg, store):
    tags = [{"name": "Arch Dental", "amenity": "dentist", "website": "https://arch.example/"}]
    setup(cfg, store, tags, {}, {"https://arch.example/": urllib.error.URLError(OSError(11001, "getaddrinfo failed"))})
    assert leads(store)["Arch Dental"]["fetch_status"] == "dns"
    f = Fetcher(delay=0, transport=Net({"https://arch.example/": (200, HT, SITE)}, {}), sleep=lambda s: None)
    run_find(cfg, store, f, refetch=True)
    assert leads(store)["Arch Dental"]["fetch_status"] == ""


def test_map_lookups_do_not_count_toward_the_page_cap(cfg, store):
    tags = [{"name": "A", "amenity": "dentist", "website": "https://a.example/"}, {"name": "B", "amenity": "dentist", "website": "https://b.example/"}]
    s = setup(cfg, store, tags, {"https://a.example/": (200, HT, SITE), "https://b.example/": (200, HT, SITE.replace(b"sister-clinic", b"other-clinic"))}, {}, pages_cap=2)
    assert s["pages"] == 2 and {"A", "B"} <= set(leads(store))


def test_classify_fetch_error():
    assert classify_fetch_error("<urlopen error [Errno 11001] getaddrinfo failed>") == "dns"
    assert classify_fetch_error("blocked: robots.txt disallows https://x.example") == "robots"
    assert classify_fetch_error("HTTP 503") == "http_503" and classify_fetch_error("timed out") == "timeout" and classify_fetch_error("weird") == "other"


def test_cloudflare_email_decoding():
    from leadproof.fetch import decode_cfemail, _TextParser
    key = 0x5A
    addr = "info@clinic.example"
    h = "%02x" % key + "".join("%02x" % (ord(c) ^ key) for c in addr)
    assert decode_cfemail(h) == addr
    p = _TextParser("https://clinic.example/")
    p.feed('<a href="/cdn-cgi/l/email-protection#%s">x</a><span data-cfemail="%s"></span>' % (h, h))
    assert p.emails == [addr, addr] and p.links == []
    assert decode_cfemail("zz") == ""
