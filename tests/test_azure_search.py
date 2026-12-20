"""Azure AI Search backend (day 12): schema, documents, query bodies, parsing, the licence
rule and the REST client against a fake transport. Standard library only, no network."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from azure_search import (VECTOR_FIELD, LicenceError, SearchClient,  # noqa: E402
                          batches, documents, index_schema, licence_check, odata_string,
                          parse_hits, query_body, services, upload_failures)
from corpus import Chunk  # noqa: E402
from search import answer_line  # noqa: E402

ROW = Chunk("field-list-row-0003", "Field list", 3, 3,
            "header\ncom.victronenergy.system | Serial | 800 | string[6] | ...",
            "com.victronenergy.system")
MULTI = Chunk("v-1", "Field list", 9, 9, "text", "a,b")
SMA = Chunk("sma-1", "SMA STP60/SHP75/STPS60 SunSpec Modbus TI v1.5", 1, 1, "x", "101")
FRONIUS = Chunk("fr-1", "Fronius Datamanager register map Meter_Register_Map_Int&SF", 1, 1,
                "x", "201")


class FakePost:
    """Records every request; answers from a list of canned responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, body, headers, method="POST"):
        self.calls.append((method, url, body, headers))
        return self.responses.pop(0) if self.responses else {}


class TestCore(unittest.TestCase):
    def test_licence_check_keeps_victron(self):
        chunks = [ROW, MULTI, Chunk("d", "Document versions", 1, 1, "t", ""),
                  Chunk("u", "Unit ID mapping", 1, 1, "t", "")]
        self.assertEqual(licence_check(chunks), chunks)

    def test_licence_check_refuses_vendor_documents(self):
        for chunk in (SMA, FRONIUS):
            with self.subTest(chunk.sheet), self.assertRaises(LicenceError):
                licence_check([ROW, chunk])

    def test_services(self):
        self.assertEqual(services(ROW), ["com.victronenergy.system"])
        self.assertEqual(services(MULTI), ["a", "b"])
        self.assertEqual(services(Chunk("x", "Field list", 1, 1, "t", "")), [])

    def test_schema(self):
        schema = index_schema("ix", 8)
        fields = {f["name"]: f for f in schema["fields"]}
        self.assertTrue(fields["id"]["key"])
        self.assertTrue(fields["text"]["searchable"])
        self.assertTrue(fields["services"]["filterable"])
        self.assertEqual(fields[VECTOR_FIELD]["dimensions"], 8)
        self.assertFalse(fields[VECTOR_FIELD]["stored"])
        self.assertEqual(schema["vectorSearch"]["algorithms"][0]["hnswParameters"]["metric"],
                         "cosine")
        json.dumps(schema)      # serialisable

    def test_documents(self):
        docs = documents([ROW, MULTI], [[0.1, 0.2], [0.3, 0.4]])
        self.assertEqual(docs[0]["@search.action"], "upload")
        self.assertEqual(docs[0]["id"], ROW.id)
        self.assertEqual(docs[1]["services"], ["a", "b"])
        self.assertEqual(docs[1][VECTOR_FIELD], [0.3, 0.4])
        with self.assertRaises(ValueError):
            documents([ROW], [])

    def test_batches(self):
        self.assertEqual(batches(list(range(5)), 2), [[0, 1], [2, 3], [4]])
        self.assertEqual(batches([], 2), [])

    def test_odata_string_escapes_quotes(self):
        self.assertEqual(odata_string("it's"), "'it''s'")

    def test_query_body_modes(self):
        hybrid = query_body("q", [1.0], 10, "hybrid", "com.victronenergy.system")
        self.assertEqual(hybrid["search"], "q")
        self.assertEqual(hybrid["vectorQueries"][0]["k"], 10)
        self.assertEqual(hybrid["top"], 10)
        self.assertEqual(hybrid["filter"],
                         "services/any(s: s eq 'com.victronenergy.system')")
        self.assertEqual(hybrid["vectorFilterMode"], "preFilter")
        dense = query_body("q", [1.0], 5, "dense")
        self.assertNotIn("search", dense)
        self.assertNotIn("filter", dense)
        bm25 = query_body("q", None, 5, "bm25")
        self.assertNotIn("vectorQueries", bm25)
        with self.assertRaises(ValueError):
            query_body("q", None, 5, "hybrid")
        with self.assertRaises(ValueError):
            query_body("q", [1.0], 5, "fuzzy")

    def test_parse_hits_feeds_the_retrieval_line(self):
        response = {"value": [
            {"@search.score": 0.03, "id": ROW.id, "sheet": ROW.sheet, "row_first": 3,
             "row_last": 3, "text": ROW.text, "services": ["com.victronenergy.system"]},
            {"@search.score": 0.02, "id": "v-1", "sheet": "Field list", "row_first": 9,
             "row_last": 9, "text": "text", "services": ["a", "b"]}]}
        hits = parse_hits(response)
        self.assertEqual(hits[0].chunk, ROW)
        self.assertEqual(hits[1].chunk.service, "a,b")
        line = answer_line("q001", hits, 0.5)
        self.assertEqual(line["retrieved_ids"], [ROW.id, "v-1"])
        self.assertEqual(line["retrieved"][0], ROW.text)
        self.assertIsNone(line["answer"])
        self.assertEqual(parse_hits({}), [])

    def test_upload_failures(self):
        ok = {"value": [{"key": "a", "status": True}]}
        bad = {"value": [{"key": "b", "status": False, "errorMessage": "too big"}]}
        self.assertEqual(upload_failures(ok), [])
        self.assertEqual(upload_failures(bad), ["b: too big"])


class TestClient(unittest.TestCase):
    def client(self, fake):
        return SearchClient("https://s.search.windows.net/", lambda: "TOKEN", fake,
                            index="ix", api_version="2026-04-01")

    def test_create_index_is_a_put_with_bearer_token(self):
        fake = FakePost([{}])
        self.client(fake).create_index(4)
        method, url, body, headers = fake.calls[0]
        self.assertEqual(method, "PUT")
        self.assertEqual(url, "https://s.search.windows.net/indexes('ix')?api-version=2026-04-01")
        self.assertEqual(body["name"], "ix")
        self.assertEqual(headers, {"Authorization": "Bearer TOKEN"})

    def test_upload_batches_and_raises_on_failure(self):
        docs = documents([ROW] * 5, [[0.0]] * 5)
        fake = FakePost([{"value": [{"key": "x", "status": True}]}] * 3)
        self.assertEqual(self.client(fake).upload(docs, size=2), 5)
        self.assertEqual([len(c[2]["value"]) for c in fake.calls], [2, 2, 1])
        self.assertTrue(fake.calls[0][1].endswith("/docs/search.index?api-version=2026-04-01"))
        bad = FakePost([{"value": [{"key": "x", "status": False, "errorMessage": "no"}]}])
        with self.assertRaises(RuntimeError):
            self.client(bad).upload(docs, size=10)

    def test_search_posts_the_query_body(self):
        fake = FakePost([{"value": []}])
        self.assertEqual(self.client(fake).search("q", [1.0], 3, "hybrid", "svc"), [])
        method, url, body, _ = fake.calls[0]
        self.assertEqual(method, "POST")
        self.assertIn("/docs/search.post.search?", url)
        self.assertEqual(body, query_body("q", [1.0], 3, "hybrid", "svc"))

    def test_stats_is_a_get(self):
        fake = FakePost([{"documentCount": 1}])
        self.assertEqual(self.client(fake).stats(), {"documentCount": 1})
        self.assertEqual(fake.calls[0][0], "GET")
        self.assertIsNone(fake.calls[0][2])


if __name__ == "__main__":
    unittest.main()
