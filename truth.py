"""Ground-truth register facts from SunSpec model JSON and the Victron attributes.csv.

Pure functions; the CLI at the bottom only reads files and prints counts.
Read downloaded files with `python3 -I truth.py work/`.

Conventions:
- SunSpec `address` is the offset from the model start, ID = 0, L = 1, first
  point = 2 (as in pysunspec2). The SMDX files count from the first point, so
  SMDX offset = our offset - 2. Repeating groups (count 0 or a count point)
  are not extracted: their offsets depend on the device.
- Victron `address` is the absolute Modbus register on the GX device; the
  unit id selects the device. `scale` is the divisor from the CSV
  (value = register / scale).
"""

import csv
import io
import json
import sys
from collections import Counter
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass(frozen=True)
class Fact:
    source: str        # "sunspec" or "victron"
    device: str        # SunSpec model id, or Victron dbus service
    point: str         # SunSpec point name (Group.Point in groups), or Victron dbus path
    label: str         # SunSpec label/description; Victron: empty (the CSV has none)
    address: int       # see module docstring
    size: int          # registers
    type: str
    scale: str         # SunSpec scale-factor point name, or Victron divisor; "" if none
    unit: str
    access: str        # "R", "RW" or "W" ("" if not stated)
    ref: str           # file and anchor the fact came from


def _points(group: dict, prefix: str, start: int) -> tuple[list[tuple[str, dict, int]], int, bool]:
    """Flatten a group's points with offsets; stop at the first repeating group."""
    out = []
    offset = start
    for point in group.get("points", []):
        out.append((prefix + point["name"], point, offset))
        offset += int(point["size"])
    for sub in group.get("groups", []):
        if sub.get("count") is not None:  # 0 or a count point: repeating, offset varies
            return out, offset, True
        sub_out, offset, stopped = _points(sub, f"{prefix}{sub['name']}.", offset)
        out += sub_out
        if stopped:
            return out, offset, True
    return out, offset, False


def sunspec_facts(model: dict, ref: str) -> list[Fact]:
    """Facts for one SunSpec model JSON document (skips ID, L and pad points)."""
    model_id = str(model["id"])
    points, _, _ = _points(model["group"], "", 0)
    facts = []
    for name, point, offset in points:
        if name in ("ID", "L") or point["type"] == "pad":
            continue
        facts.append(Fact(
            source="sunspec",
            device=model_id,
            point=name,
            label=point.get("label") or point.get("desc", ""),
            address=offset,
            size=int(point["size"]),
            type=point["type"],
            scale=str(point.get("sf", "")),
            unit=point.get("units", ""),
            access=point.get("access", "R"),
            ref=f"{ref}#{name}",
        ))
    return facts


def all_point_names(group: dict) -> set[str]:
    """Every point name in a SunSpec group and its subgroups, repeating ones included."""
    names = {point["name"] for point in group.get("points", [])}
    for sub in group.get("groups", []):
        names |= all_point_names(sub)
    return names


def victron_facts(csv_text: str, ref: str) -> list[Fact]:
    """Facts from Victron attributes.csv; reserved and internal rows are skipped.

    Columns: service, dbus path, dbus type, unit or enum text, address, type,
    scale divisor, access (R or W).
    """
    facts = []
    for line_no, row in enumerate(csv.reader(io.StringIO(csv_text)), start=1):
        if len(row) != 8:
            raise ValueError(f"{ref}:{line_no}: expected 8 columns, got {len(row)}")
        service, path, _, unit, address, reg_type, scale, access = (c.strip() for c in row)
        if reg_type.startswith(("reserved", "INTERNAL")) or path == "RESERVED":
            continue
        size = _victron_size(reg_type)
        facts.append(Fact(
            source="victron",
            device=service,
            point=path,
            label="",
            address=int(address),
            size=size,
            type=reg_type,
            scale=scale,
            unit=unit,
            access="RW" if access == "W" else access,
            ref=f"{ref}:{line_no}",
        ))
    return facts


def _victron_size(reg_type: str) -> int:
    if reg_type.startswith("string["):
        return int(reg_type[len("string["):-1])
    return 2 if reg_type in ("uint32", "int32") else 1


def is_enum_unit(unit: str) -> bool:
    """Victron puts enum text ("0=Ok;1=Warning") in the unit column."""
    return "=" in unit


def load_all(work_dir: Path) -> list[Fact]:
    """Imperative shell: read the downloaded files and return every fact."""
    facts = []
    for path in sorted((work_dir / "sunspec_json").glob("model_*.json")):
        facts += sunspec_facts(json.loads(path.read_text(encoding="utf-8")),
                               f"sunspec/models json/{path.name}")
    csv_path = work_dir / "victron_repo" / "attributes.csv"
    facts += victron_facts(csv_path.read_text(encoding="utf-8"),
                           "victronenergy/dbus_modbustcp attributes.csv")
    return facts


def main(work_dir: Path) -> None:
    facts = load_all(work_dir)
    print(Counter(f.source for f in facts))
    print("devices:", Counter(source for source, _ in {(f.source, f.device) for f in facts}))
    if "--jsonl" in sys.argv:
        for fact in facts:
            print(json.dumps(asdict(fact)))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "work")
