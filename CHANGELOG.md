# Changelog

## 0.1.0 (2026-12-20)

First public version: retrieval over Modbus register documentation (Victron, SunSpec, SMA, Fronius) and its evaluation.

- 69 frozen questions with ground truth from the SunSpec models and Victron's register list; deterministic grader (four fields, abstention, confident-wrong, hit@k).
- Hybrid retrieval (bge-small-en-v1.5 via fastembed plus BM25 in SQLite, reciprocal-rank fusion, service filter) over one chunk per register row.
- Answer stage with Pydantic AI: typed answer, row validator, one retry; a LangGraph variant with one widened retry, measured against it.
- Rule-based error causes (`retrieval_miss`, `document_vs_standard`, `model_error`) and fault-injection conditions (oracle, gold_removed, noisy).
- 18 paid runs (days 4–8) in `runs/`, redacted to chunk ids and hashes; `redact.py restore --docs` puts the texts back from the downloaded documents.
- Lab notes in `notes/`; CI for the offline tests.
