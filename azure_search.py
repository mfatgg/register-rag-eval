"""Azure AI Search as a second retrieval backend (PLAN day 12), standard library only.

The same row chunks as the local day-5 index, the same `Hit` and retrieval lines
(`search.answer_line`), so answer.py, graph.py and grade.py read the output unchanged.
Only the store and the ranking move: Azure AI Search keeps the chunk text (keyword
field, BM25) and a 1,536-dim vector (text-embedding-3-small); a hybrid query sends both
and the service fuses them with reciprocal-rank fusion. The `service` filter is an OData
filter on a string collection, so a chunk valid for several services matches each.

Functional core: schema, documents, query bodies and response parsing are pure functions.
Imperative shell: `SearchClient` takes a `post(url, body, headers, method) -> dict` function, so
the tests use a fake and need no network; `urllib_post` is the real one. Authentication
is a bearer token from a caller-supplied function (Microsoft Entra ID: `az login` locally,
the job's managed identity on Azure); this module never reads a key file.

Licence rule (AZURE.md): only Victron register-list chunks (MIT) go to Azure. The SMA
PDF and the Fronius maps are licensed documents and stay local; `licence_check` refuses
them.
"""

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from corpus import Chunk
from search import MODES, Hit

API_VERSION = "2026-04-01"         # latest stable Search REST API (read 2026-12-20)
INDEX = "register-rows"
DIMENSIONS = 1536                  # text-embedding-3-small
VECTOR_FIELD = "vector"
UPLOAD_BATCH = 500                 # documents per upload request (limit: 1,000)
SEARCH_SCOPE = "https://search.azure.com/.default"
SELECT = "id,sheet,row_first,row_last,text,services"

# Chunk sources that may be indexed in Azure (corpus.py sheets of the Victron xlsx, MIT).
VICTRON_SHEETS = ("Field list", "Document versions", "Unit ID mapping")

class LicenceError(ValueError):
    """A chunk from a document that must not leave the machine."""


# ---- functional core -----------------------------------------------------------------

def licence_check(chunks: list[Chunk]) -> list[Chunk]:
    """The chunks, unchanged, if every one is a Victron register-list chunk."""
    bad = sorted({c.sheet for c in chunks if c.sheet not in VICTRON_SHEETS})
    if bad:
        raise LicenceError(f"not allowed in Azure (licensed documents): {bad}")
    return chunks


def services(chunk: Chunk) -> list[str]:
    """corpus/vendordocs keep several services as "a,b,c"; empty means none."""
    return [s for s in chunk.service.split(",") if s]


def index_schema(name: str = INDEX, dimensions: int = DIMENSIONS) -> dict:
    """Keyword field `text` (standard analyzer, BM25), a filterable `services`
    collection and a vector field (HNSW, cosine). The vector is not stored (not
    retrievable), which saves storage on the 50 MB free tier."""
    return {
        "name": name,
        "fields": [
            {"name": "id", "type": "Edm.String", "key": True, "filterable": True},
            {"name": "sheet", "type": "Edm.String", "filterable": True},
            {"name": "row_first", "type": "Edm.Int32"},
            {"name": "row_last", "type": "Edm.Int32"},
            {"name": "text", "type": "Edm.String", "searchable": True,
             "analyzer": "standard.lucene"},
            {"name": "services", "type": "Collection(Edm.String)", "filterable": True},
            {"name": VECTOR_FIELD, "type": "Collection(Edm.Single)", "searchable": True,
             "retrievable": False, "stored": False, "dimensions": dimensions,
             "vectorSearchProfile": "hnsw-cosine"},
        ],
        "vectorSearch": {
            "algorithms": [{"name": "hnsw", "kind": "hnsw",
                            "hnswParameters": {"metric": "cosine"}}],
            "profiles": [{"name": "hnsw-cosine", "algorithm": "hnsw"}],
        },
    }


def documents(chunks: list[Chunk], vectors: list[list[float]]) -> list[dict]:
    """Upload actions, one per chunk; ids are kept (Azure keys allow letters, digits,
    '_', '-', '=')."""
    return [{"@search.action": "upload", "id": c.id, "sheet": c.sheet,
             "row_first": c.row_first, "row_last": c.row_last, "text": c.text,
             "services": services(c), VECTOR_FIELD: v}
            for c, v in zip(chunks, vectors, strict=True)]


def batches(items: list, size: int) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def odata_string(value: str) -> str:
    """An OData string literal: single quotes doubled."""
    return "'" + value.replace("'", "''") + "'"


def query_body(text: str, vector: list[float] | None, k: int, mode: str = "hybrid",
               service: str | None = None) -> dict:
    """dense: vector query only; bm25: keyword only; hybrid: both, fused by the service
    (RRF). The filter is applied before ranking (vectorFilterMode preFilter), as in the
    local `search.search`."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    body: dict = {"top": k, "select": SELECT, "count": False}
    if mode in ("bm25", "hybrid"):
        body["search"] = text
        body["searchMode"] = "any"
    if mode in ("dense", "hybrid"):
        if vector is None:
            raise ValueError(f"mode {mode} needs a query vector")
        body["vectorQueries"] = [{"kind": "vector", "vector": vector,
                                  "fields": VECTOR_FIELD, "k": k}]
        body["vectorFilterMode"] = "preFilter"
    if service is not None:
        body["filter"] = f"services/any(s: s eq {odata_string(service)})"
    return body


def parse_hits(response: dict) -> list[Hit]:
    """Search response -> Hits in the service's order (its score, not ours)."""
    return [Hit(Chunk(d["id"], d["sheet"], d["row_first"], d["row_last"], d["text"],
                      ",".join(d.get("services") or [])),
                float(d["@search.score"]))
            for d in response.get("value", [])]


def upload_failures(response: dict) -> list[str]:
    return [f"{r.get('key')}: {r.get('errorMessage')}" for r in response.get("value", [])
            if not r.get("status")]


# ---- imperative shell ----------------------------------------------------------------

def urllib_post(url: str, body: dict, headers: dict, method: str = "POST",
                timeout: float = 60.0) -> dict:
    """The real transport. Errors carry the service's message, never the headers."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"{method} {url.split('?')[0]}: HTTP {exc.code}: {detail}") from None
    return json.loads(raw) if raw else {}


@dataclass
class SearchClient:
    endpoint: str                       # https://<name>.search.windows.net
    token: Callable[[], str]            # bearer token for SEARCH_SCOPE
    post: Callable[..., dict] = urllib_post
    index: str = INDEX
    api_version: str = API_VERSION

    def _url(self, path: str) -> str:
        return f"{self.endpoint.rstrip('/')}/{path}?api-version={self.api_version}"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token()}"}

    def create_index(self, dimensions: int = DIMENSIONS) -> dict:
        """Create or replace the index definition (PUT is idempotent)."""
        return self.post(self._url(f"indexes('{self.index}')"),
                         index_schema(self.index, dimensions), self._headers(), method="PUT")

    def upload(self, docs: list[dict], size: int = UPLOAD_BATCH) -> int:
        """Uploads in batches; raises on any per-document failure. Returns the count."""
        for batch in batches(docs, size):
            response = self.post(self._url(f"indexes('{self.index}')/docs/search.index"),
                                 {"value": batch}, self._headers())
            failed = upload_failures(response)
            if failed:
                raise RuntimeError(f"{len(failed)} documents failed: {failed[:3]}")
        return len(docs)

    def search(self, text: str, vector: list[float] | None, k: int, mode: str = "hybrid",
               service: str | None = None) -> list[Hit]:
        response = self.post(self._url(f"indexes('{self.index}')/docs/search.post.search"),
                             query_body(text, vector, k, mode, service), self._headers())
        return parse_hits(response)

    def stats(self) -> dict:
        """documentCount, storageSize and vectorIndexSize of the index."""
        return self.post(self._url(f"indexes('{self.index}')/search.stats"), None,
                         self._headers(), method="GET")
