"""Redacted run files (decision 2026-12-20, notes/audit.md #6b): regrading without vendor text.

A run file (retrieval or answers, one JSON line per question) holds the retrieved chunk
texts, which include SMA and Fronius text that may not be published. `redact` writes a
copy where every chunk text is replaced by {"id": <chunk id>, "sha256": <hex of the UTF-8
text>}; answers, fields, ids, tokens, cost and timing stay as they are. A reader rebuilds
the index (README "Reproduce"), and `restore` puts the texts back by id, refusing any text
whose hash differs. grade.py then regrades the restored file as usual.

Usage (standard library; redacted outputs only under a folder named work/, which is
gitignored):
    python3 -I redact.py redact RUN.jsonl work/redacted/RUN.jsonl
    python3 -I redact.py restore runs/RUN.jsonl INDEX.sqlite [INDEX.sqlite ...] > work/r.jsonl
    python3 -I redact.py restore runs/RUN.jsonl --docs work > work/r.jsonl
    python3 -I redact.py check questions.jsonl RUN.jsonl (INDEX.sqlite ... | --docs work)
`--docs WORK` rebuilds the chunk texts of every index (days 3, 5, 6 and 8) straight from
the documents fetch.py downloaded (vendordocs.chunks_for: standard library and pdftotext,
no embedding model), so no index has to be built just to regrade. With index files
(day-4 and noisy runs use the day-3 index, days 5-7 the day-5/6 ones) the first text with
the right hash wins.
`check` redacts a stored run, restores it and prints whether the restored lines equal the
original ones and grade.py's answer report (both SunSpec hit rules) or, for a
retrieval-only file, its hit@k report is byte-identical to the one for the original.
"""

import copy
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from grade import grade, read_jsonl, report, retrieval_report  # noqa: E402
from vendordocs import chunks_for  # noqa: E402

CHUNKINGS = ("windows", "day6", "day8-sma")   # day-5 rows are inside day6


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def redact_lines(lines: list[dict]) -> list[dict]:
    """Copies of the lines with each retrieved text replaced by its chunk id and hash."""
    out = []
    for line in lines:
        line = copy.deepcopy(line)
        texts = line.get("retrieved")
        if texts:
            ids = line.get("retrieved_ids") or []
            if len(ids) != len(texts):
                raise ValueError(f"{line['id']}: {len(texts)} texts but {len(ids)} ids")
            line["retrieved"] = [{"id": i, "sha256": sha256(t)} for i, t in zip(ids, texts, strict=True)]
        out.append(line)
    return out


def restore_lines(lines: list[dict], texts: dict[str, list[str]]) -> list[dict]:
    """Copies of redacted lines with the texts put back: per entry, the first candidate
    text of its id whose hash matches. Raises if an id has none."""
    out = []
    for line in lines:
        line = copy.deepcopy(line)
        if line.get("retrieved"):
            back = []
            for entry in line["retrieved"]:
                found = [t for t in texts.get(entry["id"], []) if sha256(t) == entry["sha256"]]
                if not found:
                    raise ValueError(f"{line['id']}: no text with the right hash for chunk "
                                     f"{entry['id']} (rebuild the index the run used)")
                back.append(found[0])
            line["retrieved"] = back
        out.append(line)
    return out


def index_texts(paths: list[Path]) -> dict[str, list[str]]:
    """Chunk id -> texts, in the order of the index files given."""
    out: dict[str, list[str]] = {}
    for path in paths:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            for chunk_id, text in db.execute("SELECT id, text FROM chunks ORDER BY id"):
                out.setdefault(chunk_id, []).append(text)
        finally:
            db.close()
    return out


def doc_texts(work_dir: Path) -> dict[str, list[str]]:
    """Chunk id -> texts of every index, rebuilt from the documents (no index needed)."""
    out: dict[str, list[str]] = {}
    for chunking in CHUNKINGS:
        for chunk in chunks_for(work_dir, chunking):
            texts = out.setdefault(chunk.id, [])
            if chunk.text not in texts:
                texts.append(chunk.text)
    return out


def texts_from(args: list[str]) -> dict[str, list[str]]:
    """`--docs WORK` or one or more index files."""
    if args[:1] == ["--docs"]:
        return doc_texts(Path(args[1]))
    return index_texts([Path(p) for p in args])


def reports(questions: list[dict], lines: list[dict]) -> list[str]:
    """What grade.py prints for the file: the answer report under both SunSpec hit rules,
    or the hit@k reports for a retrieval-only file (no answer fields)."""
    if all("model" not in x and "cost_usd" not in x for x in lines):
        return [retrieval_report(questions, lines, sunspec_rows=rule) for rule in (False, True)]
    return [report(grade(questions, lines, rule), lines) for rule in (False, True)]


def under_work(path: Path) -> bool:
    return "work" in path.resolve().parts


def main(argv: list[str]) -> None:
    mode, rest = argv[0], argv[1:]
    if mode == "redact":
        source, target = Path(rest[0]), Path(rest[1])
        if not under_work(target):
            sys.exit("redacted files go under a work/ folder (gitignored); publishing is a "
                     "separate decision")
        target.parent.mkdir(parents=True, exist_ok=True)
        lines = redact_lines(read_jsonl(source))
        target.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        print(f"{target}: {len(lines)} lines", file=sys.stderr)
    elif mode == "restore":
        lines = restore_lines(read_jsonl(Path(rest[0])), texts_from(rest[1:]))
        for line in lines:
            print(json.dumps(line))
    elif mode == "check":
        questions = read_jsonl(Path(rest[0]))
        original = read_jsonl(Path(rest[1]))
        back = restore_lines(redact_lines(original), texts_from(rest[2:]))
        lines_same = back == original
        same = lines_same and reports(questions, back) == reports(questions, original)
        print(f"{rest[1]}: {'identical' if same else 'DIFFERENT'} "
              f"(lines {'identical' if lines_same else 'differ'})")
        if not same:
            sys.exit(1)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
