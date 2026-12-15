# Getting started

New here? The [Setup checklist](setup-checklist.md) lists every step you must do and every setting you may change.

This takes about ten minutes. You need Python 3.10 or newer and a folder to keep your data in.

## 1. Install

```bash
pip install git+https://github.com/Abhilashgupta2706/lead-proof
leadproof --version
```

## 2. Make a working folder

```bash
mkdir my-leads && cd my-leads
leadproof init
```

This writes three things: `leadproof.config.yaml` (what you sell, who buys, where to look), `.env` (secrets, mode 600) and `.gitignore` lines for `.env`, `leadproof-data/`, spreadsheets and exports. If you use Claude Code, run `/leadproof-setup` instead and answer its questions; it writes the same files.

Do not put this folder in a public repository. Your config holds your postal address and your offer.

## 3. Edit the config

The three parts that matter most:

1. `signals`: phrases a real person would write that mean "this lead has the problem I solve". Example: `"looking for a web developer"`. Vague keywords give vague evidence.
2. `sources`: where to look. `osm` (free, no key) lists businesses in a place you name (those without a website are kept as prospects with no evidence), for example `{type: osm, places: ["Pune, India"], tags: ["amenity=dentist"]}`. `search` (optional) needs a Brave or SerpApi key in `.env` and is skipped without one. `web` takes URLs you chose by hand. See [Sources](sources.md). Also consider `signals_builtin: [phone-only-booking, outdated-site]` for ready-made cues from a business's own site.
3. `offer` and `compliance`: your name, company and postal address, and the rule packs for the countries you contact. Drafts are blocked until these are filled in.

Full list of keys: [config-reference.md](config-reference.md).

## 4. Check and preview

```bash
leadproof doctor            # config problems, missing keys, packs in use
leadproof run --dry-run     # lists what would be fetched; fetches nothing
```

## 5. Run

```bash
leadproof run
leadproof report            # measured funnel: found, evidenced, contactable, passed the gate
leadproof leads --status gated --limit 10
```

Each lead shows its quote and source URL. If the funnel shows few evidenced leads, your signals or sources are weak. That is information, not a failure of the tool.

## 6. Review, draft, export

```bash
leadproof ui                            # local panel: read, approve, reject, opt out
leadproof approve <lead-id>             # you reviewed it (needed for named personal addresses)
leadproof draft generate                # template drafts that pass the gate
leadproof export --format xlsx          # leads, evidence and the opt-out ledger
```

By default LeadProof never sends. Copy a ready draft into your own mail account. If you want it to send for you, see [Sending](sending.md): off by default; either you click Send on each batch (`sending.mode: manual`), or you opt in to `sending.mode: auto` and arm it in the panel for a limited time. Honour replies that say stop with `leadproof optout add someone@example.com`.

## 7. Keep it tidy

- `leadproof purge` deletes leads older than `compliance.retention_days`.
- `leadproof erase <lead-id>` erases one person's data and keeps only an opt-out hash.
- `leadproof status` shows the last successful run. A stale run means your runner stopped.

## Next

Phone access or running without a computer: [modes](modes/overview.md). Telegram approve and reject buttons: [telegram.md](telegram.md).
