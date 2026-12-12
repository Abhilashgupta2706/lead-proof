# Modes

LeadProof is local first. Every mode keeps the data under your control and nothing is hosted by the project.

| | 1. On my computer | 2. + Google backup | 3A. Google-only | 3B. Your GitHub or Netlify copy |
|---|---|---|---|---|
| Needs a computer | Yes | Yes | Once, to set up | Once, to set up |
| Where the engine runs | Your machine | Your machine | Apps Script in your Google account | GitHub Actions in your repo |
| Where data lives | SQLite file | SQLite plus a Sheet copy | Your Google Sheet | Your Google Sheet |
| Panel | `leadproof ui` | `leadproof ui` | Private Apps Script web page | Static page on your Pages or Netlify |
| Phone | LAN or tunnel (optional) | Same | Yes, open the web app URL | Yes |
| Accounts | None | Google | Google | Google, GitHub, optionally Netlify |
| Cost | Free | Free | Free on Gmail | Free within vendor limits |
| Fetch limits | Yours | Yours | About 6 min per run, 90 min per day of timers, 20,000 fetches per day on Gmail (vendor figures; they change) | GitHub Actions limits |
| JavaScript pages | No | No | No | No |
| Scale | Large | Large | Thousands of leads | Thousands of leads (Sheets limits) |
| Guide | [local](local.md) | [google-backup](google-backup.md) | [google-apps-script](google-apps-script.md) | [github-pages-actions](github-pages-actions.md) |

## Which one

- You have a computer and want it simple: **mode 1**. Add mode 2 if you want a copy that survives a dead laptop.
- No computer to leave on, phone only after setup: **3A**. It is the only online mode a non-developer can realistically finish.
- You want GitHub's scheduler, a custom panel host, or more than Apps Script allows: **3B**. It is more work and has more ways to go wrong.

## Things that apply to every online mode

- **Google OAuth apps in Testing mode lose refresh tokens after 7 days.** An unattended runner then fails quietly. Publish your own OAuth app to **Production** (the `drive.file` scope is non-sensitive, you will still see an "unverified app" screen for your own app and can continue), and watch the "last successful run" banner. LeadProof shows a red banner after 48 hours without a successful run.
- **An Anthropic API key is not a Claude subscription.** It bills per token. The LeadProof CLI uses one only for `draft generate --ai` (see [AI providers](../ai-providers.md)); agents writing drafts use their own. Set a spending cap in the Anthropic console before putting a key anywhere.
- **Secrets never go in git.** Client secrets, tokens and service-account keys belong in `.env` locally or in repository secrets. A public OAuth client id is fine to publish. A client secret is not.
- **Public forks are public.** A fork of a public repo cannot be made private. Use a new private repo that installs LeadProof from the public one.
- **Personal data in a Sheet is personal data.** Keep the Sheet private, do not share it, and apply the same retention rules.
