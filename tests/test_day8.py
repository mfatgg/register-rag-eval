"""Day 8 (decisions of 2026-12-20, notes/day8.md): SMA superscripts rendered apart,
redacted run files, the pinned Victron manual. Standard library only; synthetic text
(register facts only, no vendor prose)."""

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import redact  # noqa: E402
from fetch import check_pinned  # noqa: E402
from grade import gold_rows, grade, report, split_sma_unit  # noqa: E402
from vendordocs import (SMA_COLUMNS, SMA_DOC, VendorRow, mark_page,  # noqa: E402
                        mark_superscripts, parse_sma, row_text, superscript_pairs)


def word(x0, y0, x1, y1, text):
    return f'<word xMin="{x0}" yMin="{y0}" xMax="{x1}" yMax="{y1}">{text}</word>'


# a baseline unit "V" (10 pt high) and a raised, smaller "V_SF" starting where it ends
UNIT = word(100, 200, 106, 210, "V")
RAISED = word(106, 194, 120, 200, "V_SF")


def page(*words):
    return '<page width="595" height="842">' + "".join(words) + "</page>"


class SuperscriptPairs(unittest.TestCase):
    def test_raised_smaller_adjacent_scale_factor(self):
        self.assertEqual(superscript_pairs(page(UNIT, RAISED)), [{("V", "V_SF")}])

    def test_order_in_the_word_list_does_not_matter(self):
        self.assertEqual(superscript_pairs(page(RAISED, UNIT)), [{("V", "V_SF")}])

    def test_gap_same_height_or_no_scale_factor_is_no_pair(self):
        gap = word(108, 194, 120, 200, "V_SF")
        level = word(106, 200, 120, 210, "V_SF")
        prose = word(106, 194, 120, 200, "AG")
        for other in (gap, level, prose):
            self.assertEqual(superscript_pairs(page(UNIT, other)), [set()])

    def test_wrapped_scale_factor_name(self):
        raised = word(106, 194, 120, 200, "WMax-")
        unit = word(100, 200, 106, 210, "WMax")
        self.assertEqual(superscript_pairs(page(unit, raised)), [{("WMax", "WMax-")}])

    def test_one_set_per_page(self):
        self.assertEqual(superscript_pairs(page(UNIT, RAISED) + page()), [{("V", "V_SF")}, set()])


class MarkPage(unittest.TestCase):
    def test_glued_text_is_split(self):
        text, n = mark_page("40193 x (PPVphAB), in VV_SF (40199)   1  uint16  RO",
                            {("V", "V_SF")})
        self.assertEqual(n, 1)
        self.assertIn("in V, scale factor V_SF (40199)", text)
        self.assertNotIn("VV_SF", text)

    def test_longest_pair_first(self):
        text, _ = mark_page("in °C*10Tmp_SF (40210) and in °CTmp_SF (40210)",
                            {("°C", "Tmp_SF"), ("°C*10", "Tmp_SF")})
        self.assertEqual(text, "in °C*10, scale factor Tmp_SF (40210) and "
                               "in °C, scale factor Tmp_SF (40210)")

    def test_unit_alone_stays(self):
        self.assertEqual(mark_page("in A (40192)", {("A", "A_SF")}), ("in A (40192)", 0))

    def test_lone_raised_word_moves_into_the_unit_line(self):
        lines = [" " * 40 + "A_SF",                              # 3 columns right of "A"
                 "             x (AphA), in A          (40192) : y",
                 " 40189                                            1   uint16   RO"]
        text, n = mark_page("\n".join(lines), {("A", "A_SF")})
        self.assertEqual(n, 1)
        out = text.split("\n")
        self.assertEqual(len(out), 2)            # removed, not blanked: one block stays
        self.assertIn("in A, scale factor A_SF          (40192)", out[0])
        rows = parse_sma(text)
        self.assertEqual([r.number for r in rows], [40189])
        self.assertTrue(rows[0].cells[0].startswith("x (AphA)"))

    def test_lone_raised_word_with_the_unit_above(self):
        lines = ["  40200 x (W), in W (40201): y   1   int16   RO",
                 " " * 22 + "W_SF"]                         # 3 columns right of "W"
        text, n = mark_page("\n".join(lines), {("W", "W_SF")})
        self.assertEqual(n, 1)
        self.assertEqual(text, "  40200 x (W), in W, scale factor W_SF (40201): "
                               "y   1   int16   RO")

    def test_lone_raised_word_too_far_away_is_kept(self):
        lines = ["                                                                 A_SF",
                 "  in A (40192)"]
        self.assertEqual(mark_page("\n".join(lines), {("A", "A_SF")}),
                         ("\n".join(lines), 0))

    def test_page_count_mismatch_raises(self):
        with self.assertRaises(ValueError):
            mark_superscripts("a\fb\fc", page() + page() + page() + page())
        self.assertEqual(mark_superscripts("in VV_SF (1)\f", page(UNIT, RAISED))[1], 1)


def sma_chunk(description: str) -> str:
    row = VendorRow(40199, (description, "1", "uint16", "RO"), (103,), 40186,
                    SMA_DOC, "5.2 x, page 1", SMA_COLUMNS, "sma-5_2-40199")
    return row_text(row)


QUESTION = {"id": "q", "source": "sunspec", "device": "103", "point": "PPVphAB",
            "expected": [{"address": 13, "type": "uint16", "scale": "V_SF", "unit": "V"}]}


class GraderReadsBothForms(unittest.TestCase):
    def test_rendered_text_is_read_as_it_stands(self):
        rows = gold_rows(QUESTION, sma_chunk("x (PPVphAB), in V, scale factor V_SF (40199)"))
        self.assertEqual((rows[0]["unit"], rows[0]["scale"]), ("V", "V_SF"))

    def test_glued_text_still_uses_split_sma_unit(self):
        rows = gold_rows(QUESTION, sma_chunk("x (PPVphAB), in VV_SF (40199)"))
        self.assertEqual((rows[0]["unit"], rows[0]["scale"]), split_sma_unit("VV_SF"))
        self.assertEqual((rows[0]["unit"], rows[0]["scale"]), ("V", "V_SF"))


# ---- redacted run files ---------------------------------------------------------------

VICTRON_Q = {"id": "q001", "source": "victron", "kind": "generated", "answerable": True,
             "device": "com.victronenergy.grid", "point": "/Ac/Frequency",
             "question": "x",
             "expected": [{"address": 2644, "type": "uint16", "scale": "100", "unit": "Hz"}]}
HEADER = "dbus-service-name | description | Address | Type | Scalefactor"
GOLD = f"{HEADER}\ncom.victronenergy.grid | AC Frequency | 2644 | uint16 | 100 | 0 to 655.35 | /Ac/Frequency | no | Hz"
OTHER = f"{HEADER}\ncom.victronenergy.grid | L1 Power | 2600 | int16 | 1 | x | /Ac/L1/Power | no | W"


def run_line(answer, retrieved, ids):
    return {"id": "q001", "answer": answer, "retrieved": retrieved, "retrieved_ids": ids,
            "cited": ids[:1], "input_tokens": 100, "output_tokens": 10, "cost_usd": 0.000015,
            "model": "claude-haiku-5-5", "requests": 1, "seconds": 0.5}


class Redaction(unittest.TestCase):
    def setUp(self):
        self.lines = [run_line({"address": 2644, "type": "uint16", "scale": "1", "unit": "Hz"},
                               [OTHER, GOLD], ["row-a", "row-b"])]

    def test_text_replaced_by_id_and_hash(self):
        out = redact.redact_lines(self.lines)
        self.assertEqual(out[0]["retrieved"], [
            {"id": "row-a", "sha256": hashlib.sha256(OTHER.encode()).hexdigest()},
            {"id": "row-b", "sha256": hashlib.sha256(GOLD.encode()).hexdigest()}])
        for key in ("answer", "cited", "cost_usd", "input_tokens", "output_tokens",
                    "retrieved_ids", "model"):
            self.assertEqual(out[0][key], self.lines[0][key])
        self.assertNotIn("Frequency", json.dumps(out))
        self.assertEqual(self.lines[0]["retrieved"], [OTHER, GOLD])   # input untouched

    def test_restore_and_regrade_identical(self):
        texts = {"row-a": [OTHER], "row-b": [GOLD]}
        back = redact.restore_lines(redact.redact_lines(self.lines), texts)
        self.assertEqual(back, self.lines)
        self.assertEqual(report(grade([VICTRON_Q], back), back),
                         report(grade([VICTRON_Q], self.lines), self.lines))

    def test_wrong_text_for_an_id_raises(self):
        with self.assertRaises(ValueError):
            redact.restore_lines(redact.redact_lines(self.lines),
                                 {"row-a": [OTHER], "row-b": [OTHER]})
        with self.assertRaises(ValueError):
            redact.restore_lines(redact.redact_lines(self.lines), {"row-a": [OTHER]})

    def test_first_matching_text_of_several_indexes_wins(self):
        texts = {"row-a": [GOLD, OTHER], "row-b": [GOLD]}
        back = redact.restore_lines(redact.redact_lines(self.lines), texts)
        self.assertEqual(back, self.lines)

    def test_texts_from_index_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for name, rows in (("a", [("row-a", OTHER)]), ("b", [("row-b", GOLD), ("row-a", GOLD)])):
                path = Path(tmp) / f"{name}.sqlite"
                with sqlite3.connect(path) as db:
                    db.execute("CREATE TABLE chunks (id TEXT PRIMARY KEY, text TEXT)")
                    db.executemany("INSERT INTO chunks VALUES (?, ?)", rows)
                db.close()
                paths.append(path)
            texts = redact.index_texts(paths)
        self.assertEqual(texts, {"row-a": [OTHER, GOLD], "row-b": [GOLD]})

    def test_line_without_retrieval_passes(self):
        line = {"id": "q001", "answer": None}
        self.assertEqual(redact.redact_lines([line]), [line])
        self.assertEqual(redact.restore_lines([line], {}), [line])


class PinnedManual(unittest.TestCase):
    def test_manual_pin_is_checked(self):
        good = b"%PDF manual"
        digest = hashlib.sha256(good).hexdigest()
        self.assertTrue(check_pinned(good, digest))
        self.assertFalse(check_pinned(b"%PDF changed", digest))


if __name__ == "__main__":
    unittest.main()
