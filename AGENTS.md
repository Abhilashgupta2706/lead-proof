# AGENTS.md

Guidance for coding agents working on this repo.

- Python package in `src/leadproof/`, tests in `tests/`, skills in `skills/`, mode files in `modes/`, docs in `docs/`.
- Run `python -m pytest -q` before finishing. Node 22 enables the JavaScript parity and browser-panel tests.
- `Panel.html` and `modes/github-pages/dist/` are generated from `src/leadproof/panel/index.html`. Edit the source, then run the two `build.py` scripts.
- The gate exists in Python (`compliance.py`) and JavaScript (`modes/google-apps-script/Lib.gs`). Keep them in step; `tests/test_appsscript_parity.py` enforces it.
- Never add a way to disable the gate, lift an opt-out outside `Store.reconsent`, or send messages.
- Never put real personal data or secrets in files, tests or logs. Fixtures use `.example` domains.
- Standard library first. Runtime dependencies are PyYAML and openpyxl only.
- Docs are plain and honest: say what was not tested.


## Email: agents never send (hard rule)

Never send email, even if the user asks, even for a test, even to themselves. Do not run SMTP code, call a mail API or write a script that does. Sending exists only as a human click on the Send tab of the local panel, after the user approved an exact batch there. You may prepare a batch (`leadproof send plan`) and tell the user to open `leadproof ui`. If asked to send, decline and say why. Tests in `tests/test_send_ui_only.py` enforce that no other route exists.
