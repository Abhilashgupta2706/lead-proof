import json

import pytest

from leadproof import config as cfgmod
from leadproof import emailcheck
from leadproof.extract import find_decision_maker, find_signals
from leadproof.runner import run_find
from leadproof.site_cues import CUES

HTML = {"Content-Type": "text/html"}


def page(body, title="Calm Dental"):
    return (200, HTML, f"<html><head><title>{title}</title></head><body>{body}</body></html>".encode())


def setup_cues(cfg, net, body):
    cfg["signals"] = []
    cfg["signals_builtin"] = ["phone-only-booking", "outdated-site"]
    cfgmod._apply_builtin_cues(cfg)
    cfg["sources"] = [{"type": "web", "urls": ["https://calm.example/"]}]
    cfg["icp"]["keywords"] = []
    net.pages["https://calm.example/robots.txt"] = (404, {}, b"")
    net.pages["https://calm.example/"] = page(body)


def test_site_cues_are_quotes_from_the_page_and_count_as_evidence(cfg, store, fetcher, net):
    setup_cues(cfg, net, "<p>Call us to book your visit with the team.</p><p>Copyright © 2012 Calm Dental. All rights reserved.</p>"
                         "<p>Dr. Asha Rao, Owner and lead dentist.</p><a href='mailto:asha@calm.example'>mail</a>")
    stats = run_find(cfg, store, fetcher)
    lead = store.all_leads()[0]
    ev = store.evidence_for(lead["id"])
    sigs = {e["signal"]: e for e in ev}
    assert {"phone-only-booking", "stale-copyright", "decision-maker"} <= set(sigs)
    assert all(e["verified"] for e in ev)
    assert lead["name"] == "Asha Rao" and lead["role_title"] == "Owner" and stats["decision_makers"] == 1


def test_modern_page_gives_no_cue(cfg, store, fetcher, net):
    setup_cues(cfg, net, "<p>Book online in 30 seconds. Copyright © 2026 Calm Dental. All rights reserved.</p>")
    run_find(cfg, store, fetcher)
    assert store.all_leads() == []


def test_unknown_cue_and_bad_sending_mode_are_rejected(cfg):
    cfg["signals_builtin"] = ["nope"]
    assert any("unknown cue" in e for e in cfgmod.validate(cfg))
    cfg["signals_builtin"] = []
    cfg["sending"]["mode"] = "whenever"
    assert any("sending.mode must be" in e for e in cfgmod.validate(cfg))
    cfg["sending"]["mode"] = "manual"
    assert cfgmod.validate(cfg) == []


def test_decision_maker_patterns_and_false_positives():
    assert find_decision_maker("Meet Priya Nair, Founder of Highline Roofing.")[:2] == ("Priya Nair", "Founder")
    assert find_decision_maker("Practice Manager: Tom Okafor handles bookings.")[:2] == ("Tom Okafor", "Practice Manager")
    assert find_decision_maker("Owner - Sam Lee runs the clinic every day.")[:2] == ("Sam Lee", "Owner")
    assert find_decision_maker("Contact us, Owner of a dream. Read more, Director of nothing special.") is None
    # the highest-ranked role wins
    assert find_decision_maker("Ana Perez, Partner at the firm. Raj Mehta, Founder of the firm.")[:2] == ("Raj Mehta", "Founder")


def test_old_copyright_regex_only_matches_old_years():
    sig = [{"name": "o", "keywords": CUES["stale-copyright"]["keywords"], "weight": 1}]
    assert find_signals("Copyright 2011 Acme Dental. All rights reserved.", sig)
    assert not find_signals("Copyright 2025 Acme Dental. All rights reserved.", sig)


def test_email_check_verdicts_and_mx_lookup():
    assert emailcheck.check("owner@clinic.example", "has_mx")[0] == "ok"
    assert emailcheck.check("info@clinic.example")[0] == "risky"
    assert emailcheck.check("me@gmail.com")[0] == "risky"
    assert emailcheck.check("x@mailinator.com")[0] == "invalid"
    assert emailcheck.check("x@clinic.example", "no_mx")[0] == "invalid"
    assert emailcheck.check("not-an-email")[0] == "invalid"

    class F:
        def __init__(self, body, status=200):
            self.body, self.status = body, status

        def get(self, url, **kw):
            assert "cloudflare-dns.com" in url and "@" not in url              # only the domain leaves the machine
            return type("P", (), {"status": self.status, "raw": json.dumps(self.body)})()
    assert emailcheck.mx_status("a.example", F({"Status": 0, "Answer": [{"type": 15}]})) == "has_mx"
    assert emailcheck.mx_status("a.example", F({"Status": 3})) == "no_mx"
    assert emailcheck.mx_status("a.example", F({}, 500)) == "unknown"


def test_dead_mail_domain_keeps_the_address_but_the_gate_blocks_it(cfg, store, fetcher, net, monkeypatch):
    from leadproof import dnscheck
    cfg["email_check"] = {"dns": True}
    monkeypatch.setattr(dnscheck, "mail_status", lambda d, get=None: "nxdomain" if d == "clinic-one.example" else "ok")
    monkeypatch.setattr(dnscheck, "site_status", lambda d, resolve=None: "ok")
    stats = run_find(cfg, store, fetcher)
    lead = {l["domain"]: l for l in store.all_leads()}["clinic-one.example"]
    assert lead["email"] and lead["mail_dns"] == "nxdomain" and stats["dead_mail_domains"] == 1
    g = {r["lead_id"]: r for r in store.db.execute("SELECT * FROM gate_results")}[lead["id"]]
    assert not g["passed"] and "email_domain" in g["reasons"]


def test_global_cues_reach_segments_that_have_their_own_signals(cfg):
    cfg["signals_builtin"] = ["outdated-site"]
    cfg["segments"] = [{"name": "a", "signals": [{"name": "mine", "keywords": ["x y z"], "weight": 5}]}]
    cfg["signals"] = []
    cfgmod._apply_builtin_cues(cfg)
    assert [s["name"] for s in cfg["segments"][0]["signals"]] == ["mine", "outdated-site", "stale-copyright", "placeholder-page"]


def test_a_footer_year_alone_never_makes_a_lead(cfg, store, fetcher, net):
    setup_cues(cfg, net, "<p>Welcome to Calm Dental, serving the area.</p><p>Copyright © 2018 Calm Dental. All rights reserved.</p>")
    stats = run_find(cfg, store, fetcher)
    assert store.all_leads() == [] and stats["dropped_weak_evidence"] == 1


def test_drafts_never_quote_the_footer_year(cfg, store, fetcher, net):
    from leadproof.compliance import Gate
    from leadproof.draft import generate_all
    setup_cues(cfg, net, "<p>Call us to book your visit with the team.</p><p>Copyright © 2012 Calm Dental. All rights reserved.</p>"
                         "<a href='mailto:info@calm.example'>mail</a>")
    run_find(cfg, store, fetcher)
    Gate(store, cfg).run_all()
    generate_all(store, cfg)
    bodies = [r["body"] for r in store.db.execute("SELECT body FROM drafts").fetchall()]
    assert bodies and all("Copyright" not in b and "Call us to book" in b for b in bodies)


def test_a_lead_whose_only_evidence_is_a_footer_year_gets_no_draft(cfg, store):
    """Older databases can hold such a lead. The gate may pass it, but no draft is written."""
    from leadproof.compliance import Gate
    from leadproof.draft import generate_all
    lid = store.add_lead({"email": "info@calm.example", "domain": "calm.example", "company": "Calm Dental"}, source="web", email_origin="published")
    store.add_evidence(lid, "Copyright \u00a9 2012 Calm Dental. All rights reserved.", "https://calm.example/", "h", signal="stale-copyright", verified=1)
    Gate(store, cfg).run_all()
    stats = generate_all(store, cfg)
    assert stats["skipped"] == 1 and stats["ready"] == 0 and stats["blocked"] == 0
