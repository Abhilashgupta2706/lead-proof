"""Every failure a person can meet ends in plain words that say what to do. Each case below is one real way a run goes wrong."""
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


def test_internet_down_is_called_internet_down(cfg, store):
    def transport(url, headers, timeout):
        raise urllib.error.URLError(OSError(-2, "Name or service not known"))

    cfg["sources"] = [{"type": "web", "urls": [f"https://s{i}.example/" for i in range(4)]}]
    stats = run_find(cfg, store, Fetcher(delay=0, transport=transport, sleep=lambda s: None))
    assert any("internet connection" in x and "probably down" in x for x in stats["explain"]), stats["explain"]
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
    assert errors.explain(OSError(28, "No space left"))[0] == "The disk is full."
    p, f = errors.explain(OSError(98, "in use"))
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
    monkeypatch.setattr(cli, "cmd_doctor", lambda a: (_ for _ in ()).throw(KeyError("boom")))
    rc, err = run_cli(cfg, capsys, "doctor")
    assert rc == 1 and two_lines(err) and "unexpected" in err and "LEADPROOF_DEBUG" in err
    monkeypatch.setenv("LEADPROOF_DEBUG", "1")
    with pytest.raises(KeyError):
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
