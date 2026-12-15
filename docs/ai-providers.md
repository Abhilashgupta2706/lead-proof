# AI providers (optional and swappable)

LeadProof works with no AI at all. Choose one provider, or none, in `leadproof.config.yaml`:

```yaml
ai:
  provider: anthropic      # none | agent | anthropic | gemini | openai | ollama
  model: ""                # blank = default for anthropic and gemini. REQUIRED for openai and ollama.
  base_url: ""             # blank = the vendor's address
  gemini_paid_tier_confirmed: false
budget:
  max_ai_calls_per_run: 50
```

Keys live in `.env` only: `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`. Ollama needs none.

`agent` means no key at all: your own agent session does the work (see [Engine modes](engine-modes.md)). `engine.mode` decides how much AI is used.

## Which option do I need? (and does it need a key)

| Option | Setting | Key or cost | Use it when |
|---|---|---|---|
| **No AI** | `engine.mode: rules`, `ai.provider: none` | none, free | You want the predictable default. Finding, signals, site cues, the gate, export and template drafts all work. |
| **Your own agent** (Claude Code on a Claude plan, Codex, Gemini CLI...) | `ai.provider: agent` | **no API key**; uses the agent's own plan or login. Not unattended. | You already pay for an agent. LeadProof writes jobs, your agent session answers them (`/leadproof-judge`, `leadproof ai jobs / submit`). Quotes are still code-verified. |
| **Ollama** (local model) | `ai.provider: ollama`, `ai.model: <name>` | **no key**, no cost, nothing leaves your machine. Needs hardware and a pulled model. | Privacy, or you want AI without a bill. Quality depends on the model. |
| **API key** (Anthropic, OpenAI, Gemini) | `ai.provider: anthropic` etc. and the key in `.env` | **key required**, billed per token by the vendor. A chat subscription (Claude Pro, ChatGPT Plus, Gemini Pro) is **not** an API key. | You want it unattended (cron, Actions) or the best quality. Set `budget.max_ai_calls_per_run`. |

`engine.mode` says how much AI is used: `rules` (none), `ai_assisted` (a model judges each lead after rules find it), `ai_full` (a model also reads pages and plans targeting). Any AI mode needs one of the providers above; with `ai.provider: none` config validation refuses it. See [Engine modes](engine-modes.md).

## What needs AI and what does not

| Command | AI? |
|---|---|
| `run` in `engine.mode: rules`, `leads`, `report`, `status`, `verify`, `doctor` | never |
| `run` in `ai_assisted` or `ai_full`, `ai run`, `ai plan`, `draft reply` | **yes**, capped by `max_ai_calls_per_run` |
| `export`, `import`, `backup`, `optout`, `erase`, `purge`, `ui`, `telegram` | never |
| `draft generate` | no. It fills your template. |
| `draft generate --ai` | **yes**: the model writes one short personalised paragraph per lead (at most 60 words), capped by `budget.max_ai_calls_per_run` |
| `draft add` | no (you or an agent supply the text) |
| Agent skills (`/leadproof-*`) | they run inside whichever agent you use (Claude Code, Gemini CLI, Copilot, Codex...). That agent's own model does the work, not this setting. |

**Evidence is never taken on a model's word.** A quote must be found word for word on the fetched page, and `verify` re-checks it. A model cannot invent or alter evidence. Its paragraph is also checked: it is discarded if it contains a link or an address or is too long, and the finished draft still goes through the gate (quote, source URL, opt-out line, postal address, sender identity). If the model fails, the lead gets the template draft instead.

**What the model sees:** the company name, the public quote, your offer line, tone and language. Not the person's name or email address. It is still business data sent to a third party, so choose a provider you are willing to send that to.

## Choosing

- **Anthropic / OpenAI:** paid API keys, billed per token. A chat subscription (Claude Pro, ChatGPT Plus) is not an API key.
- **Gemini:** an API key from Google AI Studio. **A Gemini Pro / Google AI Pro consumer subscription is, as far as I could verify, separate from API access.** I could not confirm what, if anything, the subscription gives for API use, so check Google's pricing page before assuming it is covered.
- **Ollama:** a model running on your own machine or server. Nothing leaves it. Quality depends on the model you pick. Best for privacy.

### Gemini free tier warning

Google's Gemini API terms (read December 2026) say that for **unpaid services**, which include Google AI Studio and the unpaid quota of the Gemini API, Google uses what you submit and the responses to improve its products and machine-learning technologies, and **human reviewers may read, annotate and process** the input and output. They also say that once you activate a Cloud Billing account on the project, use of the Gemini API is treated as a Paid Service for data use, even for free quota. Terms change: read https://ai.google.dev/gemini-api/terms yourself.

Lead data is personal data, so LeadProof **refuses to use Gemini** until you set `ai.gemini_paid_tier_confirmed: true`, which you should only do after enabling billing on the key's project. The alternative is Ollama or another provider.

### Models change

Default models were checked in December 2026 (`claude-haiku-5-5`, `gemini-3.6-flash`). Vendors retire models (Google redirected `gemini-2.5-flash` and `gemini-2.5-pro` on 1 December 2026). If a call fails with "not found", set `ai.model` to a current one from the vendor's list.

## Other modes

- **Apps Script (3A):** no model calls; AI modes do not run there. **GitHub Actions (3B):** AI modes work if you add your provider key as a repository secret (the example workflow passes `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`); `agent` cannot run unattended.
- **Telegram** never carries AI text; it carries counts and ids only.

## Check it

`leadproof doctor` shows the provider, whether the key is set and any Gemini warning. A key you put in `.env` is never printed. Error messages from providers are trimmed to a short line.

## Draft on approve (0.4.0)
The panel's Approve step calls the provider for a subject and one paragraph (25 s timeout, one call). Use a provider whose paid terms do not train on your data: Anthropic, OpenAI or Gemini with billing on the key's project (`ai.gemini_paid_tier_confirmed: true` is your own statement of that). The prompt holds business data only, never a person's name, email or phone. `ai.draft_on_approve: false` turns it off.

`ai.draft_provider: anthropic` (and optionally `ai.draft_model`) uses that provider only for the draft written on Approve, so `ai.provider: agent` keeps judging free. Gemini needs `ai.gemini_paid_tier_confirmed: true` (billing on the key's project); the engine refuses to send lead data to an unpaid Gemini key.

## Drafts written from the lead's own site (0.7.0)

When the find run read a business's own page and kept it as a prospect, Approve sends the model a cut of that saved page (3000 characters, with email addresses, phone numbers and links removed), treated as data. The model must return one sentence about one thing the page states, and the exact words it relied on. The engine checks those words are really on the page (case and punctuation ignored, at least 4 words) and rejects a paragraph that praises the business or names a problem (slow, broken, outdated, missing). A problem word is allowed only inside your own offer wording (the word and its neighbours appear together in your offer line), so "I fix slow clinic websites" passes and "your website is slow" does not. On any rejection one plain draft is made that says nothing about the site, and the card says so in a plain note (the exact reason is in the activity log). The draft card shows "Based on this line from their site". This proves the words are on the page, not that the sentence is fair to them: read every draft before you save it.
