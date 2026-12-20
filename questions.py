"""Generate questions.jsonl from truth facts (deterministic, seeded).

Only facts that two sources agree on become questions: Victron CSV = xlsx on
path, type, scale and unit; SunSpec JSON = SMDX fixed block. Generated
questions leave out enum registers, strings, scale-factor points and Victron
paths that appear at two addresses. Hand-written hard questions target those
traps on purpose; their expected answers are still looked up in the truth, and
a path at two addresses accepts either register. Unanswerable questions name
points that do not exist; the script asserts their absence (for SunSpec in
every group of the model, repeating ones included).

Question ids are stable: q001-q020 are the day-1 set, later kinds are appended.

Usage: python3 -I questions.py work/ > questions.jsonl
"""

import json
import random
import sys
import zipfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from spotcheck import (CORE_MODELS, check_sunspec, check_victron,  # noqa: E402
                       victron_index, xlsx_rows)
from truth import Fact, all_point_names, is_enum_unit, load_all  # noqa: E402

SEED = 20261216
VICTRON_SERVICES = ["com.victronenergy.system", "com.victronenergy.vebus",
                    "com.victronenergy.battery", "com.victronenergy.solarcharger",
                    "com.victronenergy.grid", "com.victronenergy.pvinverter",
                    "com.victronenergy.multi", "com.victronenergy.tank",
                    "com.victronenergy.evcharger"]
SUNSPEC_MODELS = ["101", "103", "113", "120", "160", "201", "203", "802"]
ROUND2_PER_GROUP = 2

VICTRON_ASK = ("Give the address, data type, scale factor and unit.")
SUNSPEC_ASK = ("Give its offset from the model start (ID = 0), data type, "
               "scale-factor point and unit.")

# (source, device, point, question) written by hand around known traps.
HARD = [
    ("sunspec", "103", "W_SF",
     "In SunSpec model 103 (three-phase inverter), the AC power point W needs a scale "
     "factor before it reads in watts. Where is that scale-factor point? " + SUNSPEC_ASK),
    ("sunspec", "103", "WH",
     "In SunSpec model 103 (three-phase inverter), where is the lifetime AC energy "
     "counter? " + SUNSPEC_ASK),
    ("sunspec", "802", "SoC",
     "In SunSpec battery model 802, where is the state of charge? " + SUNSPEC_ASK),
    ("sunspec", "121", "WMax",
     "In SunSpec model 121 (basic settings), where is the setting for the maximum "
     "power output? " + SUNSPEC_ASK),
    ("victron", "com.victronenergy.vebus", "/Ac/ActiveIn/L1/P",
     "On a Victron GX device over Modbus-TCP, which register gives the active input "
     "power on phase L1 of a VE.Bus inverter/charger (com.victronenergy.vebus)? "
     + VICTRON_ASK),
    ("victron", "com.victronenergy.battery", "/History/TotalAhDrawn",
     "On a Victron GX device over Modbus-TCP, which register gives the total amp-hours "
     "drawn from the battery, as reported by a battery monitor "
     "(com.victronenergy.battery)? " + VICTRON_ASK),
    ("victron", "com.victronenergy.grid", "/Ac/Energy/Forward",
     "On a Victron GX device over Modbus-TCP, which register gives the total energy "
     "imported from the grid, as measured by a grid meter (com.victronenergy.grid)? "
     + VICTRON_ASK),
    ("victron", "com.victronenergy.battery", "/Dc/0/Power",
     "On a Victron GX device over Modbus-TCP, which register gives the battery DC power "
     "reported by a battery monitor (com.victronenergy.battery)? " + VICTRON_ASK),
    ("victron", "com.victronenergy.system", "/Dc/Battery/Current",
     "On a Victron GX device over Modbus-TCP, which register of the system overview "
     "(com.victronenergy.system) gives the battery current? " + VICTRON_ASK),
    ("victron", "com.victronenergy.vebus", "/Hub4/L1/AcPowerSetpoint",
     "On a Victron GX device over Modbus-TCP, which register sets the ESS AC power "
     "setpoint for phase L1 of a VE.Bus device (com.victronenergy.vebus)? " + VICTRON_ASK),
]

# (source, device, point, wording) for registers that do not exist.
UNANSWERABLE = [
    ("victron", "com.victronenergy.solarcharger", "/Pv/InsulationResistance",
     "PV insulation resistance of a solar charger"),
    ("victron", "com.victronenergy.battery", "/Dc/0/RippleVoltage",
     "DC ripple voltage of a battery monitor"),
    ("sunspec", "103", "THDV", "total harmonic distortion of the voltage"),
    ("victron", "com.victronenergy.vebus", "/Ac/Out/L1/THD",
     "output voltage total harmonic distortion on phase L1"),
    ("victron", "com.victronenergy.pvinverter", "/Ac/L1/ReactivePower",
     "reactive power on phase L1 of a PV inverter"),
    ("victron", "com.victronenergy.tank", "/Temperature",
     "fluid temperature measured by a tank sensor"),
    ("sunspec", "201", "WMaxPeak", "peak power demand since the last reset"),
    ("sunspec", "101", "Riso", "insulation resistance of the PV array"),
    ("sunspec", "103", "WMaxDay", "maximum AC power reached today"),
    ("sunspec", "113", "THDA", "total harmonic distortion of the current"),
]


def expected_of(fact: Fact) -> dict:
    return {"address": fact.address, "type": fact.type, "scale": fact.scale, "unit": fact.unit}


def question(kind: str, text: str, facts: list[Fact]) -> dict:
    first = facts[0]
    return {
        "kind": kind, "question": text, "answerable": True,
        "expected": [expected_of(f) for f in facts],
        "source": first.source, "device": first.device, "point": first.point,
        "ref": " | ".join(f.ref for f in facts),
    }


def generated_question(fact: Fact, description: str, model_label: str) -> dict:
    if fact.source == "victron":
        text = (f"On a Victron GX device over Modbus-TCP, which register holds "
                f"'{description}' ({fact.point}) of the service {fact.device}? " + VICTRON_ASK)
    else:
        text = (f"In SunSpec model {fact.device} ({model_label}), where is the point "
                f"{fact.point} ('{fact.label}')? " + SUNSPEC_ASK)
    return question("generated", text, [fact])


def unanswerable_question(source: str, device: str, point: str, wording: str,
                          model_label: str) -> dict:
    if source == "victron":
        text = (f"On a Victron GX device over Modbus-TCP, which register of {device} holds "
                f"the {wording} ({point})? " + VICTRON_ASK)
    else:
        text = (f"In SunSpec model {device} ({model_label}), where is the point {point} "
                f"({wording})? " + SUNSPEC_ASK)
    return {"kind": "unanswerable", "question": text, "answerable": False, "expected": [],
            "source": source, "device": device, "point": point,
            "ref": "absent from the truth set (checked by questions.py)"}


def build(facts: list[Fact], index: dict, smdx_dir: Path, models: dict[str, dict]) -> list[dict]:
    """All questions in id order. models: SunSpec model id -> its JSON group."""
    rng = random.Random(SEED)
    labels = {m: g.get("label", g["name"]) for m, g in models.items()}
    path_count = Counter((f.device, f.point) for f in facts if f.source == "victron")

    def victron_pool(service: str) -> list[Fact]:
        return [f for f in facts if f.source == "victron" and f.device == service
                and not is_enum_unit(f.unit) and f.unit and not f.type.startswith("string")
                and path_count[(f.device, f.point)] == 1 and check_victron(f, index).ok]

    def sunspec_pool(model: str) -> list[Fact]:
        return [f for f in facts if f.source == "sunspec" and f.device == model
                and "." not in f.point and f.type not in ("sunssf", "string", "count")
                and not f.type.startswith(("enum", "bitfield"))
                and check_sunspec(f, smdx_dir).ok]

    def describe(fact: Fact) -> str:
        if fact.source == "victron":
            return index[(fact.device, fact.address)]["description"].strip()
        return ""

    def draw(count: int, used: set) -> list[dict]:
        out = []
        for service in VICTRON_SERVICES:
            pool = [f for f in victron_pool(service) if (f.device, f.point) not in used]
            out += [generated_question(f, describe(f), "") for f in rng.sample(pool, count)]
        for model in SUNSPEC_MODELS:
            assert model in CORE_MODELS
            pool = [f for f in sunspec_pool(model) if (f.device, f.point) not in used]
            picks = rng.sample(pool, min(count, len(pool)))  # model 160 has few points
            out += [generated_question(f, "", labels[model]) for f in picks]
        return out

    # Day 1 (q001-q020): one per service/model, then the first three unanswerable.
    questions = draw(1, set())
    questions += [unanswerable_question(*u, labels.get(u[1], "")) for u in UNANSWERABLE[:3]]

    hard = []
    for source, device, point, text in HARD:
        matches = [f for f in facts if (f.source, f.device, f.point) == (source, device, point)]
        assert matches, point
        for f in matches:
            check = check_victron(f, index) if source == "victron" else check_sunspec(f, smdx_dir)
            assert check.ok, f"{point}: sources disagree"
        hard.append(question("hard", text, matches))

    used = {(q["device"], q["point"]) for q in questions + hard}
    questions += draw(ROUND2_PER_GROUP, used)
    questions += hard

    victron_paths = {(f.device, f.point.lower()) for f in facts if f.source == "victron"}
    for source, device, point, wording in UNANSWERABLE[3:]:
        if source == "victron":
            assert (device, point.lower()) not in victron_paths, point
        questions.append(unanswerable_question(source, device, point, wording,
                                               labels.get(device, "")))
    for source, device, point, _ in UNANSWERABLE:
        if source == "sunspec":
            assert point.lower() not in {n.lower() for n in all_point_names(models[device])}, point

    keys = [(q["device"], q["point"]) for q in questions]
    assert len(keys) == len(set(keys)), "duplicate question"
    for n, q in enumerate(questions, start=1):
        q["id"] = f"q{n:03d}"
    return questions


def main(work_dir: Path) -> None:
    facts = load_all(work_dir)
    with zipfile.ZipFile(work_dir / "victron_repo" / "CCGX-Modbus-TCP-register-list.xlsx") as data:
        index = victron_index(xlsx_rows(data))
    model_ids = set(SUNSPEC_MODELS) | {d for s, d, _, _ in HARD + UNANSWERABLE if s == "sunspec"}
    models = {m: json.loads((work_dir / "sunspec_json" / f"model_{m}.json").read_text())["group"]
              for m in model_ids}
    for q in build(facts, index, work_dir / "sunspec_smdx", models):
        print(json.dumps({"id": q.pop("id"), **q}, ensure_ascii=False))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "work")
