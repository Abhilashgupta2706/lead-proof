"""Score from verified evidence only. Every point is traceable to an evidence row."""
from __future__ import annotations

import json

from .config import segment_settings
from .extract import keyword_hit


def score_lead(store, cfg, lead) -> float:
    allsig = list(cfg.get("signals", [])) + [x for sg in cfg.get("segments") or [] for x in sg.get("signals") or []]
    weights = {s["name"]: s.get("weight", 10) for s in allsig}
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
    total = min(total, 100.0)
    store.db.execute("UPDATE leads SET score=?, score_detail=? WHERE id=?", (total, json.dumps(detail), lead["id"]))
    store.db.commit()
    return total


def score_all(store, cfg) -> int:
    n = 0
    for lead in store.all_leads():
        score_lead(store, cfg, lead)
        n += 1
    return n
