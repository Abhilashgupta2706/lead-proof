"""AI provider layer: request shapes per vendor, safety of the output, the Gemini free-tier guard, and no-AI mode."""
import json

import pytest

from leadproof import ai, draft
from leadproof.runner import run_find
from test_segments import seg  # noqa: F401  (fixture)


def sent(provider, reply_for, extra=None):
    """A fake transport that records the request and answers in that vendor's shape."""
    log = []

    def t(url, headers, payload):
        log.append((url, headers, payload))
        return reply_for
    return t, log


def conf(seg, provider, **kw):
    cfg = seg[0]
    cfg["ai"] = {"provider": provider, **kw}
    return cfg


def lead_ev(seg):
    cfg, st, f = seg
    run_find(cfg, st, f)
    lead = [l for l in st.all_leads() if l["segment"] == "startups"][0]
    return lead, st.evidence_for(lead["id"])[0]


def test_anthropic_request_and_parse(seg, monkeypatch):
    cfg = conf(seg, "anthropic"); monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    t, log = sent("a", {"content": [{"type": "text", "text": "Hello there."}]})
    assert ai.complete(cfg, "sys", "usr", t) == "Hello there."
    url, h, p = log[0]
    assert url == "https://api.anthropic.com/v1/messages" and h["x-api-key"] == "k" and p["model"] == "claude-haiku-5-5" and p["system"] == "sys"


def test_gemini_openai_ollama_shapes(seg, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g"); monkeypatch.setenv("OPENAI_API_KEY", "o")
    cfg = conf(seg, "gemini", gemini_paid_tier_confirmed=True)
    t, log = sent("g", {"candidates": [{"content": {"parts": [{"text": "G reply"}]}}]})
    assert ai.complete(cfg, "s", "u", t) == "G reply"
    assert log[0][0].endswith("/v1beta/models/gemini-3.6-flash:generateContent") and log[0][1]["x-goog-api-key"] == "g"
    assert "key=" not in log[0][0]                                    # key goes in a header, never in the URL
    cfg = conf(seg, "openai", model="m1")
    t, log = sent("o", {"choices": [{"message": {"content": "O reply"}}]})
    assert ai.complete(cfg, "s", "u", t) == "O reply" and log[0][1]["Authorization"] == "Bearer o"
    cfg = conf(seg, "ollama", model="llama-x")
    t, log = sent("l", {"message": {"content": "L reply"}})
    assert ai.complete(cfg, "s", "u", t) == "L reply" and log[0][0] == "http://localhost:11434/api/chat" and log[0][2]["stream"] is False


def test_gemini_refuses_until_paid_tier_confirmed(seg, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    cfg = conf(seg, "gemini")
    with pytest.raises(ai.AIConfigError, match="unpaid quota"):
        ai.complete(cfg, "s", "u", lambda *a: {})
    assert any("unpaid quota" in p for p in ai.check(cfg))


def test_none_missing_key_and_missing_model(seg, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ai.AIConfigError, match="off"):
        ai.complete(conf(seg, "none"), "s", "u", lambda *a: {})
    with pytest.raises(ai.AIConfigError, match="ANTHROPIC_API_KEY"):
        ai.complete(conf(seg, "anthropic"), "s", "u", lambda *a: {})
    assert any("ai.model" in p for p in ai.check(conf(seg, "openai")))


def test_reply_with_link_or_address_is_discarded():
    for bad in ("See https://x.test now", "mail me a@b.co", "", "x" * 700):
        with pytest.raises(ai.AIError):
            ai.clean(bad)


def test_prompt_has_quote_and_company_but_not_name_or_email(seg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    cfg = conf(seg, "anthropic")
    lead, ev = lead_ev(seg)
    t, log = sent("a", {"content": [{"type": "text", "text": "Nice fit for a fractional CTO."}]})
    ai.paragraph(cfg, lead, ev, "offer", "warm", "en", t)
    body = json.dumps(log[0][2])
    assert ev["quote"] in body and "@" not in body.replace("\\u0040", "") and "hello@start.example" not in body


def test_draft_generate_with_ai_uses_paragraph_and_still_passes_the_gate(seg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    cfg = conf(seg, "anthropic")
    cfg["draft"]["opt_out_line"] = "Reply stop and I will not write again."
    lead_ev(seg)
    st = seg[1]
    for l in st.all_leads():                                 # make the gate pass whatever the e-mail kind
        st.db.execute("UPDATE leads SET reviewed=1 WHERE id=?", (l["id"],))
    st.db.commit()
    t, log = sent("a", {"content": [{"type": "text", "text": "A fractional CTO could help with that planning."}]})
    s = draft.generate_all(st, cfg, 10, use_ai=True, transport=t)
    assert s["ai_used"] >= 1 and s["ai_failed"] == 0
    rows = st.db.execute("SELECT body,status FROM drafts").fetchall()
    assert any("A fractional CTO could help" in r["body"] for r in rows)
    assert all("Reply stop" in r["body"] and "http" in r["body"] for r in rows)   # opt-out and source URL still there


def test_ai_failure_falls_back_to_template_and_call_cap(seg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    cfg = conf(seg, "anthropic"); cfg["budget"]["max_ai_calls_per_run"] = 1
    lead_ev(seg); st = seg[1]
    for l in st.all_leads():
        st.db.execute("UPDATE leads SET reviewed=1 WHERE id=?", (l["id"],))
    st.db.commit()
    t, log = sent("a", {"content": [{"type": "text", "text": "https://bad.link"}]})
    s = draft.generate_all(st, cfg, 10, use_ai=True, transport=t)
    assert len(log) == 1 and s["ai_failed"] == 1 and (s["ready"] + s["blocked"]) >= 1


def test_no_ai_mode_never_calls_a_model(seg):
    cfg = conf(seg, "none"); lead_ev(seg); st = seg[1]
    def boom(*a):
        raise AssertionError("model called")
    s = draft.generate_all(st, cfg, 10, use_ai=False, transport=boom)
    assert s["ai_used"] == 0
    with pytest.raises(ai.AIConfigError):
        draft.generate_all(st, cfg, 10, use_ai=True, transport=boom)


def test_validate_rejects_unknown_provider(seg):
    from leadproof import config
    cfg = conf(seg, "skynet")
    assert any("ai.provider" in e for e in config.validate(cfg))
