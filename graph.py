"""Day-7 LangGraph variant of the answer stage (PLAN day 11, moved forward).

The same retrieval lines, the same Pydantic AI agent (instructions, RegisterAnswer /
SunSpecAnswer, validator with row check and its one output retry) and the same answer
lines for grade.py as answer.py. What the graph adds is one control-flow step:

    retrieve (top 5) -> answer -> validate -> accept
                                           -> widen (ranks 1-10, once) -> answer -> validate
                                           -> not found

`validate` is deterministic: an answer that is not `not_found` is accepted; a not_found
answer or a twice-failed validation widens once, then ends as "not found". Rules in
notes/day7.md section 0.4. The question's `expected` field is never read here.

Usage (day-3 venv plus requirements-day7.txt):
    work/venv-day3/env/bin/python -I graph.py haiku work/day7/real-retrieval.jsonl \
        questions.jsonl --source all --max-usd 0.05 > work/day7/graph-real.jsonl
"""

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic_ai import Agent
from pydantic_ai.usage import RunUsage

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

import answer  # noqa: E402
from answer import (MODELS, ModelRow, NoCredential, Outcome, answer_line,  # noqa: E402
                    answer_question, api_model, make_agent, question_path)
from grade import read_jsonl  # noqa: E402

K = answer.K             # first attempt: the same top 5 as answer.py
K_WIDE = 10              # the one retry: ranks 1-10 of the same retrieval line


class State(TypedDict, total=False):
    question: str
    source: str
    service: str | None
    path: str | None
    retrieval: dict
    k: int
    outcomes: list[Outcome]


def accepted(outcome: Outcome) -> bool:
    """validate: an answer that is not not_found (the agent's validator already ran)."""
    return outcome.answer is not None and not outcome.answer.not_found


def route(state: State) -> str:
    if accepted(state["outcomes"][-1]):
        return "accept"
    return "give_up" if state["k"] >= K_WIDE else "widen"


def build_graph(agents: dict[str, Agent], row: ModelRow):
    """The compiled graph; one invocation answers one question."""

    def retrieve(state: State) -> dict:
        return {"k": K, "outcomes": []}

    def answer_node(state: State) -> dict:
        r, k = state["retrieval"], state["k"]
        source = state["source"]
        agent = agents.setdefault(source, make_agent(source))
        outcome = answer_question(agent, row, state["question"], r["retrieved_ids"][:k],
                                  r["retrieved"][:k], state["service"], state["path"])
        return {"outcomes": state["outcomes"] + [outcome]}

    def validate(state: State) -> dict:
        return {}

    def widen(state: State) -> dict:
        return {"k": K_WIDE}

    g = StateGraph(State)
    g.add_node("retrieve", retrieve)
    g.add_node("answer", answer_node)
    g.add_node("validate", validate)
    g.add_node("widen", widen)
    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "answer")
    g.add_edge("answer", "validate")
    g.add_conditional_edges("validate", route,
                            {"accept": END, "give_up": END, "widen": "widen"})
    g.add_edge("widen", "answer")
    return g.compile()


def combined(outcomes: list[Outcome]) -> Outcome:
    """The last attempt's answer, with tokens, time, errors and rejections of all."""
    usage = RunUsage()
    for o in outcomes:
        usage = usage + o.usage
    last = outcomes[-1]
    return replace(last, usage=usage, seconds=sum(o.seconds for o in outcomes),
                   error="; ".join(o.error for o in outcomes if o.error),
                   rejections=tuple(x for o in outcomes for x in o.rejections))


def run_graph(row: ModelRow, retrieval: list[dict], questions: list[dict],
              agents: dict[str, Agent] | None = None, row_check: bool = True) -> list[dict]:
    """Answers every question through the graph; same caller keys and cost cap as
    answer.run."""
    agents = {} if agents is None else agents
    app = build_graph(agents, row)
    by_id = {r["id"]: r for r in retrieval}
    lines, spent = [], 0.0
    for q in questions:
        r = by_id[q["id"]]
        state = app.invoke({
            "question": q["question"], "source": q["source"],
            "service": q.get("device") if row_check else None,
            "path": question_path(q["question"]) if row_check else None,
            "retrieval": r})
        model = q.get("device") if q["source"] == "sunspec" else None
        line = answer_line(q["id"], combined(state["outcomes"]), r, row, k=state["k"],
                           model=model)
        line["attempts"] = len(state["outcomes"])
        line["widened"] = state["k"] == K_WIDE
        lines.append(line)
        spent += line["cost_usd"]
        if row.max_usd and spent > row.max_usd:
            print(f"stopped: run cost USD {spent:.2f} > {row.max_usd}", file=sys.stderr)
            break
    return lines


def main(model_name: str, retrieval_path: Path, questions_path: Path, source: str,
         max_usd: float | None) -> None:
    answer.quiet_pydantic_ai()
    row = MODELS[model_name]
    if max_usd is not None:
        row = replace(row, max_usd=max_usd)
    try:
        row = replace(row, model=api_model(row.model))
    except NoCredential as exc:
        sys.exit(str(exc))
    questions = [q for q in read_jsonl(questions_path)
                 if source == "all" or q["source"] == source]
    lines = run_graph(row, read_jsonl(retrieval_path), questions)
    for line in lines:
        print(json.dumps(line))
    total = sum(x["cost_usd"] for x in lines)
    widened = sum(x["widened"] for x in lines)
    print(f"{row.name} (graph): {len(lines)} answers, USD {total:.4f}, {widened} widened",
          file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("retrieval", type=Path)
    parser.add_argument("questions", type=Path)
    parser.add_argument("--source", default=answer.SOURCE, choices=answer.SOURCES)
    parser.add_argument("--max-usd", type=float, help="stop a run once its cost passes this")
    args = parser.parse_args()
    main(args.model, args.retrieval, args.questions, args.source, args.max_usd)
