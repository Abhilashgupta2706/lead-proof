# Config reference

File: `leadproof.config.yaml`. Secrets never go in it; they go in `.env`. Unknown keys are ignored. Run `leadproof doctor` to validate.

| Key | Default | Meaning |
|---|---|---|
| `version` | `1` | Config schema version. Must be 1. |
| `data_dir` | `leadproof-data` | Where the SQLite file, `snapshots/` and `exports/` live. Relative to the config file. Keep it out of git. |

## about
Optional. `show` (default true), `author`, `bio`, `links` (list of `{label, url}`, https only), `used` (projects LeadProof uses: list of `{name, url, text, how, install: [commands]}`) and `projects` (other projects: list of `{name, url, text}`). Older `skill` and `credits` keys are ignored. Shown on the About tab. Public information only.

## `offer`
| Key | Meaning |
|---|---|
| `name`, `description` | What you sell. `description` is used as the offer line in template drafts. |
| `sender_name`, `sender_company` | Named in every draft. The gate blocks a draft that does not contain `sender_name`. |
| `postal_address` | Required in drafts by the `strict`, `can-spam` and `casl` packs. |
| `reply_to` | Informational. |

## `icp`
| Key | Meaning |
|---|---|
| `keywords` | A page must contain one to be kept. Empty means no filter. |
| `exclude_keywords` | A page containing any is dropped and logged. Use it for anything you must never contact. Matches the start of a word, so `rfid` also catches `rfids`, and it errs toward excluding. Applies to every segment. |
| `countries` | Informational for now. Lead country comes from the source or `compliance.default_country`. |
| `industries`, `company_sizes`, `buyer_roles`, `regions` | Who you are aiming at, in your words. Not filters by themselves (a page does not reliably say its size). They are written into the setup record, shown to agents that draft messages, and `buyer_roles` and `regions` can be overridden per segment. Use `keywords` to filter. |

## `signals`
List of `{name, keywords: [..], weight}`. `weight` 1 to 100. A keyword matches whole words, case-insensitive, with flexible spaces. The matching sentence is the quote (at most 400 characters, at most 2 per signal per page).

### Built-in site cues: `signals_builtin`
`signals_builtin: [phone-only-booking, outdated-site, manual-forms, hiring-tech]` (global or per segment) adds ready-made signals that a business's own site can show as quotable sentences, for example "call to book" or "coming soon". `outdated-site` also switches on `stale-copyright` (a footer year before 2019), which is only a booster: it adds a few points to a lead that already has a real cue, it can never create a lead alone (counted as `dropped_weak_evidence`), and drafts never quote it. They are ordinary signals: the sentence must appear verbatim in the fetched page and is re-checked. Absence ("no online booking") cannot be quoted, so it is not detected. Your own signal with the same name wins.

### Decision maker (automatic)
If the page names an owner or manager in one sentence (for example "Priya Nair, Founder"), the lead gets `name` and `role_title`, plus a verified `decision-maker` evidence row (worth 5 points). Nothing is guessed from outside the page. A named personal email still goes through `compliance.personal_email`.

### `email_check`
`email_check: {mx: false}`. After each run every lead address is checked for syntax, disposable domains, free providers and role addresses. With `mx: true` the domain (never the address) is looked up through Cloudflare DNS over HTTPS. Invalid addresses (bad syntax, disposable, no MX) are removed from the lead and logged; risky ones (free provider, role address) stay and are logged. "ok" never proves a mailbox exists.

## `segments` (several audiences in one config)

Each segment is its own audience with its own targeting. Leads are tagged with the segment that found them, and `leadproof report` breaks the funnel down by segment so you can see which audience actually yields.

```yaml
segments:
  - name: startups                 # required, unique
    keywords: [startup, seed]      # page must mention one (falls back to icp.keywords if omitted)
    exclude_keywords: []           # added to the global icp.exclude_keywords, never replaces them
    signals:                       # falls back to the global signals if omitted
      - {name: needs-cto, keywords: ["need a fractional cto"], weight: 40}
    sources:                       # same format as global sources, fetched for this segment only
      - {type: search, queries: ["seed startup need a fractional cto"]}
    offer_line: "I act as a fractional CTO for early teams."   # replaces offer.description in drafts
    score_bonus: 20                # added to the score of leads with verified evidence (use it for priority)
    buyer_roles: [founder, ceo]    # who to address; used by agents when drafting
    regions: [US, GB]              # informational
    tone: warm and brief           # overrides draft.tone
```

Global `sources` and `signals` still work and have no segment. Global `icp.exclude_keywords` always apply to every segment, which is how you keep an industry out of everything. If two segments list the same page it is fetched once per segment, because what counts as evidence differs. Google-only mode (Apps Script) ignores segments; run one Sheet per audience there.

## `sources`
List of entries with a `type`:

| type | keys | Notes |
|---|---|---|
| `osm` | `places: [..]`, `tags: [key=value, ..]` (default `amenity=dentist`, `amenity=clinic`, `amenity=doctors`), `max_results` (default 50) | Free, no key. OpenStreetMap businesses with a website; each site is then read as a page. See [sources](sources.md). |
| `search` | `queries: [..]`, `max_results` (default 10, max 20), `provider: brave` or `serpapi`, `country` | Optional (skipped without a key). Open-web discovery through a paid search API. The key goes in `.env` (`BRAVE_SEARCH_API_KEY` or `SERPAPI_API_KEY`), never in the config. Each result is fetched as a page; the search snippet is never evidence. See [sources](sources.md). |
| `web` | `urls: [..]` or `sitemap: example.com`, `max_pages` | robots.txt respected. Sitemap entries are limited to the same host. |
| `csv` | `path` | Columns: `company`, `url` or `website`, `email`, `name`, `country`, `phone`, `domain`. Rows without a `url` have no evidence and are dropped. |

## `budget`
| Key | Default | Meaning |
|---|---|---|
| `max_pages_per_run` | 50 | Hard cap on business pages read per run (map and search lookups do not count). Leftovers resume next run. |
| `max_new_leads_per_run` | 100 | Cap on created leads, and separately the same cap on map listings that have no website and no address. |
| `request_delay_seconds` | 2 | Minimum gap per host. |
| `refetch_after_days` | 7 | Pages already fetched are fetched again after this many days. `leadproof run --refetch` forces it now (use it after changing signals). |
| `max_model_spend_usd` | 0 | A reminder for agent skills. The CLI cannot see prices. |
| `max_ai_calls_per_run` | 50 | Hard cap on model calls per `draft generate --ai`. |

## `compliance`
| Key | Default | Meaning |
|---|---|---|
| `packs` | `[strict]` | Any of `strict`, `gdpr`, `can-spam`, `casl`, `dpdp`. The strictest setting of each rule wins. |
| `region_auto` | `true` | Also apply the pack for a lead's country (EU/UK/EEA to `gdpr`, US `can-spam`, CA `casl`, IN `dpdp`). |
| `default_country` | `""` | Used when a lead has no country. |
| `retention_days` | 90 | Maximum age. Packs may shorten it. The gate blocks older leads; `purge` deletes them. |
| `personal_email` | `review` | `block`, `review` or `allow` for named personal addresses. Config can only tighten what packs require. |
| `role_prefixes` | built-in list | Local parts treated as role addresses (`info`, `sales`, ...). Replace to customise. |
| `allow_terms_violating_sources` | `false` | Lets evidence from a source marked as breaching its terms pass. Leave it off. |

## `draft`
| Key | Meaning |
|---|---|
| `warning` | A standing reminder printed to stderr every time `draft generate` or `draft add` runs. For your own policy notes (for example "client work needs written approval first"). It does not block anything. |
| `tone` | Free text such as `plain and direct`. Used by agents writing drafts; the built-in template ignores it. |
| `language` | Language code for drafts written by an agent (`en`, `de`, ...). The built-in template and opt-out line are in whatever language you write them. Make sure the opt-out line is in the recipient's language. |
| `opt_out_line` | Must appear word for word in every draft when a pack requires it. |
| `template` | Optional Python format string. Fields: `first_name company source_url quote offer_line sender_name sender_company postal_address opt_out_line`. |

## `google`, `telegram`, `panel`
`google.backup` (bool) pushes a copy to your Sheet after each run. `google.spreadsheet_id` pins the Sheet (required on CI). `telegram.enabled`, `telegram.chat_id` (the chat id lives in the config, only the bot token is in `.env`). `panel.host` (localhost only unless `--lan`), `panel.port` (4545).

## `.env`
| Key | Used by |
|---|---|
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google backup. Your own OAuth client. |
| `GOOGLE_REFRESH_TOKEN` | CI only. Print with `leadproof backup token`. |
| `LEADPROOF_SHEET_ID` | CI only. The backup Sheet id. |
| `TELEGRAM_BOT_TOKEN` | Telegram bot. |
| `LEADPROOF_PANEL_PIN` | Required for `leadproof ui --lan`, at least 6 characters. |
| `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY` | Read only by `draft generate --ai`, for the provider you chose in `ai.provider`. Ollama needs none. |

## engine

| Key | Default | Meaning |
|---|---|---|
| `mode` | `rules` | `rules`, `ai_assisted` or `ai_full`. See [engine modes](engine-modes.md). The AI modes need `ai.provider` other than `none`. |
| `min_fit` | 40 | AI modes: leads with an AI fit below this are rejected. |
| `snapshot_chars` | 6000 | Characters of a page a model sees. More costs more. |
| `allowed_source_types` | `[search, web]` | The only source types an AI plan may use. |
| `allowed_hosts` | `[]` | Hosts an AI plan may point web or feed sources at (https only). Empty means search queries only. |
| `use_plan` | false | Use the accepted `leadproof-data/ai-plan.yaml`. |

`ai` also takes `price_in_per_mtok_usd` and `price_out_per_mtok_usd` (your provider's list prices, for the dollar estimate in `run --dry-run`) and `provider: agent` (no key; your agent does the AI).

## How exclusion keywords match

Case-insensitive, at the start of a word, with any punctuation or spaces between words. `rfid` also catches `rfids`. Company names are matched on their core: trailing legal suffixes (Pvt, Private, Ltd, Limited, LLP, Inc, Corp, Co, GmbH, LLC, Pte, PLC, and "India" or "(I)" after one of those) are dropped, so `Acme Pvt Ltd`, `Acme Private Limited` and `Acme (I) Ltd` all exclude each other's pages. A short ALL-CAPS acronym such as `ACMX` matches as a whole word only. Domains work too: `example-corp.in` also catches `hr@example-corp.in`. Matching errs toward excluding: a generic core such as `Global Pvt Ltd` excludes every page that says "Global". Use the full distinctive name.

## inbox

Optional and off. Read-only: see [Inbox](inbox.md). Credentials are never in the config: `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD` (and `IMAP_PORT` if not 993) go in `.env`.

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | false | Turns the inbox check on. |
| `allowed_users` | `[]` | The one mailbox it may read. If `IMAP_USER` is not listed, nothing connects. |
| `mailbox` | `INBOX` | Folder to read. |
| `max_per_run` | 100 | Most messages fetched per check. |
| `retention_days` | 90 | Stored reply snippets are deleted after this. |

## sending

Optional and off. See [Sending](sending.md). Credentials are never in the config: `SMTP_USER`, `SMTP_PASSWORD` (and `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_FROM` for custom setups) go in `.env`.

| Key | Default | Meaning |
|---|---|---|
| `mode` | `manual` | `manual`: you click Send on each approved batch in the panel. `auto`: opt-in; also needs you to arm it in the panel (typed `ARM <n> DAYS`), then `leadproof send auto` sends to leads you approved. |
| `auto_max_per_run` | 10 | Auto mode: most messages one `send auto` pass will send (1 to 50). |
| `auto_max_days` | 7 | Auto mode: longest time one arming can last (1 to 14). |
| `enabled` | false | Master switch. |
| `preset` | `gmail` | `gmail`, `outlook` or `custom`. |
| `daily_cap` | 25 | Hard ceiling per day (1 to 200). |
| `warmup_start`, `warmup_step` | 5, 2 | The effective cap starts at `warmup_start` and rises by `warmup_step` a day after the first send, up to `daily_cap`. |
| `min_gap_seconds`, `max_gap_seconds` | 45, 180 | Random wait between messages. |
| `max_failures` | 3 | Failures in a row before the kill switch trips. |
| `timezone` | `UTC` | Which clock a day follows for the daily cap. A legacy `window.timezone` is used if this is unset. |
| `window` | none | Optional. Absent means you can send any time; there is no built-in schedule. If you set `{days, start, end}` it is enforced on manual and automatic sending. |
