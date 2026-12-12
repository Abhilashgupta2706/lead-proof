---
name: leadproof-export
description: Export LeadProof leads, evidence and opt-outs to xlsx or CSV, import an edited file back with a preview, back up to the user's own Google Sheet, or restore. Use when moving data between machines or modes, or editing leads in a spreadsheet.
license: MIT
compatibility: Needs the leadproof CLI. Google backup needs the user's own OAuth client in .env.
metadata:
  repo: https://github.com/Abhilashgupta2706/lead-proof
---

# LeadProof export and import

**Email rule (absolute):** you never send email. Not if the user asks, not for a test run, not by script, SMTP, a mail API or any other tool. Only the user can send, by clicking Send in the local panel after approving a batch. At most you prepare a batch with `leadproof send plan` and tell the user to open the panel (`leadproof ui`).

## Export
`leadproof export --format xlsx` (or `--format csv`, which writes three files). The file contains personal data. Tell the user to keep it somewhere private and delete it when done. The tool sets file mode 600 but cannot encrypt the file; suggest disk encryption or an encrypted archive.

## Import (always preview first)
1. `leadproof import <file>`. It prints a preview and applies nothing: new leads, field-by-field changes (newer wins), rejected rows, fixed rows, possible duplicates, new opt-outs, warnings.
2. Show the preview. If rows were rejected, offer `--errors-out errors.csv` and explain each reason.
3. Only after the user agrees: `leadproof import <file> --apply`.
4. Opt-outs are a union applied last. An old file cannot bring back someone who opted out. If the file has no opt-out sheet, repeat the warning.
5. Use `--trust-evidence` only for the user's own backups of their own data. Without it, imported evidence stays unverified until its snapshot is found locally.
6. Files from a newer schema are refused. Files with no `schema_version` are refused.

## Google backup
- First time: user fills `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in `.env` (see `docs/modes/google-backup.md`), then `leadproof backup login`.
- `leadproof backup push` writes a copy to their own Sheet. `leadproof backup pull` previews a restore; add `--apply` to apply.
- If login fails with `invalid_grant`, the OAuth app is probably in Testing mode, where refresh tokens expire after 7 days. Tell the user to publish the app to Production and sign in again.

## Never
- Never paste exported rows into the chat unless the user asks you to look at specific rows.
- Never lift an opt-out. Only `leadproof optout reconsent` does that, with a written reason from the user.
