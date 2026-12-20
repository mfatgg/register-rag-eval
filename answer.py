"""Day-4 answer stage: top-k retrieved chunks -> a typed RegisterAnswer, per question.

Reads the day-3 retrieval output (top 10 per Victron question, chunk ids and texts),
keeps the top K, asks one model for a `RegisterAnswer` (Pydantic AI, structured
output), validates it, retries at most once, and writes answer lines for grade.py.

Models are rows in MODELS; the model call sits behind `answer_question()`, so a local
model is one more row later. The `stub` row is a deterministic fake (no LLM, no
network): it copies the row whose service and dbus path match the question, else it
abstains. It exists to test the pipeline end to end without an API key.

API rows authenticate through the Anthropic SDK: with ANTHROPIC_API_KEY set, Pydantic AI
uses that key as before; without it, the SDK's credential chain is used (e.g. a one-time
`ant auth login` sign-in), see `api_model()`. This script never reads a .env file and
never prints a key or token.

Day 5 adds a row check to the validator (`row_problems`): when the caller supplies the
service (in the eval: the question's `device` field) and/or the dbus path (only when the
question text itself names it in parentheses), the answered address must sit in a row of
the given excerpts with that service and path. Otherwise the model gets one retry, and a
second failure is an abstention. `--no-row-check` gives the day-4 behaviour.

Day 6 adds the SunSpec questions (`--source sunspec|all`; default `victron`, so day 4-5
runs are unchanged). Their excerpts are vendor-document rows (vendordocs.py) and they get
their own instructions and output type, `SunSpecAnswer`: the model copies the row's
number as printed, and the program maps it to the SunSpec offset with
`vendordocs.vendor_to_offset(number, ID-row number of that excerpt)`. The model does no
arithmetic. The number must be a row of the excerpts (always checked, it is needed for
the mapping); with the row check, that row's excerpt must also name the question's model
(the caller passes the question's `device` field). Answer lines keep the printed number
(`vendor_number`) and the ID row (`id_row`) next to the mapped `address`.

Usage (day-3 venv plus requirements-day4.txt):
    work/venv-day3/env/bin/python -I answer.py stub work/day3/retrieval.jsonl \
        questions.jsonl > work/day4/stub.jsonl
    python3 -I grade.py questions.jsonl work/day4/stub.jsonl
"""

import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from anthropic import AnthropicError, AsyncAnthropic
from pydantic import BaseModel, Field
from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.usage import RunUsage

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from grade import read_jsonl  # noqa: E402
from corpus import field_row, field_rows  # noqa: E402
from vendordocs import chunk_rows, vendor_to_offset  # noqa: E402

K = 5                    # chunks given to the model (fixed before the first run)
OUTPUT_RETRIES = 1       # at most one retry after a validation failure
SOURCE = "victron"       # default; day 6: --source sunspec|all
SOURCES = ("victron", "sunspec", "all")

# Row 2 of the "Field list" sheet, verbatim: what the columns of every chunk line mean.
HEADER = ("dbus-service-name | description | Address | Type | Scalefactor | Range | "
          "dbus-obj-path | writable | dbus-unit | Remarks")

INSTRUCTIONS = f"""\
You answer questions about Modbus-TCP registers of Victron GX devices.
Use only the register-list excerpts in the message. Each excerpt line is one row
of the register list, with these columns:
{HEADER}

Rules:
- The row must match both the service (dbus-service-name) and the quantity asked for.
- Copy address, type and scale factor exactly as written in that row. The scale
  factor is the "Scalefactor" column as written; do not invert or convert it.
- unit is the dbus-unit column as written; an empty string if that cell is empty.
- cited_chunks lists the ids of the excerpts that contain the row you used.
- If no excerpt contains a matching row, set not_found to true and leave the other
  fields empty. Do not guess an address that is not in the excerpts."""


SUNSPEC_INSTRUCTIONS = """\
You answer questions about SunSpec Modbus registers, using excerpts of vendor documents
(an SMA PDF and Fronius register maps). Each excerpt has three lines:
1. "SunSpec model <ids> (ID row at <n> = offset 0); <document>, <where>"
2. the column names of that document
3. one register row; its first cell is the row's number as printed.

Rules:
- Use a row whose excerpt names the SunSpec model of the question and whose point
  (name in the Name column or in parentheses in the description) is the one asked for.
- number: copy the row's first cell exactly. Do not compute the offset; the program
  derives it from the excerpt's ID row.
- type: the data type as written in the row.
- scale: the scale-factor point name as written in the row (e.g. A_SF); an empty string
  if the row has none.
- unit: the unit as written in the row; an empty string if none.
- cited_chunks lists the ids of the excerpts that contain the row you used.
- If no excerpt contains a matching row, set not_found to true and leave the other
  fields empty. Do not guess a number that is not in the excerpts."""


class SunSpecAnswer(BaseModel):
    """SunSpec answer: the printed number; the offset is computed by the program."""

    not_found: bool = Field(description="true if no excerpt holds the register")
    number: int | None = Field(default=None, description="the row's first cell as printed")
    type: str | None = Field(default=None, description="data type as written")
    scale: str | None = Field(default=None, description="scale-factor point name or empty")
    unit: str | None = Field(default=None, description="unit as written; empty if none")
    cited_chunks: list[str] = Field(default_factory=list, description="excerpt ids used")


class RegisterAnswer(BaseModel):
    """The typed answer. Field names match grade.py; not_found maps to answer: null."""

    not_found: bool = Field(description="true if no excerpt holds the register")
    address: int | None = Field(default=None, description="Modbus register address")
    type: str | None = Field(default=None, description="data type, e.g. uint16")
    scale: str | None = Field(default=None, description="Scalefactor column as written")
    unit: str | None = Field(default=None, description="dbus-unit column; empty if none")
    cited_chunks: list[str] = Field(default_factory=list, description="excerpt ids used")


@dataclass(frozen=True)
class ModelRow:
    """One configuration: a Pydantic AI model (or model name) and its USD per MTok."""

    name: str
    model: object                    # "anthropic:<id>" or a Model instance
    usd_in: float = 0.0
    usd_out: float = 0.0
    settings: dict = field(default_factory=dict)
    max_usd: float = 0.0             # a run stops once its cost passes this (0: no cap)


@dataclass(frozen=True)
class Context:
    """What the validator sees: the excerpts given to the model and the caller's keys."""

    chunk_ids: list[str]
    chunks: list[str]
    service: str | None = None       # supplied by the caller, never parsed from an answer
    path: str | None = None
    rejections: list[str] = field(default_factory=list)   # filled by the validator


@dataclass(frozen=True)
class Row:
    service: str
    address: int
    path: str


@dataclass(frozen=True)
class Outcome:
    answer: RegisterAnswer | None    # None: the model failed validation twice
    usage: RunUsage
    seconds: float
    error: str = ""
    rejections: tuple[str, ...] = ()    # validator messages, in order


# ---- functional core ---------------------------------------------------------------

def problems(answer: RegisterAnswer, allowed_ids: list[str]) -> list[str]:
    """Why an answer is not acceptable (empty list: acceptable)."""
    if answer.not_found:
        return []
    out = []
    if answer.address is None or not 0 <= answer.address <= 65535:
        out.append("address must be an integer 0..65535")
    if not (answer.type or "").strip():
        out.append("type is required")
    if answer.scale is None:
        out.append("scale is required (the Scalefactor column as written)")
    if answer.unit is None:
        out.append("unit is required (empty string if the cell is empty)")
    if not answer.cited_chunks:
        out.append("cite at least one excerpt id")
    unknown = [c for c in answer.cited_chunks if c not in allowed_ids]
    if unknown:
        out.append(f"cited ids not in the excerpts: {unknown}; allowed: {allowed_ids}")
    return out


def register_rows(chunks: list[str]) -> list[Row]:
    """Every whole register-list row in the excerpts (corpus.field_row: a line cut at a
    window edge is not a row; audit 2026-12-18, the q030 artefact of day 7)."""
    return [Row(r.service, r.address, r.path) for chunk in chunks for r in field_rows(chunk)]


def row_problems(answer: RegisterAnswer, chunks: list[str], service: str | None,
                 path: str | None) -> list[str]:
    """The answered address must be a row of the excerpts with the given service and
    path. Nothing to check without a service or a path, or for a not-found answer."""
    if answer.not_found or answer.address is None or (service is None and path is None):
        return []
    rows = [r for r in register_rows(chunks) if r.address == answer.address]
    if not rows:
        return [f"address {answer.address} is in no row of the excerpts"]
    if any((service is None or r.service == service) and (path is None or r.path == path)
           for r in rows):
        return []
    found = "; ".join(f"{r.service} {r.path}" for r in rows)
    wanted = " ".join(x for x in (service, path) if x)
    return [f"the row at address {answer.address} is {found}, but the question asks for "
            f"{wanted}; answer from a row that matches, or set not_found to true"]


def sunspec_problems(answer: SunSpecAnswer, allowed_ids: list[str], chunks: list[str],
                     model: str | None) -> list[str]:
    """Field checks, then: the number must be a row of the excerpts (needed for the
    mapping) and, with a caller-supplied model, a row of an excerpt of that model."""
    if answer.not_found:
        return []
    out = []
    if answer.number is None or not 0 <= answer.number <= 65535:
        out.append("number must be an integer 0..65535")
    if not (answer.type or "").strip():
        out.append("type is required")
    if answer.scale is None:
        out.append("scale is required (empty string if the row has none)")
    if answer.unit is None:
        out.append("unit is required (empty string if none)")
    if not answer.cited_chunks:
        out.append("cite at least one excerpt id")
    unknown = [c for c in answer.cited_chunks if c not in allowed_ids]
    if unknown:
        out.append(f"cited ids not in the excerpts: {unknown}; allowed: {allowed_ids}")
    if out:
        return out
    rows = [r for c in chunks for r in chunk_rows(c) if r.number == answer.number]
    if not rows:
        return [f"number {answer.number} is the first cell of no row in the excerpts"]
    if model is not None and not any(int(model) in r.models for r in rows):
        found = "; ".join("/".join(map(str, r.models)) for r in rows)
        return [f"the row numbered {answer.number} belongs to model {found}, but the "
                f"question asks for model {model}; answer from a row of that model, or "
                "set not_found to true"]
    return []


def sunspec_offset(answer: SunSpecAnswer, chunk_ids: list[str], chunks: list[str],
                   model: str | None) -> tuple[int, int] | None:
    """(offset, ID-row number) for the answered number: from a cited excerpt first, and
    one of the question's model if given. None if the number is in no excerpt row."""
    cited = [c for i, c in zip(chunk_ids, chunks, strict=True) if i in answer.cited_chunks]
    others = [c for i, c in zip(chunk_ids, chunks, strict=True) if i not in answer.cited_chunks]
    rows = [r for c in cited + others for r in chunk_rows(c) if r.number == answer.number]
    if model is not None:
        rows = [r for r in rows if int(model) in r.models] or rows
    if not rows:
        return None
    return vendor_to_offset(rows[0].number, rows[0].id_row), rows[0].id_row


def question_path(question: str) -> str | None:
    """The dbus path, only if the question text itself names it, e.g. (/Dc/0/Voltage)."""
    found = PATH_IN_QUESTION.search(question)
    return found.group(1) if found else None


def build_prompt(question: str, chunk_ids: list[str], chunks: list[str]) -> str:
    excerpts = "\n\n".join(f"[{cid}]\n{text}" for cid, text in zip(chunk_ids, chunks, strict=True))
    return f"Question: {question}\n\nExcerpts:\n\n{excerpts}"


def cost_usd(usage: RunUsage, row: ModelRow) -> float:
    return (usage.input_tokens * row.usd_in + usage.output_tokens * row.usd_out) / 1e6


def answer_line(question_id: str, outcome: Outcome, retrieval: dict, row: ModelRow,
                k: int = K, model: str | None = None) -> dict:
    """One line for grade.py, plus the cited ids, tokens and the error if any."""
    a = outcome.answer
    extra = {}
    if isinstance(a, SunSpecAnswer):
        mapped = None if a.not_found else sunspec_offset(
            a, retrieval["retrieved_ids"][:k], retrieval["retrieved"][:k], model)
        graded = None if mapped is None else {
            "address": mapped[0], "type": a.type, "scale": a.scale, "unit": a.unit}
        if mapped is not None:
            extra = {"vendor_number": a.number, "id_row": mapped[1]}
    else:
        graded = None if a is None or a.not_found else {
            "address": a.address, "type": a.type, "scale": a.scale, "unit": a.unit}
    line = {"id": question_id, "answer": graded, **extra,
            "retrieved": retrieval["retrieved"][:k],
            "retrieved_ids": retrieval["retrieved_ids"][:k],
            "cited": a.cited_chunks if a else [],
            "model": row.name,
            "input_tokens": outcome.usage.input_tokens,
            "output_tokens": outcome.usage.output_tokens,
            "requests": outcome.usage.requests,
            "seconds": round(outcome.seconds, 3),
            "cost_usd": round(cost_usd(outcome.usage, row), 6)}
    if outcome.error:
        line["error"] = outcome.error
    if outcome.rejections:
        line["rejections"] = list(outcome.rejections)
    return line


# ---- the deterministic stub model ---------------------------------------------------

PATH_IN_QUESTION = re.compile(r"\((/[^)\s]+)\)")
SERVICE = re.compile(r"com\.victronenergy\.\w+")
CHUNK = re.compile(r"^\[([\w-]+)\]$")


def stub_answer(prompt: str) -> RegisterAnswer:
    """Copy the row whose service and path the question names; else abstain."""
    question = prompt.split("\n\nExcerpts:", 1)[0]
    path, service = PATH_IN_QUESTION.search(question), SERVICE.search(question)
    if not (path and service):
        return RegisterAnswer(not_found=True)
    chunk_id = ""
    for line in prompt.splitlines():
        head = CHUNK.match(line)
        if head:
            chunk_id = head.group(1)
            continue
        row = field_row(line)          # whole rows only (audit 2026-12-18)
        if row and row.service == service.group() and row.path == path.group(1):
            return RegisterAnswer(not_found=False, address=row.address, type=row.type,
                                  scale=row.scale, unit=row.unit, cited_chunks=[chunk_id])
    return RegisterAnswer(not_found=True)


POINT_IN_QUESTION = re.compile(r"SunSpec model (\d+)\b.*?\bthe point (\w+)")


def stub_sunspec(prompt: str) -> SunSpecAnswer:
    """Copy the first excerpt row of the named model whose point is the named point
    (Fronius: Name cell; SMA: "(point)" in the description); else abstain."""
    question = prompt.split("\n\nExcerpts:", 1)[0]
    named = POINT_IN_QUESTION.search(question)
    if not named:
        return SunSpecAnswer(not_found=True)
    model, point = int(named.group(1)), named.group(2)
    for block in prompt.split("\n\n")[1:]:
        lines = block.splitlines()
        head = CHUNK.match(lines[0]) if lines else None
        if not head:
            continue
        text = "\n".join(lines[1:])
        for r in chunk_rows(text):
            cells = [c.strip() for c in r.text.split("|")]
            if model not in r.models:
                continue
            if len(cells) >= 10 and cells[4] == point:          # Fronius columns
                return SunSpecAnswer(not_found=False, number=r.number, type=cells[6],
                                     scale=cells[8], unit=cells[7],
                                     cited_chunks=[head.group(1)])
            if len(cells) == 4 and f"({point})" in cells[0]:     # SMA columns
                return SunSpecAnswer(not_found=False, number=r.number, type=cells[2],
                                     scale="", unit="", cited_chunks=[head.group(1)])
    return SunSpecAnswer(not_found=True)


def _last_user_text(messages: list[ModelMessage]) -> str:
    for message in reversed(messages):
        for part in getattr(message, "parts", []):
            if getattr(part, "part_kind", "") == "user-prompt":
                return str(part.content)
    return ""


def _stub_function(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    prompt = _last_user_text(messages)
    sunspec = prompt.startswith("Question: In SunSpec") or "SunSpec model" in \
        prompt.split("\n\nExcerpts:", 1)[0]
    answer = stub_sunspec(prompt) if sunspec else stub_answer(prompt)
    return ModelResponse(parts=[TextPart(answer.model_dump_json())])


# ---- configuration --------------------------------------------------------------------
# Prices: Anthropic first-party list prices, USD per million tokens, from the claude-api
# skill's model table (cached 2026-11-03); Haiku 5.5's price holds for prompts up to
# 100K tokens. No temperature: these models reject non-default sampling values.

MODELS = {
    "stub": ModelRow("stub", FunctionModel(_stub_function, model_name="stub")),
    "haiku": ModelRow("haiku", "anthropic:claude-haiku-5-5", 0.10, 0.50,
                      {"anthropic_effort": "low", "max_tokens": 4000}, max_usd=0.50),
    "sonnet": ModelRow("sonnet", "anthropic:claude-sonnet-5-5", 2.00, 10.00,
                       {"anthropic_effort": "low", "max_tokens": 4000}, max_usd=2.00),
}


def make_agent(source: str = "victron") -> Agent:
    """One agent per source (victron: RegisterAnswer; sunspec: SunSpecAnswer); the model
    is chosen per run."""
    sunspec = source == "sunspec"
    agent = Agent(output_type=NativeOutput(SunSpecAnswer if sunspec else RegisterAnswer),
                  deps_type=Context,
                  instructions=SUNSPEC_INSTRUCTIONS if sunspec else INSTRUCTIONS,
                  retries={"tools": 0, "output": OUTPUT_RETRIES})

    @agent.output_validator
    def _validate(ctx: RunContext[Context], answer):
        deps = ctx.deps
        if sunspec:
            found = sunspec_problems(answer, deps.chunk_ids, deps.chunks, deps.service)
        else:
            found = (problems(answer, deps.chunk_ids)
                     or row_problems(answer, deps.chunks, deps.service, deps.path))
        if found:
            deps.rejections.append("; ".join(found))
            raise ModelRetry("Invalid answer: " + "; ".join(found))
        return answer

    return agent


# ---- imperative shell ------------------------------------------------------------------

NO_CREDENTIAL = ("No Anthropic credential found: set ANTHROPIC_API_KEY in this shell or sign "
                 "in once with `ant auth login` (see notes/day4.md section 4).")


class NoCredential(Exception):
    """Neither ANTHROPIC_API_KEY nor any other credential of the SDK's chain is there."""


def api_model(model: object, environ=os.environ, client_factory=AsyncAnthropic) -> object:
    """The model to run. With ANTHROPIC_API_KEY set (or a Model instance) unchanged;
    else an AnthropicModel on a key-less client, so the SDK resolves its credential chain
    (ANTHROPIC_AUTH_TOKEN, ANTHROPIC_PROFILE, federation, the `ant auth login` profile).
    Raises NoCredential if the chain finds nothing."""
    if not isinstance(model, str) or environ.get("ANTHROPIC_API_KEY"):
        return model
    try:
        client = client_factory()
    except AnthropicError as exc:          # e.g. ANTHROPIC_CONFIG_DIR set, no profile there
        raise NoCredential(f"{NO_CREDENTIAL} SDK: {exc}") from exc
    if client.credentials is None and not client.auth_token and not client.api_key:
        raise NoCredential(NO_CREDENTIAL)  # the SDK would fail only at the first request
    model_id = model.removeprefix("anthropic:")
    return AnthropicModel(model_id, provider=AnthropicProvider(anthropic_client=client))


def answer_question(agent: Agent, row: ModelRow, question: str,
                    chunk_ids: list[str], chunks: list[str],
                    service: str | None = None, path: str | None = None) -> Outcome:
    """The one model call. Two failed validations give answer=None plus the error."""
    usage = RunUsage()
    start = time.perf_counter()
    deps = Context(chunk_ids, chunks, service, path)
    try:
        result = agent.run_sync(build_prompt(question, chunk_ids, chunks), model=row.model,
                                deps=deps, model_settings=row.settings or None,
                                usage=usage)
        return Outcome(result.output, usage, time.perf_counter() - start,
                       rejections=tuple(deps.rejections))
    except UnexpectedModelBehavior as exc:
        return Outcome(None, usage, time.perf_counter() - start, f"invalid: {exc}",
                       tuple(deps.rejections))


def run(row: ModelRow, retrieval: list[dict], questions: list[dict],
        agent: Agent | None = None, row_check: bool = True,
        agents: dict[str, Agent] | None = None) -> list[dict]:
    """Answers every question. With row_check, the caller's keys go to the validator:
    the question's `device` as service (SunSpec: the model), and the path only if the
    question text names it. `agent` (one agent for all) is kept for the day-4/5 tests."""
    agents = agents or {}
    by_id = {r["id"]: r for r in retrieval}
    lines, spent = [], 0.0
    for q in questions:
        r = by_id[q["id"]]
        source = q["source"]
        if agent is not None:
            use = agent
        else:
            use = agents.setdefault(source, make_agent(source))
        service = q.get("device") if row_check else None
        path = question_path(q["question"]) if row_check else None
        outcome = answer_question(use, row, q["question"], r["retrieved_ids"][:K],
                                  r["retrieved"][:K], service, path)
        model = q.get("device") if source == "sunspec" else None
        line = answer_line(q["id"], outcome, r, row, model=model)
        lines.append(line)
        spent += line["cost_usd"]
        if row.max_usd and spent > row.max_usd:
            print(f"stopped: run cost USD {spent:.2f} > {row.max_usd}",
                  file=sys.stderr)
            break
    return lines


def quiet_pydantic_ai() -> None:
    """No banner, and no daily version check (an unasked request to pydantic.dev)."""
    os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
    os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")


def main(model_name: str, retrieval_path: Path, questions_path: Path,
         row_check: bool = True, source: str = SOURCE, max_usd: float | None = None) -> None:
    quiet_pydantic_ai()
    row = MODELS[model_name]
    if max_usd is not None:
        row = replace(row, max_usd=max_usd)
    try:
        row = replace(row, model=api_model(row.model))
    except NoCredential as exc:
        sys.exit(str(exc))
    questions = [q for q in read_jsonl(questions_path)
                 if source == "all" or q["source"] == source]
    lines = run(row, read_jsonl(retrieval_path), questions, row_check=row_check)
    for line in lines:
        print(json.dumps(line))
    total = sum(x["cost_usd"] for x in lines)
    errors = sum("error" in x for x in lines)
    print(f"{row.name}: {len(lines)} answers, USD {total:.4f}, {errors} validation failures",
          file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("retrieval", type=Path)
    parser.add_argument("questions", type=Path)
    parser.add_argument("--no-row-check", action="store_true", help="day-4 validator")
    parser.add_argument("--source", default=SOURCE, choices=SOURCES,
                        help="questions to answer (default victron, as on days 4-5)")
    parser.add_argument("--max-usd", type=float, help="stop a run once its cost passes this")
    args = parser.parse_args()
    main(args.model, args.retrieval, args.questions, not args.no_row_check, args.source,
         args.max_usd)
