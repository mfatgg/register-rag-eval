"""Tests for corpus.py (rendering, chunker) and search.py (store, cosine, BM25)."""

import sqlite3
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from corpus import (Chunk, Document, chunk_document, chunk_documents,  # noqa: E402
                    render_row, render_sheet, row_chunks, sheet_paths)
from search import (SCHEMA, Hit, answer_line, bm25_search, cosine, load,  # noqa: E402
                    pack, rank, rrf, search, store, tokenize, unpack, vector_search)

WORKBOOK = b"""<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>
<sheet name="Field list" sheetId="1" r:id="rId3"/><sheet name="B" sheetId="2" r:id="rId4"/>
</sheets></workbook>"""
RELS = b"""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId4" Target="worksheets/sheet2.xml"/>
<Relationship Id="rId3" Target="/xl/worksheets/sheet1.xml"/></Relationships>"""


def chunk(cid: str, text: str = "") -> Chunk:
    return Chunk(cid, "s", 1, 1, text)


class Render(unittest.TestCase):
    def test_row(self):
        self.assertEqual(render_row(["a", "", "b\nc", "", ""]), "a |  | b c")
        self.assertEqual(render_row(["", ""]), "")

    def test_sheet_keeps_row_numbers(self):
        doc = render_sheet("S", [["x"], [""], ["y", "z"]])
        self.assertEqual(doc.lines, ["x", "y | z"])
        self.assertEqual(doc.rows, [1, 3])

    def test_sheet_paths(self):
        self.assertEqual(sheet_paths(WORKBOOK, RELS),
                         [("Field list", "xl/worksheets/sheet1.xml"),
                          ("B", "xl/worksheets/sheet2.xml")])


class Chunker(unittest.TestCase):
    DOC = Document("Field list", ["aaaa", "bbbb", "cccc", "dddd"], [2, 3, 5, 9])

    def test_windows_overlap_and_cover(self):
        chunks = chunk_document(self.DOC, size=8, overlap=3)
        text = "\n".join(self.DOC.lines)
        self.assertEqual(chunks[0].text, text[:8])
        self.assertEqual(chunks[1].text, text[5:13])
        self.assertTrue(text.endswith(chunks[-1].text))
        self.assertEqual([c.id for c in chunks[:2]], ["field-list-0000", "field-list-0001"])

    def test_row_ranges(self):
        chunks = chunk_document(self.DOC, size=8, overlap=3)
        # "aaaa\nbbb" -> rows 2..3; "bbbb\nccc" -> rows 3..5 (row 5 is cut)
        self.assertEqual((chunks[0].row_first, chunks[0].row_last), (2, 3))
        self.assertEqual((chunks[1].row_first, chunks[1].row_last), (3, 5))
        self.assertEqual(chunks[-1].row_last, 9)

    def test_bad_overlap(self):
        with self.assertRaises(ValueError):
            chunk_document(self.DOC, size=4, overlap=4)


class Search(unittest.TestCase):
    def test_pack_roundtrip(self):
        self.assertEqual(unpack(pack([0.5, -1.0])), [0.5, -1.0])

    def test_cosine(self):
        self.assertAlmostEqual(cosine([1, 0], [2, 0]), 1.0)
        self.assertAlmostEqual(cosine([1, 0], [0, 3]), 0.0)
        self.assertEqual(cosine([0, 0], [1, 0]), 0.0)

    def test_rank_ties_by_id(self):
        hits = rank([(chunk("b"), 1.0), (chunk("a"), 1.0), (chunk("c"), 2.0)], 2)
        self.assertEqual([h.chunk.id for h in hits], ["c", "a"])

    def test_vector_search(self):
        rows = [(chunk("x"), [1.0, 0.0]), (chunk("y"), [0.0, 1.0])]
        self.assertEqual(vector_search([0.1, 0.9], rows, 1)[0].chunk.id, "y")

    def test_tokenize_keeps_paths(self):
        self.assertIn("/dc/0/voltage", tokenize("Battery | 259 | /Dc/0/Voltage | V"))

    def test_bm25_prefers_exact_path(self):
        chunks = [chunk("a", "/Dc/0/Power | 258 | int16"),
                  chunk("b", "/Dc/0/Voltage | 259 | uint16"),
                  chunk("c", "unrelated text about relays")]
        self.assertEqual(bm25_search("register of /Dc/0/Voltage", chunks, 1)[0].chunk.id, "b")

    def test_store_roundtrip(self):
        db = sqlite3.connect(":memory:")
        chunks = [Chunk("b", "S", 1, 2, "t1"), Chunk("a", "S", 3, 3, "t2")]
        store(db, chunks, [[1.0, 0.0], [0.0, 0.5]])
        loaded = load(db)
        self.assertEqual([c.id for c, _ in loaded], ["a", "b"])
        self.assertEqual(loaded[0], (chunks[1], [0.0, 0.5]))

    def test_store_roundtrip_keeps_service(self):
        db = sqlite3.connect(":memory:")
        chunks = [Chunk("a", "S", 3, 3, "t", "com.victronenergy.vebus")]
        store(db, chunks, [[1.0]])
        self.assertEqual(load(db)[0][0].service, "com.victronenergy.vebus")

    def test_load_reads_a_day3_index_without_service(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE chunks (id TEXT PRIMARY KEY, sheet TEXT, row_first INTEGER,"
                   " row_last INTEGER, text TEXT, vec BLOB)")
        db.execute("INSERT INTO chunks VALUES ('a', 'S', 1, 1, 't', ?)", (pack([1.0]),))
        self.assertEqual(load(db), [(Chunk("a", "S", 1, 1, "t"), [1.0])])
        self.assertIn("service", SCHEMA)

    def test_answer_line_has_no_answer(self):
        hits = rank([(chunk("x", "text"), 0.123456)], 1)
        line = answer_line("q001", hits, 0.5)
        self.assertIsNone(line["answer"])
        self.assertEqual((line["retrieved"], line["retrieved_ids"]), (["text"], ["x"]))


FIELD_LIST = Document("Field list",
                      ["NOTE: unit-id 100", "dbus-service-name | description | Address",
                       "com.victronenergy.system | Serial | 800",
                       "com.victronenergy.vebus | Input power 1 | 12"],
                      [1, 2, 3, 5])


class RowChunker(unittest.TestCase):
    """Day 5: one chunk per Field-list row, header kept, service as metadata."""

    def test_one_chunk_per_row_with_header_and_service(self):
        chunks = row_chunks(FIELD_LIST)
        self.assertEqual([(c.id, c.row_first, c.service) for c in chunks],
                         [("field-list-row-0001", 1, ""),
                          ("field-list-row-0003", 3, "com.victronenergy.system"),
                          ("field-list-row-0005", 5, "com.victronenergy.vebus")])
        self.assertEqual(chunks[2].text, "dbus-service-name | description | Address\n"
                                         "com.victronenergy.vebus | Input power 1 | 12")
        self.assertEqual(chunks[0].text, "NOTE: unit-id 100")

    def test_other_sheets_keep_windows(self):
        other = Document("Unit ID mapping", ["a | b"], [1])
        chunks = chunk_documents([FIELD_LIST, other], "rows")
        self.assertEqual([c.id for c in chunks][-1], "unit-id-mapping-0000")
        self.assertEqual(len(chunk_documents([FIELD_LIST, other], "windows")), 2)
        with self.assertRaises(ValueError):
            chunk_documents([other], "pages")


def svc_chunk(cid, text, service):
    return Chunk(cid, "Field list", 1, 1, text, service)


class Hybrid(unittest.TestCase):
    """Day 5: reciprocal-rank fusion and the service filter."""

    def test_rrf_sums_reciprocal_ranks(self):
        a, b, c = (svc_chunk(x, x, "") for x in "abc")
        dense = [Hit(a, 0.9), Hit(b, 0.8)]
        lexical = [Hit(b, 5.0), Hit(c, 1.0)]
        fused = rrf([dense, lexical], 3, rrf_k=60)
        self.assertEqual([h.chunk.id for h in fused], ["b", "a", "c"])
        self.assertAlmostEqual(fused[0].score, 1 / 62 + 1 / 61)
        self.assertAlmostEqual(fused[1].score, 1 / 61)

    def test_filter_ranks_only_the_service(self):
        rows = [(svc_chunk("a", "/Dc/0/Power battery", "com.victronenergy.battery"), [1.0, 0.0]),
                (svc_chunk("b", "/Dc/0/Power solar", "com.victronenergy.solarcharger"), [1.0, 0.0]),
                (svc_chunk("c", "prose", ""), [1.0, 0.0])]
        for mode in ("dense", "bm25", "hybrid"):
            hits = search("/Dc/0/Power", [1.0, 0.0], rows, 5, mode, "com.victronenergy.solarcharger")
            self.assertEqual([h.chunk.id for h in hits], ["b"], mode)
            self.assertEqual(search("x", [1.0, 0.0], rows, 5, mode, "com.victronenergy.tank"), [])

    def test_hybrid_ignores_zero_bm25_scores(self):
        rows = [(svc_chunk("a", "alpha", ""), [0.0, 1.0]), (svc_chunk("b", "beta", ""), [1.0, 0.0])]
        hits = search("beta", [0.0, 1.0], rows, 2, "hybrid")
        # dense: a, b; bm25: only b (a scores 0) -> b = 1/62 + 1/61 beats a = 1/61
        self.assertEqual([h.chunk.id for h in hits], ["b", "a"])
        with self.assertRaises(ValueError):
            search("x", [1.0], rows, 1, "rerank")


if __name__ == "__main__":
    unittest.main()
