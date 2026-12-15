# LeadProof

**Every lead comes with proof. A business without proof is only ever a suggestion.**

LeadProof finds potential customers from OpenStreetMap, an optional web-search API, and pages you choose, and ranks what it finds. A **lead** has a real sentence from a real page that explains why that person or company is worth contacting. A **prospect** is a business found on the map with no such sentence yet: it is listed, ranked lower and clearly labelled, and you can pick it yourself. Every lead goes through a compliance gate before anything is exported or drafted. It does not send email unless you turn that on yourself (off by default, see below). It runs on your own computer by default, stores data in one SQLite file, and has no server, no account and no telemetry.

It is a command line tool plus a set of [Agent Skills](https://agentskills.io) (setup, find, score, draft, export, judge) that work in Claude Code and other agents. Licence: MIT. Unofficial, and not affiliated with Anthropic, Google, Telegram or any lead-data vendor.

> **Read this first.** LeadProof handles other people's personal data. You are responsible for whether your use is lawful where you and your leads are. The rule packs are an engineering summary and **not legal advice**. See [RESPONSIBLE-USE.md](RESPONSIBLE-USE.md).

## What it does differently

| Question | LeadProof |
|---|---|
| Why is this lead on my list? | Each lead stores a quoted sentence, its source URL, the fetch time and a hash of the saved page. `leadproof verify` re-opens the saved page and checks the quote is still there. No quote means it is a prospect, never a lead, and the gate blocks it unless you click **Use anyway** on that one business. |
| Can I trust the contact address? | Only addresses published on the source page, or supplied by you, can pass. Guessed addresses never pass. Named personal addresses need your review. |
| What stops me emailing someone who opted out? | An append-only opt-out ledger, stored as hashes, applied last on every import and every run. An old backup cannot bring someone back. |
| Does it send for me? | Not unless you turn it on. By default it only writes drafts that quote the evidence and carry your opt-out line and postal address. Optional sending uses your own SMTP (`sending.enabled`, app password in `.env`) in one of two modes. **`sending.mode: manual` (default):** you click Send in the local panel after approving an exact batch. **`sending.mode: auto` (opt-in):** you set it in your own config AND arm it in the panel for 1 to 14 days; a scheduler running `leadproof send auto` then sends only to leads you approved. No skill or assistant can arm it or send. Both modes: daily cap with warm-up, optional send window, random spacing, kill switch, and a gate and opt-out re-check before every message. See [Sending](docs/sending.md) and its risks. |
| Where does it look? | `osm`: free, no key, businesses from OpenStreetMap by place and tag, then each business's own website. `search`: optional open-web search through Brave or SerpApi, used only if you put a key in `.env`, skipped otherwise. `web`: pages or sitemaps you chose. `csv`: your own list. A search result is only a URL: the page is fetched and must contain a quote. See [Sources](docs/sources.md). |
| How does it spot a need from a website? | Built-in cues (`signals_builtin`, for example "call to book" or a copyright year before 2019) plus your own signal phrases. Each is a quoted sentence from the page, re-checked. If the page names an owner or manager ("Priya Nair, Founder") the lead gets that name and role with its own verified quote. See [Config reference](docs/config-reference.md). |
| Are addresses checked? | Free checks after each run: syntax, disposable domains, free providers, role addresses, and optional MX lookup (`email_check.mx`, domain only, through Cloudflare DNS over HTTPS). Invalid addresses are dropped from the lead; nothing guesses or probes a mailbox. |
| Where does my data live? | On your machine, in `leadproof-data/`. Optional mirror to your own Google Sheet, with your own OAuth client. Nothing is hosted by the project. |
| Can I aim it at several audiences? | Yes. Describe who you sell to (industries, size, region, buyer role, tone, language) and add `segments`, each with its own sources, signals, offer line and score bonus. A global exclusion list keeps anyone out of every segment. The report shows yield per segment. Nothing about a niche is built into the code; `examples/` holds templates for clinics, agencies, SaaS and a three-segment setup. |
| Can an AI do the finding, like other tools? | Yes, by choice. `engine.mode: ai_assisted` has a model judge each lead and summarise its pain, goal and objection. `ai_full` also reads your site to propose targeting and reads every page. Every AI claim must quote the page and code verifies the quote, so the model can lose leads but cannot invent them. `rules` stays the free, predictable default. With `ai.provider: agent` your own agent session does the AI, no key. See [Engine modes](docs/engine-modes.md). |
| What does it cost? | Nothing, unless you opt in to AI or a search key. OpenStreetMap is free. Brave gives about 1,000 queries a month free (card asked), SerpApi 250; check their pages. Finding, the gate and export never call a model. `draft generate --ai` can use your own key for Anthropic, Gemini, OpenAI or a local Ollama model ([AI providers](docs/ai-providers.md)), billed per token by that vendor. Fetching is free. |

## Install

```bash
pip install git+https://github.com/Abhilashgupta2706/lead-proof
mkdir my-leads && cd my-leads
leadproof init
leadproof doctor
leadproof run --dry-run     # shows what it would fetch, fetches nothing
leadproof run
leadproof ui                # local panel with dark and light themes
```

Needs Python 3.10 or newer. Not on PyPI yet. The full walkthrough is under **Step by step** below.

## Step by step

Everything you need to run it is below. Deeper detail is linked from each step.

### 1. Install and check the version

```bash
pip install git+https://github.com/Abhilashgupta2706/lead-proof     # Python 3.10+
leadproof version            # prints the version, the commit and how it was installed
```

`pip show leadproof` only shows the version number. `leadproof version` (and the panel footer) also show the commit, so you can tell whether your environment has the latest engine. To update, run the same `pip install` again with `--force-reinstall --no-deps`.

### 2. Make a working folder and a config

```bash
mkdir my-leads && cd my-leads
leadproof init              # writes leadproof.config.yaml, .env and .gitignore lines
leadproof doctor            # lists what is missing
```

Edit `leadproof.config.yaml`: your `offer` (name, company, a **real postal address**), `compliance.packs` for the countries you contact, `sources`, `signals` (phrases that mean "this business has my problem") and `icp.exclude_keywords` (anyone you must never contact). You can split it into `segments`, each with its own sources, signals and offer line. Full list: [config reference](docs/config-reference.md). In Claude Code, `/leadproof-setup` asks the questions and writes the same files.

### 3. Find businesses

```bash
leadproof run --dry-run                 # shows what would be fetched, fetches nothing
leadproof run                           # runs every source
leadproof run --segment clinics         # only one segment; a segment run touches only that segment's queued work
leadproof run --refetch                 # put finished and failed fetches back in the queue and fetch them again
leadproof report                        # funnel: found, evidenced, prospects, contactable, passed the gate
```

The run result lists `failures` (which fetch failed and why, first 15). The free map servers sometimes answer with errors; run again with `--refetch`. `--refetch` only touches the segment you name if you pass `--segment`.

### 4. Read the results: leads and prospects

| | What it is | Gate | Score |
|---|---|---|---|
| **Lead** | A business with at least one verified quote from a real page | Normal gate | Up to 100 from signals, contact and fit |
| **Prospect** | A listing with no verified quote (a map record, often with no website) | Blocked by the "evidence" rule | Capped at 40 from facts such as a published email or a phone number. **Not evidence of need.** |

Open the panel with `leadproof ui`. The Leads tab shows a count for each filter (Evidenced, Prospects, My picks, Gate pass, Blocked, Approved) and a "Why this score" list on every card. The footer shows the engine version and commit. **About tab:** author, links and credits, set in the `about:` config block. **Approved tab:** approved leads move there; read and save each draft, then go to the Send tab. **Bulk select:** tick the box on a card and only cards of the same kind stay tickable (all "Use anyway" or all "Approve"); "Tick all Use anyway (N)" and "Tick all Approve (N)" tick every card of that kind that is shown. One button then runs the action for the ticked cards after a second click that shows the count (25 at a time for Use anyway, 10 for Approve because each Approve asks the AI for a draft; run it again for the rest). It calls the same single-lead routes one by one, so the legal gate, opt-outs, dead mail domains and the per-card warnings apply to each lead; failures are listed. Bulk Approve never sends: read each draft, then use the Send tab, where "Tick all ready" fills a batch you still have to approve, confirm by typing `SEND n`, and click yourself.

**Use anyway.** On a prospect card, **Use anyway** (confirm on the second click) marks that one business as your choice. It skips only the verified-quote rule. Everything else still applies: the opt-out ledger, your stop list, source terms, the guessed-address block, and your opt-out line, postal address and sender name in any message. Its draft makes no claim about the business; it says where you found it. **Undo** takes it back. It is only available in the local panel, only by your click, and it is tied to the email address it had when you clicked. Prospects with a phone number and no email have no email route; use the phone and keep your own notes.

### 5. Optional AI judging with no API key

AI judging finds real evidence on pages. With Claude Code on a Claude plan you need no key:

1. In `leadproof.config.yaml` set `engine.mode: ai_assisted` and `ai.provider: agent`.
2. `leadproof run` fetches pages and queues jobs, with no model call.
3. In Claude Code run `/leadproof-judge`. It answers each job with a fit score and exact quotes and submits them. The code verifies every quote against the saved page, so the model can lose leads but cannot invent them. See [engine modes](docs/engine-modes.md) and [AI providers](docs/ai-providers.md) for keys (Anthropic, Gemini, OpenAI, Ollama).

### 6. Optional search keys

`search` is skipped unless a key is in `.env`: `BRAVE_SEARCH_API_KEY` (Brave) or SerpApi's key (see [sources](docs/sources.md)). It finds pages where a business states a need, which is the main way to get real evidence. Check the vendor's current free limits.

### 7. Review, draft and export

```bash
leadproof approve <lead-id>      # you reviewed it (named personal addresses need this)
leadproof draft generate         # drafts for leads that pass the gate (a Use anyway pick included)
leadproof export --format xlsx   # leads, evidence and the opt-out ledger
leadproof optout add someone@example.com
```

### 8. Optional sending, by your click only

Sending is off until you set it up, and only a person clicking in the panel sends. No command, script or assistant can.

1. Use a separate sending mailbox. In `leadproof.config.yaml` set `sending.enabled: true`, `sending.preset` (`gmail`, `outlook` or `custom`), `sending.daily_cap` (and, if you want one, `sending.window`).
2. Put `SMTP_USER` and `SMTP_PASSWORD` (an app password) in `.env`; copy `.env.example` to start. Add `SMTP_FROM` if the From address differs, and `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` only for `preset: custom`. Never in the config or git.
3. `leadproof send test` checks the login and sends nothing.
4. `leadproof draft generate`, then `leadproof send plan` prepares a batch. `leadproof ui`, Send tab: read every message, **Approve this exact batch**, type `SEND <count>`, click **Send now**.
5. Record bounces and "stop" replies with `leadproof send bounce --email them@example.com`. `leadproof send stop` is the kill switch.

Details and risks: [Sending](docs/sending.md). `sending.mode: auto` exists as an opt-in; read that page first.

### 9. Keep it tidy

`leadproof purge` deletes leads older than `compliance.retention_days`. `leadproof erase <lead-id>` erases one person and keeps an opt-out hash. `leadproof status` shows the last successful run. `leadproof verify` re-checks every saved quote. `leadproof reset` clears test data before real use: it writes a dated backup zip first (default `~/leadproof-backups`, or `--backup-dir`), keeps the opt-out ledger, config and `.env`. Three levels: `leadproof reset` clears only leads you have not approved; `--soft` also clears approved-but-unsent leads; `--hard` clears everything including the sent-message log (needs a terminal, you type `HARD RESET`). Rejected, opted-out, exported and contacted leads are kept except by `--hard`, and the backup is verified before anything is deleted. It asks you to type `RESET` (or pass `--yes`).

### Install the skills

| Agent | Command | Tested |
|---|---|---|
| Claude Code | `/plugin marketplace add Abhilashgupta2706/lead-proof` then `/plugin install leadproof@leadproof` | not yet tested end to end |
| Most agents | `npx skills add Abhilashgupta2706/lead-proof` | not tested |
| GitHub Copilot | copy `skills/*` to `.github/skills/` or `~/.copilot/skills/` | not tested |
| Codex, Antigravity | copy `skills/*` to `.agents/skills/` | not tested |
| claude.ai | zip one skill folder and upload it | not tested |

The skills call the `leadproof` CLI, so install the package first. In Claude Code, run `/leadproof-setup` and answer the questions.

## Modes

| Mode | Where it runs | Cost | Status |
|---|---|---|---|
| **1. On my computer** (default) | Your machine. SQLite. No login. | Free | Built and tested |
| **2. + Google backup** | Same, plus a copy in your own Google Sheet | Free | Built, tested against a fake Sheets API, not against live Google |
| **3A. Google-only** | A Sheet plus an Apps Script in your own Google account, with a private web page for your phone | Free on a Gmail account | Built, logic tested in Node, not run inside live Apps Script |
| **3B. Your own GitHub or Netlify copy** | GitHub Actions runner, static panel on your Pages or Netlify, data in your Sheet | Free within vendor limits | Built, data layer tested against a fake, workflows not run live |

Details: [docs/modes/overview.md](docs/modes/overview.md). Nothing is hosted under anyone's name.

## What was tested, and what was not

- 227 automated tests pass: evidence verification, the gate and rule packs, robots.txt handling, opt-out ledger, export and import (xlsx and CSV, formula payloads, newer-wins, schema versions), the Telegram message filter, the Google client against a fake API, the panel's security checks, and parity between the Python gate and the JavaScript gate used in modes 3A and 3B.
- **Not tested live:** real Google OAuth and Sheets, a real Telegram bot, Apps Script inside Google, GitHub Actions and Pages runs, Netlify, and the plugin install paths. These need your accounts. Each mode's guide lists the checks to run the first time.
- **Yield is small and was measured once.** In one live run on Pune, India (14 Dec 2026), free map data gave 32 dental-clinic prospects (1 with a published email, 6 with a phone) and 24 prospects for accountants, lawyers and estate agents (3 with an email, 10 with a phone), and **no** verified-quote leads. Map data finds businesses, not need; email addresses are rare in it; the public map server often returns errors. Evidence needs the website's own text, a search key or AI judging. One city, two niches, one machine: treat it as an example, not a benchmark. Run `leadproof report` on your own data and post the numbers in an issue (there is a template).

## Compared with other tools (read from each project's README on 12 Dec 2026)

| | LeadProof | Sellbird | datix-lead-hunter | Lead Finder skill |
|---|---|---|---|---|
| Licence | MIT | AGPL-3.0 with a CLA | MIT | a single document, no repo |
| Sends email | Optional, off by default: manual click, or opt-in auto armed by you | Yes, with limits | No | via Instantly |
| Quote-verified evidence per lead | Yes, re-checkable | No | No | Yes, in drafts |
| Compliance gate runs locally | Yes, on by default | Partly (opt-out, address, do-not-contact) | No | Checks before a batch |
| Maturity | New, 0.2.x | Large, about 10.8k stars | New, 0 stars | Unversioned |

LeadProof is smaller on purpose. If you want a full find-write-send-reply loop, look at Sellbird. If you want a crawler engine for local businesses, look at datix. These notes may be out of date; check the projects.

## Documentation

- [Getting started](docs/getting-started.md)
- [How it works](docs/how-it-works.md)
- [Config reference](docs/config-reference.md)
- [Setup checklist: what you must do and what is optional](docs/setup-checklist.md)
- [Sending (optional) and its risks](docs/sending.md)
- [Inbox check (optional, read-only): bounces, stop replies, what needs you](docs/inbox.md)
- [Engine modes: rules, AI-assisted, AI-full](docs/engine-modes.md)
- [AI providers: which option needs a key (none, agent, Ollama, API key)](docs/ai-providers.md)
- [Sources](docs/sources.md)
- [Compliance and legal notes](docs/compliance.md)
- [Export and import](docs/export-import.md)
- [Modes](docs/modes/overview.md): [local](docs/modes/local.md), [Google backup](docs/modes/google-backup.md), [Google-only (Apps Script)](docs/modes/google-apps-script.md), [GitHub or Netlify](docs/modes/github-pages-actions.md)
- [Telegram bot](docs/telegram.md)
- [Panel](docs/panel.md)
- [Skills](docs/skills.md)
- [Security](docs/security.md), [Privacy](PRIVACY.md), [Responsible use](RESPONSIBLE-USE.md)
- [Troubleshooting](docs/troubleshooting.md)
- [Contributing](CONTRIBUTING.md), [Changelog](CHANGELOG.md)

## Licence

MIT. See [LICENSE](LICENSE). Third-party services you connect (Google, Telegram, GitHub, Netlify, Anthropic) have their own terms.
