"""Run LeadProof commands from the panel, without typing them.

Three rules shape this file:
  * Only commands listed in REGISTRY can run. The list is by (command, action), not by command name, so `send stop` is runnable and
    `send auto` is not. Nothing here builds an argument list from free text: every value is checked against the field it belongs to.
  * A job is a separate process (`python -m leadproof.cli ...`, or whatever LEADPROOF_JOB_RUNNER names, which is how a private wrapper such as
    scripts/lp.py keeps its own checks). No shell is involved, stdin is closed, output is capped and secrets from the environment are masked on a best-effort basis (a secret printed in another form is not caught).
  * One job at a time. A cancelled or interrupted job is recorded as such.
This module imports no mail-sending code. Commands that send (`send auto`), arm or disarm sending, lift an opt-out, sign in through a browser or start
a long-lived listener are listed in EXCLUDED on purpose; tests/test_jobs.py fails if a new command is added without a decision."""
from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from .util import new_id, now_iso

MAX_LOG_BYTES = 200_000
KEEP_JOBS = 30
STATUSES = ("new", "evidenced", "gated", "approved", "rejected", "exported", "contacted", "suppressed")


def F(name, kind, label, flag=None, help="", choices=None, required=False, default=None, positional=False, lo=None, hi=None):
    return {"name": name, "kind": kind, "label": label, "flag": flag, "help": help, "choices": choices, "required": required,
            "default": default, "positional": positional, "lo": lo, "hi": hi}


def S(argv, title, help, fields=(), tier="safe", phrase=None, group="Advanced", cost=""):
    return {"argv": list(argv), "title": title, "help": help, "fields": list(fields), "tier": tier, "phrase": phrase, "group": group, "cost": cost}


REGISTRY: dict[str, dict] = {
    "doctor": S(["doctor"], "Check my setup", "Checks the config, keys and folders. Changes nothing."),
    "status": S(["status"], "Funnel and last run", "Counts of leads by stage and when the last successful run was."),
    "report": S(["report"], "Numbers report", "Measured funnel numbers."),
    "run": S(["run"], "Find leads", "Fetches the places your config lists, reads them, checks every quote, scores and runs the compliance gate.",
             [F("dry_run", "bool", "Preview only: show the plan, fetch and save nothing", "--dry-run", default=True),
              F("refetch", "bool", "Read pages again even if seen recently", "--refetch"),
              F("search", "choice", "Sources: free = no key needed; key = also web search (stops with an error if the key is missing); auto = web search only if a key is set", "--search", choices=["auto", "free", "key"], default="auto"),
              F("segment", "segments", "Only these areas of your settings (none ticked = all)", "--segment"),
              F("no_notify", "bool", "Do not send a Telegram summary (recommended)", "--no-notify", default=True),
              F("no_backup", "bool", "Do not push to Google (recommended)", "--no-backup", default=True)],
             group="Find", cost="Uses the internet; if AI judging is on it may use your AI key (the cap in budget.max_ai_calls_per_run applies)."),
    "score": S(["score"], "Re-check and re-score", "Re-verifies every quote, re-scores and re-runs the gate."),
    "gate": S(["gate"], "Re-run the compliance gate", "Re-applies every rule to every lead."),
    "verify": S(["verify"], "Re-check saved quotes", "Re-opens the saved pages and checks every quote again."),
    "leads": S(["leads"], "List leads", "Prints leads with evidence and gate results.",
               [F("status", "choice", "Only this status", "--status", choices=list(STATUSES)), F("limit", "int", "How many (most)", "--limit", lo=1, hi=1000)]),
    "export": S(["export"], "Export to a file", "Writes leads, evidence and the opt-out ledger to the exports folder.",
                [F("format", "choice", "Format", "--format", choices=["xlsx", "csv"], default="xlsx")], group="Data"),
    "inbox check": S(["inbox", "check"], "Scan my inbox", "Reads new mail read-only (nothing is marked read, moved or deleted) and records replies and bounces. Needs inbox settings.",
                     group="Replies"),
    "inbox needs": S(["inbox", "needs"], "What needs me", "Counts of new replies and waiting suggestions.", group="Replies"),
    "inbox list": S(["inbox", "list"], "List stored replies", "Replies and suggestions kept locally.", [F("limit", "int", "How many (most)", "--limit", lo=1, hi=500)], group="Replies"),
    "inbox setup": S(["inbox", "setup"], "Check inbox settings", "Checks the settings without connecting.", group="Replies"),
    "send status": S(["send", "status"], "Sending status", "Mode, caps and the kill switch. Sends nothing."),
    "send plan": S(["send", "plan"], "Prepare a batch (sends nothing)", "Freezes a list of ready drafts. Sending is still only the Send tab, after you approve the exact batch.",
                   [F("limit", "int", "At most", "--limit", lo=1, hi=100)]),
    "send stop": S(["send", "stop"], "Stop everything (kill switch)", "Turns the kill switch on. Nothing sends until you resume.",
                   [F("reason", "text", "Why (optional)", "--reason")]),
    "ai status": S(["ai", "status"], "AI status", "Which AI provider and mode are on."),
    "ai plan": S(["ai", "plan"], "AI cost plan", "What an AI run would cost at most. Spends nothing.", [F("limit", "int", "Leads", "--limit", lo=1, hi=500)]),
    "draft list": S(["draft", "list"], "List drafts", "Drafts and their status.", [F("limit", "int", "How many (most)", "--limit", lo=1, hi=500)]),
    "optout list": S(["optout", "list"], "Show the opt-out ledger", "Counts and hashes only.", group="Safety"),
    "optout add": S(["optout", "add"], "Add an opt-out", "Adds an address or a whole domain to the ledger. This only ever adds.",
                    [F("value", "text", "Address or domain", required=True, positional=True), F("note", "text", "Note (optional)", "--note")], group="Safety"),
    "backup zip": S(["backup", "zip"], "Back up now", "Writes a dated zip of your data folder (with a consistent copy of the database) and reads it back to check it. Contains personal data: keep it private.",
                    group="Data"),   # always the default folder: a free-text path here could write personal data into a synced or public folder
    "purge": S(["purge"], "Delete old leads", "Deletes leads older than your retention window (the opt-out ledger is kept).", tier="confirm", phrase="PURGE", group="Safety"),
}

# Subcommands that are not jobs at all, and why. tests/test_jobs.py keeps this, REGISTRY and NEVER in step with the real parser:
# every (command, action) the parser has must be in REGISTRY, in NEVER, or under a command named here.
EXCLUDED = {
    "init": "writes files into a folder; run it once in a terminal",
    "version": "shown in the panel header",
    "ui": "it is the panel",
    "telegram": "the poller never ends; see the Telegram docs",
    "import": "needs a file path from your disk; use the terminal",
    "approve": "has its own buttons on the Leads tab",
    "erase": "removes a person's data: terminal only, on a verified request",
    "reset": "has its own flow (Start fresh): a backup, a one-use token and a typed phrase",
}
# (command, action) pairs that exist in the parser but are never a job.
NEVER = {("send", "auto"), ("send", "disarm"), ("send", "test"), ("send", "bounce"), ("send", "resume"), ("send", "show"),
         ("optout", "reconsent"), ("backup", "login"), ("backup", "token"), ("backup", "push"), ("backup", "pull"), ("backup", "sync"),
         ("inbox", "confirm"), ("inbox", "dismiss"), ("ai", "submit"), ("ai", "run"), ("ai", "jobs"),
         ("draft", "generate"), ("draft", "add"), ("draft", "reply")}
BAD_FLAGS = {"--yes", "--force", "--apply", "--config", "-c", "--include-sent-log", "--hard", "--soft", "--trust-evidence"}


class JobError(Exception):
    pass


def command_key(argv_head) -> str:
    return " ".join(argv_head)


def _clean_text(v, label, limit=200) -> str:
    v = str(v).strip()
    if not v:
        raise JobError(f"{label} is empty")
    if len(v) > limit or any(ord(c) < 32 for c in v):
        raise JobError(f"{label} is too long or has control characters")
    if v.startswith("-"):
        raise JobError(f"{label} cannot start with a dash")
    return v


def build_argv(key: str, values: dict | None, segments=()) -> list[str]:
    """The argument list for one registered command. Blank optional fields are left out. Raises JobError on anything unexpected."""
    spec = REGISTRY.get(key)
    if spec is None:
        raise JobError("that command cannot be run from the panel")
    values = values or {}
    known = {f["name"] for f in spec["fields"]}
    extra = set(values) - known
    if extra:
        raise JobError("unknown field: " + ", ".join(sorted(extra)))
    argv, pos = list(spec["argv"]), []
    for f in spec["fields"]:
        v = values.get(f["name"], None)
        blank = v is None or v == "" or v == [] or v is False
        if blank:
            if f["required"]:
                raise JobError(f"{f['label']} is required")
            continue
        k = f["kind"]
        if k == "bool":
            if v is not True:
                raise JobError(f"{f['label']} must be yes or no")
            out = [f["flag"]]
        elif k == "int":
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise JobError(f"{f['label']} must be a whole number")
            if f["lo"] is not None and n < f["lo"] or f["hi"] is not None and n > f["hi"]:
                raise JobError(f"{f['label']} must be between {f['lo']} and {f['hi']}")
            out = [f["flag"], str(n)]
        elif k == "choice":
            if v not in f["choices"]:
                raise JobError(f"{f['label']}: pick one of {', '.join(f['choices'])}")
            out = [f["flag"], str(v)]
        elif k == "segments":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise JobError(f"{f['label']} must be a list")
            bad = [x for x in v if x not in segments]
            if bad:
                raise JobError("unknown segment: " + ", ".join(bad))
            out = [t for x in v for t in (f["flag"], x)]
        elif k == "text":
            out = [_clean_text(v, f["label"])] if f["positional"] else [f["flag"], _clean_text(v, f["label"])]
        else:
            raise JobError("bad field type")
        (pos if f["positional"] else argv).extend(out)
    return argv + pos


def runner_prefix(cfg) -> list[str]:
    raw = os.environ.get("LEADPROOF_JOB_RUNNER", "").strip()
    if raw:
        try:
            v = json.loads(raw)
            if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
                return v
        except ValueError:
            pass
        return shlex.split(raw)
    return [sys.executable, "-m", "leadproof.cli", "-c", str(getattr(cfg, "root", "."))]


def _secrets(cfg) -> list[str]:
    from .config import load_env
    vals = []
    try:
        env = {**load_env(Path(getattr(cfg, "root", ".")) / ".env"), **os.environ}
    except Exception:
        env = dict(os.environ)
    for k, v in env.items():
        if v and len(v) >= 6 and re.search(r"PASS|SECRET|TOKEN|KEY|PIN", k, re.I):
            vals.append(v)
    return sorted(set(vals), key=len, reverse=True)


def _scrub(line: str, secrets_: list[str]) -> str:
    for s in secrets_:
        line = line.replace(s, "***")
    return line


class JobManager:
    def __init__(self, cfg_getter, is_blocked=lambda: False):
        self._cfg = cfg_getter
        self.is_blocked = is_blocked            # e.g. a send is running
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.procs: dict[str, subprocess.Popen] = {}
        self._load_history()

    # ---- persistence: one small json file per finished job, so a panel restart does not forget what ran
    def _dir(self) -> Path:
        d = Path(self._cfg().data_dir) / "runtime" / "jobs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _save(self, job):
        try:
            keep = {**job, "text": job["text"][-20000:]}        # a listing job can print names and emails: keep only the tail on disk
            (self._dir() / f"{job['id']}.json").write_text(json.dumps(keep), encoding="utf-8")
            files = sorted(self._dir().glob("*.json"), key=lambda p: p.stat().st_mtime)
            for f in files[:-KEEP_JOBS]:
                f.unlink(missing_ok=True)
        except OSError:
            pass

    def _load_history(self):
        try:
            for f in sorted(self._dir().glob("*.json"), key=lambda p: p.stat().st_mtime)[-KEEP_JOBS:]:
                j = json.loads(f.read_text(encoding="utf-8"))
                if j.get("status") == "running":              # the panel died while it ran: say so, do not pretend it finished
                    j["status"] = "interrupted"
                    j["ended"] = j.get("ended") or now_iso()
                    f.write_text(json.dumps(j), encoding="utf-8")
                self.jobs[j["id"]] = j
        except (OSError, ValueError):
            pass

    # ---- queries
    def running(self):
        return next((j for j in self.jobs.values() if j["status"] == "running"), None)

    def view(self, job, full=False) -> dict:
        v = {k: job[k] for k in ("id", "key", "title", "status", "started", "ended", "exit", "shown")}
        v["text"] = job["text"] if full else job["text"][-1500:]
        return v

    def clear_history(self):
        """After a reset: forget finished jobs and delete their files (their output can hold lead names and addresses)."""
        for j in [j for j in self.jobs.values() if j["status"] != "running"]:
            self.jobs.pop(j["id"], None)
        try:
            for f in self._dir().glob("*.json"):
                if f.stem not in self.jobs:
                    f.unlink(missing_ok=True)
        except OSError:
            pass

    def list(self) -> list[dict]:
        return [self.view(j) for j in sorted(self.jobs.values(), key=lambda j: j["started"], reverse=True)[:KEEP_JOBS]]

    # ---- start / cancel
    def start(self, key: str, values: dict | None, segments=()) -> dict:
        spec = REGISTRY.get(key)
        if spec is None:
            raise JobError("that command cannot be run from the panel")
        tail = build_argv(key, values, segments)
        with self.lock:
            cur = self.running()
            if cur:
                raise JobError(f"another job is running: {cur['title']} (started {cur['started']}). Wait for it or stop it first.")
            if self.is_blocked():
                raise JobError("a send is running. Wait for it to finish.")
            cfg = self._cfg()
            cmd = runner_prefix(cfg) + tail
            env = {k: v for k, v in os.environ.items() if k != "LEADPROOF_PANEL_PIN"}
            env.update(PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, shell=False,
                                    cwd=str(getattr(cfg, "root", ".")), **kw)
            job = {"id": new_id()[:12], "key": key, "title": spec["title"], "status": "running", "started": now_iso(), "ended": "", "exit": None,
                   "shown": "leadproof " + " ".join(tail), "text": ""}
            self.jobs[job["id"]] = job
            self.procs[job["id"]] = proc
        self._save(job)
        threading.Thread(target=self._pump, args=(job, proc, _secrets(cfg), int((cfg.get("panel") or {}).get("job_timeout_minutes", 30)) * 60), daemon=True).start()
        return self.view(job)

    def _pump(self, job, proc, secrets_, timeout_s):
        deadline = time.time() + timeout_s
        timer = threading.Timer(timeout_s, lambda: self._kill(proc))
        timer.daemon = True
        timer.start()
        size = 0
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = _scrub(raw.decode("utf-8", "replace"), secrets_)
                size += len(line)
                if size <= MAX_LOG_BYTES:
                    job["text"] += line
                elif not job["text"].endswith("[output cut]\n"):
                    job["text"] += "[output cut]\n"
        finally:
            timer.cancel()
            code = proc.wait()
            job["exit"] = code
            job["ended"] = now_iso()
            if job["status"] == "running":
                job["status"] = "timed out" if time.time() >= deadline else ("done" if code == 0 else "failed")
            self.procs.pop(job["id"], None)
            self._save(job)

    @staticmethod
    def _kill(proc):
        if proc.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10)
            else:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                threading.Timer(5, lambda: proc.poll() is None and os.killpg(os.getpgid(proc.pid), signal.SIGKILL)).start()
        except (OSError, subprocess.SubprocessError):
            pass

    def cancel(self, job_id: str) -> dict:
        job, proc = self.jobs.get(job_id), self.procs.get(job_id)
        if job is None or proc is None or job["status"] != "running":
            raise JobError("that job is not running")
        job["status"] = "cancelled"
        self._kill(proc)
        return self.view(job)
