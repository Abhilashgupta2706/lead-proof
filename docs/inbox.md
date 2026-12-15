# Inbox check (optional, read-only)

Off by default. It exists so bounces and "stop" replies reach the opt-out ledger without you copying them by hand. **It never sends, and it never changes your mailbox.**

## Setup
1. Use a mailbox that is only for this outreach. Never a work account, and never on a company device or network.
2. In `.env`: `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD` (a Gmail app password needs 2-step verification; there is no OAuth here).
3. In the config: `inbox.enabled: true` and `inbox.allowed_users: ["that-mailbox@example.com"]`. If `IMAP_USER` is not on that list nothing connects.
4. `leadproof inbox setup` checks the settings without connecting. `leadproof inbox check` reads new mail.

## Settings
| Setting | Where | Default | Meaning |
|---|---|---|---|
| `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD` | `.env` | none | The mailbox login. Gmail: host `imap.gmail.com`, an app password (2-step verification first). Required. |
| `IMAP_PORT` | `.env` | 993 | Only if your provider says otherwise (TLS only; plain connections are refused except on localhost). |
| `inbox.enabled` | config | `false` | Master switch. |
| `inbox.allowed_users` | config | `[]` | The mailbox(es) allowed to be read. `IMAP_USER` must be listed or nothing connects. Required when enabled. |
| `inbox.mailbox` | config | `INBOX` | Folder to read. Change it if replies are filed elsewhere. |
| `inbox.max_per_run` | config | 100 | Most messages fetched per check. The next check continues where this one stopped. |
| `inbox.retention_days` | config | 90 | Stored reply snippets are deleted after this. |

Commands: `inbox setup` (check settings, no connection), `inbox check`, `inbox list`, `inbox needs`, `inbox confirm ID`, `inbox dismiss ID`. The first `check` looks back to the date of your first sent message; later ones fetch only newer mail.

## What it does
- Opens the mailbox read-only (EXAMINE), fetches with BODY.PEEK, so nothing is marked read, moved or deleted. A test enforces that the module makes no other IMAP calls.
- Keeps only messages that match a lead you sent to (in-reply-to a message you sent, or from the exact address you sent to) and bounces about those addresses. Other mail is not stored.
- **Hard bounce** (delivery report, 5.x.x, failed): the address goes to the opt-out ledger and counts toward the bounce kill switch. Soft bounces are recorded and ignored.
- **Explicit stop**: a reply of at most 120 characters whose new text is only "stop", "unsubscribe", "remove me" or similar, from the exact address you sent to: that address (not its domain) is opted out.
- **Maybe stop**: any other reply that mentions a stop word in its first 400 characters, or a stop-like reply from another address. Nothing is opted out. `leadproof inbox list`, then `leadproof inbox confirm ID` or `dismiss ID`. An opt-out is almost permanent (only `Store.reconsent` lifts it), so a wrong automatic one costs you a real person.
- **Auto-replies** (Auto-Submitted, Precedence, "out of office") are ignored, whatever they say.
- `leadproof inbox needs`: counts only (new replies, suggestions waiting, drafts by status, kill switch).

## What it does not do
- No AI reads the mail, and replies are not drafted. Reply text is untrusted: nothing here runs, fetches or forwards it.
- Not tested against Gmail, Outlook or any real mailbox, only a loopback fake IMAP server. Real bounce formats vary and some will be missed or misread.
- Panel (2.0.0): the Replies tab has a "Check for replies now" button, lists replies and stop suggestions (confirm or dismiss), and lists people still waiting for an answer with a plain follow-up note you can copy. There is no timer: you press the button, or run `leadproof inbox check` from your own scheduler. Leads do not get a "replied" status; the list is worked out from stored replies. This tool does not send follow-ups.
- Replies and bounces are matched using the sent log. After a hard reset the sent log is gone, so the inbox check has nothing to match against until you send again, and it will not record replies or bounces for mail sent before the reset. The already-contacted ledger still stops a second email.
- Stored: sender, subject and a 300-character snippet of the new text, in the local database, deleted after `inbox.retention_days`. Reply text is personal data: say so in your privacy notice.
