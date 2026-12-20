"""Answer stage (days 4-5): validation incl. the day-5 row check, the retry path, the stub,
and a stub run graded end to end.

Needs Pydantic AI (day-3 venv plus requirements-day4.txt); skipped under the system python3.
No network: every model here is a FunctionModel. The credential tests use no real
credential: an empty temporary HOME / ANTHROPIC_CONFIG_DIR, dummy strings or fake clients.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    from anthropic import AsyncAnthropic
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.usage import RunUsage
except ModuleNotFoundError as missing:
    raise unittest.SkipTest("needs Pydantic AI: run with work/venv-day3/env/bin/python") from missing

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import answer  # noqa: E402
import audit  # noqa: E402
from answer import (MODELS, ModelRow, Outcome, RegisterAnswer, answer_line,  # noqa: E402
                    answer_question, build_prompt, make_agent, problems, run,
                    stub_answer, NoCredential, api_model, question_path,
                    register_rows, row_problems, SunSpecAnswer, stub_sunspec,
                    sunspec_offset, sunspec_problems)
from grade import grade, read_jsonl, summary  # noqa: E402

answer.quiet_pydantic_ai()

IDS = ["field-list-0001", "field-list-0002"]
ROW_842 = ("com.victronenergy.system | Battery Power (System) | 842 | int16 | 1 | "
           "-32768 to 32767 | /Dc/Battery/Power | no | W | Postive: charging")
QUESTION = ("On a Victron GX device over Modbus-TCP, which register holds 'Battery Power "
            "(System)' (/Dc/Battery/Power) of the service com.victronenergy.system? "
            "Give the address, data type, scale factor and unit.")
# The day-7 noisy q030 window (day-3 chunk field-list-0126): cut first and last line.
Q030_CHUNK = (
    "ergy.grid | AC Frequency | 2644 | uint16 | 100 | 0 to 655.35 | /Ac/Frequency | no | Hz\n"
    "com.victronenergy.grid | L1 Power Factor | 2645 | int16 | 1000 | -32.768 to 32.767 | "
    "/Ac/L1/PowerFactor | no\n"
    "com.victronenergy.grid | L2 Power Factor | 2646 | int16 | 1000 | -32.768 to 32.767 | "
    "/Ac/L2/PowerFactor | no\n"
    "com.victronenergy.grid | L3 Power Factor | 2647 | int16 | 1000 | -32.768 to 32.767 | "
    "/Ac/L3/Pow")
GOOD = RegisterAnswer(not_found=False, address=842, type="int16", scale="1", unit="W",
                      cited_chunks=["field-list-0001"])


def scripted(*replies: str) -> tuple[ModelRow, list[int]]:
    """A model that sends the given JSON texts in turn; calls[0] counts the requests."""
    calls = [0]

    def reply(messages, info):
        text = replies[min(calls[0], len(replies) - 1)]
        calls[0] += 1
        return ModelResponse(parts=[TextPart(text)])

    return ModelRow("scripted", FunctionModel(reply, model_name="scripted")), calls


class TestValidation(unittest.TestCase):
    def test_good_answer_passes(self):
        self.assertEqual(problems(GOOD, IDS), [])

    def test_not_found_needs_nothing_else(self):
        self.assertEqual(problems(RegisterAnswer(not_found=True), IDS), [])

    def test_missing_fields_are_named(self):
        found = problems(RegisterAnswer(not_found=False), IDS)
        self.assertEqual(len(found), 5)

    def test_cited_id_must_be_given(self):
        bad = GOOD.model_copy(update={"cited_chunks": ["field-list-0099"]})
        self.assertIn("field-list-0099", " ".join(problems(bad, IDS)))

    def test_address_range(self):
        bad = GOOD.model_copy(update={"address": 70000})
        self.assertTrue(problems(bad, IDS))

    def test_empty_unit_is_an_answer(self):
        self.assertEqual(problems(GOOD.model_copy(update={"unit": ""}), IDS), [])


HEADER_LINE = ("dbus-service-name | description | Address | Type | Scalefactor | Range | "
               "dbus-obj-path | writable | dbus-unit | Remarks")
ROW_843 = ("com.victronenergy.system | Battery Current (System) | 843 | int16 | 10 | "
           "-3276.8 to 3276.7 | /Dc/Battery/Current | no | A DC | ")
ROW_258 = ("com.victronenergy.battery | Battery power | 258 | int16 | 1 | "
           "-32768 to 32767 | /Dc/0/Power | no | W | ")
CHUNKS = [f"{HEADER_LINE}\n{ROW_842}", f"{HEADER_LINE}\n{ROW_843}"]
SYSTEM = "com.victronenergy.system"


class TestRowCheck(unittest.TestCase):
    """Day 5: the answered address must be a row with the caller's service and path."""

    def test_rows_are_parsed_and_the_header_is_skipped(self):
        self.assertEqual([(r.service, r.address, r.path) for r in register_rows(CHUNKS)],
                         [(SYSTEM, 842, "/Dc/Battery/Power"), (SYSTEM, 843, "/Dc/Battery/Current")])

    def test_matching_row_passes(self):
        self.assertEqual(row_problems(GOOD, CHUNKS, SYSTEM, "/Dc/Battery/Power"), [])

    def test_service_only_passes_on_the_service(self):
        self.assertEqual(row_problems(GOOD, CHUNKS, SYSTEM, None), [])

    def test_neighbour_row_of_the_same_service_is_rejected(self):
        wrong = GOOD.model_copy(update={"address": 843})
        found = row_problems(wrong, CHUNKS, SYSTEM, "/Dc/Battery/Power")
        self.assertEqual(len(found), 1)
        self.assertIn("/Dc/Battery/Current", found[0])

    def test_other_service_is_rejected(self):
        chunks = [f"{HEADER_LINE}\n{ROW_258}"]
        wrong = GOOD.model_copy(update={"address": 258})
        self.assertTrue(row_problems(wrong, chunks, SYSTEM, None))
        self.assertEqual(row_problems(wrong, chunks, "com.victronenergy.battery", None), [])

    def test_address_in_no_row_is_rejected(self):
        made_up = GOOD.model_copy(update={"address": 999})
        self.assertIn("no row", row_problems(made_up, CHUNKS, SYSTEM, None)[0])

    def test_nothing_to_check_without_keys_or_for_not_found(self):
        made_up = GOOD.model_copy(update={"address": 999})
        self.assertEqual(row_problems(made_up, CHUNKS, None, None), [])
        self.assertEqual(row_problems(RegisterAnswer(not_found=True), CHUNKS, SYSTEM, "/X"), [])

    def test_q030_window_cut_mid_row_is_not_read_as_a_row(self):
        """Audit 2026-12-18: the day-7 noisy q030 chunk shape. Its first line starts inside
        the service cell and its last line ends inside the path cell. The validator used
        to read the service as "ergy.grid"; now the cut lines are not rows at all."""
        chunk = Q030_CHUNK
        self.assertEqual([r.address for r in register_rows([chunk])], [2645, 2646])
        found = row_problems(GOOD.model_copy(update={"address": 2644}), [chunk],
                             "com.victronenergy.grid", "/Ac/Frequency")
        self.assertEqual(len(found), 1)
        self.assertIn("in no row", found[0])
        self.assertNotIn("ergy.grid", found[0])
        whole = chunk.replace("ergy.grid |", "com.victronenergy.grid |", 1)
        self.assertEqual(row_problems(GOOD.model_copy(update={"address": 2644}), [whole],
                                      "com.victronenergy.grid", "/Ac/Frequency"), [])

    def test_audit_path_regex_is_the_answer_stage_regex(self):
        self.assertEqual(audit.PATH_IN_QUESTION.pattern, answer.PATH_IN_QUESTION.pattern)

    def test_path_comes_only_from_the_question_text(self):
        self.assertEqual(question_path(QUESTION), "/Dc/Battery/Power")
        self.assertIsNone(question_path("Which register gives the battery current?"))


class TestAnswerLine(unittest.TestCase):
    retrieval = {"retrieved": ["a", "b", "c"], "retrieved_ids": ["x", "y", "z"]}
    row = ModelRow("m", "unused", usd_in=1.0, usd_out=5.0)

    def test_not_found_maps_to_null(self):
        outcome = Outcome(RegisterAnswer(not_found=True), RunUsage(), 0.5)
        line = answer_line("q001", outcome, self.retrieval, self.row, k=2)
        self.assertIsNone(line["answer"])
        self.assertEqual(line["retrieved_ids"], ["x", "y"])

    def test_answer_fields_and_cost(self):
        usage = RunUsage(requests=1, input_tokens=2000, output_tokens=200)
        line = answer_line("q001", Outcome(GOOD, usage, 1.0), self.retrieval, self.row)
        self.assertEqual(line["answer"], {"address": 842, "type": "int16", "scale": "1",
                                          "unit": "W"})
        self.assertAlmostEqual(line["cost_usd"], (2000 * 1.0 + 200 * 5.0) / 1e6)
        self.assertNotIn("error", line)

    def test_failed_answer_is_an_abstention_with_error(self):
        line = answer_line("q001", Outcome(None, RunUsage(), 1.0, "invalid: x"),
                           self.retrieval, self.row)
        self.assertIsNone(line["answer"])
        self.assertEqual(line["error"], "invalid: x")


class TestStub(unittest.TestCase):
    def test_copies_the_matching_row(self):
        prompt = build_prompt(QUESTION, IDS, [ROW_842, "other"])
        self.assertEqual(stub_answer(prompt), GOOD)

    def test_other_service_is_no_match(self):
        row = ROW_842.replace("com.victronenergy.system", "com.victronenergy.battery")
        self.assertTrue(stub_answer(build_prompt(QUESTION, IDS, [row, "x"])).not_found)

    def test_question_without_path_abstains(self):
        question = QUESTION.replace(" (/Dc/Battery/Power)", "")
        self.assertTrue(stub_answer(build_prompt(question, IDS, [ROW_842, "x"])).not_found)


class TestRetry(unittest.TestCase):
    def setUp(self):
        self.agent = make_agent()

    def ask(self, row):
        return answer_question(self.agent, row, QUESTION, IDS, [ROW_842, "other"])

    def test_valid_first_time_is_one_request(self):
        row, calls = scripted(GOOD.model_dump_json())
        outcome = self.ask(row)
        self.assertEqual((outcome.answer, calls[0], outcome.usage.requests), (GOOD, 1, 1))

    def test_one_retry_after_a_bad_citation(self):
        bad = GOOD.model_copy(update={"cited_chunks": ["field-list-0099"]})
        row, calls = scripted(bad.model_dump_json(), GOOD.model_dump_json())
        outcome = self.ask(row)
        self.assertEqual((outcome.answer, calls[0]), (GOOD, 2))

    def test_one_retry_after_broken_json(self):
        row, calls = scripted('{"not_found": fals', GOOD.model_dump_json())
        self.assertEqual((self.ask(row).answer, calls[0]), (GOOD, 2))

    def test_row_check_retry_then_abstain(self):
        wrong = GOOD.model_copy(update={"address": 843})
        row, calls = scripted(wrong.model_dump_json())
        outcome = answer_question(self.agent, row, QUESTION, IDS, CHUNKS,
                                  SYSTEM, "/Dc/Battery/Power")
        self.assertIsNone(outcome.answer)
        self.assertTrue(outcome.error.startswith("invalid:"))
        self.assertEqual(len(outcome.rejections), 2)
        self.assertIn("/Dc/Battery/Current", outcome.rejections[0])
        self.assertEqual(calls[0], 2)

    def test_row_check_retry_can_correct(self):
        wrong = GOOD.model_copy(update={"address": 843})
        row, calls = scripted(wrong.model_dump_json(), GOOD.model_dump_json())
        outcome = answer_question(self.agent, row, QUESTION, IDS, CHUNKS,
                                  SYSTEM, "/Dc/Battery/Power")
        self.assertEqual((outcome.answer, calls[0]), (GOOD, 2))
        self.assertEqual(len(outcome.rejections), 1)

    def test_row_check_off_accepts_the_neighbour(self):
        wrong = GOOD.model_copy(update={"address": 843})
        row, calls = scripted(wrong.model_dump_json())
        outcome = answer_question(self.agent, row, QUESTION, IDS, CHUNKS)
        self.assertEqual((outcome.answer, calls[0]), (wrong, 1))

    def test_gives_up_after_one_retry(self):
        bad = GOOD.model_copy(update={"address": None})
        row, calls = scripted(bad.model_dump_json())
        outcome = self.ask(row)
        self.assertIsNone(outcome.answer)
        self.assertTrue(outcome.error.startswith("invalid:"))
        self.assertEqual(calls[0], 2)


def synthetic_retrieval(questions: list[dict]) -> list[dict]:
    """Per question: one chunk with the expected row (answerable) and one filler chunk."""
    out = []
    for q in questions:
        rows = [f"{q['device']} | x | {e['address']} | {e['type']} | {e['scale']} | r | "
                f"{q['point']} | no | {e['unit']} | " for e in q["expected"][:1]]
        out.append({"id": q["id"], "retrieved": ["\n".join(rows) or "nothing", "filler"],
                    "retrieved_ids": ["c-0", "c-1"]})
    return out


class TestEndToEnd(unittest.TestCase):
    """The stub row through run() and grade.py, without the API."""

    questions = [q for q in read_jsonl(ROOT / "questions.jsonl") if q["source"] == "victron"]

    def victron(self, lines):
        results = [r for r in grade(self.questions, lines) if r.source == "victron"]
        return summary(results)

    def test_stub_on_synthetic_chunks(self):
        lines = run(MODELS["stub"], synthetic_retrieval(self.questions), self.questions)
        self.assertEqual(len(lines), 38)
        json.dumps(lines)  # every line serialises
        table = self.victron(lines)
        # The stub answers exactly the answerable questions that name the path in
        # parentheses (27 generated); the 6 hard ones don't, so it abstains there.
        self.assertEqual(table["fully correct"], "27/33 (82%)")
        self.assertEqual(table["correct abstention"], "5/5 (100%)")
        self.assertEqual(table["confident-wrong"], "0/38 (0%)")

    def test_cost_cap_stops_the_run(self):
        stub = MODELS["stub"]
        row = ModelRow("capped", stub.model, usd_in=1e6, max_usd=0.5)  # USD 1 per token
        lines = run(row, synthetic_retrieval(self.questions), self.questions)
        self.assertEqual(len(lines), 1)

    @unittest.skipUnless((ROOT / "work/day3/retrieval.jsonl").exists(), "no day-3 run")
    def test_stub_on_day3_retrieval(self):
        lines = run(MODELS["stub"], read_jsonl(ROOT / "work/day3/retrieval.jsonl"),
                    self.questions)
        table = self.victron(lines)
        self.assertEqual(table["fully correct"], "21/33 (64%)")
        self.assertEqual(table["confident-wrong"], "0/38 (0%)")
        self.assertEqual(table["retrieval hit@5"], "25/33 (76%)")


class TestCredentials(unittest.TestCase):
    """Which route api_model() takes. Every test runs in an emptied environment whose HOME
    is a fresh temporary dir, so the developer's own sign-in is never read."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def factory_not_called(self):
        self.fail("no client may be built when ANTHROPIC_API_KEY is set")

    def test_key_set_leaves_the_model_string_unchanged(self):
        os.environ["ANTHROPIC_API_KEY"] = "dummy-not-a-key"
        model = api_model("anthropic:claude-haiku-5-5", client_factory=self.factory_not_called)
        self.assertEqual(model, "anthropic:claude-haiku-5-5")

    def test_model_instance_is_left_alone(self):
        stub = MODELS["stub"].model
        self.assertIs(api_model(stub, client_factory=self.factory_not_called), stub)

    def test_no_key_uses_the_sdk_chain_client(self):
        client = AsyncAnthropic(auth_token="dummy-not-a-token")  # stands in for a sign-in
        model = api_model("anthropic:claude-haiku-5-5", client_factory=lambda: client)
        self.assertIsInstance(model, AnthropicModel)
        self.assertEqual(model.model_name, "claude-haiku-5-5")
        self.assertIs(model.client, client)

    def test_no_key_profile_credentials_are_accepted(self):
        fake = SimpleNamespace(credentials=object(), auth_token=None, api_key=None)
        with mock.patch.object(answer, "AnthropicModel") as model_cls, \
                mock.patch.object(answer, "AnthropicProvider") as provider_cls:
            api_model("anthropic:claude-sonnet-5-5", client_factory=lambda: fake)
        provider_cls.assert_called_once_with(anthropic_client=fake)
        model_cls.assert_called_once_with("claude-sonnet-5-5",
                                          provider=provider_cls.return_value)

    def test_auth_token_env_goes_through_the_chain(self):
        os.environ["ANTHROPIC_AUTH_TOKEN"] = "dummy-not-a-token"
        model = api_model("anthropic:claude-haiku-5-5")
        self.assertIsInstance(model, AnthropicModel)

    def test_empty_home_finds_nothing(self):
        # The SDK builds a client without credentials; it would fail at the first request.
        with self.assertRaises(NoCredential) as caught:
            api_model("anthropic:claude-haiku-5-5")
        self.assertIn("notes/day4.md section 4", str(caught.exception))

    def test_empty_config_dir_finds_nothing(self):
        # With ANTHROPIC_CONFIG_DIR set, the SDK raises at construction instead.
        os.environ["ANTHROPIC_CONFIG_DIR"] = self.tmp.name
        with self.assertRaises(NoCredential) as caught:
            api_model("anthropic:claude-haiku-5-5")
        self.assertIn("notes/day4.md section 4", str(caught.exception))

    def test_main_exits_with_the_message(self):
        os.environ["ANTHROPIC_CONFIG_DIR"] = self.tmp.name
        with self.assertRaises(SystemExit) as caught:
            answer.main("haiku", Path("unused"), Path("unused"))
        self.assertIn("ant auth login", str(caught.exception.code))

    def test_stub_needs_no_credential(self):
        self.assertIs(api_model(MODELS["stub"].model), MODELS["stub"].model)


if __name__ == "__main__":
    unittest.main()


# ---- day 6: SunSpec questions over vendor-document rows ------------------------------

SS_IDS = ["sma-5_2-40219", "fronius-i10x-034", "fronius-i11x-041"]
SS_CHUNKS = [
    "SunSpec model 103 (ID row at 40186 = offset 0); SMA doc, 5.2 Gateway, page 23\n"
    "No. | Description | CNT | Type | Access\n"
    "40219 | Internal temperature (TmpCab), in °CTmp_SF (40223) | 1 | int16 | RO",
    "SunSpec model 101/102/103 (ID row at 1 = offset 0); Fronius map, sheet I10X, row 34\n"
    "Start Offset | End Offset | Size | RW | Function codes | Name | Description | Type | "
    "Units | Scale Factor | Range of values\n"
    "34 | 34 | 1 | R | 0x03 | TmpCab | Cabinet Temperature | int16 | ° C | Tmp_SF | x",
    "SunSpec model 111/112/113 (ID row at 1 = offset 0); Fronius map, sheet I11X, row 41\n"
    "Start Offset | End Offset | Size | RW | Function codes | Name | Description | Type | "
    "Units | Scale Factor | Range of values\n"
    "41 | 42 | 2 | R | 0x03 | TmpCab | Cabinet Temperature | float32 | ° C |  | x",
]
SS_QUESTION = ("In SunSpec model 103 (Inverter (Three Phase)), where is the point TmpCab "
               "('Cabinet Temperature')? Give its offset from the model start (ID = 0), "
               "data type, scale-factor point and unit.")
SS_GOOD = SunSpecAnswer(not_found=False, number=40219, type="int16", scale="Tmp_SF",
                        unit="°C", cited_chunks=["sma-5_2-40219"])


class TestSunSpec(unittest.TestCase):
    def test_good_answer_passes(self):
        self.assertEqual(sunspec_problems(SS_GOOD, SS_IDS, SS_CHUNKS, "103"), [])

    def test_number_must_be_a_row(self):
        bad = SS_GOOD.model_copy(update={"number": 33})      # an offset, not a printed number
        found = sunspec_problems(bad, SS_IDS, SS_CHUNKS, "103")
        self.assertTrue(found[0].startswith("number 33 is the first cell of no row"))

    def test_row_of_another_model_is_rejected(self):
        other = SS_GOOD.model_copy(update={"number": 41, "cited_chunks": ["fronius-i11x-041"]})
        found = sunspec_problems(other, SS_IDS, SS_CHUNKS, "103")
        self.assertIn("belongs to model 111/112/113", found[0])
        self.assertEqual(sunspec_problems(other, SS_IDS, SS_CHUNKS, None), [])
        self.assertEqual(sunspec_problems(other, SS_IDS, SS_CHUNKS, "113"), [])

    def test_mapping_uses_the_rows_id_row(self):
        self.assertEqual(sunspec_offset(SS_GOOD, SS_IDS, SS_CHUNKS, "103"), (33, 40186))
        fronius = SS_GOOD.model_copy(update={"number": 34, "cited_chunks": ["fronius-i10x-034"]})
        self.assertEqual(sunspec_offset(fronius, SS_IDS, SS_CHUNKS, "103"), (33, 1))
        missing = SS_GOOD.model_copy(update={"number": 99})
        self.assertIsNone(sunspec_offset(missing, SS_IDS, SS_CHUNKS, "103"))

    def test_answer_line_holds_offset_and_vendor_number(self):
        retrieval = {"retrieved": SS_CHUNKS, "retrieved_ids": SS_IDS}
        line = answer_line("q011", Outcome(SS_GOOD, RunUsage(), 0.1), retrieval,
                           MODELS["stub"], model="103")
        self.assertEqual(line["answer"], {"address": 33, "type": "int16", "scale": "Tmp_SF",
                                          "unit": "°C"})
        self.assertEqual((line["vendor_number"], line["id_row"]), (40219, 40186))
        empty = answer_line("q011", Outcome(SunSpecAnswer(not_found=True), RunUsage(), 0.1),
                            retrieval, MODELS["stub"], model="103")
        self.assertIsNone(empty["answer"])

    def test_stub_copies_the_first_matching_row(self):
        prompt = build_prompt(SS_QUESTION, SS_IDS, SS_CHUNKS)
        got = stub_sunspec(prompt)
        self.assertEqual((got.number, got.type, got.cited_chunks),
                         (40219, "int16", ["sma-5_2-40219"]))
        fronius_first = build_prompt(SS_QUESTION, SS_IDS[1:], SS_CHUNKS[1:])
        got = stub_sunspec(fronius_first)
        self.assertEqual((got.number, got.scale, got.unit), (34, "Tmp_SF", "° C"))
        no_point = build_prompt("In SunSpec model 103, where is the energy counter?",
                                SS_IDS, SS_CHUNKS)
        self.assertTrue(stub_sunspec(no_point).not_found)

    def test_retry_on_wrong_model_then_correct(self):
        agent = make_agent("sunspec")
        wrong = SS_GOOD.model_copy(update={"number": 41, "cited_chunks": ["fronius-i11x-041"]})
        row, calls = scripted(wrong.model_dump_json(), SS_GOOD.model_dump_json())
        outcome = answer_question(agent, row, SS_QUESTION, SS_IDS, SS_CHUNKS, "103")
        self.assertEqual((outcome.answer, calls[0]), (SS_GOOD, 2))
        self.assertIn("belongs to model 111/112/113", outcome.rejections[0])

    def test_run_mixes_sources_through_the_stub(self):
        victron_q = {"id": "q001", "source": "victron", "question": QUESTION,
                     "device": SYSTEM}
        sunspec_q = {"id": "q011", "source": "sunspec", "question": SS_QUESTION,
                     "device": "103"}
        retrieval = [{"id": "q001", "retrieved": [ROW_842], "retrieved_ids": IDS[:1]},
                     {"id": "q011", "retrieved": SS_CHUNKS, "retrieved_ids": SS_IDS}]
        lines = run(MODELS["stub"], retrieval, [victron_q, sunspec_q])
        self.assertEqual(lines[0]["answer"]["address"], 842)
        self.assertEqual(lines[1]["answer"]["address"], 33)
        self.assertEqual(lines[1]["vendor_number"], 40219)
