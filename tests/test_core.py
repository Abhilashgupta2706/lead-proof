import pytest

from leadproof import evidence as ev
from leadproof.db import Store
from leadproof.extract import find_signals, keyword_hit
from leadproof.fetch import Blocked, Fetcher, html_to_page
from leadproof.util import domain_of, is_role_address, neutralize, un_neutralize


def test_neutralize_roundtrip():
    for bad in ["=HYPERLINK(\"http://evil\",\"x\")", "+1 555 0100", "-2+3", "@SUM(A1)", "\t=1"]:
        n = neutralize(bad)
        assert n.startswith("'")
        assert un_neutralize(n) == bad
    assert neutralize("plain") == "plain"
    assert un_neutralize("'quoted but safe") == "'quoted but safe"


def test_domain_and_roles():
    assert domain_of("https://www.Example.com/x") == "example.com"
    assert domain_of("Jane@Example.com") == "example.com"
    assert is_role_address("info@x.com") and not is_role_address("jane@x.com")


def test_quote_verification():
    assert ev.quote_in_text("our website is slow", "Honestly   OUR website\nis slow today")
    assert not ev.quote_in_text("our website is slow", "something else entirely here")
    assert not ev.quote_in_text("short", "short")  # too short to count as evidence


def test_snapshot_reverify_detects_tampering(store, cfg):
    h = ev.save_snapshot(cfg.snapshot_dir, "Our website is slow and everyone knows it.")
    lid = store.add_lead({"email": "a@x.example"})
    store.add_evidence(lid, "Our website is slow", "https://x.example", h, verified=0)
    assert ev.reverify(store, cfg.snapshot_dir)["verified"] == 1
    (cfg.snapshot_dir / f"{h}.txt").write_text("changed content that no longer has the words")
    s = ev.reverify(store, cfg.snapshot_dir)
    assert s["failed"] == 1  # hash no longer matches the saved text


def test_signals_need_whole_sentence_and_word_boundary():
    sig = [{"name": "s", "keywords": ["slow website"], "weight": 5}]
    assert find_signals("We hate our slow website, truly.", sig)[0][2].startswith("We hate")
    assert not find_signals("The slow websites of old.", sig)
    assert keyword_hit("A Casino op", ["casino"]) == "casino"


def test_html_text_ignores_scripts_and_finds_mailto():
    pg = html_to_page("https://a.example", "<title>T | Acme</title><script>evil()</script><p>Hello there friends.</p><a href='mailto:Hi@a.example?x=1'>m</a>")
    assert "evil" not in pg.text and pg.emails == ["hi@a.example"] and pg.title == "T | Acme"


def test_fetcher_obeys_robots_and_scheme(net):
    f = Fetcher(delay=0, transport=net, sleep=lambda s: None)
    net.pages["https://r.example/robots.txt"] = (200, {}, b"User-agent: *\nDisallow: /secret\n")
    net.pages["https://r.example/ok"] = (200, {"Content-Type": "text/html"}, b"<p>fine page text here</p>")
    assert f.get("https://r.example/ok").status == 200
    with pytest.raises(Blocked):
        f.get("https://r.example/secret/page")
    with pytest.raises(Blocked):
        f.get("file:///etc/passwd")


def test_fetcher_treats_robots_403_as_disallow(net):
    net.pages["https://z.example/robots.txt"] = (403, {}, b"")
    f = Fetcher(delay=0, transport=net, sleep=lambda s: None)
    with pytest.raises(Blocked):
        f.get("https://z.example/")


def test_optout_ledger_is_append_only_and_reconsent_is_logged(store):
    store.add_optout("email", "A@B.com")
    assert store.is_opted_out(email="a@b.com")
    assert store.is_opted_out(email="someone@b.com") is False
    store.add_optout("domain", "bad.example")
    assert store.is_opted_out(email="x@bad.example")
    with pytest.raises(ValueError):
        store.reconsent("email", "a@b.com", "no")
    assert store.reconsent("email", "a@b.com", "They asked to be added back in writing")
    assert not store.is_opted_out(email="a@b.com")
    assert store.db.execute("SELECT COUNT(*) FROM reconsent_log").fetchone()[0] == 1


def test_erase_removes_personal_data_and_keeps_hash(store):
    lid = store.add_lead({"email": "p@q.example", "name": "Pat Q"})
    store.add_evidence(lid, "some long enough quote here", "https://q.example", "h" * 64)
    assert store.erase_lead(lid)
    assert store.get_lead(lid) is None
    assert store.is_opted_out(email="p@q.example")
    assert store.db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 0
    assert "Pat" not in " ".join(r["detail"] for r in store.db.execute("SELECT detail FROM provenance"))


def test_reverify_leaves_rows_without_snapshot_alone(store, cfg):
    lid = store.add_lead({"email": "a@x.example"})
    store.add_evidence(lid, "a quote that is long enough", "https://x.example", "f" * 64, verified=1)
    s = ev.reverify(store, cfg.snapshot_dir)
    assert s["missing_snapshot"] == 1
    assert store.db.execute("SELECT verified FROM evidence").fetchone()[0] == 1


def test_exclusions_match_word_starts_and_err_toward_excluding():
    from leadproof.extract import exclude_hit
    assert exclude_hit("We sell RFIDs and tags", ["rfid"]) == "rfid"
    assert exclude_hit("Smart warehouses", ["warehouse"]) == "warehouse"
    assert exclude_hit("dentalclinic.example", ["dental"]) == "dental"
    assert exclude_hit("a sabotage story", ["tag"]) is None          # not at a word start
    assert exclude_hit("supply   chain news", ["supply chain"]) == "supply chain"
