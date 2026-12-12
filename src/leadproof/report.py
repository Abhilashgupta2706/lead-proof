"""Funnel report. Measured numbers from your own database, nothing estimated."""
from __future__ import annotations

import json
from datetime import datetime, timezone


def stale_hours(store):
    ts = store.get_meta("last_success")
    if not ts:
        return None
    t = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600


def build(store) -> dict:
    q = lambda sql, *a: store.db.execute(sql, a).fetchone()[0]  # noqa: E731
    total = q("SELECT COUNT(*) FROM leads")
    evidenced = q("SELECT COUNT(DISTINCT lead_id) FROM evidence WHERE verified=1")
    contactable = q("SELECT COUNT(*) FROM leads WHERE email!='' AND email_origin IN ('published','provided')")
    passed = q("SELECT COUNT(*) FROM gate_results WHERE passed=1")
    blocked = {}
    for r in store.db.execute("SELECT reasons FROM gate_results WHERE passed=0"):
        for x in json.loads(r[0]):
            blocked[x["rule"]] = blocked.get(x["rule"], 0) + 1
    h = stale_hours(store)
    return {
        "leads_total": total, "with_verified_evidence": evidenced,
        "evidenced_pct": round(100 * evidenced / total, 1) if total else 0.0,
        "contactable_email": contactable, "passed_gate": passed, "blocked_by_rule": blocked,
        "approved": q("SELECT COUNT(*) FROM leads WHERE status='approved'"),
        "drafts_ready": q("SELECT COUNT(*) FROM drafts WHERE status='ready'"),
        "drafts_blocked": q("SELECT COUNT(*) FROM drafts WHERE status='blocked'"),
        "optouts": q("SELECT COUNT(*) FROM optouts"),
        "last_success": store.get_meta("last_success"), "hours_since_success": None if h is None else round(h, 1),
        "stale": h is None or h > 48,
    }


def render(rep: dict) -> str:
    lines = ["LeadProof funnel", "-" * 40,
             f"leads found               {rep['leads_total']}",
             f"with verified evidence    {rep['with_verified_evidence']}  ({rep['evidenced_pct']}%)",
             f"published/provided email  {rep['contactable_email']}",
             f"passed compliance gate    {rep['passed_gate']}",
             f"approved by you           {rep['approved']}",
             f"drafts ready / blocked    {rep['drafts_ready']} / {rep['drafts_blocked']}",
             f"opt-outs on ledger        {rep['optouts']}"]
    if rep["blocked_by_rule"]:
        lines.append("blocked by: " + ", ".join(f"{k}={v}" for k, v in sorted(rep["blocked_by_rule"].items())))
    ls = rep["last_success"] or "never"
    lines.append(f"last successful run       {ls}" + ("   <-- STALE, check your runner" if rep["stale"] else ""))
    return "\n".join(lines)
