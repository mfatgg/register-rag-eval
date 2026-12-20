# register-rag-eval: day 3 (2026-12-16, 18:00 CET)

Scope (the plan section 6, first half of days 3–4): the baseline **retrieval** only. There is no answer model yet, and no API calls were made. Nothing is published.

Decisions in force: local embeddings; the corpus is the Victron xlsx rendered to text; graded on the 38 Victron questions only ("Victron-only until PDF"); the bars B1–B5 in `day2.md` are unchanged.

## 1. What was built
| File | What it does |
|---|---|
| `corpus.py` | renders the xlsx (zip + XML, standard library; reuses `spotcheck.xlsx_rows`) the naive way: one document per sheet, one line per non-empty row, cells joined with ` \| `. **Baseline chunker:** fixed 800-character windows with 200 characters of overlap (fixed before the first run). Each chunk has an id (`field-list-0098`), its sheet and the spreadsheet row range it touches |
| `search.py` | standard library only: float32 vectors as SQLite BLOBs, brute-force cosine, deterministic ranking (ties by chunk id), **BM25 ready but unused**, and the retrieval-only answer line |
| `index.py` | embeds every chunk locally (fastembed, 2 threads, batch 16, address space capped at 4 GB) into `work/day3/index.sqlite` |
| `retrieve.py` | top 10 per Victron question (the question text as the query, via fastembed's `query_embed`) → JSONL lines with `answer: null`, `retrieved` (chunk texts), `retrieved_ids`, `scores`, `seconds` |
| `grade.py` | **one addition:** `--retrieval` mode, `retrieval_report()`: hit@1/@5/@10 with the unchanged day-2 hit rule (path as a whole token and the expected address in the same chunk). How answers are graded is unchanged; the bars are unchanged |
| `requirements-day3.txt` | the 29 pinned packages of the venv |
| `tests/test_corpus.py`, `tests/test_grade.py` | 16 new tests (rendering, chunk windows and row ranges, sheet order, cosine, tie order, BM25 keeps a path as one token, SQLite round trip, hit@k report); 34 in all, all pass with the system `python3` (no venv needed) |

Corpus: Field list 1,016 lines (149,635 characters, 250 chunks), Unit ID mapping 47 lines (4 chunks), Document versions 195 lines (20 chunks): **274 chunks**.

## 2. Local embedding stack
| Item | Value |
|---|---|
| Library | fastembed 0.10.0 on onnxruntime 1.32.0 (no PyTorch), numpy 2.5.5, tokenizers 0.23.3 |
| Model | BAAI/bge-small-en-v1.5 as `Qdrant/bge-small-en-v1.5-onnx-Q` (quantised ONNX), HF revision `aa8f8b06…`, 384 dimensions |
| Python | 3.12.3 in `work/venv-day3/env`, made with `uv` (the system 3.12 has no `ensurepip`; the system 3.15 was not used, because wheels for it are unlikely) |
| Downloaded | wheels 194 MB (uv cache) + model 65 MB = **about 260 MB** (bar: under 500 MB). All under `work/` (gitignored) |
| Memory | index run max RSS 355 MB, retrieval run 277 MB |

## 3. Results (one run; a second full run gave identical chunk ids and identical scores)
| Metric (33 answerable Victron questions) | all | generated (27) | hard (6) |
|---|---|---|---|
| retrieval hit@1 | 14/33 (42%) | 13/27 (48%) | 1/6 (17%) |
| retrieval hit@5 | **25/33 (76%)** | 22/27 (81%) | 3/6 (50%) |
| retrieval hit@10 | 25/33 (76%) | 22/27 (81%) | 3/6 (50%) |

| Cost | Value |
|---|---|
| Time to index | 24.1 s for 274 chunks (88 ms per chunk, CPU, 2 threads); 24.9 s wall with model load |
| Time per query | 0.028 s mean, 0.031 s max (embed the question + cosine over 274 vectors) |
| Money | 0 (local) |

Missed at 10: q006, q009, q021, q026, q033, q057, q058, q060. No target ranked 6–10: what is not in the top 5 is not in the top 10 either.

**Against the bars (opinion):** B3 asks for Victron hit@5 ≥ 90% *after* the improvements; the baseline is at 76%, so retrieval needs to gain at least 5 more questions. That is the day-5/6 work.

**Unanswerable questions (5), what got retrieved:** each still returns 10 chunks, with top-1 cosine 0.77–0.82. The answerable questions' top-1 scores are 0.75–0.85 (median 0.79). **The score cannot tell "not in the document" from "found"**; abstention has to come from the answer stage reading the chunks.

| Id | Asked for (does not exist) | Top 3 retrieved |
|---|---|---|
| q018 | solarcharger `/Pv/InsulationResistance` | field-list-0094, 0081, 0085 (solar charger / PV rows) |
| q019 | battery `/Dc/0/RippleVoltage` | field-list-0006, 0063, 0010 (system and battery voltage rows) |
| q063 | vebus `/Ac/Out/L1/THD` | field-list-0051, 0026, 0025 (vebus AC output rows) |
| q064 | pvinverter `/Ac/L1/ReactivePower` | field-list-0095, 0097, 0094 (pvinverter rows) |
| q065 | tank `/Temperature` | field-list-0247, 0033, 0175 |

These are near neighbours of plausible rows, the exact setting in which an answer model is tempted to make one up (confident-wrong).

## 4. Why it misses (checked chunk by chunk)
First a hypothesis that did **not** hold: rows cut across chunks. All 33 expected rows lie whole in at least one chunk (the 200-character overlap is longer than most rows). Corpus-wide, 999 of 1,016 rows are whole in some chunk; the 17 that are not are long rows (up to 2,640 characters of enum text), none of them asked about. The misses are **ranking** failures:

1. **q006, same path in many services.** pvinverter `/Ac/Frequency` (1064). The path occurs in 5 chunks. Top 1 was `field-list-0183`, an `acload` chunk that starts with the tail of another service's `…c/Frequency` row; the right chunk (`0098`, a battery/pvinverter mix) is not in the top 10. The embedding does not weigh the service name.
2. **q026, rare path, no exact-token match.** battery `/History/LowFusedVoltageAlarms` (297) occurs in one chunk only (`0071`), yet top 1 was `0066` with the *High* fused-voltage alarm row. A dense model sees "fused voltage alarm" and treats Low and High as the same thing; an exact token match on the path would find it. This is the case for hybrid BM25.
3. **q060, the question names a concept, not the path.** "battery DC power reported by a battery monitor" → top 1 was `0006`, a chunk of `com.victronenergy.system` rows (rows 27–30, starting with the firmware row). The right chunk (`0061`, both 256 int32 and 258 int16 `/Dc/0/Power`) is not in the top 10.
4. **q033, boilerplate pulls in the wrong sheet.** multi `/Dc/0/Current` (4527): the path occurs in 17 chunks; top 1 was `unit-id-mapping-0001`, the Unit ID sheet's prose about "Modbus TCP" and GX devices. Every question starts with "On a Victron GX device over Modbus-TCP …", and that prose matches the boilerplate better than any register row. The Unit ID chunk also sits in the top 3 of q029 and q036.
5. **q057, neighbour rows of the same block.** vebus `/Ac/ActiveIn/L1/P` (12): top 1 was `0021` (`/Ac/ActiveIn/L1/I`, input current, the row just above); the right chunk `0022` is not in the top 10. Fixed windows put five nearly identical rows in each chunk, so neighbouring chunks are almost indistinguishable to the embedding. The same pattern sends q005, q021, q035 and q057 to the chunk next to the right one.

## 5. What day 4 needs
**Decision: the answer model.** No API keys exist. The answer stage returns the typed `RegisterAnswer` (address, type, scale, unit, or "not found") from the top-5 chunks.

| Option | For | Against |
|---|---|---|
| (a) Local LLM (e.g. a 3–8B instruct model through llama.cpp or Ollama, CPU) | free; no account; fits "local first"; runs offline | download 2–5 GB (well over today's 500 MB rule, so it needs your go); slow on CPU (likely several seconds per question, near the B4 limit of 10 s); small models invent more, which hits B2 (confident-wrong) |
| (b) API model (Claude, OpenAI, or Azure OpenAI) | strong structured output; fast; the cost check B4 (≤ USD 1 per 100 questions) becomes meaningful | needs an account and a key **set up by you** (never entered by me); a few euros; a paid dependency in a public demo |

Recommendation (opinion): (b) one API model for the measured runs, because the demo is about grading, and a weak local model would measure the model, not the retrieval. Keep the answer stage behind one function so (a) can be added as a row later.

**Planned improvements (one at a time, each measured against B1/B3):**
1. **Table-aware chunking** (day 5): one row (or a few whole rows) per chunk, the header repeated in each chunk, the service name kept with the path. Targets failures 1, 4 and 5.
2. **Hybrid retrieval** (day 6): BM25 (already in `search.py`, `tokenize` keeps `/Dc/0/Voltage` as one token) fused with the embeddings. Targets failures 2 and 3 where the path or a rare word is in the question.
3. Not planned unless needed: a query rewrite that drops the boilerplate (failure 4), or a reranker.

## 6. How to reproduce
```bash
python3 -I fetch.py
```

```bash
UV_CACHE_DIR=work/venv-day3/uv-cache uv venv -p python3.12 work/venv-day3/env
```

```bash
UV_CACHE_DIR=work/venv-day3/uv-cache uv pip install -p work/venv-day3/env/bin/python --only-binary :all: -r requirements-day3.txt
```

```bash
work/venv-day3/env/bin/python -I index.py work
```

```bash
work/venv-day3/env/bin/python -I retrieve.py work questions.jsonl > work/day3/retrieval.jsonl
```

```bash
python3 -I grade.py --retrieval questions.jsonl work/day3/retrieval.jsonl
```
