import zipfile

import pytest

from leadproof import cli
from leadproof.db import Store


def seed(store, cfg, sent=False):
    lid = store.add_lead({"email": "a@x.example", "domain": "x.example", "company": "X"}, source="osm")
    store.add_evidence(lid, "our website is slow", "https://x.example", "h", signal="s", verified=1)
    store.enqueue("web", "|https://x.example", {"type": "web", "url": "https://x.example"})
    store.add_optout("domain", "keepme.example")
    store.db.execute("INSERT INTO drafts (id,lead_id,subject,body,status,created_at) VALUES ('d',?, 's','b','ready','2026-12-14T00:00:00.000Z')", (lid,))
    if sent:
        store.db.execute("INSERT INTO sent_log (batch_id,draft_id,lead_id,to_email,sent_at,result) VALUES (1,'d',?,'a@x.example','2026-12-14T00:00:00.000Z','sent')", (lid,))
    store.db.commit()
    cfg.snapshot_dir.mkdir(parents=True, exist_ok=True)
    (cfg.snapshot_dir / "page.txt").write_text("page")
    cfg.export_dir.mkdir(parents=True, exist_ok=True)
    (cfg.export_dir / "x.csv").write_text("a,b")


def run(cfg, *extra):
    return cli.main(["-c", str(cfg.root) if hasattr(cfg, "root") else str(cfg.data_dir.parent), "reset", *extra])


def test_reset_backs_up_clears_and_keeps_the_ledger(cfg, store, tmp_path, capsys):
    seed(store, cfg)
    store.close()
    bk = tmp_path / "backups"
    assert run(cfg, "--yes", "--backup-dir", str(bk)) == 0
    z = next(bk.glob("leadproof-backup-*.zip"))
    names = zipfile.ZipFile(z).namelist()
    assert "leadproof.db" in names and "snapshots/page.txt" in names and "exports/x.csv" in names
    s2 = Store(cfg.db_path)
    assert s2.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0
    assert s2.db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 0
    assert s2.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
    assert s2.is_opted_out("", "keepme.example")                       # the ledger survives
    assert cfg.snapshot_dir.exists() and cfg.export_dir.exists()          # plain reset keeps saved pages and exports


def test_reset_refuses_without_confirmation(cfg, store, tmp_path):
    seed(store, cfg)
    store.close()
    assert run(cfg, "--backup-dir", str(tmp_path / "b")) == 1           # no tty, no --yes
    assert Store(cfg.db_path).db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 1
    assert not (tmp_path / "b").exists()


def test_reset_keeps_a_lead_that_was_sent_to_and_the_sent_log(cfg, store, tmp_path):
    seed(store, cfg, sent=True)
    store.close()
    assert run(cfg, "--yes", "--backup-dir", str(tmp_path / "b")) == 0
    s2 = Store(cfg.db_path)
    assert s2.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 1          # it has a sent-log row, so it stays
    assert s2.db.execute("SELECT COUNT(*) FROM sent_log").fetchone()[0] == 1
    assert run(cfg, "--yes", "--soft", "--backup-dir", str(tmp_path / "b")) == 0
    assert Store(cfg.db_path).db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 1


def test_three_levels_clear_the_right_leads(cfg, store, tmp_path, monkeypatch):
    def mk(name, status):
        lid = store.add_lead({"email": f"{name}@{name}.example", "domain": f"{name}.example", "company": name}, source="osm")
        store.set_status(lid, status, "t")
        return lid
    for n, st in (("fresh", "new"), ("approved", "approved"), ("rejected", "rejected"), ("contacted", "contacted")):
        mk(n, st)
    store.db.commit()
    store.close()
    names = lambda: {r["company"] for r in Store(cfg.db_path).all_leads()}
    assert run(cfg, "--yes", "--backup-dir", str(tmp_path / "b")) == 0
    assert names() == {"approved", "rejected", "contacted"}                   # reset: only the unapproved one goes
    assert run(cfg, "--yes", "--soft", "--backup-dir", str(tmp_path / "b")) == 0
    assert names() == {"rejected", "contacted"}                               # soft: approved-but-unsent goes too
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)     # no terminal: hard refuses
    assert run(cfg, "--hard", "--backup-dir", str(tmp_path / "b")) == 2
    assert names() == {"rejected", "contacted"}


def test_backup_folder_inside_the_data_folder_is_refused(cfg, store):
    seed(store, cfg)
    store.close()
    assert run(cfg, "--yes", "--backup-dir", str(cfg.data_dir / "bk")) == 2


def test_hard_reset_needs_a_terminal_and_the_typed_phrase_and_deletes_the_sent_log(cfg, store, tmp_path, monkeypatch):
    seed(store, cfg, sent=True)
    store.close()
    bk = str(tmp_path / "b")
    assert run(cfg, "--hard", "--yes", "--backup-dir", bk) == 2                 # no terminal (pytest stdin), --yes does not bypass
    assert Store(cfg.db_path).db.execute("SELECT COUNT(*) FROM sent_log").fetchone()[0] == 1
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda *_: "nope")
    assert run(cfg, "--hard", "--backup-dir", bk) == 1
    assert Store(cfg.db_path).db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 1
    monkeypatch.setattr("builtins.input", lambda *_: "HARD RESET")
    assert run(cfg, "--hard", "--backup-dir", bk) == 0
    s2 = Store(cfg.db_path)
    assert s2.db.execute("SELECT COUNT(*) FROM sent_log").fetchone()[0] == 0
    assert s2.db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 0
    assert s2.is_opted_out("", "keepme.example")                                # the opt-out ledger survives a hard reset
    assert any(z.name.startswith("leadproof-backup-") for z in (tmp_path / "b").iterdir())


def test_hard_reset_refuses_while_auto_sending_is_armed(cfg, store, tmp_path, monkeypatch):
    seed(store, cfg, sent=True)
    store.close()
    s0 = Store(cfg.db_path)
    s0.set_meta("auto_armed", '{"until": "2099-01-01T00:00:00.000Z"}')
    s0.close()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda *_: "HARD RESET")
    assert run(cfg, "--hard", "--backup-dir", str(tmp_path / "b")) == 2
