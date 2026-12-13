---
name: leadproof-setup
description: Interview the user and write leadproof.config.yaml and .env for the LeadProof lead finder. Use when setting up LeadProof, changing its config, or choosing a mode (local, Google backup, Google-only, GitHub). Not for finding leads.
license: MIT
compatibility: Needs Python 3.10+ and the leadproof CLI (pip install). Works in any agent that reads Agent Skills.
metadata:
  repo: https://github.com/Abhilashgupta2706/lead-proof
---

# LeadProof setup

**Email rule (absolute):** you never send email. Not if the user asks, not for a test run, not by script, SMTP, a mail API or any other tool. Only the user can send, by clicking Send in the local panel after approving a batch. At most you prepare a batch with `leadproof send plan` and tell the user to open the panel (`leadproof ui`).

You are setting up a tool that collects other people's contact details. Be careful and plain. Ask one short group of questions at a time, and write the config only after the answers are in.

## Before you start
1. Run `leadproof --version`. If it is missing, tell the user to run `pip install git+https://github.com/Abhilashgupta2706/lead-proof` and stop until it works.
2. Run `leadproof init --dir <folder>` in the folder the user chooses (an empty working folder, not a code repo they share). This writes a starter `leadproof.config.yaml`, a `.env` with mode 600, and `.gitignore` entries.
3. Never ask the user to paste an API key or token into the chat. Tell them to edit `.env` themselves.

## Interview (in this order)
1. **What do you sell, in one sentence?** Goes to `offer.description`. Also `offer.name`.
2. **Who sends the messages?** `offer.sender_name`, `offer.sender_company`, `offer.reply_to`.
3. **Postal address.** Required by the CAN-SPAM and CASL packs and by the default `strict` pack. Ask for a real address that can receive mail. Do not invent one. If they refuse, say drafts will be blocked by the gate until they add it.
4. **Who buys?** Ask for each audience. If there is more than one, create a `segments` entry for each (see `docs/config-reference.md`). For every audience capture: industries (`icp.industries`), company size (`icp.company_sizes`), regions and countries (`icp.regions`, `icp.countries`), the buyer's role (`buyer_roles`), `keywords` a page must mention, an `offer_line` if the pitch differs, and a `score_bonus` for the one that matters most. Say that size and role are not filters, because pages rarely state them reliably; keywords are the filter.
5. **Who must never be contacted?** (global, applies to every audience) `icp.exclude_keywords`. Explain: any lead whose page mentions one of these is dropped and logged. Typical reasons are an employer's industry, a conflict of interest, or an agreement not to solicit. Do not suggest values for the user; ask.
6. **What counts as a reason to get in touch?** Build `signals`: each has a name, keywords that appear in a real sentence on a page, and a weight 1 to 100. Push for phrases a person would actually write ("looking for a web developer"), not generic words. Weak keywords produce weak evidence.
7. **Where should it look?** Add `sources`. Offer `osm` (free, no key: businesses from OpenStreetMap by place and tag, then each business's own website is read) and `search` (open-web search through a paid API, Brave or SerpApi; optional: skipped when no key is in `.env`). Also: `web` (hand-picked URLs or a sitemap) and `csv` (a list they already have, with a `url` column so evidence can be fetched). Say plainly that nothing is scraped from logged-in sites and LinkedIn is not supported.
8. **Which countries do the leads live in?** Choose `compliance.packs`: `strict` always; add `gdpr`, `can-spam`, `casl`, `dpdp` as needed. The tool also adds the pack for a lead's country automatically. Say these packs are summaries and not legal advice. For `dpdp` say it is unverified.
9. **Mode.** Ask: on my computer (default), plus Google backup, Google-only with no computer, or my own GitHub or Netlify copy. Point to `docs/modes/overview.md`. Do not enable Google or Telegram unless they want it; if they do, tell them which `.env` keys to fill and link `docs/modes/google-backup.md` or `docs/telegram.md`.
10. **Tone and language.** `draft.tone` (for example "plain and direct", "formal") and `draft.language`. Check the opt-out line is written in that language.
11. **Budget and limits.** `budget.max_pages_per_run`, `max_new_leads_per_run`. Finding and the gate never call a model.
12. **Engine mode (the biggest choice).** Explain in one breath each, then ask which: `rules` (keyword rules find and judge; free; no model; most predictable), `ai_assisted` (rules find, then an AI judges fit and writes a short pain, goal and objection profile; every claim must quote the page and code checks it), `ai_full` (AI also reads the user's website to propose targeting, plans queries from allowed sources, reads each page and scores it; costs the most). Set `engine.mode`. Say plainly: `ai_*` modes need an AI provider (next question), the quote check and the compliance gate stay on, and nothing is ever sent automatically. For `ai_full`, tell them to run `leadproof ai plan --site <their website>`, read the proposal, then `leadproof ai plan --accept` and set `engine.use_plan: true`; set `engine.allowed_hosts` for any web source they allow. Show the cost line from `leadproof --json run --dry-run` (`ai_estimate`) before the first AI run.
13. **AI provider (optional unless mode is ai_*).** Add the choice `agent`: no key, the user's own agent session (this one) does the AI work with `/leadproof-judge`. Ask: "Which model: agent (no key, your own plan), anthropic, gemini, openai, ollama (local, free, private) or none?" Set `ai.provider`. For openai and ollama also ask for `ai.model`. Tell them the key goes in `.env`, never in chat. A chat or app subscription (Claude Pro, ChatGPT Plus, Gemini Pro) is not an API key, and I cannot confirm what a Gemini Pro plan gives for API use, so they must check Google. **If they pick gemini, read them the free-tier warning in `docs/ai-providers.md`: unpaid-quota data may be used by Google and read by reviewers, and lead data is personal data. Do not set `gemini_paid_tier_confirmed: true` unless they say billing is enabled.** Ask for a monthly spending cap and set `budget.max_ai_calls_per_run`.

## Finish
- Write the file. Keep comments from the starter file.
- Run `leadproof doctor`. Fix every FAIL it prints, then run `leadproof run --dry-run` and show the user what would be fetched.
- Tell the user the next step: `/leadproof-find`.

## Rules
- Never put real people's data in the config.
- If the folder is a git repo, confirm `.env` and `leadproof-data/` are ignored before finishing.
- Do not weaken the compliance gate. There is no setting that turns it off. If asked, explain why and offer to adjust the packs honestly.
