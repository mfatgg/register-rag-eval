"""Vector store and search, standard library only (so the tests run without the venv).

- Vectors are float32 BLOBs in SQLite; search is brute-force cosine in Python
  (about 1,000 chunks x 384 dimensions, no index needed).
- Day 3: dense only. Day 5: `search()` adds BM25 and hybrid (reciprocal-rank fusion,
  k = RRF_K) and an optional `service` filter applied before ranking.
"""

import math
import re
import sqlite3
from array import array
from collections import Counter
from dataclasses import dataclass

from corpus import Chunk

SCHEMA = """CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY, sheet TEXT, row_first INTEGER, row_last INTEGER,
    text TEXT, vec BLOB, service TEXT NOT NULL DEFAULT '')"""
RRF_K = 60          # Cormack, Clarke, Buettcher (SIGIR 2009); fixed, not tuned
MODES = ("dense", "bm25", "hybrid")


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


def pack(vec: list[float]) -> bytes:
    return array("f", vec).tobytes()


def unpack(blob: bytes) -> list[float]:
    return array("f", blob).tolist()


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def rank(scores: list[tuple[Chunk, float]], k: int) -> list[Hit]:
    """Top k by score; ties broken by chunk id, so the order is deterministic."""
    ordered = sorted(scores, key=lambda cs: (-cs[1], cs[0].id))
    return [Hit(c, s) for c, s in ordered[:k]]


def vector_search(query: list[float], rows: list[tuple[Chunk, list[float]]],
                  k: int) -> list[Hit]:
    return rank([(c, cosine(query, v)) for c, v in rows], k)


def tokenize(text: str) -> list[str]:
    """Lower-case word tokens; a dbus path like /Dc/0/Voltage stays one token."""
    return re.findall(r"[a-z0-9_./\[\]-]+", text.lower())


def bm25_search(query: str, chunks: list[Chunk], k: int,
                k1: float = 1.5, b: float = 0.75) -> list[Hit]:
    docs = [Counter(tokenize(c.text)) for c in chunks]
    if not docs:
        return []
    avg_len = sum(sum(d.values()) for d in docs) / len(docs)
    df = Counter(t for d in docs for t in d)
    n = len(docs)
    terms = set(tokenize(query))
    scores = []
    for chunk, tf in zip(chunks, docs, strict=True):
        length = sum(tf.values())
        score = 0.0
        for t in terms & tf.keys():
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            score += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * length / avg_len))
        scores.append((chunk, score))
    return rank(scores, k)


def rrf(rankings: list[list[Hit]], k: int, rrf_k: int = RRF_K) -> list[Hit]:
    """Reciprocal-rank fusion: score = sum over rankings of 1 / (rrf_k + rank)."""
    scores: dict[str, float] = {}
    chunks: dict[str, Chunk] = {}
    for ranking in rankings:
        for position, hit in enumerate(ranking, start=1):
            scores[hit.chunk.id] = scores.get(hit.chunk.id, 0.0) + 1 / (rrf_k + position)
            chunks[hit.chunk.id] = hit.chunk
    return rank([(chunks[i], s) for i, s in scores.items()], k)


def search(query_text: str, query_vec: list[float], rows: list[tuple[Chunk, list[float]]],
           k: int, mode: str = "dense", service: str | None = None) -> list[Hit]:
    """Top k by mode. With `service`, only chunks of that service are ranked (none left:
    no hits); a chunk's service may list several values separated by commas (day 6: a
    vendor table valid for models 101, 102 and 103 has service "101,102,103"). Hybrid fuses the full dense ranking with the BM25 hits of score > 0 (a zero
    BM25 score carries no evidence, so it does not get a rank)."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if service is not None:
        rows = [(c, v) for c, v in rows if service in c.service.split(",")]
    chunks = [c for c, _ in rows]
    if mode == "dense":
        return vector_search(query_vec, rows, k)
    if mode == "bm25":
        return bm25_search(query_text, chunks, k)
    lexical = [h for h in bm25_search(query_text, chunks, len(chunks)) if h.score > 0]
    return rrf([vector_search(query_vec, rows, len(rows)), lexical], k)


def store(db: sqlite3.Connection, chunks: list[Chunk], vectors: list[list[float]]) -> None:
    db.execute(SCHEMA)
    db.execute("DELETE FROM chunks")
    db.executemany("INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [(c.id, c.sheet, c.row_first, c.row_last, c.text, pack(v), c.service)
                    for c, v in zip(chunks, vectors, strict=True)])
    db.commit()


def load(db: sqlite3.Connection) -> list[tuple[Chunk, list[float]]]:
    """Reads day-3 indexes (no service column) and day-5 indexes alike."""
    columns = {r[1] for r in db.execute("PRAGMA table_info(chunks)")}
    service = "service" if "service" in columns else "''"
    rows = db.execute(f"SELECT id, sheet, row_first, row_last, text, {service}, vec "
                      "FROM chunks ORDER BY id")
    return [(Chunk(*r[:6]), unpack(r[6])) for r in rows]


def answer_line(question_id: str, hits: list[Hit], seconds: float) -> dict:
    """A retrieval-only line for grade.py: no answer, ranked chunk texts."""
    return {"id": question_id, "answer": None,
            "retrieved": [h.chunk.text for h in hits],
            "retrieved_ids": [h.chunk.id for h in hits],
            "scores": [round(h.score, 4) for h in hits],
            "seconds": round(seconds, 4)}
