"""SQLite store. One file, no server. Opt-outs are an append-only ledger."""
from __future__ import annotations

import hmac
import json
import re
import secrets
import sqlite3
from pathlib import Path

from . import SCHEMA_VERSION
from .util import domain_of, new_id, normalize_email, now_iso, sha256

MERGEABLE = ("email", "domain", "company", "name", "role_title", "url", "country", "phone", "notes")
LISTING_HOSTS = ("openstreetmap.org",)
from .emailcheck import FREE as FREE_MAIL
from .errors import UserInputError
PROTECTED_COLUMNS = ("manual_use", "manual_use_email", "mail_dns", "site_dns", "dns_checked_at", "fetch_status")
STATUSES = ("new", "evidenced", "gated", "approved", "rejected", "exported", "contacted", "suppressed")

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS leads (
  id TEXT PRIMARY KEY,
  email TEXT DEFAULT '', email_origin TEXT DEFAULT 'none',
  domain TEXT DEFAULT '', company TEXT DEFAULT '', name TEXT DEFAULT '',
  role_title TEXT DEFAULT '', url TEXT DEFAULT '', country TEXT DEFAULT '',
  phone TEXT DEFAULT '', notes TEXT DEFAULT '',
  source TEXT DEFAULT '', segment TEXT DEFAULT '', status TEXT DEFAULT 'new',
  score REAL DEFAULT 0, score_detail TEXT DEFAULT '[]',
  reviewed INTEGER DEFAULT 0,
  manual_use INTEGER DEFAULT 0, manual_use_email TEXT DEFAULT '',
  created_at TEXT, updated_at TEXT,
  fields_meta TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_leads_email ON leads(email);
CREATE INDEX IF NOT EXISTS idx_leads_domain ON leads(domain);
CREATE TABLE IF NOT EXISTS lead_aliases (alias_id TEXT PRIMARY KEY, lead_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, signal TEXT DEFAULT '',
  quote TEXT NOT NULL, source_url TEXT NOT NULL, fetched_at TEXT,
  snapshot_hash TEXT NOT NULL, verified INTEGER DEFAULT 0, terms_status TEXT DEFAULT '',
  UNIQUE(lead_id, snapshot_hash, quote)
);
CREATE TABLE IF NOT EXISTS provenance (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, lead_id TEXT, action TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS optouts (
  key_hash TEXT PRIMARY KEY, kind TEXT NOT NULL, added_at TEXT, source TEXT DEFAULT '', note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS reconsent_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, key_hash TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS drafts (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, subject TEXT, body TEXT,
  status TEXT DEFAULT 'draft', created_at TEXT, gate TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS gate_results (
  lead_id TEXT PRIMARY KEY, ts TEXT, passed INTEGER, channel TEXT DEFAULT '', reasons TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, key TEXT, payload TEXT,
  state TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, error TEXT DEFAULT '', done_at TEXT DEFAULT '',
  UNIQUE(source, key)
);
CREATE TABLE IF NOT EXISTS ai_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, key TEXT NOT NULL, payload TEXT NOT NULL,
  state TEXT DEFAULT 'pending', note TEXT DEFAULT '', created_at TEXT, done_at TEXT DEFAULT '',
  UNIQUE(kind, key)
);
CREATE TABLE IF NOT EXISTS ai_results (
  lead_id TEXT PRIMARY KEY, mode TEXT, fit REAL, reason TEXT, profile TEXT DEFAULT '{}',
  provider TEXT DEFAULT '', model TEXT DEFAULT '', created_at TEXT
);
CREATE TABLE IF NOT EXISTS send_batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT NOT NULL, draft_ids TEXT NOT NULL, state TEXT DEFAULT 'planned',
  created_at TEXT, approved_hash TEXT DEFAULT '', approved_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sent_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id INTEGER, draft_id TEXT, lead_id TEXT, to_email TEXT,
  sent_at TEXT, message_id TEXT DEFAULT '', result TEXT, detail TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, started_at TEXT, finished_at TEXT,
  ok INTEGER DEFAULT 0, stats TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS contacted (
  key_hash TEXT PRIMARY KEY, first_at TEXT, last_at TEXT, n INTEGER DEFAULT 1, source TEXT DEFAULT ''
);
"""


def optout_key(kind: str, value: str) -> str:
    v = normalize_email(value) if kind == "email" else domain_of(value)
    return sha256(f"{kind}:{v}")


def draft_hash(subject: str, body: str) -> str:
    return sha256(f"{subject or ''}\n--\n{body or ''}")


def draft_reviewed(d) -> bool:
    """True when the draft is the owner's own text (not AI-written), or a person has read this exact subject and body."""
    k = d.keys()
    return "ai" not in k or not d["ai"] or (bool(d["reviewed_hash"]) and d["reviewed_hash"] == draft_hash(d["subject"], d["body"]))


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=30)   # the panel, its background domain check and the CLI share one file: wait for a busy writer
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript(DDL)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(tasks)")}
        lcols = {r[1] for r in self.db.execute("PRAGMA table_info(leads)")}
        for col, ddl in (("manual_use", "INTEGER DEFAULT 0"), ("manual_use_email", "TEXT DEFAULT ''"), ("mail_dns", "TEXT DEFAULT ''"),
                         ("site_dns", "TEXT DEFAULT ''"), ("dns_checked_at", "TEXT DEFAULT ''"), ("fetch_status", "TEXT DEFAULT ''")):
            if col not in lcols:
                self.db.execute(f"ALTER TABLE leads ADD COLUMN {col} {ddl}")
        self.db.execute("UPDATE leads SET domain='' WHERE domain IN (%s)" % ",".join("?" * len(FREE_MAIL)), tuple(FREE_MAIL))   # older runs took gmail.com as a site
        dcols = {r[1] for r in self.db.execute("PRAGMA table_info(drafts)")}
        for col, ddl in (("ai", "INTEGER DEFAULT 0"), ("reviewed_hash", "TEXT DEFAULT ''"), ("note", "TEXT DEFAULT ''")):
            if col not in dcols:
                self.db.execute(f"ALTER TABLE drafts ADD COLUMN {col} {ddl}")     # old rows: ai=0, never reviewed
        if "segment" not in lcols:
            self.db.execute("ALTER TABLE leads ADD COLUMN segment TEXT DEFAULT ''")
        if "done_at" not in cols:  # additive migration for databases made before this column existed
            self.db.execute("ALTER TABLE tasks ADD COLUMN done_at TEXT DEFAULT ''")
        # once: older versions called map-tag addresses "published". Which of them a site also showed was not recorded, so all
        # map leads step down to "provided"; reading the site again restores "published" where the page shows the address.
        # (read first: an INSERT on every open would take the write lock each time)
        if (not self.db.execute("SELECT 1 FROM meta WHERE key='osm_origin_fix'").fetchone()
                and self.db.execute("INSERT OR IGNORE INTO meta VALUES ('osm_origin_fix', '1')").rowcount):
            # a web or search lead can have taken its address from a map entry too: its provenance says so
            self.db.execute("""UPDATE leads SET email_origin='provided' WHERE email_origin='published' AND (source='osm' OR id IN (
                SELECT lead_id FROM provenance WHERE action IN ('provenance','prospect') AND instr(detail, '"source": "osm"')>0))""")
            self.db.execute("""UPDATE ai_jobs SET payload=replace(payload, '"email_origin": "published"', '"email_origin": "provided"')
                WHERE state='pending' AND kind='read' AND instr(payload, '"source": "osm"')>0""")
            # unsent drafts that call the business's own website "OpenStreetMap" are corrected; the changed text must be read again
            self.db.execute("""UPDATE drafts SET body=replace(body, 'OpenStreetMap, a public map (', 'OpenStreetMap, a public map that lists your website (')
                WHERE instr(body, 'a public map (https://www.openstreetmap.org/')=0 AND id NOT IN (SELECT draft_id FROM sent_log WHERE draft_id IS NOT NULL)""")
        cur = self.db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if cur is None:
            self.db.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        elif int(cur[0]) > SCHEMA_VERSION:
            raise RuntimeError(f"Database schema {cur[0]} is newer than this LeadProof ({SCHEMA_VERSION}). Upgrade LeadProof.")
        self.db.commit()
        # the already-contacted ledger's key and (once) its fill from the sent log are written here, at open, never later while a
        # caller is reading: a write in the middle of a read (the gate runs inside the Send overview) can fail with "database is locked"
        self._contacted_key()
        if (not self.db.execute("SELECT 1 FROM meta WHERE key='contacted_backfill'").fetchone()
                and self.db.execute("INSERT OR IGNORE INTO meta VALUES ('contacted_backfill', '1')").rowcount):
            self._backfill_contacted()
        self.db.commit()

    def close(self):
        self.db.close()

    # ---- meta
    def get_meta(self, key, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def set_meta(self, key, value):
        self.db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        self.db.commit()

    def mark_published(self, email: str, domain: str) -> None:
        """The lead's own website (same domain) shows an address that so far only a listing or a file had given."""
        self.db.execute("UPDATE leads SET email_origin='published' WHERE email=? AND email_origin='provided' AND domain=? AND domain!=''", (email, domain))
        self.db.commit()

    # ---- provenance
    def log(self, lead_id: str, action: str, detail: str = ""):
        self.db.execute("INSERT INTO provenance (ts, lead_id, action, detail) VALUES (?,?,?,?)",
                        (now_iso(), lead_id, action, detail))

    # ---- leads
    def resolve_id(self, lead_id: str) -> str:
        r = self.db.execute("SELECT lead_id FROM lead_aliases WHERE alias_id=?", (lead_id,)).fetchone()
        return r[0] if r else lead_id

    def get_lead(self, lead_id: str):
        lead_id = self.resolve_id(lead_id)
        r = self.db.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
        if r is None and len(lead_id) >= 6:  # allow short ids from chat bots
            rows = self.db.execute("SELECT * FROM leads WHERE id LIKE ?", (lead_id + "%",)).fetchall()
            if len(rows) == 1:
                r = rows[0]
        return r

    def set_fetch_status(self, lead_id: str, kind: str) -> None:
        """Why the business's own website could not be read ('' when it was). Written only by the find run."""
        r = self.get_lead(lead_id)
        if r is not None and (r["fetch_status"] or "") != (kind or ""):
            self.log(lead_id, "fetch_status", f"{r['fetch_status'] or 'ok'} -> {kind or 'ok'}")
            self.db.execute("UPDATE leads SET fetch_status=? WHERE id=?", (kind or "", lead_id))
            self.db.commit()

    def find_match(self, *, lead_id="", email="", domain="", url=""):
        """Match order: stable id, alias, normalized email, then domain when neither side has an email."""
        if lead_id:
            r = self.get_lead(lead_id)
            if r is not None and len(lead_id) == 32:
                return r
        email = normalize_email(email)
        if email:
            r = self.db.execute("SELECT * FROM leads WHERE email=?", (email,)).fetchone()
            if r:
                return r
            return None
        domain = domain_of(domain)
        if domain:
            r = self.db.execute("SELECT * FROM leads WHERE domain=? AND email=''", (domain,)).fetchone()
            if r:
                return r
        elif url:                      # a listing with no website and no email: its own record URL is the identity
            return self.db.execute("SELECT * FROM leads WHERE url=? AND domain='' AND email=''", (url,)).fetchone()
        return None

    def add_lead(self, fields: dict, *, lead_id: str | None = None, source: str = "", email_origin: str = "none",
                 ts: str | None = None, field_ts: dict | None = None, status: str = "new", segment: str = "") -> str:
        ts = ts or now_iso()
        lid = lead_id or new_id()
        f = {k: (fields.get(k) or "") for k in MERGEABLE}
        f["email"] = normalize_email(f["email"])
        f["domain"] = domain_of(f["domain"] or (f["email"] if domain_of(f["email"]) not in FREE_MAIL else "") or f["url"])   # gmail.com is not a business's website
        if f["domain"] in LISTING_HOSTS:       # a directory record's own host is not the business's domain
            f["domain"] = ""
        meta = {k: (field_ts or {}).get(k, ts) for k in MERGEABLE if f[k]}
        self.db.execute(
            "INSERT INTO leads (id,email,email_origin,domain,company,name,role_title,url,country,phone,notes,source,segment,status,created_at,updated_at,fields_meta)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (lid, f["email"], email_origin, f["domain"], f["company"], f["name"], f["role_title"], f["url"],
             f["country"], f["phone"], f["notes"], source, segment, status, ts, ts, json.dumps(meta)))
        self.log(lid, "lead_created", f"source={source}")
        self.db.commit()
        return lid

    def update_fields(self, lead_id: str, changes: dict, ts: str | None = None, **extra):
        ts = ts or now_iso()
        r = self.get_lead(lead_id)
        meta = json.loads(r["fields_meta"] or "{}")
        sets, vals = [], []
        for k, v in changes.items():
            if k not in MERGEABLE:
                continue
            if k == "email":
                v = normalize_email(v)
            sets.append(f"{k}=?"); vals.append(v); meta[k] = ts
        for k, v in extra.items():
            if k in PROTECTED_COLUMNS:
                raise ValueError(f"{k} can only be changed through its own method")
            sets.append(f"{k}=?"); vals.append(v)
        sets += ["fields_meta=?", "updated_at=?"]
        vals += [json.dumps(meta), ts, r["id"]]
        self.db.execute(f"UPDATE leads SET {', '.join(sets)} WHERE id=?", vals)
        self.db.commit()

    def set_manual_use(self, lead_id: str, on: bool, actor: str = "panel") -> None:
        """The one writer of the owner's 'use anyway' waiver (it waives only the verified-quote rule). The panel route calls it
        after a person's click; no import, merge, AI job or CLI command does. It is tied to the address at that moment."""
        r = self.get_lead(lead_id)
        if r is None:
            raise KeyError(lead_id)
        self.db.execute("UPDATE leads SET manual_use=?, manual_use_email=?, updated_at=? WHERE id=?",
                        (1 if on else 0, (r["email"] or "") if on else "", now_iso(), r["id"]))
        self.log(r["id"], "manual_use", f"{'on' if on else 'off'} by {actor}; no-evidence waiver, other gate rules still apply")
        self.db.commit()

    def set_dns(self, lead_id: str, mail: str, site: str) -> None:
        """The only writer of the domain-check columns. A confirmed dead domain also goes in the lead's log, so a change is visible."""
        r = self.get_lead(lead_id)
        if r is None:
            raise KeyError(lead_id)
        if (r["mail_dns"] or "") != mail:
            self.log(r["id"], "dns_check", f"mail domain: {r['mail_dns'] or 'unchecked'} -> {mail or 'n/a'}")
        self.db.execute("UPDATE leads SET mail_dns=?, site_dns=?, dns_checked_at=? WHERE id=?", (mail, site, now_iso(), r["id"]))
        self.db.commit()

    def mark_reviewed(self, draft_id: str, actor: str = "panel") -> None:
        """The one writer of a draft's 'a person read this text' mark. It is bound to the exact subject and body: any change to either
        makes it stale. Only the panel routes for a person's click call it; no import, CLI command, skill or AI job does."""
        d = self.db.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
        if d is None:
            raise KeyError(draft_id)
        self.db.execute("UPDATE drafts SET reviewed_hash=? WHERE id=?", (draft_hash(d["subject"], d["body"]), d["id"]))
        self.log(d["lead_id"], "draft", f"text reviewed by {actor}")
        self.db.commit()

    def set_status(self, lead_id: str, status: str, note: str = ""):
        if status not in STATUSES:
            raise ValueError(f"unknown status {status}")
        r = self.get_lead(lead_id)
        if r is None:
            raise KeyError(lead_id)
        self.db.execute("UPDATE leads SET status=?, updated_at=? WHERE id=?", (status, now_iso(), r["id"]))
        self.log(r["id"], "status", f"{r['status']}->{status} {note}".strip())
        self.db.commit()

    def all_leads(self, status: str | None = None):
        if status:
            return self.db.execute("SELECT * FROM leads WHERE status=? ORDER BY score DESC, created_at", (status,)).fetchall()
        return self.db.execute("SELECT * FROM leads ORDER BY score DESC, created_at").fetchall()

    def merge_alias(self, alias_id: str, lead_id: str):
        self.db.execute("INSERT OR REPLACE INTO lead_aliases VALUES (?,?)", (alias_id, lead_id))
        self.db.commit()

    # ---- evidence
    def add_evidence(self, lead_id, quote, source_url, snapshot_hash, signal="", fetched_at=None, verified=0, terms_status=""):
        eid = new_id()
        try:
            self.db.execute(
                "INSERT INTO evidence (id,lead_id,signal,quote,source_url,fetched_at,snapshot_hash,verified,terms_status) VALUES (?,?,?,?,?,?,?,?,?)",
                (eid, lead_id, signal, quote, source_url, fetched_at or now_iso(), snapshot_hash, verified, terms_status))
        except sqlite3.IntegrityError:
            return None
        self.log(lead_id, "evidence_added", f"{signal} {source_url}")
        self.db.commit()
        return eid

    def evidence_for(self, lead_id):
        return self.db.execute("SELECT * FROM evidence WHERE lead_id=? ORDER BY fetched_at", (lead_id,)).fetchall()

    # ---- opt-out ledger (append-only; no delete method exists on purpose)
    def add_optout(self, kind: str, value: str, source: str = "manual", note: str = "", added_at: str | None = None, key_hash: str | None = None):
        if kind not in ("email", "domain"):
            raise ValueError("kind must be email or domain")
        if not key_hash:
            v = (value or "").strip()
            if kind == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", v):
                raise UserInputError(f"{v[:40]!r} is not an email address. Type the whole address, for example name@company.com.")
            if kind == "domain" and not re.fullmatch(r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}", v.lower().removeprefix("www.")):
                raise UserInputError(f"{v[:40]!r} is not a website domain. Type it like company.com (no http://, no spaces).")
        if kind == "domain" and domain_of(value) in FREE_MAIL and not key_hash:
            raise ValueError("a free mail provider cannot be opted out as a whole: opt out the address instead")
        key = key_hash or optout_key(kind, value)
        cur = self.db.execute("INSERT OR IGNORE INTO optouts VALUES (?,?,?,?,?)", (key, kind, added_at or now_iso(), source, note))
        self.db.commit()
        return cur.rowcount == 1

    def is_opted_out(self, email: str = "", domain: str = "") -> bool:
        keys = []
        if email:
            keys += [optout_key("email", email), optout_key("domain", email)]
        if domain:
            keys.append(optout_key("domain", domain))
        if not keys:
            return False
        q = ",".join("?" * len(keys))
        return self.db.execute(f"SELECT 1 FROM optouts WHERE key_hash IN ({q})", keys).fetchone() is not None

    def reconsent(self, kind: str, value: str, reason: str):
        """The only way an opt-out is lifted: explicit, reasoned and logged. Imports and scrapes never call this."""
        if not reason or len(reason.strip()) < 8:
            raise ValueError("Re-consent needs a written reason of at least 8 characters.")
        key = optout_key(kind, value)
        self.db.execute("INSERT INTO reconsent_log (ts,key_hash,reason) VALUES (?,?,?)", (now_iso(), key, reason))
        n = self.db.execute("DELETE FROM optouts WHERE key_hash=?", (key,)).rowcount
        self.db.execute("UPDATE leads SET manual_use=0, manual_use_email='' WHERE manual_use=1")   # lifting an opt-out never revives a waiver
        self.db.commit()
        return n == 1

    def optouts(self):
        return self.db.execute("SELECT * FROM optouts ORDER BY added_at").fetchall()

    def apply_optouts(self) -> int:
        """Run last, after any merge or import. Suppresses every lead the ledger covers."""
        n = 0
        for r in self.db.execute("SELECT id, email, domain, status FROM leads WHERE status!='suppressed'").fetchall():
            if self.is_opted_out(r["email"], r["domain"]):
                self.db.execute("UPDATE leads SET status='suppressed', updated_at=? WHERE id=?", (now_iso(), r["id"]))
                self.log(r["id"], "suppressed", "opt-out ledger")
                n += 1
        self.db.commit()
        return n

    # ---- already-contacted ledger (v2). Keyed hashes of the addresses this engine has mailed. Reset never clears it.
    # It is pseudonymised personal data, not anonymous: the key sits in this same database, so whoever has the file can test an address.
    # `erase` removes a person's entry; only opt-outs outlive an erase.
    def _contacted_key(self) -> bytes:
        row = self.db.execute("SELECT value FROM meta WHERE key='contacted_key'").fetchone()
        if row is None:
            self.db.execute("INSERT OR IGNORE INTO meta VALUES ('contacted_key', ?)", (secrets.token_hex(32),))
            self.db.commit()
            row = self.db.execute("SELECT value FROM meta WHERE key='contacted_key'").fetchone()
        return bytes.fromhex(row[0])

    def contacted_hash(self, email: str) -> str:
        return hmac.new(self._contacted_key(), normalize_email(email).encode("utf-8"), "sha256").hexdigest()

    def mark_contacted(self, email: str, source: str = "send", at: str | None = None, commit: bool = True) -> None:
        if not normalize_email(email):
            return
        at = at or now_iso()
        self.db.execute("""INSERT INTO contacted (key_hash, first_at, last_at, n, source) VALUES (?,?,?,1,?)
                           ON CONFLICT(key_hash) DO UPDATE SET last_at=excluded.last_at, n=n+1""", (self.contacted_hash(email), at, at, source))
        if commit:
            self.db.commit()

    def is_contacted(self, email: str) -> bool:
        if not normalize_email(email):
            return False
        return self.db.execute("SELECT 1 FROM contacted WHERE key_hash=?", (self.contacted_hash(email),)).fetchone() is not None

    def forget_contacted(self, email: str) -> bool:
        """For a verified erasure request only. Never called by reset."""
        n = self.db.execute("DELETE FROM contacted WHERE key_hash=?", (self.contacted_hash(email),)).rowcount
        self.db.commit()
        return n == 1

    def _backfill_contacted(self) -> int:
        """Copy every address in the sent log into the ledger (a database from before 2.0.0 has a sent log and no ledger). Idempotent.
        Called when the database is opened for the first time by 2.0.0, and by a reset just before the sent log is deleted. Never from a read path."""
        n = 0
        for r in self.db.execute("SELECT to_email, MIN(sent_at) a, MAX(sent_at) b FROM sent_log WHERE result='sent' AND COALESCE(to_email,'')<>'' GROUP BY to_email").fetchall():
            h = self.contacted_hash(r["to_email"])
            n += self.db.execute("INSERT OR IGNORE INTO contacted (key_hash, first_at, last_at, n, source) VALUES (?,?,?,1,'sent_log')", (h, r["a"], r["b"])).rowcount
        if n:
            self.db.commit()
        return n

    def contacted_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM contacted").fetchone()[0]

    # ---- reset (three levels)
    RESET_TABLES = ("leads", "lead_aliases", "evidence", "provenance", "drafts", "gate_results", "tasks", "ai_jobs", "ai_results",
                    "send_batches", "runs")
    # statuses a level keeps. reset: only leads you have not approved are cleared. soft: approved-but-unsent are cleared too.
    # Leads you rejected, opted out, exported or contacted stay at both (they are decisions, and re-finding them would undo them).
    RESET_KEEP = {"reset": ("approved", "contacted", "exported", "rejected", "suppressed"), "soft": ("contacted", "exported", "rejected", "suppressed")}

    def _victims(self, level: str) -> list:
        if level == "hard":
            return [r[0] for r in self.db.execute("SELECT id FROM leads")]
        keep = self.RESET_KEEP[level]
        q = ",".join("?" * len(keep))
        return [r[0] for r in self.db.execute(
            f"SELECT id FROM leads WHERE status NOT IN ({q}) AND id NOT IN (SELECT lead_id FROM sent_log WHERE COALESCE(lead_id,'')<>'')", keep)]

    def reset_counts(self, level: str = "hard") -> dict:
        """What a reset at this level would delete. The opt-out ledger and its re-consent log are never touched."""
        v = self._victims(level)
        n = len(v)
        c = {"leads": n}
        for t, col in (("lead_aliases", "lead_id"), ("evidence", "lead_id"), ("provenance", "lead_id"), ("drafts", "lead_id"), ("gate_results", "lead_id")):
            c[t] = sum(self.db.execute(f"SELECT COUNT(*) FROM {t} WHERE {col}=?", (i,)).fetchone()[0] for i in v)
        for t in ("tasks", "ai_jobs", "ai_results") + (("send_batches", "runs") if level == "hard" else ()):
            c[t] = self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        if level == "soft":
            c["send_batches"] = self.db.execute("SELECT COUNT(*) FROM send_batches WHERE id NOT IN (SELECT batch_id FROM sent_log WHERE batch_id IS NOT NULL)").fetchone()[0]
        c["sent_log"] = self.db.execute("SELECT COUNT(*) FROM sent_log").fetchone()[0]
        c["optouts_kept"] = self.db.execute("SELECT COUNT(*) FROM optouts").fetchone()[0]
        c["contacted_kept"] = self.contacted_count()
        return c

    def reset_all(self, level: str = "hard") -> dict:
        """reset: clear leads you have not approved. soft: also clear approved-but-unsent leads. hard: clear everything including the sent log.
        The opt-out ledger is never cleared. Hard is the only level that deletes the sent log (it is what stops a second email to one person)."""
        before = self.reset_counts(level)
        self._backfill_contacted()           # first: the sent log is about to go, and it is what remembers who was emailed
        v = self._victims(level)
        for i in v:
            for t, col in (("lead_aliases", "lead_id"), ("evidence", "lead_id"), ("provenance", "lead_id"), ("drafts", "lead_id"),
                           ("gate_results", "lead_id"), ("leads", "id")):
                self.db.execute(f"DELETE FROM {t} WHERE {col}=?", (i,))
        for t in ("tasks", "ai_jobs", "ai_results"):
            self.db.execute(f"DELETE FROM {t}")
        if level == "soft":
            self.db.execute("DELETE FROM send_batches WHERE id NOT IN (SELECT batch_id FROM sent_log WHERE batch_id IS NOT NULL)")
        if level == "hard":
            for t in ("send_batches", "runs", "sent_log"):
                self.db.execute(f"DELETE FROM {t}")
            from .send import ARM_KEY
            self.db.execute("DELETE FROM meta WHERE key=?", (ARM_KEY,))
        self.db.execute("DELETE FROM meta WHERE key IN ('last_success')")
        self.db.commit()
        self.db.execute("VACUUM")
        return before

    # ---- erase and retention
    def erase_lead(self, lead_id: str, add_optout: bool = True) -> bool:
        r = self.get_lead(lead_id)
        if r is None:
            return False
        if add_optout:
            if r["email"]:
                self.add_optout("email", r["email"], source="erase")
            elif r["domain"]:
                self.add_optout("domain", r["domain"], source="erase")
        lid = r["id"]
        if r["email"] and add_optout:                   # a person's erasure request also clears their entry in the already-contacted ledger
            self.db.execute("DELETE FROM contacted WHERE key_hash=?", (self.contacted_hash(r["email"]),))
        for t in ("evidence", "drafts", "gate_results"):
            self.db.execute(f"DELETE FROM {t} WHERE lead_id=?", (lid,))
        self.db.execute("DELETE FROM lead_aliases WHERE lead_id=?", (lid,))
        self.db.execute("DELETE FROM leads WHERE id=?", (lid,))
        self.db.execute("UPDATE provenance SET detail='' WHERE lead_id=?", (lid,))
        self.log(lid, "erased", "personal data removed; opt-out kept as hash")
        self.db.commit()
        return True

    def purge_expired(self, retention_days: int, snapshot_dir: Path | None = None) -> int:
        from datetime import datetime, timedelta, timezone
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        rows = self.db.execute(
            "SELECT id FROM leads WHERE updated_at < ? AND status IN ('new','evidenced','gated','rejected','approved','suppressed')", (cutoff,)).fetchall()
        for r in rows:
            self.erase_lead(r["id"], add_optout=False)
        if snapshot_dir and Path(snapshot_dir).is_dir():
            live = {x[0] for x in self.db.execute("SELECT DISTINCT snapshot_hash FROM evidence")}
            for f in Path(snapshot_dir).glob("*.txt"):
                if f.stem not in live:
                    f.unlink()
        return len(rows)

    # ---- runs and tasks
    def start_run(self, kind: str) -> int:
        cur = self.db.execute("INSERT INTO runs (kind, started_at) VALUES (?,?)", (kind, now_iso()))
        self.db.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, ok: bool, stats: dict):
        self.db.execute("UPDATE runs SET finished_at=?, ok=?, stats=? WHERE id=?", (now_iso(), int(ok), json.dumps(stats), run_id))
        if ok:
            self.db.execute("INSERT INTO meta VALUES ('last_success', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (now_iso(),))
        self.db.commit()

    def enqueue(self, source: str, key: str, payload: dict) -> bool:
        cur = self.db.execute("INSERT OR IGNORE INTO tasks (source,key,payload) VALUES (?,?,?)", (source, key, json.dumps(payload)))
        self.db.commit()
        return cur.rowcount == 1

    @staticmethod
    def _seg_clause(segments):
        """Task keys start with 'segment|'. With a segment filter only those tasks are touched; without one, all of them."""
        if not segments:
            return "", ()
        return " AND (" + " OR ".join("key LIKE ? ESCAPE '\\'" for _ in segments) + ")", tuple(
            str(sg).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "|%" for sg in segments)

    def pending_tasks(self, limit: int, segments=None):
        """Discovery searches (map and web search) come before page reads, so a fresh search is never starved by an old page queue."""
        clause, args = self._seg_clause(segments)
        return self.db.execute(
            "SELECT * FROM tasks WHERE state='pending' AND attempts<3" + clause +
            " ORDER BY CASE WHEN payload LIKE '%\"type\": \"osm_%' OR payload LIKE '%\"type\": \"search\"%' THEN 0 ELSE 1 END, id LIMIT ?",
            args + (limit,)).fetchall()

    def task_state(self, source: str, key: str) -> str:
        r = self.db.execute("SELECT state, attempts FROM tasks WHERE source=? AND key=?", (source, key)).fetchone()
        return "" if not r else ("exhausted" if r["state"] == "pending" and r["attempts"] >= 3 else r["state"])

    def finish_task(self, task_id: int, state: str, error: str = ""):
        self.db.execute("UPDATE tasks SET state=?, error=?, attempts=attempts+1, done_at=? WHERE id=?", (state, error, now_iso(), task_id))
        self.db.commit()

    def requeue_stale(self, older_than_days: float, force: bool = False, segments=None) -> int:
        """Fetched pages go stale: put finished tasks, and ones that used up their three attempts, back in the queue
        after N days (or all of them with force)."""
        from datetime import datetime, timedelta, timezone
        cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        q = "UPDATE tasks SET state='pending', attempts=0 WHERE (state IN ('done','blocked','error') OR attempts>=3)"
        clause, args = self._seg_clause(segments)
        q += clause
        cur = self.db.execute(q if force else q + " AND done_at < ?", args if force else args + (cutoff,))
        self.db.commit()
        return cur.rowcount
