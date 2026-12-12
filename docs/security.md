# Security notes

Report vulnerabilities as described in [SECURITY.md](../SECURITY.md).

## Threat model in one paragraph

LeadProof is a local tool that downloads untrusted web pages and stores personal data. The main risks are: a malicious page trying to steer an agent or the tool, personal data leaking through a notification channel or a committed file, secrets leaking, a browser page talking to your local panel, and spreadsheet formula injection.

## What is done about each

| Risk | Defence |
|---|---|
| Prompt injection from pages | The CLI never interprets page text. Script and style are stripped. Skills tell agents to treat page text as data and to report attempts. |
| SSRF and local files | Only http and https are fetched. `file:`, `ftp:` and others are refused. |
| Oversized or binary responses | Text types only, 2 MB cap. |
| Personal data in notifications | Telegram carries counts and 8-character ids; a filter blocks anything else. |
| Personal data in git | `init` writes ignore rules. CI scans for `.env`, `.db`, tokens and key patterns. Exports are mode 600. Config holds no leads. |
| Secrets | `.env` mode 600. Google refresh token file mode 600 in the data folder. Secrets are never printed, except `backup token` which prints one deliberately. |
| Local panel | Localhost bind, session token, Host and Origin checks, CSP, `textContent` rendering, PIN and rate limit for LAN. |
| Formula injection | Neutralised on write, restored on read, raw input mode for Google. |
| Opt-out bypass | Append-only ledger, hashes, applied last, `reconsent` is the only lifting path and is logged. |
| Tampered evidence | Snapshots are named by hash. `verify` re-checks quote and hash. Imported evidence is untrusted unless you say otherwise. |

## What is not done

- No encryption at rest. Use disk encryption.
- No password-protected export.
- The SQLite file is readable by anyone who can read your folder.
- Telegram is not end-to-end encrypted.
- Plain HTTP on `--lan`.
- No signed releases yet. Pin a tag or commit when you install.
- Dependencies are PyYAML and openpyxl. Watch their advisories.
