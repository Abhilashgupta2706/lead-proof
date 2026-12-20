"""Plain-language errors. Every message the person can see says what went wrong and what to do about it.

`explain(exc)` returns (problem, fix). `format_error(exc)` renders them as two lines starting "Problem:" and "What to do:", which the
command line prints and the panel's job box picks out. No stack traces are shown unless LEADPROOF_DEBUG=1.
"""
from __future__ import annotations

import errno
import re
import sqlite3
import ssl
import urllib.error

CONFLICT_RE = re.compile(r"^(<{7}( |$)|={7}$|>{7}( |$))")

# What to do for each kind of failed fetch (see fetch.classify_fetch_error). {host_kind} text is plain, no codes alone.
FETCH_FIX = {
    "dns": "The name could not be looked up. If every site fails the same way, your internet or DNS is down: check your connection or VPN and run again. If only one site fails, its domain is probably dead and it is safe to ignore.",
    "robots": "The site asks programs not to read it, so LeadProof skips it. Nothing to fix.",
    "ssl": "The site's security certificate is wrong or expired. Nothing to fix on your side; the site owner has to renew it.",
    "network": "Your computer could not reach the internet (or a proxy or firewall blocked it). Check your connection, VPN and proxy settings, then run again. Nothing was lost; failed searches are retried.",
    "timeout": "The site (or your connection) was too slow. Run again later; failed pages are retried on the next run.",
    "http_429": "The server says you are asking too often. Wait ten minutes and run again; lower the number of pages in `budget.max_pages_per_run` if it keeps happening.",
    "http_502": "The server in front of that site is down or busy (a temporary fault on their side). Run again in a few minutes; it is retried automatically.",
    "http_503": "The server is busy or being maintained. Run again in a few minutes; it is retried automatically.",
    "http_504": "The server took too long to answer. Run again in a few minutes; it is retried automatically.",
    "http_404": "That page does not exist (any more). Nothing to fix.",
    "http_403": "The site refused the request. Nothing to fix; do not try to get around it.",
    "http_401": "The site wants a login or a valid key. If this is a search service, check the key in your .env file.",
    "other": "The page could not be read. Run again later; if it keeps failing, see the details under 'failures'.",
}


def fetch_fix(kind: str) -> str:
    if kind in FETCH_FIX:
        return FETCH_FIX[kind]
    if kind.startswith("http_5"):
        return "The server had an error on its side (temporary). Run again in a few minutes; it is retried automatically."
    if kind.startswith("http_4"):
        return "The site refused or could not find the page. Nothing to fix."
    return FETCH_FIX["other"]


def conflict_lines(text: str) -> list[int]:
    return [i for i, ln in enumerate(text.splitlines(), 1) if CONFLICT_RE.match(ln)]


def yaml_problem(path, text: str, err) -> tuple[str, str]:
    """A broken settings file: names the file and the line, and says how to fix it."""
    name = getattr(path, "name", str(path))
    marks = conflict_lines(text)
    if marks:
        shown = ", ".join(str(n) for n in marks[:6]) + (" ..." if len(marks) > 6 else "")
        return (f"{name} still has merge-conflict markers (lines {shown}). That happens when a `git pull` could not combine your own edits with an update, "
                "and it leaves lines starting with <<<<<<<, ======= and >>>>>>> in the file.",
                f"Open {path} in a text editor. Where you see those marker lines, keep the version you want, then delete the markers and the version you do not want. "
                f"If you have not edited {name} yourself, you can instead run `git checkout -- {name}` (this throws away your edits to that one file) and then `git pull` again.")
    mark = getattr(err, "problem_mark", None)
    lines = text.splitlines()
    where, snippet = "", ""
    if mark is not None:
        n = mark.line + 1
        where = f" near line {n}, column {mark.column + 1}"
        if 0 < n <= len(lines):
            snippet = f' ("{lines[n - 1].strip()[:80]}")'
    why = str(getattr(err, "problem", "") or "")
    hint = "Check the indentation (use spaces, never tabs), that every quote is closed, and that each `key:` has a space after the colon."
    if "tab" in why.lower():
        hint = "A tab character is not allowed in this file: replace it with spaces."
    elif "mapping values are not allowed" in why.lower():
        hint = "A line has a second colon in plain text. Put the text in quotes, for example: name: \"Fractional CTO: cloud\"."
    elif "found unexpected end of stream" in why.lower() or "while scanning a quoted" in why.lower():
        hint = "A quote was opened and never closed. Find the line and add the closing quote."
    return (f"{name} cannot be read{where}{snippet}: {why or 'it is not valid YAML'}.",
            f"Open {path}, go to that line, and fix it. {hint} After saving, run again. `leadproof doctor` re-checks the file.")


class UserInputError(ValueError):
    """Something the person typed is not usable. The message already says what to type instead."""


def explain(exc: BaseException) -> tuple[str, str]:
    from .ai import AIConfigError, AIError
    from .config import ConfigError
    from .search_providers import SearchKeyMissing
    msg = str(exc)
    if isinstance(exc, UserInputError):
        return msg, "Correct it and try again. Nothing was changed."
    if isinstance(exc, ConfigError):
        return msg, "Open the file named above, fix what it lists, save, and run again. `leadproof doctor` checks it again."
    if isinstance(exc, SearchKeyMissing):
        low = msg.lower()
        if "refused" in low:
            return (f"The web search service refused your key ({msg}).",
                    "The key in your .env file is wrong, expired or out of quota. Log in to the search provider, copy a fresh key into .env (no spaces or quotes), save, and run again. "
                    "Or choose 'Free sources only' to run without it.")
        return msg, "Add the key to the .env file next to your settings (for example BRAVE_SEARCH_API_KEY=your-key), or choose 'Free sources only'."
    if isinstance(exc, AIConfigError):
        return msg, "Open your settings and .env: set `ai.provider` and put the matching key in .env, or use the /leadproof-judge skill instead of an API key."
    if isinstance(exc, AIError):
        if "could not reach" in msg:
            return f"The AI service could not be reached ({msg}).", "Check your internet connection and run again. Nothing was lost."
        m = re.match(r"(\d{3}) from", msg)
        if m and m.group(1) in ("401", "403"):
            return f"The AI service refused your key ({msg}).", "Check the AI key in .env (copy it again, no spaces or quotes) and that the account has credit, then run again."
        if m and m.group(1) == "429":
            return "The AI service says you are asking too often or are out of quota.", "Wait a few minutes and run again, or check your plan and spending limit."
        return f"The AI step failed: {msg}", "Run again. If it keeps failing, switch off the AI step (`engine.mode: rules`) to carry on without it."
    if isinstance(exc, sqlite3.OperationalError) and "locked" in msg.lower():
        return ("The lead database is in use by something else (another LeadProof run, the panel, or a sync tool such as OneDrive).",
                "Wait a minute for the other job to finish, or close the other LeadProof window, then try again. Nothing was lost. "
                "If it keeps happening, keep the data folder out of OneDrive or Dropbox.")
    if isinstance(exc, sqlite3.OperationalError) and any(x in msg.lower() for x in ("readonly", "read-only", "unable to open", "disk i/o", "disk is full", "database or disk is full")):
        if "full" in msg.lower():
            return "The disk is full, so the lead database could not be written.", "Free some space (or move `data_dir` to a bigger drive) and run again. Your data is not damaged."
        return (f"The lead database file or its folder cannot be written to ({msg}).",
                "Check that the data folder is not read-only, is not inside a protected or synced folder, and that no other program has it locked. Your data is not damaged: do not delete or move it.")
    if isinstance(exc, UnicodeDecodeError):
        return ("A text file is saved in an encoding LeadProof cannot read (often a .env or settings file saved by Notepad or PowerShell as UTF-16).",
                "Open it in Notepad, choose Save As, set Encoding to UTF-8, save, and run again.")
    if isinstance(exc, sqlite3.DatabaseError):
        return ("The lead database file looks damaged or is not a LeadProof database.",
                "Do not delete anything yet. Your backups are zip files in the leadproof-backups folder in your user folder (made by 'Save a backup' on Home or `leadproof backup zip`). "
                "Move the damaged data folder aside (rename it), unzip the newest backup into a new data folder, and run `leadproof doctor`. A backup holds the lead database; your settings file and .env are not in it, so keep those as they are.")
    if isinstance(exc, (urllib.error.URLError, ssl.SSLError, ConnectionError, TimeoutError)):
        return ("The internet request failed: " + _reason(exc) + ".",
                "Check that your internet connection (and VPN or proxy) works, then run again. Nothing was lost; unfinished searches are retried.")
    if isinstance(exc, PermissionError):
        return (f"LeadProof is not allowed to use a file or folder: {exc.filename or msg}.",
                "Close any program that has the file open (Excel, a sync tool), check the folder is not read-only, or choose another `data_dir` in your settings.")
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "The disk is full.", "Free some space (or move `data_dir` to a bigger drive), then run again."
        if exc.errno in (errno.EADDRINUSE, 10048):
            return "The panel's port is already in use.", "An older panel is probably still open. Close its window, or start with `--port 4546`."
        if exc.errno == errno.ENOENT:
            return f"A file or folder was not found: {exc.filename or msg}.", "Check the path in your settings, then run again."
        return f"A file operation failed: {msg}.", "Check the folder exists, is not read-only and the disk has space."
    if isinstance(exc, KeyboardInterrupt):
        return "You stopped it.", "Nothing is broken. Run it again when you like; finished work is kept."
    return (f"Something unexpected went wrong ({type(exc).__name__}: {msg[:160]}).",
            "Run it again. If it repeats, run `leadproof doctor`, then send the output of `leadproof --version` and this message to whoever supports you. "
            "Set LEADPROOF_DEBUG=1 to see the technical detail.")


def _reason(exc) -> str:
    r = getattr(exc, "reason", None) or exc
    s = str(r)
    if any(x in s.lower() for x in ("getaddrinfo", "name or service", "nodename", "temporary failure in name")):
        return "the computer could not look up the website name (no internet or DNS is down)"
    if "timed out" in s.lower():
        return "the server did not answer in time"
    if "refused" in s.lower():
        return "the server refused the connection"
    return s[:140]


def format_error(exc: BaseException) -> str:
    from .config import ConfigError
    if isinstance(exc, ConfigError) and str(exc).startswith("Problem:") and "\nWhat to do:" in str(exc):
        return str(exc)
    problem, fix = explain(exc)
    return f"Problem: {problem}\nWhat to do: {fix}"
