# The Azure variant (part 2)

The same questions, grader and answer code as part 1, with retrieval in Azure AI Search and
the answer model in Azure OpenAI, deployed with Terraform. Write-up: see the README.

## Scope

Only Victron's register list (MIT) is indexed in the cloud; the SMA and Fronius documents
may not be redistributed and stay local. `azure_search.licence_check` refuses any other
chunk. So the Azure rows cover the 38 Victron questions (33 answerable, 5 unanswerable).

## Stack (all in `swedencentral`)

| Part | Choice |
|---|---|
| Search | Azure AI Search, free tier, REST API 2026-04-01; hybrid (BM25 + vectors, RRF in the service), `services/any(...)` pre-filter, HNSW cosine |
| Embeddings | `text-embedding-3-small` (1,536 dims), Data Zone Standard |
| Answers | `gpt-5.4-mini` 2026-03-17, Data Zone Standard (EU); `openai_reasoning_effort: low`, `max_tokens 4000` |
| Answer code | `answer.py` (Pydantic AI, row C) and `graph.py` (LangGraph, row D), unchanged; the model comes from `azure_eval.py` via the OpenAI v1 endpoint |
| Job | Container Apps job (manual trigger, 0.5 vCPU / 1 GiB), image built by ACR Tasks |
| Auth | no keys: key auth is off on both services; laptop via `az login`, the job via a user-assigned managed identity with RBAC roles |
| Cost guard | subscription budget with e-mail alerts (`infra/budget/`), applied first and kept; Log Analytics daily cap 0.1 GB; `--max-usd` per answer run |

`gpt-6-luna` was the plan (cheaper); a new pay-as-you-go subscription had a quota of 0 for
it in every EU region, `gpt-5.4-mini` was the only chat model with quota. Switch with
the `chat_model` variable in Terraform and `AZURE_OPENAI_DEPLOYMENT`; `azure_eval.CHAT_USD`
refuses a deployment without a price.

## Results (2026-12-20, Victron questions)

Rows A and B are the stored part-1 runs (`runs/day7-real-pydantic.jsonl`, `runs/day7-real-langgraph.jsonl`)
regraded on the Victron column; rows C and D are `runs/azure-C-pydantic.jsonl` and
`runs/azure-D-langgraph.jsonl` (redacted like the others).

| Row | Retrieval | Answer stage | Fully correct (of 33) | Correct "not found" (of 5) | Confident-wrong (of 38) | hit@1 / @5 / @10 (of 33) | Tokens in / out | USD per 100 q | s / q |
|---|---|---|---|---|---|---|---|---|---|
| A | local SQLite, bge-small, BM25 + dense RRF | Pydantic AI, Haiku 5.5 | 32 | 5 | 0 | 28 / 32 / 33 | 63,027 / 2,021 | 0.019 | 1.20 |
| B | local | LangGraph, Haiku 5.5 | 33 | 5 | 0 | 28 / 32 / 33 | 76,899 / 2,477 | 0.023 | 1.34 |
| C | Azure AI Search | Pydantic AI, gpt-5.4-mini | 31 | 5 | 0 | 29 / 31 / 32 | 34,551 / 2,124 | 0.10 | 0.75 |
| D | Azure AI Search | LangGraph, gpt-5.4-mini (7 of 38 widened) | 32 | 5 | 0 | 29 / 31 / 32 | 44,266 / 2,489 | 0.13 | 0.88 |

- The run-to-run spread on identical input is 2 questions (part 1), so A to D are the same result.
- Row C's misses (q057, q060, both hand-written "hard"): the right row was not in Azure's top 5,
  the model answered "not found". Row D's widened retry found q057 (rank 7); q060's row is not
  in the top 10.
- Row C ran three times (laptop, job, job on a stack rebuilt from zero): 38 of 38 answers
  identical each time.
- Index: 1,039 chunks, 84,234 embedding tokens, USD 0.002; 70 s from a laptop, 8.6 s in the job.
- Model and embedding use of all runs: about USD 0.1 (tokens × list prices; the bill decides).
  The container registry (Basic) costs about USD 0.17 per day while it exists.

## Deploy, run, destroy

```
cd infra/budget && terraform init && terraform apply          # budget.tfvars from the .example; keep it
cd infra && terraform init
terraform apply -var deploy_job=false                         # terraform.tfvars from the .example
az acr build -r "$(terraform output -raw registry)" -t register-rag-eval:v1 ..
terraform apply                                               # adds the job (needs the image)
az containerapp job start -g "$(terraform output -raw resource_group)" -n "$(terraform output -raw job)"
terraform destroy
```

From the laptop instead of the job (needs `requirements-azure.txt` and the Victron file from
`fetch.py`):

```
export AZURE_OPENAI_ENDPOINT=$(terraform -chdir=infra output -raw AZURE_OPENAI_ENDPOINT)
export AZURE_SEARCH_ENDPOINT=$(terraform -chdir=infra output -raw AZURE_SEARCH_ENDPOINT)
python azure_eval.py index work
python azure_eval.py retrieve questions.jsonl > azure-retrieval.jsonl
python azure_eval.py answer azure-retrieval.jsonl questions.jsonl --max-usd 0.5 > C.jsonl
python azure_eval.py answer azure-retrieval.jsonl questions.jsonl --graph --max-usd 0.5 > D.jsonl
python grade.py questions.jsonl C.jsonl
```

Times from zero (second run, with the fixes below): apply without the job 17 min (the OpenAI
account and the Container Apps environment take most of it), image build 68 s, job apply
43 s, job run 69 s, destroy 25 min (including the purge of the OpenAI account).

## What `terraform validate` did not catch

1. azurerm 5.x: the Container Apps environment needs `logs_destination = "log-analytics"`
   next to `log_analytics_workspace_id`; the API refused it without.
2. Azure refuses to create a Container Apps job whose image does not exist yet
   (`InvalidParameterValueInContainerTemplate`): hence `deploy_job=false` for the first apply.
3. ACR Tasks rejects `ADD --checksum` ("unknown flag: checksum"); the Dockerfile downloads the
   Victron file in Python and checks the same SHA-256. `az acr build` also ignored
   `.dockerignore` lines with a trailing slash (`work/`): 263 MiB upload instead of 197 KiB.

Also: on a fresh subscription, opening the Foundry portal's quota page created an AI Services
resource without asking. Quota requests also have a web form.
