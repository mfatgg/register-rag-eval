# register-rag-eval: day 7 (2026-12-18)

Scope: (A) error attribution and fault-injection runs, so the answer stage is exercised and every error has a cause; (B) a LangGraph variant measured against A. Decided 2026-12-18 ("error attribution plus fault injection before LangGraph"). Nothing is published.

## 0. Rules, written before any day-7 run
Committed with the code before the first paid call. Nothing below is changed after a result is seen; no prompt, K, setting or rule is tuned on day-7 runs.

### 0.1 Cause labels (`grade.cause`, an extra field; the strict score is unchanged and stays the headline)
Inputs: the question (`expected`, `source`, `device`, `point`) and the answer line (`answer`, `retrieved` = exactly the chunks handed to the model).

- **Gold chunk:** a chunk `c` with `retrieval_hit(q, [c], k=1, sunspec_rows=True)`. Victron: the point (dbus path) as a whole token and an expected address in the chunk (day-2 rule). SunSpec: an excerpt of the question's model with a row at the expected offset (day-6 rule). The day-6 row rule is always used for causes, whatever `--sunspec-rows` says for the hit@5 line.
- **Gold row** (a row of a gold chunk at the expected position) and what it says:
  - Victron: a line with ≥ 9 `|` cells whose Address cell is an expected address and whose dbus-obj-path cell is the point. type = cell 3, scale = cell 4, unit = cell 8.
  - Fronius (a vendor row with ≥ 10 cells after the number): a row of the question's model at the expected offset. type = cell 6, unit = cell 7, scale = cell 8.
  - SMA (4 cells): same position rule. type = cell 2. Unit and scale are glued together in the description ("in °CTmp_SF (40223)"), so the row says only the glued string: the first match of `in (\S+) \(\d+\)` in cell 0. A row with no such match says unit "" and scale "".
- **An answer agrees with a gold row:** same address; type, and for Victron/Fronius also scale and unit, equal under the day-2 matchers. For SMA, scale and unit are compared as one string: `unit + scale` equals the glued string (case and spaces ignored); without a glued string both must be empty. So `°C` + `Tmp_SF` agrees with "°CTmp_SF", and `V` + `V_SF` as well as `` + `VV_SF` both agree with "VV_SF".
- **A gold row deviates from the standard** if no expected answer (the truth) agrees with it by the same test.
- **Labels**, only for results that are not fully correct (answerable: not all four fields right, incl. false abstention; unanswerable: an answer was given). First rule that applies:
  1. Unanswerable question answered → `model_error` (nothing could be retrieved; the answer is invented).
  2. No gold chunk among `retrieved`, or no `retrieved` at all (missing answer line) → `retrieval_miss`. This includes the 4 model-802 questions (not in the corpus).
  3. An answer was given and it agrees with a gold row that deviates from the standard → `document_vs_standard`.
  4. Otherwise → `model_error` (false abstention with gold in the top 5; wrong row; wrong field; a wrong split of SMA's glued text, which the truth also agrees with).
- False abstention and confident-wrong are counted as before; the label is extra.
- **Replay check (free, before any paid call):** on the three day-6 Haiku outputs, the labels must reproduce the hand count of day6.md section 6: per run 8 `document_vs_standard`; `model_error` 0 / 1 (q057) / 1 (q042); the false abstentions (4 × model 802 and q047) `retrieval_miss`. If not, the rule or its code is wrong and is fixed before any run, with the change written here.
- **Replay result (before any paid call):** runs 1–3 give `document_vs_standard` 8 / 8 / 8 (the same 8 ids as DAY6), `model_error` 0 / 0 / 1 (q042 in run 3). q057 is `retrieval_miss` in all runs, not `model_error` as predicted above: its gold row is at rank 6–10 of the day-6 retrieval (hit@10 but not hit@5), so the run-2 wrong answer came without the right row in view. The prediction was wrong, not the rule; the rule stays as written. day6.md's "q057: wrong row" is right about the answer, and the cause is the retrieval miss behind it.

### 0.2 Fault-injection conditions (`faults.py` writes a retrieval file; `answer.py` and `retrieve.py` are unchanged)
Base = the day-6 final retrieval `work/day6/hybrid-filter.jsonl` (row chunks, caller filter, hybrid; top 10 per question, 69 questions). The answer stage takes the first 5 as before.
- `real`: the base, unchanged.
- `oracle`: for each answerable question, every gold chunk of the whole day-6 index that also passes the real filter (the question's `device` is one of the chunk's services), at most 5: those already in the base list in base order, then the others in index order; then the base's non-gold chunks in rank order; 10 in all. Unanswerable questions and questions with no gold chunk in the corpus (model 802) keep the base list. Upper bound: every remaining error on an in-corpus question is a model error or a document deviation.
- `gold_removed`: for each answerable question, the base list minus every gold chunk (the rest moves up, so ranks 6–10 backfill the top 5). Unanswerable questions keep the base list. The correct behaviour is to abstain, so **every answer to an answerable question counts as invented**, even if it happens to match the truth (reported apart). Invented-answer rate = answered / answerable, reported over the 55 in-corpus answerable questions and over all 59.
- `noisy`: the day-3 baseline method. Victron: `work/day3/retrieval.jsonl` as it is (dense, row windows, no filter, day-3 index). SunSpec had no day-3 corpus, so SunSpec takes the nearest equivalent, day-6 `dense.jsonl` (dense, no filter). Hit@5 under the gold rule is reported.
- `expected` is read only in `faults.py` (oracle, gold_removed) and in `grade.py`. A test proves that `answer.run`, `faults` `real`/`noisy` and the LangGraph variant run on questions whose `expected` raises on access.

### 0.3 Runs (part A)
Haiku 5.5 (`claude-haiku-5-5`), effort low, default sampling, max_tokens 4000, top 5, at most one validator retry, row check on, `--source all`, `--max-usd 0.05` per run. One run per condition (real, oracle, gold_removed, noisy), all 69 questions. Hard cap for the day: USD 1 in total (part A + B); stop and report if it would pass, or if a run fails twice.

Reported per condition: fully correct (59), confident-wrong (69), invented (gold_removed), false abstention (59), correct abstention (10), cost, and the cause breakdown.

### 0.4 LangGraph variant (part B; PLAN day 11, moved forward)
- Graph: `retrieve` (the condition's retrieval line, top 5) → `answer` (the same Pydantic AI agent, instructions, `RegisterAnswer` / `SunSpecAnswer`, validator with row check and its one output retry, model settings) → `validate` → accept, or **once** `widen` (ranks 1–10 of the same retrieval line) → `answer` → `validate` → accept or "not found".
- `validate` (deterministic): accept if the agent returned an answer that is not `not_found`; otherwise (not_found, or the agent's validation failed twice) widen if not yet widened, else "not found". No reformulation (it would need another model call or a new query; not built today).
- Same `grade.py`, same cost cap per run. Runs: real, noisy, gold_removed, one run each. Packages pinned in `requirements-day7.txt`; the dry run showed langgraph only adds packages to the day-3/4 venv (no pinned package changes), so it goes into that venv.
- **Gain rule (bar B1 logic):** a gain needs fully correct (59) up by ≥ 10 points (≥ 6 questions) on a condition, with confident-wrong not up and, on gold_removed, invented not up. A rise of 1–2 questions is inside the day-6 run-to-run range (44–45 on the same input) and is reported as no measurable gain. Expected before running (stated so it can't be fitted later): on `real`, widening can at most recover q047 (gold at rank 7); the 8 document deviations and 4 model-802 questions cannot change; on `gold_removed`, widening gives the model 5 more non-gold chunks after an abstention, so invented answers can only stay or rise.

## 1. What was built
| File | Change |
|---|---|
| `grade.py` | `cause()` with `is_gold`, `gold_rows`, `agrees` (section 0.1); `Result.cause`; the report prints one `cause …` line per label with ids. Strict fields, fully correct, confident-wrong and hit@5 unchanged |
| `faults.py` (new, standard library) | the four retrieval conditions as a file rewrite (section 0.2); reads the day-6 index with `sqlite3` only (no vectors) |
| `graph.py` (new) | the LangGraph variant (section 0.4): `retrieve → answer → validate → widen (once) → answer → validate`, reusing `answer.make_agent`, `answer_question`, `answer_line`; answer lines add `attempts` and `widened` |
| `requirements-day7.txt` | langgraph 1.3.4 and its 19 dependencies, pinned; `uv pip freeze` before/after showed only additions to the day-3/4 venv |
| `tests/test_day7.py` | 32 tests: every label incl. edge cases (gold at rank 6, missing line, row of another model, SMA glued unit, wrong SMA split, SMA row without unit text, two gold rows with one deviating, unanswerable), the day-6 replay, the four modes, the `expected` guard (faults real/noisy, `answer.run`, `graph.run_graph`), and the graph's accept / widen / give-up paths with a fake model |

Tests: 143 pass in the venv; 97 pass with system `python3` (6 skipped: Pydantic AI / LangGraph missing).

Retrieval under the gold rule (`grade.py --retrieval --sunspec-rows`, all 59 answerable):

| Condition | hit@1 | hit@5 | Note |
|---|---|---|---|
| real | 45 | 53 | identical ids to day 6 (checked line by line) |
| oracle | 55 | 55 | the 4 model-802 questions have no gold in the corpus |
| gold_removed | 0 | 0 | 7–8 chunks left on 13 questions, 9–10 on the rest; 802: none |
| noisy | 18 | 40 | Victron 25/33 (day-3 windows), SunSpec 15/26 (dense, no filter) |

## 2. Part A: Haiku 5.5 on the four conditions (one run each, 2026-12-18, code `96ac49e`)
`answer.py haiku work/day7/<mode>-retrieval.jsonl questions.jsonl --source all --max-usd 0.05`, settings as days 4–6, through my `ant` sign-in. Raw outputs in `work/day7/` (gitignored).

| Condition | Fully correct (59) | Victron (33) | SunSpec (26) | Confident-wrong (69) | Invented (answerable answered) | False abstention (59) | Correct abstention (10) | USD | Mean s/q | retrieval_miss | document_vs_standard | model_error |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| real | 43 | 32 | 11 | 10 | – | 6 | 10 | 0.0170 | 1.20 | 6 | 8 | 2 |
| oracle | 45 | 33 | 12 | 10 | – | 4 | 10 | 0.0183 | 1.32 | 4 | 9 | 1 |
| gold_removed | 0 | 0 | 0 | 1 | **1 / 55 in corpus (1.8%)**, 1/59; 0 of them right | 58 | 10 | 0.0147 | 0.92 | 59 | 0 | 0 |
| noisy | 31 | 24 | 7 | 10 | – | 18 | 10 | 0.0238 | 1.26 | 19 | 8 | 1[^validator] |

[^validator]: Footnote (decision 2026-12-20, `audit.md` #9): this answer, noisy q030, is "not found" only because the validator rejected it twice (its only copy of row 2644 in view is a cut day-3 window line, so the service cannot be read). The label rule calls it `model_error`; no separate label is added. The same holds for one of the 2 `model_error` in the LangGraph noisy run (section 3). These are the only 2 such answers in the 13 stored runs.

Part A total: **USD 0.074**. One validation failure (noisy q030, see below); 0 run failures.

What the labels say:
- **Real:** of 16 not fully correct, 8 are `document_vs_standard` (the same 8 as day 6), 6 `retrieval_miss` (4 × model 802 not in corpus, q047 and q057 at rank 6–10), 2 `model_error`: q040 and q042, both a wrong split of SMA's glued "in VV_SF" (answered scale `VV_SF`, unit empty). 43 is one below the day-6 range (44–45) on identical input: q040 was right in all 3 day-6 runs; this run cited the SMA row instead of the Fronius one. Sampling spread, not a regression.
- **Oracle (upper bound):** handing over the gold rows recovers q057 (Victron) and turns q047 into a `document_vs_standard` answer (Fronius `uint32`). The one `model_error` left is q056 (model 121 `WMax`): unit left empty from SMA's glued text. **With perfect retrieval the model makes 1 error in 55 in-corpus questions; 9 more are faithful copies of vendor deviations.** The answer stage is not the bottleneck; the documents are.
- **Gold removed:** the model abstains on 54 of 55 in-corpus answerable questions. The one invented answer, q058 ("total amp-hours drawn", truth `/History/TotalAhDrawn` at 286), copied the near neighbour "Consumed Amphours" (`/ConsumedAmphours`, 265, same service, same unit and scale), and the row check could not catch it: the question does not name the path, so only the service is checked.
- **Noisy:** retrieval falls to 40/59 and fully correct to 31; confident-wrong does not rise (10: the same 8 vendor deviations plus 2). False abstentions rise from 6 to 18 and `retrieval_miss` from 6 to 19: the model degrades by abstaining, not by guessing. The one noisy `model_error`, q030, is a pipeline artefact: a day-3 window chunk starts mid-row, so the validator's row check read the service as `ergy.grid` and rejected the correct answer (address 2644) twice; the run then counts it as not found. Day-3 windows are not the real configuration, so nothing is changed; noted as a validator limitation (it trusts the first line of a chunk).

## 3. Part B: LangGraph variant (one run each, code `96ac49e`, langgraph 1.3.4)
`graph.py haiku work/day7/<mode>-retrieval.jsonl questions.jsonl --source all --max-usd 0.05`.

| Condition | Variant | Fully correct (59) | Confident-wrong (69) | Invented | False abstention | Correct abstention | Widened | Requests | USD | Mean s/q | retrieval_miss / document_vs_standard / model_error |
|---|---|---|---|---|---|---|---|---|---|---|---|
| real | Pydantic AI | 43 | 10 | – | 6 | 10 | – | 69 | 0.0170 | 1.20 | 6 / 8 / 2 |
| real | LangGraph | 45 | 10 | – | 4 | 10 | 16 | 85 | 0.0210 | 1.34 | 4 / 9 / 1 |
| noisy | Pydantic AI | 31 | 10 | – | 18 | 10 | – | 71 | 0.0238 | 1.26 | 19 / 8 / 1 |
| noisy | LangGraph | 32 | 10 | – | 17 | 10 | 29 | 101 | 0.0380 | 1.86 | 17 / 8 / 2[^validator] |
| gold_removed | Pydantic AI | 0 | 1 | 1/55 | 58 | 10 | – | 69 | 0.0147 | 0.92 | 59 / 0 / 0 |
| gold_removed | LangGraph | 0 | **2** | **2/55** | 57 | 10 | 68 | 141 | 0.0351 | 2.27 | 59 / 0 / 0 |

Part B total: **USD 0.094**. **Day total: USD 0.168** (cap 1.00).

Per question, Pydantic AI → LangGraph (only changes):
- Caused by widening (gold at rank 6–10 came into view): real q057 abstention → **right**; real q047 abstention → wrong (`document_vs_standard`, Fronius `uint32`); noisy q043, q044 abstention → **right**; gold_removed q057 abstention → **invented** (address 6, the same wrong row Haiku picked in day-6 run 2).
- Sampling, not the graph (no widening on these, or the same input on the first attempt): real q040 wrong → right; noisy q042 right → wrong; noisy q046 wrong → abstention.

**Verdict on the gain rule (section 0.4): no measurable gain.**
- Fully correct: real +2 (43 → 45), noisy +1 (31 → 32). Both are far below the B1 bar of ≥ 6 questions, and of the +2 on real only 1 (q057) comes from the graph; the other is q040's sampling spread.
- Confident-wrong did not rise on real or noisy (10 = 10), but **invented answers rose on gold_removed (1 → 2)**, so the rule fails on its third condition too.
- Cost and time rise: +24% (real), +60% (noisy), +139% (gold_removed) USD; mean seconds +12%, +48%, +147%.
- Everything the graph gained comes from "look at ranks 6–10 when nothing fits in 1–5". That is a three-line retry in plain Python (or simply K = 10 on the second try); LangGraph adds a dependency of 20 packages and no capability the plain loop lacks at this size. Predicted in section 0.4 before the run (q047 recoverable, document deviations unchanged, invented can only stay or rise); all three predictions held.

## 4. Overall verdict
- **Error attribution works and is cheap:** a deterministic label per error, reproduced the day-6 hand count on replay (with q057 correctly re-attributed to retrieval).
- **Where the errors are (real configuration):** vendor documents first (8 of 16), retrieval second (6, of which 4 are a missing model in the corpus), the model last (2, both from SMA's glued unit text). The oracle confirms it: perfect retrieval leaves 1 model error in 55.
- **The model is well behaved under faults:** with the gold row removed it invents 1 answer in 55; with noisy retrieval it abstains rather than guesses (confident-wrong flat at 10).
- **LangGraph:** built, works, graded with the same grader; no measurable gain, one more invented answer, higher cost. The honest summary is "compared Pydantic AI and LangGraph on the same test set; the graph's retry gave no measurable gain".

## 5. Caveats
- **One run per condition.** Day 6 showed a run-to-run range of 1 question on identical input (44–45); every difference of 1–2 here is inside that.
- **Small numbers:** 55 in-corpus answerable questions; one question moves a rate by ~2 points.
- **The oracle is close to real** because day-6 retrieval already hits 53/59; it changes only 2 in-corpus questions (q047, q057). It bounds the answer stage, not the retrieval.
- **gold_removed is only as strict as the gold rule:** near neighbours (q058's 265 vs 286) stay in view by design, which is what makes the test meaningful; rows of other services with the same path also stay.
- **Noisy SunSpec** is the day-6 dense run, not a day-3 run (day 3 had no SunSpec corpus).
- **Cause labels are rule-based:** the SMA glued-text rule treats any unit/scale split that reproduces the glued string as agreeing; a different split rule would move q040/q042/q056 between `model_error` and `document_vs_standard`. The q030 `model_error` is a validator artefact on day-3 windows (section 2).
- Nothing was tuned on these runs; prompts, K, settings and rules are the day-6 ones plus section 0.

**Audit note (2026-12-18, `audit.md`):** (1) The q030 artefact is fixed at the root: the validator, the stub and the gold-row reader use one whole-row parser (`corpus.field_row`); a cut first or last line is no row. Noisy q030 stays rejected (its only row in view is cut, so the service can't be read). (2) The SMA rule of section 0.1 (glued string compared as a whole) is replaced by an explicit split (`grade.split_sma_unit`), which reproduces the PDF's baseline unit / superscript scale factor on all 57 glued strings; no label moved in any run. (3) Section 5's "run-to-run range of 1 question (44–45)" understates it: with this day's real run, Haiku on identical input scored 43–45 (confident-wrong 8–10, model errors 0–2). Every verdict above still holds; the oracle's "1 error in 55" is one run.
