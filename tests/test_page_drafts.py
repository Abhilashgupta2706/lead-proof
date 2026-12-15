"""The AI writes from what the saved page of the business's own site says, and nothing else."""
import json

import pytest

from leadproof import ai, compliance as comp, draft as draftmod
from test_yield_fixes import HT, SITE, leads, setup


def out(subject, para, fact=None):
    t = f"SUBJECT: {subject}\nPARAGRAPH: {para}" + (f"\nFACT: {fact}" if fact is not None else "")
    return {"content": [{"type": "text", "text": t}]}


def seq(*replies, seen=None):
    todo = list(replies)

    def f(url, headers, payload):
        if seen is not None:
            seen.append(payload["messages"][0]["content"])
        return todo.pop(0)
    return f


@pytest.fixture
def site_lead(cfg, store, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg["ai"]["provider"] = "anthropic"
    setup(cfg, store, [{"name": "Arch Dental", "amenity": "dentist", "website": "https://arch.example/"}], {"https://arch.example/": (200, HT, SITE)}, {})
    lead = leads(store)["Arch Dental"]
    store.set_manual_use(lead["id"], True, "test")
    comp.Gate(store, cfg).run_all()
    store.set_status(lead["id"], "approved", "panel")
    return cfg, store, lead


GOOD = out("A short hello from a Pune web studio", "Your practice offers laser and microscope enhanced dentistry in Pune. I build simple booking pages for clinics, and a short reply is welcome.",
           "Laser and microscope enhanced dental practice")


def test_draft_is_written_from_the_page_and_shows_the_line_it_used(site_lead):
    cfg, store, lead = site_lead
    seen = []
    r = draftmod.write_with_ai(store, cfg, lead["id"], transport=seq(GOOD, seen=seen))
    assert r["ai"] and r["passed"]
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert "microscope enhanced dentistry" in d["body"]
    assert d["note"].startswith("Based on this line from their site") and "Laser and microscope enhanced dental practice" in d["note"]
    assert "text from their own website:" in seen[0]
    assert "contact@sister-clinic.example" not in seen[0] and "96231" not in seen[0]       # no address or phone reaches the model


def test_a_line_that_is_not_on_the_page_falls_back_to_a_plain_ai_draft(site_lead):
    cfg, store, lead = site_lead
    bad = out("Hello", "Your practice is known for painless root canals. I build booking pages.", "painless root canals for everyone")
    plain = out("A short hello", "I build simple booking pages for small clinics, and a short reply is welcome.")
    seen = []
    r = draftmod.write_with_ai(store, cfg, lead["id"], transport=seq(bad, plain, seen=seen))
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert r["ai"] and "root canals" not in d["body"] and "was dropped" in d["note"] and "discard" not in d["note"]
    assert "text from their own website:" not in seen[1]


def test_naming_a_problem_the_page_does_not_state_is_rejected(site_lead):
    cfg, store, lead = site_lead
    slow = out("Quick idea", "Your website looks slow and outdated. I fix that.", "Laser and microscope enhanced dental practice")
    plain = out("A short hello", "I build simple booking pages for small clinics, and a short reply is welcome.")
    r = draftmod.write_with_ai(store, cfg, lead["id"], transport=seq(slow, plain))
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert "slow" not in d["body"].lower() and "was dropped" in d["note"]


def test_a_listing_without_a_page_gets_the_plain_prompt(cfg, store, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg["ai"]["provider"] = "anthropic"
    setup(cfg, store, [{"name": "Quiet Dental", "amenity": "dentist", "email": "hello@quiet.example", "phone": "+00 1"}], {}, {})
    q = leads(store)["Quiet Dental"]
    store.set_manual_use(q["id"], True, "test")
    comp.Gate(store, cfg).run_all()
    store.set_status(q["id"], "approved", "panel")
    seen = []
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=seq(out("A short hello", "I build simple booking pages for small clinics, and a short reply is welcome."), seen=seen))
    assert r["ai"] and "text from their own website" not in seen[0]


def test_page_excerpt_removes_addresses_phones_links_and_is_capped():
    t = "We are open. Write to a@b.example or call +91 96231 92319 or see https://x.example/y and www.z.example. " + "word " * 2000
    e = ai.page_excerpt(t)
    assert "@" not in e and "96231" not in e and "http" not in e and "www." not in e and len(e) <= 3000


def test_fact_check_ignores_case_and_punctuation_but_needs_real_words():
    page = "Laser & microscope-enhanced Dental Practice in Pune."
    assert ai.fact_in_page("laser microscope enhanced dental practice", page)
    assert not ai.fact_in_page("contact us", "Please contact us today") and not ai.fact_in_page("painless root canal care", page)


def test_stock_wording_and_dashes_are_rejected_then_plain_draft_is_used(site_lead):
    cfg, store, lead = site_lead
    bad = out("A short hello", "Your practice offers laser and microscope enhanced dentistry in Pune \u2014 I leverage robust booking tools, and a short reply is welcome.",
              "Laser and microscope enhanced dental practice")
    plain = out("A short hello", "I build simple online booking for clinics. A short reply is welcome.")
    r = draftmod.write_with_ai(store, cfg, lead["id"], transport=seq(bad, plain))
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert "leverage" not in d["body"] and "\u2014" not in d["body"] and "simple online booking" in d["body"]


def test_human_tells_regex():
    for t in ("we leverage tools", "a seamless flow", "not just a site", "fast – simple", "I came across your clinic"):
        assert ai.HUMAN_TELLS.search(t), t
    assert not ai.HUMAN_TELLS.search("I build simple booking pages for clinics.")


def test_a_problem_word_from_the_senders_own_offer_is_not_a_claim(site_lead):
    cfg, store, lead = site_lead
    cfg["offer"]["description"] = "I fix slow clinic websites and build online booking."
    echo = out("A short hello", "Your practice offers laser and microscope enhanced dentistry in Pune. I fix slow clinic websites, and a short reply is welcome.",
               "Laser and microscope enhanced dental practice")
    r = draftmod.write_with_ai(store, cfg, lead["id"], transport=seq(echo))
    d = store.db.execute("SELECT * FROM drafts WHERE id=?", (r["draft"],)).fetchone()
    assert d["note"].startswith("Based on this line from their site")
    assert ai._own_words("I fix slow clinic websites.", "I fix slow clinic websites and build booking.")
    assert not ai._own_words("Your slow clinic website needs help.", "I fix slow clinic websites and build booking.")
    assert not ai._own_words("Your website is slow.", "I fix slow clinic websites.")


def test_the_plain_template_no_longer_narrates_itself():
    assert "plain introduction" not in draftmod.NO_QUOTE_TEMPLATE + draftmod.NO_QUOTE_AI_TEMPLATE
