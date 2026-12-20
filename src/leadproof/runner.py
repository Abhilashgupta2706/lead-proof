"""The find pipeline: plan -> fetch -> extract -> evidence -> score -> gate. Resumable and capped."""
from __future__ import annotations

import json

from . import engine_ai
from . import evidence as ev
from . import ai
from .compliance import Gate
from .config import segment_settings
from .extract import exclude_hit, find_decision_maker, find_signals, keyword_hit
from .fetch import Blocked, Fetcher, classify_fetch_error, describe_fetch_failure
from .score import score_all
from . import ai as ai_mod
from . import errors
from . import search_providers as sp
from .site_cues import BOOSTERS
from .sources import REGISTRY, Candidate
from .util import domain_of, normalize_email, now_iso


SEARCH_MODES = ("auto", "free", "key")


def search_off(cfg, spec: dict, mode: str = "auto") -> bool:
    """True when a `search` source is not used this run: always in 'free' mode, and without its key in 'auto' mode.
    In 'key' mode run_find has already refused to start if a key is missing, so nothing is off."""
    if spec.get("type") != "search":
        return False
    return mode == "free" or (mode == "auto" and not sp.api_key(cfg, spec.get("provider") or sp.DEFAULT_PROVIDER))


def check_search_mode(cfg, mode: str, only_segments=None) -> None:
    """mode 'key' means the user chose to use web search: if a key it needs is missing, say so and run nothing."""
    if mode not in SEARCH_MODES:
        raise ValueError(f"search must be one of {SEARCH_MODES}")
    if mode != "key":
        return
    specs = sp.search_specs(cfg) if not only_segments else [x for sg in cfg.get("segments") or [] if sg["name"] in only_segments
                                                           for x in sg.get("sources") or [] if x.get("type") == "search"]
    if not specs:
        raise sp.SearchKeyMissing("You chose to run with web search, but no web search source is set in your settings. Choose 'free sources only' or add a source of type search.")
    need = sorted({sp.KEY_ENV[x.get("provider") or sp.DEFAULT_PROVIDER] for x in specs if not sp.api_key(cfg, x.get("provider") or sp.DEFAULT_PROVIDER)})
    if need:
        raise sp.SearchKeyMissing(f"You chose to run with web search, but {', '.join(need)} is not set. Add it to the .env file and run again, or choose 'free sources only'. Nothing was run.")


def plan_tasks(cfg, only_segments=None, search: str = "auto") -> list:
    """Global sources have no segment. Each segment's own sources are tagged with its name."""
    tasks = []
    groups = [("", cfg["sources"])] + [(sg["name"], sg.get("sources") or []) for sg in cfg.get("segments") or []]
    if only_segments:
        groups = [(s, sp_) for s, sp_ in groups if s in only_segments]
    for seg, specs in groups:
        for spec in specs:
            src = REGISTRY[spec["type"]]
            if search_off(cfg, spec, search):
                continue                      # free mode, or no key in auto mode: this source is skipped, OSM, HN and others still run
            for t in src.plan(spec):
                tasks.append((spec["type"], {**t, "segment": seg}))
    return tasks


def skipped_search(cfg, only_segments=None, search: str = "auto") -> dict:
    """Which parts of the plan are dropped because a search source has no key: {'segments_idle': [...], 'segments_partial': [...]}.
    A segment is idle when ALL of its sources are skipped, so it will find nothing at all this run."""
    idle, partial = [], []
    groups = [(sg["name"], sg.get("sources") or []) for sg in cfg.get("segments") or []]
    if only_segments:
        groups = [(n, sp_) for n, sp_ in groups if n in only_segments]
    for name, specs in groups:
        dead = [x for x in specs if search_off(cfg, x, search)]
        if dead and len(dead) == len(specs):
            idle.append(name)
        elif dead:
            partial.append(name)
    return {"segments_idle": idle, "segments_partial": partial}


def internet_works() -> bool:
    """One cheap check that tells a dead website from a dead connection: can this computer reach a site that is always there, the way
    the run itself does (through any proxy)? Any answer, even an error page, means the connection works."""
    import urllib.error
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request("https://nominatim.openstreetmap.org/", method="HEAD"), timeout=6).close()
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def explain_run(stats: dict, cfg) -> list:
    """Plain sentences saying WHY a run read few or no pages, so a zero is never silent."""
    out = []
    days = cfg["budget"].get("refetch_after_days", 7)
    keys = stats.get("search_skipped_no_key") or []
    idle = stats.get("segments_idle") or []
    if idle and stats.get("search_mode") == "free":
        out.append(f"{len(idle)} group(s) were skipped because you chose free sources only and they have no free source in your settings: {', '.join(idle)}. "
                   "Choose 'Free sources and web search' (needs a search key in .env) to run them, or give them a map source (type: osm).")
    elif idle:
        out.append(f"{len(idle)} group(s) were skipped completely because they only use web search and no search key is set ({', '.join(keys) or 'none'}; add it to the .env file): {', '.join(idle)}.")
    elif keys and stats.get("search_mode", "auto") == "auto":
        out.append(f"Web search was skipped (no {', '.join(keys)}); other sources still ran.")
    if stats.get("tasks_planned", 0) and not stats.get("tasks_new") and stats.get("tasks_already_done") == stats.get("tasks_planned"):
        out.append(f"All {stats['tasks_already_done']} planned map or web searches were already finished in an earlier run. They are only repeated after {days} days, "
                   "so there was nothing new to fetch. Tick 'Read pages again' (or run with --refetch) to redo them.")
    elif stats.get("tasks_already_done"):
        out.append(f"{stats['tasks_already_done']} planned search(es) were skipped because they finished less than {days} days ago ('Read pages again' redoes them).")
    if stats.get("tasks_failed_waiting"):
        out.append(f"{stats['tasks_failed_waiting']} planned search(es) failed or were blocked earlier and are retried after {days} days; 'Read pages again' retries them now.")
    if stats.get("segments_partial"):
        out.append(f"Web search did not run for: {', '.join(stats['segments_partial'])}"
                   + (" because you chose free sources only" if stats.get("search_mode") == "free" else " because no search key is set")
                   + ". Their free sources did run. To include web search, add the key to .env and choose 'Free sources and web search'.")
    if not stats.get("pages") and stats.get("pending_at_start") and (stats.get("blocked") or stats.get("errors")):
        out.append(f"{stats['pending_at_start']} task(s) were waiting but none read a page: {stats.get('blocked', 0)} blocked and {stats.get('errors', 0)} failed. See 'failures' in the full output.")
    ai_s = stats.get("ai") or {}
    if ai_s.get("errors"):
        pr, fx = errors.explain(ai_mod.AIError(ai_s.get("last_error", "")))
        out.append(f"The AI step failed on {ai_s['errors']} of {ai_s.get('calls', 0)} call(s): {pr} {fx}" if ai_s["errors"] >= ai_s.get("calls", 0)
                   else f"The AI step failed on {ai_s['errors']} of {ai_s.get('calls', 0)} call(s). Those leads were not judged this time; run again to retry. Last problem: {pr} {fx}")
    kinds = stats.get("failure_kinds") or {}
    net_n = kinds.get("dns", 0) + kinds.get("network", 0)
    if net_n >= 1 and net_n >= 0.8 * sum(kinds.values()) and not stats.get("new_leads") and not internet_works():
        stats["internet_down"] = True
        out.append("Several website names could not be looked up and no lead was found. Your internet connection (or VPN or DNS) is probably down. "
                   "Check it, then run again: nothing was lost and failed searches are retried.")
    else:
        for k, n in sorted(kinds.items(), key=lambda kv: -kv[1]):
            if k in ("robots",):
                continue
            out.append(f"{n} request(s) failed: {describe_fetch_failure(k)}. {errors.fetch_fix(k)}")
    if stats.get("capped"):
        out.append(f"{stats['capped']} result(s) were not saved because this run already saved the most new leads it is allowed to ({cfg['budget']['max_new_leads_per_run']}, "
                   "setting budget.max_new_leads_per_run). Run again to continue, or raise that number.")
    if not stats.get("tasks_planned") and not stats.get("pending_at_start"):
        out.append("Nothing could be planned: your settings list no place to look. Open leadproof.config.yaml and give at least one group (segment) a source that needs no key, for example `type: osm` (map listings), then run again. If you chose 'Free sources only', groups that only use web search are skipped.")
    return out


def _target(t: dict) -> str:
    if t.get("type") in ("osm_geo", "osm_query"):
        return f"{t['type']}:{t.get('place', '')}#{t.get('tag', '')}"
    if t.get("type") == "hn_threads":
        return f"hn_threads:{t.get('title', '')}"
    if t.get("type") == "hn_comments":
        return f"hn_comments:{t.get('story', '')}#{t.get('kw', '')}"
    return t.get("url") or t.get("query") or f"{t.get('file', '')}#{t.get('n', '')}"


def _describe(t: dict) -> str:
    k = t.get("type", "")
    seg = f" [{t['segment']}]" if t.get("segment") else ""
    if k == "osm_geo":
        return f"Finding the place on the map: {t.get('place', '')}{seg}"
    if k == "osm_query":
        return f"Listing businesses on the map: {t.get('tag', '')} in {t.get('place', '')}{seg}"
    if k == "hn_threads":
        return f"Finding the Hacker News thread: {t.get('title', '')}{seg}"
    if k == "hn_comments":
        return f"Reading Hacker News comments{(' about ' + t['kw']) if t.get('kw') else ''}{seg}"
    if k == "search":
        return f"Web search: {t.get('query', '')[:60]}{seg}"
    return f"Reading page: {(t.get('url') or t.get('file') or '')[:80]}{seg}"


def _note_failure(stats: dict, task: dict, why: str, fix: str = "") -> None:
    """Keep the first few failures so a run can say WHICH search or page failed, why, and what to do (never page contents)."""
    kind = classify_fetch_error(why)
    if "Overpass" in why:
        stats["notice"] = ("The free map service (OpenStreetMap's Overpass) failed on every server"
                           + (" because it is busy or down on their side (a server error, not something you did)" if kind.startswith("http_5") else "")
                           + ". Nothing was lost. Wait a few minutes, then run again with 'Read pages again' ticked (or --refetch) to retry those map searches. "
                             "You can add more servers under overpass_servers in the osm source.")
    if "refused the key" in why or ("is not set" in why and task.get("type") == "search"):
        stats["search_key_refused"] = True
        stats["notice"] = ("The web search service did not accept your key, so no web search ran. Copy a fresh key into your .env file and run again, "
                           "or choose 'Free sources only' to run without it.")
    kinds = stats.setdefault("failure_kinds", {})
    kinds[kind] = kinds.get(kind, 0) + 1
    f = stats.setdefault("failures", [])
    if len(f) < 15:
        f.append({"segment": task.get("segment", ""), "target": _target(task)[:120], "kind": kind, "error": describe_fetch_failure(kind) + " | " + why[:120],
                  "what_to_do": fix or errors.fetch_fix(kind)})


PAGE_TASKS = {"web", "sitemap", "csvrow"}      # tasks that read a business's page; only these count toward budget.max_pages_per_run


def _task_key(t: dict) -> str:
    return f"{t.get('segment', '')}|{_target(t)}"


def upsert_lead(store, cfg, c: dict, stats: dict):
    """Find or create the lead for a candidate (dict). Returns its id, or None when the new-lead cap is hit."""
    email, domain = c.get("email", ""), c.get("domain", "")
    origin = c.get("email_origin", "none")
    lead = store.find_match(email=email, domain=domain, url=c.get("url", ""))
    if lead is None and email:
        up = store.find_match(domain=domain)  # upgrade a domain-only lead that had no address yet
        if up is not None:
            store.update_fields(up["id"], {"email": email}, email_origin=origin)
            lead = store.get_lead(up["id"])
    if lead is None and domain:
        # an earlier run could not read this site and kept the map entry: this is the same business, not a second lead
        r = store.db.execute("SELECT * FROM leads WHERE domain=? AND url=? AND fetch_status!='' AND status='new' AND source='osm'", (domain, c.get("url", ""))).fetchone()
        if r is not None:
            if email and r["email_origin"] == "provided":      # the map's own address: the site's address replaces it
                store.update_fields(r["id"], {"email": email}, email_origin=origin)
            lead = store.get_lead(r["id"])
    listing_only = not email and not domain          # a map entry with no website and no address: counted apart, so a long list of them cannot use up the cap and crowd out businesses with a website
    bucket = "new_listings" if listing_only else "new_leads"
    if lead is None:
        if stats.get(bucket, 0) >= cfg["budget"]["max_new_leads_per_run"]:
            stats["capped"] += 1
            return None
        lid = store.add_lead(
            {"email": email, "domain": domain, "company": c.get("company", ""), "name": c.get("name", ""), "role_title": c.get("role_title", ""), "url": c.get("url", ""),
             "country": c.get("country") or cfg["compliance"].get("default_country", ""), "phone": c.get("phone", ""), "notes": c.get("notes", "")},
            source=c.get("source", ""), segment=c.get("segment", ""), email_origin=origin if email else "none")
        stats[bucket] = stats.get(bucket, 0) + 1
        return lid
    if email and origin == "published":
        store.mark_published(email, domain)
    return lead["id"]


def ingest(store, cfg, cand: Candidate, stats: dict) -> None:
    text = cand.text or ""
    domain = "" if cand.listing else (cand.domain or domain_of(cand.url or cand.email))
    seg = segment_settings(cfg, cand.segment)
    hay = " ".join([text, cand.title, cand.company, domain])
    ex = exclude_hit(hay, seg["exclude"])
    if ex:
        stats["excluded"] += 1
        store.log("", "excluded", f"matched exclude keyword {ex!r} at {cand.url}")
        return
    # A map result was already chosen by its tag (dentist, accountant...), so the segment keywords are not asked of it again:
    # "dental" would otherwise throw away every "dentist" and every doctor listing.
    if seg["keywords"] and engine_ai.mode(cfg) != "ai_full" and cand.source != "osm" and not keyword_hit(hay, seg["keywords"]):
        stats["off_icp"] += 1
        return
    email = normalize_email(cand.email)
    if cand.fetch_status and domain and not store.find_match(email=email) and store.db.execute("SELECT 1 FROM leads WHERE domain=? AND url=?", (domain, cand.url)).fetchone():
        return     # this site could not be read this time and its map entry is already a lead: nothing to add
    if engine_ai.mode(cfg) == "ai_full":
        # AI reads the page. Exclusions ran above, the ledger runs now, both BEFORE any text goes to a model.
        if store.is_opted_out(email, domain) or not text:
            stats["opted_out_skipped" if text else "dropped_no_evidence"] += 1
            return
        if stats["ai_queued"] >= cfg["budget"]["max_new_leads_per_run"]:
            stats["capped"] += 1
            return
        if email and cand.email_origin == "published":
            store.mark_published(email, domain)    # an unchanged page queues no new job, so the upgrade cannot wait for one
        h = ev.save_snapshot(cfg.snapshot_dir, text)
        payload = {"cand": {"source": cand.source, "url": cand.url, "title": cand.title, "company": cand.company, "name": cand.name,
                            "email": email, "email_origin": cand.email_origin if email else "none", "country": cand.country,
                            "phone": cand.phone, "domain": domain, "terms_status": cand.terms_status, "segment": cand.segment},
                   "snapshot": h}
        if engine_ai.enqueue(store, "read", f"{cand.segment}|{cand.url}|{h}", payload):
            stats["ai_queued"] += 1
        return
    found = find_signals(text, seg["signals"]) if text else []
    if found and all(sig in BOOSTERS for sig, _w, _q in found):   # a footer year alone is not a reason to contact anyone
        stats["dropped_weak_evidence"] = stats.get("dropped_weak_evidence", 0) + 1
        found = []
    prospect = not found
    if prospect and cand.source != "osm":
        stats["dropped_no_evidence"] += 1                          # only map listings are kept without evidence; random pages are not
        return
    if store.is_opted_out(email, domain):
        stats["opted_out_skipped"] += 1
        return
    dm = find_decision_maker(text) if text and cand.source != "csv" else None     # the page itself names an owner or manager
    lid = upsert_lead(store, cfg, {"email": email, "domain": domain, "company": cand.company, "name": cand.name or (dm[0] if dm else ""), "notes": cand.notes_addr,
                                   "role_title": dm[1] if dm else "", "url": cand.url,
                                   "country": cand.country, "phone": cand.phone, "source": cand.source, "segment": cand.segment,
                                   "email_origin": cand.email_origin}, stats)
    if lid is None:
        return
    store.set_fetch_status(lid, cand.fetch_status)
    if cand.email_page:
        store.log(lid, "email_page", cand.email_page)      # the address was shown on this page of the site, not on the first one
    if prospect:
        # Kept without evidence: shown in the panel as "no evidence", ranked below evidenced leads, and still blocked by the gate
        # unless the owner clicks 'use anyway' for it. No evidence row is ever invented for it.
        stats["prospects"] = stats.get("prospects", 0) + 1
        snap = ev.save_snapshot(cfg.snapshot_dir, text) if text else ""      # the page text stays on this computer; a draft may later quote a line from it
        store.log(lid, "prospect", json.dumps({"source": cand.source, "url": cand.url, "terms": cand.terms_status, "snapshot": snap}))
        return
    h = ev.save_snapshot(cfg.snapshot_dir, text)
    added = 0
    for sig, _w, quote in found:
        ok = int(ev.quote_in_text(quote, text))
        if store.add_evidence(lid, quote, cand.url, h, signal=sig, verified=ok, terms_status=cand.terms_status):
            added += 1
    if dm and store.add_evidence(lid, dm[2], cand.url, h, signal="decision-maker", verified=int(ev.quote_in_text(dm[2], text)), terms_status=cand.terms_status):
        stats["decision_makers"] += 1
    stats["evidence_added"] += added
    store.log(lid, "provenance", json.dumps({"source": cand.source, "url": cand.url, "snapshot": h,
                                             "terms": cand.terms_status, "robots": "allowed"}))
    if store.get_lead(lid)["status"] == "new" and added:
        store.set_status(lid, "evidenced")


def check_emails(store, cfg, fetcher, stats: dict) -> None:
    """Free checks on every lead address: invalid ones (bad syntax, disposable, no MX) are removed from the lead and logged.
    Risky ones (free provider, role address) stay and are logged. Nothing is ever sent or probed."""
    from . import emailcheck
    for lead in store.all_leads():
        if not lead["email"] or lead["status"] in ("suppressed", "sent"):
            continue
        mx = "unknown"                       # DNS is handled by dnscheck (check_domains): it never deletes an address, the gate blocks instead
        verdict, why = emailcheck.check(lead["email"], mx, tuple(cfg["compliance"].get("role_prefixes") or ()) or emailcheck.ROLE_PREFIXES_DEFAULT)
        store.log(lead["id"], "email_check", json.dumps({"verdict": verdict, "reason": why, "mx": mx}))
        if verdict == "invalid":
            store.update_fields(lead["id"], {"email": ""}, email_origin="none")
            stats["emails_invalid"] += 1
        elif verdict == "risky":
            stats["emails_risky"] += 1


def check_domains(store, cfg, stats: dict) -> None:
    """Mail and site domain checks for every lead (see dnscheck). Never removes an address; the gate blocks dead domains instead."""
    from . import dnscheck
    if dnscheck.enabled(cfg):
        r = dnscheck.refresh_all(store, cfg)
        stats["domains_checked"], stats["dead_mail_domains"] = r["checked"], r["blocked"]


def run_find(cfg, store, fetcher: Fetcher | None = None, dry_run: bool = False, refetch: bool = False, ai_transport=None, only_segments=None, progress=None, search: str = "auto") -> dict:
    check_search_mode(cfg, search, only_segments)      # 'key': a missing key stops everything here, before anything is fetched or saved
    planned = plan_tasks(cfg, only_segments, search)
    skipped = sp.missing_keys(cfg) if search == "auto" else []
    if dry_run:
        return {"dry_run": True, "search_skipped_no_key": skipped, "planned_fetches": len(planned),
                "tasks": [{"source": s, "segment": t.get("segment", ""), "target": _target(t)} for s, t in planned][:200],
                **skipped_search(cfg, only_segments, search),
                "page_cap": cfg["budget"]["max_pages_per_run"], "model_calls": 0, "model_spend_usd": 0,
                "ai_estimate": engine_ai.estimate(cfg, len(planned))}
    if engine_ai.uses_ai(cfg) and ai.settings(cfg)["provider"] != "agent":
        ai.preflight(cfg)                    # fail before fetching anything if the key or setting is wrong
    fetcher = fetcher or Fetcher(delay=float(cfg["budget"]["request_delay_seconds"]))
    say = progress or (lambda m: None)
    fetcher.progress = say
    run_id = store.start_run("find")
    stats = {"search_mode": search, "search_skipped_no_key": skipped, **{k: 0 for k in ("requeued", "pages", "blocked", "errors", "new_leads", "evidence_added", "dropped_no_evidence",
                            "excluded", "off_icp", "opted_out_skipped", "capped", "ai_queued", "decision_makers", "emails_invalid", "emails_risky")}}
    ok = True
    if skipped:
        store.log("", "search_skipped", f"no key for {', '.join(skipped)}: search sources skipped this run")
    try:
        stats.update(skipped_search(cfg, only_segments, search))
        stats["tasks_planned"] = len(planned)
        stats["tasks_new"] = sum(1 for s, t in planned if store.enqueue(s, _task_key(t), t))
        stats["requeued"] = store.requeue_stale(float(cfg["budget"].get("refetch_after_days", 7)), force=refetch, segments=only_segments)
        stats["pending_at_start"] = len(store.pending_tasks(100000, only_segments))
        stats["tasks_already_done"] = sum(1 for s_, t_ in planned if store.task_state(s_, _task_key(t_)) == "done")
        stats["tasks_failed_waiting"] = sum(1 for s_, t_ in planned if store.task_state(s_, _task_key(t_)) in ("blocked", "error", "exhausted"))
        say(f"Starting: {len(planned)} search(es) planned, {stats['tasks_new']} new, {stats['tasks_already_done']} skipped (finished less than "
            f"{cfg['budget'].get('refetch_after_days', 7)} days ago), {stats['tasks_failed_waiting']} failed earlier and waiting; {stats['requeued']} old task(s) put back in the queue. {stats['pending_at_start']} task(s) waiting; page cap {cfg['budget']['max_pages_per_run']}.")
        if stats["segments_idle"]:
            say(f"Skipped (needs a search key): {', '.join(stats['segments_idle'])}.")
        cap = cfg["budget"]["max_pages_per_run"]
        tried: set = set()
        dead_providers: set = set()
        while True:
            batch = [r for r in store.pending_tasks(50 + len(tried), only_segments) if r["id"] not in tried][:50]
            if not batch:
                break
            tried.update(r["id"] for r in batch)
            for row in batch:
                task, src = json.loads(row["payload"]), REGISTRY[row["source"]]
                if task.get("type") == "search" and task.get("provider") in dead_providers:
                    continue                      # this provider already refused the key in this run: do not send it more searches
                if task.get("type") == "search" and search_off(cfg, {"type": "search", "provider": task.get("provider")}, search):
                    continue                      # a web search waiting from an earlier run: it stays waiting, a free-only run never calls web search
                reads_page = task.get("type") in PAGE_TASKS
                if reads_page and stats["pages"] >= cap:
                    continue                      # stays pending for the next run; map and search lookups never use up the page cap
                if reads_page:
                    stats["pages"] += 1
                say(f"[{stats['pages']}/{cap}] {_describe(task)}" if reads_page else f"[lookup] {_describe(task)}")
                try:
                    res = src.process(task, fetcher, cfg)
                except Blocked as e:
                    stats["blocked"] += 1
                    _note_failure(stats, task, "blocked: " + str(e))
                    store.log("", "fetch_blocked", f"{_task_key(task)}: {e}")
                    store.finish_task(row["id"], "blocked", str(e))
                    continue
                except Exception as e:  # network or parse error: retry up to 3 times across runs
                    stats["errors"] += 1
                    _note_failure(stats, task, str(e), getattr(e, "fix", ""))
                    if isinstance(e, sp.SearchKeyMissing) and "refused" in str(e):
                        dead_providers.add(task.get("provider"))
                    store.log("", "fetch_error", f"{_task_key(task)}: {e}")
                    store.db.execute("UPDATE tasks SET attempts=attempts+1, error=?, done_at=? WHERE id=?", (str(e)[:300], now_iso(), row["id"]))
                    store.db.commit()
                    continue
                for nt in res.new_tasks:
                    nt = {**nt, "segment": task.get("segment", "")}
                    store.enqueue(row["source"], _task_key(nt), nt)
                for cand in res.candidates:
                    cand.segment = task.get("segment", "")
                    ingest(store, cfg, cand, stats)
                if res.error:      # the listing was kept, but its website could not be read: say why, and try again next run unless robots.txt said no
                    if res.blocked:
                        stats["blocked"] += 1
                        _note_failure(stats, task, "blocked: " + res.error)
                        store.log("", "fetch_blocked", f"{_task_key(task)}: {res.error}")
                        store.finish_task(row["id"], "blocked", res.error)
                    else:
                        stats["errors"] += 1
                        _note_failure(stats, task, res.error)
                        store.log("", "fetch_error", f"{_task_key(task)}: {res.error}")
                        store.db.execute("UPDATE tasks SET attempts=attempts+1, error=?, done_at=? WHERE id=?", (res.error[:300], now_iso(), row["id"]))
                        store.db.commit()
                    continue
                store.finish_task(row["id"], "done")
        say("Fetching done. Checking addresses, scoring and running the compliance gate...")
        if engine_ai.uses_ai(cfg):
            if engine_ai.mode(cfg) == "ai_assisted":
                stats["ai_queued"] += engine_ai.enqueue_judges(store, cfg)
            stats["ai"] = engine_ai.process_jobs(store, cfg, ai_transport)
        check_emails(store, cfg, fetcher, stats)
        check_domains(store, cfg, stats)
        ev.reverify(store, cfg.snapshot_dir)
        score_all(store, cfg)
        stats["gate"] = Gate(store, cfg).run_all()
        stats["explain"] = explain_run(stats, cfg)
        for line in stats["explain"]:
            say(line)
        if stats.get("internet_down") or stats.get("search_key_refused"):
            ok = False                         # not a successful run: the "last successful run" date and the exit code say so
            stats["failed_run"] = "internet down" if stats.get("internet_down") else "search key refused"
    except Exception as e:
        ok = False
        stats["fatal"] = str(e)
        raise
    finally:
        store.finish_run(run_id, ok, stats)
    return stats
