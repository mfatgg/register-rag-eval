"""Indexer: embed every chunk locally and store it in SQLite.

Needs the day-3 venv (requirements-day3.txt):
    work/venv-day3/env/bin/python -I index.py work            # day 3: windows
    work/venv-day3/env/bin/python -I index.py work rows       # day 5: row chunks
    work/venv-day3/env/bin/python -I index.py work day6       # day 5 rows + vendor rows
    work/venv-day3/env/bin/python -I index.py work day8-sma   # day 6 + SMA superscripts apart
Writes work/day3/, work/day5/, work/day6/ or work/day8-sma/index.sqlite and prints chunk
count, model and timing. Day 6 adds the SMA PDF and Fronius map rows (vendordocs.py) to
the day-5 Victron row chunks, in one index. Day 8 is day 6 with the SMA superscripts
rendered apart ("in V, scale factor V_SF"); the day-6 index keeps the glued text.
"""

import resource
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from fastembed import TextEmbedding  # noqa: E402

from search import store  # noqa: E402
from vendordocs import chunks_for  # noqa: E402

MODEL = "BAAI/bge-small-en-v1.5"
THREADS = 2
BATCH = 16
MEMORY_CAP = 4 * 1024 ** 3      # bytes of address space; see memory pitfalls


def open_model(work_dir: Path) -> TextEmbedding:
    return TextEmbedding(MODEL, cache_dir=str(work_dir / "venv-day3" / "models"),
                         threads=THREADS)


INDEX_DIRS = {"windows": "day3", "rows": "day5", "day6": "day6", "day8-sma": "day8-sma"}


def main(work_dir: Path, chunking: str) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_CAP, MEMORY_CAP))
    chunks = chunks_for(work_dir, chunking)
    model = open_model(work_dir)
    start = time.perf_counter()
    vectors = [v.tolist() for v in model.embed([c.text for c in chunks], batch_size=BATCH)]
    seconds = time.perf_counter() - start
    out = work_dir / INDEX_DIRS[chunking]
    out.mkdir(exist_ok=True)
    with sqlite3.connect(out / "index.sqlite") as db:
        store(db, chunks, vectors)
    print(f"{len(chunks)} chunks, dim {len(vectors[0])}, model {MODEL}, "
          f"embed {seconds:.1f} s ({1000 * seconds / len(chunks):.0f} ms/chunk)")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "windows")
