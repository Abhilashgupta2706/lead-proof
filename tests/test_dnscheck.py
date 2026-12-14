"""Dead mail domains are found with fake DNS answers (no network), block drafting and sending, and are looked at again at Approve and before a batch."""
import pytest

from leadproof import compliance as comp, dnscheck, draft as draftmod, send as sendmod
from leadproof.db import Store
from test_ai_drafts import approved, reply, tr  # noqa: F401
from test_prospects import osm_run  # noqa: F401
from test_prospects import by_name


def doh(answers):
    """answers: {(provider_host, type): (status, [records])}; a missing key = the provider failed."""
    def get(url):
        host = url.split("/")[2]
        t = url.split("type=")[1]
        a = answers.get((host, t))
        if a is None:
            return None
        return {"Status": a[0], "Answer": [{"type": {"MX": 15, "A": 1, "AAAA": 28}[t], "data": d} for d in a[1]]}
    return get


CF, GG = "cloudflare-dns.com", "dns.google"


def both(status, recs=(), t="MX"):
    return {(CF, t): (status, list(recs)), (GG, t): (status, list(recs))}


def test_nxdomain_needs_both_providers():
    assert dnscheck.mail_status("dead.example", doh(both(3))) == "nxdomain"
    assert dnscheck.mail_status("dead.example", doh({(CF, "MX"): (3, [])})) == "unknown"          # one provider failed: never block on it
    assert dnscheck.mail_status("dead.example", doh({(CF, "MX"): (3, []), (GG, "MX"): (2, [])})) == "unknown"   # SERVFAIL is a failure


def test_mx_present_or_implicit_mx_is_ok_and_null_mx_is_no_mail():
    assert dnscheck.mail_status("a.example", doh(both(0, ["10 mail.a.example."]))) == "ok"
    a = {**both(0, []), **both(0, ["192.0.2.1"], "A")}
    assert dnscheck.mail_status("a.example", doh(a)) == "ok"                                        # RFC 5321: no MX, use the A record
    nm = {**both(0, ["0 ."]), **both(0, [], "A"), **both(0, [], "AAAA")}
    assert dnscheck.mail_status("a.example", doh(nm)) == "no_mail"
    half = {**both(0, []), (CF, "A"): (0, [])}                                                      # the address lookup failed: unknown
    assert dnscheck.mail_status("a.example", doh(half)) == "unknown"


def test_only_a_clean_domain_name_is_sent_and_free_providers_are_skipped():
    seen = []
    dnscheck.mail_status("Bücher.example", lambda u: seen.append(u))
    assert all("@" not in u and "xn--bcher-kva.example" in u for u in seen)
    assert dnscheck.mail_status("gmail.com", lambda u: 1 / 0) == "ok"
    assert dnscheck.mail_status("bad domain!", lambda u: 1 / 0) == "unknown"


def test_site_status_uses_the_local_resolver_only():
    import socket
    def nx(h, p): raise socket.gaierror(socket.EAI_NONAME, "no")
    def again(h, p): raise socket.gaierror(socket.EAI_AGAIN, "try later")
    assert dnscheck.site_status("dead.example", nx) == "nxdomain"
    assert dnscheck.site_status("slow.example", again) == "unknown"
    assert dnscheck.site_status("fine.example", lambda h, p: [("x",)]) == "ok"


@pytest.fixture
def dead(approved, monkeypatch):
    cfg, store, q = approved
    cfg["email_check"] = {"dns": True}
    state = {"mail": "nxdomain"}
    monkeypatch.setattr(dnscheck, "mail_status", lambda d, get=None: state["mail"])
    monkeypatch.setattr(dnscheck, "site_status", lambda d, resolve=None: "nxdomain")
    return cfg, store, q, state


def test_dead_domain_blocks_drafting_approval_and_keeps_the_phone(dead):
    cfg, store, q, state = dead
    dnscheck.refresh_lead(store, cfg, q["id"])
    row = store.get_lead(q["id"])
    assert row["mail_dns"] == "nxdomain" and row["site_dns"] == "nxdomain" and row["email"] and row["phone"]
    assert "email_domain" in {r["rule"] for r in comp.Gate(store, cfg).evaluate(row).reasons}
    with pytest.raises(ValueError, match="email_domain"):
        draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    state["mail"] = "ok"                                              # it recovers: nothing sticky
    dnscheck.refresh_lead(store, cfg, q["id"])
    assert draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))["ai"]


def test_domain_is_rechecked_before_a_batch_and_before_each_message(dead):
    cfg, store, q, state = dead
    state["mail"] = "ok"
    r = draftmod.write_with_ai(store, cfg, q["id"], transport=tr(reply()))
    store.mark_reviewed(r["draft"])
    assert sendmod.plan(store, cfg)["count"] == 1                     # fine now
    state["mail"] = "nxdomain"                                        # the domain dies after approval
    p = sendmod.plan(store, cfg)
    assert p["count"] == 0 and "email_domain" in str(p["skipped"])
    assert store.get_lead(q["id"])["mail_dns"] == "nxdomain"


def test_waiver_does_not_lift_a_dead_domain(dead):
    cfg, store, q, state = dead
    dnscheck.refresh_lead(store, cfg, q["id"])
    assert store.get_lead(q["id"])["manual_use"] == 1
    assert not comp.Gate(store, cfg).evaluate(store.get_lead(q["id"])).passed


def test_dns_columns_have_one_writer():
    import pathlib, re
    src = pathlib.Path(__file__).resolve().parents[1] / "src"
    assert {p.name for p in src.rglob("*.py") if re.search(r"\.set_dns\(", p.read_text(encoding="utf-8"))} == {"dnscheck.py"}


def test_no_ai_call_is_made_for_a_lead_with_no_usable_email(dead):
    """No email, a dead domain or a blocked lead: skipped before any model call, so no tokens are spent."""
    cfg, store, q, state = dead
    calls = []
    def counting(url, headers, payload):
        calls.append(1)
        return reply()
    dnscheck.refresh_lead(store, cfg, q["id"])                                      # dead domain
    with pytest.raises(ValueError):
        draftmod.write_with_ai(store, cfg, q["id"], force=True, transport=counting)
    store.db.execute("UPDATE leads SET status='approved' WHERE id=?", (q["id"],)); store.db.commit()
    cfg["ai"]["provider"] = "anthropic"
    assert draftmod.generate_all(store, cfg, use_ai=True)["ready"] == 0           # the --ai batch path skips it too
    store.db.execute("UPDATE leads SET email='', mail_dns='' WHERE id=?", (q["id"],)); store.db.commit()   # no email at all
    with pytest.raises(draftmod.NoEmail):
        draftmod.write_with_ai(store, cfg, q["id"], force=True, transport=counting)
    assert draftmod.generate_all(store, cfg, use_ai=True)["ready"] == 0
    from leadproof import panel
    assert panel._draft_view(store, q["id"], cfg) is None
    assert calls == []                                                               # not a single model call
