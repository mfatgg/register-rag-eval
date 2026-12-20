# register-rag-eval: day 4 (2026-12-17, 10:45 CET)

Scope (the plan section 6, second half of days 3–4): the **answer stage** on top of the day-3 retrieval. Graded on the 38 Victron questions; bars B1–B5 in `day2.md` unchanged. Nothing is published.

Decisions in force: answer model = an API model (2026-12-17); local embeddings; corpus = Victron xlsx as text; Victron-only until the vendor PDF.

**State (updated 2026-12-18): built, tested with a stub model, and run for real.** The paid runs (Haiku 5.5 × 3, Sonnet 5.5 × 1) ran on 2026-12-18 through my `ant auth login` sign-in. Results and bar verdicts are in section 3b. The original stub-only state was: no paid call, because no credential was set in the session.

## 1. What was built
| File | What it does |
|---|---|
| `answer.py` | Reads the day-3 retrieval output (`work/day3/retrieval.jsonl`, top 10 per question) and gives the **top 5** chunks (ids and texts) to one model. The model must return a typed `RegisterAnswer` (`not_found`, `address`, `type`, `scale`, `unit`, `cited_chunks`) through **Pydantic AI** with `NativeOutput`, i.e. Anthropic structured outputs (`output_config.format`, a JSON schema). An output validator checks the answer; on a failure the model gets **one retry** with the reasons. A second failure is written as an abstention with an `error` field. Writes answer lines for `grade.py` (`answer`: null when `not_found`), plus `retrieved` (top 5), `cited`, tokens, requests, seconds and `cost_usd` |
| `answer.py` `MODELS` | one row per configuration: `stub`, `haiku` (`claude-haiku-5-5`), `sonnet` (`claude-sonnet-5-5`), each with price and a cost cap per run. The model call is the one function `answer_question()`, so a local model is one more row |
| `requirements-day4.txt` | the day-3 pins plus 14 new ones (`pydantic-ai-slim` 2.82.0, `anthropic` 2.22.0, `pydantic` 2.14.4, …) |
| `tests/test_answer.py` | 19 tests: validation rules, answer-line mapping and cost, the stub, the retry path (bad citation, broken JSON, gives up after one retry), the cost cap, and the stub run end to end through `grade.py` (synthetic chunks, and the real day-3 retrieval when `work/` exists). Runs in the venv; under the system `python3` the module is skipped |

**Validator rules:**
- if `not_found` is false, the answer needs an address in 0..65535, a type, a scale and a unit (an empty string is allowed for the unit);
- it must cite at least one chunk, and every cited id must be one of the 5 it was given.

**Prompt:** fixed before any run.
- The instructions give the column header of the "Field list" sheet verbatim, because the chunks after the first one carry no header.
- They also say: match service and quantity, copy address, type and Scalefactor as written (no inverting), and `not_found` when no row matches.
- **Caveat:** the header in the prompt already does part of what the day-5 "header in every chunk" improvement does. Day 5 must be measured against this baseline, not against a header-less one.

**Request shape:** checked offline. A mock HTTP transport captured the body Pydantic AI would send; nothing left the machine.
- Both rows send `model`, `max_tokens` 4000, `output_config: {effort: "low", format: json_schema}`, `system`, `messages` and `stream`.
- They send no `temperature`, no `tool_choice` and no `thinking`, so the model default applies: adaptive thinking.
- Using `NativeOutput` instead of a forced output tool matters: Sonnet 5.5 rejects a forced `tool_choice`.

**Pydantic AI side effects (found and switched off):**
- Version 2.82 prints a banner on the first run.
- It announces a **daily version check**, an HTTP request to `info.pydantic.dev`, from the next run on.
- `answer.py` sets `PYDANTIC_AI_NO_BANNER` and `PYDANTIC_AI_NO_VERSION_CHECK` before any run, so no check was ever sent.
- The first stub run created `~/.cache/pydantic-ai/` (its announcement record).

## 2. Model choice and expected cost (written before any paid run)
Prices: Anthropic first-party list prices from the `claude-api` skill's model table (cached 2026-11-03; not re-checked on the live pricing page today).

| Row | Model id | USD per MTok in / out | Why |
|---|---|---|---|
| A (default) | `claude-haiku-5-5` | 0.10 / 0.50 (prompts ≤ 100K tokens) | cheapest current Claude model; the task is "find the row, copy four cells", which should not need a large model |
| B (stronger) | `claude-sonnet-5-5` | 2.00 / 10.00 | the next tier, to see whether model size changes confident-wrong |

Both rows run at effort `low` with adaptive thinking (the default; Haiku 5.5's default effort is `medium`).

**Estimate per question.**
- Input: prompt 4,317 characters on average (max 4,356), plus 875 for the instructions and about 980 for the schema, so about 6,200 characters. Register rows are dense (numbers, pipes), so assume about 3 characters per token: **about 2,400 input tokens**.
- Output: about 80 tokens of JSON plus thinking at effort `low`. Assumed **500** on average and 2,000 in the worst case. A retry doubles a question.

| Row | Expected per question | Expected per 38-question run | per 100 questions (B4: ≤ USD 1) | Worst case per run (2,000 out, every question retried) | Cap per run in `answer.py` |
|---|---|---|---|---|---|
| Haiku 5.5 | USD 0.0005 | **USD 0.02** | USD 0.05 | USD 0.10 | USD 0.50 |
| Sonnet 5.5 | USD 0.0098 | **USD 0.37** | USD 0.98 (at the B4 limit) | USD 1.88 | USD 2.00 |

**Planned day-4 runs:** Haiku × 3 (run 1 is the baseline; runs 2–3 complete B5) and Sonnet × 1.
- Expected about **USD 0.45**.
- With the caps the worst case is USD 3.50, under the day-4 limit of USD 5.
- If Sonnet clearly beats Haiku and becomes the chosen configuration, its 2 extra B5 runs add about USD 0.75.

**B5 cannot be met as written:**
- "Temperature 0" can't be sent: current Claude models (Haiku 5.5, Sonnet 5.5) reject non-default `temperature` with a 400.
- Runs therefore use the model default plus effort `low`. The 3 repeated runs, reported as mean and range, become the only measure of run-to-run variance.
- Proposal: reword B5 to "default sampling, effort low". **Confirmed 2026-12-17**; `day2.md` B5 is reworded.

## 3. Stub result (no LLM; deterministic row lookup)
The stub copies the row whose service **and** dbus path (as named in parentheses in the question) match a line of the top-5 chunks; otherwise it abstains. It is a pipeline test and a floor: an LLM should beat it on the hard questions, which name a quantity, not a path.

`python3 -I grade.py questions.jsonl work/day4/stub.jsonl`, Victron only:

| Metric (38 Victron questions) | all | generated (27) | hard (6) |
|---|---|---|---|
| fully correct | **21/33 (64%)** | 21/27 (78%) | 0/6 |
| correct abstention (unanswerable) | **5/5** | – | – |
| false abstention | 12/33 | 6/27 | 6/6 |
| **confident-wrong** | **0/38** | 0 | 0 |
| retrieval hit@5 | 25/33 (76%) | 22/27 | 3/6 |
| seconds per question | 0.01 | | |
| cost | USD 0 | | |

Against the bars (opinion):
- B2 asks for ≥ 70% fully correct on generated questions, ≤ 2 confident-wrong and ≥ 8/10 abstention. The stub meets it on the Victron set: 78%, 0 confident-wrong, 5/5.
- That holds only because it never guesses: it answers nothing it can't copy.
- This sets the bar for the LLM rows. An LLM that adds confident-wrong answers to gain the hard questions has not improved under B1.

One stub miss is worth noting for day 5. On **q030** (grid `/Ac/Frequency`, 2644) retrieval counts a hit, but the retrieved chunk starts mid-row: `ergy.grid | AC Frequency | 2644 | …`. The service name is cut, and the whole row sits in a chunk outside the top 5. Fixed-size windows cut the service name off the row: day-3 failure 1 again, from the answer side.

## 3b. Paid-run results (2026-12-18)

Runs: 2026-12-18 14:10–14:13 CET, code at merge 75af7fc, day-3 retrieval unchanged, 38 Victron questions per run (33 answerable, 5 unanswerable). The raw outputs (`work/day4/*.jsonl`, `*.md`) are gitignored and not committed. Numbers below come from `grade.py` and a per-question re-grade with `grade.grade_one`.

### Per run (Victron, 38 questions)

| Run | Fully correct | Address | Type | Scale | Unit | Correct abstention | False abstention | Confident-wrong | hit@5 | Requests | Input tok | Output tok | Mean s/question | USD |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| stub (day 4) | 21/33 | 21 | 21 | 21 | 21 | 5/5 | 12/33 | 0/38 | 25/33 | 38 | 32,941 | 540 | 0.00 | 0 |
| Haiku 1 | 25/33 | 25 | 27 | 27 | 26 | 5/5 | 6/33 | 2/38 | 25/33 | 39 | 121,015 | 3,586 | 1.18 | 0.0139 |
| Haiku 2 | 25/33 | 25 | 28 | 28 | 27 | 5/5 | 5/33 | 3/38 | 25/33 | 39 | 121,015 | 3,511 | 1.06 | 0.0139 |
| Haiku 3 | 25/33 | 25 | 28 | 28 | 27 | 5/5 | 5/33 | 3/38 | 25/33 | 38 | 117,524 | 3,224 | 0.97 | 0.0134 |
| Sonnet 1 | 25/33 | 25 | 26 | 26 | 26 | 5/5 | 7/33 | 1/38 | 25/33 | 38 | 117,524 | 1,883 | 1.48 | 0.2539 |

**Haiku over 3 runs (B5): mean and range.**
- Fully correct: 25/33 (76%), range 25–25.
- Confident-wrong: 2.67/38 (7.0%), range 2–3.
- False abstention: 5.33/33, range 5–6.
- Correct abstention: 5/5, range 5–5.
- Cost: USD 0.0137 per 38 questions, i.e. about USD 0.04 per 100.
- Mean latency: 1.07 s per question.

The one extra request in Haiku runs 1 and 2 is the validator's single retry, both times on q058. It did not fix the answer.

**Cost check.** The price table in `answer.py` (Haiku 5.5: USD 0.10 / 0.50; Sonnet 5.5: USD 2.00 / 10.00 per million input / output tokens) matches Anthropic's first-party list prices as given in the `claude-api` skill's model table (cached 2026-11-03). Haiku's price applies to prompts up to 100K tokens; ours are about 3K. The live pricing page (platform.claude.com) was not re-read on 2026-12-18. The Console bill is the authoritative number. Script total for the four runs: USD 0.295.

### Bars (`day2.md` section 4), Victron-only set

| Bar | Haiku 5.5 | Sonnet 5.5 | Verdict |
|---|---|---|---|
| B1: fully correct +10 points **and** confident-wrong does not rise | +4 of 33 (64% to 76%, +12 points), but confident-wrong rises 0 to 2–3 | +12 points, confident-wrong rises 0 to 1 | **Fail for both.** Under B1 the LLM rows are not an improvement over the stub. |
| B2: confident-wrong ≤ 2 of 38; correct abstention ≥ 80%; fully correct ≥ 70% on generated questions | confident-wrong 2, 3, 3 (fails in 2 of 3 runs); abstention 5/5; generated 22/27 (81%) | confident-wrong 1; abstention 5/5; generated 22/27 (81%) | **Haiku fail** (confident-wrong). **Sonnet pass** on one run only. |
| B3: hit@5 ≥ 90% after improvements | 25/33 (76%) | same retrieval | **Not met yet.** This is the day-5/6 target. |
| B4: ≤ USD 1 per 100 questions, ≤ 10 s mean | USD 0.04, 1.07 s | USD 0.67, 1.48 s | **Pass for both.** |
| B5: default sampling, effort low; final configuration run 3 times | 3 runs, mean and range above | 1 run | **Met for Haiku.** If Sonnet becomes the chosen configuration, it needs 2 more runs (about USD 0.50). |

### Where the misses come from: retrieval is the ceiling

For every one of the 33 answerable questions, all four runs agree on this.
- **25 questions where the gold row is in the top 5:** fully correct in **every** run, Haiku and Sonnet alike (the stub got 21 of them).
- **8 questions where the gold row is not in the top 5** (q006, q009, q021, q026, q033, q057, q058, q060): **no** run gets any of them right. Each run either abstains or answers wrong.

So on this set the answer stage loses nothing once retrieval delivers the row. Every remaining error is a retrieval miss, and the model's only choice is between abstaining (good) and guessing (confident-wrong). A stronger answer model can't raise fully correct above 25/33 without better retrieval. At most it can abstain more often.

### The confident-wrong answers (ground truth checked against `attributes.csv` in `victronenergy/dbus_modbustcp`)

| Question | Asked | Truth | Model answer | Why wrong | Truth correct? |
|---|---|---|---|---|---|
| q026 (generated) | battery `/History/LowFusedVoltageAlarms` | 297, uint16, 1, count (attributes.csv:218) | Haiku × 3: 276, uint16, 1, `0=No alarm;2=Alarm`. Sonnet abstained. | Gold row not retrieved. 276 is the near-named `/Alarms/LowFusedVoltage` (attributes.csv:187), which was in the top 5. | Yes |
| q033 (generated) | **multi** `/Dc/0/Current` | 4527, int16, 10, A DC (attributes.csv:820) | Haiku 2 and 3: 27, int16, 10, A DC. Haiku 1 and Sonnet abstained. | Gold row not retrieved. 27 is the same path on service **vebus** (attributes.csv:36). Service-name confusion. | Yes |
| q058 (hard) | "total amp-hours drawn" from a battery monitor | 286, uint16, -10, Ah, `/History/TotalAhDrawn` (attributes.csv:207) | All 4 runs: 265, uint16, -10, Ah | Gold row not retrieved. 265 is `/ConsumedAmphours` (attributes.csv:169), a close synonym. The question gives no path, so no deterministic check can catch it. | Yes |

In all three, the frozen truth stands; no change is proposed.

### Failure examples worth showing

1. **q033, service confusion:** the model takes a row with the right path from the wrong service (vebus instead of multi). This is the day-3 failure "service name missing from the chunk" seen from the answer side.
2. **q026, near-name confusion:** an alarm flag answered for an alarm *counter*. The unit (`0=No alarm;2=Alarm` instead of `count`) gives it away.
3. **q058, synonym trap:** the model picks "consumed Ah" for "total Ah drawn" every time, even after one validator retry. This is the case that only retrieval can fix.
4. **Sonnet abstains where Haiku guesses (q026, q033):** for 18 times the price, it buys fewer confident-wrong answers, not more correct ones.

### What day 5 should fix, grounded in these numbers

1. **Retrieval first.** All 8 misses are retrieval misses, so table-aware chunking (whole rows, service name kept with the path) is the right day-5 priority. Hybrid BM25 (day 6) targets exact paths like `/History/TotalAhDrawn`. The numbers confirm the the plan order; they do not change it.
2. **A deterministic service-and-path check in the validator (new, cheap):** for generated questions the question names the service and the path. If the row behind the answered address has a different service or path, reject the answer (abstain).
   - Estimate, not measured: by inspection this catches q026 and q033 in every run. Haiku's confident-wrong would then be 1/38 (only q058), within B2.
   - q058 (a hard question with no path given) is not caught; it needs retrieval.
3. **Model choice stays Haiku until retrieval improves.** Sonnet's only gain is fewer guesses, which item 2 gets deterministically at no model cost.

 (you do these yourself; never paste a key or token into a chat)
1. Create an Anthropic Console account at platform.claude.com (separate from claude.ai) and buy a small amount of API credit. The planned runs need about USD 0.50.
2. In the Console, set a **monthly spend limit** for the organization or workspace (e.g. USD 10) before the first run.
3. Give `answer.py` a credential, by **one** of two routes. In both, `answer.py` passes no key itself; the Anthropic SDK finds the credential.

   **Route A (preferred): sign in once with the `ant` CLI.** Install `ant` yourself (CLI quickstart: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart), then in your own terminal:

   ```bash
   ant auth login
   ```

   ```bash
   ant auth status
   ```

   What the docs say (https://platform.claude.com/docs/en/cli-sdks-libraries/cli/authentication, read 2026-12-18):
   - the sign-in is a browser OAuth flow "against the Claude Console"; you pick the Console organization and the workspace, and the token is scoped to that workspace;
   - it writes `credentials/<profile>.json` (and on first sign-in `configs/<profile>.json`) under `~/.config/anthropic` (or `$ANTHROPIC_CONFIG_DIR`);
   - an `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` in the environment wins over the sign-in, so leave both unset for route A.

   **Not verified:** that usage under this sign-in is billed to the chosen Console organization's API credit. The two doc pages above do not say so in words; it is the likely reading (Console organization and workspace), so set the spend limit on that organization or workspace anyway. `ant auth status` shows which workspace is active.

   **Route B: an API key for this shell only.** Create a key in the Console, keep it in your password manager (not in the repo or any `.env` file here), and set it without writing it to the shell history:

   ```bash
   read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY
   ```

4. From `prototypes/register-rag-eval` (first follow section 6), run all four planned runs and grade them in one command (expected about USD 0.45; each run stops at its cap):

```bash
for run in haiku-1 haiku-2 haiku-3 sonnet-1; do work/venv-day3/env/bin/python -I answer.py "${run%-*}" work/day3/retrieval.jsonl questions.jsonl > "work/day4/$run.jsonl" && python3 -I grade.py questions.jsonl "work/day4/$run.jsonl" > "work/day4/$run.md"; done
```

5. Tell the session the run is done. It then reads `work/day4/*.jsonl` and `*.md` and writes the numbers into this file:
   - fully correct, per-field accuracy, correct abstention, confident-wrong, hit@5, tokens, cost and mean latency, against B1–B5;
   - Haiku mean and range over its 3 runs;
   - 3–5 failure examples.

   Route B: close the terminal (or `unset ANTHROPIC_API_KEY`) afterwards. Route A: `ant auth logout` removes the stored sign-in when you no longer need it.

How `answer.py` picks the credential (`api_model()`): with `ANTHROPIC_API_KEY` set, Pydantic AI uses the key exactly as before. Without it, the model is built on a key-less `AsyncAnthropic()` client, so the SDK's credential chain applies (`ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_PROFILE`, federation variables, then the active `ant auth login` profile). If none of them gives a credential, the script stops before the first question with "No Anthropic credential found …" and a pointer to this section. Cost caps, effort low, structured output and the single retry are unchanged.

## 5. What day 5 needs
1. ~~run section 4.~~ Done 2026-12-18 (section 3b). The day-4 gate ("first numbers") is passed.
2. ~~confirm or reject the B5 rewording (section 2).~~ Confirmed 2026-12-17.
3. **Table-aware chunking** (planned day 5):
   - one row, or a few whole rows, per chunk, with the header and the **service name kept with the path**;
   - it targets day-3 failures 1, 4 and 5 and the q030 cut above;
   - measured against the day-4 baseline with the same prompt (which already holds the header), so the gain shows retrieval, not header knowledge.
4. **SunSpec vendor PDF:**
   - choose Fronius or SMA;
   - verify the official URL and the terms;
   - map the vendor base address;
   - only then are the 31 SunSpec questions graded. The SunSpec JSON is never used as the corpus.
5. If the LLM rows answer the hard questions with made-up addresses, look at the **cited chunks** (`cited` in the answer lines): an answer citing a chunk that does not hold the row is a cheap extra check.
   - Day-4 result: the confident-wrong answers all cite a chunk that does hold the answered row, but for the wrong service or path. So the useful check is the service-and-path match in section 3b, item 2, not "is the row in the cited chunk".

## 6. How to reproduce
Day-3 steps first (`day3.md` section 6: `fetch.py`, the venv, `index.py`, `retrieve.py`). Then:

```bash
UV_CACHE_DIR=work/venv-day3/uv-cache uv pip install -p work/venv-day3/env/bin/python --only-binary :all: -r requirements-day4.txt
```

```bash
mkdir -p work/day4 && work/venv-day3/env/bin/python -I answer.py stub work/day3/retrieval.jsonl questions.jsonl > work/day4/stub.jsonl
```

```bash
python3 -I grade.py questions.jsonl work/day4/stub.jsonl
```

```bash
work/venv-day3/env/bin/python -m unittest discover -s tests
```

62 tests pass in the venv (the end-to-end stub test skips if `work/day3/retrieval.jsonl` is missing); with the system `python3`, 34 pass and the day-4 module is skipped.
