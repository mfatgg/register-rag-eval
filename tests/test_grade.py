"""Tests for grade.py: matchers, hand-made answers with hand-counted results, oracle."""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from grade import (grade, match_scale, match_type, match_unit, read_jsonl,  # noqa: E402
                   retrieval_hit, retrieval_report, summary)

QUESTIONS = read_jsonl(HERE / "questions.jsonl")


class MatcherTest(unittest.TestCase):
    def test_scale(self):
        self.assertTrue(match_scale("0.1", "0.10"))
        self.assertTrue(match_scale("10", 10))
        self.assertTrue(match_scale("W_SF", "w_sf"))
        self.assertTrue(match_scale("", None))
        self.assertTrue(match_scale("", "none"))
        self.assertFalse(match_scale("-10", "10"))
        self.assertFalse(match_scale("", "1"))
        self.assertFalse(match_scale("A_SF", ""))

    def test_type_and_unit(self):
        self.assertTrue(match_type("int16", " INT16 "))
        self.assertFalse(match_type("int16", "uint16"))
        self.assertTrue(match_unit("A DC", "a  dc"))
        self.assertFalse(match_unit("%WHRtg", "%"))
        self.assertTrue(match_unit("", "-"))

    def test_retrieval_hit_needs_whole_token_and_address(self):
        q = {"source": "victron", "point": "/Ac/L1/Power", "expected": [{"address": 2600}]}
        self.assertTrue(retrieval_hit(q, ["x", "/Ac/L1/Power | 2600"]))
        self.assertFalse(retrieval_hit(q, ["/Ac/L1/PowerFactor | 2600"]))
        self.assertFalse(retrieval_hit(q, ["/Ac/L1/Power | 26001"]))
        self.assertFalse(retrieval_hit(q, ["a", "b", "c", "d", "e", "/Ac/L1/Power 2600"]))
        s = {"source": "sunspec", "point": "W", "expected": [{"address": 14}]}
        self.assertTrue(retrieval_hit(s, ["W int16 W_SF"]))
        self.assertFalse(retrieval_hit(s, ["WH acc32"]))


class HandmadeTest(unittest.TestCase):
    """Expected numbers counted by hand from fixtures/answers_handmade.jsonl (notes/day2.md)."""

    def setUp(self):
        answers = read_jsonl(HERE / "fixtures" / "answers_handmade.jsonl")
        self.results = grade(QUESTIONS, answers)
        self.summary = summary(self.results)

    def test_counts(self):
        s = self.summary
        self.assertEqual(s["field address"], "9/59 (15%)")
        self.assertEqual(s["field type"], "10/59 (17%)")
        self.assertEqual(s["field scale"], "8/59 (14%)")
        self.assertEqual(s["field unit"], "9/59 (15%)")
        self.assertEqual(s["fully correct"], "6/59 (10%)")
        self.assertEqual(s["correct abstention"], "9/10 (90%)")
        self.assertEqual(s["false abstention"], "49/59 (83%)")
        self.assertEqual(s["confident-wrong"], "5/69 (7%)")
        self.assertEqual(s["retrieval hit@5"], "1/2 (50%)")

    def test_confident_wrong_ids(self):
        wrong = [r.id for r in self.results if r.confident_wrong]
        self.assertEqual(wrong, ["q003", "q004", "q019", "q055", "q057"])

    def test_either_address_accepted_for_duplicate_paths(self):
        by_id = {r.id: r for r in self.results}
        self.assertTrue(by_id["q060"].fully_correct)
        self.assertTrue(by_id["q062"].fully_correct)


class OracleTest(unittest.TestCase):
    def test_perfect_answers_score_full(self):
        answers = [{"id": q["id"], "answer": q["expected"][0] if q["answerable"] else None}
                   for q in QUESTIONS]
        s = summary(grade(QUESTIONS, answers))
        self.assertEqual(s["fully correct"], "59/59 (100%)")
        self.assertEqual(s["correct abstention"], "10/10 (100%)")
        self.assertEqual(s["confident-wrong"], "0/69 (0%)")

    def test_unknown_id_rejected(self):
        with self.assertRaises(ValueError):
            grade(QUESTIONS, [{"id": "q999", "answer": None}])


class RetrievalReportTest(unittest.TestCase):
    HIT = "com.victronenergy.system | Battery Power (System) | 842 | int16 | 1 | /Dc/Battery/Power"

    def test_hit_at_k(self):
        answers = [{"id": "q001", "answer": None, "retrieved": ["x", "y", self.HIT]},
                   {"id": "q003", "answer": None, "retrieved": ["x"] * 10},
                   {"id": "q019", "answer": None, "retrieved": [self.HIT]}]
        rows = retrieval_report(QUESTIONS, answers).splitlines()
        self.assertTrue(rows[2].startswith("| retrieval hit@1 | 0/2 (0%) | 0/2 (0%) | - |"))
        self.assertTrue(rows[3].startswith("| retrieval hit@5 | 1/2 (50%) | 1/2 (50%) | - |"))
        self.assertEqual(rows[-1], "missed at 10: q003")

    def test_unknown_id_rejected(self):
        with self.assertRaises(ValueError):
            retrieval_report(QUESTIONS, [{"id": "q999", "retrieved": []}])


if __name__ == "__main__":
    unittest.main()
