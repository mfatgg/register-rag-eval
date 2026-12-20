"""Day-7 fault injection: rewrites a retrieval file for one test condition.

A test switch, not part of the pipeline: retrieve.py and answer.py are unchanged; this
script writes a retrieval file that answer.py (or graph.py) then reads as usual. Rules in
notes/day7.md section 0.2. Only the `oracle` and `gold_removed` modes read a question's
`expected` field (through grade.is_gold); `real` and `noisy` never do.

Modes (base = the day-6 final retrieval, work/day6/hybrid-filter.jsonl):
    real          the base, unchanged
    oracle        every gold chunk of the day-6 index that passes the real filter, first
    gold_removed  the base minus its gold chunks (ranks 6-10 move up)
    noisy         the day-3 method: Victron work/day3/retrieval.jsonl, SunSpec
                  work/day6/dense.jsonl (no day-3 SunSpec corpus)

Usage (system python3 is enough; standard library only):
    python3 -I faults.py oracle WORK questions.jsonl > WORK/day7/oracle-retrieval.jsonl
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from grade import is_gold, read_jsonl  # noqa: E402

MODES = ("real", "oracle", "gold_removed", "noisy")
K = 10              # chunks per line in every output (the answer stage takes 5)
MAX_GOLD = 5


def _line(question_id: str, ids: list[str], texts: list[str], mode: str) -> dict:
    return {"id": question_id, "answer": None, "retrieved": texts[:K],
            "retrieved_ids": ids[:K], "condition": mode}


def passes_filter(question: dict, service: str) -> bool:
    """The real configuration's filter: the question's device is one of the services."""
    return question.get("device", "") in service.split(",")


def oracle(question: dict, base: dict, index: list[tuple[str, str, str]]) -> dict:
    """Gold chunks first (those in the base in base order, then the index's in index
    order, at most 5), then the base's other chunks in rank order."""
    if not question["answerable"]:
        return _line(question["id"], base["retrieved_ids"], base["retrieved"], "oracle")
    pairs = list(zip(base["retrieved_ids"], base["retrieved"], strict=True))
    in_base = [(i, t) for i, t in pairs if is_gold(question, t)]
    seen = {i for i, _ in in_base}
    from_index = [(i, t) for i, t, s in index
                  if i not in seen and passes_filter(question, s) and is_gold(question, t)]
    gold = (in_base + from_index)[:MAX_GOLD]
    gold_ids = {i for i, _ in gold}
    rest = [(i, t) for i, t in pairs if i not in gold_ids and not is_gold(question, t)]
    out = gold + rest
    return _line(question["id"], [i for i, _ in out], [t for _, t in out], "oracle")


def gold_removed(question: dict, base: dict) -> dict:
    """The base minus every gold chunk, for answerable questions."""
    pairs = list(zip(base["retrieved_ids"], base["retrieved"], strict=True))
    if question["answerable"]:
        pairs = [(i, t) for i, t in pairs if not is_gold(question, t)]
    return _line(question["id"], [i for i, _ in pairs], [t for _, t in pairs],
                 "gold_removed")


def real(question: dict, base: dict) -> dict:
    return _line(question["id"], base["retrieved_ids"], base["retrieved"], "real")


def noisy(question: dict, day3: dict, dense: dict) -> dict:
    """Victron: the day-3 baseline line; SunSpec: the day-6 dense, unfiltered line."""
    src = day3 if question["source"] == "victron" else dense
    r = src[question["id"]]
    return _line(question["id"], r["retrieved_ids"], r["retrieved"], "noisy")


def load_index(path: Path) -> list[tuple[str, str, str]]:
    """(id, text, service) of every chunk, in id order; no vectors needed."""
    with sqlite3.connect(path) as db:
        return list(db.execute("SELECT id, text, service FROM chunks ORDER BY id"))


def by_id(path: Path) -> dict[str, dict]:
    return {r["id"]: r for r in read_jsonl(path)}


def build(mode: str, questions: list[dict], work: Path) -> list[dict]:
    if mode == "noisy":
        day3, dense = by_id(work / "day3/retrieval.jsonl"), by_id(work / "day6/dense.jsonl")
        return [noisy(q, day3, dense) for q in questions]
    base = by_id(work / "day6/hybrid-filter.jsonl")
    if mode == "real":
        return [real(q, base[q["id"]]) for q in questions]
    if mode == "gold_removed":
        return [gold_removed(q, base[q["id"]]) for q in questions]
    index = load_index(work / "day6/index.sqlite")
    return [oracle(q, base[q["id"]], index) for q in questions]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("work", type=Path)
    parser.add_argument("questions", type=Path)
    args = parser.parse_args()
    for line in build(args.mode, read_jsonl(args.questions), args.work):
        print(json.dumps(line))
