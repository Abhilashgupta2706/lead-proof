import csv
import json
import shutil

import pytest
from openpyxl import Workbook, load_workbook

from leadproof import exchange as x
from leadproof.db import Store
from leadproof.runner import run_find


@pytest.fixture
def filled(cfg, store, fetcher):
    run_find(cfg, store, fetcher)
    store.add_optout("email", "gone@elsewhere.example")
    return store


def other_store(tmp_path, name="b.db"):
    return Store(tmp_path / name)


def test_xlsx_roundtrip_into_empty_db(filled, tmp_path):
    p = x.export(filled, tmp_path / "out.xlsx")
    b = other_store(tmp_path)
    plan = x.build_plan(b, x.read_any(p), trust_evidence=True)
    assert plan.summary()["new"] == 2 and plan.optouts_new == 1
    res = x.apply_plan(b, plan)
    assert res["created"] == 2 and res["evidence"] >= 2 and res["optouts"] == 1
    assert {l["id"] for l in b.all_leads()} == {l["id"] for l in filled.all_leads()}   # stable ids survive
    assert b.is_opted_out(email="gone@elsewhere.example")


def test_csv_roundtrip(filled, tmp_path):
    paths = x.export(filled, tmp_path / "out.csv", "csv")
    assert len(paths) == 3
    b = other_store(tmp_path)
    plan = x.build_plan(b, x.read_any(tmp_path / "out.csv"))
    assert plan.summary()["new"] == 2 and not plan.warnings


def test_missing_optout_file_warns_loudly(filled, tmp_path):
    x.export(filled, tmp_path / "o.csv", "csv")
    (tmp_path / "o.optouts.csv").unlink()
    plan = x.build_plan(other_store(tmp_path), x.read_any(tmp_path / "o.csv"))
    assert any("opt-out ledger" in w for w in plan.warnings)


def test_formula_payloads_are_neutralized_on_export_and_restored(store, tmp_path):
    payloads = ['=HYPERLINK("http://evil.example","click")', "+cmd|' /C calc'!A0", "@SUM(1+1)", "-5+5"]
    for i, pl in enumerate(payloads):
        store.add_lead({"email": f"u{i}@x.example", "company": pl, "notes": pl})
    p = x.export(store, tmp_path / "f.xlsx")
    ws = load_workbook(p)["leads"]
    cells = [c.value for row in ws.iter_rows(min_row=2) for c in row if isinstance(c.value, str) and any(c.value.lstrip("'").startswith(q) for q in "=+-@")]
    assert cells and all(v.startswith("'") for v in cells)          # nothing starts with a live formula character
    for row in ws.iter_rows(min_row=2):
        for c in row:
            assert c.data_type != "f"
    x.export(store, tmp_path / "f.csv", "csv")
    for line in open(tmp_path / "f.csv", encoding="utf-8"):
        for field in next(csv.reader([line])):
            assert not field.startswith(("=", "+", "@"))
    b = other_store(tmp_path)
    x.apply_plan(b, x.build_plan(b, x.read_any(p)))
    assert sorted(l["company"] for l in b.all_leads()) == sorted(payloads)      # text comes back intact


def test_newer_wins_per_field_and_preview_changes_nothing(store, tmp_path):
    lid = store.add_lead({"email": "p@x.example", "company": "Old Co", "name": "Pat"}, ts="2026-01-01T00:00:00.000000Z")
    store.update_fields(lid, {"name": "Patricia"}, ts="2026-06-01T00:00:00.000000Z")
    row = {c: "" for c in x.LEAD_COLS}
    row.update(id=lid, email="p@x.example", company="New Co", name="Pat", status="evidenced", email_origin="published", score=3,
               updated_at="2026-03-01T00:00:00.000000Z",
               fields_updated=json.dumps({"company": "2026-03-01T00:00:00.000000Z", "name": "2026-03-01T00:00:00.000000Z"}))
    tables = {"leads": [row], "evidence": [], "optouts": [], "_version": 1, "_has_optouts": True}
    plan = x.build_plan(store, tables)
    assert plan.items[0]["diffs"] == {"company": ("Old Co", "New Co")}      # company: incoming newer wins; name: local newer keeps
    assert store.get_lead(lid)["company"] == "Old Co"                          # preview applied nothing
    x.apply_plan(store, plan)
    r = store.get_lead(lid)
    assert r["company"] == "New Co" and r["name"] == "Patricia"


def test_optouts_are_a_union_applied_last_even_against_newer_data(filled, tmp_path):
    p = x.export(filled, tmp_path / "old.xlsx")
    # an OLD export that contains a lead which was later opted out locally
    lead = filled.all_leads()[0]
    filled.add_optout("domain", lead["domain"])
    filled.apply_optouts()
    assert filled.get_lead(lead["id"])["status"] == "suppressed"
    plan = x.build_plan(filled, x.read_any(p))
    x.apply_plan(filled, plan)
    assert filled.get_lead(lead["id"])["status"] == "suppressed"             # old export cannot bring them back
    assert filled.is_opted_out(domain=lead["domain"])


def test_incoming_optouts_suppress_existing_local_leads(filled, tmp_path):
    b = other_store(tmp_path)
    x.apply_plan(b, x.build_plan(b, x.read_any(x.export(filled, tmp_path / "a.xlsx")), trust_evidence=True))
    victim = b.all_leads()[0]
    src = other_store(tmp_path, "c.db")
    src.add_optout("domain", victim["domain"])
    x.apply_plan(b, x.build_plan(b, x.read_any(x.export(src, tmp_path / "optouts-only.xlsx"))))
    assert b.get_lead(victim["id"])["status"] == "suppressed"


def test_newer_schema_is_refused_and_missing_is_refused(store, tmp_path):
    with pytest.raises(x.ImportError_, match="newer|Upgrade"):
        x.build_plan(store, {"leads": [], "_version": 99})
    with pytest.raises(x.ImportError_, match="no schema_version"):
        x.build_plan(store, {"leads": [], "_version": None})


def test_hand_edited_rows_validated_with_error_report(store):
    good = {"email": "ok@x.example", "company": "OK"}
    rows = [good, {"email": "not-an-email", "company": "A"}, {"email": "u@x.example", "url": "javascript:alert(1)"},
            {"company": ""}, {"email": "s@x.example", "status": "bogus", "score": "abc", "notes": "n" * 5000}]
    tables = {"leads": rows, "_version": 1, "_has_optouts": True}
    plan = x.build_plan(store, tables)
    assert len(plan.rejected) == 3 and plan.summary()["new"] == 2
    reasons = " ".join(r["reason"] for r in plan.rejected)
    assert "invalid email" in reasons and "http or https" in reasons and "no email" in reasons
    fixes = " ".join(f["fix"] for f in plan.fixed)
    assert "status" in fixes and "truncated" in fixes and "score" in fixes
    assert plan.error_rows()[0]["line"] == 3


def test_matching_by_email_then_domain_and_duplicate_listing(store):
    a = store.add_lead({"email": "a@acme.example", "company": "Acme"})
    d = store.add_lead({"domain": "solo.example", "company": "Solo"})
    t = {"leads": [{"email": "A@ACME.example", "company": "Acme"}, {"domain": "solo.example", "company": "Solo"},
                   {"email": "b@acme.example", "company": "Acme"}], "_version": 1, "_has_optouts": True}
    plan = x.build_plan(store, t)
    acts = [i["action"] for i in plan.items]
    assert acts == ["unchanged", "unchanged", "new"]
    assert plan.items[0]["lead_id"] == a and plan.items[1]["lead_id"] == d
    assert plan.duplicates and "acme.example" in plan.duplicates[0]


def test_imported_evidence_is_untrusted_without_snapshot(filled, tmp_path):
    p = x.export(filled, tmp_path / "e.xlsx")
    b = other_store(tmp_path)
    x.apply_plan(b, x.build_plan(b, x.read_any(p)))                      # no --trust-evidence, no local snapshots
    assert b.db.execute("SELECT COUNT(*) FROM evidence WHERE verified=1").fetchone()[0] == 0


def test_alias_prevents_old_id_from_resurrecting(store):
    keep = store.add_lead({"email": "k@x.example"})
    old = "f" * 32
    store.merge_alias(old, keep)
    row = {c: "" for c in x.LEAD_COLS}; row.update(id=old, email="k@x.example", company="Merged", email_origin="published")
    plan = x.build_plan(store, {"leads": [row], "_version": 1, "_has_optouts": True})
    assert plan.items[0]["lead_id"] == keep and plan.summary()["new"] == 0


def test_apps_script_sheet_downloaded_as_xlsx_imports(tmp_path):
    """A Sheet made by modes/google-apps-script, downloaded as .xlsx, is a valid import (all cells are text there)."""
    from openpyxl import Workbook
    wb = Workbook(); wb.remove(wb.active)
    ws = wb.create_sheet("leads"); ws.append(x.LEAD_COLS)
    row = {c: "" for c in x.LEAD_COLS}
    row.update(id="a" * 32, email="info@clinic.example", email_origin="published", domain="clinic.example", company="Clinic", status="evidenced",
               score="40", reviewed="0", created_at="2026-12-01T00:00:00.000000Z", updated_at="2026-12-01T00:00:00.000000Z", fields_updated="{}")
    ws.append([row[c] for c in x.LEAD_COLS])
    we = wb.create_sheet("evidence"); we.append(x.EVID_COLS)
    we.append(["e1", "a" * 32, "sig", "Our website is slow and annoying", "https://clinic.example/", "2026-12-01T00:00:00.000000Z", "h" * 64, "1", "public-pages"])
    wo = wb.create_sheet("optouts"); wo.append(x.OPT_COLS)
    wm = wb.create_sheet("meta"); wm.append(["key", "value"]); wm.append(["schema_version", "1"])
    wb.create_sheet("config")
    p = tmp_path / "from-sheet.xlsx"; wb.save(p)
    b = other_store(tmp_path)
    plan = x.build_plan(b, x.read_any(p), trust_evidence=True)
    assert plan.summary()["new"] == 1 and not plan.rejected
    x.apply_plan(b, plan)
    assert b.get_lead("a" * 32)["score"] == 40 and b.db.execute("SELECT verified FROM evidence").fetchone()[0] == 1
