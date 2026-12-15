"""Backup and reset, shared by the CLI (`leadproof reset`, `leadproof backup zip`) and the panel's "Start fresh".

The terminal asks for its confirmation with input(); the panel asks for a single-use token and a typed phrase. Everything that
decides whether a reset may run, and everything it does, is here, so the two cannot drift apart."""
from __future__ import annotations

import datetime
import shutil
import sqlite3
import zipfile
from pathlib import Path

LEVELS = ("reset", "soft", "hard")


class ResetError(Exception):
    pass


def default_backup_dir() -> Path:
    return Path.home() / "leadproof-backups"


def check_allowed(cfg, st, level: str) -> None:
    """Raises ResetError when a reset must not run now. A hard reset is also refused while automatic sending is on or armed."""
    from . import send as sendmod
    if level not in LEVELS:
        raise ResetError("unknown reset level")
    if level == "hard" and (sendmod.arm_state(st) or cfg["sending"].get("mode") == "auto"):
        raise ResetError("automatic sending is on or armed. Turn it off in the panel and in the config first.")


def phrase_for(level: str, counts: dict) -> str:
    return f"HARD RESET {counts['leads']}" if level == "hard" else "RESET"


def make_backup(cfg, st, backup_dir=None) -> Path:
    """A dated zip of the data folder with a consistent copy of the database, read back before it is trusted. Returns its path."""
    data = cfg.data_dir.resolve()
    out = Path(backup_dir).expanduser().resolve() if backup_dir else default_backup_dir()
    if data == out or data in out.parents:
        raise ResetError(f"the backup folder {out} is inside the data folder. Choose one outside it.")
    out.mkdir(parents=True, exist_ok=True)
    zpath = out / f"leadproof-backup-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
    st.db.commit()
    dbcopy = data / "_backup_copy.db"
    try:
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for f in data.rglob("*"):
                if f.is_file() and "runtime" not in f.relative_to(data).parts[:1] and f.name != "leadproof.db" and f.name != "_backup_copy.db" and not f.name.endswith(("-wal", "-shm")):
                    z.write(f, f.relative_to(data).as_posix())
            dst = sqlite3.connect(dbcopy)
            st.db.backup(dst)
            dst.close()
            z.write(dbcopy, "leadproof.db")
    finally:
        dbcopy.unlink(missing_ok=True)
    try:
        import os
        os.chmod(zpath, 0o600)
    except OSError:
        pass
    with zipfile.ZipFile(zpath) as zc:
        if zc.testzip() is not None or "leadproof.db" not in zc.namelist():
            zpath.unlink(missing_ok=True)
            raise ResetError("the backup did not read back correctly, so nothing was deleted.")
    from .util import now_iso
    st.set_meta("last_backup", now_iso())
    return zpath


def execute(cfg, st, level: str, backup_dir=None) -> dict:
    """Back up, then reset. The backup is verified first; the already-contacted ledger is written from the sent log inside reset_all
    before the sent log is deleted. The caller has already confirmed (terminal prompt or panel token and phrase)."""
    check_allowed(cfg, st, level)
    zpath = make_backup(cfg, st, backup_dir)
    done = st.reset_all(level)
    jobs_dir = Path(cfg.data_dir) / "runtime" / "jobs"             # job output can hold lead names and addresses
    if jobs_dir.is_dir():
        shutil.rmtree(jobs_dir, ignore_errors=True)
    if level == "hard":
        for d in (cfg.snapshot_dir, cfg.export_dir):
            if d.is_dir():
                shutil.rmtree(d)
    return {"backup": str(zpath), "cleared": {k: v for k, v in done.items() if k not in ("optouts_kept", "contacted_kept")},
            "optouts_kept": done["optouts_kept"], "contacted_kept": done["contacted_kept"]}
