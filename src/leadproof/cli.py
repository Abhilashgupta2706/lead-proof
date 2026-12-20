"""leadproof command line. Every command that the skills use can print JSON with --json."""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
from pathlib import Path

from . import __version__
from . import compliance as comp
from . import config as cfgmod
from . import ai as ai_mod
from . import engine_ai
from . import errors
from . import send as sendmod
from . import draft as draftmod
from . import evidence as evmod
from . import exchange, report as repmod
from .db import Store
from .runner import run_find
from .score import score_all
from .util import restrict_to_owner


def _out(args, obj, text=None):
    if getattr(args, "json", False) or text is None:
        print(json.dumps(obj, indent=2, default=str))
    else:
        print(text)


def _open(args):
    cfg = cfgmod.load(args.config)
    return cfg, Store(cfg.db_path)


def cmd_init(a):
    target = Path(a.dir or ".")
    target.mkdir(parents=True, exist_ok=True)
    cfgp = target / cfgmod.CONFIG_NAME
    if cfgp.exists() and not a.force:
        print(f"{cfgp} exists. Use --force to overwrite.", file=sys.stderr)
        return 1
    cfgp.write_text(cfgmod.dump_default(), encoding="utf-8")
    from importlib import resources
    envp = target / ".env"
    if not envp.exists():
        envp.write_text(resources.files("leadproof").joinpath("templates/env.example").read_text(), encoding="utf-8")
        restrict_to_owner(envp)
    gi = target / ".gitignore"
    lines = gi.read_text().splitlines() if gi.exists() else []
    add = [x for x in (".env", "leadproof-data/", "*.xlsx", "exports/") if x not in lines]
    if add:
        gi.write_text("\n".join(lines + add) + "\n")
    print(f"Wrote {cfgp}, .env and .gitignore entries. Edit the config, then run `leadproof doctor`.")
    return 0


def cmd_doctor(a):
    problems, notes = [], []
    try:
        cfg = cfgmod.load(a.config, strict=False)
    except cfgmod.ConfigError as e:
        print(errors.format_error(e), file=sys.stderr)
        return 1
    errs = cfgmod.validate(cfg)
    problems += errs
    off = cfg["offer"]
    if not off.get("sender_name"):
        problems.append("offer.sender_name is empty (drafts must name the sender)")
    needs_addr = False
    if not errs:
        needs_addr = comp.effective_rules(cfg["compliance"]["packs"], cfg["compliance"])["require_postal_address"]
    if needs_addr and not off.get("postal_address"):
        problems.append("offer.postal_address is empty but your rule packs require one in drafts")
    if (cfg.get("engine") or {}).get("mode") != "ai_full" and not cfg["signals"] and not (cfg.get("segments") and all(sg.get("signals") for sg in cfg["segments"])):
        problems.append("no signals defined: nothing can produce evidence")
    if not cfg["sources"] and not any(sg.get("sources") for sg in cfg.get("segments") or []):
        problems.append("no sources defined (globally or in any segment)")
    from .search_providers import missing_keys
    if not errs:
        notes += [f"search: {k} is not set, so `search` sources are skipped (OpenStreetMap, web and csv sources still run)" for k in missing_keys(cfg)]
    from . import ai as aimod
    ai_s = aimod.settings(cfg)
    notes.append(f"engine.mode: {engine_ai.mode(cfg)}" + ("" if engine_ai.mode(cfg) == "rules" else f" (AI judges fit; quotes still verified by code; provider {ai_s['provider']})"))
    if ai_s["provider"] == "none":
        notes.append("AI is off (ai.provider: none). Find, gate, export and drafts from the template work without it.")
    else:
        ai_probs = aimod.check(cfg)
        notes += [f"AI provider {ai_s['provider']} ({ai_s['model'] or 'no model'}): only `draft generate --ai` uses it" ] + [f"AI: {x}" for x in ai_probs]
        if not ai_probs and ai_s["provider"] not in ("ollama", "agent") and not aimod.api_key(cfg, ai_s["provider"]):
            notes.append(f"AI: {aimod.KEY_ENV[ai_s['provider']]} is not set; `--ai` will refuse until it is")
    if cfg["sending"]["enabled"]:
        notes += [f"send: {x}" for x in sendmod.problems(cfg) if not x.startswith("sending.enabled")] or ["send: ready (every batch still needs your approval)"]
    else:
        notes.append("send: off (LeadProof drafts only)")
    env = cfgmod.load_env(cfg.root / ".env")
    for k, why in (("GOOGLE_CLIENT_ID", "google backup"), ("TELEGRAM_BOT_TOKEN", "telegram")):
        used = (k.startswith("GOOGLE") and cfg["google"]["backup"]) or (k.startswith("TELEGRAM") and cfg["telegram"]["enabled"])
        if used and not (env.get(k) or os.environ.get(k)):
            problems.append(f"{k} missing in .env ({why} is enabled)")
    gi = cfg.root / ".gitignore"
    if (cfg.root / ".git").exists() and not (gi.exists() and ".env" in gi.read_text()):
        problems.append(".env is not in .gitignore")
    for p in (cfg["compliance"]["packs"] if not errs else []):
        pk = comp.load_pack(p)
        if not pk.get("verified_against_primary_text"):
            notes.append(f"rule pack {p!r} is an engineering summary reviewed {pk['reviewed']}; {comp.DISCLAIMER}")
    for pr in problems:
        print("FAIL", pr)
    for n in notes:
        print("note", n)
    if not problems:
        print("OK config is valid")
    return 1 if problems else 0


def cmd_run(a):
    cfg, st = _open(a)
    try:
        if engine_ai.uses_ai(cfg) and not a.dry_run:
            e = engine_ai.estimate(cfg, 0)
            print(f"AI run ({e['mode']}, {e['provider']}): up to {e['model_calls_max']} model calls, about {e['tokens_in_max']:,} tokens in and "
                  f"{e['tokens_out_max']:,} out at most" + (f", at most about ${e['usd_max']}" if e["usd_max"] is not None else "")
                  + ". Cap: budget.max_ai_calls_per_run.", file=sys.stderr)
        names = {sg["name"] for sg in cfg.get("segments") or []}
        bad = [s for s in (a.segment or []) if s not in names]
        if bad:
            print(f"Problem: unknown group(s) {', '.join(bad)}. The groups in your settings are: {', '.join(sorted(names)) or 'none (no segments are set)'}.\n"
                  "What to do: use one of those names exactly (in the panel, tick them under 'Only these areas'; leave all unticked to run every group).", file=sys.stderr)
            return 2
        if True:
            stats = run_find(cfg, st, dry_run=a.dry_run, refetch=a.refetch, only_segments=set(a.segment or []), search=a.search,
                             progress=None if a.quiet else (lambda m: print(m, file=sys.stderr, flush=True)))
        _out(a, stats, None if a.json else json.dumps(stats, indent=2))
        if stats.get("failed_run"):
            why = [stats["notice"]] if stats.get("search_key_refused") and stats.get("notice") else \
                [x for x in stats.get("explain") or [] if "internet" in x] or list(stats.get("explain") or [])
            print("Problem: this run did not work (" + stats["failed_run"] + "). It is not counted as a successful run.\nWhat to do: " + " ".join(why), file=sys.stderr)
            return 1
        if cfg["telegram"]["enabled"] and not a.dry_run and not a.no_notify:
            _try_tg(cfg, st, lambda b: b.run_summary(stats))
        if cfg["google"]["backup"] and not a.dry_run and not a.no_backup:
            _try_backup(cfg, st)
    finally:
        st.close()
    return 0


def _try_tg(cfg, st, fn):
    from .telegram import Bot
    try:
        fn(Bot(st, cfg))
    except Exception as e:
        print(f"telegram: {e}", file=sys.stderr)


def _try_backup(cfg, st):
    from .gbackup import GoogleBackup
    try:
        r = GoogleBackup(st, cfg).push()
        print(f"google backup: pushed {r['leads']} leads to {r['url']}")
    except Exception as e:
        print(f"google backup FAILED: {e}", file=sys.stderr)


def cmd_score(a):
    cfg, st = _open(a)
    evmod.reverify(st, cfg.snapshot_dir)
    n = score_all(st, cfg)
    g = comp.Gate(st, cfg).run_all()
    _out(a, {"scored": n, "gate": g}, f"scored {n} leads; gate: {json.dumps(g)}")
    return 0


def cmd_gate(a):
    cfg, st = _open(a)
    g = comp.Gate(st, cfg).run_all()
    _out(a, g, json.dumps(g, indent=2))
    return 0


def cmd_leads(a):
    cfg, st = _open(a)
    rows = []
    gates = {r["lead_id"]: r for r in st.db.execute("SELECT * FROM gate_results")}
    ais = {r["lead_id"]: r for r in st.db.execute("SELECT * FROM ai_results")}
    for l in st.all_leads(a.status):
        g = gates.get(l["id"])
        rows.append({"id": l["id"], "segment": l["segment"], "company": l["company"], "domain": l["domain"], "email": l["email"], "name": l["name"], "status": l["status"],
                     "score": l["score"], "gate_passed": bool(g["passed"]) if g else None,
                     "gate_reasons": json.loads(g["reasons"]) if g else [],
                     "ai": ({"fit": ais[l["id"]]["fit"], "reason": ais[l["id"]]["reason"], "profile": json.loads(ais[l["id"]]["profile"])} if l["id"] in ais else None),
                     "evidence": [{"signal": e["signal"], "quote": e["quote"], "source_url": e["source_url"], "verified": bool(e["verified"])} for e in st.evidence_for(l["id"])]})
        if a.limit and len(rows) >= a.limit:
            break
    _out(a, rows, None)
    return 0


def cmd_draft(a):
    cfg, st = _open(a)
    gate = comp.Gate(st, cfg)
    warning = (cfg["draft"].get("warning") or "").strip()
    if warning and a.action in ("generate", "add"):
        print(f"WARNING: {warning}", file=sys.stderr)
    if a.action == "generate":
        try:
            s = draftmod.generate_all(st, cfg, a.limit, use_ai=a.ai)
        except ai_mod.AIConfigError as e:
            print(errors.format_error(e), file=sys.stderr); return 1
        _out(a, s, json.dumps(s))
    elif a.action == "add":
        lead = st.get_lead(a.lead)
        if lead is None:
            print("no such lead", file=sys.stderr); return 1
        body = Path(a.body_file).read_text(encoding="utf-8")
        r = draftmod.save_draft(st, gate, lead, a.subject, body)
        _out(a, r, None)
        return 0 if r["passed"] else 2
    elif a.action == "reply":
        lead = st.get_lead(a.lead)
        if lead is None:
            print("no such lead", file=sys.stderr); return 1
        try:
            ai_mod.preflight(cfg)
            msg = Path(a.body_file).read_text(encoding="utf-8")
            seg = cfgmod.segment_settings(cfg, lead["segment"])
            para = ai_mod.clean(engine_ai.reply_paragraph(cfg, lead, msg, seg["tone"], cfg["draft"].get("language", "en")))
        except ai_mod.AIError as e:
            print(f"AI not available: {e}", file=sys.stderr); return 1
        if para.strip().upper() == "STOP":
            print("The message asks to stop. Run `optout add` instead of replying.", file=sys.stderr); return 3
        evs = [e for e in st.evidence_for(lead["id"]) if e["verified"]]
        if not evs:
            print("no verified evidence for this lead", file=sys.stderr); return 1
        subj, body = draftmod.render(cfg, lead, evs[0], offer_override=para)
        r = draftmod.save_draft(st, gate, lead, a.subject or subj, body)
        _out(a, r, None)
        return 0 if r["passed"] else 2
    elif a.action == "list":
        rows = [{"id": d["id"], "lead_id": d["lead_id"], "subject": d["subject"], "status": d["status"], "gate": json.loads(d["gate"])}
                for d in st.db.execute("SELECT * FROM drafts ORDER BY created_at")]
        _out(a, rows, None)
    return 0


def _ai_jobs_out(st, cfg, a):
    rows = []
    for j in engine_ai.pending(st, a.limit):
        system, user = engine_ai.build_job_prompt(st, cfg, j)
        rows.append({"id": j["id"], "kind": j["kind"], "system": system, "user": user})
    _out(a, rows, None if a.json else "\n".join(f"job {r['id']} ({r['kind']})" for r in rows) or "no pending AI jobs")


def cmd_ai(a):
    cfg, st = _open(a)
    try:
        if a.action == "status":
            n = {r[0]: r[1] for r in st.db.execute("SELECT state, COUNT(*) FROM ai_jobs GROUP BY state")}
            out = {"engine_mode": engine_ai.mode(cfg), "provider": ai_mod.settings(cfg)["provider"], "jobs": n,
                   "estimate": engine_ai.estimate(cfg, 0), "problems": ai_mod.check(cfg)}
            _out(a, out, json.dumps(out, indent=2))
        elif a.action == "jobs":
            _ai_jobs_out(st, cfg, a)
        elif a.action == "submit":
            job = st.db.execute("SELECT * FROM ai_jobs WHERE id=? AND state='pending'", (a.job,)).fetchone()
            if job is None:
                print("no such pending job", file=sys.stderr); return 1
            try:
                res = engine_ai.parse_json(Path(a.file).read_text(encoding="utf-8"))
            except ai_mod.AIError as e:
                print(f"not accepted: {e}", file=sys.stderr); return 2
            state = engine_ai.apply_result(st, cfg, job, res)
            print(f"job {a.job}: {state}")
            if state == "done":
                from .score import score_all
                score_all(st, cfg)
                from .compliance import Gate
                Gate(st, cfg).run_all()
        elif a.action == "run":
            if ai_mod.settings(cfg)["provider"] == "agent":
                print("ai.provider is 'agent': the CLI makes no model calls. Use /leadproof-judge or `ai jobs` + `ai submit`.", file=sys.stderr); return 1
            try:
                ai_mod.preflight(cfg)
                stats = engine_ai.process_jobs(st, cfg)
            except ai_mod.AIConfigError as e:
                print(errors.format_error(e), file=sys.stderr); return 1
            from .score import score_all
            score_all(st, cfg)
            from .compliance import Gate
            Gate(st, cfg).run_all()
            _out(a, stats, json.dumps(stats))
        elif a.action == "plan":
            f = cfg.data_dir / cfgmod.PLAN_FILE
            if a.accept:
                if not f.is_file():
                    print("no plan to accept; run `ai plan --site URL` first", file=sys.stderr); return 1
                engine_ai.accept_plan(cfg)
                print(f"plan accepted. Set engine.use_plan: true in the config to use it. File: {f}")
                return 0
            if not a.site:
                print("--site URL is required (your own website)", file=sys.stderr); return 1
            from .fetch import Blocked, Fetcher
            try:
                pg = Fetcher(delay=float(cfg["budget"]["request_delay_seconds"])).get(a.site)   # robots.txt respected
            except (Blocked, RuntimeError, OSError) as e:
                print(f"could not read {a.site}: {e}", file=sys.stderr); return 1
            payload = {"site_url": a.site, "text": pg.text[:8000]}
            if ai_mod.settings(cfg)["provider"] == "agent":
                engine_ai.enqueue(st, "plan", a.site, payload)
                print("plan job queued for your agent: `leadproof ai jobs`, then `leadproof ai submit`.")
                return 0
            ai_mod.preflight(cfg)
            res = engine_ai.parse_json(ai_mod.complete(cfg, engine_ai.PLAN_SYSTEM, engine_ai.plan_user(cfg, a.site, pg.text)))
            f = engine_ai.write_plan(cfg, a.site, res)
            print(f"Proposed plan written to {f}. Read it. Then `leadproof ai plan --accept`.")
    except ai_mod.AIError as e:
        print(f"AI error: {e}", file=sys.stderr); return 1
    finally:
        st.close()
    return 0


def cmd_send(a):
    cfg, st = _open(a)
    try:
        if a.action == "status":
            sset = sendmod.smtp_settings(cfg)
            out = {"enabled": cfg["sending"]["enabled"], "kill_switch": sendmod.killed(st) or None, "problems": sendmod.problems(cfg),
                   "sent_today": sendmod.sent_today(st, cfg), "cap_today": sendmod.effective_cap(st, cfg), "window": sendmod.window_label(cfg),
                   "smtp": {"host": sset["host"], "port": sset["port"], "security": sset["security"], "user_set": bool(sset["user"]), "password_set": bool(sset["password"])},
                   "bounces": sendmod.check_bounce_rate(st)}
            _out(a, out, json.dumps(out, indent=2))
        elif a.action == "plan":
            r = sendmod.plan(st, cfg, a.limit)
            _out(a, {k: v for k, v in r.items() if k != "entries"}, json.dumps({k: v for k, v in r.items() if k != "entries"}, indent=2))
            if r["batch"]:
                print(f"Next: `leadproof send show {r['batch']}`, then open the panel (`leadproof ui`) to approve and send.", file=sys.stderr)
        elif a.action == "show":
            b = st.db.execute("SELECT * FROM send_batches WHERE id=?", (a.batch,)).fetchone()
            if b is None:
                print("no such batch", file=sys.stderr); return 1
            ents = sendmod.current_entries(st, b)
            if getattr(a, "json", False):
                _out(a, {"batch": b["id"], "hash": sendmod.batch_hash(ents), "state": b["state"], "messages": ents}, None)
            else:
                for e in ents:
                    print(f"--- to {e['to']}\nSubject: {e['subject']}\n\n{e['body']}\n")
                print(f"{len(ents)} messages. Batch {b['id']} hash: {sendmod.batch_hash(ents)}\n"
                      "This command only shows and prepares. To approve and send, open the panel (`leadproof ui`), Send tab, and click. Nothing else can send.")
        elif a.action == "auto":
            r = sendmod.auto_run(st, cfg)
            _out(a, r, json.dumps(r, indent=2))
        elif a.action == "disarm":
            sendmod.disarm(st); print("automatic sending disarmed.")
        elif a.action == "stop":
            sendmod.kill(st, a.reason or "stopped by you"); print("kill switch ON. Nothing will send until `send resume`.")
        elif a.action == "resume":
            sendmod.resume(st); print("kill switch cleared.")
        elif a.action == "bounce":
            r = sendmod.record_bounce(st, cfg, a.email or "", "reported by you")
            print(f"recorded; address added to the opt-out ledger. {json.dumps(r)}")
        elif a.action == "test":
            c = sendmod.connect(cfg)
            c.quit()
            print("SMTP login works. No message was sent.")
    except sendmod.SendError as e:
        print(f"send refused: {e}", file=sys.stderr); return 3
    finally:
        st.close()
    return 0


def cmd_inbox(a):
    from . import inbox
    cfg, st = _open(a)
    try:
        if a.action == "check":
            r = inbox.check(st, cfg)
            _out(a, r, json.dumps(r, indent=2) + "\nRead-only: nothing was sent, marked, moved or deleted. Suggested opt-outs wait for `leadproof inbox confirm ID`.")
        elif a.action == "needs":
            r = inbox.needs(st)
            _out(a, r, json.dumps(r, indent=2))
        elif a.action == "list":
            inbox.ensure(st)
            rows = [dict(r) for r in st.db.execute("SELECT id,kind,status,from_email,subject,snippet,reason FROM inbound ORDER BY id DESC LIMIT ?", (a.limit,))]
            _out(a, rows, "\n".join(f"{r['id']:>4} {r['kind']:<11} {r['status']:<14} {r['from_email']}  {r['subject'][:40]}" for r in rows) or "no inbound messages stored")
        elif a.action in ("confirm", "dismiss"):
            if a.id is None:
                print("give the inbound id: leadproof inbox list", file=sys.stderr); return 2
            ok = inbox.confirm_optout(st, a.id) if a.action == "confirm" else inbox.dismiss(st, a.id)
            print("done" if ok else "nothing to do for that id")
            return 0 if ok else 1
        elif a.action == "setup":
            errs = inbox.problems(cfg)
            print("\n".join(errs) if errs else "inbox settings look complete (no connection was made)")
    except inbox.InboxError as e:
        print(f"inbox refused: {e}", file=sys.stderr); return 3
    finally:
        st.close()
    return 0


def cmd_export(a):
    cfg, st = _open(a)
    out = a.out or str(cfg.export_dir / f"leadproof-{__import__('datetime').date.today().isoformat()}.{a.format}")
    paths = exchange.export(st, out, a.format)
    paths = paths if isinstance(paths, list) else [paths]
    for p in paths:
        restrict_to_owner(p)
    print("Exported (CONTAINS PERSONAL DATA):\n  " + "\n  ".join(map(str, paths)))
    return 0


def cmd_import(a):
    cfg, st = _open(a)
    try:
        tables = exchange.read_any(a.file)
        plan = exchange.build_plan(st, tables, trust_evidence=a.trust_evidence)
    except exchange.ImportError_ as e:
        print(f"Import refused: {e}", file=sys.stderr)
        return 2
    print(plan.preview())
    if plan.rejected and a.errors_out:
        rows = plan.error_rows()
        cols = sorted({k for r in rows for k in r})
        with open(a.errors_out, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({k: exchange.neutralize(v) if isinstance(v, str) else v for k, v in r.items()})
        print(f"Wrote rejected rows to {a.errors_out}")
    if not a.apply:
        print("\nNothing applied. Re-run with --apply to apply this plan.")
        return 0
    res = exchange.apply_plan(st, plan, cfg.snapshot_dir)
    print("Applied:", json.dumps(res))
    return 0


def cmd_report(a):
    cfg, st = _open(a)
    r = repmod.build(st)
    _out(a, r, repmod.render(r))
    return 0


def cmd_status(a):
    cfg, st = _open(a)
    r = repmod.build(st)
    print(repmod.render(r))
    return 1 if (a.fail_if_stale and r["stale"]) else 0


def cmd_approve(a):
    cfg, st = _open(a)
    lead = st.get_lead(a.lead)
    if lead is None:
        print("no such lead", file=sys.stderr); return 1
    if a.reject:
        st.set_status(lead["id"], "rejected", "cli"); print("rejected"); return 0
    st.db.execute("UPDATE leads SET reviewed=1 WHERE id=?", (lead["id"],)); st.db.commit()
    res = comp.Gate(st, cfg).evaluate(st.get_lead(lead["id"]))
    if res.passed:
        st.set_status(lead["id"], "approved", "cli"); print("approved"); return 0
    print("reviewed, but the gate still blocks it:", json.dumps(res.reasons)); return 2


def cmd_optout(a):
    cfg, st = _open(a)
    if a.action == "add":
        kind = "email" if "@" in a.value else "domain"
        new = st.add_optout(kind, a.value, source="cli", note=a.note or "")
        n = st.apply_optouts()
        print(f"{'added' if new else 'already on ledger'}; {n} leads suppressed")
    elif a.action == "list":
        print(f"{len(st.optouts())} entries (hashed; values are not stored)")
        for o in st.optouts():
            print(o["kind"], o["added_at"], o["source"], o["key_hash"][:12])
    elif a.action == "reconsent":
        kind = "email" if "@" in a.value else "domain"
        try:
            st.reconsent(kind, a.value, a.reason or "")
        except ValueError as e:
            print(e, file=sys.stderr); return 1
        print("opt-out lifted and logged")
    return 0


def cmd_erase(a):
    cfg, st = _open(a)
    ok = st.erase_lead(a.lead, add_optout=not a.no_optout)
    print("erased" if ok else "no such lead")
    return 0 if ok else 1


def cmd_purge(a):
    cfg, st = _open(a)
    days = cfg["compliance"]["retention_days"]
    n = st.purge_expired(days, cfg.snapshot_dir)
    print(f"purged {n} leads older than {days} days")
    return 0


def cmd_reset(a):
    """Three levels. reset: clear leads you have not approved. --soft: also clear approved-but-unsent leads. --hard: clear everything,
    the sent log included. Each writes a verified backup zip first. The opt-out ledger is never cleared."""
    cfg, st = _open(a)
    try:
        level = "hard" if a.hard else "soft" if a.soft else "reset"
        counts = st.reset_counts(level)
        if level == "hard":
            from . import resetops
            if not sys.stdin.isatty():
                print("Stopped: in a terminal a hard reset needs a person typing at it. (The panel's Start fresh does the same with a one-use token and a typed phrase.)", file=sys.stderr)
                return 2
            try:
                resetops.check_allowed(cfg, st, level)
            except resetops.ResetError as e:
                print(f"Stopped: {e}", file=sys.stderr)
                return 2
        print("This will delete:", json.dumps({k: v for k, v in counts.items() if k not in ("optouts_kept", "sent_log")}))
        if level == "hard":
            print(f"HARD RESET also deletes {counts['sent_log']} sent-message records. That record is what reminds you that you already emailed someone. "
                  "Before it goes, the addresses are saved to the already-contacted ledger (keyed hashes), so a person you find again is still not emailed twice.")
            print(f"It keeps: {counts['optouts_kept']} opt-out ledger entries (people who asked not to be contacted), {counts['contacted_kept']} already-contacted entries, your config and .env.")
            if input("Type HARD RESET to continue: ").strip() != "HARD RESET":
                print("Nothing changed.", file=sys.stderr)
                return 1
        else:
            print("It clears leads you have not approved." if level == "reset" else
                  "It clears leads you have not approved AND leads you approved but have not sent.")
            print(f"It keeps: leads you rejected, opted out, exported or contacted; {counts['optouts_kept']} opt-out ledger entries; "
                  f"{counts['sent_log']} sent-message records; your config and .env." + (" It keeps approved leads and their drafts." if level == "reset" else ""))
            if a.include_sent_log:
                print("Note: --include-sent-log is no longer supported. Use --hard to delete the sent log too.", file=sys.stderr)
            if not a.yes and (not sys.stdin.isatty() or input("Type RESET to continue: ").strip() != "RESET"):
                print("Nothing changed. Re-run with --yes, or type RESET at the prompt.", file=sys.stderr)
                return 1
        from . import resetops
        try:
            r = resetops.execute(cfg, st, level, a.backup_dir)
        except resetops.ResetError as e:
            print(f"Stopped: {e}", file=sys.stderr)
            return 2
        print(f"Backup written: {r['backup']} (contains personal data; keep it private or delete it)")
        print("Cleared:", json.dumps(r["cleared"]) + (" and saved pages and exports." if level == "hard" else ". Saved pages and exports are kept."))
        print(f"Kept: {r['optouts_kept']} opt-out ledger entries, {r['contacted_kept']} already-contacted entries, config and .env.")
        return 0
    finally:
        st.close()


def cmd_verify(a):
    cfg, st = _open(a)
    s = evmod.reverify(st, cfg.snapshot_dir)
    _out(a, s, json.dumps(s))
    return 0


def cmd_backup(a):
    if a.action == "zip":                     # local, no Google needed: a dated zip of the data folder, read back before it is trusted
        from . import resetops
        cfg, st = _open(a)
        try:
            print(f"Backup written: {resetops.make_backup(cfg, st, a.backup_dir)} (contains personal data; keep it private)")
            return 0
        except resetops.ResetError as e:
            print(f"Stopped: {e}", file=sys.stderr)
            return 2
        finally:
            st.close()
    from .gbackup import GoogleBackup, GoogleError
    cfg, st = _open(a)
    g = GoogleBackup(st, cfg)
    try:
        if a.action == "login":
            g.login(open_browser=not a.no_open, port=a.port or 0); print("Signed in. Token saved to the data folder.")
        elif a.action == "push":
            print(json.dumps(g.push(), indent=2))
        elif a.action == "pull":
            plan = g.pull_plan(trust_evidence=a.trust_evidence)
            print(plan.preview())
            if a.apply:
                print("Applied:", json.dumps(exchange.apply_plan(st, plan, cfg.snapshot_dir)))
            else:
                print("\nNothing applied. Re-run with --apply.")
        elif a.action == "token":
            print(g._refresh_token())
            print("\nPut this in a CI secret named GOOGLE_REFRESH_TOKEN. Treat it like a password.", file=sys.stderr)
        elif a.action == "sync":
            print(json.dumps(g.sync(), indent=2, default=str))
    except GoogleError as e:
        print(f"google: {e}", file=sys.stderr)
        return 3
    return 0


def cmd_telegram(a):
    from .telegram import Bot
    cfg, st = _open(a)
    try:
        bot = Bot(st, cfg)
        if a.action == "test":
            bot.send("LeadProof test message. No lead data travels over Telegram."); print("sent")
        elif a.action == "cards":
            print(f"sent {bot.send_pending_cards()} cards")
        elif a.action == "poll":
            import time
            if a.once:
                print(f"handled {bot.poll_once(timeout=1)} updates")
            else:
                print("Listening for approve/reject taps. Ctrl+C to stop.")
                while True:
                    bot.poll_once()
                    time.sleep(1)
    except (ValueError, KeyboardInterrupt) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def cmd_ui(a):
    from .panel import serve
    import threading, webbrowser
    cfg, st = _open(a)
    st.close()
    pin = os.environ.get("LEADPROOF_PANEL_PIN", "")
    srv, state = serve(cfg, lan=a.lan, pin=pin, port=a.port)
    host, port = srv.server_address[:2]

    def _domains():                       # leads found before the domain check existed get checked once, in the background
        try:
            from . import dnscheck
            if dnscheck.enabled(cfg):
                s2 = Store(cfg.db_path)
                try:
                    dnscheck.refresh_all(s2, cfg, only_unchecked=True)
                    comp.Gate(s2, cfg).run_all()
                finally:
                    s2.close()
        except Exception:
            pass
    threading.Thread(target=_domains, daemon=True).start()
    if a.lan:
        print(f"Panel on all interfaces, port {port}. PIN protected. Plain HTTP: use only on a network you trust.")
    else:
        url = f"http://127.0.0.1:{port}/?token={state.token}"
        print(f"{__import__('leadproof').build_label()}\nPanel: {url}\n(the token is single use per browser; do not share it)")
        if not a.no_open:
            threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    print("\nPanel stopped. Your data is saved. Goodbye!")
    return 0


def cmd_version(a):
    import leadproof
    i = leadproof.build_info()
    if getattr(a, "json", False):
        print(json.dumps(i))
    else:
        print(leadproof.build_label())
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="leadproof", description="Evidence-first lead finder with a local compliance gate.")
    p.add_argument("--version", action="version", version=__import__("leadproof").build_label())
    p.add_argument("-c", "--config", default=None, help="path to leadproof.config.yaml (default: ./)")
    p.add_argument("--json", action="store_true", help="machine-readable output where supported")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        sp = sub.add_parser(name, **kw); sp.set_defaults(fn=fn)
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output"); return sp

    s = add("init", cmd_init, help="write a starter config, .env and .gitignore entries"); s.add_argument("--dir"); s.add_argument("--force", action="store_true")
    add("version", cmd_version, help="show the engine version and commit that is running")
    add("doctor", cmd_doctor, help="check config and environment")
    s = add("run", cmd_run, help="find leads: fetch, extract, verify evidence, score, gate")
    s.add_argument("--dry-run", action="store_true", help="show what would be fetched and spent, fetch nothing")
    s.add_argument("--refetch", action="store_true", help="fetch every source again now, not only stale ones")
    s.add_argument("--quiet", action="store_true", help="no progress lines on stderr (the result is still printed)")
    s.add_argument("--segment", action="append", help="run only this segment's sources (repeatable); default is every segment")
    s.add_argument("--search", choices=["auto", "free", "key"], default="auto",
                   help="free = only sources that need no key; key = also use web search and stop with an error if its key is missing; auto = web search only if a key is set (default)")
    s.add_argument("--no-notify", action="store_true"); s.add_argument("--no-backup", action="store_true")
    add("score", cmd_score, help="re-verify evidence, re-score, re-run the gate")
    add("gate", cmd_gate, help="re-run the compliance gate")
    s = add("leads", cmd_leads, help="list leads with evidence and gate results"); s.add_argument("--status"); s.add_argument("--limit", type=int)
    s = add("draft", cmd_draft, help="generate, add or list drafts (never sends)")
    s.add_argument("action", choices=["generate", "add", "reply", "list"]); s.add_argument("--lead"); s.add_argument("--subject", default="")
    s.add_argument("--body-file"); s.add_argument("--limit", type=int, default=50)
    s.add_argument("--ai", action="store_true", help="let the configured AI provider write the personalised paragraph (the gate still applies)")
    s = add("ai", cmd_ai, help="AI jobs and plan: status | jobs | submit | run | plan")
    s.add_argument("action", choices=["status", "jobs", "submit", "run", "plan"]); s.add_argument("--job", type=int); s.add_argument("--file")
    s.add_argument("--limit", type=int, default=50); s.add_argument("--site"); s.add_argument("--accept", action="store_true")
    s = add("send", cmd_send, help="sending SETUP only: status | plan | show | stop | resume | bounce | test. Approving and sending happen only by a click in the panel")
    s.add_argument("action", choices=["status", "plan", "show", "stop", "resume", "bounce", "test", "auto", "disarm"])
    s.add_argument("batch", nargs="?", type=int)
    s.add_argument("--limit", type=int, default=100); s.add_argument("--reason"); s.add_argument("--email")
    s = add("inbox", cmd_inbox, help="READ-ONLY inbox check: check | needs | list | confirm ID | dismiss ID | setup. Never sends")
    s.add_argument("action", choices=["check", "needs", "list", "confirm", "dismiss", "setup"]); s.add_argument("id", nargs="?", type=int); s.add_argument("--limit", type=int, default=50)
    s = add("export", cmd_export, help="export leads, evidence and the opt-out ledger"); s.add_argument("--format", choices=["xlsx", "csv"], default="xlsx"); s.add_argument("--out")
    s = add("import", cmd_import, help="preview, then merge an export (newer wins per field)")
    s.add_argument("file"); s.add_argument("--apply", action="store_true"); s.add_argument("--errors-out")
    s.add_argument("--trust-evidence", action="store_true", help="keep verified flags from the file (only for your own backups)")
    add("report", cmd_report, help="measured funnel numbers")
    s = add("status", cmd_status, help="funnel plus last successful run"); s.add_argument("--fail-if-stale", action="store_true")
    s = add("approve", cmd_approve, help="mark a lead as reviewed by you"); s.add_argument("lead"); s.add_argument("--reject", action="store_true")
    s = add("optout", cmd_optout, help="manage the opt-out ledger"); s.add_argument("action", choices=["add", "list", "reconsent"]); s.add_argument("value", nargs="?", default="")
    s.add_argument("--note"); s.add_argument("--reason")
    s = add("erase", cmd_erase, help="erase one person's data and keep only an opt-out hash"); s.add_argument("lead"); s.add_argument("--no-optout", action="store_true")
    s = add("reset", cmd_reset, help="clear leads you have not approved (--soft: also approved-but-unsent; --hard: everything) after a verified backup; keeps the opt-out ledger")
    s.add_argument("--yes", action="store_true", help="skip the typed confirmation"); s.add_argument("--backup-dir", help="where the dated zip goes (default ~/leadproof-backups; must be outside the data folder)")
    s.add_argument("--include-sent-log", action="store_true", help="no longer supported: use --hard")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--soft", action="store_true", help="also clear leads you approved but have not sent")
    g.add_argument("--hard", action="store_true", help="clear everything including the sent-message log (needs a terminal and typing HARD RESET; opt-outs are kept)")
    add("purge", cmd_purge, help="delete leads older than the retention window")
    add("verify", cmd_verify, help="re-open saved snapshots and re-check every quote")
    s = add("backup", cmd_backup, help="back up: zip (a local dated zip, no account) or to your own Google Sheet (login, push, pull, sync)"); s.add_argument("action", choices=["zip", "login", "push", "pull", "sync", "token"])
    s.add_argument("--backup-dir", help="for zip: where the dated zip goes (default ~/leadproof-backups; must be outside the data folder)")
    s.add_argument("--apply", action="store_true"); s.add_argument("--no-open", action="store_true"); s.add_argument("--trust-evidence", action="store_true", default=True)
    s.add_argument("--port", type=int, help="fixed loopback port for sign-in (needed when your OAuth client is a Web client with a registered redirect URI)")
    s = add("telegram", cmd_telegram, help="optional Telegram bot (counts and ids only)"); s.add_argument("action", choices=["test", "cards", "poll"]); s.add_argument("--once", action="store_true")
    s = add("ui", cmd_ui, help="open the local panel"); s.add_argument("--lan", action="store_true"); s.add_argument("--port", type=int); s.add_argument("--no-open", action="store_true")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args) or 0
    except (SystemExit, BrokenPipeError):
        raise
    except BaseException as e:               # every failure ends in two plain lines: what went wrong, what to do
        if os.environ.get("LEADPROOF_DEBUG") == "1":
            raise
        print(errors.format_error(e), file=sys.stderr)
        return 130 if isinstance(e, KeyboardInterrupt) else 1


if __name__ == "__main__":
    sys.exit(main())
