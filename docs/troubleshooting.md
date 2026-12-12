# Troubleshooting

| Problem | Likely cause | What to do |
|---|---|---|
| `No config at ...` | Wrong folder | `cd` to the folder with `leadproof.config.yaml` or pass `-c path`. |
| `doctor` says `no signals defined` | Empty `signals` | Add at least one with real phrases. |
| Run finds pages but 0 leads | No sentence matched, or `icp.keywords` too narrow | Read `dropped_no_evidence` and `off_icp` in the run output. Loosen keywords, check the page really contains the phrase as text (not in an image or script). |
| Everything is `blocked` | Gate rules | `leadproof report` shows blocked-by counts. See [compliance](compliance.md) for each rule's fix. |
| `personal_email` blocks leads | Named address under `review` | Read the lead, then `leadproof approve <id>`. |
| Drafts blocked: `postal_address` | Missing `offer.postal_address` | Add a real address. |
| `robots.txt disallows` | Site forbids it | Respect it. Remove the URL. |
| `HTTP 403` or `429` | Site blocks bots or you are too fast | Raise `request_delay_seconds`, or skip the site. |
| Page text is empty | JavaScript-rendered page | Not supported. Find a feed or sitemap, or use a CSV with other sources. |
| `Import refused: ... newer` | File from a newer LeadProof | Upgrade LeadProof. |
| `database is locked` | Two runs at once | Wait; use one runner at a time. |
| Panel: `open the URL printed by leadproof ui` | Missing session cookie | Start `leadproof ui` again and use the new URL. |
| Panel: `--lan needs a PIN` | No `LEADPROOF_PANEL_PIN` | Add one (6+ characters) to `.env`. |
| `google: invalid_grant` | OAuth app in Testing, token expired | Publish to Production, `backup login` again. |
| Status shows STALE | No successful run in 48 hours | Check your scheduler or Actions tab; `leadproof run` by hand to see the error. |
| Apps Script: "Exceeded maximum execution time" | 6-minute limit | Lower `budget.max_pages_per_run`; the next run resumes. |
| Apps Script: `Authorization is required` | Not yet authorised | Run once from the menu and accept the prompts. |
