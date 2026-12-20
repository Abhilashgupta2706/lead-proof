import json
import time

import pytest

from leadproof import config as cfgmod, hn
from leadproof.runner import run_find, plan_tasks

NOW = int(time.time())
STORY = "4242"


def threads(*titles, age=3600):
    return json.dumps({"hits": [{"objectID": str(i + 1), "title": t, "created_at_i": NOW - age} for i, t in enumerate(titles)]}).encode()


def comments(*items):
    return json.dumps({"nbPages": 1, "hits": [{"objectID": str(100 + i), "parent_id": parent, "comment_text": text, "author": "u", "created_at_i": NOW}
                                              for i, (parent, text) in enumerate(items)]}).encode()


def setup(cfg, net, body):
    J = {"Content-Type": "application/json"}
    net.pages[hn.threads_url("Seeking freelancer")] = (200, J, json.dumps({"hits": [{"objectID": STORY, "title": "Ask HN: Freelancer? Seeking freelancer? (December 2026)", "created_at_i": NOW - 3600}]}).encode())
    net.pages[hn.comments_url(STORY, "cto")] = (200, J, body)
    cfg["sources"] = [{"type": "hn", "threads": ["Seeking freelancer"], "keywords": ["cto"], "first_line_contains": ["seeking freelancer"]}]
    cfg["icp"]["keywords"] = []
    cfg["signals"] = [{"name": "needs-cto", "keywords": ["fractional cto"], "weight": 40}]


def test_hn_stated_need_becomes_a_lead_with_a_verified_quote(cfg, store, fetcher, net):
    setup(cfg, net, comments(
        (STORY, 'Acme Robotics | SEEKING FREELANCER | Remote<p>We need a <i>fractional CTO</i> for our seed round. See <a href="https://acme-robotics.example/about" rel="nofollow">acme-robotics.example</a> or write to jobs@acme-robotics.example'),
        (STORY, "Jane Dev | SEEKING WORK | fractional CTO available, jane@jane.example https://jane.example"),
        (STORY, "Free Mail Co | SEEKING FREELANCER | fractional CTO wanted, me@gmail.com"),
        ("999", "SEEKING FREELANCER reply nested under someone else, fractional CTO at https://nested.example"),
        (STORY, "Casino Co | SEEKING FREELANCER | fractional CTO https://casino.example")))
    run_find(cfg, store, fetcher)
    leads = {l["domain"]: l for l in store.all_leads()}
    assert set(leads) == {"acme-robotics.example"}                       # no HN domain, no gmail, no freelancer, no reply, no excluded
    lead = leads["acme-robotics.example"]
    assert lead["source"] == "hn" and lead["email"] == "jobs@acme-robotics.example" and lead["company"] == "Acme Robotics"
    ev = store.evidence_for(lead["id"])
    assert ev and ev[0]["verified"] and "news.ycombinator.com/item?id=100" in str(dict(ev[0]))
    assert not any(c.startswith("https://acme-robotics.example") for c in net.calls)   # the comment is the page; nothing else is fetched


def test_hn_runs_without_any_search_key(cfg, store, fetcher, net, monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY")
    setup(cfg, net, comments())
    cfg["segments"] = [{"name": "s", "sources": [{"type": "hn", "threads": ["Seeking freelancer"]}]}]
    assert [t for t in plan_tasks(cfg) if t[0] == "hn"]


def test_hn_thread_missing_is_a_plain_error(cfg, store, fetcher, net):
    setup(cfg, net, comments())
    net.pages[hn.threads_url("Seeking freelancer")] = (200, {}, threads("Something else"))
    stats = run_find(cfg, store, fetcher)
    assert stats["errors"] >= 1 and not store.all_leads()


def test_hn_config_validation():
    assert cfgmod._check_sources([{"type": "hn"}], "x") and cfgmod._check_sources([{"type": "hn", "threads": []}], "x")
    assert not cfgmod._check_sources([{"type": "hn", "threads": ["Who is hiring"]}], "x")


def test_hn_parsing_helpers():
    assert hn.parse_threads(threads("Ask HN: Seeking freelancer? (X)", "Other"), "seeking freelancer") == [{"id": "1", "title": "Ask HN: Seeking freelancer? (X)"}]
    assert hn.parse_threads(threads("Seeking freelancer", age=200 * 86400), "seeking freelancer") == []     # too old
    assert hn.clean('a<p>b &amp; <a href="https://x.example">x</a>') == "a\nb & x (https://x.example)"
    with pytest.raises(RuntimeError):
        hn.parse_comments("not json", "1")
    with pytest.raises(ValueError):
        hn.comments_url("1; drop", "")



def test_search_modes_free_key_auto(cfg, store, fetcher, net, monkeypatch):
    from leadproof.runner import SEARCH_MODES, run_find as rf
    from leadproof.search_providers import SearchKeyMissing
    cfg["sources"] = [{"type": "search", "queries": ["x"]}]
    assert SEARCH_MODES == ("auto", "free", "key")
    assert not plan_tasks(cfg, search="free") and plan_tasks(cfg, search="key") and plan_tasks(cfg)     # key set by conftest
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY")
    assert not plan_tasks(cfg) and not plan_tasks(cfg, search="free")
    with pytest.raises(SearchKeyMissing) as e:
        rf(cfg, store, fetcher, search="key")                         # missing key: error, nothing planned, nothing fetched
    assert "BRAVE_SEARCH_API_KEY" in str(e.value) and "Nothing was run" in str(e.value) and not net.calls
    with pytest.raises(SearchKeyMissing):
        rf(cfg, store, fetcher, dry_run=True, search="key")
    cfg["sources"], cfg["segments"] = [], [{"name": "s", "sources": [{"type": "search", "queries": ["x"]}]}]
    st = rf(cfg, store, fetcher, search="free")
    assert st["search_mode"] == "free" and any("free sources only" in x for x in st["explain"])
    cfg["segments"], cfg["sources"] = [], [{"type": "hn", "threads": ["Seeking freelancer"]}]
    with pytest.raises(SearchKeyMissing) as e:
        rf(cfg, store, fetcher, search="key")                         # chose keyed run but there is no search source at all
    assert "no web search source" in str(e.value)


def test_cli_search_flag_error_exit(tmp_path, monkeypatch, cfg, capsys):
    from leadproof import cli
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY")
    (cfg.root / ".env").write_text("")
    cfg_path = str(cfg.root / "leadproof.config.yaml")
    rc = cli.main(["-c", cfg_path, "run", "--search", "key", "--quiet"])
    assert rc == 2 and "BRAVE_SEARCH_API_KEY" in capsys.readouterr().err
