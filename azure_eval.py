"""Azure rows C and D (PLAN days 12-13): Azure AI Search retrieval + Azure OpenAI answers.

No fork of the pipeline. This file only supplies the Azure pieces and calls the shared
code: `answer.run` (row C, Pydantic AI) and `graph.run_graph` (row D, LangGraph) with
the same instructions, typed answers, validator and cost cap, and `grade.py` unchanged.
The local path (index.py, retrieve.py, answer.py, graph.py) is not touched.

Configuration comes from the environment (Terraform prints the values; nothing secret):
    AZURE_OPENAI_ENDPOINT          https://<account>.openai.azure.com
    AZURE_SEARCH_ENDPOINT          https://<service>.search.windows.net
    AZURE_OPENAI_DEPLOYMENT        default gpt-5.4-mini (gpt-6-luna once quota exists)
    AZURE_OPENAI_EMBED_DEPLOYMENT  default text-embedding-3-small
    AZURE_SEARCH_INDEX             default register-rows
Authentication is Microsoft Entra ID only (DefaultAzureCredential: `az login` on a
laptop, the user-assigned managed identity in the Container Apps job, which needs
AZURE_CLIENT_ID). No API key is read or printed; the Terraform stack disables key auth.

Scope: Victron questions only (38 of 69). The SunSpec questions are answered from the SMA
PDF and the Fronius maps, which are licensed and are not uploaded (AZURE.md).

Usage (venv from requirements-azure.txt):
    python -I azure_eval.py index WORK_DIR                 # embed + upload 1,039 chunks
    python -I azure_eval.py retrieve questions.jsonl > work/azure/retrieval.jsonl
    python -I azure_eval.py answer work/azure/retrieval.jsonl questions.jsonl [--graph]
    python -I azure_eval.py all WORK_DIR questions.jsonl OUT_DIR [--graph] [--reindex]
"""

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import AsyncOpenAI, OpenAI
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

import answer  # noqa: E402
import graph  # noqa: E402
from azure_search import SEARCH_SCOPE, SearchClient, documents, licence_check  # noqa: E402
from corpus import load_chunks  # noqa: E402
from grade import grade, read_jsonl, report, retrieval_report  # noqa: E402
from search import MODES  # noqa: E402
from search import answer_line as retrieval_line  # noqa: E402

OPENAI_SCOPE = "https://ai.azure.com/.default"   # v1 API docs (read 2026-12-20)
SOURCE = "victron"
K = 10                         # retrieval depth, as retrieve.py
EMBED_BATCH = 256
# USD per million tokens (input, output), Azure Data Zone list prices read 2026-12-20
# (AZURE.md sections 4 and 9a). A deployment without a price here is refused, so a run
# never reports cost 0 by mistake. text-embedding-3-small: 0.022.
CHAT_USD = {"gpt-5.4-mini": (0.83, 4.95), "gpt-6-luna": (0.11, 0.55)}
EMBED_USD = 0.022
MAX_USD = 0.50                 # per answer run; the whole Azure work is capped at USD 2
SETTINGS = {"max_tokens": 4000, "openai_reasoning_effort": "low"}

REQUIRED = ("AZURE_OPENAI_ENDPOINT", "AZURE_SEARCH_ENDPOINT")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class AzureConfig:
    openai_endpoint: str
    search_endpoint: str
    deployment: str = "gpt-5.4-mini"   # gpt-6-luna has no quota yet (AZURE.md)
    embed_deployment: str = "text-embedding-3-small"
    index: str = "register-rows"


def config_from_env(environ=os.environ) -> AzureConfig:
    missing = [name for name in REQUIRED if not environ.get(name)]
    if missing:
        raise ConfigError(f"set {', '.join(missing)} (terraform output, see AZURE.md)")
    return AzureConfig(
        environ["AZURE_OPENAI_ENDPOINT"], environ["AZURE_SEARCH_ENDPOINT"],
        environ.get("AZURE_OPENAI_DEPLOYMENT") or AzureConfig.deployment,
        environ.get("AZURE_OPENAI_EMBED_DEPLOYMENT") or AzureConfig.embed_deployment,
        environ.get("AZURE_SEARCH_INDEX") or AzureConfig.index)


def v1_url(endpoint: str) -> str:
    """Azure OpenAI v1 API: no api-version parameter."""
    return endpoint.rstrip("/") + "/openai/v1/"


# ---- model row, embeddings, search client --------------------------------------------

def chat_model(cfg: AzureConfig, token_provider) -> OpenAIChatModel:
    """Pydantic AI's OpenAI chat model on the Azure v1 endpoint; the deployment name is
    the model name. `token_provider` is an async callable returning a bearer token."""
    client = AsyncOpenAI(base_url=v1_url(cfg.openai_endpoint), api_key=token_provider)
    return OpenAIChatModel(cfg.deployment, provider=OpenAIProvider(openai_client=client))


def azure_row(cfg: AzureConfig, token_provider, max_usd: float = MAX_USD) -> answer.ModelRow:
    if cfg.deployment not in CHAT_USD:
        raise ConfigError(f"no price for deployment {cfg.deployment}; add it to CHAT_USD")
    usd_in, usd_out = CHAT_USD[cfg.deployment]
    return answer.ModelRow("azure-" + cfg.deployment, chat_model(cfg, token_provider),
                           usd_in, usd_out, dict(SETTINGS), max_usd=max_usd)


@dataclass
class Embedder:
    client: object                  # openai.OpenAI (or a fake with .embeddings.create)
    deployment: str
    tokens: int = 0

    def embed(self, texts: list[str], size: int = EMBED_BATCH) -> list[list[float]]:
        vectors = []
        for i in range(0, len(texts), size):
            response = self.client.embeddings.create(model=self.deployment,
                                                     input=texts[i:i + size])
            self.tokens += response.usage.total_tokens
            vectors += [d.embedding for d in sorted(response.data, key=lambda d: d.index)]
        return vectors

    def usd(self) -> float:
        return self.tokens * EMBED_USD / 1e6


def live_clients(cfg: AzureConfig) -> tuple[SearchClient, Embedder]:
    credential = DefaultAzureCredential()
    search_token = get_bearer_token_provider(credential, SEARCH_SCOPE)
    openai_token = get_bearer_token_provider(credential, OPENAI_SCOPE)
    client = OpenAI(base_url=v1_url(cfg.openai_endpoint), api_key=openai_token)
    return (SearchClient(cfg.search_endpoint, search_token, index=cfg.index),
            Embedder(client, cfg.embed_deployment))


def async_token(sync_provider):
    """The OpenAI async client wants an async callable; azure-identity caches the token,
    so the sync call inside is short. (An async credential would bind to one event loop,
    and Pydantic AI's run_sync may use another.)"""
    async def token() -> str:
        return sync_provider()
    return token


def live_row(cfg: AzureConfig, max_usd: float) -> answer.ModelRow:
    sync = get_bearer_token_provider(DefaultAzureCredential(), OPENAI_SCOPE)
    return azure_row(cfg, async_token(sync), max_usd)


# ---- steps (clients passed in, so the tests run them with fakes) -----------------------

def victron_chunks(work_dir: Path) -> list:
    """The day-5 Victron row chunks (1,039), licence-checked."""
    return licence_check(load_chunks(work_dir, "rows"))


def build_index(chunks: list, client: SearchClient, embedder: Embedder) -> dict:
    """Chunks -> embeddings -> Azure index (created or replaced, then uploaded)."""
    chunks = licence_check(chunks)
    start = time.perf_counter()
    vectors = embedder.embed([c.text for c in chunks])
    client.create_index(len(vectors[0]))
    uploaded = client.upload(documents(chunks, vectors))
    return {"chunks": uploaded, "dimensions": len(vectors[0]),
            "embed_tokens": embedder.tokens, "embed_usd": round(embedder.usd(), 6),
            "seconds": round(time.perf_counter() - start, 1)}


def retrieve(questions: list[dict], client: SearchClient, embedder: Embedder,
             mode: str = "hybrid", use_filter: bool = True, k: int = K) -> list[dict]:
    """retrieve.py's lines, from Azure: question embedding + one search request each."""
    lines = []
    for q in questions:
        start = time.perf_counter()
        vector = None if mode == "bm25" else embedder.embed([q["question"]])[0]
        service = q["device"] if use_filter else None
        hits = client.search(q["question"], vector, k, mode, service)
        line = retrieval_line(q["id"], hits, time.perf_counter() - start)
        line["config"] = {"backend": "azure", "index": client.index, "mode": mode,
                          "service": service}
        lines.append(line)
    return lines


def answer_all(row: answer.ModelRow, retrieval: list[dict], questions: list[dict],
               use_graph: bool = False) -> list[dict]:
    """Row C (answer.run) or row D (graph.run_graph); the shared code does the work."""
    if use_graph:
        return graph.run_graph(row, retrieval, questions)
    return answer.run(row, retrieval, questions)


def victron_questions(path: Path) -> list[dict]:
    return [q for q in read_jsonl(path) if q["source"] == SOURCE]


def write_jsonl(path: Path, lines: list[dict]) -> None:
    path.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")


# ---- commands ----------------------------------------------------------------------------

def run_all(work_dir: Path, questions_path: Path, out: Path, reindex: bool,
            with_graph: bool, max_usd: float, cfg: AzureConfig) -> None:
    """The Container Apps job: (index) -> retrieve -> answer (C, optionally D) -> grade.
    Reports go to stdout (the job's log); files to OUT_DIR."""
    out.mkdir(parents=True, exist_ok=True)
    client, embedder = live_clients(cfg)
    all_questions = read_jsonl(questions_path)
    questions = [q for q in all_questions if q["source"] == SOURCE]
    if reindex:
        summary = build_index(victron_chunks(work_dir), client, embedder)
        (out / "index.json").write_text(json.dumps(summary, indent=1) + "\n")
        print("index:", json.dumps(summary))
    retrieval = retrieve(questions, client, embedder)
    write_jsonl(out / "retrieval.jsonl", retrieval)
    print(retrieval_report(questions, retrieval))
    print(f"embedding tokens so far {embedder.tokens}, USD {embedder.usd():.4f}")
    runs = [("C-pydantic-ai", False)] + ([("D-langgraph", True)] if with_graph else [])
    for name, use_graph in runs:
        row = live_row(cfg, max_usd)
        lines = answer_all(row, retrieval, questions, use_graph)
        write_jsonl(out / f"{name}.jsonl", lines)
        print(f"\n## {name} ({row.name}), Victron questions\n")
        print(report(grade(all_questions, lines), lines))
        print(f"USD {sum(x['cost_usd'] for x in lines):.4f}")
        for x in lines:      # compact per-question lines, so the log alone is enough
            print(json.dumps({k: x.get(k) for k in ("id", "answer", "cited", "cost_usd",
                                                    "error")}))


def main(argv: list[str] | None = None) -> None:
    answer.quiet_pydantic_ai()
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("index")
    p.add_argument("work_dir", type=Path)
    p = sub.add_parser("retrieve")
    p.add_argument("questions", type=Path)
    p.add_argument("--mode", default="hybrid", choices=MODES)
    p.add_argument("--no-filter", action="store_true")
    p = sub.add_parser("answer")
    p.add_argument("retrieval", type=Path)
    p.add_argument("questions", type=Path)
    p.add_argument("--graph", action="store_true", help="row D: the LangGraph variant")
    p.add_argument("--max-usd", type=float, default=MAX_USD)
    p = sub.add_parser("all")
    p.add_argument("work_dir", type=Path)
    p.add_argument("questions", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--reindex", action="store_true")
    p.add_argument("--graph", action="store_true")
    p.add_argument("--max-usd", type=float, default=MAX_USD)
    args = parser.parse_args(argv)
    try:
        cfg = config_from_env()
    except ConfigError as exc:
        sys.exit(str(exc))
    if args.command == "index":
        client, embedder = live_clients(cfg)
        print(json.dumps(build_index(victron_chunks(args.work_dir), client, embedder)))
        print(json.dumps(client.stats()))
    elif args.command == "retrieve":
        client, embedder = live_clients(cfg)
        for line in retrieve(victron_questions(args.questions), client, embedder,
                             args.mode, not args.no_filter):
            print(json.dumps(line))
        print(f"embedding tokens {embedder.tokens}, USD {embedder.usd():.4f}", file=sys.stderr)
    elif args.command == "answer":
        row = live_row(cfg, args.max_usd)
        lines = answer_all(row, read_jsonl(args.retrieval), victron_questions(args.questions),
                           args.graph)
        for line in lines:
            print(json.dumps(line))
        print(f"{row.name}: {len(lines)} answers, USD "
              f"{sum(x['cost_usd'] for x in lines):.4f}", file=sys.stderr)
    else:
        run_all(args.work_dir, args.questions, args.out, args.reindex, args.graph,
                args.max_usd, cfg)


if __name__ == "__main__":
    main()
