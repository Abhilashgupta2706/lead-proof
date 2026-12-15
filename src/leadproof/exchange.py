"""Export and import: xlsx and CSV, schema-versioned, merge field by field with a preview.

Rules (docs/export-import.md):
 * Every lead has a stable random id. Matching: id, then normalized email, then domain when neither side has an email.
 * Newer wins per field, using per-field timestamps. Nothing is applied without a preview.
 * Opt-outs are a permanent union and are applied LAST, so no merge can bring someone back.
 * Cells that would be read as formulas are neutralized on write and restored on read.
"""
from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import SCHEMA_VERSION, __version__
from .db import MERGEABLE, STATUSES, Store
from .util import (domain_of, http_url, neutralize, new_id, normalize_email, now_iso, un_neutralize, valid_email)

LEAD_COLS = ["id", "email", "email_origin", "domain", "company", "name", "role_title", "url", "country", "phone", "notes",
             "source", "segment", "status", "score", "reviewed", "created_at", "updated_at", "fields_updated"]
EVID_COLS = ["id", "lead_id", "signal", "quote", "source_url", "fetched_at", "snapshot_hash", "verified", "terms_status"]
OPT_COLS = ["key_hash", "kind", "added_at", "source", "note"]
SHEETS = {"leads": LEAD_COLS, "evidence": EVID_COLS, "optouts": OPT_COLS}
ORIGINS = ("published", "provided", "guess", "none")
MAXLEN = {"notes": 2000, "quote": 600}
BANNER = "CONTAINS PERSONAL DATA. Store it somewhere private. Delete it when you no longer need it."


class ImportError_(ValueError):
    pass


# ---------------------------------------------------------------- export
def collect(store: Store) -> dict:
    leads = []
    for r in store.db.execute("SELECT * FROM leads ORDER BY created_at").fetchall():
        d = {c: r[c] for c in LEAD_COLS if c != "fields_updated"}
        d["fields_updated"] = r["fields_meta"]
        leads.append(d)
    evid = [{c: r[c] for c in EVID_COLS} for r in store.db.execute("SELECT * FROM evidence ORDER BY fetched_at")]
    opts = [{c: r[c] for c in OPT_COLS} for r in store.optouts()]
    return {"leads": leads, "evidence": evid, "optouts": opts}


def _meta_rows():
    return [("schema_version", SCHEMA_VERSION), ("leadproof_version", __version__), ("exported_at", now_iso()),
            ("warning", BANNER)]


def write_xlsx(path, tables: dict) -> Path:
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    ws = wb.create_sheet("README")
    for row in [("LeadProof export",), (BANNER,), ("Do not edit the schema_version cell.",)] + _meta_rows():
        ws.append([neutralize(x) if isinstance(x, str) else x for x in row])
    wm = wb.create_sheet("meta")
    wm.append(["key", "value"])
    for k, v in _meta_rows():
        wm.append([k, v])
    for name, cols in SHEETS.items():
        w = wb.create_sheet(name)
        w.append(cols)
        for row in tables.get(name, []):
            w.append([None])  # reserve row, then fill cell by cell as text
            r = w.max_row
            for i, c in enumerate(cols, 1):
                v = row.get(c, "")
                cell = w.cell(row=r, column=i)
                if isinstance(v, str):
                    cell.value = neutralize(v)
                    cell.data_type = "s"
                else:
                    cell.value = v
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb.save(p)
    return p


def write_csv(path, tables: dict) -> list[Path]:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    names = {"leads": p, "evidence": p.with_name(p.stem + ".evidence.csv"), "optouts": p.with_name(p.stem + ".optouts.csv")}
    out = []
    for name, cols in SHEETS.items():
        with open(names[name], "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["schema_version"] + cols)
            for row in tables.get(name, []):
                w.writerow([SCHEMA_VERSION] + [neutralize(row.get(c, "")) if isinstance(row.get(c, ""), str) else row.get(c, "") for c in cols])
        out.append(names[name])
    return out


def export(store: Store, path, fmt: str | None = None):
    fmt = fmt or ("xlsx" if str(path).lower().endswith(".xlsx") else "csv")
    t = collect(store)
    return write_xlsx(path, t) if fmt == "xlsx" else write_csv(path, t)


# ---------------------------------------------------------------- read
def _clean(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return un_neutralize(v) if isinstance(v, str) else v


def read_xlsx(path) -> dict:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    tables, version = {}, None
    if "meta" in wb.sheetnames:
        for k, v in wb["meta"].iter_rows(min_row=2, values_only=True):
            if k == "schema_version":
                version = v
    for name in SHEETS:
        if name in wb.sheetnames:
            rows = list(wb[name].iter_rows(values_only=True))
            if rows:
                hdr = [str(h) for h in rows[0]]
                tables[name] = [{h: _clean(v) for h, v in zip(hdr, r)} for r in rows[1:] if any(x not in (None, "") for x in r)]
    tables["_version"] = version
    tables["_has_optouts"] = "optouts" in wb.sheetnames
    return tables


def read_csv(path) -> dict:
    p = Path(path)
    names = {"leads": p, "evidence": p.with_name(p.stem + ".evidence.csv"), "optouts": p.with_name(p.stem + ".optouts.csv")}
    tables, version = {}, None
    for name, f in names.items():
        if f.is_file():
            with open(f, newline="", encoding="utf-8-sig") as fh:
                rows = [{(k or "").strip(): _clean(v) for k, v in r.items()} for r in csv.DictReader(fh)]
            for r in rows:
                sv = r.pop("schema_version", None)
                if sv not in (None, "") and version is None:
                    try:
                        version = int(sv)
                    except (TypeError, ValueError):
                        version = "bad"
            tables[name] = rows
    tables["_version"] = version
    tables["_has_optouts"] = names["optouts"].is_file()
    return tables


def read_any(path) -> dict:
    return read_xlsx(path) if str(path).lower().endswith((".xlsx", ".xlsm")) else read_csv(path)


def migrate(tables: dict) -> dict:
    v = tables.get("_version")
    try:
        v = int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        raise ImportError_(f"Unreadable schema_version {v!r}")
    if v is None:
        raise ImportError_("File has no schema_version. Export from LeadProof or add the column, then retry.")
    if v > SCHEMA_VERSION:
        raise ImportError_(f"File is schema {v}; this LeadProof reads up to {SCHEMA_VERSION}. Upgrade LeadProof, never downgrade data.")
    # forward migrations would run here: while v < SCHEMA_VERSION: tables = MIGRATIONS[v](tables); v += 1
    return tables


# ---------------------------------------------------------------- plan
@dataclass
class Plan:
    items: list = field(default_factory=list)       # {action,row,lead_id,diffs}
    rejected: list = field(default_factory=list)    # {line,reason,row}
    fixed: list = field(default_factory=list)       # {line,fix}
    optouts_new: int = 0
    evidence_new: int = 0
    duplicates: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def summary(self) -> dict:
        c = {"new": 0, "merge": 0, "unchanged": 0}
        for i in self.items:
            c[i["action"]] += 1
        return {**c, "rejected": len(self.rejected), "fixed": len(self.fixed), "optouts_new": self.optouts_new,
                "evidence_new": self.evidence_new, "possible_duplicates": len(self.duplicates), "warnings": self.warnings}

    def preview(self) -> str:
        lines = ["IMPORT PREVIEW (nothing applied yet)", json.dumps(self.summary(), indent=2)]
        for i in self.items:
            if i["action"] == "merge":
                lines.append(f"  merge {i['lead_id'][:8]}: " + "; ".join(f"{f}: {o!r} -> {n!r}" for f, (o, n) in i["diffs"].items()))
            elif i["action"] == "new":
                lines.append(f"  new   {i['row'].get('email') or i['row'].get('domain') or i['row'].get('company')}")
        for r in self.rejected:
            lines.append(f"  REJECTED line {r['line']}: {r['reason']}")
        for f in self.fixed:
            lines.append(f"  fixed line {f['line']}: {f['fix']}")
        for d in self.duplicates:
            lines.append(f"  possible duplicate: {d}")
        return "\n".join(lines)

    def error_rows(self) -> list:
        return [{"line": r["line"], "reason": r["reason"], **{k: v for k, v in r["row"].items()}} for r in self.rejected]


def _validate_row(row: dict, line: int, plan: Plan):
    r = {k: ("" if v is None else v) for k, v in row.items()}
    for k in list(r):
        if isinstance(r[k], str):
            r[k] = r[k].strip()
            lim = MAXLEN.get(k, 300 if k != "url" else 2000)
            if len(r[k]) > lim:
                r[k] = r[k][:lim]
                plan.fixed.append({"line": line, "fix": f"{k} truncated to {lim} characters"})
    if r.get("email"):
        r["email"] = normalize_email(r["email"])
        if not valid_email(r["email"]):
            return None, f"invalid email {r['email']!r}"
    if r.get("url") and not http_url(r["url"]):
        return None, f"url must be http or https, got {r['url']!r}"
    if not (r.get("email") or r.get("domain") or r.get("company") or r.get("url")):
        return None, "row has no email, domain, company or url"
    if r.get("status") and r["status"] not in STATUSES:
        plan.fixed.append({"line": line, "fix": f"unknown status {r['status']!r} set to 'new'"})
        r["status"] = "new"
    if r.get("email_origin") not in ORIGINS:
        if r.get("email_origin"):
            plan.fixed.append({"line": line, "fix": f"unknown email_origin {r['email_origin']!r} set to 'none'"})
        r["email_origin"] = "provided" if r.get("email") else "none"
    for k in ("score",):
        try:
            r[k] = float(r.get(k) or 0)
        except (TypeError, ValueError):
            plan.fixed.append({"line": line, "fix": f"{k} not a number, set to 0"})
            r[k] = 0.0
    r["reviewed"] = 1 if str(r.get("reviewed", "")).strip().lower() in ("1", "true", "yes") else 0
    r["domain"] = domain_of(r.get("domain") or r.get("email") or r.get("url"))
    try:
        fu = json.loads(r.get("fields_updated") or "{}")
        if not isinstance(fu, dict):
            raise ValueError
    except ValueError:
        fu = {}
        plan.fixed.append({"line": line, "fix": "fields_updated unreadable, using updated_at"})
    r["_fu"] = fu
    return r, ""


def build_plan(store: Store, tables: dict, *, trust_evidence: bool = False) -> Plan:
    tables = migrate(tables)
    plan = Plan()
    if not tables.get("_has_optouts"):
        plan.warnings.append("This file carries no opt-out ledger. Your local opt-outs still apply, but anyone opted out elsewhere is not covered by this file.")
    seen_ids: dict = {}
    for n, raw in enumerate(tables.get("leads", []), start=2):
        row, err = _validate_row(raw, n, plan)
        if row is None:
            plan.rejected.append({"line": n, "reason": err, "row": raw})
            continue
        m = store.find_match(lead_id=str(row.get("id") or ""), email=row.get("email", ""), domain=row.get("domain", ""))
        if m is None and not row.get("email"):
            pass
        if m is None:
            dup = store.db.execute("SELECT id FROM leads WHERE domain=? AND email!=''", (row["domain"],)).fetchall() if row["domain"] else []
            if dup:
                plan.duplicates.append(f"{row.get('email') or row['domain']} shares domain {row['domain']} with {len(dup)} existing lead(s); imported as separate")
            plan.items.append({"action": "new", "row": row, "lead_id": str(row.get("id") or "") or new_id(), "diffs": {}})
            continue
        local_meta = json.loads(m["fields_meta"] or "{}")
        diffs = {}
        for f in MERGEABLE:
            inc, loc = row.get(f, "") or "", m[f] or ""
            if inc == loc or not inc:
                continue
            its = row["_fu"].get(f) or row.get("updated_at") or ""
            lts = local_meta.get(f, "")
            if not loc or its > lts:
                diffs[f] = (loc, inc)
        plan.items.append({"action": "merge" if diffs else "unchanged", "row": row, "lead_id": m["id"], "diffs": diffs})
    known = {r[0] for r in store.db.execute("SELECT key_hash FROM optouts")}
    for o in tables.get("optouts", []):
        if o.get("key_hash") and o["key_hash"] not in known and o.get("kind") in ("email", "domain"):
            plan.optouts_new += 1
    if tables.get("evidence"):
        have = {r[0] for r in store.db.execute("SELECT id FROM evidence")}
        plan.evidence_new = sum(1 for e in tables["evidence"] if e.get("id") not in have and e.get("quote") and http_url(e.get("source_url", "")))
    plan._tables, plan._trust = tables, trust_evidence
    return plan


def apply_plan(store: Store, plan: Plan, snapshot_dir: Path | None = None) -> dict:
    tables, trust = plan._tables, plan._trust
    out = {"created": 0, "merged": 0, "evidence": 0, "optouts": 0, "suppressed": 0}
    idmap = {}
    for it in plan.items:
        row = it["row"]
        if it["action"] == "new":
            lid = store.add_lead(
                {k: row.get(k, "") for k in MERGEABLE}, lead_id=it["lead_id"] if len(it["lead_id"]) == 32 else None,
                source=row.get("source", "import"), segment=row.get("segment", "") or "", email_origin="provided" if row.get("source") == "osm" and row["email_origin"] == "published" else row["email_origin"],   # a map address is never "published by the business" on import
                ts=row.get("created_at") or now_iso(), field_ts=row["_fu"], status=row.get("status") or "new")
            store.db.execute("UPDATE leads SET score=?, reviewed=?, updated_at=? WHERE id=?",
                             (row["score"], row["reviewed"], row.get("updated_at") or now_iso(), lid))
            out["created"] += 1
        else:
            lid = it["lead_id"]
            if it["diffs"]:
                for f, (_o, n) in it["diffs"].items():
                    store.update_fields(lid, {f: n}, ts=row["_fu"].get(f) or row.get("updated_at") or now_iso())
                if "email" in it["diffs"]:
                    store.db.execute("UPDATE leads SET email_origin=? WHERE id=?", (row["email_origin"], lid))
                out["merged"] += 1
            cur = store.get_lead(lid)
            if row.get("segment") and not cur["segment"]:
                store.db.execute("UPDATE leads SET segment=? WHERE id=?", (row["segment"], lid))
            if row.get("status") and (row.get("updated_at") or "") > (cur["updated_at"] or "") and row["status"] in STATUSES:
                store.db.execute("UPDATE leads SET status=?, reviewed=? WHERE id=?", (row["status"], row["reviewed"], lid))
            if row.get("id") and row["id"] != lid and len(str(row["id"])) == 32:
                store.merge_alias(row["id"], lid)
        idmap[str(row.get("id") or "")] = lid
        store.log(lid, "imported", it["action"])
    for e in tables.get("evidence", []):
        lid = idmap.get(str(e.get("lead_id")), store.resolve_id(str(e.get("lead_id") or "")))
        if not store.get_lead(lid) or not e.get("quote") or not http_url(e.get("source_url", "")):
            continue
        verified = 0
        if trust and str(e.get("verified")) in ("1", "True", "true"):
            verified = 1
        elif snapshot_dir and e.get("snapshot_hash"):
            from .evidence import load_snapshot, quote_in_text
            txt = load_snapshot(snapshot_dir, e["snapshot_hash"])
            verified = int(bool(txt) and quote_in_text(e["quote"], txt))
        try:
            store.db.execute("INSERT INTO evidence (id,lead_id,signal,quote,source_url,fetched_at,snapshot_hash,verified,terms_status) VALUES (?,?,?,?,?,?,?,?,?)",
                             (e.get("id") or new_id(), lid, e.get("signal", ""), e["quote"], e["source_url"], e.get("fetched_at") or now_iso(),
                              e.get("snapshot_hash") or "", verified, e.get("terms_status", "")))
            out["evidence"] += 1
        except Exception:
            pass
    # opt-outs: permanent union, then applied last so nothing above can undo them
    for o in tables.get("optouts", []):
        if o.get("key_hash") and o.get("kind") in ("email", "domain"):
            if store.add_optout(o["kind"], "", source=o.get("source") or "import", note=o.get("note", ""),
                                added_at=o.get("added_at") or now_iso(), key_hash=o["key_hash"]):
                out["optouts"] += 1
    store.db.commit()
    out["suppressed"] = store.apply_optouts()
    return out
