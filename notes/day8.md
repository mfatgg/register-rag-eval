# register-rag-eval: the five audit decisions applied (2026-12-20)

I decided on 2026-12-20 to apply all five open points of `audit.md` ("Open decisions"). This file gives what changed, the one new paid run and the checks. Built and evaluated a demo; nothing published. `questions.jsonl` and `truth.py` are byte-identical.

## 1. SMA superscripts rendered apart (AUDIT #2b)

**Change.** `vendordocs.py` now finds SMA's raised scale-factor names in the PDF's word boxes (`pdftotext -bbox`: a word ending in `_SF` that starts where another word ends, sits more than 3 pt higher and is more than 2 pt shorter; also `WMax-` where the name wraps) and rewrites the layout text page by page: `in VV_SF (40199)` becomes `in V, scale factor V_SF (40199)`. Where `-layout` put the raised word on a line of its own, it moves after the nearest "in <unit>" of the adjacent line, and its own line is removed (a blank line would split the table block). `vendordocs.load_chunks(work, superscripts=False)` keeps the day-6 text, so the day-6/7 index still rebuilds byte for byte (checked: 1656 of 1656 chunk texts identical).

**What the PDF shows (new finding).** 84 places in the SMA text: 73 glued strings (all 57 the grader met split exactly as `grade.split_sma_unit` split them) and **11 raised words that `-layout` put on another line**. The audit counted 10 strings as "a unit alone"; all 10 do carry a superscript in the PDF, which `-layout` had moved into a neighbouring row (e.g. register 40189 (AphA) had its `A_SF` at the start of its cell, and register 40200's `W_SF` sat at the end of the scale-factor row 40199). On the day-6 text those 10 gold rows read as unit only, no scale. Day 8 changes 84 of 284 SMA chunks; chunk ids are unchanged.

**Grader.** `grade.gold_rows` reads the new form as it stands (`SMA_RENDERED`). **`split_sma_unit` stays and is not dead code:** the day-6 and day-7 indexes and all stored runs hold the glued text, and regrading them (audit, redaction check) needs it.

**Run.** Re-indexed into a new folder `work/day8-sma/` (`index.py work day8-sma`, 1656 chunks, 101 s), retrieval as day 6 (`retrieve.py … --index day8-sma --mode hybrid --filter --source all`), then **one** Haiku 5.5 run on the real condition with the day-7 settings (`answer.py haiku work/day8-sma/hybrid-filter.jsonl questions.jsonl --source all --max-usd 0.05`; effort low, default sampling, top 5, one validator retry, row check on), through my `ant` sign-in. Day-7 outputs untouched; this is a new row.

| Run | Retrieval hit@5 (59) | Fully correct (59) | Victron (33) | SunSpec (26) | Confident-wrong (69) | False abstention | Correct abstention | retrieval_miss / document_vs_standard / model_error | USD |
|---|---|---|---|---|---|---|---|---|---|
| day 7 real (glued text) | 53 | 43 | 32 | 11 | 10 | 6 | 10/10 | 6 / 8 / 2 | 0.0170 |
| **day 8 real (superscripts apart)** | 53 | **45** | 32 | 13 | 8 | 6 | 10/10 | 6 / 8 / **0** | **0.0172** |

- **Verdict: no measurable gain.** +2 fully correct is inside the measured run-to-run spread of 2 (43–45 on identical input, `audit.md` #8); 45 equals the best day-6 run. One run cannot separate the fix from sampling.
- What did change, per question: q040 and q042 cited the same SMA rows as on day 7 (`sma-5_3-40197`, `sma-5_2-40195`) and now answer unit `V`, scale `V_SF` instead of scale `VV_SF`, unit empty. In the four earlier Pydantic AI runs on this retrieval (day 6 × 3, day 7 real), answers that cited an SMA row for q040/q042 split the glued text right 3 of 6 times (4 of 9 over every stored day-6/7 run, LangGraph included). Day 8: 2 of 2. q056 cites the Fronius row as before (`Wmax_SF` vs truth `WMax_SF`, matched case-insensitively). Too few cases to claim a rate.
- The 8 confident-wrong answers are the same 8 vendor deviations as on day 7 (`document_vs_standard`); retrieval misses are the same 6.
- Retrieval: hit@5 53/59 in both; hit@1 45 → 44. The top 5 moved on 10 questions (Victron ones included) because BM25 statistics span the whole corpus and 84 SMA chunk texts changed.
- **Cost: USD 0.0172** (69 answers, 0 validation failures), under the USD 0.10 cap. No other paid call.
- Raw outputs: `work/day8-sma/` (`index.sqlite`, `hybrid-filter.jsonl`, `haiku-real.jsonl`, `.err`), gitignored.

## 2. Victron selection caveat (AUDIT #3a)

Re-checked 2026-12-20 with `spotcheck.py`: Victron's CSV and xlsx agree on 768 of 956 registers, so they disagree on 188 (scale 45, type 43, unit 52, enum text 73, path 16; one register can differ in several fields). Generated Victron questions are drawn only from the 768; none of the 27 generated and none of the 6 hard answerable Victron questions uses one of the 188 (checked against the spotcheck mismatch set). Stated in `README.md`.

## 3. Redacted run files (AUDIT #6b)

`redact.py redact RUN OUT` writes a copy where each retrieved chunk text becomes `{"id", "sha256"}`; answers, `cited`, `retrieved_ids`, tokens, cost, timing, rejections stay. It refuses an output path outside a `work/` folder. `redact.py restore` puts the texts back from one or more rebuilt indexes and refuses any text whose hash differs; `redact.py check` does redact → restore → grade.

**Check (2026-12-20):** all 46 stored run files in `work/` (days 3–7 retrieval and answer files, the audit's stub re-runs), restored from the day-6, day-5 and day-3 indexes: **46 of 46 restored files equal the originals line for line, and grade to byte-identical reports** under both SunSpec hit rules (answer files) or identical hit@k reports (retrieval files). The redacted copies hold no SMA or Fronius text: besides ids and hashes, the only free text is the validator's rejection messages, which quote Victron (MIT) service and path names. No redacted file is committed; publishing them is a later decision. How a reader regrades: `README.md`, "Regrade a run without vendor text".

## 4. Footnote, no new label (AUDIT #9)

Footnotes in `day7.md` (Part A and Part B tables) and the `README.md` status: noisy q030, in the Pydantic AI run and in the LangGraph run, is "not found" only because the validator rejected it. Re-checked over the stored answer runs: these are the only 2 lines where a validator rejection ended as `model_error`; the other rejected-then-abstained lines are `retrieval_miss`. No `validator_rejection` label.

## 5. Victron manual PDF pinned (AUDIT #6a / #7)

`fetch.py` pins `GX-Modbus-TCP-manual.pdf` to the copy downloaded **2026-12-16 16:36 UTC**, 240025 bytes, **SHA-256 `5e3fb1f2d7539006cedb5c237bca096083d0397539688367b995762b35c53b48`**. It is a live wiki export whose bytes change, and only spotcheck's manual-range notes use it, so a mismatch does not fail the fetch: `fetch.py` and every `spotcheck.py` run print a WARNING with both hashes. The stored copy matches (no warning on 2026-12-20). The comparison with the Console bill is still open.

## Tests

New `tests/test_day8.py` (21 tests): superscript pairs from word boxes (order, gap, height, non-scale-factor words, wrapped name, per page), glued and lone-line rendering (a lone line is removed, not blanked; too far away stays), page-count mismatch, the grader reading both the rendered and the glued form, redaction (id + hash, other fields untouched, restore, wrong or missing text raises, several indexes, a line without retrieval), the manual pin check.

- venv (`work/venv-day3`): **182 tests pass**, 0 skipped with the day-1 `work/` data in place (2 skip without it).
- system `python3`: **134 tests pass**, 6 skipped (Pydantic AI / LangGraph not installed; 7 without `work/`).

The redaction check also passes on the two new day-8 files (retrieval and answers, restored from `work/day8-sma/index.sqlite`), so 48 of 48 in total. `redact.py redact` refuses an output path outside `work/`.
