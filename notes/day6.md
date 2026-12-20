# register-rag-eval: day 6 (2026-12-18)

Scope: a vendor corpus for the 31 SunSpec questions, then retrieval and one answer-stage rerun (Haiku 5.5 × 3) on all 69 questions, cap USD 0.15. Choice after the step-1 checkpoint: "SMA PDF + Fronius xlsx". Nothing is published; the vendor files stay in gitignored `work/`.

## 0. Rules, written before any day-6 measurement
Committed with the code before the first day-6 retrieval run.

- **Final configuration = the day-5 one, unchanged:** row chunks + caller-supplied filter + hybrid (BM25 k1 = 1.5, b = 0.75; dense bge-small-en-v1.5; RRF k = 60), top 5 to the answer model. No new parameter, no choice among configurations: dense, BM25 and the unfiltered runs are reported, not used to pick.
- **One index for both sources:** the day-5 Victron row chunks (1,039) plus the vendor rows (617). The filter value is the question's `device` field: a Victron service, or the SunSpec model id. A vendor chunk lists all models its table is valid for ("101,102,103").
- **SunSpec retrieval hit:** `grade.py --sunspec-rows` (a top-5 chunk of the question's model with a row at the expected offset). The day-2 rule (point name only) is reported next to it.
- **Answer stage:** Haiku 5.5, effort low, default sampling, top 5, at most one retry, row check on (SunSpec: the row must be in an excerpt of the question's model). 3 runs on all 69 questions, `--max-usd 0.05` per run.
- **Grading stays strict** (`grade.py` rules of day 2, no unit or type aliases). Fixed now, before any answer, so they can't be picked by result:
  - **Not in corpus:** model 802 is in neither document: q017, q051, q052, q055 (4 answerable). They count as false abstentions in the strict table and are also reported apart.
  - **Document deviates from the truth** (every covering row in both documents differs from the SunSpec JSON on a graded field; a system that copies the document is graded wrong): q011, q041 (`°C` in SMA, `° C` in Fronius; truth `C`), q012 (Fronius `° C`), q015, q016, q047, q050 (Fronius meter types `uint32`; truth `acc32`). Reported as a separate line: how many wrong answers equal what a covering document row says.
- **Victron regression:** with the filter, the Victron questions see only Victron chunks, so the filtered Victron retrieval must equal day 5 exactly. Unfiltered Victron numbers may move (more chunks compete).

## 1. Source choice (step-1 checkpoint)
Question models: 101 ×4, 103 ×7, 113 ×4, 120 ×3, 121 ×1, 160 ×1, 201 ×4, 203 ×3, 802 ×4.

| Candidate | URL (read 2026-12-18) | Version | Register tables | Question models with point rows |
|---|---|---|---|---|
| SMA SunSpec TI (general) | `files.sma.de/downloads/SunSpecModbus-TI-en-11.pdf` | 11 pages | no (model list) | 0 |
| SMA Modbus general TI | `files.sma.de/downloads/SMA-Modbus-general-TI-en-10.pdf` | 24 pages | no | 0 |
| **SMA STP60 / SHP75 / STPS60 SunSpec Modbus Interface** | `https://files.sma.de/downloads/STP60_SHP75_STPS60-SunSpec_Modbus-TI-en-15.pdf` | v1.5; PDF created 2022-03-16; HTTP Last-Modified 2026-01-20; 62 pages; sha256 `90c5ecff…14ff89` | yes | 4: 101 (one table valid for 101/102/103), 103, 120, 121. Model 160 is header only: "only contains NaN values in the registers 40624 to 40750" |
| Fronius GEN24 Modbus TCP & RTU (42,0410,2649) | `fronius.com/~/downloads/Solar Energy/Operating Instructions/42,0410,2649.pdf` | created 2026-12-02 | no; points to separate register lists | 0 |
| Fronius Datamanager Modbus TCP & RTU (42,0410,2049) | same folder, `42,0410,2049.pdf` | "035-02122026" | no; points to xlsx/csv lists | 0 |
| **Fronius register maps (xlsx in a zip)** | `https://www.fronius.com/en/~/downloads/Solar%20Energy/Operating%20Instructions/SE_EI_Modbus_Sunspec_Maps_State_Codes_Events_EN.zip` (download centre, search "sunspec maps") | `_INFO.TXT` 1.1.7-0; sha256 `0a361f65…22d5f5` | yes | 8: 101–103, 111–113, 120, 121, 160, 201–203 (and 124, 122, 123) |

No candidate covered half of the models in a PDF, so the session stopped and reported; I chose both documents. Together they cover **8 of 9 models: 27 of 31 questions (22 of 26 answerable, all 5 unanswerable)**; only model 802 is missing.

**Terms (read 2026-12-18; not legal advice):**
- SMA, Legal Provisions page of the PDF: the content is SMA's property; "Any publication, whether in whole or in part, requires prior written approval"; "Internal reproduction used solely for the purpose of product evaluation or other proper use is allowed". `files.sma.de/robots.txt` does not exist (404). A one-time scripted download for a private evaluation fits; **the public repo must not quote SMA text** (facts, register numbers and page numbers only), unless SMA approves.
- Fronius, `fronius.com/en/imprint`, "Copyright": use is permitted "for private, non-commercial use"; content may not be "used on other websites or networked computers without written permission"; public or commercial use needs Fronius's consent. A public demo is arguably commercial, so the Fronius files are used only locally, never redistributed, and the public write-up should name Fronius facts without copying the sheets. Ask Fronius before publishing Fronius-derived tables.
- Neither file is committed; `fetch.py work sma` downloads both and checks the pinned SHA-256.

## 2. What was built
| File | Change |
|---|---|
| `fetch.py` | SMA PDF and Fronius zip, each pinned by SHA-256 (`check_sha256`; a mismatch writes nothing). `fetch.py work sma` fetches only these two |
| `vendordocs.py` (new) | SMA: `pdftotext -layout` (poppler-utils, a system tool already installed; no Python dependency) → table rows. A row's description wraps around its number, so the lines of a block are given to the anchors by a fixed rule (`assign_lines`). Page furniture and column headings are dropped; a "Model ID (ID)" row opens a model, also when its ids moved to the next page (model 121). Fronius: the zip is read in memory, never extracted; one row per line of the model sheets. One chunk per row, all with the same three lines: `SunSpec model <ids> (ID row at <n> = offset 0); <document>, <section/page or sheet/row>`, the column names, the row. `cross_check()` compares every row with the SunSpec truth |
| `search.py` | the filter matches one value of a comma-separated service ("101,102,103"); Victron services have no commas, so Victron filtering is unchanged |
| `index.py`, `retrieve.py` | `index.py work day6` (Victron rows + vendor rows); `retrieve.py … --index day6 --source all` |
| `grade.py` | explicit `--sunspec-rows` hit rule (off by default; day 2–5 numbers unchanged) |
| `answer.py` | SunSpec path: own instructions and `SunSpecAnswer` (the model copies the printed number; the program maps it to the offset); number-in-rows and model row check; stub for SunSpec; `--source`, `--max-usd`. Victron instructions and schema unchanged |
| `tests/` | `test_vendordocs.py` (23: mapping, SMA parser incl. wrapped cells, split cells and the page-break model id, Fronius sheet, chunk round trip, cross-check, grader rule, multi-model filter, checksum) and 8 SunSpec answer tests |

Corpus: SMA 284 rows (4 rows of 284 still carry text of a neighbour row, none on a question's point: 40283, 40331, 40347 in 5.2, 40232 in 5.3), Fronius 333 rows; 617 vendor chunks.

## 3. Address mapping
The truth holds SunSpec offsets (ID register = 0, L = 1, first point = 2). Each document prints a number per row and a number for the model's ID row; **offset = row number − ID-row number** (`vendordocs.vendor_to_offset`), in the document's own numbering, so the 0/1 base cancels out.
- **SMA:** register numbers from 40001 ("SunS" 40001–40002, model 1's ID at 40003); on the wire, address = number − 1 (PDF section 3.4.3). Model 103 starts at 40186 (gateway and inverter tables alike), 120 at 40238, 121 at 40266, 160 at 40622.
- **Fronius:** model sheets print a 1-based "Start Offset" (ID = 1), so offset = Start Offset − 1. The "Complete Map" sheet has absolute numbers (model 1's ID at 40003) and is not used.
- The answer model never does arithmetic: it copies the printed number; `answer.py` maps it using the ID row of the excerpt that holds it. Answer lines keep `vendor_number` and `id_row` next to the graded `address`.
- `grade.py` grades offsets as before; only its retrieval hit needs the mapping, and that is the explicit `--sunspec-rows` option.

## 4. Spot checks and the full cross-check against the SunSpec truth
Five rows per document, one per covered question model, on question points (hand-picked, not random). Each was also read in the raw document text (pdftotext lines, xlsx cells), not only through the parser.

| Doc | Model | Point | Where | Number | ID row | Offset | Truth offset | Type doc / truth | Unit doc / truth | Scale doc / truth |
|---|---|---|---|---|---|---|---|---|---|---|
| SMA | 103 | TmpCab | 5.2 gateway, p. 23 | 40219 | 40186 | 33 | 33 | int16 / int16 | °C / C ✗ | Tmp_SF / Tmp_SF |
| SMA | 101 | PhVphB | 5.3 inverter, p. 44 | 40197 | 40186 | 11 | 11 | uint16 / uint16 | V / V | V_SF / V_SF |
| SMA | 120 | ARtg | 5.2, p. 24 | 40250 | 40238 | 12 | 12 | uint16 / uint16 | A / A | ARtg_SF / ARtg_SF |
| SMA | 103 | W_SF | 5.2, p. 22 | 40201 | 40186 | 15 | 15 | sunssf / sunssf | – / – | – / – |
| SMA | 121 | WMax | 5.2, p. 26 | 40268 | 40266 | 2 | 2 | uint16 / uint16 | W / W | WMax_SF / WMax_SF |
| Fronius | 113 | DCA | I11X, row 20 | 35 | 1 | 34 | 34 | float32 / float32 | A / A | – / – |
| Fronius | 160 | TmsPer | I160, row 10 | 10 | 1 | 9 | 9 | uint16 / uint16 | – / – | – / – |
| Fronius | 201 | AphB | M20X, row 6 | 5 | 1 | 4 | 4 | int16 / int16 | A / A | A_SF / A_SF |
| Fronius | 201 | TotWhExpPhC | M20X, row 43 | 45 | 1 | 44 | 44 | **uint32 / acc32** ✗ | Wh / Wh | TotWh_SF / TotWh_SF |
| Fronius | 120 | VArRtgQ1 | I120, row 9 | 8 | 1 | 7 | 7 | int16 / int16 | var / var | VArRtg_SF / VArRtg_SF |

**Offsets: 10/10.** Fields: 2 deviations, both real document–truth differences, not parser errors.

**Full cross-check** (`python3 -I vendordocs.py work check`; every model row against the truth fact at the same offset; counted per row × model, so a 101/102/103 row counts three times):

| Document | match | type differs | unit differs | other name at that offset | point at another offset | no truth fact |
|---|---|---|---|---|---|---|
| SMA PDF | 283 | 5 | – (units are inside the description) | 23 | **0** | 35 |
| Fronius inverter Int&SF | 206 | 24 | 23 | 12 | **0** | 31 |
| Fronius inverter Float (111–113) | 54 | 18 | 21 | 0 | **0** | 3 |
| Fronius meter Int&SF (201–203) | 75 | 93 | 12 | 42 | **0** | 4 |

**No point sits at a different offset than in the SunSpec JSON, in any document.** The differences are vendor notation, and they are findings:
- **Types (Fronius):** accumulators `uint32` (truth `acc32`, 63 row×model), bitfields `uint32` (truth `bitfield32`, 39), meter scale factors `int16` (truth `sunssf`, 30), some enums `uint16`.
- **Units (Fronius):** `° C` (truth `C`, 24), `%` (truth `Pct`, 18), `Enumerated` where the truth has none (12). SMA writes `°C` inside the description.
- **Names:** SMA's gateway table labels the line-to-neutral voltages `PPVphA/B/C` (truth `PhVphA/B/C`; its inverter table uses `PhVphB` correctly), and names the 120 current scale factor `Artg_Rtg` (truth `ARtg_SF`). Fronius writes the meter's `…phA` with a small "ph" (truth `PhA`), `VARMaxQ1` (truth `VArMaxQ1`), `Riso` in model 122 (truth `Ris`). The other "name" rows are SMA rows whose name the parser could not read (merged or nameless descriptions).

## 5. Retrieval (day-6 index: 1,656 chunks = 1,039 Victron + 617 vendor)
Indexing took 50.2 s (30 ms per chunk), max RSS 396 MB; no new download. Code: commit `8003e03` (rules and code committed before this run). SunSpec hits use `--sunspec-rows`; the 4 model-802 questions are left out of the SunSpec columns (not in corpus).

| Configuration | Victron gen hit@1/@5 (27) | Victron hard hit@1/@5 (6) | SunSpec gen hit@1/@5/@10 (19) | SunSpec hard hit@1/@5 (3) | SunSpec @5, day-2 name rule (22) | max s/query |
|---|---|---|---|---|---|---|
| dense | 14/25 | 1/3 | 4/12/14 | 0/3 | 15 | 0.095 |
| BM25 | 17/27 | 1/2 | 5/11/16 | 0/1 | 11 | 0.082 |
| hybrid | 26/26 | 2/3 | 10/17/19 | 2/3 | 19 | 0.153 |
| filter + dense | 20/26 | 2/5 | 7/13/15 | 0/3 | 15 | 0.031 |
| filter + BM25 | 20/27 | 1/4 | 7/19/19 | 1/2 | 21 | 0.021 |
| **filter + hybrid (final, fixed in section 0)** | **25/27** | **3/5** | **16/18/19** | **1/3** | 20 | 0.027 |

- **SunSpec, final configuration: hit@5 21 of the 22 answerable questions in the corpus (95%); 21/26 (81%) counting the 4 model-802 questions.** The one miss is q047 (model 201 `TotVArhExpQ3`, rank 7): the per-phase rows `TotVArhExpQ3phA/B/C` rank above it. With the filter, the 802 questions get no chunks at all (no fallback), so the answer stage abstains on them.
- **Victron regression: passed.** With the filter, the retrieved ids for all 38 Victron questions are identical to day 5 in dense, BM25 and hybrid. Unfiltered, Victron moved only on the hard set (BM25 2/6, day 5 1/6); dense and hybrid hit@5 are as on day 5, though the vendor chunks now compete.
- **Same pattern as on Victron:** the filter is the biggest single gain for dense (12 → 13 gen, and hit@1 4 → 7) and for BM25 (11 → 19 gen); hybrid lifts hit@1 (filter: 7 → 16). Without the filter, the model id in the question is just a number and rows of other models compete (models 101/103 and 111/113 share most point names).
- **Fronius rows dominate:** of the 135 top-5 slots of the 27 SunSpec questions that get chunks, 112 are Fronius rows and 23 SMA rows. A Fronius row names its point in a separate column; an SMA row hides it in a wrapped description. Not tuned, only noted.

## 6. Answer stage: Haiku 5.5 × 3 on all 69 questions
Runs 2026-12-18, code `8003e03`, `answer.py haiku work/day6/hybrid-filter.jsonl questions.jsonl --source all --max-usd 0.05`, through my `ant` sign-in (no key in the session). Settings as on days 4–5. Raw outputs in `work/day6/` (gitignored).

| Run | Fully correct (59) | Victron (33) | SunSpec (26) | SunSpec gen (22) | SunSpec hard (4) | Correct abstention (10) | Confident-wrong (69) | of which Victron / SunSpec | hit@5 | Requests | Input tok | Output tok | Mean s/q | USD (script) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| stub | 29 | 27 | 2 | 2 | 0 | 10 | 10 | 0 / 10 | 53/59 | 69 | – | – | 0.00 | 0 |
| Haiku 1 | 45 | 32 | 13 | 11 | 2 | 10 | 8 | 0 / 8 | 53/59 | 69 | 120,717 | 9,137 | 1.31 | 0.0166 |
| Haiku 2 | 45 | 32 | 13 | 11 | 2 | 10 | 9 | 1 / 8 | 53/59 | 69 | 120,717 | 9,535 | 1.31 | 0.0168 |
| Haiku 3 | 44 | 32 | 12 | 10 | 2 | 10 | 9 | 0 / 9 | 53/59 | 69 | 120,717 | 9,452 | 1.39 | 0.0168 |

**Total cost: USD 0.050** (cap 0.15). Max 5.5 s for one question. The validator's retry never fired (0 rejections in all runs), as on day 5. The stub copies SMA rows without splitting scale and unit out of the description, so it is a pipeline check, not a baseline to beat; all 12 SunSpec addresses it gave are right.

**Mean and range over the 3 runs (B5):**
- Fully correct: 44.7/59 (76%), range 44–45. Victron 32/33 every run (as on day 5). SunSpec 12.7/26, range 12–13; in the corpus 12.7/22.
- Confident-wrong: 8.7/69 (13%), range 8–9. Victron 0.33/38 (range 0–1); SunSpec 8.3/31 (range 8–9).
- Correct abstention: 10/10 every run; the 4 model-802 questions abstain every run.
- **Every SunSpec address in the corpus is right in every run** (field address 21/26 = 21/22 in the corpus; the 5 misses are the 4 not-in-corpus abstentions and the q047 retrieval miss, also an abstention).

**What the wrong answers are** (all runs; graded strictly):

| Question | Runs | Answer | Truth | Why |
|---|---|---|---|---|
| q011, q041 (103 TmpCab, TmpTrns) | 1–3 | unit `°C` | `C` | document deviation (pre-registered) |
| q012 (113 TmpTrns) | 1–3 | unit `° C` | `C` | document deviation (pre-registered) |
| q015, q016, q050 (201/203 meter energy) | 1–3 | type `uint32` | `acc32` | document deviation (pre-registered) |
| q039, q054 (101/103 `WH`) | 1–3 | type `uint32` | `acc32` | document deviation: Fronius says `uint32`, SMA says `acc32`; the top 5 held only Fronius rows. Not pre-registered (SMA agrees with the truth) |
| q042 (103 PPVphCA) | 3 | scale `VV_SF`, unit empty | `V_SF`, `V` | extraction artefact: in SMA's layout the unit and the scale factor run together ("in VV_SF (40199)"); run 3 cited the SMA row, runs 1–2 the Fronius row |
| q057 (Victron vebus, hard) | 2 | address 6, scale 10 | 12, 0.1 | wrong row; on day 5 Haiku abstained here in all 3 runs. Same input as day 5, so sampling spread |

Pre-registered line (section 0): **of the 26 confident-wrong answers over the 3 runs, 24 equal what a document row in the top 5 says** (8 per run); 2 are real errors (q042 run 3, q057 run 2). Setting the document-faithful answers aside (a supplementary view, not the grade): SunSpec in the corpus 21/22 (runs 1–2) and 20/22 (run 3), confident-wrong 0, 1, 1 of 69.

## 7. Bars (day2.md section 4), strict grading
| Bar | Victron (38) | SunSpec (31) | All 69 | Note |
|---|---|---|---|---|
| B1 improvement ≥ 10 points, confident-wrong not up | n/a | n/a | n/a | no improvement step today: Victron's configuration is unchanged; SunSpec has its first measurement |
| B2 confident-wrong ≤ 5% | **pass** (0–1 of 38, ≤ 2) | **fail** (8–9 of 31) | **fail** (8–9 of 69; limit 3) | 24 of 26 are document–truth deviations |
| B2 correct abstention ≥ 8/10 | pass (5/5) | pass (5/5) | **pass** (10/10) | |
| B2 fully correct ≥ 70% on generated | pass (27/27) | **fail** (10–11/22, 45–50%; 10–11/19 in the corpus) | **pass** (37–38/49, 76–78%) | |
| B3 retrieval hit@5 ≥ 90% | **pass** (32/33) | 21/22 in the corpus (95%), 21/26 overall (81%) | 53/59 (90%) | B3 was written for Victron |
| B4 ≤ USD 1 per 100 q, ≤ 10 s mean | pass | pass | **pass** (USD 0.024 per 100, 1.31–1.39 s) | |
| B5 default sampling, effort low, 3 runs, mean and range | pass | pass | **pass** | |

**Overall verdict:** B2 fails on the full set, and it fails for a reason worth saying plainly: the answer stage reports what the vendor documents say, and on 8 SunSpec questions the documents disagree with the SunSpec model files (Fronius `uint32` for accumulators, `°C` / `° C` for `C`). A strict grader against the standard counts that as confident-wrong. Read the other way, the grader caught real vendor deviations from SunSpec, which is what an integrator needs to know. Retrieval and addresses are not the problem: every SunSpec address in the corpus is right in every run, and the offset mapping held on every row of both documents.

## 8. Caveats
- **Corpus scope:** 8 of 9 models; model 802 is in neither document (4 questions). SMA's model 160 is header only. One table per vendor is valid for three models (101/102/103, 111/112/113, 201/202/203); the questions only ask the model that table lists.
- **Small numbers:** 22 SunSpec questions in the corpus, 3 of them hard. One question moves a figure by 4–5 points.
- **The filter is the caller's knowledge:** the SunSpec model id comes from the question's `device` field, as the Victron service did on day 5.
- **SMA text extraction is imperfect:** 4 of 284 rows still carry a neighbour's text (none on a question point); unit and scale factor run together in SMA's descriptions ("in VV_SF"); the q042 error comes from that.
- **Document-deviation list:** pre-registered for the 6 questions where both documents deviate; q039 and q054 were found after the runs (only one document deviates there).
- **Strict grader unchanged:** no unit or type aliases were added. Whether `°C` = `C` or `uint32` = `acc32` should count is a judgement for the write-up, not something to change silently.
- **Terms:** both vendor files are used locally only; the public repo must not carry SMA text (SMA approval needed) nor Fronius tables (Fronius: private, non-commercial use). Register facts and page or sheet references only.
- **Victron q057:** one confident-wrong in run 2 shows the day-5 "0 confident-wrong" was a 3-run sample, not a guarantee.
- Not verified: the SMA product page for this PDF (the URL is on SMA's own download host, `files.sma.de`); whether newer Fronius map versions exist outside this zip.
