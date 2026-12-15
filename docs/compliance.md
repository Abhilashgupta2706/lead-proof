# Compliance gate and legal notes

**Not legal advice.** The rule packs are an engineering summary written on 12 Dec 2026 to give the tool sensible defaults. None has been checked by a lawyer. Laws change, differ by country and state, and depend on who you are and what you send. Read the sources linked in each pack, and get advice before you contact people at scale.

## What the gate checks

Run on every lead after every run, and again before any draft is saved. Result: pass (channel `email` or `public-post`) or blocked with each rule named.

| Rule | Blocks when |
|---|---|
| `opt_out` | The address or its domain is on the opt-out ledger, or the lead is suppressed. |
| `evidence` | No verified quote with a source URL. |
| `source_terms` | Evidence came from a source marked `terms-violating` and you did not allow it. |
| `guessed_email` | The address origin is `guess`. Always blocked. |
| `email_origin` | An address with no recorded origin. |
| `published_email` | A pack (CASL) accepts only addresses published on the source page. An address that comes from a map listing is `provided` until the business's own page shows it. |
| `personal_email` | A named personal address under policy `block`, or under `review` and you have not approved the lead. Role addresses (`info@`, `sales@`) are exempt. |
| `retention` | The lead is older than the shortest retention window across your packs and `retention_days`. |

Draft checks add: quote present word for word, source URL present when disclosure is required, opt-out line present exactly, postal address present when required, sender named, subject not starting with `re:`, `fwd:` or `fw:`, and a published address exists (a lead reachable only through a public post gets no email draft).

The gate has no off switch. You can choose looser packs. You cannot skip the checks.

## Packs

The strictest setting of each rule across the packs in force wins. With `region_auto` on (default) a lead's country adds its pack.

| Pack | For | Notes |
|---|---|---|
| `strict` | Default baseline | Evidence, opt-out line, postal address, source disclosure, sender identity, named personal addresses need review. Retention 90 days. |
| `can-spam` | United States | No prior consent for B2B commercial email, but truthful header and subject, a clear opt-out honoured within 10 business days, and a physical postal address. It also bars harvesting from sites that forbid it and guessing addresses. [FTC guide](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business). |
| `casl` | Canada | Consent is required. Implied consent can cover a conspicuously published address with no no-spam statement, when the message relates to the person's role. Must identify the sender, give contact details and a working unsubscribe honoured within 10 business days. The pack accepts only published addresses. [CRTC](https://crtc.gc.ca/eng/internet/anti.htm). |
| `gdpr` | EU, EEA, UK | Named contacts are personal data. Needs a lawful basis (usually legitimate interest, which needs a written balancing test), a notice of where you got the data (Article 14, within a month), and honouring objection and erasure. Rules for email to company addresses versus sole traders differ by country, and UK PECR differs from the EU. [Art. 14](https://gdpr-info.eu/art-14-gdpr/), [ICO](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/). |
| `dpdp` | India | **Unverified.** The Digital Personal Data Protection Act 2023 centres on consent and notice, and carves out some publicly available data. How the Act and its Rules treat B2B contact data was not checked line by line. The pack applies cautious settings. Read the Act. [MeitY](https://www.meity.gov.in/data-protection-framework). |

Each pack file in `src/leadproof/rules/` carries `reviewed`, `not_legal_advice: true`, `verified_against_primary_text: false` and its sources. Edit or add packs by changing those YAML files; the Apps Script and browser panels mirror them in `Lib.gs`, and a test fails if they drift.

## Evidence is not consent

A quote proves why someone is relevant. It does not give you permission to email them. Do not read a passing gate as permission.

## Your duties as the person running it

- You are the data controller (or equivalent) for the leads you collect. The project hosts nothing and sees nothing.
- Tell people where you found their details when the law or your pack requires it. The default draft does.
- Honour opt-outs fast. `leadproof optout add <email or domain>` suppresses immediately. Replies saying stop must go there.
- Keep data only as long as you need it. Use `purge` and `erase`.
- Check each source site's terms. robots.txt is a courtesy signal, not a legal clearance.
- Keep exports private. They contain personal data.
- If you are an employee or contractor, check your own contract about side work, conflicts and non-solicitation before you contact anyone.

## Questions to put to a lawyer

Your role under GDPR or DPDP when you run this yourself; whether B2B cold email to named people is allowed in each country you target; how long you may keep data; what a valid legitimate-interest assessment looks like for your case.
