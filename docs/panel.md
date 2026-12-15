# Panel

`leadproof ui` opens a local page with three sections: **Leads** (each with its score and "Why this score", quoted evidence, source link, verified flag, gate result and reasons; filters for Evidenced, Prospects, My picks, Gate pass, Blocked and Approved, each with a count; Approve, Reject, Opt out, and for a prospect **Use anyway** and **Undo**), **Compliance** (opt-out ledger count, add an opt-out, the active rules) and **Report** (measured funnel, why leads were blocked, last successful run).

A footer shows the engine version, commit and how it was installed. A **prospect** has no verified quote: the gate blocks it and Approve is hidden until you click **Use anyway** (second click confirms). That waives only the quote rule for that business; opt-outs, the stop list, source terms and your address and opt-out line still apply. It is local-panel only (the Google and static panels have no button) and is cleared if you re-consent an opt-out.

Design: one HTML file, no build step, no external fonts or scripts. Light and dark themes with a toggle in the top bar (saved on the device, first visit follows the system setting). Layout is mobile first: one column and a bottom tab bar on phones, top tabs from 720 px. Touch targets are 44 px, focus is visible, reduced-motion is respected, text meets 4.5:1 contrast in both themes, and the page never scrolls sideways. A red banner appears when no run has succeeded for 48 hours.

## Security

- Binds to `127.0.0.1`. The URL contains a random one-time-per-browser token that turns into an HttpOnly, SameSite=Strict cookie.
- The `Host` header must be `127.0.0.1:<port>` or `localhost:<port>` (blocks DNS rebinding). POST requests with a foreign `Origin` are refused. No CORS headers are sent.
- All text from leads is rendered with `textContent`, never as HTML. A content-security-policy allows only the page's own inline script and style.
- `--lan` listens on all interfaces, requires `LEADPROOF_PANEL_PIN` (6 or more characters), allows five wrong PINs a minute, and is plain HTTP. Use only on a trusted network, or put your own HTTPS tunnel in front.
- Approve runs the gate again. The panel cannot approve a lead the gate blocks. **Use anyway** is a separate POST route that needs the same session and CSRF protections and changes one column; it is the only code that can set it.

## The same panel elsewhere

The Apps Script and static-site panels are generated from this one file by `modes/google-apps-script/build.py` and `modes/github-pages/build.py`. Only the data layer changes. CI fails if `Panel.html` is stale.

## Small screens

Under 640 px the status chips become one select, Filters opens a bottom sheet (X, Escape or a tap outside closes it and keeps your choices) and card buttons are full width. `tests/test_responsive.py` checks 320 to 1300 px in Chromium.

## Approved tab (0.7.4)
Approved leads live here, not on the Leads tab. Filter by Draft needs reading or Draft saved, open a card to read and save its draft, then go to the Send tab. Each draft must be read and saved one by one.

## Bulk select (0.7.3)
Each card that can take an action has a checkbox. Ticking one locks every card of the other kind, so a bulk action is always all "Use anyway" or all "Approve". "Tick all Use anyway (N)" and "Tick all Approve (N)" tick what is shown. The bar at the bottom shows the count, a personal-mail count, and one button that needs a second click ("Confirm: approve 7"). The browser then calls the ordinary per-lead routes one after another with an "n of N" status and a Stop button; leads whose state changed since you ticked them are skipped and failures are listed. Limits: 25 per run for Use anyway, 10 for Approve (each is an AI call); the rest stay ticked. Closing the page mid-run asks for confirmation. Changing filters drops ticks for cards no longer shown. No bulk Reject or Opt out, and nothing in bulk reaches a send route. Use anyway stays hidden where the panel is not local. Checked in Chromium (desktop and 375 px); not on a phone, in Safari, or with a live AI provider.

## Send tab

With `sending.enabled: true` the panel shows a Send tab. Approve on the Leads tab never sends. Top to bottom: a four-step strip; **Needs your read** (AI drafts not yet saved as read); **Ready to send** (tick drafts, nothing ticked by default, at most today's remaining cap); **Batch** (prepare from the ticked drafts, read it, approve that exact text, type `SEND <n>`, click Send); **Cannot be sent** (with reasons); **Sent** (time, recipient, subject, manual or auto, bounce) and **Failed or refused**. A failed send is marked as unknown outcome: check your Sent folder before trying again. With sending off there is no Send button. If you set `sending.mode: auto`, it also shows an "Automatic sending" card where you arm for 1 to `sending.auto_max_days` days by typing `ARM <n> DAYS`, and disarm at any time. See [Sending](sending.md).

**Opening line for a Use anyway draft.** `leadproof draft generate` makes a plain template for a lead you chose with Use anyway (approved or not), with the slot `[[WRITE YOUR OWN OPENING LINE]]`. The draft stays blocked (gate rule `placeholder`) until you type your own line in the box on that lead card and click Save opening line. 15 to 400 characters, plain text, no links or brackets; the source link, your address and the opt-out line are added for you. Only that button can fill the slot: the CLI, skills and AI cannot. The change alters the batch text, so a batch you approved before needs approving again.

**AI-written drafts.** Approve asks your AI provider (`ai.provider`, default anthropic, key in `.env`) for a subject and one paragraph, wraps them in the fixed template and shows the draft on the lead card. Edit it, then click **Save · I have read this**; until then sending skips it. **Write again with AI** replaces an unsent draft. No key, `ai.provider: agent` or `none`, or free-tier Gemini: Approve still works, the plain template is used and the reason is shown. `ai.draft_on_approve: false` turns the automatic step off (the button stays). What the model sees: business name, type, has-a-website, country, your offer line and tone (plus the verified quote when the lead has one). Never a person's name, email or phone.

## Home, Replies and Advanced (2.0.0, local panel only)
You do not have to remember commands. The panel opens on **Home**:
- **Find leads**: a short form (preview first, which fetches nothing, so it shows the plan and the sentence only; Telegram and Google backup are skipped by default; which saves nothing; segments; a few more options). A sentence under it says what will happen. Blank options are left out.
- **Check for replies**: "Check for replies now" runs the read-only inbox check ([inbox](inbox.md)). The **Replies** tab lists replies, stop suggestions (confirm or dismiss with a click), bounces and who is still waiting for an answer.
- **Save a backup**: a dated zip of your data folder, read back to check it (`leadproof backup zip`). Take one before an upgrade or a live test.
- **Start fresh**: the three reset levels. A backup is written first. The hard level needs a one-use token and typing `HARD RESET` and your lead count. The opt-out ledger and the already-contacted list are kept at every level.
- **Advanced**: every command the panel may run, with a form. Sending, arming auto-send, lifting an opt-out and Google sign-in are not there on purpose; sending is only the Send tab.

How it runs: each job is a separate process (`python -m leadproof.cli`, or the command named in `LEADPROOF_JOB_RUNNER`, which is how a private wrapper script keeps its own checks). One job at a time; a send cannot start while one runs. 30 minutes at most (`panel.job_timeout_minutes`). Output is capped at 200 KB and values of password-like environment variables are masked on a best-effort basis (a secret printed in some other form is not caught); the last 20 KB of each job is kept on disk until the next reset, which deletes it. These routes are refused on `--lan` and need the session's CSRF token. Not tested: Windows process stopping, Safari.

Limits: the **Waiting for an answer** list only knows mail this engine sent and replies from the same address. A follow-up you send from your own mail is not recorded, so the person stays listed until they reply; a reply from another address does not clear them. After a hard reset the sent log is gone, so the list is empty. There is no way yet to tell the ledger about people you emailed outside this tool.
