import json
import os
import subprocess

from leadproof.cli import main


def assert_private(path):
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0
        return
    who = subprocess.run(["whoami"], capture_output=True, text=True).stdout.strip().lower()
    acl = subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout.replace(str(path), "")
    entries = [line.strip().lower() for line in acl.splitlines() if ":(" in line]
    assert len(entries) == 1 and entries[0].startswith(who), entries
    path.read_bytes()                       # the owner can still read and rewrite it
    path.write_bytes(path.read_bytes())


def test_init_doctor_dry_run(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    assert_private(tmp_path / ".env")
    assert ".env" in (tmp_path / ".gitignore").read_text()
    assert main(["init"]) == 1                      # refuses to overwrite
    assert main(["doctor"]) == 0
    capsys.readouterr()
    assert main(["--json", "run", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["dry_run"] and out["planned_fetches"] == 3 and out["model_calls"] == 0


def test_doctor_flags_problems(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "leadproof.config.yaml").write_text("version: 1\nsources: []\nsignals: []\ncompliance: {packs: [strict], personal_email: maybe}\n")
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "personal_email" in out and "no signals" in out and "sender_name" in out


def test_export_import_via_cli(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    from leadproof import config, db
    cfg = config.load(tmp_path)
    s = db.Store(cfg.db_path); s.add_lead({"email": "a@x.example", "company": "A"}); s.close()
    out = tmp_path / "o.xlsx"
    assert main(["export", "--out", str(out)]) == 0
    assert_private(out)
    s = db.Store(cfg.db_path); s.erase_lead(s.all_leads()[0]["id"], add_optout=False); s.close()
    capsys.readouterr()
    assert main(["import", str(out)]) == 0
    assert "Nothing applied" in capsys.readouterr().out and db.Store(cfg.db_path).all_leads() == []
    assert main(["import", str(out), "--apply"]) == 0
    assert len(db.Store(cfg.db_path).all_leads()) == 1


def test_optout_cli_suppresses(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    from leadproof import config, db
    cfg = config.load(tmp_path)
    s = db.Store(cfg.db_path); lid = s.add_lead({"email": "a@x.example"}); s.close()
    main(["optout", "add", "a@x.example"])
    assert db.Store(cfg.db_path).get_lead(lid)["status"] == "suppressed"
    assert main(["optout", "reconsent", "a@x.example", "--reason", "x"]) == 1      # too short a reason: refused
    assert main(["optout", "reconsent", "a@x.example", "--reason", "Asked in writing on 12 Dec"]) == 0


def test_examples_are_valid_configs(tmp_path):
    from pathlib import Path
    from leadproof import config
    for f in (Path(__file__).resolve().parents[1] / "examples").glob("*.yaml"):
        d = tmp_path / f.stem
        d.mkdir()
        (d / "leadproof.config.yaml").write_text(f.read_text())
        config.load(d)   # raises on any invalid config


def test_draft_warning_is_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    p = tmp_path / "leadproof.config.yaml"
    p.write_text(p.read_text().replace("draft:\n", "draft:\n  warning: 'Get written approval before client work.'\n", 1))
    assert main(["draft", "generate"]) == 0
    assert "WARNING: Get written approval before client work." in capsys.readouterr().err
    main(["draft", "list"])
    assert "WARNING" not in capsys.readouterr().err


def test_doctor_agent_provider_needs_no_key_and_prints_no_empty_name(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    cfgp = tmp_path / "leadproof.config.yaml"
    cfgp.write_text(cfgp.read_text() + "\nai:\n  provider: agent\n")
    capsys.readouterr()
    main(["doctor"])
    out = capsys.readouterr().out
    assert "AI:  is not set" not in out and "is not set; `--ai`" not in out
