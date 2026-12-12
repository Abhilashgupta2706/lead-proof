"""Snapshots and quote verification. A lead without a verifiable quote is dropped."""
from __future__ import annotations

from pathlib import Path

from .util import norm_ws, sha256


def save_snapshot(snapshot_dir: Path, text: str) -> str:
    h = sha256(text)
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    p = snapshot_dir / f"{h}.txt"
    if not p.exists():
        p.write_text(text, encoding="utf-8")
    return h


def load_snapshot(snapshot_dir: Path, h: str) -> str | None:
    p = snapshot_dir / f"{h}.txt"
    return p.read_text(encoding="utf-8") if p.is_file() else None


def quote_in_text(quote: str, text: str) -> bool:
    q = norm_ws(quote).casefold()
    return len(q) >= 12 and q in norm_ws(text).casefold()


def reverify(store, snapshot_dir: Path) -> dict:
    """Re-open every saved snapshot and confirm each quote is still there. Rows with no local snapshot are counted, not changed."""
    stats = {"checked": 0, "verified": 0, "failed": 0, "missing_snapshot": 0}
    for e in store.db.execute("SELECT id, quote, snapshot_hash FROM evidence").fetchall():
        stats["checked"] += 1
        text = load_snapshot(snapshot_dir, e["snapshot_hash"])
        if text is None:
            # No local snapshot (restored from a backup or a CI runner). Leave the flag as it is: it was either
            # verified when the page was fetched, or imported without --trust-evidence and so is already 0.
            stats["missing_snapshot"] += 1
            continue
        ok = int(quote_in_text(e["quote"], text) and sha256(text) == e["snapshot_hash"])
        store.db.execute("UPDATE evidence SET verified=? WHERE id=?", (ok, e["id"]))
        stats["verified" if ok else "failed"] += 1
    store.db.commit()
    return stats
