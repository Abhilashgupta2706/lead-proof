# Privacy

**The project collects nothing.** There is no server, no account, no analytics, no crash reporting and no update check. The software runs where you install it.

## What the software stores, on your machine

Leads and evidence you collect (names, emails, company, quoted public sentences, URLs), page snapshots, a provenance log, opt-out hashes, drafts and run history, in `leadproof-data/`. It reads your config and `.env`, and the files you import.

- The already-contacted ledger (2.0.0): a keyed hash of each address this engine mailed, kept after any reset so nobody is mailed twice. It is personal data in coded form, not anonymous, because the key sits in the same database. `leadproof erase` removes a person's entry.

## What leaves your machine, only if you switch it on

| Feature | Sent to | What |
|---|---|---|
| Fetching sources | The sites you list, and Hacker News's Algolia API | Normal HTTP requests with a `LeadProof/<version>` User-Agent |
| Google backup, Apps Script, static panel | Google, under your own account and OAuth client | Your leads, evidence and opt-out hashes |
| Telegram | Telegram | Counts and 8-character lead ids only |
| GitHub Actions | GitHub, in your private repo | Your config as a secret, run logs |
| Agent skills | Your agent's model provider | Whatever the agent reads, such as lead quotes while drafting. That is governed by your agent's terms. |

You are the controller of the personal data you collect. See [docs/compliance.md](docs/compliance.md).
