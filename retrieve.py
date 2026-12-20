"""Retrieval: top-k chunks per Victron question.

Needs the day-3 venv and an index from index.py.
Day 3 (baseline, windows, dense, no filter):
    work/venv-day3/env/bin/python -I retrieve.py work questions.jsonl > work/day3/retrieval.jsonl
Day 5 (row chunks; mode dense|bm25|hybrid; --filter passes the question's `device` field
as the service filter, the caller's side of the API, not parsed from the question text):
    work/venv-day3/env/bin/python -I retrieve.py work questions.jsonl \
        --index day5 --mode hybrid --filter > work/day5/hybrid-filter.jsonl
Day 6 (Victron and SunSpec in one index; --source all; the filter passes the SunSpec
question's model id, which matches the vendor chunks' service):
    work/venv-day3/env/bin/python -I retrieve.py work questions.jsonl \
        --index day6 --mode hybrid --filter --source all > work/day6/hybrid-filter.jsonl
Then: python3 -I grade.py --retrieval [--sunspec-rows] questions.jsonl <file>
"""

import argparse
import json
import resource
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from grade import read_jsonl  # noqa: E402
from index import MEMORY_CAP, open_model  # noqa: E402
from search import MODES, answer_line, load, search  # noqa: E402

K = 10
SOURCE = "victron"      # default (days 3-5); day 6: --source all


def main(work_dir: Path, questions_path: Path, index: str, mode: str,
         use_filter: bool, source: str = SOURCE) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_CAP, MEMORY_CAP))
    questions = [q for q in read_jsonl(questions_path)
                 if source == "all" or q["source"] == source]
    with sqlite3.connect(work_dir / index / "index.sqlite") as db:
        rows = load(db)
    model = open_model(work_dir)
    for q in questions:
        start = time.perf_counter()
        query = next(iter(model.query_embed([q["question"]]))).tolist()
        service = q["device"] if use_filter else None
        hits = search(q["question"], query, rows, K, mode, service)
        line = answer_line(q["id"], hits, time.perf_counter() - start)
        line["config"] = {"index": index, "mode": mode, "service": service}
        print(json.dumps(line))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("work_dir", type=Path)
    parser.add_argument("questions", type=Path)
    parser.add_argument("--index", default="day3", help="work/<index>/index.sqlite")
    parser.add_argument("--mode", default="dense", choices=MODES)
    parser.add_argument("--filter", action="store_true", help="filter by the question's device")
    parser.add_argument("--source", default=SOURCE, choices=("victron", "sunspec", "all"))
    args = parser.parse_args()
    main(args.work_dir, args.questions, args.index, args.mode, args.filter, args.source)
