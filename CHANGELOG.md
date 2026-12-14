# Changelog

## Unreleased
- 0.2.9: docs only. `.env.example` (and the template `leadproof init` writes) rewritten in sections, each marked required or optional, with every variable the code reads: search keys, AI keys (Anthropic, Gemini, OpenAI), SMTP (user, password, from, host, port, security), Telegram token, Google backup, panel PIN. Telegram's chat id is `telegram.chat_id` in the config, not `.env`.
- 0.2.8: docs only. `.env.example` now ships with the engine and lists every variable the code reads, including the SMTP ones for sending (`SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, and `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` for custom providers). Telegram's chat id is in the config, not `.env`.
- 0.2.7: panel redesign. Left rail on desktop and bottom bar on phones, KPI strip, score rings, bento lead cards, light and dark themes, skip link, reduced-motion and forced-colors support. System fonts only, still works offline. No behaviour change: the gate, Use anyway two-click confirm, Opt out and the click-only Send tab are untouched. Checked in headless Chromium at 320, 375, 820 and 1360 px with mock data and 241 tests; not yet checked in a real Apps Script deployment or Safari.
- 0.2.6: map search server order is now overpass.openstreetmap.fr, overpass.private.coffee, overpass-api.de (checked live 14 Dec 2026: private.coffee returned an HTML database error, overpass-api.de answered 502 "at capacity" about half the time and took 30-50 s for a tiny box, openstreetmap.fr answered in under a second with data a minute old). An answer whose OSM data is older than 14 days is treated as a failed try, because openstreetmap.fr's wiki says it stopped once in 2022. Timeout per try 120 s, pause between rounds 30 s.
- 0.2.5: the map search treats an HTTP 200 with an empty, non-JSON (HTML) or timed-out answer as a failed try and moves to the next server; the failure line shows the start of the body. Before, such an answer ended the search at once with a JSON parse error.
- 0.2.4: `leadproof run` prints live progress lines on stderr (planned tasks, `[n/cap]` per page or search, a note before scoring and the gate); the result JSON stays on stdout. `--quiet` turns the lines off. The map search tries a list of Overpass servers in order (default: overpass.private.coffee, then overpass-api.de), two rounds with a pause, and sets a plain `notice` when all fail. Add your own under `overpass_servers` in the osm source. Not tested live: the sandbox blocks those hosts.
- New `leadproof reset`: wipes test data (leads, evidence, drafts, queues, runs, saved pages, exports) after writing a dated backup zip outside the data folder (default `~/leadproof-backups`). It always keeps the opt-out ledger, refuses if sent-message records exist unless `--include-sent-log`, and needs `--yes` or a typed `RESET`.
- Fixed: `run --segment X` read old queued pages from every segment first and could spend the whole page cap before its own map search ran. Discovery searches now go first, and a segment run (and `--refetch`) touches only that segment's tasks. A run also lists which fetches failed and why (`failures`, first 15, no page contents).
- Fixed: a fetch that failed three times was never tried again, not even with `run --refetch`. On an existing database this could leave the map queries stuck and show no prospects.
- Panel polish: leads start higher (count tiles removed, filter chips carry the counts), denser cards, approved leads are marked, plain labels instead of internal keys, better contrast and keyboard behaviour. Fixed: "Use anyway" could apply with one click after filtering while armed.
- Map listings without a website are kept as **prospects** (no evidence, score capped at 40, ranked below evidenced leads) instead of being dropped. The OpenStreetMap query no longer requires a website tag.
- New owner-only **Use anyway** action in the local panel: it waives only the verified-quote rule for one lead, is tied to the address chosen, and is reset by a re-consent. The gate still enforces the opt-out ledger, stop list, source terms, guessed-email block, opt-out line, postal address and sender identity. Drafts for such a lead make no claim about them. Not available in the Apps Script or static panels (their gate honours the flag, their panels have no button).
- Report counts prospects and owner picks separately; panel redesign (spacing and type scale, KPI strip, filters, score breakdown).
- Not tested live: a real OpenStreetMap run, Apps Script and the static panel with prospects.

## 0.1.0 (unreleased)

First version.

- CLI: init, doctor, run (resumable, capped, dry run), score, gate, leads, draft, export, import, report, status, approve, optout, erase, purge, verify, backup, telegram, ui.
- Evidence engine with snapshots, hashes and re-verification.
- Compliance gate with `strict`, `gdpr`, `can-spam`, `casl`, `dpdp` packs (summaries, not legal advice; `dpdp` unverified).
- Sources: `osm` (free OpenStreetMap discovery), `search` (optional; Brave or SerpApi key in .env, skipped without it; results fetched as pages, snippets never evidence), web (robots.txt, sitemap), CSV. Hacker News and feed sources were removed because they found no usable leads.
- Built-in site cues (`signals_builtin`), decision maker named on the page (`name`, `role_title`, verified evidence), free email checks with optional DNS-over-HTTPS MX (`email_check.mx`), `sending.mode: manual` (default) or opt-in `auto`: a person arms it in the panel for a limited time, `leadproof send auto` then sends only to approved leads with gate and opt-out re-checks, per-run limit, window, daily cap and kill switch.
- Export and import to xlsx and CSV with schema versions, per-field newer-wins merge, preview, validation and formula neutralisation. Opt-outs as a permanent union applied last.
- Engine modes `rules`, `ai_assisted`, `ai_full`: AI judges fit and writes a pain, goal and objection profile; every claim must quote the saved page and code verifies it. `ai plan` proposes targeting from your site; `provider: agent` needs no key (`leadproof-judge` skill); `draft reply`; cost estimate and call cap.
- Optional sending over your own SMTP, off by default and startable only by a click in the panel (one-time ticket, CSRF, approval of the exact batch, typed confirmation):  gate and opt-out re-check before each message, daily cap with warm-up, send window, random gaps, bounce handling and kill switch, SQLite log.
- Swappable optional AI (`ai.provider`: none, anthropic, gemini, openai, ollama) for `draft generate --ai`, plain HTTPS, key in `.env`; Gemini refused until billing is confirmed (free-tier data use).
- Local panel with light and dark themes, responsive.
- Google backup to the user's own Sheet (`drive.file`, own OAuth client).
- Telegram bot carrying counts and ids only.
- Mode 3A (Apps Script) and mode 3B (GitHub Actions runner, static panel for Pages or Netlify).
- Configurable targeting: industries, company sizes, buyer roles, regions, exclusions, tone, language, and multiple audiences (`segments`) with their own sources, signals, offer line and score bonus. Funnel report by segment.
- Five Agent Skills and a Claude Code plugin manifest.
- `run --segment NAME` (repeatable) runs only that segment's sources. The report and panel no longer count rejected leads, show the last run in local time, and show "sending is off" as information, not an error. Company names fall back to the domain when a page title is a slogan. `coming soon` and `under construction` are boosters (`placeholder-page`), never evidence on their own.
- Not tested live: Google, Telegram, Apps Script, GitHub Actions, Netlify, plugin installs.
- OpenStreetMap (Overpass) requests wait 60 s instead of 20 s; slow answers no longer count as failures.
- Windows: `.env`, exports and the Google token are now readable by your account only (chmod does nothing there).
