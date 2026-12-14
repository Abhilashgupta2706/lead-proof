"""Back up to the user's own Google Sheet (drive.file scope, user's own OAuth client). One-way push, pull to restore.

LeadProof never owns a Google app. You create the OAuth client in your own Google Cloud project
(docs/modes/google-backup.md). If the app stays in "Testing", Google expires refresh tokens after 7 days:
publish it to Production, and watch the "last successful run" banner.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from . import SCHEMA_VERSION
from .exchange import LEAD_COLS, EVID_COLS, OPT_COLS, SHEETS, apply_plan, build_plan, collect
from .util import neutralize, now_iso, un_neutralize

SCOPE = "https://www.googleapis.com/auth/drive.file"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
CELL_LIMIT = 49000
CHUNK = 2000


class GoogleError(RuntimeError):
    pass


class GoogleAuthExpired(GoogleError):
    pass


def default_http(method, url, headers=None, body=None):
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    h = dict(headers or {})
    if isinstance(body, dict) and "Content-Type" not in h:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": raw.decode("utf-8", "replace")[:300]}


class GoogleBackup:
    def __init__(self, store, cfg, http=None, env=None):
        self.store, self.cfg = store, cfg
        self.http = http or default_http
        env = env or os.environ
        self.client_id, self.client_secret = env.get("GOOGLE_CLIENT_ID", ""), env.get("GOOGLE_CLIENT_SECRET", "")
        self.token_path = Path(cfg.data_dir) / "google-token.json"
        self.env_refresh = env.get("GOOGLE_REFRESH_TOKEN", "")  # used by CI runners

    # ---- auth
    def _need_client(self):
        if not (self.client_id and self.client_secret):
            raise GoogleError("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env (your own OAuth client; see docs/modes/google-backup.md).")

    def login(self, open_browser: bool = True, port: int = 0) -> str:
        """Loopback OAuth with PKCE. Stores only a refresh token, mode 0600."""
        self._need_client()
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        got: dict = {}

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                got.update({k: v[0] for k, v in q.items()})
                self.send_response(200); self.send_header("Content-Type", "text/plain"); self.end_headers()
                self.wfile.write(b"LeadProof is connected. You can close this tab.")

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", port), H)
        redirect = f"http://127.0.0.1:{srv.server_port}"
        url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": self.client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
            "access_type": "offline", "prompt": "consent", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"})
        print("Open this URL to connect your own Google account:\n" + url)
        if open_browser:
            webbrowser.open(url)
        t = threading.Thread(target=srv.handle_request, daemon=True)
        t.start(); t.join(300); srv.server_close()
        if got.get("state") != state or "code" not in got:
            raise GoogleError("Sign-in did not complete (no code or state mismatch).")
        status, tok = self.http("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"},
                                urllib.parse.urlencode({"code": got["code"], "client_id": self.client_id, "client_secret": self.client_secret,
                                                        "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier}).encode())
        if status != 200 or "refresh_token" not in tok:
            raise GoogleError(f"Token exchange failed: {tok}")
        self._save_refresh(tok["refresh_token"])
        return tok["refresh_token"]

    def _save_refresh(self, refresh: str):
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(json.dumps({"refresh_token": refresh, "saved_at": now_iso()}))
        restrict_to_owner(self.token_path)

    def _refresh_token(self) -> str:
        if self.env_refresh:
            return self.env_refresh
        if self.token_path.is_file():
            return json.loads(self.token_path.read_text())["refresh_token"]
        raise GoogleError("Not signed in to Google. Run `leadproof backup login`.")

    def access_token(self) -> str:
        self._need_client()
        status, tok = self.http("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"},
                                urllib.parse.urlencode({"client_id": self.client_id, "client_secret": self.client_secret,
                                                        "refresh_token": self._refresh_token(), "grant_type": "refresh_token"}).encode())
        if status != 200:
            if tok.get("error") == "invalid_grant":
                raise GoogleAuthExpired(
                    "Google rejected the saved sign-in (invalid_grant). If your OAuth app is in Testing mode, tokens expire after "
                    "7 days: publish the app to Production, then run `leadproof backup login` again.")
            raise GoogleError(f"Google token refresh failed: {status} {tok}")
        return tok["access_token"]

    def _api(self, method, url, body=None):
        status, data = self.http(method, url, {"Authorization": f"Bearer {self._tok}"}, body)
        if status == 401:
            raise GoogleAuthExpired("Google access token rejected. Run `leadproof backup login`.")
        if status >= 400:
            raise GoogleError(f"Sheets API {status}: {str(data)[:300]}")
        return data

    # ---- sheet
    def sheet_id(self) -> str:
        return (self.cfg["google"].get("spreadsheet_id") or os.environ.get("LEADPROOF_SHEET_ID", "")
                or self.store.get_meta("google_sheet_id", ""))

    def ensure_sheet(self) -> str:
        sid = self.sheet_id()
        if sid:
            return sid
        if os.environ.get("CI"):
            raise GoogleError("Running in CI with no spreadsheet id. Create the sheet once locally (`leadproof backup push`) and set LEADPROOF_SHEET_ID as a secret, "
                              "otherwise every run would create a new sheet.")
        data = self._api("POST", SHEETS_API, {"properties": {"title": "LeadProof backup (contains personal data)"},
                                              "sheets": [{"properties": {"title": t}} for t in list(SHEETS) + ["meta"]]})
        sid = data["spreadsheetId"]
        self.store.set_meta("google_sheet_id", sid)
        return sid

    @staticmethod
    def _cell(v):
        if isinstance(v, str):
            return neutralize(v)[:CELL_LIMIT]
        return "" if v is None else v

    def push(self) -> dict:
        self._tok = self.access_token()
        sid = self.ensure_sheet()
        tables = collect(self.store)
        counts = {}
        for name, cols in SHEETS.items():
            rows = [cols] + [[self._cell(r.get(c, "")) for c in cols] for r in tables[name]]
            self._api("POST", f"{SHEETS_API}/{sid}/values/{name}:clear", {})
            for i in range(0, len(rows), CHUNK):
                start = i + 1
                self._api("PUT", f"{SHEETS_API}/{sid}/values/{name}!A{start}?valueInputOption=RAW",
                          {"range": f"{name}!A{start}", "majorDimension": "ROWS", "values": rows[i:i + CHUNK]})
            counts[name] = len(rows) - 1
        meta = [["key", "value"], ["schema_version", SCHEMA_VERSION], ["last_push", now_iso()],
                ["last_success", self.store.get_meta("last_success", "")], ["warning", "CONTAINS PERSONAL DATA"]]
        self._api("POST", f"{SHEETS_API}/{sid}/values/meta:clear", {})
        self._api("PUT", f"{SHEETS_API}/{sid}/values/meta!A1?valueInputOption=RAW", {"range": "meta!A1", "values": meta})
        self.store.set_meta("google_last_push", now_iso())
        return {"spreadsheet_id": sid, "url": f"https://docs.google.com/spreadsheets/d/{sid}", **counts}

    def read_tables(self) -> dict:
        self._tok = self.access_token()
        sid = self.sheet_id()
        if not sid:
            raise GoogleError("No backup sheet yet. Run `leadproof backup push` first (or set google.spreadsheet_id).")
        tables = {"_has_optouts": True, "_version": None}
        for name in list(SHEETS) + ["meta"]:
            d = self._api("GET", f"{SHEETS_API}/{sid}/values/{name}?valueRenderOption=UNFORMATTED_VALUE")
            vals = d.get("values", [])
            if name == "meta":
                for r in vals[1:]:
                    if r and r[0] == "schema_version" and len(r) > 1:
                        tables["_version"] = r[1]
                continue
            if not vals:
                tables[name] = []
                continue
            hdr = [str(h) for h in vals[0]]
            rows = []
            for r in vals[1:]:
                r = list(r) + [""] * (len(hdr) - len(r))
                rows.append({h: (un_neutralize(v) if isinstance(v, str) else ("" if v is None else v)) for h, v in zip(hdr, r)})
            tables[name] = rows
        for r in tables.get("leads", []):
            for k in ("phone", "email", "domain", "name", "company", "notes", "role_title", "country"):
                if k in r and not isinstance(r[k], str):
                    r[k] = "" if r[k] == "" else str(r[k])
        return tables

    def pull_plan(self, trust_evidence: bool = True):
        return build_plan(self.store, self.read_tables(), trust_evidence=trust_evidence)

    def sync(self) -> dict:
        """For ephemeral runners (GitHub Actions): pull, merge, push. Opt-outs union both ways."""
        out = {}
        if self.sheet_id():
            plan = self.pull_plan(trust_evidence=True)
            out["pulled"] = apply_plan(self.store, plan, self.cfg.snapshot_dir)
        out["pushed"] = self.push()
        return out
