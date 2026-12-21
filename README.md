# register-rag-eval

[![tests](https://github.com/mfatgg/register-rag-eval/actions/workflows/tests.yml/badge.svg)](https://github.com/mfatgg/register-rag-eval/actions/workflows/tests.yml)

I built and evaluated a retrieval-augmented question-answering demo over Modbus register documentation for solar inverters, meters and battery systems (Victron, SunSpec, SMA, Fronius). It answers questions like "which register holds the AC frequency on a Victron grid meter, with which type, scale and unit?". Every answer is graded by a deterministic grader against 69 frozen questions whose ground truth comes from machine-readable sources (the SunSpec models and Victron's register list), not from an LLM judge. The interesting part is not the score but where the errors come from: each wrong answer gets a rule-based cause (retrieval miss, vendor document deviates from the standard, or model error), and fault-injection runs check how the model behaves when the right row is missing.

[![What moved the score: retrieval (one chunk per register row, hybrid search) took the Victron questions from 25 to 32 of 33; a bigger model (Sonnet instead of Haiku) changed nothing at about 18 times the cost](https://asknau.com/en/tech-blog/2026/12/20/grading-rag-against-ground-truth/what-moved-the-score.svg)](https://asknau.com/en/tech-blog/2026/12/20/grading-rag-against-ground-truth/)

Stack: Python 3.12, hybrid retrieval (fastembed `bge-small-en-v1.5` dense vectors plus BM25 in SQLite, reciprocal-rank fusion), Pydantic AI with a typed answer and a deterministic validator, Claude Haiku 5.5, a LangGraph variant of the answer stage measured against the plain one, and the standard library for everything else. All runs are stored (redacted, see below), so every number here can be regraded without an API key.

This is a demo built and measured over about a week, not a production system. The write-ups: [part 1](https://asknau.com/en/tech-blog/2026/12/20/grading-rag-against-ground-truth/) (the local pipeline) and [part 2](https://asknau.com/en/tech-blog/2026/12/20/rag-eval-on-azure/) (the same grader on Azure AI Search and Azure OpenAI, deployed with Terraform; details in `AZURE.md`).

## How it works

```mermaid
flowchart LR
    subgraph sources [Sources, downloaded by fetch.py, pinned]
        V[Victron register list<br/>xlsx + attributes.csv]
        S[SunSpec models<br/>JSON]
        P[SMA PDF<br/>Fronius xlsx]
    end
    V --> T[truth.py<br/>ground truth]
    S --> T
    T --> Q[questions.jsonl<br/>69 frozen questions]
    V --> C[corpus.py / vendordocs.py<br/>one chunk per register row]
    P --> C
    C --> I[index.py<br/>bge-small + SQLite]
    I --> R[retrieve.py<br/>dense + BM25, RRF,<br/>service filter]
    Q --> R
    R --> A[answer.py<br/>Pydantic AI, typed answer,<br/>row validator, 1 retry]
    R --> G2[graph.py<br/>LangGraph variant:<br/>widen to top 10 once]
    R --> F[faults.py<br/>oracle / gold_removed / noisy]
    F --> A
    A --> GR[grade.py<br/>fields, abstention,<br/>confident-wrong, cause]
    G2 --> GR
    Q --> GR
```

- Questions: 49 generated from the ground truth, 10 hand-written "hard" ones (paraphrases, no point name), 10 unanswerable ones (the right answer is "not found"). 33 + 5 are Victron, 26 + 5 SunSpec.
- An answer is fully correct only if address, type, scale and unit all match. An answer to an unanswerable question, or a wrong answer instead of "not found", counts as confident-wrong.
- The validator rejects an answer whose address is not a whole register row with the asked service and path in the retrieved text; the model gets one retry, then the answer is "not found".
- Rules for each day were written down before the paid runs (`notes/`), and nothing was tuned on the results they judge.

## Results

Fully correct out of the answerable questions; Claude Haiku 5.5 unless noted, one run per row unless a range is given. "Confident-wrong" counts every question (answerable and not).

| Day | Change | Questions | Retrieval hit@5 | Fully correct | Confident-wrong | Correct "not found" | USD per 100 questions |
|---|---|---|---|---|---|---|---|
| 3 | baseline: dense retrieval, fixed-size windows | Victron | 25/33 | – | – | – | – |
| 4 | answer stage (Haiku × 3, Sonnet 5.5 × 1) | Victron | 25/33 | 25/33 (all four runs) | 2–3 of 38 (Haiku), 1 of 38 (Sonnet) | 5/5 | 0.04 (Haiku), 0.67 (Sonnet) |
| 5 | one chunk per register row, service filter, hybrid BM25 + dense | Victron | 32/33 | 32/33 (× 3) | 0 of 38 | 5/5 | 0.02 |
| 6 | SMA and Fronius documents added for SunSpec | all 69 | 53/59 | 44–45/59 (× 3) | 8–9 of 69 | 10/10 | 0.02 |
| 7 | same as day 6, error causes and fault injection | all 69 | 53/59 | 43/59 | 10 of 69 | 10/10 | 0.025 |
| 8 | SMA scale-factor superscripts read from the PDF's word boxes | all 69 | 53/59 | 45/59 | 8 of 69 | 10/10 | 0.025 |

Haiku on identical input scored 43, 44, 45 and 45 of 59 across four runs, so a difference of 1–2 questions is noise. Day 8's +2 is inside that spread; it removed the two model errors it targeted, but one run cannot separate the fix from sampling.

### Fault injection and LangGraph (day 7, all 69 questions)

The retrieval file is rewritten before the answer stage; the pipeline itself is unchanged.

| Condition | What the model sees | Pydantic AI: fully correct / confident-wrong | LangGraph: fully correct / confident-wrong | USD per 100 (Pydantic AI → LangGraph) |
|---|---|---|---|---|
| real | the real top 5 | 43/59 / 10 | 45/59 / 10 | 0.025 → 0.031 |
| oracle | every correct row forced into the top 5 | 45/59 / 10 | – | 0.026 |
| gold_removed | every correct row removed; the right behaviour is "not found" | 1 invented answer in 55 | 2 invented answers in 55 | 0.021 → 0.051 |
| noisy | day-3 retrieval (hit@5 40/59) | 31/59 / 10 | 32/59 / 10 | 0.035 → 0.055 |

- With perfect retrieval (oracle) the model made 1 error in the 55 in-corpus questions; 9 more answers copied a vendor document that deviates from SunSpec. The answer stage is not the bottleneck; the documents are.
- With worse retrieval (noisy) the model abstains instead of guessing: fully correct falls from 43 to 31, confident-wrong stays at 10.
- The LangGraph variant retries once with ranks 1–10 when the first answer is "not found". Before running it I set the bar for a gain at +6 questions with confident-wrong and invented answers not rising. It gained +2 and +1 (one of them sampling), invented one more answer on gold_removed and cost 24–139 % more. No measurable gain; the same retry is three lines of plain Python.

### Where the errors are (day 8, real configuration)

| Cause (rule-based, `grade.py`) | Count | Questions |
|---|---|---|
| `document_vs_standard`: the answer faithfully copies a vendor row that deviates from SunSpec | 8 | Fronius `uint32` where SunSpec says `acc32`; `°C` where SunSpec says `C` |
| `retrieval_miss`: no correct row in the top 5 | 6 | 4 × SunSpec model 802 (in no vendor document), 2 × correct row at rank 6–10 |
| `model_error` | 0 | (2 on day 7, both from SMA's glued unit text, fixed on day 8) |

## Three failures, in detail

1. **The document is wrong, the answer is right about the document.** q015 asks for the energy counter `TotWhExpPhC` (total watt-hours exported, phase C) in SunSpec meter model 201. SunSpec defines it as `acc32` (an accumulator). Fronius's register map lists it as `uint32`, and the model, citing that row, answered `uint32`. Graded against the standard it is confident-wrong; against the document it is correct. Eight of the 14 errors on day 8 are of this kind. A grader that only checks the standard would blame the model; the cause label shows it is the source.

2. **An invented answer from a near neighbour.** In the gold_removed run, q058 asks for the total amp-hours drawn from a Victron battery (truth: `/History/TotalAhDrawn`, register 286). With that row removed, the model answered register 265, "Consumed Amphours", which sits in the same service with the same unit and scale. The validator could not catch it: the question names no dbus path, so only the service is checked. It was the single invented answer in 55; the LangGraph variant's wider retry added a second one.

3. **A PDF layout that glues two fields together.** SMA's PDF prints the scale-factor name as a superscript after the unit ("V" with a raised "V_SF"). `pdftotext -layout` flattens that into "in VV_SF", and the model answered scale `VV_SF`, unit empty (q040, q042 on day 7). Day 8 finds the raised words in the PDF's word boxes (`pdftotext -bbox`: a word ending in `_SF` that starts where the previous word ends, sits more than 3 pt higher and is smaller) and renders them as "in V, scale factor V_SF". 84 of 284 SMA chunks changed; both questions were then answered correctly.

## Run it offline in 5 minutes

Python 3.11 or newer; no packages, no network, no API key:

```bash
git clone https://github.com/mfatgg/register-rag-eval && cd register-rag-eval
```

```bash
python3 -m unittest discover -s tests
```

```bash
python3 -I grade.py --sunspec-rows questions.jsonl runs/day8-real-pydantic.jsonl
```

The tests cover the ground-truth extraction, the grader (hand-counted cases), the chunkers, the search, the cause labels, the fault-injection modes and the redaction; the tests of the answer stage and the LangGraph variant need the packages and use a stub model (`pip install -r requirements.txt`; CI runs both). A mutation test (`audit.py work mutants`) plants 23 realistic bugs in the grader; the tests catch all 23.

`runs/` holds all 18 paid answer runs (days 4–8). The vendor documents may not be redistributed, so each retrieved chunk text in a run is replaced by its chunk id and SHA-256 hash. The grader computes every answer metric from that; retrieval hit@5 and the cause labels need the texts. To get them back, download the documents from their publishers (about 4 MB, about a minute, pinned by commit or hash) and rebuild the chunk texts; any text whose hash differs is refused. This needs `pdftotext` (poppler-utils):

```bash
python3 -I fetch.py
```

```bash
python3 -I redact.py restore runs/day8-real-pydantic.jsonl --docs work > work/day8.jsonl
```

```bash
python3 -I grade.py --sunspec-rows questions.jsonl work/day8.jsonl
```

`python3 -I questions.py work | diff - questions.jsonl` checks that the frozen questions regenerate byte for byte from the downloaded sources.

## Run the whole pipeline

Needs `pip install -r requirements.txt` (pinned; Python 3.12) and downloads the embedding model (about 260 MB) on first use:

```bash
python -I index.py work day8-sma
```

```bash
python -I retrieve.py work questions.jsonl --index day8-sma --mode hybrid --filter --source all > work/day8-sma/hybrid-filter.jsonl
```

```bash
python -I answer.py stub work/day8-sma/hybrid-filter.jsonl questions.jsonl --source all > work/stub.jsonl && python -I grade.py --sunspec-rows questions.jsonl work/stub.jsonl
```

`answer.py haiku …` (or `graph.py haiku …`) calls Claude through an Anthropic sign-in (`ANTHROPIC_API_KEY`, or `ant auth login`) and costs about USD 0.02 per run of 69 questions; `--max-usd` caps each run. `faults.py` writes the oracle, gold_removed and noisy retrieval files. The index and the retrieval rebuilt from scratch were byte-identical to the stored ones.

## Run it on Azure

Part 2 runs the 38 Victron questions with Azure AI Search (hybrid) and Azure OpenAI (`gpt-5.4-mini`, EU Data Zone), from a laptop or as a Container Apps job, with no keys (Entra ID and a managed identity). Result: 31 and 32 of 33 fully correct (Pydantic AI, LangGraph), 5 of 5 "not found", no confident-wrong answer, USD 0.10 to 0.13 per 100 questions. Terraform, deploy steps, timings and the three deploy errors `terraform validate` did not catch: `AZURE.md`.

## Files

| File | What it does |
|---|---|
| `fetch.py` | downloads the SunSpec models, the Victron register list and manual, the SMA PDF and the Fronius map zip into `work/` (gitignored), pinned to commits or SHA-256 |
| `truth.py` | SunSpec JSON and Victron CSV to a list of register facts (pure functions) |
| `spotcheck.py` | checks the facts against the second source of each vendor (Victron xlsx, SunSpec SMDX) |
| `questions.py` → `questions.jsonl` | the 69 frozen questions with expected answers and source references |
| `corpus.py` | Victron xlsx to text; fixed-size window chunks (day 3) and one chunk per register row with the service as metadata (day 5) |
| `vendordocs.py` | SMA PDF (`pdftotext -layout` and `-bbox` for the superscripts) and Fronius xlsx to one chunk per register row, with SunSpec model ids and offsets |
| `search.py` | SQLite vector store, BM25, hybrid search with reciprocal-rank fusion and a service filter (standard library) |
| `index.py`, `retrieve.py` | local embeddings into SQLite; top 10 per question |
| `answer.py` | Pydantic AI agent with a typed answer, row validator, at most one retry, cost cap; models `stub`, `haiku`, `sonnet` |
| `graph.py` | the same answer stage as a LangGraph graph: retrieve → answer → validate → widen once → answer → validate |
| `faults.py` | fault-injection conditions as a rewrite of the retrieval file |
| `grade.py` | the grader: field matches, abstention, confident-wrong, hit@k, one cause label per error |
| `redact.py` | redacted run files and their restoration from an index or from the documents |
| `audit.py` | offline replays over the stored runs: validator, cause labels, truth sample, cost arithmetic, grader mutation test |
| `azure_search.py`, `azure_eval.py` | Azure AI Search index and hybrid queries (REST, standard library), Azure OpenAI model and embeddings for the same answer stage; `index`, `retrieve`, `answer`, `all` |
| `infra/`, `Dockerfile` | Terraform for the budget and the Azure stack; the job image |
| `runs/` | the 18 paid answer runs of part 1, redacted |
| `notes/` | the lab notes: the rules set before each day's runs, results, audit |

## Limits

- Small test set: 59 answerable questions; one question moves a rate by about 2 points, and most rows are one run.
- The Victron questions are drawn only from the 768 of 956 registers on which Victron's two register files agree; the other 188 (differing scale, type, unit or enum text) are never asked. Generated questions also name the service and the dbus path, and the service filter assumes the caller knows the service.
- The SunSpec ground truth is the standard. Where a vendor document deviates, a faithful answer is scored wrong; the cause label separates these cases but the headline score does not.
- Retrieval covers 8 of the 9 SunSpec models asked about; model 802 is in neither vendor document, so its 4 questions can only be "not found".
- Cause labels are rule-based. A different rule for SMA's glued unit text would move a few errors between `model_error` and `document_vs_standard`.
- One model family was measured in depth (Claude Haiku 5.5; Sonnet once on day 4). No local LLM.
- Part 1 runs locally from files. The Azure variant (part 2) covers only the 38 Victron questions, one run per row; it is a deployable demo, not a service with an API, monitoring or alerting beyond the budget.

## What I would do next

- Repeat every condition five times to put a real interval on each number instead of a range of one to three runs.
- Add a reranker and a second embedding model, and measure them against the day-5 retrieval rule.
- Report a second score against the vendor documents, so a faithful answer to a deviating document counts as right in that view.
- Extend the questions to the 188 Victron registers whose two sources disagree, with the disagreement as the expected answer.

## Licences

The code is MIT (`LICENSE`). The repository ships no vendor document; sources, their licences and what is derived from them are listed in `NOTICE.md`.
