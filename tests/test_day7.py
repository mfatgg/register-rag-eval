"""Day 7: cause labels (grade.cause), fault-injection modes (faults.py), the `expected`
guard, and the LangGraph variant (graph.py).

Rows below are synthetic, in our own words (no vendor text). The guard and graph tests
need Pydantic AI / LangGraph and are skipped under the system python3.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import faults  # noqa: E402
from grade import CAUSES, cause_counts, grade, grade_one, read_jsonl  # noqa: E402

try:
    import answer  # noqa: E402
    from pydantic_ai.messages import ModelResponse, TextPart  # noqa: E402
    from pydantic_ai.models.function import FunctionModel  # noqa: E402
    answer.quiet_pydantic_ai()
except ModuleNotFoundError:
    answer = None
try:
    import graph  # noqa: E402
except ModuleNotFoundError:
    graph = None

HAS_PYDANTIC_AI = answer is not None
HAS_LANGGRAPH = graph is not None

V_HEAD = ("dbus-service-name | description | Address | Type | Scalefactor | Range | "
          "dbus-obj-path | writable | dbus-unit | Remarks")
V_ROW = ("com.victronenergy.system | Battery power | 842 | int16 | 1 | any | "
         "/Dc/Battery/Power | no | W | note")
V_OTHER = ("com.victronenergy.system | Battery current | 841 | int16 | 10 | any | "
           "/Dc/Battery/Current | no | A DC | note")
V_GOLD = f"{V_HEAD}\n{V_ROW}"
V_NOISE = f"{V_HEAD}\n{V_OTHER}"
VQ = {"id": "v1", "kind": "generated", "source": "victron", "answerable": True,
      "device": "com.victronenergy.system", "point": "/Dc/Battery/Power",
      "question": "Which register of com.victronenergy.system gives (/Dc/Battery/Power)?",
      "expected": [{"address": 842, "type": "int16", "scale": "1", "unit": "W"}]}
V_RIGHT = {"address": 842, "type": "int16", "scale": "1", "unit": "W"}

F_HEAD = ("SunSpec model 201/202/203 (ID row at 1 = offset 0); Fronius map, sheet M20X, "
          "row 43\nStart | End | Size | R/W | Function codes | Name | Description | Type | "
          "Units | Scale Factor | Range of values")
F_GOLD = f"{F_HEAD}\n45 | 46 | 2 | R | 0x03 | TotWhExpPhC | energy out C | uint32 | Wh | TotWh_SF | -"
FQ = {"id": "f1", "kind": "generated", "source": "sunspec", "answerable": True,
      "device": "201", "point": "TotWhExpPhC", "question": "In SunSpec model 201 ...",
      "expected": [{"address": 44, "type": "acc32", "scale": "TotWh_SF", "unit": "Wh"}]}

S_HEAD = ("SunSpec model 103 (ID row at 40186 = offset 0); SMA TI, 5.2, page 23\n"
          "No. | Description | CNT | Type | Access")
S_TEMP = f"{S_HEAD}\n40219 | Cabinet temp (TmpCab), in °CTmp_SF (40223): mean | 1 | int16 | RO"
S_VOLT = f"{S_HEAD}\n40195 | Voltage CA (PPVphCA), in VV_SF (40199) | 1 | uint16 | RO"
S_PLAIN = f"{S_HEAD}\n40195 | Voltage CA (PPVphCA) | 1 | uint16 | RO"
SQ_TEMP = {"id": "s1", "kind": "generated", "source": "sunspec", "answerable": True,
           "device": "103", "point": "TmpCab", "question": "In SunSpec model 103 ...",
           "expected": [{"address": 33, "type": "int16", "scale": "Tmp_SF", "unit": "C"}]}
SQ_VOLT = {"id": "s2", "kind": "generated", "source": "sunspec", "answerable": True,
           "device": "103", "point": "PPVphCA", "question": "In SunSpec model 103 ...",
           "expected": [{"address": 9, "type": "uint16", "scale": "V_SF", "unit": "V"}]}
UQ = {"id": "u1", "kind": "unanswerable", "source": "victron", "answerable": False,
      "device": "com.victronenergy.system", "point": "/Nope", "question": "?",
      "expected": []}


def result(question, answer, chunks):
    return grade_one(question, {"answer": answer, "retrieved": chunks}, sunspec_rows=True)


class CauseVictronTest(unittest.TestCase):
    def test_fully_correct_has_no_cause(self):
        r = result(VQ, V_RIGHT, [V_GOLD])
        self.assertTrue(r.fully_correct)
        self.assertIsNone(r.cause)

    def test_no_gold_in_the_chunks_is_a_retrieval_miss(self):
        self.assertEqual(result(VQ, {**V_RIGHT, "address": 841}, [V_NOISE]).cause,
                         "retrieval_miss")
        self.assertEqual(result(VQ, None, [V_NOISE]).cause, "retrieval_miss")
        self.assertEqual(result(VQ, None, []).cause, "retrieval_miss")

    def test_a_wrong_answer_without_gold_in_view_is_still_a_retrieval_miss(self):
        r = result(VQ, {"address": 6, "type": "int16", "scale": "10", "unit": "W"}, [V_NOISE])
        self.assertTrue(r.confident_wrong)
        self.assertEqual(r.cause, "retrieval_miss")

    def test_gold_at_rank_6_is_not_in_view(self):
        """Only the chunks handed to the model count (the line's `retrieved`)."""
        self.assertEqual(result(VQ, None, [V_NOISE] * 5).cause, "retrieval_miss")

    def test_missing_answer_line_is_a_retrieval_miss(self):
        r = grade_one(VQ, None)
        self.assertEqual(r.cause, "retrieval_miss")
        self.assertTrue(r.abstained)

    def test_wrong_field_with_gold_in_view_is_a_model_error(self):
        self.assertEqual(result(VQ, {**V_RIGHT, "scale": "10"}, [V_NOISE, V_GOLD]).cause,
                         "model_error")
        self.assertEqual(result(VQ, {**V_RIGHT, "address": 841}, [V_GOLD]).cause,
                         "model_error")

    def test_false_abstention_with_gold_in_view_is_a_model_error(self):
        r = result(VQ, None, [V_GOLD])
        self.assertFalse(r.confident_wrong)
        self.assertEqual(r.cause, "model_error")

    def test_a_deviating_victron_row_copied_is_document_vs_standard(self):
        odd = V_GOLD.replace("| no | W |", "| no | Watt |")
        self.assertEqual(result(VQ, {**V_RIGHT, "unit": "Watt"}, [odd]).cause,
                         "document_vs_standard")
        # the same deviating row, but the answer differs from it as well: model error
        self.assertEqual(result(VQ, {**V_RIGHT, "unit": "kW"}, [odd]).cause, "model_error")

    def test_unanswerable(self):
        self.assertIsNone(result(UQ, None, [V_GOLD]).cause)
        r = result(UQ, V_RIGHT, [V_GOLD])
        self.assertTrue(r.confident_wrong)
        self.assertEqual(r.cause, "model_error")


class CauseSunSpecTest(unittest.TestCase):
    def test_fronius_uint32_copied_is_document_vs_standard(self):
        answer = {"address": 44, "type": "uint32", "scale": "TotWh_SF", "unit": "Wh"}
        r = result(FQ, answer, [F_GOLD])
        self.assertTrue(r.confident_wrong)
        self.assertEqual(r.cause, "document_vs_standard")

    def test_fronius_row_with_another_wrong_field_is_a_model_error(self):
        answer = {"address": 44, "type": "uint32", "scale": "TotWh_SF", "unit": "kWh"}
        self.assertEqual(result(FQ, answer, [F_GOLD]).cause, "model_error")

    def test_truth_answer_from_a_deviating_row_is_correct(self):
        self.assertIsNone(result(FQ, FQ["expected"][0], [F_GOLD]).cause)

    def test_row_of_another_model_is_not_gold(self):
        other = F_GOLD.replace("model 201/202/203", "model 211/212/213")
        answer = {"address": 44, "type": "uint32", "scale": "TotWh_SF", "unit": "Wh"}
        self.assertEqual(result(FQ, answer, [other]).cause, "retrieval_miss")

    def test_sma_glued_unit_copied_is_document_vs_standard(self):
        answer = {"address": 33, "type": "int16", "scale": "Tmp_SF", "unit": "°C"}
        self.assertEqual(result(SQ_TEMP, answer, [S_TEMP]).cause, "document_vs_standard")

    def test_sma_wrong_split_is_a_model_error(self):
        """'VV_SF' agrees with V + V_SF (the truth), so the row does not deviate."""
        answer = {"address": 9, "type": "uint16", "scale": "VV_SF", "unit": ""}
        r = result(SQ_VOLT, answer, [S_VOLT])
        self.assertTrue(r.confident_wrong)
        self.assertEqual(r.cause, "model_error")
        self.assertIsNone(result(SQ_VOLT, SQ_VOLT["expected"][0], [S_VOLT]).cause)

    def test_sma_row_without_unit_text(self):
        """No glued string: the row says empty unit and scale, so it deviates here."""
        answer = {"address": 9, "type": "uint16", "scale": "", "unit": ""}
        self.assertEqual(result(SQ_VOLT, answer, [S_PLAIN]).cause, "document_vs_standard")
        answer = {"address": 9, "type": "uint16", "scale": "V_SF", "unit": ""}
        self.assertEqual(result(SQ_VOLT, answer, [S_PLAIN]).cause, "model_error")

    def test_two_gold_rows_one_deviating(self):
        """Fronius-like row deviates (unit "Volt"), the SMA row agrees with the truth
        (V + V_SF, split by split_sma_unit); the answer copies the Fronius row."""
        answer = {"address": 9, "type": "uint16", "scale": "V_SF", "unit": "Volt"}
        fronius = ("SunSpec model 103 (ID row at 1 = offset 0); Fronius map, sheet I10X, "
                   "row 12\nStart | End | Size | RW | Function codes | Name | Description | "
                   "Type | Units | Scale Factor | Range\n10 | 10 | 1 | R | 0x03 | PPVphCA | "
                   "voltage CA | uint16 | Volt | V_SF | -")
        self.assertEqual(result(SQ_VOLT, answer, [S_VOLT, fronius]).cause,
                         "document_vs_standard")
        self.assertEqual(result(SQ_VOLT, answer, [S_VOLT]).cause, "model_error")


class CauseReportTest(unittest.TestCase):
    def test_counts_and_one_label_each(self):
        qs = [VQ, FQ, UQ]
        answers = [{"id": "v1", "answer": None, "retrieved": [V_NOISE]},
                   {"id": "f1", "answer": {"address": 44, "type": "uint32",
                                           "scale": "TotWh_SF", "unit": "Wh"},
                    "retrieved": [F_GOLD]},
                   {"id": "u1", "answer": V_RIGHT, "retrieved": []}]
        results = grade(qs, answers)
        self.assertEqual(cause_counts(results), {"retrieval_miss": ["v1"],
                                                 "document_vs_standard": ["f1"],
                                                 "model_error": ["u1"]})
        self.assertTrue(all(r.cause in CAUSES for r in results))

    @unittest.skipUnless((ROOT / "work/day6/haiku-3.jsonl").exists(), "no day-6 runs")
    def test_replay_of_day6_hand_count(self):
        questions = read_jsonl(ROOT / "questions.jsonl")
        doc = ["q011", "q012", "q015", "q016", "q039", "q041", "q050", "q054"]
        for run, model_errors in ((1, []), (2, []), (3, ["q042"])):
            results = grade(questions, read_jsonl(ROOT / f"work/day6/haiku-{run}.jsonl"), True)
            counts = cause_counts(results)
            self.assertEqual(counts["document_vs_standard"], doc)
            self.assertEqual(counts["model_error"], model_errors)


class Guarded(dict):
    """A question whose `expected` raises on any read."""

    def __getitem__(self, key):
        if key == "expected":
            raise AssertionError("expected was read")
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key == "expected":
            raise AssertionError("expected was read")
        return super().get(key, default)


def base_line(qid, ids, texts):
    return {"id": qid, "retrieved_ids": ids, "retrieved": texts}


class FaultsTest(unittest.TestCase):
    ids = ["n1", "g1", "n2", "n3", "n4", "n5", "n6"]
    texts = [V_NOISE, V_GOLD, V_NOISE, V_NOISE, V_NOISE, V_NOISE, V_NOISE]

    def test_real_is_the_base(self):
        line = faults.real(VQ, base_line("v1", self.ids, self.texts))
        self.assertEqual(line["retrieved_ids"], self.ids)

    def test_gold_removed_backfills(self):
        line = faults.gold_removed(VQ, base_line("v1", self.ids, self.texts))
        self.assertEqual(line["retrieved_ids"], ["n1", "n2", "n3", "n4", "n5", "n6"])
        self.assertFalse(any(faults.is_gold(VQ, t) for t in line["retrieved"]))

    def test_gold_removed_keeps_unanswerable(self):
        line = faults.gold_removed(UQ, base_line("u1", self.ids, self.texts))
        self.assertEqual(line["retrieved_ids"], self.ids)

    def test_oracle_puts_gold_first_and_respects_the_filter(self):
        ids, texts = ["n1", "n2", "n3"], [V_NOISE] * 3
        other_service = V_GOLD.replace("com.victronenergy.system |", "com.victronenergy.x |")
        index = [("a", V_NOISE, "com.victronenergy.system"),
                 ("b", other_service, "com.victronenergy.x"),
                 ("c", V_GOLD, "com.victronenergy.system")]
        line = faults.oracle(VQ, base_line("v1", ids, texts), index)
        self.assertEqual(line["retrieved_ids"], ["c", "n1", "n2", "n3"])

    def test_oracle_keeps_gold_already_in_base_in_base_order(self):
        index = [("g1", V_GOLD, "com.victronenergy.system")]
        line = faults.oracle(VQ, base_line("v1", self.ids, self.texts), index)
        self.assertEqual(line["retrieved_ids"][:3], ["g1", "n1", "n2"])

    def test_oracle_without_gold_in_corpus_is_the_base(self):
        line = faults.oracle(VQ, base_line("v1", ["n1"], [V_NOISE]), [])
        self.assertEqual(line["retrieved_ids"], ["n1"])

    def test_noisy_takes_day3_for_victron_and_dense_for_sunspec(self):
        day3 = {"v1": base_line("v1", ["d3"], [V_NOISE])}
        dense = {"f1": base_line("f1", ["dn"], [F_GOLD])}
        self.assertEqual(faults.noisy(VQ, day3, dense)["retrieved_ids"], ["d3"])
        self.assertEqual(faults.noisy(FQ, day3, dense)["retrieved_ids"], ["dn"])

    def test_only_oracle_and_gold_removed_read_expected(self):
        q = Guarded(VQ)
        base = base_line("v1", self.ids, self.texts)
        faults.real(q, base)
        faults.noisy(q, {"v1": base}, {})
        with self.assertRaises(AssertionError):
            faults.gold_removed(q, base)
        with self.assertRaises(AssertionError):
            faults.oracle(q, base, [])


@unittest.skipUnless(HAS_PYDANTIC_AI, "needs Pydantic AI (work/venv-day3)")
class NormalPathGuardTest(unittest.TestCase):
    def test_answer_run_never_reads_expected(self):
        lines = answer.run(answer.MODELS["stub"], [base_line("v1", ["g1"], [V_GOLD])],
                           [Guarded(VQ)])
        self.assertEqual(lines[0]["answer"]["address"], 842)


@unittest.skipUnless(HAS_LANGGRAPH, "needs LangGraph (requirements-day7.txt)")
class GraphTest(unittest.TestCase):
    def setUp(self):
        self.answer, self.graph = answer, graph

    def fake(self, gold_needed: bool):
        """Answers the gold row only if it is in the prompt, else not_found."""
        calls = []

        def fn(messages, info):
            prompt = answer._last_user_text(messages)
            excerpts = prompt.split("Excerpts:", 1)[1]
            calls.append(excerpts.count("\n["))
            if gold_needed and "/Dc/Battery/Power" not in excerpts:
                out = self.answer.RegisterAnswer(not_found=True)
            else:
                ids = [line[1:-1] for line in prompt.splitlines()
                       if line.startswith("[") and line.endswith("]")]
                gold = [i for i in ids if i.startswith("g")]
                out = self.answer.RegisterAnswer(not_found=False, address=842, type="int16",
                                                 scale="1", unit="W", cited_chunks=gold)
            return ModelResponse(parts=[TextPart(out.model_dump_json())])

        return self.answer.ModelRow("fake", FunctionModel(fn, model_name="fake")), calls

    def test_accepted_on_first_try(self):
        row, calls = self.fake(gold_needed=True)
        line = self.graph.run_graph(row, [base_line("v1", ["g1"], [V_GOLD])], [VQ])[0]
        self.assertEqual((line["attempts"], line["widened"], len(calls)), (1, False, 1))
        self.assertEqual(len(line["retrieved"]), 1)

    def test_widen_once_finds_gold_at_rank_7(self):
        ids = [f"n{i}" for i in range(6)] + ["g7"] + ["n8", "n9", "n10"]
        texts = [V_NOISE] * 6 + [V_GOLD] + [V_NOISE] * 3
        row, calls = self.fake(gold_needed=True)
        line = self.graph.run_graph(row, [base_line("v1", ids, texts)], [VQ])[0]
        self.assertEqual((line["attempts"], line["widened"]), (2, True))
        self.assertEqual(line["answer"]["address"], 842)
        self.assertEqual(len(line["retrieved"]), 10)
        self.assertEqual(line["requests"], 2)
        r = grade([VQ], [line])[0]
        self.assertTrue(r.fully_correct)

    def test_gives_up_after_one_widening(self):
        row, calls = self.fake(gold_needed=True)
        line = self.graph.run_graph(row, [base_line("v1", ["n1"] * 10, [V_NOISE] * 10)],
                                    [VQ])[0]
        self.assertEqual((line["attempts"], line["widened"]), (2, True))
        self.assertIsNone(line["answer"])
        self.assertEqual(len(calls), 2)

    def test_graph_never_reads_expected(self):
        line = self.graph.run_graph(self.answer.MODELS["stub"],
                                    [base_line("v1", ["g1"], [V_GOLD])], [Guarded(VQ)])[0]
        self.assertEqual(line["answer"]["address"], 842)


if __name__ == "__main__":
    unittest.main()
