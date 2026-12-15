# Setup checklist: what you must do, and what you can leave alone

Read this first. Everything is **off or optional unless it says REQUIRED**. Nothing here sends email by itself: sending only ever happens when you click Send in the panel (or, if you opted in, a scheduler you armed). Details for each setting are in the [config reference](config-reference.md).

## A. REQUIRED to find and draft (free, no keys)
1. Install, then `leadproof init` in an empty folder. It writes `leadproof.config.yaml`, `.env` and a `.gitignore`. Keep `.env` and `leadproof-data/` out of git: they hold secrets and personal data.
2. In `leadproof.config.yaml` set `offer.description` (what you sell), `offer.sender_name` and `offer.postal_address` (a real address that receives mail; the default rule pack requires it in every draft), and `icp.keywords` or `segments` (who you look for).
   Optional: `offer.signature_lines` adds lines such as a portfolio link to the signature of every draft.
3. Pick `sources` (the `osm` source is free and needs no key). Set `compliance.packs` for where your leads live (`strict` is the safe default).
4. `leadproof doctor`, then `leadproof run --dry-run`, then `leadproof run`, then `leadproof ui` to review leads in the panel.

## B. OPTIONAL: pick what you need
| I want | Do this | Costs | Docs |
|---|---|---|---|
| AI to judge leads with no key | `ai.provider: agent` and run `/leadproof-judge` in your own Claude Code, Codex or Gemini CLI | your agent plan; not unattended | [AI providers](ai-providers.md) |
| AI to write the email text when I approve | `ai.draft_on_approve: true`, `ai.draft_provider: anthropic` (or gemini), key in `.env` | per token | [AI providers](ai-providers.md) |
| Search the open web | `BRAVE_SEARCH_API_KEY` or `SERPAPI_API_KEY` in `.env` | search API plan | [Sources](sources.md) |
| Send email from LeadProof | section C | none from us | [Sending](sending.md) |
| Bounces and stop replies recorded for me | section D | none | [Inbox](inbox.md) |
| Backup to my Google Sheet | `google.backup: true` plus your own OAuth client in `.env` | none | [Export and import](export-import.md) |
| Telegram counts | bot token in `.env`, `telegram.enabled: true` | none | [Telegram](telegram.md) |
| Open the panel from my phone | `leadproof ui --lan` with `LEADPROOF_PANEL_PIN` (6+ characters) | none | [Panel](panel.md) |

## C. OPTIONAL: sending (SMTP)
Do all of this for a **separate mailbox used only for outreach**. Never a work account, never a work device or network.
1. Get a sending domain or mailbox you own. Set SPF, DKIM and DMARC for the domain, or mail lands in spam.
2. **Gmail:** turn on 2-step verification on the account, then Google Account, Security, App passwords, create one and copy the 16 characters. Your normal password is refused. Google Workspace admins can disable app passwords, and I could not verify Google's current screens, so follow Google's own help if the menu differs. **Outlook / Microsoft 365:** Microsoft has been switching off password-based SMTP for many accounts; I did not verify your case. If login fails, use `preset: custom` with a provider that gives SMTP credentials.
3. `.env`: `SMTP_USER`, `SMTP_PASSWORD` (and `SMTP_FROM` only if the From address differs; `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` only for `preset: custom`).
4. Config: `sending.enabled: true`; check `preset`, `daily_cap` (start low: the warm-up ramp starts at 5 and adds 2 a day), `timezone` (which clock a "day" follows for the cap). Optional `window` limits send hours.
5. `leadproof send test` checks the login and sends nothing. `leadproof doctor` lists what is missing.
6. In the panel: Approve leads, read and save each draft, build a batch on the Send tab, type the confirmation and click Send. Only that click sends.
7. Your own duties: answer replies, honour every stop (section D helps), keep your postal address and opt-out line in drafts, follow the law where your leads live. See [Compliance](compliance.md).

## D. OPTIONAL: inbox check (read-only)
Reads bounces and "stop" replies so they reach the opt-out ledger. It never sends and never changes your mailbox.
1. Use the **same outreach mailbox** as section C (replies come to it).
2. **Gmail:** the same app password works for IMAP. Make sure IMAP is allowed for the account (Gmail settings, Forwarding and POP/IMAP; Google has been removing this switch, so it may be on already). **Outlook:** Microsoft has switched off password IMAP for many accounts; I did not verify your case.
3. `.env`: `IMAP_HOST` (Gmail: `imap.gmail.com`), `IMAP_USER` (the full address), `IMAP_PASSWORD` (the app password). `IMAP_PORT` only if not 993.
4. Config: `inbox.enabled: true` and `inbox.allowed_users: ["that address"]`. If `IMAP_USER` is not in that list, nothing connects. This is the guard against reading the wrong account.
5. `leadproof inbox setup` (checks settings, no connection), then `leadproof inbox check`, then `leadproof inbox list` and `leadproof inbox needs`. Run `check` whenever you want; it does not run by itself.
6. Suggested opt-outs wait for you: `leadproof inbox confirm ID` or `dismiss ID`.

## E. Things you decide, with the safe default
| Decision | Default | Change it when |
|---|---|---|
| `compliance.personal_email` | `review` | You never want named personal addresses (`block`). |
| `compliance.retention_days` | 90 | Your law or policy says shorter. |
| `sending.mode` | `manual` | Almost never. `auto` needs your own config change AND arming in the panel. |
| `email_check.dns` | `true` | You must stay offline. |
| `budget.max_pages_per_run` | 50 | Runs end with leftovers (raise it) or you want gentler crawling (lower it). |
| `budget.request_delay_seconds` | 2 | A site is slow or strict (raise it). |
| `inbox.retention_days` | 90 | You want reply snippets kept for less time. |

## F. Not tested, so verify before relying on it
Gmail and Outlook login for SMTP and IMAP, real bounce formats, Apps Script mode, Safari and phone layouts, and live AI calls were not tested end to end. [Troubleshooting](troubleshooting.md) lists known faults.
