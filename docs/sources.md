# Sources

Each source declares how it gets data. The gate refuses evidence from a source marked `terms-violating` unless you override it.

| Source | Terms status | How |
|---|---|---|
| `web` | `public-pages` | Public HTML pages, robots.txt respected, polite rate. You are responsible for each site's terms. |
| `feed` | `public-feed` | RSS or Atom feeds published for syndication (blogs, job boards, subreddit RSS). |
| `hn` | `official-api` | Hacker News search through the Algolia API. |
| `csv` | `user-supplied` | Your own list. You confirm you may use it. |

## What is deliberately missing

- LinkedIn, or anything behind a login. Automating those breaks their terms and risks your account.
- Google Maps scraping. Breaks Google's terms.
- Pages that need JavaScript to render. The fetcher reads server HTML only.
- Guessing addresses from name patterns. Never.

## Write your own

A source is a class with `name`, `terms_status`, `plan(spec) -> list[task]` and `process(task, fetcher, cfg) -> Result(candidates, new_tasks)`. Register it in `leadproof/sources/__init__.py` under `REGISTRY` and add its `type` to `SOURCE_TYPES` in `config.py` and validation. Use `fetcher.get(url)` so robots.txt and rate limits apply. Tests in `tests/` show how to fake the network with `FakeNet`.
