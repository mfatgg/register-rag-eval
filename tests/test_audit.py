"""Audit 2026-12-18 (notes/audit.md): whole-row parsing, the SMA unit/scale split, the grader's
duplicate-id guard. Standard library only."""

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from corpus import field_row, field_rows  # noqa: E402
from grade import (gold_rows, grade, grade_one, match_address,  # noqa: E402
                   retrieval_report, split_sma_unit)

SERVICE = "com.victronenergy.grid"
WHOLE = (f"{SERVICE} | AC Frequency | 2644 | uint16 | 100 | 0 to 655.35 | /Ac/Frequency | "
         "no | Hz")
NO_UNIT = (f"{SERVICE} | L1 Power Factor | 2645 | int16 | 1000 | -32.768 to 32.767 | "
           "/Ac/L1/PowerFactor | no")

# Every (baseline unit, superscript scale-factor name) pair of the SMA PDF's description
# cells, from `pdftotext -bbox` (word boxes: the superscript starts where the unit ends and
# sits higher and smaller). Register facts only; notes/audit.md section 2 has the survey.
PDF_PAIRS = [
    ("A", "ARtg_SF"), ("A", "A_SF"), ("A", "DCA_SF"), ("A", "DCV_SF"), ("Hz", "ECPNomHz_SF"),
    ("Hz", "Hz_SF"), ("V", "VMinMax_SF"), ("V", "VRefOfs_SF"), ("V", "VRef_SF"),
    ("V", "V_SF"), ("VA", "VAMax_SF"), ("VA", "VA_SF"), ("W", "DCW_SF"),
    ("W", "MaxChaRte_SF"), ("W", "MaxDisChaRte_SF"), ("W", "WMax_SF"), ("Wh", "WHRtg_SF"),
    ("Wh", "WH_SF"), ("var", "VArAval_SF"), ("var", "VArMax_SF"), ("var", "VArRtg_SF"),
    ("var", "WrAval_SF"), ("°C", "Tmp_SF"), ("°C*10", "Tmp_SF"), ("Ω", "Ris_SF"),
]


class FieldRowTest(unittest.TestCase):
    def test_whole_row(self):
        r = field_row(WHOLE)
        self.assertEqual((r.service, r.address, r.type, r.scale, r.path, r.unit),
                         (SERVICE, 2644, "uint16", "100", "/Ac/Frequency", "Hz"))

    def test_row_without_unit_has_eight_cells_and_counts(self):
        self.assertEqual(field_row(NO_UNIT).unit, "")

    def test_first_line_cut_inside_the_service_is_not_a_row(self):
        for cut in range(1, len(SERVICE) + 1):
            self.assertIsNone(field_row(WHOLE[cut:]), WHOLE[cut:30])

    def test_last_line_cut_before_the_writable_cell_is_not_a_row(self):
        end = WHOLE.index("| no")
        for cut in range(1, end + 1):
            self.assertIsNone(field_row(WHOLE[:cut]), WHOLE[:cut])

    def test_header_reserved_and_vendor_lines_are_not_rows(self):
        for line in ("dbus-service-name | description | Address | Type | Scalefactor | "
                     "Range | dbus-obj-path | writable | dbus-unit | Remarks",
                     "com.victronenergy.system | RESERVED | 920-929 |  |  |  | RESERVED",
                     "com.victronenergy.system | RESERVED | 852",
                     "1 | 2 | 2 | R | 0x03 | ID | Well-known value | uint16 | - | - | 1"):
            self.assertIsNone(field_row(line), line)

    def test_q030_window(self):
        chunk = "\n".join([WHOLE[len("com.victronen"):], NO_UNIT, NO_UNIT[:60]])
        self.assertEqual([r.address for r in field_rows(chunk)], [2645])


class GoldRowsVictronTest(unittest.TestCase):
    def test_row_with_empty_unit_is_a_gold_row(self):
        """Was missed before the audit (the old parser needed 9 cells)."""
        q = {"source": "victron", "point": "/Ac/L1/PowerFactor", "device": SERVICE,
             "expected": [{"address": 2645, "type": "int16", "scale": "1000", "unit": ""}]}
        self.assertEqual(gold_rows(q, NO_UNIT),
                         [{"address": 2645, "type": "int16", "scale": "1000", "unit": ""}])


class SmaSplitTest(unittest.TestCase):
    def test_reproduces_every_pdf_pair(self):
        for unit, scale in PDF_PAIRS:
            self.assertEqual(split_sma_unit(unit + scale), (unit, scale))

    def test_unit_only_and_scale_only(self):
        self.assertEqual(split_sma_unit("A"), ("A", ""))
        self.assertEqual(split_sma_unit("°C"), ("°C", ""))
        self.assertEqual(split_sma_unit("WMax_SF"), ("W", "Max_SF"))   # rule, as written
        self.assertEqual(split_sma_unit("CTmp_SF"), ("", "CTmp_SF"))
        self.assertEqual(split_sma_unit("rpm"), ("rpm", ""))
        self.assertEqual(split_sma_unit(""), ("", ""))

    def test_glued_answer_is_a_model_error_and_the_split_one_correct(self):
        head = ("SunSpec model 101 (ID row at 40069 = offset 0); SMA TI, 5.3, page 44\n"
                "No. | Description | CNT | Type | Access")
        chunk = f"{head}\n40080 | Voltage BN (PhVphB), in VV_SF (40086) | 1 | uint16 | RO"
        q = {"id": "s", "kind": "generated", "source": "sunspec", "answerable": True,
             "device": "101", "point": "PhVphB",
             "expected": [{"address": 11, "type": "uint16", "scale": "V_SF", "unit": "V"}]}
        self.assertEqual(gold_rows(q, chunk), [{"address": 11, "type": "uint16",
                                                "scale": "V_SF", "unit": "V", "sma": True}])
        glued = {"address": 11, "type": "uint16", "scale": "VV_SF", "unit": ""}
        r = grade_one(q, {"answer": glued, "retrieved": [chunk]})
        self.assertEqual((r.fully_correct, r.cause), (False, "model_error"))
        self.assertTrue(grade_one(q, {"answer": q["expected"][0],
                                      "retrieved": [chunk]}).fully_correct)


VQ = {"id": "v1", "kind": "generated", "source": "victron", "answerable": True,
      "device": SERVICE, "point": "/Ac/Frequency", "question": "?",
      "expected": [{"address": 2644, "type": "uint16", "scale": "100", "unit": "Hz"}]}


class GraderGapsTest(unittest.TestCase):
    """Tests added for the survivors of the grader mutation test (notes/audit.md item 4)."""

    def test_address_is_integer_equality(self):
        self.assertTrue(match_address(842, "0842"))
        self.assertTrue(match_address(842, " 842 "))
        self.assertFalse(match_address(842, "842.5"))
        self.assertFalse(match_address(842, "0x34A"))

    def test_repeated_answer_lines_raise(self):
        line = {"id": "v1", "answer": None}
        with self.assertRaises(ValueError):
            grade([VQ], [line, line])
        with self.assertRaises(ValueError):
            retrieval_report([VQ], [dict(line, retrieved=[]), dict(line, retrieved=[])])

    def test_cause_sees_every_chunk_handed_to_the_model(self):
        """A widened graph line holds 10 chunks; gold at rank 7 was in view."""
        sma_head = ("SunSpec model 103 (ID row at 40186 = offset 0); SMA TI, 5.2, page 23\n"
                    "No. | Description | CNT | Type | Access")
        gold = f"{sma_head}\n40219 | Cabinet temp (TmpCab), in °CTmp_SF (40223) | 1 | int16 | RO"
        noise = f"{sma_head}\n40220 | Other temp (TmpSnk), in °CTmp_SF (40223) | 1 | int16 | RO"
        q = {"id": "s1", "kind": "generated", "source": "sunspec", "answerable": True,
             "device": "103", "point": "TmpCab",
             "expected": [{"address": 33, "type": "int16", "scale": "Tmp_SF", "unit": "C"}]}
        copied = {"address": 33, "type": "int16", "scale": "Tmp_SF", "unit": "°C"}
        r = grade_one(q, {"answer": copied, "retrieved": [noise] * 6 + [gold]})
        self.assertEqual((r.hit5, r.cause), (False, "document_vs_standard"))


# The answer and retrieval path: everything that builds the index, retrieves or answers.
PIPELINE = ("corpus.py", "search.py", "index.py", "retrieve.py", "vendordocs.py",
            "answer.py", "graph.py")
# Who may read a question's `expected` field or the truth facts (notes/day7.md 0.2 + audit).
ALLOWED_READERS = {"grade.py", "faults.py", "questions.py", "spotcheck.py", "truth.py",
                   "audit.py"}


def _tree(name: str) -> ast.Module:
    return ast.parse((ROOT / name).read_text(encoding="utf-8"), name)


class LeakageTest(unittest.TestCase):
    """Audit 2026-12-18 item 5: no answer or retrieval path reads `expected` or truth."""

    def test_no_pipeline_module_names_expected(self):
        for name in PIPELINE:
            consts = {n.value for n in ast.walk(_tree(name)) if isinstance(n, ast.Constant)}
            attrs = {n.attr for n in ast.walk(_tree(name)) if isinstance(n, ast.Attribute)}
            self.assertNotIn("expected", consts | attrs, name)

    def test_pipeline_imports_from_grade_and_truth(self):
        """From grade only read_jsonl; truth only in vendordocs, called only by its
        check mode (main_check), never while chunks are built."""
        for name in PIPELINE:
            tree = _tree(name)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module in ("grade", "truth",
                                                                        "faults", "questions"):
                    names = {a.name for a in node.names}
                    if node.module == "grade":
                        self.assertEqual(names, {"read_jsonl"}, name)
                    else:
                        self.assertEqual((name, node.module, names),
                                         ("vendordocs.py", "truth", {"load_all"}))
                if isinstance(node, ast.Import):
                    self.assertFalse({a.name for a in node.names}
                                     & {"grade", "truth", "faults", "questions"}, name)
        callers = [f.name for f in ast.walk(_tree("vendordocs.py"))
                   if isinstance(f, ast.FunctionDef)
                   and any(isinstance(c, ast.Call) and getattr(c.func, "id", "") == "load_all"
                           for c in ast.walk(f))]
        self.assertEqual(callers, ["main_check"])

    def test_every_reader_of_expected_is_on_the_allowed_list(self):
        readers = set()
        for path in sorted(ROOT.glob("*.py")):
            tree = _tree(path.name)
            if any(isinstance(n, ast.Constant) and n.value == "expected" for n in ast.walk(tree)):
                readers.add(path.name)
        self.assertLessEqual(readers, ALLOWED_READERS)
        self.assertTrue(readers.isdisjoint(PIPELINE))


if __name__ == "__main__":
    unittest.main()
