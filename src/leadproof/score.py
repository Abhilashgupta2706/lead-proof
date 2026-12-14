"""Score from verified evidence only. Every point is traceable to an evidence row."""
from __future__ import annotations

import json

from .config import segment_settings
from .extract import keyword_hit


PROSPECT_CAP = 40.0


def _prospect_score(lead, seg, icp):
    """Rank a lead that has NO verified quote. These points are plain facts about the listing, not evidence of need, they are
    not tied to an evidence row, and they are capped below what any evidenced lead scores."""
    d = []
    if lead["email"] and lead["email_origin"] in ("published", "provided"):
        d.append({"reason": "prospect:published_email", "points": 15.0, "evidence_id": ""})
    if lead["phone"]:
        d.append({"reason": "prospect:phone", "points": 10.0, "evidence_id": ""})
    working = lead["domain"] and (lead["fetch_status"] if "fetch_status" in lead.keys() else "") != "dns" and (lead["site_dns"] if "site_dns" in lead.keys() else "") != "nxdomain"
    if not lead["domain"]:
        d.append({"reason": "prospect:no_website_listed", "points": 10.0, "evidence_id": ""})
    elif not working:
        d.append({"reason": "prospect:website_does_not_resolve", "points": 10.0, "evidence_id": ""})
    else:
        d.append({"reason": "prospect:website_listed", "points": 10.0, "evidence_id": ""})
    if icp and keyword_hit(" ".join([lead["company"] or "", lead["notes"] or ""]), icp):
        d.append({"reason": "prospect:segment_match", "points": 5.0, "evidence_id": ""})
    return min(sum(x["points"] for x in d), PROSPECT_CAP), d


def score_lead(store, cfg, lead) -> float:
    allsig = list(cfg.get("signals", [])) + [x for sg in cfg.get("segments") or [] for x in sg.get("signals") or []]
    weights = {"decision-maker": 5, **{s["name"]: s.get("weight", 10) for s in allsig}}
    seg = segment_settings(cfg, lead["segment"] if "segment" in lead.keys() else "")
    detail, seen, total = [], set(), 0.0
    ev = [e for e in store.evidence_for(lead["id"]) if e["verified"]]
    for e in ev:
        sig = e["signal"] or "evidence"
        if sig in seen:
            continue
        seen.add(sig)
        w = float(weights.get(sig, 10))
        total += w
        detail.append({"reason": f"signal:{sig}", "points": w, "evidence_id": e["id"]})
    icp = seg["keywords"]
    if icp and ev:
        text = " ".join([lead["company"] or "", lead["notes"] or ""] + [e["quote"] for e in ev])
        hit = keyword_hit(text, icp)
        if hit:
            total += 10
            detail.append({"reason": f"icp:{hit}", "points": 10.0, "evidence_id": ev[0]["id"]})
    if lead["email"] and lead["email_origin"] in ("published", "provided") and ev:
        total += 10
        detail.append({"reason": f"contact:{lead['email_origin']}", "points": 10.0, "evidence_id": ev[0]["id"]})
    if seg["score_bonus"] and ev:
        total += seg["score_bonus"]
        detail.append({"reason": f"segment:{seg['name']}", "points": seg["score_bonus"], "evidence_id": ev[0]["id"]})
    if not ev:
        total, detail = _prospect_score(lead, seg, icp)
    total = min(total, 100.0)
    r = store.db.execute("SELECT fit FROM ai_results WHERE lead_id=?", (lead["id"],)).fetchone()
    if r is not None:
        fit = float(r["fit"])
        mode = (cfg.get("engine") or {}).get("mode", "rules")
        if mode == "ai_full":
            total, detail = fit, [{"reason": "ai_fit", "points": fit, "evidence_id": ev[0]["id"] if ev else ""}]
        else:   # ai_assisted: half rules, half AI, both listed
            detail.append({"reason": "ai_fit (counts half)", "points": fit / 2, "evidence_id": ev[0]["id"] if ev else ""})
            total = min(100.0, total / 2 + fit / 2)
    store.db.execute("UPDATE leads SET score=?, score_detail=? WHERE id=?", (total, json.dumps(detail), lead["id"]))
    store.db.commit()
    return total


def score_all(store, cfg) -> int:
    n = 0
    for lead in store.all_leads():
        score_lead(store, cfg, lead)
        n += 1
    return n
