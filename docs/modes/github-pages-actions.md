# Mode 3B: your own GitHub or Netlify copy

For people who want GitHub's scheduler and a panel host of their own. More steps, more ways to go wrong. Nothing runs under anyone else's name.

Status: the browser data layer is tested in Node against a fake Sheets API. The workflows and Netlify build were **not run live**.

## Design

```
GitHub Actions (private repo)  ->  your Google Sheet  <-  static panel (Pages or Netlify, your browser signs in)
   installs pinned LeadProof        the only database        holds code and your PUBLIC client id, no data
```

The Actions runner is ephemeral, so each run pulls from the Sheet, runs, and pushes back. Two runs at once would overwrite each other, so the workflow uses a concurrency group.

## Important choices

- **Use a new private repository, not a fork.** A fork of a public repo is public. The private repo holds one workflow file and nothing else.
- **Config goes in a secret** (`LEADPROOF_CONFIG_B64`), not in git.
- **The panel page is public code.** GitHub Pages sites are public to anyone with the URL, unless you pay for Enterprise Cloud. That is fine: the page contains no data and no secret, and reads your Sheet only after you sign in with Google. Host it from a separate public repo, or on Netlify. Check Netlify's current terms for commercial use on the free plan; they were not verified.
- **Do not leave the OAuth app in Testing.** Seven-day tokens will break the schedule.

## Steps

1. Do [Google backup](google-backup.md) locally first, using a **Web application** OAuth client, so the Sheet exists and you know it works. Add your future panel address under authorised JavaScript origins.
2. Print the refresh token: `leadproof backup token`.
3. Create a private repo. Copy `modes/github-actions/leadproof-run.yml` to `.github/workflows/leadproof-run.yml`.
4. Add repository secrets: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`, `LEADPROOF_SHEET_ID`, `LEADPROOF_CONFIG_B64` (`base64 -w0 leadproof.config.yaml` on Linux; `base64 -i file` on macOS, then remove newlines), and optionally `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Your config needs `google.backup: true`.
5. Optional repository variable `LEADPROOF_REF` to change the pinned version (default `v0.1.0`).
6. Run it once by hand from the Actions tab (`workflow_dispatch`) and read the log. Never print secrets. Forks and pull requests cannot read secrets, which is why a private repo with no outside contributors is the safe shape.
7. Optional: add `keepalive.yml` for the 60-day rule (below).
8. Panel, either way:
   - **Netlify:** `LEADPROOF_CLIENT_ID=<your id> python modes/github-pages/build.py`, then drag `modes/github-pages/dist` onto Netlify Drop. Or connect a repo that contains this folder; `netlify.toml` is included.
   - **GitHub Pages:** fork the public LeadProof repo (a public fork is fine for this one job: it holds code only, no data). Copy `modes/github-actions/pages-deploy.yml` to `.github/workflows/pages.yml` in the fork, set the repository variable `LEADPROOF_CLIENT_ID` to your public client id, and enable Pages with source "GitHub Actions".
9. Open the panel, paste the Sheet id, sign in with Google.

## Limits and traps

- Scheduled workflows can run late or be skipped. The minimum interval is 5 minutes; this template uses every 6 hours.
- In a public repo, GitHub disables scheduled workflows after 60 days without repository activity. `keepalive.yml` commits a timestamp to a `keepalive` branch monthly. This is a community workaround and not a guarantee. Your real alarm is the stale banner.
- A browser token lasts about an hour. The panel warns before it expires and you reload and sign in again.
- `drive.file` only reaches files the OAuth client created or opened. The panel uses the **same client** as the runner so it can see the Sheet. Whether a token from the browser flow sees a Sheet first created by the CLI flow under the same Web client was **not verified**. If the panel says it cannot find the Sheet, create the Sheet from the panel's client or report the error.
- Whether GitHub's terms are comfortable with scheduled scraping of third-party sites from Actions was **not verified**. Read them.
- Nobody should commit `.env`, tokens, exports or `leadproof-data/`. The repo CI in this project scans for them, and your private repo should have its own `.gitignore`.
