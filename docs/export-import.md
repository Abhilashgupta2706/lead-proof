# Export and import

Works the same in every mode. Formats: xlsx and CSV.

```bash
leadproof export --format xlsx --out exports/leads.xlsx
leadproof export --format csv  --out exports/leads.csv     # also writes leads.evidence.csv and leads.optouts.csv
leadproof import exports/leads.xlsx                        # preview only
leadproof import exports/leads.xlsx --apply
```

Files are written with mode 600 and a "contains personal data" banner. They are not encrypted. Use disk encryption or an encrypted archive if the file leaves your machine.

## File contents

Sheets or files: `leads`, `evidence`, `optouts`, plus `meta` (xlsx) with `schema_version`. CSV rows carry a `schema_version` column. Columns are fixed in `leadproof/exchange.py`.

## Identity and matching

Every lead gets a random 32-character id the first time it is seen. On import a row matches, in order:

1. its id (or an id in the alias table, so a merged lead's old id cannot come back as a duplicate),
2. its normalised email,
3. its domain, only if neither side has an email.

Same domain but a different email is a different person: it is imported as new and listed under "possible duplicates". Nothing is merged silently.

## Newer wins, field by field

Each lead keeps a timestamp per field (`fields_updated`). For a matched lead, an incoming value replaces the local one only if its timestamp is newer, or the local field is empty. The preview shows every change as `field: old -> new`. Nothing is applied until you pass `--apply`.

## Opt-outs

A permanent union. Incoming entries are added, local ones are never removed, and after everything else is applied the ledger is applied again to suppress any matching lead. A file with no opt-out sheet gives a loud warning. Lifting an opt-out happens only through `leadproof optout reconsent <value> --reason "..."` (written reason, logged). An import or a scrape can never do it. Ledger entries are SHA-256 hashes of `email:<address>` or `domain:<domain>`, identical across Python, Apps Script and the browser panel.

## Evidence on import

Imported evidence is not trusted. It stays `verified = 0` unless its snapshot exists locally, or you pass `--trust-evidence` (use only for your own backups). `leadproof backup pull` trusts by default because it reads your own Sheet.

## Validation

Every row is checked. Rejected rows (bad email, non-http(s) url, no email, domain, company or url) are listed with their line number; `--errors-out errors.csv` writes them. Fixed rows are listed too: unknown status becomes `new`, unknown email origin becomes `provided` or `none`, text is truncated (notes 2000, quotes 600, other fields 300 characters), non-numeric score becomes 0.

## Schema version

Files from a newer schema are refused. Files with no version are refused. Older versions would be migrated forward (no older version exists yet).

## Spreadsheet formula injection

Scraped text can start with `=`, `+`, `-` or `@` and become a live formula in Excel or Sheets. On write, LeadProof prefixes such cells with `'` and stores them as text. On read it removes that one quote, only when the next character is a formula character. Google writes use raw input mode too. Tests include `=HYPERLINK` payloads.
