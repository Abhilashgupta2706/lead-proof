# Sources

Each source declares how it gets data. The gate refuses evidence from a source marked `terms-violating` unless you override it.

| Source | Terms status | How |
|---|---|---|
| `osm` | `open-data` | Free, no key. Businesses from OpenStreetMap, with or without a website tag. Those with a website are read like any page; those without become prospects (listing only, no evidence) (Nominatim finds the place, Overpass lists businesses by tag). Each business website is then read like a `web` page. |
| `hn` | `official-api` | Free, no key. Stated needs from the newest monthly Hacker News threads by the `whoishiring` account. See below. |
| `search` | `public-pages` | Optional, needs a paid search API key. If the key is missing the source is skipped and the run continues with the others. Each result page is fetched like a `web` page. |
| `web` | `public-pages` | Optional. Hand-picked public HTML pages or a sitemap, robots.txt respected, polite rate. You are responsible for each site's terms. |
| `csv` | `user-supplied` | Optional. Your own list. You confirm you may use it. |

RSS/Atom feed sources were removed: they found no usable leads. A narrower Hacker News source came back in 2.1.0 (below), with the same warning: expect few leads.

## The osm source

The map search (Overpass) goes through a list of public servers, tried in order with a retry round. Defaults: `overpass.openstreetmap.fr` (OpenStreetMap France; its wiki says up to about 1,000 queries a day per project and asks heavy users to add a contact address; its wiki also says it stopped once in 2022, so LeadProof rejects an answer whose data is older than 14 days), `overpass.private.coffee`, then `overpass-api.de` (the community server, whose policy discourages heavy or commercial use, and which is often at capacity, so it is last). Override with `overpass_servers: ["https://host/api/interpreter"]` in the osm source; https only. If every server fails the run says so in `notice`; rerun later with `--refetch`. `leadproof run` prints progress on stderr; add `--quiet` to silence it.

`{type: osm, places: ["Pune, India"], tags: ["amenity=dentist", "amenity=clinic"], max_results: 50}`. OSM only supplies a name, a website and sometimes a public email. It tells you nothing about need, so a lead exists only if the business website contains a verbatim quote for one of your signals. Expect many pages with no evidence: that is the filter working, not a bug. Only entries that carry a `website` tag are used.

Policies followed: Nominatim at most one request a second with LeadProof's own User-Agent (no personal data) and one lookup per place; Overpass sequential light queries with a 25 second timeout and a result limit. Do not point this at many places in one run. Data is ODbL: credit "OpenStreetMap contributors" if you republish it. Not tested live from this repository (tests use a fake network).

## The hn source

`{type: hn, threads: ["Seeking freelancer"], keywords: ["cto", "architect"], first_line_contains: ["seeking freelancer"], days: 70, max_threads: 2, max_results: 100}`. It finds the newest threads posted by the `whoishiring` account whose title contains each `threads` word, then reads their top-level comments through the official API (`hn.algolia.com/api/v1`, no key). `keywords` limit the comments asked for (one request per keyword); leave empty for the newest comments. `first_line_contains` keeps only comments whose first line has one of the words, because the "Seeking freelancer?" thread also holds freelancers offering work.

The comment text is the page: your `signals` must match it and the quote is checked verbatim against it. A comment is kept only if it shows the poster's business website or an address on a business domain. A free-mail address alone, a reply, or a comment with an excluded word is dropped. The address shown in a comment is personal data: the compliance gate and the opt-out ledger apply to it like any other. The poster published it to be contacted about that work; a German recipient is covered by stricter rules than other countries, so check your region packs. Hacker News's API terms and the thread rules were not re-read for this change. In a December 2026 test of the "Who is hiring" thread about 8% of comments gave a usable lead; "Seeking freelancer?" was not measured separately. Checked on a laptop on 20 Dec 2026: the "Seeking freelancer?" thread has not been posted since October 2025, so that title returns nothing (the run says what to do). "Who is hiring?" is for job posts and forbids service pitches. Treat this source as a tool for your own threads, not a free lead supply. Not tested live from this repository.

## Running with or without a search key

`leadproof run --search free` runs only sources that need no key (`osm`, `hn`, `web`, `csv`). `--search key` also runs `search` sources and stops with an error, before anything is fetched or saved, if the key is missing. `--search auto` (default) runs `search` only when a key is set. The panel's Home shows the same three choices under "Where to look".

## The search source

The key is optional. With it, `search` runs next to `osm`; without it `search` sources are skipped and `leadproof doctor` says so. Put the key in `.env`, never in the config.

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
