"""The compliance gate. On by default. Says exactly which rule blocked which lead.

Rule packs are summaries for engineering use, not legal advice. See docs/compliance.md.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import resources

import yaml

from .evidence import quote_in_text
from .util import ROLE_PREFIXES_DEFAULT, is_role_address, norm_ws, now_iso

PACK_IDS = ("strict", "gdpr", "can-spam", "casl", "dpdp")
EU_UK = {"AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU",
         "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "GB", "UK", "IS", "LI", "NO"}
COUNTRY_PACK = {**{c: "gdpr" for c in EU_UK}, "US": "can-spam", "CA": "casl", "IN": "dpdp"}
POLICY_RANK = {"allow": 0, "review": 1, "block": 2}
DISCLAIMER = "Rule packs are an engineering summary, not legal advice."


def load_pack(pack_id: str) -> dict:
    if pack_id not in PACK_IDS:
        raise ValueError(f"Unknown rule pack {pack_id!r}. Known: {', '.join(PACK_IDS)}")
    return yaml.safe_load(resources.files("leadproof").joinpath(f"rules/{pack_id}.yaml").read_text(encoding="utf-8"))


def effective_rules(pack_ids, cfg_compliance: dict) -> dict:
    """Combine packs. The strictest setting of each rule wins, config can only tighten."""
    packs = [load_pack(p) for p in dict.fromkeys(pack_ids)]
    eff = {"require_verified_evidence": True, "require_published_email": False, "personal_email": "allow",
           "require_opt_out_line": False, "require_postal_address": False, "require_source_disclosure": False,
           "require_sender_identity": False, "block_subject_prefixes": [], "max_retention_days": 3650}
    for p in packs:
        r = p["rules"]
        for k in ("require_verified_evidence", "require_published_email", "require_opt_out_line",
                  "require_postal_address", "require_source_disclosure", "require_sender_identity"):
            eff[k] = eff[k] or bool(r.get(k, False))
        if POLICY_RANK[r.get("personal_email", "allow")] > POLICY_RANK[eff["personal_email"]]:
            eff["personal_email"] = r["personal_email"]
        eff["block_subject_prefixes"] = sorted(set(eff["block_subject_prefixes"]) | set(r.get("block_subject_prefixes", [])))
        eff["max_retention_days"] = min(eff["max_retention_days"], r.get("max_retention_days", 3650))
    cp = cfg_compliance.get("personal_email", "review")
    if POLICY_RANK[cp] > POLICY_RANK[eff["personal_email"]]:
        eff["personal_email"] = cp
    eff["max_retention_days"] = min(eff["max_retention_days"], cfg_compliance.get("retention_days", 90))
    eff["packs"] = [p["id"] for p in packs]
    return eff


@dataclass
class GateResult:
    passed: bool
    channel: str = ""            # "email" or "public-post" when passed
    reasons: list = field(default_factory=list)

    def as_dict(self):
        return {"passed": self.passed, "channel": self.channel, "reasons": self.reasons}


def waived(lead) -> bool:
    """True when the owner clicked 'use anyway' for this lead AND its address is still the one they chose."""
    k = lead.keys()
    return "manual_use" in k and bool(lead["manual_use"]) and (lead["manual_use_email"] or "") == (lead["email"] or "")


class Gate:
    def __init__(self, store, cfg):
        self.store, self.cfg = store, cfg
        self.comp = cfg.get("compliance", {})
        self.role_prefixes = tuple(self.comp.get("role_prefixes") or ROLE_PREFIXES_DEFAULT)

    def packs_for(self, lead) -> list:
        packs = list(self.comp.get("packs") or ["strict"])
        if self.comp.get("region_auto", True):
            c = (lead["country"] or self.comp.get("default_country") or "").upper()
            if c in COUNTRY_PACK:
                packs.append(COUNTRY_PACK[c])
        return packs

    def rules_for(self, lead) -> dict:
        return effective_rules(self.packs_for(lead), self.comp)

    def evaluate(self, lead) -> GateResult:
        reasons = []

        def fail(rule, detail):
            reasons.append({"rule": rule, "detail": detail})

        rules = self.rules_for(lead)
        if self.store.is_opted_out(lead["email"], lead["domain"]) or lead["status"] == "suppressed":
            fail("opt_out", "on the opt-out ledger")
        if lead["email"] and lead["status"] != "contacted" and hasattr(self.store, "is_contacted") and self.store.is_contacted(lead["email"]):
            fail("already_contacted", "this address was already emailed (kept in the already-contacted ledger, which a reset does not clear)")
        ev = self.store.evidence_for(lead["id"])
        good = [e for e in ev if e["verified"]]
        if rules["require_verified_evidence"] and not good:
            if waived(lead):
                pass                      # the owner chose this lead by hand; every other rule below still applies
            else:
                fail("evidence", "no verified quote with a source URL")
        if any(e["terms_status"] == "terms-violating" for e in good) and not self.comp.get("allow_terms_violating_sources"):
            fail("source_terms", "evidence came from a source marked as breaching its terms")
        email = lead["email"]
        if email and "mail_dns" in lead.keys() and lead["mail_dns"] in ("nxdomain", "no_mail"):
            fail("email_domain", "domain does not exist: email will bounce" if lead["mail_dns"] == "nxdomain" else "the domain has no mail server: email will bounce")
        if email:
            if lead["email_origin"] == "guess":
                fail("guessed_email", "guessed addresses never pass")
            elif lead["email_origin"] == "none":
                fail("email_origin", "address has no recorded origin")
            if rules["require_published_email"] and lead["email_origin"] != "published":
                fail("published_email", "this pack accepts only publicly published addresses")
            if not is_role_address(email, self.role_prefixes):
                pol = rules["personal_email"]
                if pol == "block":
                    fail("personal_email", "named personal addresses are blocked")
                elif pol == "review" and not lead["reviewed"]:
                    fail("personal_email", "named personal address needs human review (approve it first)")
        try:
            age = (datetime.now(timezone.utc) - datetime.strptime(lead["created_at"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)).days
            if age > rules["max_retention_days"] and lead["status"] not in ("contacted",):
                fail("retention", f"older than {rules['max_retention_days']} days; purge or refresh")
        except (TypeError, ValueError):
            pass
        passed = not reasons
        channel = ("email" if email else "public-post") if passed else ""
        return GateResult(passed, channel, reasons)

    def run_all(self) -> dict:
        stats = {"passed": 0, "blocked": 0, "passed_manual": 0}
        reasons: dict = {}
        for lead in self.store.all_leads():
            if lead["status"] in ("rejected", "contacted"):
                continue
            res = self.evaluate(lead)
            self.store.db.execute(
                "INSERT INTO gate_results VALUES (?,?,?,?,?) ON CONFLICT(lead_id) DO UPDATE SET ts=excluded.ts, passed=excluded.passed, channel=excluded.channel, reasons=excluded.reasons",
                (lead["id"], now_iso(), int(res.passed), res.channel, json.dumps(res.reasons)))
            if res.passed:
                stats["passed"] += 1
                if waived(lead) and not any(e["verified"] for e in self.store.evidence_for(lead["id"])):
                    stats["passed_manual"] += 1
                if lead["status"] in ("new", "evidenced"):
                    self.store.db.execute("UPDATE leads SET status='gated' WHERE id=?", (lead["id"],))
            else:
                stats["blocked"] += 1
                for r in res.reasons:
                    reasons[r["rule"]] = reasons.get(r["rule"], 0) + 1
                if lead["status"] == "gated":
                    self.store.db.execute("UPDATE leads SET status='evidenced' WHERE id=?", (lead["id"],))
        self.store.db.commit()
        stats["blocked_by"] = reasons
        return stats

    def check_draft(self, lead, subject: str, body: str) -> GateResult:
        reasons = []
        rules = self.rules_for(lead)
        base = self.evaluate(lead)
        if not base.passed:
            reasons += [{"rule": "lead_gate:" + r["rule"], "detail": r["detail"]} for r in base.reasons]
        if base.passed and base.channel != "email":
            reasons.append({"rule": "channel", "detail": "no published email; reach this lead via the public source, not email"})
        ev = [e for e in self.store.evidence_for(lead["id"]) if e["verified"]]
        nbody = norm_ws(body)
        no_quote_ok = waived(lead) and not ev          # a hand-picked lead with no evidence cannot be asked to quote any
        if not no_quote_ok and not any(quote_in_text(e["quote"], nbody) for e in ev):
            reasons.append({"rule": "quote", "detail": "draft must quote the verified evidence word for word"})
        if no_quote_ok:
            if rules["require_source_disclosure"] and not (lead["url"] and lead["url"] in body):
                reasons.append({"rule": "source_disclosure", "detail": "draft must say where the contact was found (include the lead's source URL)"})
        elif rules["require_source_disclosure"] and not any(e["source_url"] in body for e in ev):
            reasons.append({"rule": "source_disclosure", "detail": "draft must say where the contact was found (include the source URL)"})
        from .draft import has_placeholder
        if has_placeholder(body) or has_placeholder(subject):
            reasons.append({"rule": "placeholder", "detail": "the draft still has an unfilled slot ([[ ]]); write your own opening line in the panel"})
        if re.search(r"OpenStreetMap, a public map \((?!https://www\.openstreetmap\.org/)", nbody):
            reasons.append({"rule": "source_wording", "detail": "the draft says OpenStreetMap but links to another site; write it again"})
        opt = norm_ws(self.cfg["draft"].get("opt_out_line", ""))
        if rules["require_opt_out_line"] and (not opt or opt.casefold() not in nbody.casefold()):
            reasons.append({"rule": "opt_out_line", "detail": "draft must contain the configured opt-out line exactly"})
        offer = self.cfg["offer"]
        if rules["require_postal_address"]:
            addr = norm_ws(offer.get("postal_address", ""))
            if not addr or addr.casefold() not in nbody.casefold():
                reasons.append({"rule": "postal_address", "detail": "draft must include the sender's postal address from config" + (f" (it expects: {addr})" if addr else " (offer.postal_address is empty in the config)")})
        if rules["require_sender_identity"]:
            who = norm_ws(offer.get("sender_name", ""))
            if not who or who.casefold() not in nbody.casefold():
                reasons.append({"rule": "sender_identity", "detail": "draft must name the sender (offer.sender_name)"})
        subj = (subject or "").strip().lower()
        if not subj:
            reasons.append({"rule": "subject", "detail": "subject is empty"})
        for pre in rules["block_subject_prefixes"]:
            if subj.startswith(pre):
                reasons.append({"rule": "deceptive_subject", "detail": f"subject starts with {pre!r}, which implies a prior thread"})
        return GateResult(not reasons, "email" if not reasons else "", reasons)
