# Mode 3A: Google-only (Apps Script)

For people with no computer to leave on. The engine runs as a script bound to **your** Google Sheet, on a timer, in **your** Google account. The panel is a private web page you open on your phone. No server, no Google Cloud project, no OAuth client, no key from us.

Status: the logic (`Lib.gs`) is tested in Node and compared with the Python gate. `Code.gs` and the panel have not been run inside live Apps Script. Expect to fix small things on first run and please report them.

## Know the limits first

Figures are from Google's documentation for consumer accounts and can change.

- About 6 minutes per execution, about 90 minutes a day of timer-trigger time, about 20,000 URL fetches a day. Workspace accounts get more.
- No headless browser. Pages built by JavaScript cannot be read.
- Sheets has no transactions. The script reads whole tabs into memory and writes them back under a lock. Fine for thousands of leads, not tens of thousands.
- Apps Script adds its own text to the User-Agent header, so the honest `LeadProof-AppsScript` string is best effort.
- The first run shows Google's "unverified app" warning for your own script. Choose Advanced, then continue.
- Whether Google's terms are comfortable with automated page fetching from Apps Script was **not verified**. Read them yourself.

## Setup (about 10 steps, on a laptop once)

1. Create a new Google Sheet. Name it anything.
2. **Extensions > Apps Script.**
3. In **Project Settings**, tick "Show appsscript.json manifest file". Replace its content with `modes/google-apps-script/appsscript.json`. It asks only for the current spreadsheet, outbound fetch and triggers.
4. Create script files `Lib` and `Code` and paste `Lib.gs` and `Code.gs`. Create an HTML file named `Panel` and paste `Panel.html`. (To regenerate it from the panel source: `python modes/google-apps-script/build.py`.)
5. Save, go back to the Sheet and reload. A **LeadProof** menu appears.
6. **LeadProof > 1. Set up tabs.** Authorise when asked. It creates `config`, `signals`, `sources`, `leads`, `evidence`, `optouts`, `tasks` and `meta`.
7. Fill `config` (your sender name, company, postal address, packs), `signals` (name, comma-separated keywords, weight) and `sources` (`web` and `feed` URLs, or `hn` queries; the Apps Script runner does not have the `search` source yet). The keys match the [config reference](../config-reference.md).
8. **LeadProof > 2. Run now.** Check `leads` and `evidence`.
9. **LeadProof > 3. Run every hour.**
10. **Deploy > New deployment > Web app.** Execute as **Me**, who has access **Only myself**. Open the URL on your phone, signed in to the same Google account.

## Daily use

The panel is the same one as `leadproof ui`: Leads, Compliance, Report, dark and light theme, responsive. A red banner appears when no run has succeeded for 48 hours. The `meta` tab holds `last_success` and `last_run_stats`.

## Using the data elsewhere

Download the Sheet as `.xlsx` (File > Download) and run `leadproof import file.xlsx --trust-evidence` to bring it into mode 1. The tab and column names match the export format and opt-out keys are hashed the same way, so ledgers merge cleanly. Drafts are not written in this mode; use the CLI or an agent.

## Safety

- The web app deployment must be "Only myself". Anyone with the URL cannot read it, but do not widen access.
- Tabs hold personal data. Do not share the Sheet.
- The script writes formula-like text with a leading `'` and formats cells as plain text.
- Script properties are not used; there are no keys in this mode.
