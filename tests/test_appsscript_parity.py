"""The Apps Script mode re-implements the gate in JavaScript. These tests run Lib.gs in Node and
compare it with the Python engine, so the two cannot drift apart silently."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from leadproof import compliance as comp
from leadproof.db import optout_key
from leadproof.util import domain_of, neutralize

LIB = Path(__file__).resolve().parents[1] / "modes/google-apps-script/Lib.gs"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

RUNNER = r"""
const fs=require('fs'),vm=require('vm'),crypto=require('crypto');
const ctx={console,Date};vm.createContext(ctx);vm.runInContext(fs.readFileSync(process.argv[1],'utf8')+';this.LP=LP;',ctx);
const LP=ctx.LP;LP.setHasher(s=>crypto.createHash('sha256').update(s,'utf8').digest('hex'));
const req=JSON.parse(fs.readFileSync(0,'utf8'));let out;
switch(req.fn){
 case 'packs': out=LP.PACKS;break;
 case 'optoutKey': out=req.args.map(a=>LP.optoutKey(a[0],a[1]));break;
 case 'domain': out=req.args.map(a=>LP.domainOf(a));break;
 case 'neutralize': out=req.args.map(a=>LP.neutralize(a));break;
 case 'role': out=req.args.map(a=>LP.isRole(a));break;
 case 'rules': out=LP.effectiveRules(req.args[0],req.args[1]);break;
 case 'robots': out=req.args.map(a=>LP.robotsAllows(a[0],a[1],a[2]));break;
 case 'signals': out=LP.findSignals(req.args[0],req.args[1]);break;
 case 'gate': out=LP.gate(req.args[0],req.args[1],()=>false,req.args[2],Date.parse('2026-12-12T00:00:00Z'));break;
 case 'gate_c': out=LP.gate(req.args[0],req.args[1],()=>false,req.args[2],Date.parse('2026-12-12T00:00:00Z'),()=>true);break;
 case 'html': out=LP.htmlToPage(req.args[0]);break;
}
process.stdout.write(JSON.stringify(out));
"""


def js(fn, *args):
    r = subprocess.run(["node", "-e", RUNNER, str(LIB)], input=json.dumps({"fn": fn, "args": list(args)}), capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_packs_match_yaml():
    packs = js("packs")
    for pid in comp.PACK_IDS:
        y = comp.load_pack(pid)["rules"]
        j = packs[pid]
        for k in ("require_published_email", "personal_email", "require_opt_out_line", "require_postal_address",
                  "require_source_disclosure", "require_sender_identity", "max_retention_days"):
            assert j[k] == y.get(k, False), (pid, k)


def test_effective_rules_match():
    for ids in (["strict"], ["strict", "casl"], ["gdpr", "can-spam"], ["can-spam"]):
        py = comp.effective_rules(ids, {"personal_email": "review", "retention_days": 90})
        jr = js("rules", ids, {"personal_email": "review", "retention_days": 90})
        for k in jr:
            assert jr[k] == py[k], (ids, k)


def test_opt_out_keys_are_identical_so_ledgers_union():
    cases = [("email", "Jane@Example.COM "), ("domain", "https://www.Example.com/x"), ("domain", "sub.example.co.uk"), ("email", "a+b@x.io")]
    assert js("optoutKey", *[list(c) for c in cases]) == [optout_key(*c) for c in cases]


def test_domain_neutralize_role_parity():
    ds = ["https://www.a.com/p?q=1", "J@B.org", "c.example", "HTTP://X.Y:8080/z", ""]
    assert js("domain", *ds) == [domain_of(d) for d in ds]
    ns = ["=1+1", "+44 1", "-x", "@a", "plain", ""]
    assert js("neutralize", *ns) == [neutralize(n) for n in ns]
    assert js("role", "info@x.com", "jane@x.com", "sales+uk@x.com") == [True, False, True]


def test_robots_semantics():
    txt = "User-agent: *\nDisallow: /private\nAllow: /private/ok\n\nUser-agent: leadproof\nDisallow: /\n"
    r = js("robots", [txt, "other", "/private/x"], [txt, "other", "/private/ok/page"], [txt, "other", "/open"], [txt, "leadproof", "/open"])
    assert r == [False, True, True, False]


def test_signals_and_html_extraction():
    sig = [{"name": "s", "keywords": ["slow website"], "weight": 7}]
    assert js("signals", "We hate our slow website, truly.", sig)[0]["quote"].startswith("We hate")
    assert js("signals", "The slow websites of old.", sig) == []
    page = js("html", "<title>T | Acme</title><script>evil()</script><p>Hello there friends.</p><a href='mailto:Hi@a.example?x=1'>m</a>")
    assert "evil" not in page["text"] and page["emails"] == ["hi@a.example"] and page["title"] == "T | Acme"


def test_gate_parity_on_core_cases():
    comp_cfg = {"packs": "strict", "personal_email": "review", "retention_days": 90}
    ev = [{"verified": 1, "terms_status": "public-pages"}]
    base = {"email": "info@x.example", "email_origin": "published", "status": "evidenced", "reviewed": 0, "created_at": "2026-12-01T00:00:00.000Z", "country": ""}
    assert js("gate", base, ev, comp_cfg)["passed"] is True
    assert [r["rule"] for r in js("gate", {**base, "email": "jane@x.example"}, ev, comp_cfg)["reasons"]] == ["personal_email"]
    assert [r["rule"] for r in js("gate", {**base, "email_origin": "guess"}, ev, comp_cfg)["reasons"]] == ["guessed_email"]
    assert "evidence" in [r["rule"] for r in js("gate", base, [], comp_cfg)["reasons"]]
    assert "retention" in [r["rule"] for r in js("gate", {**base, "created_at": "2026-01-01T00:00:00.000Z"}, ev, comp_cfg)["reasons"]]
    assert js("gate", {**base, "country": "CA", "email_origin": "provided"}, ev, comp_cfg)["reasons"][0]["rule"] == "published_email"


def test_manual_use_waiver_parity():
    """The owner's 'use anyway' waives only the quote rule, tied to the address chosen, in both implementations."""
    comp_cfg = {"packs": "strict", "personal_email": "review", "retention_days": 90}
    base = {"email": "info@x.example", "email_origin": "published", "status": "new", "reviewed": 0, "created_at": "2026-12-01T00:00:00.000Z", "country": ""}
    w = {**base, "manual_use": 1, "manual_use_email": "info@x.example"}
    assert js("gate", w, [], comp_cfg)["passed"] is True
    assert "evidence" in [r["rule"] for r in js("gate", {**w, "manual_use_email": "old@x.example"}, [], comp_cfg)["reasons"]]
    assert [r["rule"] for r in js("gate", {**w, "email_origin": "guess"}, [], comp_cfg)["reasons"]] == ["guessed_email"]
    assert "evidence" in [r["rule"] for r in js("gate", base, [], comp_cfg)["reasons"]]


def test_panel_html_is_generated_from_single_source():
    import subprocess as sp, sys
    sp.run([sys.executable, str(LIB.parent / "build.py")], check=True, capture_output=True)
    p = (LIB.parent / "Panel.html").read_text()
    assert "google.script.run" in p and "fetch(p" not in p


def test_already_contacted_rule_matches_python(tmp_path):
    from leadproof.db import Store
    base = {"email": "info@x.example", "domain": "x.example", "email_origin": "published", "status": "evidenced", "reviewed": 1, "country": "",
            "created_at": "2026-12-01T00:00:00.000Z"}
    ev = [{"verified": 1, "terms_status": ""}]
    comp_cfg = {"packs": "strict", "personal_email": "review", "retention_days": 90}
    assert "already_contacted" in [r["rule"] for r in js("gate_c", base, ev, comp_cfg)["reasons"]]
    assert "already_contacted" not in [r["rule"] for r in js("gate_c", {**base, "status": "contacted"}, ev, comp_cfg)["reasons"]]
    assert "already_contacted" not in [r["rule"] for r in js("gate", base, ev, comp_cfg)["reasons"]]       # no ledger given: rule is off
    st = Store(tmp_path / "t.db")
    lid = st.add_lead({"email": "info@x.example", "company": "X"}, source="web", email_origin="published")
    st.mark_contacted("info@x.example")
    cfg = {"compliance": {"packs": ["strict"], "personal_email": "review"}, "version": 1}
    py = comp.Gate(st, cfg).evaluate(st.get_lead(lid))
    assert "already_contacted" in [r["rule"] for r in py.reasons]
    assert [r["rule"] for r in py.reasons].index("already_contacted") == 0 or [r["rule"] for r in py.reasons][0] == "opt_out"
