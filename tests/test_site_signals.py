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
    assert {"phone-only-booking", "outdated-site", "decision-maker"} <= set(sigs)
    assert all(e["verified"] for e in ev)
    assert lead["name"] == "Asha Rao" and lead["role_title"] == "Owner" and stats["decision_makers"] == 1


def test_modern_page_gives_no_cue(cfg, store, fetcher, net):
    setup_cues(cfg, net, "<p>Book online in 30 seconds. Copyright © 2026 Calm Dental. All rights reserved.</p>")
    run_find(cfg, store, fetcher)
    assert store.all_leads() == []


def test_unknown_cue_and_manual_only_sending_are_rejected(cfg):
    cfg["signals_builtin"] = ["nope"]
    assert any("unknown cue" in e for e in cfgmod.validate(cfg))
    cfg["signals_builtin"] = []
    cfg["sending"]["mode"] = "auto"
    assert any("sending.mode must be 'manual'" in e for e in cfgmod.validate(cfg))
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
    sig = [{"name": "o", "keywords": CUES["outdated-site"]["keywords"], "weight": 1}]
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


def test_invalid_address_is_removed_from_the_lead_and_logged(cfg, store, fetcher, net):
    cfg["email_check"] = {"mx": True}
    net.pages["https://cloudflare-dns.com/dns-query?name=clinic-one.example&type=MX"] = (
        200, {"Content-Type": "application/dns-json"}, json.dumps({"Status": 3}).encode())
    stats = run_find(cfg, store, fetcher)
    lead = {l["domain"]: l for l in store.all_leads()}["clinic-one.example"]
    assert lead["email"] == "" and stats["emails_invalid"] == 1
    assert store.db.execute("SELECT COUNT(*) FROM provenance WHERE action='email_check'").fetchone()[0] >= 1


def test_global_cues_reach_segments_that_have_their_own_signals(cfg):
    cfg["signals_builtin"] = ["outdated-site"]
    cfg["segments"] = [{"name": "a", "signals": [{"name": "mine", "keywords": ["x y z"], "weight": 5}]}]
    cfg["signals"] = []
    cfgmod._apply_builtin_cues(cfg)
    assert [s["name"] for s in cfg["segments"][0]["signals"]] == ["mine", "outdated-site"]
