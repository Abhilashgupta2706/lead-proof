# Contributing

Thanks for helping. This project is small and wants to stay that way.

## Ground rules

- The compliance gate stays on by default and has no off switch. Changes that weaken it are declined.
- No terms-violating sources. No LinkedIn automation, no logged-in scraping.
- No real people's data in tests, fixtures, issues or screenshots. Use invented data on `.example` domains.
- No telemetry.
- Rule packs must cite a primary source, carry a `reviewed` date and stay marked `not_legal_advice`.

## Set up

```bash
git clone https://github.com/Abhilashgupta2706/lead-proof && cd leadproof
pip install -e ".[dev]"
python -m pytest -q
```

Node 22 is needed for the Apps Script and browser-panel tests (they are skipped without it). If you change `src/leadproof/panel/index.html`, run `python modes/google-apps-script/build.py` and commit `Panel.html`; CI fails otherwise. If you change gate logic in Python, change `modes/google-apps-script/Lib.gs` too. The parity tests tell you when they differ.

## Pull requests

- One change per PR, with a test.
- Sign off your commits (`git commit -s`). This is the Developer Certificate of Origin, not a CLA; you keep your copyright and license your work under the MIT licence.
- Say what you tested and what you could not.
- Update the docs and `CHANGELOG.md`.

## Results reports

The most useful contribution right now is real numbers: run `leadproof report` on your niche and open a "Results report" issue with the funnel, your signal types and what failed. No lead data.
