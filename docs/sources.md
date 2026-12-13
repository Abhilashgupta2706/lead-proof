# Sources

Each source declares how it gets data. The gate refuses evidence from a source marked `terms-violating` unless you override it.

| Source | Terms status | How |
|---|---|---|
| `search` | `public-pages` | **Required.** Open-web discovery through a paid search API. The API only returns URLs; each result page is fetched like a `web` page. |
| `web` | `public-pages` | Optional. Hand-picked public HTML pages or a sitemap, robots.txt respected, polite rate. You are responsible for each site's terms. |
| `csv` | `user-supplied` | Optional. Your own list. You confirm you may use it. |

Hacker News and RSS/Atom feed sources were removed: with no open-web search they found no usable leads.

## The search source

`find` refuses to start without the key for every `search` source (`leadproof doctor` shows it too). Put the key in `.env`, never in the config.

| Provider | Key | Free allowance (checked Dec 2026 on third-party comparison pages, confirm on the vendor site) | Notes |
|---|---|---|---|
| `brave` (default) | `BRAVE_SEARCH_API_KEY` | about $5 credit a month, roughly 1,000 queries; card asked; about $5 per 1,000 after | Brave's own index. Read its terms on storing results before you keep search results; LeadProof stores only the fetched page's quotes, not search results. |
| `serpapi` | `SERPAPI_API_KEY` | 250 searches a month | Returns Google results through SerpApi. Google's own Custom Search API is closed to new customers. |

What every search result still goes through: platform pages (LinkedIn, Facebook, directories, job boards, marketplaces, forums) are dropped; results whose title, snippet or URL match your exclusions are dropped before any fetch; robots.txt is respected on the fetch; the page text is checked against your exclusions again; evidence quotes must appear verbatim in the fetched page; the stop list, opt-out ledger and compliance gate run as for any lead. A search snippet is never evidence.

Not tested: live calls to either provider from this repository's tests (they use a fake network). Run one small search with your own key before relying on it.

## What is deliberately missing

- LinkedIn, or anything behind a login. Automating those breaks their terms and risks your account.
- Google Maps scraping. Breaks Google's terms.
- Pages that need JavaScript to render. The fetcher reads server HTML only.
- Guessing addresses from name patterns. Never.

## Write your own

A source is a class with `name`, `terms_status`, `plan(spec) -> list[task]` and `process(task, fetcher, cfg) -> Result(candidates, new_tasks)`. Register it in `leadproof/sources/__init__.py` under `REGISTRY` and add its `type` to `SOURCE_TYPES` in `config.py` and validation. Use `fetcher.get(url)` so robots.txt and rate limits apply. Tests in `tests/` show how to fake the network with `FakeNet`.
