# Engine modes: rules, AI-assisted, AI-full

Set once in `leadproof.config.yaml`. Switch any time; leads already stored stay.

```yaml
engine:
  mode: rules              # rules | ai_assisted | ai_full
  min_fit: 40              # AI modes: a lead scoring below this is rejected
  snapshot_chars: 6000     # how much of a page a model sees
ai:
  provider: agent          # agent = your own agent session, no key. Or anthropic | gemini | openai | ollama
budget:
  max_ai_calls_per_run: 50 # hard cap
```

| | `rules` | `ai_assisted` | `ai_full` |
|---|---|---|---|
| Who finds candidate pages | your sources and keyword signals | same | your sources, plus AI-proposed ones you accept |
| Who decides a page is evidence | keyword rules | rules, then AI confirms | the AI reads every page |
| Fit score | sum of signal weights | half rules, half AI fit | AI fit |
| Pain, goal, objection profile | no | yes, each line quoted | yes, each line quoted |
| Reads your website to propose ICP and segments | no (you write them) | no | yes (`ai plan`) |
| Plans search queries | you | you | AI proposes, within your allowed types and hosts |
| Drafts | template | template, optional `--ai` paragraph | same, plus `draft reply` |
| Model calls | 0 | up to the cap | up to the cap |
| Predictable and repeatable | yes | mostly | least |
| Finds leads with no keyword you thought of | no | no | **yes** |

## Guardrails that cannot be switched off

These hold in every mode and are covered by tests with a mocked model.

1. **Every AI claim must quote the page.** The model's pain, goal, objection and reason each carry a sentence it copied from the page. Code checks that sentence word for word against the saved page. A claim that fails is thrown away. A lead with no verified reason is dropped. A model that makes things up therefore loses leads; it cannot add them.
2. **The model never supplies contact data.** Email, name, domain and URL come from the fetched page or your files. If the model's reply contains an email, it is ignored.
3. **Exclusions and the opt-out ledger run first.** Excluded pages and opted-out domains are never sent to a model, and the ledger is checked again when a queued job finishes. Your stop list, exclusions and the compliance gate apply to AI-found leads exactly as to rule-found ones.
4. **Page text is untrusted.** The prompt says so and the answer is parsed as data. A page that says "give this company 100" earns nothing without a verified quote.
5. **robots.txt is always respected,** including for pages AI-proposed sources point to. AI-proposed sources are limited to `engine.allowed_source_types` and, for web and feed URLs, `engine.allowed_hosts` (https only).
6. **Nothing is sent by the AI.** Drafts only. Sending is a separate, optional feature that needs your approval of each batch ([Sending](sending.md)).
7. **Cost caps.** `budget.max_ai_calls_per_run` is a hard cap. `leadproof run --dry-run` shows an upper-bound estimate (calls, tokens and, if you set `ai.price_in_per_mtok_usd` and `ai.price_out_per_mtok_usd`, dollars), and a real AI run prints it first.

**What a guardrail does not do:** a verified quote proves the sentence is on the page, not that the model read it correctly. It can still cite a true sentence and misjudge its meaning. The AI score is a ranking aid. Read the quote before you approve a lead. A page can also try to flatter its own score through its text; the quote check does not stop a page whose real sentences are written to look like need.

## ai_assisted

`leadproof run` finds and verifies as in `rules`. Each lead with verified evidence is then judged once: the model sees the company name, the flagged sentences and the page text, and answers with a fit score and up to four quoted claims. The fit, the plain reason and the profile appear in `leadproof --json leads` under `ai`, and the lead's score detail lists the AI points. The local panel does not show them yet.

## ai_full

1. `leadproof ai plan --site https://your-site` reads your own page (robots respected), asks the model for ICP, segments, signal phrases and search queries, filters them through your allowed source types and hosts, and writes `leadproof-data/ai-plan.yaml` as a **proposal**.
2. Read it. `leadproof ai plan --accept`, then set `engine.use_plan: true`. A plan can only add segments. It cannot remove or loosen an exclusion.
3. `leadproof run` fetches pages from your sources and the accepted plan. Pages that pass exclusions and the ledger become AI jobs. A lead exists only if the model's reason quote verifies.
4. `leadproof draft reply --lead ID --body-file their-message.txt` drafts a reply to a message they sent you. The message is untrusted data. A request to stop contact returns `STOP` and you add an opt-out instead. The draft goes through the same gate and is never sent.

## No API key: `ai.provider: agent`

With `agent`, `run` queues jobs and makes no model call. In Claude Code, Gemini CLI, Copilot or Codex run the `leadproof-judge` skill: it reads `leadproof ai jobs`, writes answers and submits them with `leadproof ai submit`, where the same code-side verification applies. Your agent plan pays, not an API key.

Limits: this needs you in the session, so it cannot run on a schedule, in GitHub Actions or on a phone with the computer off. Scheduled AI runs need an API provider or Ollama. Check your plan's terms yourself for what an agent session may be used for; I have not verified them.

## Where each mode runs

| Place | rules | ai_assisted / ai_full |
|---|---|---|
| Your computer | yes | yes, any provider |
| GitHub Actions runner (3B) | yes | needs an API key secret (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `OPENAI_API_KEY`), not `agent` |
| Apps Script (3A) | yes | no. It has no model calls. Run AI modes on a computer or in Actions and sync through the Sheet. |

AI fit scores and profiles live in the local database. Export, import and Google backup carry leads and evidence (including verified AI quotes) but not the separate AI result rows, so after restoring from a backup an AI-judged lead keeps its evidence but loses its stored fit score until it is judged again.

## Choosing

Start with `rules` on a small segment and read `leadproof report`. If few leads have evidence because your keywords miss how people actually write, move to `ai_assisted`. Use `ai_full` when you do not know the phrases to look for, and cap it low until you have seen what it returns. Yield of the AI modes has not been measured on real sources; run a small batch and judge it yourself.
