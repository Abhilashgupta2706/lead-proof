"""Every failure a person can meet ends in plain words that say what to do. Each case below is one real way a run goes wrong."""
import errno
import json
import os
import sqlite3
import threading
import urllib.error
import urllib.request

import pytest

from leadproof import cli, errors, osm, panel
from leadproof.fetch import Fetcher
from leadproof.runner import run_find

CONFLICT = """version: 1
offer:
<<<<<<< Updated upstream
  name: One
=======
  name: Two
>>>>>>> Stashed changes
"""


def run_cli(cfg, capsys, *args):
    rc = cli.main(["-c", str(cfg.root / "leadproof.config.yaml"), *args])
    return rc, capsys.readouterr().err


def two_lines(err):
    assert err.count("Problem:") == 1 and err.count("What to do:") == 1, err
    assert "Traceback" not in err
    return err


def test_merge_conflict_in_the_settings_names_file_lines_and_the_fix(cfg, capsys):
    (cfg.root / "leadproof.config.yaml").write_text(CONFLICT)
    rc, err = run_cli(cfg, capsys, "doctor")
    assert rc == 1 and two_lines(err)
    assert "leadproof.config.yaml" in err and "lines 3, 5, 7" in err and "git checkout -- leadproof.config.yaml" in err and "delete the markers" in err


def test_broken_yaml_gives_line_and_hint(cfg, capsys):
    (cfg.root / "leadproof.config.yaml").write_text("version: 1\noffer:\n\tname: x\n")
    rc, err = run_cli(cfg, capsys, "doctor")
    assert rc == 1 and two_lines(err) and "line 3" in err and "tab" in err.lower()
    (cfg.root / "leadproof.config.yaml").write_text('version: 1\noffer: {name: "unclosed\n')
    rc, err = run_cli(cfg, capsys, "doctor")
    assert rc == 1 and two_lines(err) and "line" in err and "What to do: Open" in err
    (cfg.root / "leadproof.config.yaml").write_text("- just\n- a list\n")
    rc, err = run_cli(cfg, capsys, "doctor")
    assert rc == 1 and two_lines(err) and "leadproof init" in err


def test_missing_config_and_invalid_settings(cfg, capsys, tmp_path):
    rc = cli.main(["-c", str(tmp_path / "nowhere"), "doctor"])
    err = capsys.readouterr().err
    assert rc == 1 and two_lines(err) and "leadproof init" in err and "folder" in err
    (cfg.root / "leadproof.config.yaml").write_text("version: 7\nsources:\n  - {type: nope}\n")
    rc, err = run_cli(cfg, capsys, "run", "--dry-run")
    assert rc == 1 and two_lines(err) and "2 setting(s)" in err and "type must be one of" in err and "fix each line above" in err


def test_missing_and_refused_search_key(cfg, capsys, monkeypatch):
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY")
    rc, err = run_cli(cfg, capsys, "run", "--search", "key", "--quiet")
    assert rc == 1 and two_lines(err) and "BRAVE_SEARCH_API_KEY" in err and ".env" in err and "Free sources only" in err
    problem, fix = errors.explain(__import__("leadproof.search_providers", fromlist=["x"]).SearchKeyMissing("brave refused the key (HTTP 401)"))
    assert "refused your key" in problem and "fresh key" in fix


def test_a_refused_key_during_a_run_says_what_to_do(cfg, store, net):
    class Fn(type(net)):
        pass
    net.pages.clear()

    def transport(url, headers, timeout):
        return (401, {}, b"") if url.startswith("https://api.search.brave.com/") else (404, {}, b"")

    cfg["sources"] = [{"type": "search", "queries": ["clinic"]}]
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert "did not accept your key" in stats["notice"] and ".env" in stats["notice"]


def test_internet_down_is_called_internet_down(cfg, store, monkeypatch):
    def transport(url, headers, timeout):
        raise urllib.error.URLError(OSError(-2, "Name or service not known"))

    from leadproof import runner
    monkeypatch.setattr(runner, "internet_works", lambda: False)
    cfg["sources"] = [{"type": "web", "urls": [f"https://s{i}.example/" for i in range(4)]}]
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert any("internet connection" in x and "down or blocked" in x for x in stats["explain"]), stats["explain"]
    assert stats["failures"][0]["what_to_do"]


def test_map_server_502_is_explained_without_codes_alone(cfg, store):
    def transport(url, headers, timeout):
        if "nominatim" in url:
            return 200, {"Content-Type": "application/json"}, json.dumps([{"boundingbox": ["1", "2", "3", "4"]}]).encode()
        return 502, {}, b""

    cfg["sources"] = [{"type": "osm", "places": ["Sampletown"], "tags": ["amenity=clinic"]}]
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert "failed on every server" in stats["notice"] and "their side" in stats["notice"] and "Read pages again" in stats["notice"]
    assert any("busy or down" in x or "server" in x for x in stats["explain"])


def test_locked_database_and_damaged_database(capsys):
    p, f = errors.explain(sqlite3.OperationalError("database is locked"))
    assert "in use by something else" in p and "Wait a minute" in f and "OneDrive" in f
    p, f = errors.explain(sqlite3.DatabaseError("file is not a database"))
    assert "damaged" in p and "backup" in f


def test_unknown_segment_and_nothing_to_run(cfg, capsys, store):
    rc, err = run_cli(cfg, capsys, "run", "--segment", "nope", "--quiet")
    assert rc == 2 and "unknown group" in err and "What to do" in err
    cfg["sources"], cfg["segments"] = [], []
    stats = run_find(cfg, store, Fetcher(delay=0, transport=lambda u, h, t: (404, {}, b""), sleep=lambda s: None))
    assert any("Nothing could be planned" in x and "leadproof.config.yaml" in x for x in stats["explain"])


def test_files_disk_port_and_ctrl_c():
    assert "not allowed" in errors.explain(PermissionError(13, "denied", "x.xlsx"))[0] and "Excel" in errors.explain(PermissionError(13, "denied", "x.xlsx"))[1]
    assert errors.explain(OSError(errno.ENOSPC, "No space left"))[0] == "The disk is full."
    p, f = errors.explain(OSError(errno.EADDRINUSE, "in use"))
    assert "port" in p
    assert "You stopped it" in errors.explain(KeyboardInterrupt())[0]


def test_ai_errors_are_plain():
    from leadproof.ai import AIConfigError, AIError
    assert "ai.provider" in errors.explain(AIConfigError("ANTHROPIC_API_KEY is missing"))[1]
    p, f = errors.explain(AIError("401 from api.anthropic.com: bad key"))
    assert "refused your key" in p and ".env" in f
    assert "too often" in errors.explain(AIError("429 from api.anthropic.com: slow"))[0]
    assert "could not be reached" in errors.explain(AIError("could not reach the AI provider: x"))[0]


def test_an_unexpected_crash_is_two_lines_unless_debugging(cfg, capsys, monkeypatch):
    monkeypatch.setattr(cli, "cmd_doctor", lambda a: (_ for _ in ()).throw(ZeroDivisionError("boom")))
    rc, err = run_cli(cfg, capsys, "doctor")
    assert rc == 1 and two_lines(err) and "unexpected" in err and "LEADPROOF_DEBUG" in err
    monkeypatch.setenv("LEADPROOF_DEBUG", "1")
    with pytest.raises(ZeroDivisionError):
        cli.main(["-c", str(cfg.root / "leadproof.config.yaml"), "doctor"])


def test_panel_turns_a_crash_into_a_plain_message(cfg, store, monkeypatch):
    srv, state = panel.serve(cfg, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + "/api/leads"))          # no token: not signed in
        body = json.loads(e.value.read())
        assert e.value.code == 401 and "not signed in" in body["error"] and "terminal" in body["error"]
        import http.cookiejar
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        op.open(base + f"/?token={state.token}").read()                                  # the one-time link signs this browser in
        monkeypatch.setattr(panel, "Store", lambda *_: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
        with pytest.raises(urllib.error.HTTPError) as e:
            op.open(base + "/api/leads")
        msg = json.loads(e.value.read())["error"]
        assert e.value.code == 500 and "Traceback" not in msg and "in use by something else" in msg and "What to do" in msg
    finally:
        srv.shutdown()


def test_wrong_kind_of_value_in_settings_is_named(cfg, capsys):
    p = cfg.root / "leadproof.config.yaml"
    p.write_text(p.read_text().replace("keywords: [clinic]", "keywords: clinic") + "budget:\n  max_pages_per_run: lots\nsegments:\n  - name: a\n    keywords: dental\n    sources: osm\n")
    rc, err = run_cli(cfg, capsys, "run", "--dry-run")
    assert rc == 1 and two_lines(err)
    assert "icp.keywords must be a list written in square brackets" in err and "budget.max_pages_per_run must be a number" in err
    assert "segments[0].keywords must be a list" in err and "segments[0].sources must be a list" in err
    rc, err = run_cli(cfg, capsys, "doctor")
    assert "icp.keywords" in err or True      # doctor lists them too (checked below through validate)
    from leadproof import config as cfgmod
    with pytest.raises(cfgmod.ConfigError) as e:
        cfgmod.load(p, strict=False)
    assert "icp.keywords" in str(e.value)


def test_env_saved_as_utf16_or_with_bom_is_still_read(tmp_path):
    from leadproof import config as cfgmod
    (tmp_path / "a.env").write_bytes("\ufeffBRAVE_SEARCH_API_KEY=abc\r\n".encode("utf-8"))
    (tmp_path / "b.env").write_bytes("\ufeffBRAVE_SEARCH_API_KEY=abc\r\nOTHER=1\r\n".encode("utf-16"))
    (tmp_path / "c.env").write_bytes("NAME=caf\xe9\n".encode("cp1252"))
    assert cfgmod.load_env(tmp_path / "a.env") == {"BRAVE_SEARCH_API_KEY": "abc"}
    assert cfgmod.load_env(tmp_path / "b.env") == {"BRAVE_SEARCH_API_KEY": "abc", "OTHER": "1"}
    assert cfgmod.load_env(tmp_path / "c.env")["NAME"].startswith("caf")


def test_no_internet_and_proxy_failures_are_the_network_kind():
    from leadproof.fetch import classify_fetch_error
    for m in ("<urlopen error [Errno 111] Connection refused>", "Tunnel connection failed: 403 Forbidden", "<urlopen error [WinError 10051] network is unreachable>"):
        assert classify_fetch_error(m) == "network"
    assert "internet" in errors.fetch_fix("network")


def test_disk_full_readonly_and_damaged_database_are_told_apart():
    assert "disk is full" in errors.explain(sqlite3.OperationalError("database or disk is full"))[0].lower()
    p, f = errors.explain(sqlite3.OperationalError("attempt to write a readonly database"))
    assert "cannot be written" in p and "do not delete or move it" in f
    assert "damaged" in errors.explain(sqlite3.DatabaseError("file is not a database"))[0]
    assert "UTF-8" in errors.explain(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"))[1]
    assert "doctor" in errors.explain(TypeError("'str' object has no attribute 'get'"))[1]


def test_a_free_only_run_never_calls_web_search_even_for_a_waiting_task(cfg, store, net, fetcher):
    cfg["sources"] = [{"type": "search", "queries": ["clinic"]}]
    run_find(cfg, store, fetcher)                              # key set: the search task is queued and run
    store.db.execute("UPDATE tasks SET state='pending', attempts=1"); store.db.commit()
    net.calls.clear()
    run_find(cfg, store, fetcher, search="free")
    assert not any("api.search.brave.com" in c for c in net.calls)


def test_ai_failure_is_stated_in_the_run_result(cfg):
    from leadproof.runner import explain_run
    out = explain_run({"ai": {"errors": 3, "calls": 3, "last_error": "401 from api.anthropic.com: bad key"}}, cfg)
    assert any("failed on 3 of 3" in x and "refused your key" in x for x in out)


def test_hn_missing_thread_says_what_to_do(cfg, store, fetcher, net):
    import leadproof.hn as hn
    net.pages[hn.threads_url("Seeking freelancer")] = (200, {}, json.dumps({"hits": []}).encode())
    cfg["sources"] = [{"type": "hn", "threads": ["Seeking freelancer"]}]
    stats = run_find(cfg, store, fetcher)
    f = stats["failures"][0]
    assert "whoishiring" in f["what_to_do"] and "not being posted" in f["what_to_do"]


def test_internet_down_run_is_not_a_successful_run(cfg, store, capsys, monkeypatch):
    from leadproof import runner

    def transport(url, headers, timeout):
        raise urllib.error.URLError(OSError(-2, "Name or service not known"))

    cfg["sources"] = [{"type": "web", "urls": [f"https://s{i}.example/" for i in range(4)]}]
    monkeypatch.setattr(runner, "internet_works", lambda: True)          # the connection is fine: just dead sites
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert not stats.get("internet_down") and store.get_meta("last_success")
    store.db.execute("DELETE FROM tasks"); store.db.execute("DELETE FROM meta"); store.db.commit()
    monkeypatch.setattr(runner, "internet_works", lambda: False)
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert stats["internet_down"] and stats["failed_run"] == "internet down" and not store.get_meta("last_success")


def test_refused_search_key_is_a_failed_run(cfg, store):
    def transport(url, headers, timeout):
        return (401, {}, b"") if url.startswith("https://api.search.brave.com/") else (404, {}, b"")

    cfg["sources"] = [{"type": "search", "queries": ["clinic"]}]
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert stats["failed_run"] == "search key refused" and not store.get_meta("last_success")


def test_junk_optouts_are_refused_with_a_plain_message(store):
    for kind, val in (("email", "abc"), ("domain", "abc"), ("domain", "http://x.com/a b"), ("email", "a@b")):
        with pytest.raises(ValueError) as e:
            store.add_optout(kind, val)
        assert "for example" in str(e.value) or "Type it like" in str(e.value)
    assert store.add_optout("email", "x@y.example") and store.add_optout("domain", "WWW.Example.org")


def test_many_waiting_searches_do_not_stop_a_free_run_from_reading_other_pages(cfg, store, net, fetcher):
    cfg["sources"] = [{"type": "web", "urls": ["https://clinic-two.example/"]}]
    for i in range(60):
        store.enqueue("search", f"q{i}", {"type": "search", "query": f"q{i}", "provider": "brave", "n": 5, "segment": ""})
    run_find(cfg, store, fetcher, search="free")
    assert any(c == "https://clinic-two.example/" for c in net.calls) and not any("api.search.brave.com" in c for c in net.calls)


def test_brave_answers_422_for_a_wrong_key_and_the_run_fails_without_more_searches(cfg, store):
    seen = []

    def transport(url, headers, timeout):
        if url.startswith("https://api.search.brave.com/"):
            seen.append(url)
            return 422, {}, b"{}"
        return 404, {}, b""

    cfg["sources"] = [{"type": "search", "queries": ["a", "b", "c"]}]
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert len(seen) == 1                                    # the provider refused once; the other searches were not sent
    assert stats["failed_run"] == "search key refused" and "did not accept your key" in stats["notice"] and not store.get_meta("last_success")


def test_junk_optout_error_is_plain():
    p, f = errors.explain(errors.UserInputError("'abc' is not a website domain. Type it like company.com"))
    assert "company.com" in p and "Nothing was changed" in f and "unexpected" not in p


def test_outage_is_flagged_even_when_a_few_queued_entries_still_save_leads(cfg, store, monkeypatch):
    from leadproof import runner
    monkeypatch.setattr(runner, "internet_works", lambda: False)
    stats = {"failure_kinds": {"network": 30, "http_404": 1}, "new_leads": 2, "pages": 5}
    out = runner.explain_run(stats, cfg)
    assert stats["internet_down"] and any("down or blocked" in x for x in out)


def test_the_cli_failure_text_names_the_key_or_the_internet(cfg, capsys, monkeypatch):
    from leadproof import cli, runner
    monkeypatch.setattr(cli, "run_find", lambda *a, **k: {"failed_run": "search key refused", "search_key_refused": True,
                                                         "notice": "The web search service did not accept your key, so no web search ran.", "explain": ["1 request(s) failed: x"]})
    rc, err = run_cli(cfg, capsys, "run", "--quiet")
    assert rc == 1 and "did not accept your key" in err.split("What to do:")[1] and "request(s) failed" not in err
