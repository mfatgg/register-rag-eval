"""Azure rows C/D (day 12): config, the Azure OpenAI model row, embeddings, index build,
retrieval and the shared answer/graph stages, all with fakes. No network, no credential.

Needs the Azure venv (requirements-azure.txt: openai, azure-identity, Pydantic AI,
LangGraph); skipped under the system python3 and the day-3 venv.
"""

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    import openai  # noqa: F401
    import azure.identity  # noqa: F401
    import langgraph  # noqa: F401
except ModuleNotFoundError:
    raise unittest.SkipTest("needs the Azure venv (requirements-azure.txt)") from None

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import answer  # noqa: E402
import azure_eval  # noqa: E402
from azure_eval import (AzureConfig, ConfigError, Embedder, answer_all,  # noqa: E402
                        async_token, azure_row, build_index, chat_model, config_from_env,
                        retrieve, v1_url)
from azure_search import LicenceError, SearchClient  # noqa: E402
from corpus import Chunk  # noqa: E402
from grade import grade, read_jsonl, summary  # noqa: E402
from search import Hit  # noqa: E402

answer.quiet_pydantic_ai()

HEADER = answer.HEADER
ROW_842 = ("com.victronenergy.system | Battery Power (System) | 842 | int16 | 1 | "
           "-32768 to 32767 | /Dc/Battery/Power | no | W | Postive: charging")
CHUNK_842 = Chunk("field-list-row-0842", "Field list", 842, 842, HEADER + "\n" + ROW_842,
                  "com.victronenergy.system")
OTHER = Chunk("field-list-row-0100", "Field list", 100, 100,
              HEADER + "\ncom.victronenergy.vebus | Something | 100 | uint16 | 1 | x | "
              "/Foo | no | V | ", "com.victronenergy.vebus")
CFG = AzureConfig("https://acct.openai.azure.com/", "https://srch.search.windows.net")


class FakeEmbeddings:
    def __init__(self):
        self.calls = []

    def create(self, model, input):
        self.calls.append((model, list(input)))
        data = [SimpleNamespace(index=i, embedding=[float(len(t)), 1.0])
                for i, t in enumerate(input)]
        return SimpleNamespace(data=list(reversed(data)),          # order must be restored
                               usage=SimpleNamespace(total_tokens=10 * len(input)))


def fake_embedder():
    fake = FakeEmbeddings()
    return Embedder(SimpleNamespace(embeddings=fake), "emb"), fake


class FakeSearch:
    """A SearchClient stand-in: records calls; search returns the chunks of the service."""

    index = "ix"

    def __init__(self, chunks):
        self.chunks = chunks
        self.calls = []

    def create_index(self, dimensions):
        self.calls.append(("create", dimensions))

    def upload(self, docs):
        self.calls.append(("upload", len(docs)))
        return len(docs)

    def search(self, text, vector, k, mode, service):
        self.calls.append(("search", text, vector, k, mode, service))
        return [Hit(c, 1.0 / (i + 1)) for i, c in enumerate(self.chunks)
                if service is None or service in c.service.split(",")][:k]


class TestConfig(unittest.TestCase):
    def test_missing(self):
        with self.assertRaises(ConfigError) as ctx:
            config_from_env({"AZURE_OPENAI_ENDPOINT": "x"})
        self.assertIn("AZURE_SEARCH_ENDPOINT", str(ctx.exception))

    def test_defaults_and_overrides(self):
        env = {"AZURE_OPENAI_ENDPOINT": "o", "AZURE_SEARCH_ENDPOINT": "s"}
        self.assertEqual(config_from_env(env), AzureConfig("o", "s"))
        self.assertEqual(config_from_env(env).deployment, "gpt-5.4-mini")
        env["AZURE_OPENAI_DEPLOYMENT"] = "other"
        self.assertEqual(config_from_env(env).deployment, "other")

    def test_v1_url(self):
        self.assertEqual(v1_url("https://a.openai.azure.com/"),
                         "https://a.openai.azure.com/openai/v1/")
        self.assertEqual(v1_url("https://a.openai.azure.com"),
                         "https://a.openai.azure.com/openai/v1/")


class TestModelRow(unittest.TestCase):
    def test_chat_model_on_the_v1_endpoint(self):
        async def token():
            return "T"
        model = chat_model(CFG, token)
        self.assertEqual(model.model_name, "gpt-5.4-mini")
        self.assertEqual(str(model.client.base_url), "https://acct.openai.azure.com/openai/v1/")

    def test_row_prices_and_cap(self):
        async def token():
            return "T"
        row = azure_row(CFG, token, max_usd=0.2)
        self.assertEqual((row.name, row.usd_in, row.usd_out, row.max_usd),
                         ("azure-gpt-5.4-mini", 0.83, 4.95, 0.2))
        luna = azure_row(AzureConfig("o", "s", deployment="gpt-6-luna"), token)
        self.assertEqual((luna.usd_in, luna.usd_out), (0.11, 0.55))
        with self.assertRaises(ConfigError):
            azure_row(AzureConfig("o", "s", deployment="unpriced"), token)
        self.assertEqual(row.settings["openai_reasoning_effort"], "low")

    def test_async_token_wraps_a_sync_provider(self):
        self.assertEqual(asyncio.run(async_token(lambda: "abc")()), "abc")


class TestSteps(unittest.TestCase):
    def test_embedder_batches_orders_and_counts(self):
        embedder, fake = fake_embedder()
        vectors = embedder.embed(["a", "bb", "ccc"], size=2)
        self.assertEqual(vectors, [[1.0, 1.0], [2.0, 1.0], [3.0, 1.0]])
        self.assertEqual([len(c[1]) for c in fake.calls], [2, 1])
        self.assertEqual(embedder.tokens, 30)
        self.assertAlmostEqual(embedder.usd(), 30 * 0.022 / 1e6)

    def test_build_index(self):
        embedder, _ = fake_embedder()
        search = FakeSearch([])
        out = build_index([CHUNK_842, OTHER], search, embedder)
        self.assertEqual(search.calls, [("create", 2), ("upload", 2)])
        self.assertEqual((out["chunks"], out["dimensions"], out["embed_tokens"]), (2, 2, 20))

    def test_build_index_refuses_vendor_chunks(self):
        embedder, fake = fake_embedder()
        sma = Chunk("s", "SMA STP60/SHP75/STPS60 SunSpec Modbus TI v1.5", 1, 1, "x", "101")
        with self.assertRaises(LicenceError):
            build_index([CHUNK_842, sma], FakeSearch([]), embedder)
        self.assertEqual(fake.calls, [])        # nothing embedded or sent

    def test_retrieve_lines_and_filter(self):
        embedder, _ = fake_embedder()
        search = FakeSearch([OTHER, CHUNK_842])
        q = {"id": "q001", "question": "Q?", "device": "com.victronenergy.system"}
        [line] = retrieve([q], search, embedder)
        self.assertEqual(line["retrieved_ids"], [CHUNK_842.id])
        self.assertEqual(line["config"]["backend"], "azure")
        self.assertEqual(search.calls[0][4:], ("hybrid", "com.victronenergy.system"))
        [line] = retrieve([q], search, embedder, use_filter=False)
        self.assertEqual(len(line["retrieved_ids"]), 2)

    def test_bm25_does_not_embed(self):
        embedder, fake = fake_embedder()
        retrieve([{"id": "q", "question": "Q", "device": "d"}], FakeSearch([]), embedder,
                 mode="bm25")
        self.assertEqual(fake.calls, [])

    def test_shared_stages_end_to_end_with_the_stub(self):
        """Azure-shaped retrieval -> answer.run / graph.run_graph (stub model) -> grade:
        the same code path rows C and D use, with the deterministic stub instead of luna."""
        questions = [q for q in read_jsonl(ROOT / "questions.jsonl") if q["id"] == "q001"]
        embedder, _ = fake_embedder()
        retrieval = retrieve(questions, FakeSearch([OTHER, CHUNK_842]), embedder)
        for use_graph in (False, True):
            with self.subTest(graph=use_graph):
                lines = answer_all(answer.MODELS["stub"], retrieval, questions, use_graph)
                self.assertEqual(lines[0]["answer"], {"address": 842, "type": "int16",
                                                      "scale": "1", "unit": "W"})
                self.assertEqual(summary(grade(questions, lines))["fully correct"], "1/1 (100%)")


class TestModule(unittest.TestCase):
    def test_no_key_names_read(self):
        """Entra ID only: the module never reads an API-key variable."""
        source = (ROOT / "azure_eval.py").read_text() + (ROOT / "azure_search.py").read_text()
        for name in ("AZURE_OPENAI_API_KEY", "AZURE_SEARCH_API_KEY", "api-key"):
            self.assertNotIn(name, source)

    def test_scopes(self):
        self.assertEqual(azure_eval.OPENAI_SCOPE, "https://ai.azure.com/.default")
        self.assertIsInstance(SearchClient("e", lambda: "t").api_version, str)


if __name__ == "__main__":
    unittest.main()
