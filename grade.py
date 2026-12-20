"""Deterministic grader: answers.jsonl against questions.jsonl. No LLM as judge.

Answer line: {"id": "q001",
              "answer": {"address": 842, "type": "int16", "scale": "1", "unit": "W"}
                        or null (= "not found"),
              "retrieved": ["chunk text", ...],   # optional, ranked
              "seconds": 1.2, "cost_usd": 0.001}  # optional

Matching rules (fixed on day 2, before any system answered):
- address: integer equality.
- type: case-insensitive, spaces ignored ("INT16" = "int16").
- scale: numbers compare as numbers ("0.10" = "0.1", 10 = "10"); scale-factor
  point names compare case-insensitively; "", null, "-", "none", "n/a" all mean
  "no scale" and only match an expected "".
- unit: case-insensitive, spaces collapsed; empty forms as for scale.
- A question with several expected answers (a path at two addresses) takes
  the best-matching one.
- Missing answer lines count as "not found"; a repeated or unknown id raises (audit).
- confident-wrong: an answer was given (not null) and it is not fully correct,
  or it was given to an unanswerable question.
- retrieval hit@5 (answerable questions with `retrieved` only): one of the
  first five chunks contains the point name as a whole token and, for Victron,
  also the expected address (anywhere in the chunk; with row chunks that is the row).
  SunSpec: the point name only, unless `--sunspec-rows` (below).
- `--sunspec-rows` (day 6, explicit; off by default, so day 2-5 numbers are unchanged):
  a SunSpec hit needs a chunk whose header names the question's model and that holds a
  row at the expected offset, the vendor number mapped by vendordocs.vendor_to_offset
  (number - the number printed for the model's ID row). The point name is not needed
  (vendors rename points, e.g. SMA's PPVphA for PhVphA). Victron is unchanged.

Retrieval-only runs (day 3, no answer stage yet): `--retrieval` reports only
hit@1/@5/@10 with the same hit rule, over the answerable questions whose line
carries `retrieved`. Answer fields are not graded in this mode.

Usage: python3 -I grade.py [--sunspec-rows] questions.jsonl answers.jsonl
       python3 -I grade.py --retrieval [--sunspec-rows] questions.jsonl retrieval.jsonl
"""

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from corpus import field_rows  # noqa: E402
from vendordocs import chunk_rows, offsets_in, vendor_to_offset  # noqa: E402

FIELDS = ("address", "type", "scale", "unit")
EMPTY = {"", "-", "none", "n/a", "null"}


@dataclass(frozen=True)
class Result:
    id: str
    source: str
    kind: str
    answerable: bool
    abstained: bool
    fields: dict[str, bool]     # empty for unanswerable questions
    fully_correct: bool         # for unanswerable: correct abstention
    confident_wrong: bool
    hit5: bool | None           # None when no retrieval data
    cause: str | None = None    # day 7: why a result is not fully correct (CAUSES)


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def match_address(expected, given) -> bool:
    try:
        return int(_text(given)) == int(expected)
    except ValueError:
        return False


def match_type(expected, given) -> bool:
    return _text(given).replace(" ", "").lower() == _text(expected).replace(" ", "").lower()


def match_scale(expected, given) -> bool:
    e, g = _text(expected), _text(given)
    if e.lower() in EMPTY or g.lower() in EMPTY:
        return e.lower() in EMPTY and g.lower() in EMPTY
    en, gn = _number(e), _number(g)
    if en is not None and gn is not None:
        return en == gn
    return e.lower() == g.lower()


def match_unit(expected, given) -> bool:
    e = " ".join(_text(expected).lower().split())
    g = " ".join(_text(given).lower().split())
    if e in EMPTY or g in EMPTY:
        return e in EMPTY and g in EMPTY
    return e == g


MATCHERS = {"address": match_address, "type": match_type, "scale": match_scale,
            "unit": match_unit}


def field_matches(expected: dict, answer: dict) -> dict[str, bool]:
    return {f: MATCHERS[f](expected[f], answer.get(f)) for f in FIELDS}


def retrieval_hit(question: dict, chunks: list[str], k: int = 5,
                  sunspec_rows: bool = False) -> bool:
    if sunspec_rows and question["source"] == "sunspec":
        model = int(question["device"])
        offsets = {e["address"] for e in question["expected"]}
        return any(offsets & offsets_in(chunk, model) for chunk in chunks[:k])
    point = re.escape(question["point"])
    token = re.compile(rf"(?<![\w/]){point}(?![\w/])")
    for chunk in chunks[:k]:
        if not token.search(chunk):
            continue
        if question["source"] != "victron":
            return True
        if any(re.search(rf"(?<!\d){e['address']}(?!\d)", chunk) for e in question["expected"]):
            return True
    return False


# ---- day 7: error causes (notes/day7.md section 0.1) ----------------------------------------

CAUSES = ("retrieval_miss", "document_vs_standard", "model_error")
SMA_GLUED = re.compile(r"\bin (\S+) \(\d+\)")
# Audit 2026-12-18 (notes/audit.md, open point 2): the SMA PDF prints the unit on the baseline
# and the scale-factor point name right after it as a raised, smaller word (superscript),
# e.g. unit V with superscript V_SF; `pdftotext -layout` joins the two ("VV_SF"). The
# unit symbols that the PDF prints before such a superscript (bbox survey of all pages):
SMA_UNITS = ("°C*10", "°C", "var", "VA", "Wh", "Hz", "Ω", "W", "V", "A")
# Day 8 (decision 2026-12-20): vendordocs renders the superscript apart, "in V, scale
# factor V_SF (40199)"; such text is read as it stands. split_sma_unit stays for the
# day-6/7 indexes and stored runs, which hold the glued text.
SMA_RENDERED = re.compile(r"\bin (\S+), scale factor (\S+) \(\d+\)")


def split_sma_unit(glued: str) -> tuple[str, str]:
    """(unit, scale) of SMA's glued text. Rule: the unit is the longest symbol of
    SMA_UNITS that starts the string (case-sensitive) and is followed by nothing or by a
    name ending in "_SF"; the rest is the scale-factor name. A string with no such unit
    is a scale-factor name if it ends in "_SF", else a unit. Reproduces the PDF's own
    baseline/superscript split on every pair of the survey (tests/test_audit.py)."""
    for unit in sorted(SMA_UNITS, key=len, reverse=True):
        rest = glued[len(unit):]
        if glued.startswith(unit) and (rest == "" or rest.endswith("_SF")):
            return unit, rest
    return ("", glued) if glued.endswith("_SF") else (glued, "")


def _squash(value) -> str:
    return "".join(_text(value).lower().split())


def is_gold(question: dict, chunk: str) -> bool:
    """The chunk holds the expected row (day-2 rule; SunSpec: the day-6 row rule)."""
    return retrieval_hit(question, [chunk], 1, sunspec_rows=True)


def gold_rows(question: dict, chunk: str) -> list[dict]:
    """What the chunk's rows at the expected position say: address, type, scale, unit.
    SMA's glued unit+scale text is split by split_sma_unit (audit 2026-12-18); day-8
    text names the scale factor apart and is read as it stands. SMA rows carry
    "sma": True."""
    addresses = {e["address"] for e in question["expected"]}
    out = []
    if question["source"] == "victron":
        return [{"address": r.address, "type": r.type, "scale": r.scale, "unit": r.unit}
                for r in field_rows(chunk)
                if r.address in addresses and r.path == question["point"]]
    model = int(question["device"])
    for row in chunk_rows(chunk):
        offset = vendor_to_offset(row.number, row.id_row)
        if model not in row.models or offset not in addresses:
            continue
        cells = [c.strip() for c in row.text.split("|")]
        if len(cells) >= 10:                                   # Fronius
            out.append({"address": offset, "type": cells[6], "scale": cells[8],
                        "unit": cells[7]})
        elif len(cells) >= 3:                                  # SMA
            rendered = SMA_RENDERED.search(cells[0])
            glued = SMA_GLUED.search(cells[0])
            unit, scale = (rendered.groups() if rendered
                           else split_sma_unit(glued.group(1)) if glued else ("", ""))
            out.append({"address": offset, "type": cells[2], "scale": scale,
                        "unit": unit, "sma": True})
    return out


def _empty(value) -> bool:
    return _squash(value) in EMPTY


def agrees(row: dict, answer: dict) -> bool:
    """An answer (or a truth entry) says what the gold row says (notes/day7.md 0.1)."""
    if not (match_address(row["address"], answer.get("address"))
            and match_type(row["type"], answer.get("type"))):
        return False
    return (match_scale(row["scale"], answer.get("scale"))
            and match_unit(row["unit"], answer.get("unit")))


def cause(question: dict, answer: dict | None, chunks: list[str] | None) -> str:
    """The one cause of a result that is not fully correct (the caller checks that)."""
    if not question["answerable"]:
        return "model_error"
    gold = [c for c in chunks or [] if is_gold(question, c)]
    if not gold:
        return "retrieval_miss"
    if answer is not None:
        rows = [r for c in gold for r in gold_rows(question, c)]
        deviating = [r for r in rows if not any(agrees(r, e) for e in question["expected"])]
        if any(agrees(r, answer) for r in deviating):
            return "document_vs_standard"
    return "model_error"


def is_redacted(chunks: list | None) -> bool:
    """A redact.py copy: each retrieved text replaced by {"id", "sha256"}."""
    return bool(chunks) and any(isinstance(c, dict) for c in chunks)


REDACTED_NOTE = ("causes and retrieval hit@5: not computed, the run file is redacted "
                 "(chunk texts replaced by hashes); put the texts back with "
                 "`redact.py restore` and grade the restored file")


def grade_one(question: dict, answer_line: dict | None,
              sunspec_rows: bool = False, redacted: bool = False) -> Result:
    """One result. `redacted` (a redact.py copy, texts replaced by hashes): the answer
    metrics only; hit@5 and the cause need the chunk texts and stay None."""
    answer = (answer_line or {}).get("answer")
    abstained = answer is None
    chunks = (answer_line or {}).get("retrieved")
    redacted = redacted or is_redacted(chunks)
    base = dict(id=question["id"], source=question["source"], kind=question["kind"],
                answerable=question["answerable"], abstained=abstained)
    if not question["answerable"]:
        return Result(**base, fields={}, fully_correct=abstained,
                      confident_wrong=not abstained, hit5=None,
                      cause=None if abstained or redacted else cause(question, answer, chunks))
    if abstained:
        fields = {f: False for f in FIELDS}
    else:
        fields = max((field_matches(e, answer) for e in question["expected"]),
                     key=lambda m: sum(m.values()))
    full = all(fields.values())
    hit = (retrieval_hit(question, chunks, 5, sunspec_rows)
           if chunks is not None and not redacted else None)
    return Result(**base, fields=fields, fully_correct=full,
                  confident_wrong=not abstained and not full, hit5=hit,
                  cause=None if full or redacted else cause(question, answer, chunks))


def answers_by_id(questions: list[dict], answers: list[dict]) -> dict[str, dict]:
    """One line per id. Unknown or repeated ids raise (audit 2026-12-18: a repeated line,
    e.g. from a resumed run appended to the same file, used to win silently)."""
    by_id: dict[str, dict] = {}
    for a in answers:
        if a["id"] in by_id:
            raise ValueError(f"more than one answer line for {a['id']}")
        by_id[a["id"]] = a
    unknown = set(by_id) - {q["id"] for q in questions}
    if unknown:
        raise ValueError(f"answers for unknown ids: {sorted(unknown)}")
    return by_id


def grade(questions: list[dict], answers: list[dict],
          sunspec_rows: bool = False) -> list[Result]:
    by_id = answers_by_id(questions, answers)
    redacted = any(is_redacted(a.get("retrieved")) for a in answers)
    return [grade_one(q, by_id.get(q["id"]), sunspec_rows, redacted) for q in questions]


def _rate(hits: int, total: int) -> str:
    return f"{hits}/{total} ({100 * hits / total:.0f}%)" if total else "-"


def summary(results: list[Result]) -> dict[str, str]:
    """The metrics (README, "What is measured") as display strings."""
    ans = [r for r in results if r.answerable]
    una = [r for r in results if not r.answerable]
    with_retrieval = [r for r in ans if r.hit5 is not None]
    rows = {f"field {f}": _rate(sum(r.fields[f] for r in ans), len(ans)) for f in FIELDS}
    rows.update({
        "fully correct": _rate(sum(r.fully_correct for r in ans), len(ans)),
        "correct abstention": _rate(sum(r.fully_correct for r in una), len(una)),
        "false abstention": _rate(sum(r.abstained for r in ans), len(ans)),
        "confident-wrong": _rate(sum(r.confident_wrong for r in results), len(results)),
        "retrieval hit@5": _rate(sum(bool(r.hit5) for r in with_retrieval), len(with_retrieval)),
    })
    return rows


def costs(answers: list[dict]) -> dict[str, str]:
    seconds = [a["seconds"] for a in answers if "seconds" in a]
    dollars = [a["cost_usd"] for a in answers if "cost_usd" in a]
    out = {}
    if seconds:
        out["seconds per question"] = f"{sum(seconds) / len(seconds):.2f}"
    if dollars:
        out["cost per 100 questions (USD)"] = f"{100 * sum(dollars) / len(dollars):.2f}"
    return out


def report(results: list[Result], answers: list[dict]) -> str:
    groups = {"all": results}
    for key in ("victron", "sunspec"):
        groups[key] = [r for r in results if r.source == key]
    for key in ("generated", "hard", "unanswerable"):
        groups[key] = [r for r in results if r.kind == key]
    tables = {name: summary(rs) for name, rs in groups.items()}
    names = list(groups)
    lines = ["| Metric | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    for metric in tables["all"]:
        lines.append(f"| {metric} | " + " | ".join(tables[n][metric] for n in names) + " |")
    lines += [f"| {k} | {v} |" + " |" * (len(names) - 1) for k, v in costs(answers).items()]
    wrong = [r.id for r in results if r.confident_wrong]
    lines.append(f"\nconfident-wrong ids: {', '.join(wrong) or 'none'}")
    redacted = any(is_redacted(a.get("retrieved")) for a in answers)
    lines.append(REDACTED_NOTE if redacted else cause_report(results))
    return "\n".join(lines)


def cause_counts(results: list[Result]) -> dict[str, list[str]]:
    """Ids per cause (day 7), over every result that is not fully correct."""
    return {c: [r.id for r in results if r.cause == c] for c in CAUSES}


def cause_report(results: list[Result]) -> str:
    return "\n".join(f"cause {c}: {len(ids)} ({', '.join(ids) or '-'})"
                     for c, ids in cause_counts(results).items())


def retrieval_report(questions: list[dict], answers: list[dict],
                     ks: tuple[int, ...] = (1, 5, 10), sunspec_rows: bool = False) -> str:
    """hit@k per group for a retrieval-only run; answer fields are ignored."""
    if any(is_redacted(a.get("retrieved")) for a in answers):
        raise ValueError(REDACTED_NOTE)
    by_id = answers_by_id(questions, answers)
    scored = [(q, by_id[q["id"]]["retrieved"]) for q in questions
              if q["answerable"] and "retrieved" in by_id.get(q["id"], {})]
    groups = {"all": scored}
    for key in ("victron", "sunspec"):
        groups[key] = [(q, c) for q, c in scored if q["source"] == key]
    for key in ("generated", "hard"):
        groups[key] = [(q, c) for q, c in scored if q["kind"] == key]
    names = list(groups)
    lines = ["| Metric | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    for k in ks:
        cells = [_rate(sum(retrieval_hit(q, c, k, sunspec_rows) for q, c in groups[n]),
                       len(groups[n]))
                 for n in names]
        lines.append(f"| retrieval hit@{k} | " + " | ".join(cells) + " |")
    lines += [f"| {k} | {v} |" + " |" * (len(names) - 1) for k, v in costs(answers).items()]
    missed = [q["id"] for q, c in scored if not retrieval_hit(q, c, max(ks), sunspec_rows)]
    lines.append(f"\nmissed at {max(ks)}: {', '.join(missed) or 'none'}")
    return "\n".join(lines)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def main(questions_path: Path, answers_path: Path, sunspec_rows: bool = False) -> None:
    questions, answers = read_jsonl(questions_path), read_jsonl(answers_path)
    print(report(grade(questions, answers, sunspec_rows), answers))
    if sunspec_rows:
        print("SunSpec hit rule: --sunspec-rows (model and offset)")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--sunspec-rows"]
    rows_rule = len(args) < len(sys.argv) - 1
    if args[0] == "--retrieval":
        print(retrieval_report(read_jsonl(Path(args[1])), read_jsonl(Path(args[2])),
                               sunspec_rows=rows_rule))
        if rows_rule:
            print("SunSpec hit rule: --sunspec-rows (model and offset)")
    else:
        main(Path(args[0]), Path(args[1]), rows_rule)
