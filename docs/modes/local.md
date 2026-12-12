# Mode 1: on my computer

The default. One SQLite file, no account, no login, no telemetry.

```bash
pip install git+https://github.com/Abhilashgupta2706/lead-proof
mkdir my-leads && cd my-leads && leadproof init
leadproof doctor && leadproof run
leadproof ui
```

## Where things are

```
my-leads/
  leadproof.config.yaml     config (no secrets)
  .env                      secrets, mode 600, git-ignored
  leadproof-data/
    leadproof.db            leads, evidence, opt-outs, drafts, provenance
    snapshots/<hash>.txt    saved page text used to re-verify quotes
    exports/                your exports (contain personal data)
```

## Back up

Copy `leadproof-data/` while no run is active, or use `leadproof export`, or switch on [Google backup](google-backup.md). A backup is personal data too.

## Schedule it

Cron (Linux, macOS):

```
17 */6 * * *  cd /path/to/my-leads && leadproof run --no-notify >> run.log 2>&1
```

Windows: Task Scheduler running `leadproof run` in that folder. Add `leadproof status --fail-if-stale` to a second job to catch a silent stop.

## Phone access (optional)

The panel binds to `127.0.0.1` by default and needs the one-time token URL that `leadproof ui` prints.

- `leadproof ui --lan` listens on your network. It refuses to start without `LEADPROOF_PANEL_PIN` (6 or more characters), rate-limits PIN attempts, and uses plain HTTP, so use it only on a network you trust. Browsers will not install it as an app or use passkeys over plain HTTP.
- For HTTPS from anywhere, put your own tunnel in front of `127.0.0.1:4545`. Cloudflare Tunnel with Cloudflare Access is a common choice; Tailscale works but its free Personal plan is for non-commercial use, so check its terms. Tunnels are not set up by LeadProof and were not tested. Keep the PIN or an access policy in front of it.
- Or use [Google-only mode](google-apps-script.md), which needs none of this.
