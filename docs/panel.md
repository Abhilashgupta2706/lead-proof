# Panel

`leadproof ui` opens a local page with three sections: **Leads** (each with its quoted evidence, source link, verified flag, gate result and reasons; Approve, Reject, Opt out), **Compliance** (opt-out ledger count, add an opt-out, the active rules) and **Report** (measured funnel, why leads were blocked, last successful run).

Design: one HTML file, no build step, no external fonts or scripts. Light and dark themes with a toggle in the top bar (saved on the device, first visit follows the system setting). Layout is mobile first: one column and a bottom tab bar on phones, top tabs from 720 px and two columns from 900 px. Touch targets are 44 px, focus is visible, reduced-motion is respected, text meets 4.5:1 contrast in both themes, and the page never scrolls sideways. A red banner appears when no run has succeeded for 48 hours.

## Security

- Binds to `127.0.0.1`. The URL contains a random one-time-per-browser token that turns into an HttpOnly, SameSite=Strict cookie.
- The `Host` header must be `127.0.0.1:<port>` or `localhost:<port>` (blocks DNS rebinding). POST requests with a foreign `Origin` are refused. No CORS headers are sent.
- All text from leads is rendered with `textContent`, never as HTML. A content-security-policy allows only the page's own inline script and style.
- `--lan` listens on all interfaces, requires `LEADPROOF_PANEL_PIN` (6 or more characters), allows five wrong PINs a minute, and is plain HTTP. Use only on a trusted network, or put your own HTTPS tunnel in front.
- Approve runs the gate again. The panel cannot approve a lead the gate blocks.

## The same panel elsewhere

The Apps Script and static-site panels are generated from this one file by `modes/google-apps-script/build.py` and `modes/github-pages/build.py`. Only the data layer changes. CI fails if `Panel.html` is stale.

## Send tab

With `sending.enabled: true` the panel shows a Send tab: prepare a batch, read it, approve its exact hash, preview, and click Send after typing `SEND <n>`. If you set `sending.mode: auto`, it also shows an "Automatic sending" card where you arm for 1 to `sending.auto_max_days` days by typing `ARM <n> DAYS`, and disarm at any time. See [Sending](sending.md).
