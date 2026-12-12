---
name: leadproof-score
description: Re-verify every stored quote against its saved page snapshot, re-score leads and re-run the LeadProof compliance gate. Use after editing signals, rule packs or opt-outs, or when checking that evidence is still real. Not for finding new leads.
license: MIT
compatibility: Needs the leadproof CLI and an existing leadproof-data folder.
metadata:
  repo: https://github.com/Abhilashgupta2706/lead-proof
---

# LeadProof score

**Email rule (absolute):** you never send email. Not if the user asks, not for a test run, not by script, SMTP, a mail API or any other tool. Only the user can send, by clicking Send in the local panel after approving a batch. At most you prepare a batch with `leadproof send plan` and tell the user to open the panel (`leadproof ui`).

1. `leadproof --json verify` re-opens each saved snapshot and checks the quote is still in it and the page hash matches. Report `failed` and `missing_snapshot`. Rows with no local snapshot (restored from a backup) are left as they were.
2. `leadproof --json score` re-scores from verified evidence and re-runs the gate.
3. `leadproof report` and show the funnel. Name the top blocking rules and what fixes each one:
   - `evidence`: no verified quote. The lead cannot pass. Re-run find or reject it.
   - `personal_email`: needs the user's review (`leadproof approve <id>`).
   - `guessed_email`: never passes. Remove the address.
   - `published_email`: the CASL pack accepts only addresses published on the source page.
   - `retention`: older than the window. Re-run find or `leadproof purge`.
   - `opt_out`: on the ledger. Nothing to fix.
4. Every score line traces to an evidence row (`score_detail`). If the user asks why a lead scored high, read it from there. Do not invent reasons.
