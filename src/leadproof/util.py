"""Small helpers shared by every module."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import re
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
ROLE_PREFIXES_DEFAULT = (
    "info", "contact", "hello", "sales", "support", "admin", "office", "team",
    "enquiries", "inquiries", "help", "marketing", "hr", "careers", "jobs",
    "billing", "accounts", "mail", "press", "media", "service",
)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-']+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
EMAIL_FIND_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def new_id() -> str:
    return uuid.uuid4().hex


def short_id(lead_id: str) -> str:
    return lead_id[:8]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_email(email: str | None) -> str:
    if not email:
        return ""
    return email.strip().lower()


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email or ""))


def domain_of(value: str | None) -> str:
    """Return a bare registrable-looking host from a URL, email or domain."""
    if not value:
        return ""
    v = value.strip().lower()
    if "@" in v and "/" not in v:
        v = v.rsplit("@", 1)[1]
    if "://" not in v:
        v = "//" + v
    host = urlparse(v).hostname or ""
    return host[4:] if host.startswith("www.") else host


def is_role_address(email: str, prefixes=ROLE_PREFIXES_DEFAULT) -> bool:
    local = normalize_email(email).split("@", 1)[0]
    return local in prefixes or local.split("+", 1)[0] in prefixes


def neutralize(value):
    """Make text safe to open in Excel or Sheets: never let it parse as a formula."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def un_neutralize(value):
    """Reverse neutralize() on import. Only strips a quote we would have added."""
    if isinstance(value, str) and value.startswith("'") and value[1:].startswith(FORMULA_PREFIXES):
        return value[1:]
    return value


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def http_url(value: str) -> bool:
    try:
        p = urlparse(value)
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc)



def restrict_to_owner(path) -> None:
    """Make a file readable by its owner only. chmod cannot do that on Windows, so set the access list there."""
    os.chmod(path, 0o600)
    if os.name != "nt":
        return
    who = subprocess.run(["whoami"], capture_output=True, text=True).stdout.strip()
    done = who and subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{who}:F"], capture_output=True).returncode == 0
    if not done:
        print(f"WARNING: could not restrict {path}; other accounts on this computer may be able to read it", file=sys.stderr)
