"""Fixes found by running the panel on a real run: company names, boilerplate cues, report counts, time display, segment filter."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from leadproof import report
from leadproof.runner import plan_tasks
from leadproof.site_cues import BOOSTERS, CUES, expand
from leadproof.sources import _company_from_title

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("title,domain,want", [
    ("Explore the Luxurious", "welworthrealty.com", "welworthrealty.com"),
    ("Home | Welworth Realty", "www.welworthrealty.com", "Welworth Realty"),
    ("Devine Dental Associates", "devinedentalassociates.com", "Devine Dental Associates"),
    ("Dentist in Pune - Smile Care Clinic", "smilecare.example", "Smile Care Clinic"),
    ("Sunrise Clinic", "clinic-one.example", "Sunrise Clinic"),
    ("About | Sunrise Clinic", "clinic-one.example", "Sunrise Clinic"),
    ("Welcome to our beautiful homes", "x.example", "x.example"),
    ("", "calm.example", "calm.example"),
])
def test_company_name_is_a_title_part_that_matches_the_domain_or_the_domain(title, domain, want):
    assert _company_from_title(title, domain) == want


def test_navigation_text_cues_are_boosters_not_evidence():
    assert "placeholder-page" in BOOSTERS and "stale-copyright" in BOOSTERS
    assert "coming soon" not in CUES["outdated-site"]["keywords"] and "under construction" not in CUES["outdated-site"]["keywords"]
    names = {s["name"] for s in expand([], ["outdated-site"])}
    assert {"outdated-site", "stale-copyright", "placeholder-page"} <= names


def test_report_does_not_count_rejected_leads(store):
    a = store.add_lead({"email": "info@a.example", "domain": "a.example", "company": "A"}, source="web", email_origin="published")
    b = store.add_lead({"email": "info@b.example", "domain": "b.example", "company": "B"}, source="web", email_origin="published")
    for lid in (a, b):
        store.add_evidence(lid, "Our website is slow", "https://x.example/", "h", signal="s", verified=1)
        store.db.execute("INSERT INTO gate_results VALUES (?,?,?,?,?)", (lid, "2026-12-14T00:00:00.000000Z", 1, "email", "[]"))
    store.set_status(b, "rejected", "test")
    rep = report.build(store)
    assert (rep["leads_total"], rep["rejected"], rep["with_verified_evidence"], rep["passed_gate"], rep["contactable_email"]) == (1, 1, 1, 1, 1)


def test_run_can_be_limited_to_one_segment(cfg):
    cfg["segments"] = [{"name": "a", "sources": [{"type": "web", "urls": ["https://a.example/"]}]},
                       {"name": "b", "sources": [{"type": "web", "urls": ["https://b.example/"]}]}]
    cfg["sources"] = []
    assert {t["segment"] for _s, t in plan_tasks(cfg)} == {"a", "b"}
    assert {t["segment"] for _s, t in plan_tasks(cfg, {"b"})} == {"b"}


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_panel_time_helpers():
    html = (ROOT / "src/leadproof/panel/index.html").read_text(encoding="utf-8")
    lines = [re.search(rf"^const {n}=.*$", html, re.M).group(0) for n in ("fmtTime", "fmtAgo")]
    js = "\n".join(lines) + "\nconsole.log(JSON.stringify([fmtTime('2026-12-14T04:40:38.283790Z'),fmtTime(null),fmtAgo(0.1),fmtAgo(null),fmtAgo(30),fmtAgo(100)]))"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    t, never, a1, na, a2, a3 = json.loads(out.stdout)
    assert "2026" in t and "T" not in t and "Z" not in t and never == "never"
    assert (a1, na, a2, a3) == ("6 min ago", "n/a", "30 h ago", "4 days ago")
