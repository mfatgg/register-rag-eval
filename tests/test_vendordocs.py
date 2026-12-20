"""Day 6: vendor-document parsing, the address mapping, the grader's --sunspec-rows rule,
the multi-model filter and the pinned checksum. Standard library only."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from corpus import Chunk  # noqa: E402
from fetch import check_sha256, sma_downloads  # noqa: E402
from grade import grade, retrieval_hit  # noqa: E402
from search import search  # noqa: E402
from truth import Fact  # noqa: E402
from vendordocs import (SMA_DOC, VendorRow, assign_lines, chunk_rows,  # noqa: E402
                        cross_check, offset_to_vendor, offsets_in, parse_fronius_sheet,
                        parse_sma, row_chunks, row_text, vendor_to_offset)

# A cut-down page in the layout `pdftotext -layout` gives for the SMA PDF.
SMA_PAGE_1 = """\
5.2        Gateway (Unit ID = 125)
5.2.4          Tables I 101, 102, 103 (Inverter Integer Map)
 No.
 Header:
             Model ID (ID):
 40186                                                     1       uint16        RO
             103 = SunSpec inverter model (phsABC)
       Count of the registers that come next
 40187 in this model (L):                                  1       uint16        RO
       50

 40188 AC current (A), in AA_SF (40192): sum               1      uint16        RO
             Current, line conductor L1 (AphA), in A (40192) : sum of
 40189                                                     1      uint16        RO
             all inverters

  Internal temperature (TmpCab), in °CTmp_SF (40223):
 40219  1  int16  RO
  average value of all inverters
  Heat sink temperature (TmpSnk), in °CTmp_SF (40223):
 40220  1  int16  RO
  average value of all inverters
  Transformer temperature (TmpTrns), in °CTmp_SF (40223):
 40221  1  int16  RO
  NaN
Technical Information                                 STP60_SHP75-SunSpec_Modbus-TI-en-15 21
5.2.6          Table IC 121 (Inverter Controls Basic Settings)
 Header:
             Model ID (ID):
 40266                                                     1       uint16        RO
"""
SMA_PAGE_2 = """\
SunSpec Modbus Profile – Allocation Tablesn                       SMA Solar Technology AG
             121 = SunSpec basic settings model
             Count of the registers that come next in
 40267                                                     1       uint16        RO
             this model (L): 30

 40268 Setting for maximum output active power (WMax), in W   1   uint16   RO
"""


def sma_rows():
    return {r.number: r for r in parse_sma(SMA_PAGE_1 + "\f" + SMA_PAGE_2)}


class Mapping(unittest.TestCase):
    def test_sma_absolute_numbers(self):
        self.assertEqual(vendor_to_offset(40219, 40186), 33)     # TmpCab in model 103
        self.assertEqual(vendor_to_offset(40186, 40186), 0)      # the ID row itself
        self.assertEqual(offset_to_vendor(33, 40186), 40219)

    def test_fronius_one_based_offsets(self):
        self.assertEqual(vendor_to_offset(34, 1), 33)            # Fronius "Start Offset" 34
        self.assertEqual(offset_to_vendor(3, 1), 4)

    def test_before_the_model_start_is_an_error(self):
        with self.assertRaises(ValueError):
            vendor_to_offset(40185, 40186)
        with self.assertRaises(ValueError):
            offset_to_vendor(-1, 40186)


class SmaParser(unittest.TestCase):
    def test_bare_anchor_takes_its_wrapped_cell(self):
        rows = sma_rows()
        self.assertIn("(AphA)", rows[40189].cells[0])
        self.assertNotIn("(AphA)", rows[40188].cells[0])
        self.assertEqual(rows[40189].cells[1:], ("1", "uint16", "RO"))

    def test_lines_between_two_bare_anchors_are_split(self):
        rows = sma_rows()
        self.assertIn("(TmpCab)", rows[40219].cells[0])
        self.assertNotIn("TmpSnk", rows[40219].cells[0])
        self.assertIn("(TmpSnk)", rows[40220].cells[0])
        self.assertIn("(TmpTrns)", rows[40221].cells[0])

    def test_model_and_start_kept_with_each_row(self):
        rows = sma_rows()
        self.assertEqual(rows[40219].models, (103,))
        self.assertEqual(rows[40219].id_row, 40186)
        self.assertEqual(rows[40219].where, "5.2 Gateway (Unit ID = 125), page 1")

    def test_model_id_moved_to_the_next_page(self):
        rows = sma_rows()
        self.assertEqual(rows[40266].models, (121,))
        self.assertIn("121 = SunSpec basic settings model", rows[40266].cells[0])
        self.assertNotIn("121 =", rows[40267].cells[0])
        self.assertEqual((rows[40268].models, rows[40268].id_row), ((121,), 40266))
        self.assertEqual(rows[40268].where.split(", ")[-1], "page 2")

    def test_page_furniture_is_dropped(self):
        text = " ".join(r.cells[0] for r in sma_rows().values())
        self.assertNotIn("Technical Information", text)
        self.assertNotIn("SMA Solar Technology AG", text)

    def test_assign_lines_without_anchor(self):
        self.assertEqual(assign_lines(["just prose", "more prose"]), [])


FRONIUS_SHEET = [
    ["Start\nOffset", "End\nOffset", "Size", "RW", "Function\ncodes", "Name", "Description",
     "Type", "Units", "Scale Factor", "Range of values"],
    ["1", "1", "1", "R", "0x03", "ID", "Uniquely identifies", "uint16", "", "", "101, 102, 103"],
    ["2", "2", "1", "R", "0x03", "L", "Length", "uint16", "Registers", "", "50"],
    ["4", "4", "1", "R", "0x03", "AphA", "AC Phase-A Current value", "uint16", "A", "A_SF"],
    ["", "", "", "", "", "", "a note row", "", "", "", ""],
]


class FroniusSheet(unittest.TestCase):
    def test_rows_models_and_one_based_numbers(self):
        rows = parse_fronius_sheet(FRONIUS_SHEET, "Inverter_Map_v1.0.xlsx", "I10X Inverter")
        self.assertEqual([r.number for r in rows], [1, 2, 4])      # note row skipped
        aph = rows[-1]
        self.assertEqual((aph.models, aph.id_row), ((101, 102, 103), 1))
        self.assertEqual(aph.cells[4], "AphA")
        self.assertEqual(len(aph.cells), 10)                         # padded to the header
        self.assertEqual(vendor_to_offset(aph.number, aph.id_row), 3)
        self.assertTrue(aph.columns.startswith("Start Offset | End Offset"))


class Chunks(unittest.TestCase):
    def test_text_round_trip_and_service(self):
        row = sma_rows()[40219]
        chunk = row_chunks([row])[0]
        self.assertEqual(chunk.service, "103")
        self.assertTrue(chunk.text.startswith(
            "SunSpec model 103 (ID row at 40186 = offset 0); " + SMA_DOC))
        parsed = chunk_rows(chunk.text)
        self.assertEqual([(r.models, r.id_row, r.number) for r in parsed],
                         [((103,), 40186, 40219)])
        self.assertEqual(offsets_in(chunk.text, 103), {33})
        self.assertEqual(offsets_in(chunk.text, 101), set())

    def test_multi_model_service(self):
        rows = parse_fronius_sheet(FRONIUS_SHEET, "Inverter_Map_v1.0.xlsx", "I10X Inverter")
        chunk = row_chunks(rows[-1:])[0]
        self.assertEqual(chunk.service, "101,102,103")
        self.assertEqual(offsets_in(chunk.text, 101), {3})

    def test_victron_text_has_no_vendor_rows(self):
        text = "dbus-service-name | description | Address\ncom.victronenergy.battery | V | 259"
        self.assertEqual(chunk_rows(text), [])

    def test_row_without_model(self):
        row = VendorRow(40001, ("SunSpec ID (SID)", "2", "uint32", "RO"), (), None, SMA_DOC,
                        "5.2 Gateway, page 18", "No. | Description", "sma-5_2-40001")
        self.assertTrue(row_text(row).startswith("Not a SunSpec model row"))
        self.assertEqual(chunk_rows(row_text(row)), [])


def fact(device, point, address, type_="int16", unit="C"):
    return Fact("sunspec", device, point, "", address, 1, type_, "", unit, "R", "")


class CrossCheck(unittest.TestCase):
    def test_statuses(self):
        rows = list(sma_rows().values())
        facts = [fact("103", "TmpCab", 33), fact("103", "TmpSnk", 34, "uint16"),
                 fact("103", "TmpTrns", 99)]
        by = {c.number: c for c in cross_check(rows, facts)}
        self.assertEqual(by[40219].status, "match")
        self.assertEqual(by[40220].status, "type")
        self.assertEqual(by[40221].status, "offset")
        self.assertEqual(by[40189].status, "no truth")

    def test_fronius_unit_is_compared(self):
        rows = parse_fronius_sheet(FRONIUS_SHEET, "Inverter_Map_v1.0.xlsx", "I10X Inverter")
        checks = cross_check(rows, [fact("101", "AphA", 3, "uint16", "A"),
                                    fact("102", "AphA", 3, "uint16", "mA")])
        status = {(c.model, c.number): c.status for c in checks}
        self.assertEqual(status[(101, 4)], "match")
        self.assertEqual(status[(102, 4)], "unit")


def sunspec_question(qid="q011", device="103", offset=33, point="TmpCab", answerable=True):
    return {"id": qid, "kind": "generated", "source": "sunspec", "device": device,
            "point": point, "answerable": answerable,
            "expected": [{"address": offset, "type": "int16", "scale": "Tmp_SF", "unit": "C"}]}


class GraderRowsRule(unittest.TestCase):
    def setUp(self):
        self.chunk = row_chunks([sma_rows()[40219]])[0].text

    def test_hit_by_model_and_offset(self):
        q = sunspec_question()
        self.assertTrue(retrieval_hit(q, [self.chunk], 5, sunspec_rows=True))
        wrong_offset = sunspec_question(offset=34)
        self.assertFalse(retrieval_hit(wrong_offset, [self.chunk], 5, sunspec_rows=True))
        wrong_model = sunspec_question(device="113", offset=33)
        self.assertFalse(retrieval_hit(wrong_model, [self.chunk], 5, sunspec_rows=True))

    def test_renamed_point_still_hits(self):
        q = sunspec_question(point="SomeOtherName")
        self.assertFalse(retrieval_hit(q, [self.chunk], 5))            # day-2 name rule
        self.assertTrue(retrieval_hit(q, [self.chunk], 5, sunspec_rows=True))

    def test_rank_limit_and_default_off(self):
        q = sunspec_question()
        filler = ["other"] * 5
        self.assertFalse(retrieval_hit(q, filler + [self.chunk], 5, sunspec_rows=True))
        self.assertTrue(retrieval_hit(q, filler + [self.chunk], 6, sunspec_rows=True))
        line = {"id": "q011", "answer": None, "retrieved": [self.chunk]}
        self.assertTrue(grade([q], [line])[0].hit5)                    # name rule: TmpCab
        self.assertTrue(grade([q], [line], sunspec_rows=True)[0].hit5)

    def test_victron_unchanged_by_the_option(self):
        q = {"id": "q001", "kind": "generated", "source": "victron", "point": "/Dc/0/Voltage",
             "device": "com.victronenergy.battery", "answerable": True,
             "expected": [{"address": 259, "type": "uint16", "scale": "100", "unit": "V DC"}]}
        chunk = "com.victronenergy.battery | Battery voltage | 259 | uint16 | 100 | | /Dc/0/Voltage"
        self.assertEqual(retrieval_hit(q, [chunk]), retrieval_hit(q, [chunk], 5, True))


class MultiModelFilter(unittest.TestCase):
    def test_comma_separated_service(self):
        rows = [(Chunk("a", "s", 1, 1, "AphA row", "101,102,103"), [1.0, 0.0]),
                (Chunk("b", "s", 1, 1, "AphA row", "113"), [1.0, 0.0]),
                (Chunk("c", "s", 1, 1, "AphA row", "1013"), [1.0, 0.0])]
        for mode in ("dense", "bm25", "hybrid"):
            hits = search("AphA", [1.0, 0.0], rows, 5, mode, "101")
            self.assertEqual([h.chunk.id for h in hits], ["a"], mode)
            self.assertEqual([h.chunk.id for h in search("AphA", [1.0, 0.0], rows, 5, mode,
                                                         "103")], ["a"])


class PinnedChecksum(unittest.TestCase):
    def test_match_and_mismatch(self):
        digest = check_sha256(b"abc", "")
        self.assertEqual(check_sha256(b"abc", digest), digest)
        with self.assertRaises(ValueError):
            check_sha256(b"abd", digest)

    def test_day6_downloads_are_pinned(self):
        for item in sma_downloads():
            self.assertEqual(len(item.sha256), 64, item.name)
            self.assertTrue(item.url.startswith(("https://files.sma.de/",
                                                 "https://www.fronius.com/")))


if __name__ == "__main__":
    unittest.main()
