# Telegram bot (optional)

Gets you a short message when a run finishes, and Approve or Reject buttons for leads that passed the gate. It works in every mode that runs the CLI.

Status: the message filter and button handling are tested with a fake Telegram. A real bot has not been tested.

## What travels over Telegram

Only counts and the first 8 characters of a lead id. Never names, companies, emails, domains, quotes or URLs. Telegram messages pass through a third party, so personal data must not. The rule is enforced in code: every outgoing message goes through `assert_safe`, which refuses text containing `@`, a URL-like string, any stored lead name, company, email or domain, or any 4-word run copied from a stored quote. To read a lead, open the panel.

## Setup

1. In Telegram, talk to **@BotFather**, send `/newbot`, choose a name, and copy the token.
2. Put it in `.env`: `TELEGRAM_BOT_TOKEN=...`
3. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and find `"chat":{"id":123456789,...}`. That number is your chat id. Anyone who learns the token can read that page, so do this privately and rotate the token if it leaks (`/revoke` in BotFather).
4. In the config:
   ```yaml
   telegram:
     enabled: true
     chat_id: "123456789"
   ```
5. Test: `leadproof telegram test`.

## Use

- After `leadproof run`, a summary arrives automatically.
- `leadproof telegram cards` sends one card per gated lead not yet sent: "Lead a1b2c3d4: score 60, 2 evidence" with **Approve** and **Reject** buttons.
- `leadproof telegram poll` listens for button taps (Ctrl+C to stop). `--once` handles pending taps and exits, which suits a cron job.
- Send `/status` to the bot for a count summary.

## Rules the bot follows

- It only answers the configured chat id. Messages and taps from anyone else are ignored.
- **Approve** marks the lead as reviewed by you and checks the gate again. If the gate still blocks it (a guessed address, an opt-out), the bot says which rule and does not approve.
- **Reject** sets the lead to rejected.
- Telegram bots are not end-to-end encrypted. Treat the chat as readable by Telegram.

## Running it unattended

Use a cron job or a small always-on machine for `leadproof telegram poll`. In GitHub Actions mode the runner is short-lived, so buttons are handled when you run `poll --once` locally, or not at all; the failure ping in the workflow works without polling.
