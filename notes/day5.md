# register-rag-eval: day 5 (2026-12-18)

Scope (2026-12-18): the retrieval fixes only. Table-aware chunking, service as a structured filter, hybrid BM25 + dense retrieval, a service-and-path check in the answer validator, then one answer-stage rerun (Haiku 5.5 × 3, cap USD 0.10). Graded on the same 38 Victron questions as days 3–4. Nothing is published.

## 0. Selection rule, written before any day-5 measurement
Committed on its own before the first day-5 retrieval run, so the git history shows it came first.

- **Final configuration, fixed now:** row chunks + service filter + hybrid (BM25 and dense, reciprocal-rank fusion, k = 60). This is the configuration the day-3 failure analysis points to (failures 1, 4, 5 → rows and filter; 2, 3 → BM25), not a pick from the results.
- **One guard, on the generated questions only (27):** if another configuration's hit@5 on the generated questions beats it by 2 or more, that configuration becomes the final one (ties among those: fewer components wins: filter alone < one retriever < hybrid).
- **The 6 hard questions do not take part in the choice.** They are reported for every configuration, but no configuration is picked, dropped or tuned because of them.
- **Fixed parameters, not tuned:** RRF k = 60 (the value from Cormack, Clarke and Büttcher, SIGIR 2009); BM25 k1 = 1.5, b = 0.75 (as in `search.py` since day 3); top 5 to the answer model (as on day 4); question text unchanged (no boilerplate cut: the 2026-12-18 spike's cut is fitted to this question template).
- **Row chunk text, fixed now:** the header row of the Field list sheet, a line break, then the row as on day 3 (`service | description | address | …`). Service is also stored as metadata. One variant only, so no chunk format is picked by score.
- **Filter value:** the caller passes `service`; in the eval it comes from the question's `device` field, not from parsing the question text. If no chunk has that service, retrieval returns nothing (the answer stage then abstains) instead of falling back to the unfiltered pool.

The rule was committed in `9f8e933` before the first day-5 retrieval run. The code the runs used is commit `f69ecbe`.

## 1. What was built
| File | Change |
|---|---|
| `corpus.py` | `row_chunks()`: one chunk per Field-list row. The text is the header row (row 2), a line break, then the row as on day 3. `Chunk.service` holds the row's service (cell 1). The note in row 1 and the other two sheets keep the day-3 800/200 windows. `chunk_documents(docs, "windows" or "rows")`. Corpus: 1,015 row chunks + 24 others = **1,039 chunks** (day 3: 274) |
| `search.py` | `search(query_text, query_vec, rows, k, mode, service)`, with mode `dense`, `bm25` or `hybrid`. With `service` set, only chunks of that service are ranked; if none match, there are no hits and no fallback. Hybrid is reciprocal-rank fusion of the full dense ranking and the BM25 hits with score > 0, **k = 60**. The SQLite schema gets a `service` column; `load()` still reads day-3 indexes |
| `index.py`, `retrieve.py` | `index.py work rows` writes `work/day5/index.sqlite`. `retrieve.py … --index day5 --mode hybrid --filter` passes the question's `device` field as the service. With no options, both behave as on day 3 |
| `answer.py` | The validator gets a **row check** (`row_problems`). The answered address must be a row of the top-5 excerpts with the caller's service and, if supplied, path; otherwise the model gets one retry, and a second failure counts as an abstention. In the eval, service = the question's `device`. The path is passed **only if the question text itself names it** (`(/Dc/0/Voltage)`). The 6 hard questions don't name it, and passing their `point` field would leak the gold path. The validator's messages are kept in the answer line (`rejections`). `--no-row-check` gives the day-4 validator |
| `tests/` | 18 new tests: row chunker, store/load with service, day-3 index still loads, RRF arithmetic, filter in all modes, zero BM25 scores ignored, row check (match, neighbour row, other service, made-up address, no keys), the retry and abstain path through the agent. **80 tests pass in the venv; 42 pass under the system `python3`** (the answer tests skip without Pydantic AI, as before) |

Stack unchanged: the same bge-small-en-v1.5 ONNX model, the same venv, no new download. Indexing the 1,039 chunks took 29.8 s (29 ms per chunk) with a maximum RSS of 387 MB. A day-3 rerun through the new code gave identical chunk ids and scores for all 38 questions (regression check).

## 2. Retrieval comparison (33 answerable Victron questions; generated 27, hard 6)
| Configuration | gen hit@1 | gen hit@5 | hard hit@1 | hard hit@5 | all hit@5 | all hit@10 | max s/query |
|---|---|---|---|---|---|---|---|
| day-3 baseline: windows, dense | 13/27 | 22/27 | 1/6 | 3/6 | 25/33 (76%) | 25/33 | 0.031 |
| rows, dense (step 1) | 14/27 | 25/27 | 1/6 | 3/6 | 28/33 (85%) | 30/33 | 0.062 |
| rows, BM25 | 14/27 | 25/27 | 1/6 | 1/6 | 26/33 (79%) | 29/33 | 0.031 |
| rows, hybrid | 25/27 | 26/27 | 2/6 | 3/6 | 29/33 (88%) | 31/33 | 0.102 |
| rows + filter, dense | 20/27 | 26/27 | 2/6 | 5/6 | 31/33 (94%) | 32/33 | 0.027 |
| rows + filter, BM25 | 20/27 | **27/27** | 1/6 | 4/6 | 31/33 (94%) | 32/33 | 0.021 |
| **rows + filter, hybrid (final)** | **25/27** | **27/27** | **3/6** | **5/6** | **32/33 (97%)** | **33/33** | 0.027 |

**Applying the rule.** The generated-question numbers were looked at first. Rows + filter + hybrid scores 27/27; no configuration beats it by 2 or more, so it stays final. Only then were the hard numbers read.

**Rank of the gold row on the hard questions** (">10": not in the top 10):

| Hard q | day 3 | rows dense | rows BM25 | rows hybrid | +filter dense | +filter BM25 | +filter hybrid |
|---|---|---|---|---|---|---|---|
| q057 vebus `/Ac/ActiveIn/L1/P` | >10 | 7 | >10 | >10 | 5 | >10 | **6** |
| q058 battery `/History/TotalAhDrawn` | >10 | 4 | 7 | 1 | 3 | 2 | 1 |
| q059 grid `/Ac/Energy/Forward` | 2 | 2 | 1 | 1 | 1 | 1 | 1 |
| q060 battery `/Dc/0/Power` | >10 | >10 | >10 | >10 | 6 | 8 | 5 |
| q061 system `/Dc/Battery/Current` | 1 | >10 | >10 | 9 | 2 | 3 | 2 |
| q062 vebus `/Hub4/L1/AcPowerSetpoint` | 3 | 1 | >10 | 4 | 1 | 2 | 1 |

What each step did (reading of the tables):
- **Row chunks alone (dense):** +3 at hit@5 net. Six questions are fixed (generated q006, q009, q021, q026, q033; hard q058), and three are newly missed (generated q001, q025; hard q061). Hard stays at 3/6. q061, which the windows had at rank 1, drops out of the top 10. Its top 5 are the system note row, the Unit ID prose, and "Battery current" or "charge current" rows of *other* services (vebus, fuelcell, battery). A single row has no neighbouring system rows to give it context, and the boilerplate pulls in the prose.
- **The service filter is the biggest single gain:** +3 to +5 at hit@5 for every retriever, and the only step that moves the hard set (3/6 → 5/6 dense). It also explains q001, which every unfiltered row configuration misses. The path `/Dc/Battery/Power` occurs in one row only, but the question's boilerplate ("Victron GX device over Modbus-TCP … data type … unit") scores higher against the prose sheets (BM25 rank 9). That is day-3 failure 4. The filter drops those sheets.
- **Hybrid** mostly lifts hit@1 (generated 20 → 25 with the filter). With the filter, it adds one question at hit@5 over dense (32 vs 31). On the hard set it trades q057 for q060, see section 5.
- **BM25 alone is weak on the hard questions** (1/6 unfiltered), as expected: they don't name the path, which is BM25's strongest token.

## 3. Answer stage: Haiku 5.5 × 3 on the final retrieval
Runs 2026-12-18 14:33–14:35 CET, code `f69ecbe`, `answer.py haiku work/day5/hybrid-filter.jsonl questions.jsonl`, through my `ant` sign-in (no key in the session). Settings as on day 4: effort low, default sampling, top 5 excerpts, at most one retry. Raw outputs in `work/day5/` (gitignored, not committed).

| Run | Fully correct | generated | hard | Correct abstention | False abstention | Confident-wrong | hit@5 | Requests | Input tok | Output tok | Mean s/question | USD (script) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| stub (day 5) | 27/33 | 27/27 | 0/6 | 5/5 | 6/33 | 0/38 | 32/33 | 38 | – | – | 0.00 | 0 |
| Haiku 1 | 32/33 | 27/27 | 5/6 | 5/5 | 1/33 (q057) | 0/38 | 32/33 | 38 | 63,027 | 2,279 | 0.86 | 0.0074 |
| Haiku 2 | 32/33 | 27/27 | 5/6 | 5/5 | 1/33 (q057) | 0/38 | 32/33 | 38 | 63,027 | 2,074 | 0.81 | 0.0073 |
| Haiku 3 | 32/33 | 27/27 | 5/6 | 5/5 | 1/33 (q057) | 0/38 | 32/33 | 38 | 63,027 | 2,071 | 0.74 | 0.0073 |

**Haiku over 3 runs (B5): mean and range.**
- Fully correct: 32/33 (97%), range 32–32. Day 4: 25/33, range 25–25.
- Confident-wrong: 0/38, range 0–0. Day 4: 2.67/38, range 2–3.
- Correct abstention: 5/5. False abstention: 1/33 (q057, every run).
- Cost: USD 0.0073 per 38 questions, about **USD 0.02 per 100**. Total for the three runs: **USD 0.022** by the script's list-price math (cap 0.10). The Console bill was not checked.
- Mean latency: 0.80 s per question. Input tokens are about half of day 4's (63K vs 121K per run), because row chunks are shorter than 800-character windows.

**The row check never fired in these three runs** (no `rejections`, 38 requests per run, so no retry). Every gain in section 3 comes from retrieval, not from the validator. Rule of day 4 confirmed again: every question whose gold row is in the top 5 is answered right in every run, and the one that is not (q057) is abstained on, not answered wrong.

**What the row check would have done on day 4** (offline replay of the day-4 Haiku answers through `row_problems`, no API call):
- It flags 2 of the 3 day-4 confident-wrong questions: q026 (answered the *Low fused-voltage alarm* row, 276) and q033 (the vebus row 27 for a `multi` question). These are 5 of the 8 confident-wrong answers across the 3 runs; they would have triggered a retry.
- It does **not** catch q058: a hard question with no path in its text, where the answer had the right service and the wrong row. With service only, the check can't see that.
- It would have **wrongly flagged one correct answer** per run (q030). The day-3 window had cut the row's start, so its service reads `ergy.grid`. The check is only safe on whole-row chunks. Row chunking is a precondition, not an option.

## 4. Bars (`day2.md` section 4), Victron-only set
| Bar | Day 5 (Haiku × 3) | Verdict |
|---|---|---|
| B1: fully correct +10 points **and** confident-wrong does not rise | 25/33 → 32/33 (+7, +21 points) against day-4 Haiku; confident-wrong 2–3 → 0 (and 0 against the day-4 stub) | **Pass.** |
| B2: confident-wrong ≤ 2 of 38; correct abstention ≥ 80%; fully correct ≥ 70% on generated | 0/38 in every run; 5/5; generated 27/27 | **Pass** (Victron-only set). |
| B3: hit@5 ≥ 90% after the improvements | 32/33 (97%); generated 27/27, hard 5/6 | **Pass.** |
| B4: ≤ USD 1 per 100 questions, ≤ 10 s mean | about USD 0.02 per 100, 0.80 s | **Pass.** |
| B5: default sampling, effort low; final configuration run 3 times | 3 runs, mean and range above | **Met.** |

These verdicts cover the 38 Victron questions only. The SunSpec half (31 questions) waits for the vendor PDF (day 6), and B2's "≥ 8 of 10 abstentions" is stated over all 10 unanswerable questions, of which only 5 are in this set.

## 5. The remaining miss, and the near misses
- **q057, vebus `/Ac/ActiveIn/L1/P` ("active input power on phase L1"): rank 6.** The gold row's description is "Input power 1". Ahead of it, within vebus, are four input-*current* rows ("Input current phase 1/2/3", "Active input current limit") and "Active input". Neither the embedding nor BM25 connects "active input power … L1" with "Input power 1" more strongly than with "Input current phase 1". Haiku abstained on it in all 3 runs, which is the right behaviour when the row is not in the excerpts. A reranker that reads the question and the row together is the obvious next step; it is not built.
- **q060 battery `/Dc/0/Power` sits at rank 5**, and dense + filter has it at 6 while getting q057 at 5. The hard set is at the edge of the top 5: one rank either way changes hard hit@5 between 4/6 and 5/6. Read "hard 5/6" as "4–5 of 6".

## 6. Caveats (read these before quoting any number)
- **Small set.** 33 answerable questions, 6 of them hard. One question is 3 points. The hard set alone can't support a percentage.
- **The generated questions leak the answer key into retrieval.** All 27 quote the dbus path and the service verbatim, so service filter plus a path token is close to a lookup, and 27/27 says little about real users. The 6 hard questions are the honest test. They were written on day 2, before any of this, but the day-5 design was informed by the day-3 failure analysis, which named 3 of them as misses (q057, q058, q060).
- **The filter assumes the caller knows the service.** In the eval it comes from the question's `device` field (also named in every question's text). A real user asking in free text would need a device picker or a service classifier; neither is built or measured. Without the filter, the best configuration (hybrid) is at 29/33, hard 3/6.
- **The final configuration was fixed in advance**, but the set of candidates (rows, filter, hybrid) came from looking at these same 33 questions on day 3. That is fitting at the design level, which no pre-stated rule removes. Only a new, unseen question set can measure it.
- **The row check is untested on real model mistakes in this run** (it never fired); its effect is shown only by the offline day-4 replay above.
- **Embedding truncation.** bge-small reads at most 512 tokens. The longest rows (up to 2,640 characters of enum text) are cut in the embedding. Not one of them is asked about.
- **Cost** is the script's list-price math (Haiku 5.5 USD 0.10/0.50 per MTok, from the day-4 table); the `ant` sign-in's actual billing was not checked.

## 7. How to reproduce
```bash
work/venv-day3/env/bin/python -I index.py work rows
```

```bash
for m in dense bm25 hybrid; do work/venv-day3/env/bin/python -I retrieve.py work questions.jsonl --index day5 --mode $m > work/day5/$m.jsonl; work/venv-day3/env/bin/python -I retrieve.py work questions.jsonl --index day5 --mode $m --filter > work/day5/$m-filter.jsonl; done
```

```bash
python3 -I grade.py --retrieval questions.jsonl work/day5/hybrid-filter.jsonl
```

```bash
work/venv-day3/env/bin/python -I answer.py haiku work/day5/hybrid-filter.jsonl questions.jsonl > work/day5/haiku-1.jsonl
```

```bash
python3 -I grade.py questions.jsonl work/day5/haiku-1.jsonl
```

```bash
work/venv-day3/env/bin/python -I -m unittest discover -s tests
```

## 8. Next (day 6, re-planned)
Hybrid retrieval moved from day 6 into day 5, so day 6 is now the vendor PDF (Fronius or SMA, still to choose; not fetched) with its SunSpec questions, run through the same pipeline. Candidates for after that, not started: a reranker for q057-type misses, a service classifier so the filter works on free-text questions, and a fresh hard-question set written blind, to measure the fitting caveat.
