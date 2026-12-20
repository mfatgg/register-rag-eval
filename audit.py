"""Audit 2026-12-18 (notes/audit.md): offline replays over stored run outputs. No model calls.

    validator   the day-5 row check before and after the field_row fix, on every stored
                Victron answer and every rejected address
    causes      cause labels before (DAY7 glued-string rule) and after (SMA split rule)
    cost        reported USD against tokens x the price table
    regrade     grade every stored output twice; the two reports must be byte-identical
    truth       a seeded sample of frozen expected answers against the primary files, read
                by code independent of truth.py (CSV line by ref, own JSON walk), plus
                the second rendering (Victron xlsx, SunSpec SMDX); all 10 unanswerable
                questions checked for absence in the raw files
    mutants     plant realistic bugs in a copy of grade.py and run the tests on each
                (run it with the venv python so no test is skipped)
    sma         the SMA PDF's baseline/superscript pairs (pdftotext -bbox) against
                grade.split_sma_unit on every glued string of the SMA corpus

Usage: python3 -I audit.py WORK validator|causes|cost|regrade   (standard library only)
"""

import csv
import html
import json
import random
import re
import shutil
import tempfile
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

import grade  # noqa: E402
from corpus import field_rows  # noqa: E402
from grade import (CAUSES, SMA_GLUED, grade as grade_all, read_jsonl,  # noqa: E402
                   report, split_sma_unit)
from spotcheck import norm_number, smdx_points, victron_index, xlsx_rows  # noqa: E402
from vendordocs import SMA_PDF, chunk_rows, load_chunks  # noqa: E402

QUESTIONS = Path(__file__).resolve().parent / "questions.jsonl"
# Stored answer runs of the real configuration (rows, filter, hybrid) and day 7's others.
RUNS = ([f"day5/haiku-{i}.jsonl" for i in (1, 2, 3)]
        + [f"day6/haiku-{i}.jsonl" for i in (1, 2, 3)]
        + [f"day7/{v}-{m}.jsonl" for v in ("haiku", "graph")
           for m in ("real", "oracle", "gold_removed", "noisy") if (v, m) != ("graph", "oracle")])
REJECTED = re.compile(r"(?:the row at )?address (\d+) ")
PATH_IN_QUESTION = re.compile(r"\((/[^)\s]+)\)")    # = answer.PATH_IN_QUESTION (a test checks)


def _old_register_rows(chunks: list[str]) -> list[tuple[str, int, str]]:
    """answer.register_rows as committed up to 4d08b90 (kept here only for the replay)."""
    rows = []
    for chunk in chunks:
        for line in chunk.splitlines():
            cells = [c.strip() for c in line.split("|")]
            if len(cells) >= 7 and cells[2].isdigit():
                rows.append((cells[0], int(cells[2]), cells[6]))
    return rows


def _row_ok(rows: list[tuple[str, int, str]], address: int, service, path) -> bool:
    return any(a == address and (service is None or s == service)
               and (path is None or p == path) for s, a, p in rows)


def validator(work: Path) -> None:
    questions = {q["id"]: q for q in read_jsonl(QUESTIONS)}
    for run in RUNS:
        path = work / run
        if not path.exists():
            print(f"{run}: missing")
            continue
        checked = changed = 0
        notes = []
        for line in read_jsonl(path):
            q = questions[line["id"]]
            if q["source"] != "victron":
                continue
            found = PATH_IN_QUESTION.search(q["question"])
            service, qpath = q["device"], found.group(1) if found else None
            chunks = line["retrieved"]
            addresses = [int(a) for r in line.get("rejections", [])
                         for a in REJECTED.findall(r)]
            if line["answer"] is not None:
                addresses.append(int(line["answer"]["address"]))
            new_rows = [(r.service, r.address, r.path) for c in chunks for r in field_rows(c)]
            for a in addresses:
                checked += 1
                old = _row_ok(_old_register_rows(chunks), a, service, qpath)
                new = _row_ok(new_rows, a, service, qpath)
                if old != new:
                    changed += 1
                    notes.append(f"{line['id']} address {a}: old {'pass' if old else 'reject'}"
                                 f" -> new {'pass' if new else 'reject'}")
        print(f"{run}: {checked} checked addresses, {changed} verdicts change"
              + (" (" + "; ".join(notes) + ")" if notes else ""))


def _day7_sma_split(row: dict, answer: dict) -> bool:
    """grade.agrees for SMA rows as committed up to 4d08b90 (glued-string comparison)."""
    def squash(v):
        return "".join(grade._text(v).lower().split())
    unit = "" if grade._empty(answer.get("unit")) else squash(answer.get("unit"))
    scale = "" if grade._empty(answer.get("scale")) else squash(answer.get("scale"))
    return unit + scale == squash(row["unit"] + row["scale"])


def causes(work: Path) -> None:
    """Labels under the new rule, and under the day-7 rule by patching grade.agrees for
    SMA rows (rows from gold_rows carry "sma": True)."""
    questions = read_jsonl(QUESTIONS)
    original = grade.agrees
    for run in RUNS:
        path = work / run
        if not path.exists():
            continue
        answers = read_jsonl(path)
        new = grade_all(questions, answers)

        def day7_agrees(row, answer):
            if not row.get("sma"):
                return original(row, answer)
            return (grade.match_address(row["address"], answer.get("address"))
                    and grade.match_type(row["type"], answer.get("type"))
                    and _day7_sma_split(row, answer))
        grade.agrees = day7_agrees
        try:
            old = grade_all(questions, answers)
        finally:
            grade.agrees = original
        count = {c: (sum(r.cause == c for r in old), sum(r.cause == c for r in new))
                 for c in CAUSES}
        moved = [f"{a.id} {a.cause}->{b.cause}" for a, b in zip(old, new, strict=True) if a.cause != b.cause]
        print(f"{run}: " + ", ".join(f"{c} {o}->{n}" for c, (o, n) in count.items())
              + f"; moved: {', '.join(moved) or 'none'}")


def cost(work: Path) -> None:
    """USD per line = (input x usd_in + output x usd_out) / 1e6, against the line's
    cost_usd and the run total; prices as in answer.MODELS (no Pydantic AI needed)."""
    prices = {"haiku": (0.10, 0.50), "sonnet": (2.00, 10.00), "stub": (0.0, 0.0)}
    runs = sorted(p.relative_to(work).as_posix() for d in ("day4", "day5", "day6", "day7")
                  for p in (work / d).glob("*.jsonl")
                  if not p.name.endswith("retrieval.jsonl"))
    for run in runs:
        lines = read_jsonl(work / run)
        if not lines or "cost_usd" not in lines[0]:
            continue
        usd_in, usd_out = prices[lines[0]["model"]]
        worst = max(abs((x["input_tokens"] * usd_in + x["output_tokens"] * usd_out) / 1e6
                        - x["cost_usd"]) for x in lines)
        total = sum(x["cost_usd"] for x in lines)
        tin = sum(x["input_tokens"] for x in lines)
        tout = sum(x["output_tokens"] for x in lines)
        print(f"{run}: {len(lines)} lines, in {tin} out {tout} tokens, USD {total:.4f} "
              f"(recomputed {(tin * usd_in + tout * usd_out) / 1e6:.4f}), "
              f"worst line diff {worst:.2e}")


def regrade(work: Path) -> None:
    questions = read_jsonl(QUESTIONS)
    for run in RUNS:
        path = work / run
        if not path.exists():
            continue
        answers = read_jsonl(path)
        first = report(grade_all(questions, answers), answers)
        second = report(grade_all(read_jsonl(QUESTIONS), read_jsonl(path)), read_jsonl(path))
        print(f"{run}: {'identical' if first == second else 'DIFFERENT'}")


WORD = re.compile(r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">'
                  r'(.*?)</word>')


def superscripts(bbox_html: str) -> dict[str, tuple[str, str]]:
    """glued text -> (baseline word, superscript word): the next word on the same page
    starts where the word ends (gap < 0.5 pt), its bottom is > 3 pt higher and it is
    > 2 pt shorter."""
    out = {}
    for page in bbox_html.split("<page ")[1:]:
        words = [(float(a), float(b), float(c), float(d), html.unescape(t))
                 for a, b, c, d, t in WORD.findall(page)]
        for (_x0, y0, x1, y1, t), (u0, v0, _u1, v1, n) in zip(words, words[1:], strict=False):
            if abs(u0 - x1) < 0.5 and v1 < y1 - 3 and (v1 - v0) < (y1 - y0) - 2:
                out[t + n] = (t, n)
    return out


def sma(work: Path) -> None:
    done = subprocess.run(["pdftotext", "-bbox", str(work / SMA_PDF), "-"],
                          capture_output=True, check=True)
    pairs = superscripts(done.stdout.decode("utf-8"))
    tally = Counter()
    for chunk in load_chunks(work, superscripts=False):
        for row in chunk_rows(chunk.text):
            found = SMA_GLUED.search(row.text.split("|")[0])
            if not found:
                continue
            glued = found.group(1)
            if glued in pairs:
                tally["superscript: split as in the PDF" if split_sma_unit(glued) == pairs[glued]
                      else f"superscript: WRONG {glued} -> {split_sma_unit(glued)}"] += 1
            else:
                tally[f"no superscript: {glued} -> {split_sma_unit(glued)}"] += 1
    print(f"{len(pairs)} superscript pairs in the PDF")
    for key, n in sorted(tally.items()):
        print(f"{n} {key}")


TRUTH_SEED = 20261218
TRUTH_SAMPLE = 20


def json_point(model: dict, name: str) -> tuple[int, dict] | None:
    """(offset, point) by walking the model JSON: ID = 0, sizes summed in order, into
    fixed sub-groups; a group with a count (repeating) ends the walk."""
    offset, todo, prefix = 0, [(model["group"], "")], None
    while todo:
        group, prefix = todo.pop(0)
        for point in group.get("points", []):
            if prefix + point["name"] == name:
                return offset, point
            offset += int(point["size"])
        for sub in group.get("groups", []):
            if sub.get("count") is not None:
                return None
            todo.append((sub, f"{prefix}{sub['name']}."))
    return None


def _victron_check(q: dict, e: dict, csv_lines: list[str], xlsx: dict) -> str:
    refs = [int(r.rsplit(":", 1)[1]) for r in q["ref"].split(" | ")]
    rows = [next(csv.reader([csv_lines[n - 1]])) for n in refs]
    row = next((r for r in rows if int(r[4]) == e["address"]), None)
    if row is None:
        return "MISMATCH: no CSV row at the ref with this address"
    service, path, _, unit, _, rtype, scale, _ = (c.strip() for c in row)
    diffs = [n for n, a, b in (("service", service, q["device"]), ("path", path, q["point"]),
                               ("type", rtype, e["type"]), ("scale", scale, e["scale"]),
                               ("unit", unit, e["unit"])) if a != b]
    x = xlsx.get((q["device"], e["address"]))
    if x is None:
        diffs.append("not in xlsx")
    else:
        diffs += [f"xlsx {n}" for n, a, b in (
            ("path", x["path"].strip(), q["point"]), ("type", x["type"].strip(), e["type"]),
            ("scale", norm_number(x["scale"]), norm_number(e["scale"])),
            ("unit", x["unit"].strip(), e["unit"])) if a != b]
    return "MISMATCH: " + ", ".join(diffs) if diffs else "ok (CSV line, xlsx row)"


def _sunspec_check(q: dict, e: dict, work: Path) -> str:
    model = json.loads((work / f"sunspec_json/model_{q['device']}.json").read_text("utf-8"))
    found = json_point(model, q["point"])
    if found is None:
        return "MISMATCH: point not found by the JSON walk"
    offset, point = found
    diffs = [n for n, a, b in (("offset", offset, e["address"]), ("type", point["type"], e["type"]),
                               ("scale", str(point.get("sf", "")), e["scale"]),
                               ("unit", point.get("units", ""), e["unit"])) if a != b]
    smdx_path = work / f"sunspec_smdx/smdx_{int(q['device']):05d}.xml"
    smdx = smdx_points(smdx_path).get(q["point"]) if smdx_path.exists() else None
    if smdx is None:
        note = "no SMDX point"
    else:
        diffs += [f"smdx {n}" for n, a, b in (
            ("offset", int(smdx.get("offset", -99)) + 2, e["address"]),
            ("type", smdx.get("type"), e["type"]), ("scale", smdx.get("sf", ""), e["scale"]),
            ("unit", smdx.get("units", ""), e["unit"])) if a != b]
        note = "SMDX"
    return "MISMATCH: " + ", ".join(diffs) if diffs else f"ok (JSON walk, {note})"


def truth(work: Path) -> None:
    questions = read_jsonl(QUESTIONS)
    csv_lines = (work / "victron_repo/attributes.csv").read_text("utf-8").splitlines()
    with zipfile.ZipFile(work / "victron_repo/CCGX-Modbus-TCP-register-list.xlsx") as data:
        xlsx = victron_index(xlsx_rows(data))
    answerable = [q for q in questions if q["answerable"]]
    sample = sorted(random.Random(TRUTH_SEED).sample(answerable, TRUTH_SAMPLE),
                    key=lambda q: q["id"])
    print(f"seed {TRUTH_SEED}: {len(sample)} of {len(answerable)} answerable questions")
    for q in sample:
        for e in q["expected"]:
            verdict = (_victron_check(q, e, csv_lines, xlsx) if q["source"] == "victron"
                       else _sunspec_check(q, e, work))
            print(f"{q['id']} {q['kind']} {q['device']} {q['point']} -> {e}: {verdict}")
    raw_csv = "\n".join(csv_lines)
    for q in questions:
        if q["answerable"]:
            continue
        if q["source"] == "victron":
            hits = [line for line in csv_lines
                    if (row := next(csv.reader([line]), [])) and len(row) == 8
                    and row[0].strip() == q["device"] and row[1].strip() == q["point"]]
            where = f"{len(hits)} CSV rows with this service and path"
            loose = raw_csv.count(q["point"])
            where += f"; path text anywhere in the CSV: {loose}"
        else:
            path = work / f"sunspec_json/model_{q['device']}.json"
            text = path.read_text("utf-8") if path.exists() else ""
            hits = re.findall(rf'"name": "{re.escape(q["point"])}"', text)
            where = f"{len(hits)} points named so in model_{q['device']}.json" + \
                ("" if path.exists() else " (no such model file)")
        print(f"{q['id']} unanswerable {q['device']} {q['point']}: {where}")


# (name, exact text in grade.py, replacement): one realistic bug each.
MUTANTS = [
    ("type match case-sensitive",
     '_text(given).replace(" ", "").lower() == _text(expected)',
     '_text(given).replace(" ", "") == _text(expected)'),
    ("scale numbers compared as text",
     "    if en is not None and gn is not None:\n        return en == gn\n", ""),
    ("scale: an empty side matches anything",
     "return e.lower() in EMPTY and g.lower() in EMPTY",
     "return e.lower() in EMPTY or g.lower() in EMPTY"),
    ("unit spaces not collapsed",
     'g = " ".join(_text(given).lower().split())', "g = _text(given).lower()"),
    ("address compared as text",
     "return int(_text(given)) == int(expected)", "return _text(given) == _text(expected)"),
    ("first expected answer only (no best match)",
     'for e in question["expected"]),\n                     key=', 'for e in question["expected"][:1]),\n                     key='),
    ("abstention on unanswerable scored wrong",
     "fields={}, fully_correct=abstained,", "fields={}, fully_correct=not abstained,"),
    ("confident-wrong counts abstentions",
     "confident_wrong=not abstained and not full", "confident_wrong=not full"),
    ("unanswerable answers not confident-wrong",
     "confident_wrong=not abstained, hit5=None", "confident_wrong=False, hit5=None"),
    ("hit@k off by one", "for chunk in chunks[:k]:", "for chunk in chunks[:k + 1]:"),
    ("Victron hit without the address", 'if question["source"] != "victron":', "if True:"),
    ("point matched as substring", r'rf"(?<![\w/]){point}(?![\w/])"', 'rf"{point}"'),
    ("--sunspec-rows ignored", 'if sunspec_rows and question["source"] == "sunspec":',
     'if False and question["source"] == "sunspec":'),
    ("SunSpec row hit for any model",
     "any(offsets & offsets_in(chunk, model) for chunk in chunks[:k])",
     "any(offsets & set().union(*(offsets_in(chunk, m) for m in range(1, 900))) "
     "for chunk in chunks[:k])"),
    ("vendor offset off by one in gold rows",
     "offset = vendor_to_offset(row.number, row.id_row)",
     "offset = vendor_to_offset(row.number, row.id_row) + 1"),
    ("cause: unanswerable checked after retrieval",
     '    if not question["answerable"]:\n        return "model_error"\n    gold =',
     '    gold ='),
    ("cause: deviation test dropped",
     "if any(agrees(r, answer) for r in deviating):", "if any(agrees(r, answer) for r in rows):"),
    ("cause: gold judged on the top 5 only",
     'gold = [c for c in chunks or [] if is_gold(question, c)]',
     'gold = [c for c in (chunks or [])[:5] if is_gold(question, c)]'),
    ("SMA split: shortest unit first",
     "sorted(SMA_UNITS, key=len, reverse=True)", "sorted(SMA_UNITS, key=len)"),
    ("SMA split: unit and scale swapped", "return unit, rest", "return rest, unit"),
    ("Victron gold row: unit read from the remarks cell",
     '"scale": r.scale, "unit": r.unit}', '"scale": r.scale, "unit": r.path}'),
    ("false abstention over all questions",
     '"false abstention": _rate(sum(r.abstained for r in ans), len(ans))',
     '"false abstention": _rate(sum(r.abstained for r in ans), len(results))'),
    ("repeated answer lines accepted", 'if a["id"] in by_id:', "if False:"),
]


def mutants(_work: Path) -> None:
    root = Path(__file__).resolve().parent
    source = (root / "grade.py").read_text(encoding="utf-8")
    survived = []
    for name, old, new in MUTANTS:
        if source.count(old) != 1:
            print(f"SKIP (text not found once): {name}")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "repo"
            shutil.copytree(root, copy, ignore=shutil.ignore_patterns(
                "work", "__pycache__", "attic", "spikes", "*.md"))
            (copy / "work").symlink_to(root / "work")
            (copy / "grade.py").write_text(source.replace(old, new), encoding="utf-8")
            done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                                  cwd=copy, capture_output=True, text=True)
        tail = done.stderr.strip().splitlines()[-1] if done.stderr.strip() else ""
        killed = done.returncode != 0
        if not killed:
            survived.append(name)
        print(f"{'killed  ' if killed else 'SURVIVED'} {name}: {tail}")
    print(f"{len(MUTANTS) - len(survived)} of {len(MUTANTS)} killed; survivors: "
          f"{', '.join(survived) or 'none'}")


if __name__ == "__main__":
    {"validator": validator, "causes": causes, "cost": cost,
     "regrade": regrade, "sma": sma, "mutants": mutants,
     "truth": truth}[sys.argv[2]](Path(sys.argv[1]))
