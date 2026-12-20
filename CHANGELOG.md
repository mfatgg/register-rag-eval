# Changelog

## 0.2.0 (2026-12-20)

The Azure variant (part 2), on the 38 Victron questions with the unchanged grader.

- `azure_search.py`: Azure AI Search index (one document per register row, vectors not retrievable) and hybrid queries with the service pre-filter; refuses non-Victron chunks.
- `azure_eval.py`: Azure OpenAI v1 endpoint with Entra ID tokens for embeddings and the answer model; rows C (Pydantic AI) and D (LangGraph) through the unchanged `answer.py` and `graph.py`; `all` runs index, retrieval, answers and grading as one job.
- `infra/`: Terraform for a subscription budget (applied first) and the stack (search, OpenAI with two Data Zone deployments, Container Apps job, registry, managed identity, RBAC, Log Analytics with a daily cap); `deploy_job` for a deploy from zero.
- `Dockerfile` for the job; the Victron file is downloaded and checked by SHA-256.
- `AZURE.md`: results, cost, timings and deploy errors.

## 0.1.0 (2026-12-20)

First public version: retrieval over Modbus register documentation (Victron, SunSpec, SMA, Fronius) and its evaluation.

- 69 frozen questions with ground truth from the SunSpec models and Victron's register list; deterministic grader (four fields, abstention, confident-wrong, hit@k).
- Hybrid retrieval (bge-small-en-v1.5 via fastembed plus BM25 in SQLite, reciprocal-rank fusion, service filter) over one chunk per register row.
- Answer stage with Pydantic AI: typed answer, row validator, one retry; a LangGraph variant with one widened retry, measured against it.
- Rule-based error causes (`retrieval_miss`, `document_vs_standard`, `model_error`) and fault-injection conditions (oracle, gold_removed, noisy).
- 18 paid runs (days 4–8) in `runs/`, redacted to chunk ids and hashes; `redact.py restore --docs` puts the texts back from the downloaded documents.
- Lab notes in `notes/`; CI for the offline tests.
