"""Publishing (2026-12-20): grading a redacted run file directly and restoring texts from
the documents without an index. Standard library only; synthetic data."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import redact  # noqa: E402
from corpus import Chunk  # noqa: E402
from grade import REDACTED_NOTE, grade, report, retrieval_report  # noqa: E402

QUESTION = {"id": "q001", "source": "victron", "kind": "generated", "answerable": True,
            "device": "com.victronenergy.grid", "point": "/Ac/Frequency", "question": "x",
            "expected": [{"address": 2644, "type": "uint16", "scale": "100", "unit": "Hz"}]}
UNANSWERABLE = {"id": "q002", "source": "victron", "kind": "unanswerable",
                "answerable": False, "device": "com.victronenergy.grid", "point": "/Nope",
                "question": "y", "expected": []}
HEADER = "dbus-service-name | description | Address | Type | Scalefactor"
GOLD = (f"{HEADER}\ncom.victronenergy.grid | AC Frequency | 2644 | uint16 | 100 | x | "
        "/Ac/Frequency | no | Hz")


def line(qid, answer, texts=(GOLD,)):
    ids = [f"row-{i}" for i in range(len(texts))]
    return {"id": qid, "answer": answer, "retrieved": list(texts), "retrieved_ids": ids,
            "cited": ids[:1], "model": "m", "input_tokens": 1, "output_tokens": 1,
            "requests": 1, "seconds": 0.1, "cost_usd": 0.0001}


RIGHT = {"address": 2644, "type": "uint16", "scale": "100", "unit": "Hz"}
WRONG = {"address": 2644, "type": "uint16", "scale": "1", "unit": "Hz"}


class GradeRedacted(unittest.TestCase):
    def check_same_answer_metrics(self, lines):
        questions = [QUESTION, UNANSWERABLE]
        plain = grade(questions, lines)
        hidden = grade(questions, redact.redact_lines(lines))
        for a, b in zip(plain, hidden, strict=True):
            self.assertEqual((a.fields, a.fully_correct, a.confident_wrong, a.abstained),
                             (b.fields, b.fully_correct, b.confident_wrong, b.abstained))
            self.assertIsNone(b.hit5)
            self.assertIsNone(b.cause)
        return plain, hidden

    def test_right_answer(self):
        self.check_same_answer_metrics([line("q001", RIGHT), line("q002", None)])

    def test_wrong_answers_keep_their_cause_only_when_unredacted(self):
        plain, _ = self.check_same_answer_metrics([line("q001", WRONG), line("q002", RIGHT)])
        self.assertEqual([r.cause for r in plain], ["model_error", "model_error"])

    def test_empty_retrieval_in_a_redacted_file_is_not_a_miss(self):
        lines = redact.redact_lines([line("q001", None, texts=()), line("q002", RIGHT)])
        results = grade([QUESTION, UNANSWERABLE], lines)
        self.assertEqual([r.hit5 for r in results], [None, None])
        self.assertEqual([r.cause for r in results], [None, None])

    def test_report_says_why_causes_are_missing(self):
        lines = redact.redact_lines([line("q001", WRONG), line("q002", None)])
        text = report(grade([QUESTION, UNANSWERABLE], lines), lines)
        self.assertIn(REDACTED_NOTE, text)
        self.assertNotIn("cause model_error", text)
        self.assertIn("| retrieval hit@5 | - |", text)

    def test_unredacted_report_unchanged(self):
        lines = [line("q001", WRONG), line("q002", None)]
        text = report(grade([QUESTION, UNANSWERABLE], lines), lines)
        self.assertNotIn(REDACTED_NOTE, text)
        self.assertIn("cause model_error: 1 (q001)", text)

    def test_retrieval_report_refuses_redacted(self):
        with self.assertRaises(ValueError):
            retrieval_report([QUESTION], redact.redact_lines([line("q001", None)]))


class RestoreFromDocs(unittest.TestCase):
    def test_texts_of_every_chunking_without_duplicates(self):
        chunks = {"windows": [Chunk("w1", "s", 0, 1, "a")],
                  "day6": [Chunk("r1", "s", 0, 1, "b"), Chunk("s1", "s", 0, 1, "glued")],
                  "day8-sma": [Chunk("r1", "s", 0, 1, "b"), Chunk("s1", "s", 0, 1, "apart")]}
        with mock.patch.object(redact, "chunks_for", lambda _w, name: chunks[name]):
            texts = redact.texts_from(["--docs", "work"])
        self.assertEqual(texts, {"w1": ["a"], "r1": ["b"], "s1": ["glued", "apart"]})

    def test_restore_picks_the_text_with_the_right_hash(self):
        lines = redact.redact_lines([line("q001", RIGHT, texts=("apart",))])
        back = redact.restore_lines(lines, {"row-0": ["glued", "apart"]})
        self.assertEqual(back[0]["retrieved"], ["apart"])


if __name__ == "__main__":
    unittest.main()
