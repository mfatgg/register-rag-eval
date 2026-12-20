# register-rag-eval: day 1 (2026-12-16)

Scope: fetch script, truth extraction, 20 questions, day-1 gate (the plan section 6). No API calls, no embeddings, no LLM. Nothing published.

## 1. What was downloaded (`python3 -I fetch.py`, 2026-12-16 16:37 UTC)
All files sit in `work/` (gitignored); hashes in `work/manifest.json`. Total 2.78 MB.

| Source | URL | Files | Size |
|---|---|---|---|
| SunSpec models JSON (Apache-2.0) | github.com/sunspec/models `json/` at commit `90b4a33` (master, 2026-08-20) | 113 | 1.46 MB |
| SunSpec models SMDX (Apache-2.0; used only as the second source for the gate) | same commit, `smdx/` | 92 | 0.91 MB |
| Victron `attributes.csv` | raw.githubusercontent.com/victronenergy/dbus_modbustcp/`205bf75`/attributes.csv (master, 2026-10-13) | 1 | 90,715 B |
| Victron `CCGX-Modbus-TCP-register-list.xlsx` | same commit | 1 | 76,560 B |
| Victron "GX Modbus-TCP Manual" (PDF export of the official wiki page, last update 2025-03-28) | https://www.victronenergy.com/live/ccgx:modbustcp_faq?do=export_pdf | 1 | 240,025 B, 6 pages |

The manual URL was found by web search (2026-12-16) and verified: it is on victronenergy.com and returned a 6-page PDF titled "GX Modbus-TCP Manual". No other official PDF of that manual was found; the manual exists as a wiki page with this PDF export.

## 2. Facts per source (`python3 -I truth.py work`)
| Source | Facts | Devices | Notes |
|---|---|---|---|
| SunSpec | 2,553 | 108 models | fixed points only; points in repeating groups (curves, strings, modules) not extracted, their offsets depend on the device; ID, L and pad points skipped |
| Victron | 956 | 33 dbus services | from 1,016 CSV rows; 60 reserved or internal rows skipped |

## 3. Gate: 10 spot checks
Method (`python3 -I spotcheck.py work`, seed 20261216): a seeded random sample, not hand-picked.
- **Victron:** 5 non-enum CSV facts, compared on path, type, scale and unit with the row of the same service and address in the xlsx "Field list" sheet (Victron's published register list).
- **SunSpec:** 5 facts from common device models, compared on offset, type, scale-factor point and unit with the fixed block of the model's SMDX file. The SMDX offset counts from the first point, so ours = SMDX + 2.

| # | Source | Fact (device, point, address, type, scale, unit) | Second source says | Result |
|---|---|---|---|---|
| 1 | Victron | vebus `/MicroGrid/DirectDrivePQ/Umin` @217 uint16, scale 100, V | xlsx "Grid-following (P-Q) range minimum voltage Umin": same path, uint16, 100, V | pass |
| 2 | Victron | evcharger `/Ac/L2/Power` @3819 uint16, 1, W | xlsx "L2 Power": same | pass |
| 3 | Victron | system `/Ac/Genset/L3/Power` @825 int16, 1, W | xlsx "Genset L3": same | pass |
| 4 | Victron | multi `/History/Daily/0/MaxPower` @4575 uint16, 1, W | xlsx "Maximum charge power today": same | pass |
| 5 | Victron | multi `/Ac/In/2/CurrentLimit` @4523 uint16, 10, A | xlsx "Ac input 2 current limit": same | pass |
| 6 | SunSpec | 213 `AphB` @6 float32, no sf, A | SMDX offset 4 (+2 = 6), float32, no sf, A | pass |
| 7 | SunSpec | 214 `TotVAhExpPhC` @82 float32, no sf, VAh | SMDX offset 80 (+2 = 82), float32, VAh | pass |
| 8 | SunSpec | 204 `TotVArhExpQ3` @88 acc32, TotVArh_SF, varh | SMDX offset 86 (+2 = 88), acc32, TotVArh_SF, varh | pass |
| 9 | SunSpec | 204 `TotWhExpPhC` @44 acc32, TotWh_SF, Wh | SMDX offset 42 (+2 = 44), acc32, TotWh_SF, Wh | pass |
| 10 | SunSpec | 113 `AphA` @4 float32, no sf, A | SMDX offset 2 (+2 = 4), float32, A | pass |

**10 of 10 pass.**

The same comparison was also run over every fact, not just the sample:

| Comparison | Agree | Disagree |
|---|---|---|
| SunSpec JSON vs SMDX (models that have an SMDX file) | 2,133 of 2,137 | 4: model 64020 `ProbeTmp`/`MainTmp` swapped (vendor model); model 803 `ModTmpMax` unit and `ModTmpAvg` sf and unit missing in SMDX |
| SunSpec facts with no second source | — | 408 facts in 25 models without SMDX (700-series DER models, 644xx): the JSON is their only machine-readable source |
| Victron CSV vs xlsx | 768 of 956 fully | see the breakdown below; 1 fact (`alternator /CustomName` @4130) missing from the xlsx |

Victron disagreements by field (one fact can have several):

| Field | Count | What they are |
|---|---|---|
| enum text | 73 | wording of "0=…;1=…" lists differs: harmless for address questions |
| unit | 52 | mostly wording ("Degrees Celsius" vs "Degrees celsius", "A DC" vs "A", "s" vs "seconds"). Three are real: kW vs W |
| scale | 45 | 39 are strings (blank vs 1). **4 are real: 10 vs 100.** 2 are blank vs 1 |
| type | 43 | 24 differ only in case ("String"); 4 are xlsx typos ("in16", "unit32"). **15 are real: int16 vs uint16 (signedness)** |
| path | 16 | 13 differ only in case (`CGwacs` vs `Cgwacs`); 3 differ |

## 4. Problems found
1. **The Victron PDF has no register-level facts.** It is a 6-page guide: setup, unit IDs, FAQ, and a table of address ranges per service. The table is out of date (vebus "3 to 60", but the register list goes past 200; many services are missing). The manual itself tells readers to use the Excel sheet. So the PDF can't be the check source (the xlsx was used, as the task allowed). It also can't be the RAG corpus for register questions: for Victron, the document a user would search is the xlsx.
2. **Victron's own two files disagree on about 25 core fields** (15 signedness, 4 scale, 3 units, 3 paths). Neither can be called right without a device. `questions.py` therefore uses only facts where the CSV and xlsx agree. This is a finding worth keeping for the write-up (it shows "ground truth" also needs checking).
3. **SunSpec JSON and SMDX are not independent.** Both come from the same repo and publisher, so agreement checks the extraction (offset arithmetic, field mapping), not the standard. A check against the SunSpec spec text or a vendor's SunSpec map would be more independent. The spec PDFs/spreadsheets come from sunspec.org; not fetched on day 1.
4. **Two bugs in my own first spot-check run, both fixed:**
   - SMDX `<strings>` sections and repeating blocks reuse point ids, which overwrote the offsets.
   - The first random sample drew test and vendor models (5, 9, 63001).
   Both are now handled: fixed block only, and the sample comes from common device models.
5. 55 Victron service+path pairs appear at more than one address (e.g. int16 and int32 versions of the same value). Questions skip them, because the expected answer would be ambiguous.

## 5. Gate verdict
**Pass.** Documents download (2.8 MB) and parse; the 10 spot checks pass, as do 2,133 of 2,137 comparable SunSpec facts. The plan's fallback (SunSpec-only) is **not** triggered: the PDF was obtained and the Victron data is usable. There is one caveat that changes the plan: the Victron PDF holds no register facts, so for Victron the retrieval corpus has to be the xlsx (a table, not a PDF). The PDF-table chunking story from the plan section 2 then needs a different PDF (see the decision below).

## 6. Questions (`questions.jsonl`, `python3 -I questions.py work`)
20 questions:
- **9 Victron:** one per common service, drawn from facts the CSV and xlsx agree on. Excluded: enum, string, no-unit and ambiguous paths. One has a negative scale (-10, battery deepest discharge), a useful hard case.
- **8 SunSpec:** one per common model, from facts the JSON and SMDX agree on. Scale-factor points, enums and bitfields excluded.
- **3 unanswerable:** absence is asserted in code:
  - `solarcharger /Pv/InsulationResistance`
  - `battery /Dc/0/RippleVoltage`
  - SunSpec 103 `THDV`

Each question has `expected` (address, type, scale, unit) or `null`, plus `ref` (file and line or point). The question text quotes the xlsx description (a few words) for Victron and the JSON label for SunSpec. No vendor file is committed.

## 7. Open decisions
1. **Corpus for the RAG part.** The Victron PDF has no registers. Options:
   - (a) Victron xlsx rendered to text as the corpus, plus SunSpec;
   - (b) a vendor PDF that really contains SunSpec register tables (e.g. a Fronius or SMA Modbus document), graded with the SunSpec truth: closer to the "tables in PDFs" story, but vendor base addresses and model choices need mapping;
   - (c) both.
   - Recommendation (opinion): (c), starting with (a) on day 3 because it is already downloaded.
2. Whether to fetch the SunSpec spec text from sunspec.org as a third, more independent check (might need a sign-up; not done without a go).

## 8. Decision (2026-12-16)
Decision on item 1: "Both: xlsx, then PDF".
- **Days 3–4:** the baseline runs on the Victron xlsx rendered to text (already downloaded), together with the SunSpec questions.
- **Afterwards:** a vendor PDF with real SunSpec register tables (Fronius or SMA Modbus document; not yet chosen, URL and terms to verify) becomes the second corpus. It is graded with the SunSpec truth, after mapping the vendor's base address and model choice.
- Item 2 (SunSpec spec text from sunspec.org) is still open.
