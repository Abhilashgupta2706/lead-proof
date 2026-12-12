"""Swappable AI provider. One small interface, plain HTTPS through urllib, no vendor SDKs.

AI is optional. Finding, evidence, the gate, export/import and the panel never call a model.
The only AI feature in the engine is `draft generate --ai`, which writes the one personalised
paragraph of a draft. It never creates evidence and never bypasses the gate.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from .config import load_env

PROVIDERS = ("none", "agent", "anthropic", "gemini", "openai", "ollama")
KEY_ENV = {"agent": "", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "ollama": ""}
# Defaults checked December 2026. Models are retired often: set ai.model yourself and re-check the vendor's list.
DEFAULT_MODEL = {"anthropic": "claude-haiku-5-5", "gemini": "gemini-3.6-flash", "openai": "", "ollama": ""}
BASE_URL = {"anthropic": "https://api.anthropic.com", "gemini": "https://generativelanguage.googleapis.com",
            "openai": "https://api.openai.com/v1", "ollama": "http://localhost:11434"}

GEMINI_FREE_WARNING = (
    "Gemini's unpaid quota (including Google AI Studio's free use): Google may use what you send, and the replies, to improve its products, "
    "and human reviewers may read it. Lead data is personal data. Enable billing on the Google Cloud project behind the key "
    "(then the paid-services data terms apply, per Google's Gemini API terms), or use Ollama or another provider. "
    "Then set ai.gemini_paid_tier_confirmed: true.")


class AIError(RuntimeError):
    pass


class AIConfigError(AIError):
    """Setup problem (off, no key, free-tier Gemini). Not retried and not skipped per lead."""


def settings(cfg) -> dict:
    a = dict(cfg.get("ai") or {})
    p = (a.get("provider") or "anthropic").lower()
    return {"provider": p, "model": a.get("model") or DEFAULT_MODEL.get(p, ""), "base_url": (a.get("base_url") or BASE_URL.get(p, "")).rstrip("/"),
            "max_output_tokens": int(a.get("max_output_tokens") or 400), "timeout": int(a.get("timeout_seconds") or 60),
            "gemini_paid": bool(a.get("gemini_paid_tier_confirmed"))}


def check(cfg) -> list[str]:
    """Problems that stop AI use. Used by validate() and doctor."""
    s = settings(cfg)
    out = []
    if s["provider"] not in PROVIDERS:
        return [f"ai.provider must be one of {PROVIDERS}, got {s['provider']!r}"]
    if s["provider"] in ("none", "agent"):
        return out
    if not s["model"]:
        out.append(f"ai.model is required for provider {s['provider']}")
    if s["provider"] == "gemini" and not s["gemini_paid"]:
        out.append(GEMINI_FREE_WARNING)
    return out


def api_key(cfg, provider: str) -> str:
    name = KEY_ENV.get(provider, "")
    if not name:
        return ""
    return os.environ.get(name) or load_env(cfg.root / ".env").get(name, "")


def preflight(cfg) -> None:
    """Fail before any work if AI cannot be used (off, free-tier Gemini, no key, no model)."""
    s = settings(cfg)
    if s["provider"] == "none":
        raise AIConfigError("ai.provider is 'none': AI features are off. Set ai.provider and the matching key in .env.")
    if s["provider"] == "agent":
        raise AIConfigError("ai.provider is 'agent': the CLI makes no model calls. Use the /leadproof-judge skill, or choose an API provider.")
    prob = check(cfg)
    if prob:
        raise AIConfigError(prob[0])
    if s["provider"] != "ollama" and not api_key(cfg, s["provider"]):
        raise AIConfigError(f"{KEY_ENV[s['provider']]} is missing. Put it in .env (never in the config or in chat).")


def _post(url, headers, payload, timeout, transport=None):
    data = json.dumps(payload).encode()
    if transport:
        return transport(url, headers, payload)
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        # Never echo the body of a request or a key; the status and the provider's short error are enough.
        try:
            msg = json.loads(e.read().decode()).get("error", {})
            msg = msg.get("message", "") if isinstance(msg, dict) else str(msg)
        except Exception:
            msg = ""
        raise AIError(f"{e.code} from {url.split('?')[0].split('/')[2]}: {msg[:200]}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AIError(f"could not reach the AI provider: {getattr(e, 'reason', e)}") from None


def complete(cfg, system: str, user: str, transport=None) -> str:
    """Send one prompt to the configured provider and return the reply text."""
    s = settings(cfg)
    prob = check(cfg)
    if prob:
        raise AIConfigError(prob[0])
    p = s["provider"]
    if p == "none":
        raise AIConfigError("ai.provider is 'none': AI features are off. Set ai.provider and the matching key in .env.")
    if p == "agent":
        raise AIConfigError("ai.provider is 'agent': the CLI makes no model calls. Your agent does the AI work (see `leadproof ai jobs`).")
    key = api_key(cfg, p)
    if p != "ollama" and not key:
        raise AIConfigError(f"{KEY_ENV[p]} is missing. Put it in .env (never in the config or in chat).")
    t, n = s["timeout"], s["max_output_tokens"]
    if p == "anthropic":
        r = _post(f"{s['base_url']}/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"},
                  {"model": s["model"], "max_tokens": n, "system": system, "messages": [{"role": "user", "content": user}]}, t, transport)
        return "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text").strip()
    if p == "gemini":
        r = _post(f"{s['base_url']}/v1beta/models/{s['model']}:generateContent", {"x-goog-api-key": key},
                  {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
                   "generationConfig": {"maxOutputTokens": n}}, t, transport)
        parts = (((r.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        return "".join(x.get("text", "") for x in parts).strip()
    if p == "openai":
        r = _post(f"{s['base_url']}/chat/completions", {"Authorization": f"Bearer {key}"},
                  {"model": s["model"], "max_tokens": n, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}, t, transport)
        return ((r.get("choices") or [{}])[0].get("message") or {}).get("content", "").strip()
    r = _post(f"{s['base_url']}/api/chat", {}, {"model": s["model"], "stream": False, "options": {"num_predict": n},
              "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}, t, transport)
    return (r.get("message") or {}).get("content", "").strip()


SYSTEM = ("You write ONE short paragraph (at most 60 words, plain text, no greeting, no sign-off, no links, no email addresses) for a cold business email. "
          "Use only the facts given. Mention the quoted evidence naturally without altering it, then say in one sentence how the sender's offer may help. "
          "No flattery, no invented facts, no claims about results. Write in the requested language and tone.")


def paragraph(cfg, lead, evidence, offer_line: str, tone: str, language: str, transport=None) -> str:
    """The model sees: company name, the public quote, the offer and tone. Not the person's name or email."""
    user = (f"Company: {lead['company'] or lead['domain']}\nPublic quote from their own page: \"{evidence['quote']}\"\n"
            f"Sender's offer: {offer_line}\nTone: {tone}\nLanguage: {language}")
    return clean(complete(cfg, SYSTEM, user, transport))


def clean(text: str) -> str:
    t = re.sub(r"\s+", " ", text or "").strip().strip('"')
    if not t or len(t) > 600 or re.search(r"https?://|www\.|@", t):
        raise AIError("model reply was empty, too long, or contained a link or address; discarded")
    return t
