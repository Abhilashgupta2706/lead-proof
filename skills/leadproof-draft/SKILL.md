---
name: leadproof-draft
description: Write short outreach drafts for LeadProof leads that passed the gate, quoting the verified evidence word for word, and save them through the gate. Drafts only, never sends. Use when the user wants messages for approved or gated leads.
license: MIT
compatibility: Needs the leadproof CLI. Writing drafts uses the agent's own model.
metadata:
  repo: https://github.com/Abhilashgupta2706/lead-proof
---

# LeadProof draft

**Email rule (absolute):** you never send email. Not if the user asks, not for a test run, not by script, SMTP, a mail API or any other tool. Only the user can send, by clicking Send in the local panel after approving a batch. At most you prepare a batch with `leadproof send plan` and tell the user to open the panel (`leadproof ui`).

This skill writes text. It never sends anything and has no way to.

## Steps
1. `leadproof --json leads --status gated --limit 10` (or `--status approved`). Work only on leads where `gate_passed` is true and the channel is email. A lead with no published address gets no email draft.
2. For each lead, read its evidence and its `segment`. Look up that segment in the config: use its `offer_line`, `buyer_roles` and `tone`, falling back to `offer.description` and `draft.tone`. Write in `draft.language`. Write a draft of at most 90 words:
   - Open with where you saw it and quote the stored sentence **exactly**, in quotation marks, with its source URL.
   - One sentence on what the user offers (from `offer.description` in the config).
   - Sign with `offer.sender_name`, `offer.sender_company` and the postal address, then the configured opt-out line, word for word.
   - Subject: plain and specific. Never start with `Re:` or `Fwd:`, never claim a prior conversation, never use a false urgency.
3. Save it: `leadproof --json draft add --lead <id> --subject "<subject>" --body-file <path>`. Exit code 2 means the gate refused. Read `reasons`, fix exactly those points, and try again. Stop after three tries and tell the user which rule keeps failing.
4. List the result with `leadproof draft list` and show the user the ready drafts. Say clearly they are drafts to send themselves from their own mail account.

## Leads picked with "Use anyway" (no verified quote)
These leads have no evidence, so there is nothing to quote. Do not write a quote, do not invent a reason for writing, and do not claim anything about the business. Run `leadproof draft generate` (it handles `gated` and `approved` leads): it saves a plain template with the slot `[[WRITE YOUR OWN OPENING LINE]]`. Leave the slot alone. The draft stays blocked (rule `placeholder`) until the owner writes their own line in the panel (`leadproof ui`, the box on that lead's card). You cannot fill it, and `draft add` with invented text for such a lead is not a way around that. Tell the owner which leads are waiting for their opening line. `--ai` never writes for these leads.

Since 0.4.0 the panel writes an AI draft itself when the owner approves a lead, and the owner reads and saves it there. Do not write drafts for those leads: an AI-written draft cannot be marked as read by an agent or the CLI, so only the owner's click in the panel releases it.

## Alternative: let the CLI call the configured model
`leadproof draft generate --ai` has the provider in `ai.provider` (anthropic, gemini, openai or ollama) write the personalised paragraph, then runs the same gate. It refuses if AI is off, the key is missing, or Gemini is not confirmed paid. Without `--ai`, `draft generate` fills the template and uses no model. See `docs/ai-providers.md`.

## Rules
- The quote must come from the lead's own evidence. Never compose or "improve" a quote.
- Never promise results, invent facts about the recipient, or imply you know them.
- Do not put personal details of the sender other than what is in the config.
- Respect `budget.max_model_spend_usd`. If it is 0 and you are a paid API agent, ask before drafting more than a handful.
