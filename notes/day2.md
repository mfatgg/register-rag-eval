# register-rag-eval: day 2 (2026-12-16)

Scope (the plan section 6): all questions, the grader, and the bars written down. Gate: the grader runs on hand-made answers. No retrieval system exists yet, and no API calls were made. Nothing is published.

## 1. Questions (`questions.jsonl`, 69, frozen)
| Kind | Count | How |
|---|---|---|
| generated | 49 | seeded random. Day 1 drew one fact per Victron service (9) and SunSpec model (8); day 2 drew two more of each where possible. Model 160 has no second usable point (only `count` and scale-factor points are left), so 49 instead of 51. Only facts two sources agree on |
| hard | 10 | hand-written around known traps; expected answers are still looked up in the truth (see below) |
| unanswerable | 10 | registers that do not exist; absence asserted in code. For SunSpec this covers every group of the model, repeating groups included, so a point that exists only in a repeating group can't slip in as "unanswerable" |
| **total** | **69** | 38 Victron, 31 SunSpec; 59 answerable |

The 10 hard questions:

| Id | Trap |
|---|---|
| q053 | 103 `W_SF`: the scale factor lives in another point |
| q054 | 103 `WH`: 32-bit accumulator (acc32) |
| q055 | 802 `SoC`: unusual unit `%WHRtg` |
| q056 | 121 `WMax`: easily confused with 120 `WRtg` |
| q057 | vebus `/Ac/ActiveIn/L1/P`: scale **0.1** |
| q058 | battery `/History/TotalAhDrawn`: scale **-10** |
| q059 | grid `/Ac/Energy/Forward`: uint32 |
| q060 | battery `/Dc/0/Power`: **two registers** (256 int32, 258 int16), either is accepted |
| q061 | system `/Dc/Battery/Current`: signed int16, scale 10 |
| q062 | vebus `/Hub4/L1/AcPowerSetpoint`: two registers (37 int16, 96 int32), either is accepted |

**Freeze rule:** `questions.jsonl` is frozen from now on; ids q001–q069 never change. A later question is appended with a new id and reported as its own group. Questions are never edited or dropped to suit a system. (The ids already shifted once, while day 2 was being built, which shows why this rule is needed.)

## 2. Grader (`grade.py`)
- Deterministic, no LLM as judge.
- The matching rules are in the module docstring and fixed today, before any system answered:
  - address: integer equality;
  - type: case-insensitive;
  - scale: compared as a number, or as a case-insensitive point name, with "no scale" forms unified;
  - unit: case-insensitive and whitespace-collapsed;
  - several acceptable answers: the best match counts;
  - a missing line counts as "not found".
- It reports the the plan section 5 metrics per group (all, Victron, SunSpec, generated, hard, unanswerable):
  - field accuracy;
  - fully correct;
  - correct abstention;
  - false abstention;
  - **confident-wrong**;
  - retrieval hit@5;
  - seconds and cost.
- **Victron scale convention:** the expected scale is Victron's "Scalefactor" column, a divisor (value = register / scale). An answer that turns it into a multiplier (0.1 for 10) is graded wrong. The system has to report what the document says.
- **Retrieval hit@5 is provisional:**
  - Victron: a hit needs the path as a whole token and the expected address in one of the first 5 chunks.
  - SunSpec: a hit needs only the point name. It gets fixed once the SunSpec corpus exists.

## 3. Gate: grader on hand-made answers — **pass**
`fixtures/answers_handmade.jsonl` holds 13 hand-made answers. Each one tests one case: an exact answer, a format variant, a wrong address or scale, an abstention, an answer to an unanswerable question, and either register of a duplicated path. Two of them carry retrieved chunks, one a hit and one a miss. The results were counted by hand first, then checked by `tests/test_grade.py`:

| Metric | Hand count | Grader |
|---|---|---|
| field address / type / scale / unit | 9 / 10 / 8 / 9 of 59 | same |
| fully correct | 6/59 (q001, q002 format variants, q010, q012, q060, q062) | same |
| correct abstention | 9/10 (q019 answered) | same |
| false abstention | 49/59 | same |
| confident-wrong | 5/69: q003 (scale 10 for -10), q004 (address off by one), q019 (answered unanswerable), q055 (unit % for %WHRtg), q057 (scale 10 for 0.1) | same |
| retrieval hit@5 | 1/2 | same |

Also tested:
- an oracle (expected answers fed back) scores 59/59 fully correct, 10/10 abstention and 0 confident-wrong;
- answers for unknown ids are rejected;
- the matchers have edge cases: `/Ac/L1/PowerFactor` is no hit for `/Ac/L1/Power`, and 26001 is no hit for 2600.

18 tests pass (`python3 -m unittest discover -s tests`).

## 4. Bars (written 2026-12-16, before any system run; opinions, not facts)
The write-up reports whatever comes out, met or not.

| # | Bar | Why |
|---|---|---|
| B1 | An improvement counts only if **fully correct rises by at least 10 points** (≥ 6 of 59 answerable) **and confident-wrong does not rise** | with 59 questions, smaller changes are within noise; an "improvement" that makes up more answers is no improvement |
| B2 | A publishable final system has:<br>• confident-wrong ≤ 5% (≤ 3 of 69, or ≤ 2 of 38 on the Victron-only set);<br>• correct abstention ≥ 8 of 10;<br>• fully correct ≥ 70% on the generated questions | confident-wrong is the number that matters most (the plan section 5) |
| B3 | Victron retrieval hit@5 ≥ 90% after the improvements | if retrieval misses, the answer stage can't be blamed |
| B4 | Cost ≤ USD 1 per 100 questions, mean ≤ 10 s per question | a demo has to be cheap to rerun |
| B5 | Runs use default sampling with effort low, one run per configuration; the final configuration is run 3 times and reported as mean and range (reworded 2026-12-17: current models reject `temperature` 0) | LLM output varies from run to run; the 3 runs measure the spread |

If the baseline already meets B2, the write-up says so plainly. The story then becomes "where it still fails" (the hard and unanswerable groups), not a manufactured improvement.

## 5. Open point (affects days 3–4)
**SunSpec has no document corpus yet.** I chose "xlsx first, then PDF", and the xlsx covers only Victron. Options for the 31 SunSpec questions on days 3–4:
- (a) Report Victron only (38 questions) on days 3–4. SunSpec rows wait for the vendor PDF.
- (b) Use the SunSpec JSON as text. This leaks the truth, but the offsets are not in the JSON (they must be summed), so it would test arithmetic, not retrieval.

Recommendation (opinion): (a), because (b) would measure the wrong thing.

## 6. Decision (2026-12-16)
Decision on section 5: "Victron-only until PDF".
- **Days 3–4:** the baseline runs on the Victron xlsx as text and reports only the **38 Victron questions** (q001–q009, q018, q019 and the later Victron ids). On this set, B2 means at most 2 confident-wrong.
- **Day 5:** choose a Fronius or SMA Modbus PDF with SunSpec register tables. Verify its official URL and terms first, then map the vendor base address. The 31 SunSpec questions are graded only from then on.
- If no suitable PDF is found, the SunSpec rows stay empty and the write-up says why. The SunSpec JSON is never used as the corpus.
