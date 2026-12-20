# Troubleshooting

| Problem | Likely cause | What to do |
|---|---|---|
| `No config at ...` | Wrong folder | `cd` to the folder with `leadproof.config.yaml` or pass `-c path`. |
| `doctor` says `no signals defined` | Empty `signals` | Add at least one with real phrases. |
| Run finds pages but 0 leads | No sentence matched, or `icp.keywords` too narrow | Read `dropped_no_evidence` and `off_icp` in the run output. Loosen keywords, check the page really contains the phrase as text (not in an image or script). |
| Run reads `0 pages`, few or no new leads | Searches finished less than `budget.refetch_after_days` (7) ago are not repeated, and segments that only use web search are skipped without a search key | Since 2.0.1 the result lists `explain` (and the panel prints it under "Why no pages were read"). Tick "Read pages again" or run `--refetch` to repeat finished searches; add `BRAVE_SEARCH_API_KEY` to `.env` or give the segment a map (`osm`) source. |
| Everything is `blocked` | Gate rules | `leadproof report` shows blocked-by counts. See [compliance](compliance.md) for each rule's fix. |
| `personal_email` blocks leads | Named address under `review` | Read the lead, then `leadproof approve <id>`. |
| Drafts blocked: `postal_address` | Missing `offer.postal_address` | Add a real address. |
| `robots.txt disallows` | Site forbids it | Respect it. Remove the URL. |
| `HTTP 403` or `429` | Site blocks bots or you are too fast | Raise `request_delay_seconds`, or skip the site. |
| Page text is empty | JavaScript-rendered page | Not supported. Find a sitemap, or use a CSV with other sources. |
| `Import refused: ... newer` | File from a newer LeadProof | Upgrade LeadProof. |
| `database is locked` | Two runs at once | Wait; use one runner at a time. |
| Panel: `open the URL printed by leadproof ui` | Missing session cookie | Start `leadproof ui` again and use the new URL. |
| Panel: `--lan needs a PIN` | No `LEADPROOF_PANEL_PIN` | Add one (6+ characters) to `.env`. |
| `google: invalid_grant` | OAuth app in Testing, token expired | Publish to Production, `backup login` again. |
| Status shows STALE | No successful run in 48 hours | Check your scheduler or Actions tab; `leadproof run` by hand to see the error. |
| Apps Script: "Exceeded maximum execution time" | 6-minute limit | Lower `budget.max_pages_per_run`; the next run resumes. |
| Apps Script: `Authorization is required` | Not yet authorised | Run once from the menu and accept the prompts. |

## Errors you can fix yourself

Every error ends in two lines: `Problem:` says what went wrong, `What to do:` says how to fix it. The panel shows the same two lines at the top of a failed job. Set `LEADPROOF_DEBUG=1` before a command to see the technical detail when you report a bug.

| You see | Meaning | Fix |
|---|---|---|
| "still has merge-conflict markers (lines 3, 5, 7)" | `git pull` could not combine your edits with an update and left `<<<<<<<`, `=======`, `>>>>>>>` lines in the settings file | Open the file, keep the version you want, delete the markers and the other version; or `git checkout -- <file>` to drop your edits to that file, then `git pull` |
| "cannot be read near line N" | The YAML is broken at that line | Use spaces not tabs, close quotes, keep a space after each colon |
| "there is no settings file" | You are in the wrong folder | Go to the folder with `leadproof.config.yaml` or run `leadproof init` |
| "You chose to run with web search, but BRAVE_SEARCH_API_KEY is not set" | You picked the keyed run and no key is in `.env` | Add the key to `.env`, or pick "Free sources only" |
| "refused your key" | The key is wrong, expired or out of quota | Copy a fresh key into `.env` |
| "Your internet connection ... is probably down" | Website names could not be looked up | Check connection, VPN, DNS; run again |
| "busy or down on their side" (map) | The free map servers returned a server error | Wait a few minutes, run again with "Read pages again" |
| "database is in use by something else" | Another run, the panel or a sync tool holds the file | Wait or close the other one; keep the data folder out of OneDrive |
| "unknown group" | `--segment` or a ticked group is not in your settings | Use a name from the list shown |
