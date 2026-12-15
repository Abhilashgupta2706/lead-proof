# How it works

```
sources -> fetch (robots.txt, polite) -> read text -> find signal sentences
        -> evidence (quote + URL + page hash) -> verify -> score
        -> COMPLIANCE GATE -> review (you) -> drafts / export
```

## Fetch

`leadproof run` turns each `sources` entry into tasks in SQLite. A task is a URL (or a search query). Tasks survive a crash: run again and only the unfinished ones are fetched. The fetcher:

- identifies itself honestly (`LeadProof/<version> (+repo URL)`),
- reads `robots.txt` once per host and refuses disallowed paths. A 401 or 403 on robots.txt counts as "disallow everything". A 404 means no rules. A server error, a 429 or no connection means the site is not read this time,
- waits `budget.request_delay_seconds` between requests to the same host,
- only follows http and https, only reads text, and stops at 2 MB,
- tries other spellings of a site that cannot be reached: when the name does not resolve it tries the same host with or without `www.`, and when the certificate itself is refused it tries `www.` and then plain `http://` (every try obeys robots.txt and the delay; a robots.txt refusal is never retried around),
- when a page shows no address, reads up to `budget.max_extra_pages_per_site` (2) contact or about pages that the page itself links to, same scheme, host and port only, for an address on the site's own domain (links are followed, addresses are never guessed, a page redirected elsewhere is ignored; the page is noted in the activity log as `email_page`). These extra reads and retries are not counted in `max_pages_per_run`, so a run can make more requests than pages,
- stops at `budget.max_pages_per_run`.

Page text is untrusted data. Script, style and template content is stripped. Nothing in a page is ever executed or treated as an instruction.

## Evidence

A signal matches when a keyword appears (whole words) inside a sentence. That whole sentence becomes the quote. LeadProof stores:

- the quote, the source URL and the fetch time,
- the page text as a snapshot file named by its SHA-256 hash,
- `verified = 1` only if the quote is found in that snapshot.

`leadproof verify` repeats the check later against the saved file. If the snapshot was changed, deleted by retention, or never existed locally (restored from a backup), the row is counted as `missing_snapshot` and left as it was. A lead with no verified evidence cannot pass the gate.

## Leads and matching

One lead per company domain for web pages. A published address on the same domain becomes the lead's email with origin `published`. Search results are fetched as pages and behave like web pages. CSV rows keep your address with origin `provided`.

If the same domain shows up again, the new evidence is added to the existing lead. A domain-only lead is upgraded when an address is found.

## Filters before storing

Applied in this order, each counted in the run report:

1. `icp.exclude_keywords` (global, plus the segment's own): a match drops the page and writes a line to the provenance log. This is how you keep out industries you must not contact.
2. The segment's `keywords` (or `icp.keywords` with no segments): if set, a page must match at least one. Map (`osm`) results skip this: the map tag already chose them.
3. No signal sentence found: a map listing (`osm`) is kept as a **prospect** (no evidence row, score capped at 40, blocked by the gate unless you click Use anyway); any other page is dropped (`dropped_no_evidence`).
4. Domain or address already on the opt-out ledger: skipped.
5. `budget.max_new_leads_per_run`. Map listings with no website and no address have their own count of the same size, so they cannot crowd out businesses with a site. A map result whose website cannot be read is kept as a prospect with the reason in `fetch_status`.

## Segments

A config can hold several audiences (`segments`). Each has its own sources, signals, keywords, offer line, tone and score bonus. A lead remembers the segment that found it. See the config reference.

## Score

0 to 100. Each distinct signal with verified evidence adds its weight. ICP keyword in the evidence adds 10. A published or provided address adds 10. The segment's `score_bonus` is added when the lead has verified evidence. Every point is listed in `score_detail` with the evidence row it came from. There is no hidden model score.

## Gate

See [compliance.md](compliance.md). Result per lead: pass with channel `email` or `public-post`, or blocked with the exact rules.

## Review and drafts

Passing the gate means the lead is eligible, not that you should contact it. You approve leads. For a named personal address under a `review` policy, approving is what unlocks it, and the gate is checked again so approval can never bypass a rule. Drafts must quote the evidence, include the source URL when the pack requires disclosure, carry your opt-out line and postal address, and avoid subjects like `Re:`.

## Storage

All tables live in `leadproof-data/leadproof.db`: leads, evidence, provenance log, opt-outs, drafts, gate results, tasks, runs. `provenance` records every create, status change, exclusion, blocked fetch and erase. Erasing a person blanks their provenance detail and keeps a hashed opt-out.

## Dead email domains
`email_check.dns` (default true) looks up each lead's email domain with DNS-over-HTTPS (Cloudflare, then Google; the domain only) and the website domain with your own resolver. A domain that does not exist (both providers agree) or has no mail server blocks email for that lead (gate rule `email_domain`); the address stays on the lead and the phone stays usable. The check is repeated at Approve and before every batch and message. Turn it off with `email_check.dns: false` if you do not want business domains sent to those two providers.
