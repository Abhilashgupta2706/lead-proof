# AGENTS.md

Guidance for coding agents working on this repo.

- Python package in `src/leadproof/`, tests in `tests/`, skills in `skills/`, mode files in `modes/`, docs in `docs/`.
- Run `python -m pytest -q` before finishing. Node 22 enables the JavaScript parity and browser-panel tests.
- `Panel.html` and `modes/github-pages/dist/` are generated from `src/leadproof/panel/index.html`. Edit the source, then run the two `build.py` scripts.
- The gate exists in Python (`compliance.py`) and JavaScript (`modes/google-apps-script/Lib.gs`). Keep them in step; `tests/test_appsscript_parity.py` enforces it.
- Never add a way to disable the gate or lift an opt-out outside `Store.reconsent`. The one sanctioned waiver is the owner's per-lead 'use anyway' (`Store.set_manual_use`, called only by the panel route after a person's click): it waives only the verified-quote rule, is tied to the address chosen, and every other rule still applies. Agents never call that route or write `manual_use`. The only sending routes are the ones in the email section below; do not add another.
- Never put real personal data or secrets in files, tests or logs. Fixtures use `.example` domains.
- Standard library first. Runtime dependencies are PyYAML and openpyxl only.
- Docs are plain and honest: say what was not tested.


## Email: agents never send (hard rule)

Never send email, even if the user asks, even for a test, even to themselves. Do not run SMTP code, call a mail API or write a script that does. The product has two sending routes, both for the product's user, never for an agent: (1) the default, `sending.mode: manual`, where a human clicks Send on the Send tab of the local panel after approving an exact batch; (2) opt-in `sending.mode: auto`, where a person sets that mode in their own config AND arms it in the panel for a limited time, after which a scheduler running `leadproof send auto` sends only to leads a person approved, with the gate and opt-out ledger re-checked per message, the window, daily cap and kill switch applied. Agents must never arm, run `send auto`, set `sending.mode: auto` or `sending.enabled: true` on anyone's behalf. You may prepare a batch (`leadproof send plan`) and tell the user to open `leadproof ui`. If asked to send, decline and say why. Tests use the loopback fake SMTP server only. `tests/test_send_ui_only.py` and `tests/test_send_auto.py` enforce that no other route exists.

- The panel can run commands (`src/leadproof/jobs.py`, allow-list by command and action). Never add a command or action to `REGISTRY` that sends mail, arms or disarms sending, lifts an opt-out, or signs in. `jobs.py` must not import any send code; `tests/test_jobs.py` and `tests/test_send_ui_only.py` enforce this.
- Agents never call the panel's `/api/jobs`, `/api/reset/*` or `/api/inbox/*` routes or start `leadproof ui` to do so: Start fresh and the inbox buttons are for a person's click.
