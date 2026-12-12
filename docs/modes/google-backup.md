# Mode 2: Google backup

A switch on mode 1. `leadproof backup push` writes a copy of leads, evidence and the opt-out ledger into a Google Sheet in **your** Google account. The Sheet is a copy, not the live database. You use **your own** OAuth client, so nothing runs under anyone else's name.

Status: tested against a fake Sheets API. Not yet run against live Google. Google's consoles change names often; follow the current screens.

## One-time setup

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project (any name).
2. Enable the **Google Sheets API** for it.
3. Configure the OAuth consent screen (called Google Auth Platform in newer consoles): user type External, an app name, your email as support contact.
4. Add the scope `https://www.googleapis.com/auth/drive.file`. This scope only reaches files your app creates or opens, which is why a Sheet created by LeadProof is visible to it and nothing else in your Drive is.
5. **Publish the app to Production.** In Testing mode Google expires refresh tokens after 7 days and backups would silently stop. You will see "Google hasn't verified this app" when you sign in; for your own app, choose Advanced, then continue.
6. Create credentials: OAuth client ID. Choose **Desktop app** if you only use the CLI. If you also want the [static panel](github-pages-actions.md), create a **Web application** client instead, add `http://127.0.0.1:8765` as an authorised redirect URI and your panel address as an authorised JavaScript origin, and sign in with `--port 8765`.
7. Put the id and secret in `.env`:
   ```
   GOOGLE_CLIENT_ID=...apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=...
   ```
8. Sign in and push:
   ```bash
   leadproof backup login            # add --port 8765 for a Web client
   leadproof backup push
   ```
   It prints the Sheet URL. Set `google.backup: true` in the config to push after every run.

## Restore or merge

```bash
leadproof backup pull            # preview
leadproof backup pull --apply
```

This uses the same import rules as files: newer wins per field, opt-outs are a union applied last. `pull` trusts the evidence flags in your own Sheet.

## What can go wrong

| Symptom | Cause | Fix |
|---|---|---|
| `invalid_grant` | App still in Testing, or the token was revoked | Publish to Production, run `leadproof backup login` again |
| `403` from Sheets | API not enabled, or the Sheet was not created by this client | Enable the Sheets API. Let LeadProof create the Sheet; a Sheet you made by hand is invisible to `drive.file` |
| Cells show `'=...` | Neutralised formula text | Intended. See [export-import](../export-import.md) |
| Backup stops quietly | Token expired and `google.backup` errors only print to stderr | Run `leadproof status`; the stale banner shows after 48 hours |

## Not covered

Service-account auth and a shared Sheet for teams. Teams need a database with real logins; this tool does not try.
