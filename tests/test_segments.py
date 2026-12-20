import textwrap

import pytest

from leadproof import config as cfgmod, report
from leadproof.db import Store
from leadproof.fetch import Fetcher
from leadproof.runner import run_find

CFG = textwrap.dedent("""
    version: 1
    email_check:
      dns: false                # tests never touch the network
    offer: {sender_name: Sam Example, postal_address: 1 Example St, description: Generic offer line}
    icp:
      exclude_keywords: [casino]
      buyer_roles: [founder]
    draft: {tone: warm, language: en}
    sources:
      - {type: search, queries: ["startup needs fractional cto"]}
    segments:
      - name: startups
        keywords: [startup]
        score_bonus: 20
        offer_line: I act as a fractional CTO for early teams.
        signals:
          - {name: needs-cto, keywords: ["need a fractional cto"], weight: 40}
        sources:
          - {type: web, urls: ["https://start.example/"]}
      - name: clinics
        keywords: [clinic]
        exclude_keywords: [dental]
        signals:
          - {name: slow-site, keywords: ["our website is slow"], weight: 30}
        sources:
          - {type: web, urls: ["https://clinic.example/", "https://dentalclinic.example/"]}
    compliance: {packs: [strict]}
    budget: {request_delay_seconds: 0}
""")

PAGES = {
    "https://start.example/robots.txt": (404, {}, b""),
    "https://start.example/": (200, {"Content-Type": "text/html"}, b"<title>Spark</title><p>We are a startup and we need a fractional CTO this quarter.</p><a href='mailto:hello@start.example'>x</a>"),
    "https://clinic.example/robots.txt": (404, {}, b""),
    "https://clinic.example/": (200, {"Content-Type": "text/html"}, b"<title>Calm Clinic</title><p>Our website is slow and our clinic loses bookings.</p>"),
    "https://dentalclinic.example/robots.txt": (404, {}, b""),
    "https://dentalclinic.example/": (200, {"Content-Type": "text/html"}, b"<title>Smile</title><p>Our clinic website is slow today, our website is slow.</p>"),
}


@pytest.fixture
def seg(tmp_path):
    (tmp_path / "leadproof.config.yaml").write_text(CFG)
    cfg = cfgmod.load(tmp_path)
    st = Store(cfg.db_path)
    f = Fetcher(delay=0, transport=lambda u, h, t: PAGES.get(u, (404, {}, b"")), sleep=lambda s: None)
    return cfg, st, f


def test_each_segment_uses_its_own_signals_keywords_and_exclusions(seg):
    cfg, st, f = seg
    s = run_find(cfg, st, f)
    leads = {l["domain"]: l for l in st.all_leads()}
    assert set(leads) == {"start.example", "clinic.example"}        # dentalclinic excluded by the clinics segment only
    assert leads["start.example"]["segment"] == "startups" and leads["clinic.example"]["segment"] == "clinics"
    assert s["excluded"] == 1


def test_global_exclusions_apply_to_every_segment(seg):
    cfg, st, f = seg
    PAGES2 = dict(PAGES)
    PAGES2["https://start.example/"] = (200, {"Content-Type": "text/html"}, b"<title>Spark</title><p>Casino startup: we need a fractional CTO.</p>")
    f2 = Fetcher(delay=0, transport=lambda u, h, t: PAGES2.get(u, (404, {}, b"")), sleep=lambda s: None)
    run_find(cfg, st, f2)
    assert "start.example" not in {l["domain"] for l in st.all_leads()}


def test_segment_score_bonus_offer_line_and_report(seg):
    cfg, st, f = seg
    run_find(cfg, st, f)
    by = {l["segment"]: l for l in st.all_leads()}
    assert by["startups"]["score"] == 40 + 10 + 10 + 20            # signal + icp keyword + published email + segment bonus
    assert by["clinics"]["score"] == 30 + 10
    r = report.build(st)
    assert r["by_segment"]["startups"] == {"leads": 1, "evidenced": 1, "passed_gate": 1}
    assert "by segment" in report.render(r)
    from leadproof import draft
    ev = [e for e in st.evidence_for(by["startups"]["id"])][0]
    assert "fractional CTO for early teams" in draft.render(cfg, by["startups"], ev)[1]
    assert "Generic offer line" in draft.render(cfg, by["clinics"], st.evidence_for(by["clinics"]["id"])[0])[1]


def test_dry_run_lists_segments_and_same_page_in_two_segments_is_two_tasks(seg):
    cfg, st, f = seg
    d = run_find(cfg, st, f, dry_run=True)
    assert {t["segment"] for t in d["tasks"]} == {"", "startups", "clinics"}
    cfg["segments"][1]["sources"] = [{"type": "web", "urls": ["https://start.example/"]}]
    cfg["segments"][1]["keywords"] = []
    cfg["segments"][1]["signals"] = [{"name": "x", "keywords": ["fractional cto"], "weight": 5}]
    run_find(cfg, st, f)
    assert st.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 3


def test_segment_validation(tmp_path):
    bad = "version: 1\nsegments:\n  - {name: a}\n  - {name: a, signals: [{name: s, keywords: [k]}]}\n  - {signals: []}\n  - {name: c, signals: [{name: s, keywords: [k]}], sources: [{type: web}]}\n"
    (tmp_path / "leadproof.config.yaml").write_text(bad)
    with pytest.raises(cfgmod.ConfigError) as e:
        cfgmod.load(tmp_path)
    m = str(e.value)
    assert "no signals" in m and "duplicate" in m and "needs a name" in m and "needs urls or sitemap" in m


def test_segment_settings_defaults(seg):
    cfg, st, f = seg
    s = cfgmod.segment_settings(cfg, "clinics")
    assert s["exclude"] == ["casino", "dental"] and s["tone"] == "warm" and s["buyer_roles"] == ["founder"]
    assert cfgmod.segment_settings(cfg, "")["name"] == ""


def test_zero_pages_run_explains_why(tmp_path, monkeypatch):
    """A repeat run inside the refetch window, with a search-only segment and no key, must say plainly why nothing was read."""
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    cfgtext = CFG.replace("  - name: clinics", '''  - name: searchonly
    keywords: [x]
    signals:
      - {name: s, keywords: ["need a thing"], weight: 10}
    sources:
      - {type: search, queries: ["q"]}
  - name: clinics''')
    (tmp_path / "leadproof.config.yaml").write_text(cfgtext)
    cfg = cfgmod.load(tmp_path)
    st = Store(cfg.db_path)
    f = Fetcher(delay=0, transport=lambda u, h, t: PAGES.get(u, (404, {}, b"")), sleep=lambda s: None)
    first = run_find(cfg, st, f)
    assert first["pages"] > 0 and "searchonly" in first["segments_idle"]
    second = run_find(cfg, st, f)
    assert second["pages"] == 0 and second["tasks_new"] == 0 and second["tasks_already_done"] == second["tasks_planned"] > 0
    text = " ".join(second["explain"])
    assert "searchonly" in text and "already finished" in text and "Read pages again" in text
    third = run_find(cfg, st, f, refetch=True)
    assert third["pages"] > 0 and not any("already finished" in x for x in third["explain"])


def test_exhausted_tasks_are_explained(tmp_path, monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    (tmp_path / "leadproof.config.yaml").write_text(CFG)
    cfg = cfgmod.load(tmp_path)
    st = Store(cfg.db_path)
    f = Fetcher(delay=0, transport=lambda u, h, t: PAGES.get(u, (404, {}, b"")), sleep=lambda s: None)
    run_find(cfg, st, f)
    st.db.execute("UPDATE tasks SET state='pending', attempts=3, done_at=?", ("2999-01-01T00:00:00.000000Z",))
    st.db.commit()
    r = run_find(cfg, st, f)
    assert r["pages"] == 0 and r["tasks_failed_waiting"] > 0
    assert any("failed or were blocked" in x for x in r["explain"])
    only = run_find(cfg, st, f, only_segments=["clinics"])
    assert only["tasks_planned"] <= r["tasks_planned"]
