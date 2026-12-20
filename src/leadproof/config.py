"""Config loading, defaults, validation and a tiny .env reader."""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

CONFIG_NAME = "leadproof.config.yaml"
CONFIG_VERSION = 1

DEFAULTS = {
    "version": CONFIG_VERSION,
    "data_dir": "leadproof-data",
    "offer": {"name": "", "description": "", "sender_name": "", "sender_company": "",
              "postal_address": "", "reply_to": "", "signature_lines": []},
    "icp": {"keywords": [], "exclude_keywords": [], "countries": [], "industries": [], "company_sizes": [], "buyer_roles": [], "regions": []},
    "signals": [],
    "sources": [],
    "segments": [],
    "budget": {"max_pages_per_run": 50, "max_new_leads_per_run": 100,
               "request_delay_seconds": 2.0, "max_extra_pages_per_site": 2, "max_model_spend_usd": 0, "refetch_after_days": 7, "max_ai_calls_per_run": 50},
    "compliance": {"packs": ["strict"], "retention_days": 90, "personal_email": "review",
                   "role_prefixes": [], "allow_terms_violating_sources": False, "region_auto": True,
                   "default_country": ""},
    "draft": {"warning": "", "tone": "plain and direct", "language": "en", "opt_out_line": "If you would rather not hear from me, reply \"stop\" and I will not contact you again.",
              "template": ""},
    "ai": {"provider": "anthropic", "model": "", "base_url": "", "max_output_tokens": 400, "timeout_seconds": 60, "draft_on_approve": True, "draft_provider": "", "draft_model": "", "draft_base_url": "", "gemini_paid_tier_confirmed": False,
           "price_in_per_mtok_usd": 0, "price_out_per_mtok_usd": 0},
    "engine": {"mode": "rules", "min_fit": 40, "snapshot_chars": 6000, "allowed_source_types": ["search", "web"],
               "allowed_hosts": [], "use_plan": False},
    "email_check": {"mx": False, "dns": True},
    "sending": {"mode": "manual", "auto_max_per_run": 10, "auto_max_days": 7, "enabled": False, "preset": "gmail", "daily_cap": 25, "min_gap_seconds": 45, "max_gap_seconds": 180,
             "warmup_start": 5, "warmup_step": 2, "max_failures": 3,
             "timezone": "UTC", "window": None},
    "inbox": {"enabled": False, "mailbox": "INBOX", "port": 993, "allowed_users": [], "max_per_run": 100, "retention_days": 90},
    "google": {"backup": False, "spreadsheet_id": ""},
    "telegram": {"enabled": False, "chat_id": ""},
    "panel": {"host": "127.0.0.1", "port": 4545},
    # About tab in the panel. Public information only. Set show: false to hide the tab, or replace any part.
    "about": {"show": True,
              "author": "Abhilash Gupta",
              "bio": "Full stack developer and cloud architect in Pune, India. Builds web, cloud and industrial software, and publishes small open-source tools.",
              # Projects of the author that LeadProof uses. Each shows what it is, how it is used, and its own quick setup.
              "used": [{"name": "Humanization Kit", "url": "https://github.com/Abhilashgupta2706/humanization-kit",
                        "text": "An open skill, in the Agent Skills format, that gives an AI agent a method for writing plain text and voice-over scripts. It starts from the real facts, drafts from them, and checks the draft for known AI-writing patterns.",
                        "how": "LeadProof's email prompt follows its rules: plain verbs, no stock words, no dashes, and no claims beyond your offer line.",
                        "install": ["npx skills add abhilashgupta2706/humanization-kit",
                                    "/plugin marketplace add abhilashgupta2706/humanization-kit"]}],
              # Other public projects of the author.
              "projects": [
                         {"name": "intentscout", "url": "https://github.com/Abhilashgupta2706/intentscout",
                          "text": "A free, read-only Claude skill that finds clients, jobs, people to hire or software from public sources. It never posts or messages."},
                         {"name": "lean-token-setup", "url": "https://github.com/Abhilashgupta2706/lean-token-setup",
                          "text": "A Claude Code plugin that cuts token use by routing subagent work to cheaper models and auditing always-on context."},
                         {"name": "reels-shorts-autopilot", "url": "https://github.com/Abhilashgupta2706/reels-shorts-autopilot",
                          "text": "A self-hosted AI agent that writes, animates, reviews and schedules one short video a day."}],
              "links": [{"label": "Portfolio", "url": "https://abhilash-gupta.web.app"},
                        {"label": "X", "url": "https://x.com/abhilashgupta27"},
                        {"label": "Source code", "url": "https://github.com/Abhilashgupta2706/lead-proof"}]},
}

SOURCE_TYPES = ("osm", "hn", "search", "web", "csv")
SEARCH_PROVIDERS = ("brave", "serpapi")
ENGINE_MODES = ("rules", "ai_assisted", "ai_full")


def osm_tag_ok(t) -> bool:
    from .osm import TAG_RE
    return isinstance(t, str) and bool(TAG_RE.match(t))


def _check_sources(sources, prefix):
    errs = []
    for i, s in enumerate(sources):
        t = (s or {}).get("type")
        if t not in SOURCE_TYPES:
            errs.append(f"{prefix}[{i}].type must be one of {SOURCE_TYPES}, got {t!r}")
        elif t == "web" and not (s.get("urls") or s.get("sitemap")):
            errs.append(f"{prefix}[{i}] (web) needs urls or sitemap")
        elif t == "csv" and not s.get("path"):
            errs.append(f"{prefix}[{i}] (csv) needs path")
        elif t == "search" and not (isinstance(s.get("queries"), list) and s["queries"]):
            errs.append(f"{prefix}[{i}] (search) needs a non-empty queries list")
        elif t == "osm" and not (isinstance(s.get("places"), list) and s["places"]):
            errs.append(f"{prefix}[{i}] (osm) needs a non-empty places list, for example [\"Pune, India\"]")
        elif t == "osm" and any(not osm_tag_ok(x) for x in s.get("tags") or []):
            errs.append(f"{prefix}[{i}] (osm) tags must look like key=value, for example amenity=dentist")
        elif t == "hn" and not (isinstance(s.get("threads"), list) and s["threads"] and all(isinstance(x, str) and x.strip() for x in s["threads"])):
            errs.append(f"{prefix}[{i}] (hn) needs a non-empty threads list of title words, for example [\"Seeking freelancer\"]")
        elif t == "search" and (s.get("provider") or "brave") not in SEARCH_PROVIDERS:
            errs.append(f"{prefix}[{i}] (search) provider must be one of {SEARCH_PROVIDERS}")
    return errs


def segment_settings(cfg, name: str = "") -> dict:
    """Effective targeting for one segment. Global exclusions always apply on top of the segment's own."""
    glob = cfg.get("icp", {})
    seg = next((s for s in cfg.get("segments") or [] if s.get("name") == name), None) if name else None
    seg = seg or {}
    return {
        "name": seg.get("name", ""),
        "keywords": list(seg.get("keywords") if seg.get("keywords") is not None else glob.get("keywords") or []),
        "exclude": list(dict.fromkeys((glob.get("exclude_keywords") or []) + (seg.get("exclude_keywords") or []))),
        "signals": seg.get("signals") or cfg.get("signals") or [],
        "offer_line": seg.get("offer_line") or "",
        "score_bonus": float(seg.get("score_bonus") or 0),
        "buyer_roles": seg.get("buyer_roles") or glob.get("buyer_roles") or [],
        "tone": seg.get("tone") or cfg.get("draft", {}).get("tone", ""),
        "regions": seg.get("regions") or glob.get("regions") or [],
    }


class ConfigError(ValueError):
    pass


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def read_text_any(path) -> str:
    """Read a text file saved by Notepad or PowerShell: UTF-8 (with or without a BOM), UTF-16, or Windows-1252 as a last resort."""
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def load_env(path: str | os.PathLike) -> dict:
    """Read KEY=VALUE lines. Does not touch os.environ unless apply_env() is called."""
    env: dict = {}
    p = Path(path)
    if not p.is_file():
        return env
    for raw in read_text_any(p).splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        env[k.strip()] = v
    return env


def apply_env(path: str | os.PathLike) -> None:
    for k, v in load_env(path).items():
        os.environ.setdefault(k, v)


_LIST_KEYS = {"icp": ("industries", "company_sizes", "buyer_roles", "regions", "countries", "keywords", "exclude_keywords"), "compliance": ("packs",),
              "offer": ("signature_lines",)}
_SEG_LISTS = ("keywords", "buyer_roles", "regions", "exclude_keywords", "signals", "sources", "signals_builtin")
_SRC_LISTS = ("queries", "places", "tags", "urls", "threads", "keywords", "first_line_contains", "overpass_servers")
_SECTIONS = ("offer", "icp", "budget", "compliance", "sending", "ai", "engine", "panel", "draft", "google", "telegram", "inbox")
_NUMBERS = ("max_pages_per_run", "max_new_leads_per_run", "request_delay_seconds", "refetch_after_days", "max_ai_calls_per_run", "max_extra_pages_per_site")


def _kind(v) -> str:
    return ("empty" if v is None else "text" if isinstance(v, str) else "a number" if isinstance(v, (int, float)) and not isinstance(v, bool)
            else "yes/no" if isinstance(v, bool) else "a group of settings" if isinstance(v, dict) else "a list")


def type_errors(cfg) -> list[str]:
    """Settings with the wrong kind of value (text where a list is needed, a list where a group is needed...), in plain words."""
    errs: list[str] = []

    def want_list(path, v):
        if v is not None and not isinstance(v, list):
            errs.append(f"{path} must be a list written in square brackets, for example `{path.split('.')[-1].split('[')[0]}: [one, two]`, but it is {_kind(v)} ({str(v)[:40]!r})")

    for sec in _SECTIONS:
        v = cfg.get(sec)
        if v is not None and not isinstance(v, dict):
            errs.append(f"{sec} must be a group of indented `key: value` lines, but it is {_kind(v)} ({str(v)[:40]!r})")
    for sec, keys in _LIST_KEYS.items():
        if isinstance(cfg.get(sec), dict):
            for k in keys:
                want_list(f"{sec}.{k}", cfg[sec].get(k))
    if isinstance(cfg.get("budget"), dict):
        for k in _NUMBERS:
            v = cfg["budget"].get(k)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
                errs.append(f"budget.{k} must be a number, but it is {_kind(v)} ({str(v)[:40]!r})")
    for k in ("signals", "sources", "segments", "signals_builtin"):
        want_list(k, cfg.get(k))

    def check_sources(path, srcs):
        for i, sp_ in enumerate(srcs if isinstance(srcs, list) else []):
            if not isinstance(sp_, dict):
                errs.append(f"{path}[{i}] must be a group of `key: value` lines (for example `type: osm`), but it is {_kind(sp_)}")
                continue
            for k in _SRC_LISTS:
                want_list(f"{path}[{i}].{k}", sp_.get(k))

    check_sources("sources", cfg.get("sources"))
    for i, sg in enumerate(cfg.get("segments") if isinstance(cfg.get("segments"), list) else []):
        if not isinstance(sg, dict):
            errs.append(f"segments[{i}] must be a group of `key: value` lines starting with `name:`, but it is {_kind(sg)}")
            continue
        for k in _SEG_LISTS:
            want_list(f"segments[{i}].{k}", sg.get(k))
        check_sources(f"segments[{i}].sources", sg.get("sources"))
        for j, sig in enumerate(sg.get("signals") if isinstance(sg.get("signals"), list) else []):
            if isinstance(sig, dict):
                want_list(f"segments[{i}].signals[{j}].keywords", sig.get("keywords"))
    for j, sig in enumerate(cfg.get("signals") if isinstance(cfg.get("signals"), list) else []):
        if isinstance(sig, dict):
            want_list(f"signals[{j}].keywords", sig.get("keywords"))
    return errs


def validate(cfg: dict) -> list[str]:
    errs: list[str] = type_errors(cfg)
    if errs:
        return errs                      # the rest of the checks assume the right kinds of value
    if cfg.get("version") != CONFIG_VERSION:
        errs.append(f"version must be {CONFIG_VERSION}")
    for i, s in enumerate(cfg.get("signals") or []):
        if not isinstance(s, dict) or not s.get("name") or not s.get("keywords"):
            errs.append(f"signals[{i}] needs a name and a non-empty keywords list")
    errs += _check_sources(cfg.get("sources") or [], "sources")
    seen = set()
    for i, sg in enumerate(cfg.get("segments") or []):
        nm = (sg or {}).get("name")
        if not nm:
            errs.append(f"segments[{i}] needs a name")
            continue
        if nm in seen:
            errs.append(f"segments[{i}] duplicate name {nm!r}")
        seen.add(nm)
        sigs = sg.get("signals") or cfg.get("signals") or []
        if not sigs and (cfg.get("engine") or {}).get("mode") != "ai_full":
            errs.append(f"segment {nm!r} has no signals and there are no global signals")
        for j, s in enumerate(sg.get("signals") or []):
            if not isinstance(s, dict) or not s.get("name") or not s.get("keywords"):
                errs.append(f"segments[{i}].signals[{j}] needs a name and a non-empty keywords list")
        errs += _check_sources(sg.get("sources") or [], f"segments[{i}].sources")
    from .site_cues import CUES
    for where, names in [("signals_builtin", cfg.get("signals_builtin"))] + [(f"segments[{i}].signals_builtin", (sg or {}).get("signals_builtin")) for i, sg in enumerate(cfg.get("segments") or [])]:
        bad = [n for n in names or [] if n not in CUES]
        if bad:
            errs.append(f"{where} has unknown cue(s) {bad}; known: {sorted(CUES)}")
    sl = (cfg.get("offer") or {}).get("signature_lines") or []
    if not isinstance(sl, list) or len(sl) > 4 or any(not isinstance(x, str) or not x.strip() or len(x) > 120 or "\n" in x for x in sl):
        errs.append("offer.signature_lines must be a list of at most 4 short one-line texts (for example a portfolio link)")
    sdm = cfg.get("sending") or {}
    if sdm.get("mode", "manual") not in ("manual", "auto"):
        errs.append("sending.mode must be 'manual' (a human clicks Send on every batch) or 'auto' (see docs/sending.md)")
    for k, hi in (("auto_max_per_run", 50), ("auto_max_days", 14)):
        if not isinstance(sdm.get(k, 1), int) or not 1 <= sdm.get(k, 1) <= hi:
            errs.append(f"sending.{k} must be 1 to {hi}")
    c = cfg.get("compliance", {})
    if c.get("personal_email") not in ("block", "review", "allow"):
        errs.append("compliance.personal_email must be block, review or allow")
    if not isinstance(c.get("retention_days"), int) or c["retention_days"] < 1:
        errs.append("compliance.retention_days must be a positive integer")
    if not c.get("packs"):
        errs.append("compliance.packs must list at least one rule pack")
    from . import ai as _ai
    if (cfg.get("ai") or {}).get("provider", "anthropic") not in _ai.PROVIDERS:
        errs.append(f"ai.provider must be one of {_ai.PROVIDERS}")
    if ((cfg.get("ai") or {}).get("draft_provider") or "").lower() not in ("", *_ai.PROVIDERS):
        errs.append(f"ai.draft_provider must be empty or one of {_ai.PROVIDERS}")
    e = cfg.get("engine") or {}
    if e.get("mode", "rules") not in ENGINE_MODES:
        errs.append(f"engine.mode must be one of {ENGINE_MODES}")
    elif e.get("mode") != "rules" and (cfg.get("ai") or {}).get("provider", "anthropic") == "none":
        errs.append("engine.mode needs AI but ai.provider is 'none'. Use engine.mode: rules, or choose a provider (agent needs no key).")
    if not isinstance(e.get("min_fit", 40), (int, float)) or not 0 <= e.get("min_fit", 40) <= 100:
        errs.append("engine.min_fit must be 0 to 100")
    sd = cfg.get("sending") or {}
    if not isinstance(sd.get("daily_cap"), int) or not 1 <= sd["daily_cap"] <= 200:
        errs.append("sending.daily_cap must be 1 to 200")
    if sd.get("min_gap_seconds", 0) > sd.get("max_gap_seconds", 0):
        errs.append("sending.min_gap_seconds must not exceed send.max_gap_seconds")
    if sd.get("preset") not in ("gmail", "outlook", "custom"):
        errs.append("sending.preset must be gmail, outlook or custom")
    b = cfg.get("budget", {})
    for k in ("max_pages_per_run", "max_new_leads_per_run", "max_extra_pages_per_site"):
        if not isinstance(b.get(k), int) or b[k] < 0:
            errs.append(f"budget.{k} must be a non-negative integer")
    return errs


class Config(dict):
    """A dict with a few path helpers. `root` is the folder holding the config file."""

    root: Path

    @property
    def data_dir(self) -> Path:
        d = Path(self["data_dir"])
        return d if d.is_absolute() else self.root / d

    @property
    def db_path(self) -> Path:
        return self.data_dir / "leadproof.db"

    @property
    def snapshot_dir(self) -> Path:
        return self.data_dir / "snapshots"

    @property
    def export_dir(self) -> Path:
        return self.data_dir / "exports"


PLAN_FILE = "ai-plan.yaml"


def _apply_plan(cfg) -> None:
    """Add the segments of an ACCEPTED AI plan (engine.use_plan). A plan can add targets; it can never remove or loosen an exclusion."""
    if not (cfg.get("engine") or {}).get("use_plan"):
        return
    f = cfg.data_dir / PLAN_FILE
    if not f.is_file():
        return
    try:
        plan = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return
    if not plan.get("accepted"):
        return
    have = {s.get("name") for s in cfg.get("segments") or []}
    for sg in plan.get("segments") or []:
        sg = {k: v for k, v in sg.items() if k not in ("exclude_keywords",)}  # plans cannot touch exclusions
        if sg.get("name") and sg["name"] not in have:
            cfg.setdefault("segments", []).append(sg)


def _apply_builtin_cues(cfg) -> None:
    """Turn `signals_builtin: [names]` (global or per segment) into ordinary signals. Unknown names are reported by validate()."""
    from .site_cues import expand
    cfg["signals"] = list(cfg.get("signals") or []) + expand(cfg.get("signals"), cfg.get("signals_builtin"))
    for sg in cfg.get("segments") or []:                 # global cues apply to every segment, next to its own signals
        names = list(dict.fromkeys(list(cfg.get("signals_builtin") or []) + list(sg.get("signals_builtin") or [])))
        if names:
            base = list(sg.get("signals") or cfg.get("signals") or [])
            sg["signals"] = base + expand(base, names)


def load(path: str | os.PathLike | None = None, *, strict: bool = True) -> Config:
    p = Path(path) if path else Path.cwd() / CONFIG_NAME
    if p.is_dir():
        p = p / CONFIG_NAME
    if not p.is_file():
        raise ConfigError(f"Problem: there is no settings file at {p}.\nWhat to do: run this from the folder that holds leadproof.config.yaml, or run `leadproof init` (or the /leadproof-setup skill) to create one.")
    from . import errors
    try:
        text = read_text_any(p)
    except OSError as e:
        raise ConfigError(f"Problem: {p.name} cannot be opened ({type(e).__name__}).\nWhat to do: check the file exists, is not open in another program, and is saved as UTF-8 text.") from e
    try:
        raw = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        prob, fix = errors.yaml_problem(p, text, e)
        raise ConfigError(f"Problem: {prob}\nWhat to do: {fix}") from e
    if not isinstance(raw, dict):
        raise ConfigError(f"Problem: {p.name} must start with `key: value` lines, but it holds a {type(raw).__name__}.\nWhat to do: open it and check the first lines; if it is empty or damaged, run `leadproof init` for a fresh starter file.")
    cfg = Config(_merge(DEFAULTS, raw))
    shown = os.environ.get("LEADPROOF_CONFIG_SHOWN") or str(p)       # a wrapper that generates this file names the file the person edits
    terrs = type_errors(cfg)
    if terrs:
        raise ConfigError(f"Problem: {len(terrs)} setting(s) have the wrong kind of value:\n  - " + "\n  - ".join(terrs)
                          + f"\nWhat to do: open {shown}, fix each line above, save, and run again.")
    cfg.root = p.parent.resolve()
    apply_env(cfg.root / ".env")
    _apply_plan(cfg)
    _apply_builtin_cues(cfg)
    if strict:
        errs = validate(cfg)
        if errs:
            raise ConfigError(f"Problem: {p.name} has {len(errs)} setting(s) that cannot be used:\n  - " + "\n  - ".join(errs) + f"\nWhat to do: open {shown}, fix each line above, save, and run again. `leadproof doctor` re-checks it.")
    return cfg


def dump_default() -> str:
    from importlib import resources
    return resources.files("leadproof").joinpath("templates/config.example.yaml").read_text(encoding="utf-8")
