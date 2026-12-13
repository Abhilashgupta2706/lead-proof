# LeadProof

**Every lead comes with proof, and the tool says no when it should.**

LeadProof finds potential customers from OpenStreetMap, an optional web-search API, and pages you choose, and keeps a lead only if it can show a real sentence from a real page that explains why that person or company is worth contacting. It then runs every lead through a compliance gate before anything is exported or drafted. It does not send email unless you turn that on yourself (off by default, see below). It runs on your own computer by default, stores data in one SQLite file, and has no server, no account and no telemetry.

It is a command line tool plus a set of [Agent Skills](https://agentskills.io) (setup, find, score, draft, export, judge) that work in Claude Code and other agents. Licence: MIT. Unofficial, and not affiliated with Anthropic, Google, Telegram or any lead-data vendor.

> **Read this first.** LeadProof handles other people's personal data. You are responsible for whether your use is lawful where you and your leads are. The rule packs are an engineering summary and **not legal advice**. See [RESPONSIBLE-USE.md](RESPONSIBLE-USE.md).

## What it does differently

| Question | LeadProof |
|---|---|
| Why is this lead on my list? | Each lead stores a quoted sentence, its source URL, the fetch time and a hash of the saved page. `leadproof verify` re-opens the saved page and checks the quote is still there. No quote, no lead. |
| Can I trust the contact address? | Only addresses published on the source page, or supplied by you, can pass. Guessed addresses never pass. Named personal addresses need your review. |
| What stops me emailing someone who opted out? | An append-only opt-out ledger, stored as hashes, applied last on every import and every run. An old backup cannot bring someone back. |
| Does it send for me? | Not unless you turn it on. By default it only writes drafts that quote the evidence and carry your opt-out line and postal address. Optional sending uses your own SMTP (`sending.enabled`, app password in `.env`) in one of two modes. **`sending.mode: manual` (default):** you click Send in the local panel after approving an exact batch. **`sending.mode: auto` (opt-in):** you set it in your own config AND arm it in the panel for 1 to 14 days; a scheduler running `leadproof send auto` then sends only to leads you approved. No skill or assistant can arm it or send. Both modes: daily cap with warm-up, send window, random spacing, kill switch, and a gate and opt-out re-check before every message. See [Sending](docs/sending.md) and its risks. |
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

Needs Python 3.10 or newer. Not on PyPI yet.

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

- 193 automated tests pass: evidence verification, the gate and rule packs, robots.txt handling, opt-out ledger, export and import (xlsx and CSV, formula payloads, newer-wins, schema versions), the Telegram message filter, the Google client against a fake API, the panel's security checks, and parity between the Python gate and the JavaScript gate used in modes 3A and 3B.
- **Not tested live:** real Google OAuth and Sheets, a real Telegram bot, Apps Script inside Google, GitHub Actions and Pages runs, Netlify, and the plugin install paths. These need your accounts. Each mode's guide lists the checks to run the first time.
- **Yield is unmeasured.** Nobody has yet reported what share of pages in a given niche produce a usable, evidenced lead. Run `leadproof report` on your own data and post the numbers in an issue (there is a template). Treat any figure you read elsewhere, including from other tools, as unproven.

## Compared with other tools (read from each project's README on 12 Dec 2026)

| | LeadProof | Sellbird | datix-lead-hunter | Lead Finder skill |
|---|---|---|---|---|
| Licence | MIT | AGPL-3.0 with a CLA | MIT | a single document, no repo |
| Sends email | Optional, off by default: manual click, or opt-in auto armed by you | Yes, with limits | No | via Instantly |
| Quote-verified evidence per lead | Yes, re-checkable | No | No | Yes, in drafts |
| Compliance gate runs locally | Yes, on by default | Partly (opt-out, address, do-not-contact) | No | Checks before a batch |
| Maturity | New, 0.1.0 | Large, about 10.8k stars | New, 0 stars | Unversioned |

LeadProof is smaller on purpose. If you want a full find-write-send-reply loop, look at Sellbird. If you want a crawler engine for local businesses, look at datix. These notes may be out of date; check the projects.

## Documentation

- [Getting started](docs/getting-started.md)
- [How it works](docs/how-it-works.md)
- [Config reference](docs/config-reference.md)
- [Sending (optional) and its risks](docs/sending.md)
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
