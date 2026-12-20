"""Day-1 gate: check truth facts against independent renderings of the same data.

- Victron: attributes.csv facts against the "Field list" sheet of
  CCGX-Modbus-TCP-register-list.xlsx (read with zipfile + XML, no openpyxl),
  and the service address ranges in the GX Modbus-TCP manual text.
- SunSpec: JSON-derived facts against the SMDX XML of the same model.

Prints a seeded random sample of 5 + 5 checks and the full-population mismatch
counts. Usage: python3 -I spotcheck.py work/ [seed]
"""

import hashlib
import random
from collections import Counter
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from fetch import VICTRON_MANUAL_SHA256, check_pinned, pin_warning  # noqa: E402
from truth import Fact, is_enum_unit, load_all  # noqa: E402

# Common device models (common, inverter, nameplate, settings, status, controls,
# MPPT, meters, battery): the spot-check sample is drawn from these only.
CORE_MODELS = {"1", "101", "102", "103", "111", "112", "113", "120", "121", "122", "123",
               "160", "201", "202", "203", "204", "211", "212", "213", "214", "802"}

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


@dataclass(frozen=True)
class Check:
    fact: Fact
    other: str          # what the second source says
    ok: bool


def col_index(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref).group(0)
    index = 0
    for ch in letters:
        index = index * 26 + ord(ch) - 64
    return index - 1


def xlsx_rows(data: zipfile.ZipFile, sheet: str = "xl/worksheets/sheet1.xml") -> list[list[str]]:
    """Rows of one sheet as lists of strings (shared strings resolved)."""
    shared_root = ET.fromstring(data.read("xl/sharedStrings.xml"))
    shared = ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t"))
              for si in shared_root.findall("m:si", NS)]
    rows = []
    for row in ET.fromstring(data.read(sheet)).iter(f"{{{NS['m']}}}row"):
        values: dict[int, str] = {}
        for cell in row.findall("m:c", NS):
            v = cell.find("m:v", NS)
            text = "" if v is None else v.text or ""
            if cell.get("t") == "s":
                text = shared[int(text)]
            elif cell.get("t") == "inlineStr":
                text = "".join(t.text or "" for t in cell.iter(f"{{{NS['m']}}}t"))
            values[col_index(cell.get("r"))] = text
        rows.append([values.get(i, "") for i in range(max(values, default=-1) + 1)])
    return rows


def norm_number(text: str) -> str:
    """'100.0' -> '100', '0.1' stays."""
    try:
        number = float(text)
    except ValueError:
        return text.strip()
    return str(int(number)) if number.is_integer() else repr(number)


def victron_key(row: dict[str, str]) -> tuple[str, int]:
    return row["service"], int(float(row["address"]))


def victron_index(rows: list[list[str]]) -> dict[tuple[str, int], dict[str, str]]:
    """Map (service, address) to the xlsx row, using the header row's names."""
    header_at = next(i for i, r in enumerate(rows) if any("dbus-service-name" in c for c in r))
    header = [c.strip().lower() for c in rows[header_at]]

    def find(word: str) -> int:
        return next(i for i, h in enumerate(header) if word in h)

    cols = {"service": find("dbus-service-name"), "description": find("description"),
            "address": find("address"), "type": find("type"), "scale": find("scale"),
            "unit": find("dbus-unit"), "path": find("dbus-obj-path")}
    index = {}
    for r in rows[header_at + 1:]:
        row = {k: (r[i] if i < len(r) else "") for k, i in cols.items()}
        if row["service"] and re.fullmatch(r"\d+(\.0)?", row["address"].strip()):
            index[victron_key(row)] = row
    return index


def victron_diffs(fact: Fact, row: dict[str, str]) -> list[str]:
    """Fields where the xlsx row disagrees with the CSV fact (address matched by key)."""
    diffs = []
    if row["path"].strip() != fact.point:
        diffs.append("path case" if row["path"].strip().lower() == fact.point.lower() else "path")
    if row["type"].strip() != fact.type:
        diffs.append("type")
    if norm_number(row["scale"]) != norm_number(fact.scale):
        diffs.append("scale")
    if row["unit"].strip() != fact.unit:
        both_enum = is_enum_unit(fact.unit) and is_enum_unit(row["unit"])
        diffs.append("enum text" if both_enum else "unit")
    return diffs


def check_victron(fact: Fact, index: dict) -> Check:
    row = index.get((fact.device, fact.address))
    if row is None:
        return Check(fact, "not in xlsx", False)
    ok = not victron_diffs(fact, row)
    other = (f"{row['description'].strip()!r}: {row['path']} {row['type']} "
             f"scale {norm_number(row['scale'])} {row['unit']}")
    return Check(fact, other, ok)


def smdx_points(path: Path) -> dict[str, dict[str, str]]:
    root = ET.parse(path).getroot()
    # Only the fixed block: <strings> reuses the ids for labels, and repeating
    # blocks may reuse names with block-relative offsets.
    return {p.get("id"): dict(p.attrib) for b in root.iter("block")
            if b.get("type", "fixed") == "fixed" for p in b.iter("point")}


def check_sunspec(fact: Fact, smdx_dir: Path) -> Check:
    path = smdx_dir / f"smdx_{int(fact.device):05d}.xml"
    if not path.exists() or "." in fact.point:
        return Check(fact, "no SMDX point to compare", False)
    point = smdx_points(path).get(fact.point)
    if point is None:
        return Check(fact, "not in SMDX", False)
    ok = (int(point.get("offset", -1)) == fact.address - 2 and point.get("type") == fact.type
          and point.get("sf", "") == fact.scale and point.get("units", "") == fact.unit)
    other = (f"offset {point.get('offset')} (+2 = {int(point.get('offset', -99)) + 2}) "
             f"{point.get('type')} sf {point.get('sf', '-')} {point.get('units', '-')}")
    return Check(fact, other, ok)


def manual_ranges(text: str) -> dict[str, list[tuple[int, int]]]:
    """Service address ranges from the manual's table ('com.victronenergy.x ... 259 to 319')."""
    ranges: dict[str, list[tuple[int, int]]] = {}
    current = ""
    for line in text.splitlines():
        m = re.match(r"\s*(com\.victronen\w*\.\w+)", line)
        if m:
            current = m.group(1)
        for lo, hi in re.findall(r"(\d+) to (\d+)", line):
            if current:
                ranges.setdefault(current, []).append((int(lo), int(hi)))
    return ranges


def in_manual_range(fact: Fact, ranges: dict) -> str:
    spans = ranges.get(fact.device)
    if not spans:
        return "service not in manual table"
    hit = any(lo <= fact.address <= hi for lo, hi in spans)
    return "in manual range" if hit else f"outside manual ranges {spans}"


def main(work_dir: Path, seed: int) -> None:
    facts = load_all(work_dir)
    with zipfile.ZipFile(work_dir / "victron_repo" / "CCGX-Modbus-TCP-register-list.xlsx") as data:
        index = victron_index(xlsx_rows(data))
    smdx_dir = work_dir / "sunspec_smdx"
    manual_pdf = work_dir / "victron_manual" / "GX-Modbus-TCP-manual.pdf"
    if manual_pdf.exists() and not check_pinned(manual_pdf.read_bytes(), VICTRON_MANUAL_SHA256):
        print(pin_warning("victron_manual/GX-Modbus-TCP-manual.pdf",
                          hashlib.sha256(manual_pdf.read_bytes()).hexdigest(),
                          VICTRON_MANUAL_SHA256), file=sys.stderr)
    manual_txt = work_dir / "victron_manual" / "manual.txt"
    ranges = manual_ranges(manual_txt.read_text()) if manual_txt.exists() else {}

    victron = [f for f in facts if f.source == "victron"]
    sunspec = [f for f in facts if f.source == "sunspec" and "." not in f.point]
    rng = random.Random(seed)
    sample_v = rng.sample([f for f in victron if not is_enum_unit(f.unit)], 5)
    has_smdx = [f for f in sunspec if (smdx_dir / f"smdx_{int(f.device):05d}.xml").exists()]
    sample_s = rng.sample([f for f in has_smdx if f.device in CORE_MODELS
                           and f.type != "sunssf"], 5)
    print("| # | Source | Fact (device, point, address, type, scale, unit) "
          "| Second source says | Result |")
    print("|---|---|---|---|---|")
    for n, fact in enumerate(sample_v + sample_s, start=1):
        if fact.source == "victron":
            check = check_victron(fact, index)
        else:
            check = check_sunspec(fact, smdx_dir)
        extra = f"; {in_manual_range(fact, ranges)}" if fact.source == "victron" and ranges else ""
        print(f"| {n} | {fact.source} | {fact.device} {fact.point} @{fact.address} {fact.type} "
              f"{fact.scale or '-'} {fact.unit or '-'} | {check.other}{extra} | "
              f"{'pass' if check.ok else 'FAIL'} |")

    bad_v = [c for c in (check_victron(f, index) for f in victron) if not c.ok]
    diff_counts = Counter(d for f in victron if (f.device, f.address) in index
                          for d in victron_diffs(f, index[(f.device, f.address)]))
    missing = sum(1 for f in victron if (f.device, f.address) not in index)
    print(f"\nvictron vs xlsx, mismatches per field: {dict(diff_counts)}; not in xlsx: {missing}")
    bad_s = [c for c in (check_sunspec(f, smdx_dir) for f in has_smdx) if not c.ok]
    out_v = [f for f in victron if ranges and in_manual_range(f, ranges) != "in manual range"]
    print(f"\nfull: victron {len(victron) - len(bad_v)}/{len(victron)} match xlsx; "
          f"sunspec top-level with SMDX {len(has_smdx) - len(bad_s)}/{len(has_smdx)} match "
          f"({len(sunspec) - len(has_smdx)} facts in models without SMDX); "
          f"victron facts outside the manual's (outdated) range table: {len(out_v)}")
    cosmetic = {"enum text", "path case"}
    real_v = [c for c in bad_v if (c.fact.device, c.fact.address) not in index
              or set(victron_diffs(c.fact, index[(c.fact.device, c.fact.address)])) - cosmetic]
    for c in bad_s[:10] + real_v[:15]:
        print("  mismatch:", c.fact.source, c.fact.device, c.fact.point, c.fact.address,
              c.fact.type, c.fact.scale, c.fact.unit, "|", c.other)
    for f in out_v[:10]:
        print("  manual:", f.device, f.point, f.address, "|", in_manual_range(f, ranges))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "work",
         int(sys.argv[2]) if len(sys.argv) > 2 else 20261216)
