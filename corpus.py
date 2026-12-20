"""Day-3 corpus: the Victron register xlsx rendered to text, and a baseline chunker.

Rendering is deliberately naive, the way a user without domain tooling would do it:
one document per sheet, one text line per non-empty row, cells joined with " | ".
No header is repeated, no row is kept whole: that is day 5's improvement.

Baseline chunker (day 3): fixed-size character windows with overlap. Each chunk keeps
its sheet and the spreadsheet row range it touches, so a miss can be traced back.

Row chunker (day 5, `chunking="rows"`): on the Field list sheet, one chunk per row, the
text being the header row, a line break and the row; the row's service is kept as
metadata for filtering. The other sheets keep the window chunker.

Usage: python3 -I corpus.py work [windows|rows]    (prints corpus statistics)
"""

import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from spotcheck import xlsx_rows  # noqa: E402

XLSX = Path("victron_repo") / "CCGX-Modbus-TCP-register-list.xlsx"
CHUNK_SIZE = 800        # characters; fixed before the first run
CHUNK_OVERLAP = 200
ROW_SHEET = "Field list"   # the register table; one chunk per row with chunking="rows"
HEADER_ROW = 2             # spreadsheet row of its column names
CHUNKINGS = ("windows", "rows")

NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
NS_PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"


@dataclass(frozen=True)
class Document:
    sheet: str
    lines: list[str]
    rows: list[int]         # spreadsheet row number (1-based) of each line


@dataclass(frozen=True)
class Chunk:
    id: str
    sheet: str
    row_first: int
    row_last: int
    text: str
    service: str = ""       # dbus service of a row chunk; "" for every other chunk


SERVICE_NAME = re.compile(r"com\.victronenergy\.\w+")


@dataclass(frozen=True)
class FieldRow:
    """One complete register row of the Field list (cells as rendered by render_row)."""

    service: str
    address: int
    type: str
    scale: str
    path: str
    unit: str


def field_row(line: str) -> FieldRow | None:
    """The line as a register row, or None if it is not a whole row (audit 2026-12-18).

    A window chunk (day 3) may start or end inside a row. A line counts only if
    - its first cell is a whole service name (a cut first line starts mid-cell, e.g.
      "ergy.grid", and is rejected), and
    - it has at least 8 cells, so the dbus-path cell (6) is closed by the next separator
      and cells 0-6 are whole. Every non-RESERVED row of the sheet has the writable cell
      (7); only RESERVED rows have fewer cells.
    - the Address cell is an integer (ranges such as "920-929" are RESERVED blocks).
    Cells after 7 (unit, remarks) can still be cut on a window's last line; the row
    chunks of day 5 on never cut a row.
    """
    cells = [c.strip() for c in line.split("|")]
    if len(cells) < 8 or not SERVICE_NAME.fullmatch(cells[0]) or not cells[2].isdigit():
        return None
    return FieldRow(cells[0], int(cells[2]), cells[3], cells[4], cells[6],
                    cells[8] if len(cells) > 8 else "")


def field_rows(text: str) -> list[FieldRow]:
    """Every complete register row in a chunk's text."""
    return [r for r in map(field_row, text.splitlines()) if r is not None]


def sheet_paths(workbook_xml: bytes, rels_xml: bytes) -> list[tuple[str, str]]:
    """(sheet name, zip path) in workbook order."""
    rels = ET.fromstring(rels_xml).iter(f"{NS_PKG}Relationship")
    targets = {r.get("Id"): r.get("Target") for r in rels}
    out = []
    for sheet in ET.fromstring(workbook_xml).iter(f"{NS_MAIN}sheet"):
        target = targets[sheet.get(f"{NS_REL}id")].lstrip("/")
        out.append((sheet.get("name"), target if target.startswith("xl/") else f"xl/{target}"))
    return out


def render_row(cells: list[str]) -> str:
    """Cells joined with " | ", trailing empties dropped, line breaks flattened."""
    values = [" ".join(c.split()) for c in cells]
    while values and not values[-1]:
        values.pop()
    return " | ".join(values)


def render_sheet(sheet: str, rows: list[list[str]]) -> Document:
    lines, numbers = [], []
    for number, cells in enumerate(rows, start=1):
        line = render_row(cells)
        if line:
            lines.append(line)
            numbers.append(number)
    return Document(sheet, lines, numbers)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def chunk_document(doc: Document, size: int = CHUNK_SIZE,
                   overlap: int = CHUNK_OVERLAP) -> list[Chunk]:
    """Fixed-size character windows over the joined text; rows may be cut anywhere."""
    if not 0 <= overlap < size:
        raise ValueError("need 0 <= overlap < size")
    text = "\n".join(doc.lines)
    starts, pos = [], 0
    for line in doc.lines:
        starts.append(pos)
        pos += len(line) + 1
    chunks, begin = [], 0
    while begin < len(text):
        end = min(begin + size, len(text))
        first = bisect_right(starts, begin) - 1
        last = bisect_right(starts, end - 1) - 1
        chunks.append(Chunk(f"{slug(doc.sheet)}-{len(chunks):04d}", doc.sheet,
                            doc.rows[first], doc.rows[last], text[begin:end]))
        if end == len(text):
            break
        begin = end - overlap
    return chunks


def row_chunks(doc: Document, header_row: int = HEADER_ROW) -> list[Chunk]:
    """One chunk per row after the header: header line + row line, service as metadata.
    Rows above the header (the sheet's note) become plain chunks without a service."""
    header = doc.lines[doc.rows.index(header_row)]
    chunks = []
    for line, number in zip(doc.lines, doc.rows, strict=True):
        if number == header_row:
            continue
        if number < header_row:
            text, service = line, ""
        else:
            text, service = f"{header}\n{line}", line.split(" | ", 1)[0].strip()
        chunks.append(Chunk(f"{slug(doc.sheet)}-row-{number:04d}", doc.sheet, number, number,
                            text, service))
    return chunks


def chunk_documents(docs: list[Document], chunking: str = "windows") -> list[Chunk]:
    if chunking not in CHUNKINGS:
        raise ValueError(f"chunking must be one of {CHUNKINGS}")
    out = []
    for doc in docs:
        rows = chunking == "rows" and doc.sheet == ROW_SHEET
        out += row_chunks(doc) if rows else chunk_document(doc)
    return out


def load_documents(xlsx_path: Path) -> list[Document]:
    with zipfile.ZipFile(xlsx_path) as data:
        paths = sheet_paths(data.read("xl/workbook.xml"), data.read("xl/_rels/workbook.xml.rels"))
        return [render_sheet(name, xlsx_rows(data, path)) for name, path in paths]


def load_chunks(work_dir: Path, chunking: str = "windows") -> list[Chunk]:
    return chunk_documents(load_documents(work_dir / XLSX), chunking)


def main(work_dir: Path, chunking: str) -> None:
    for doc in load_documents(work_dir / XLSX):
        chunks = chunk_documents([doc], chunking)
        chars = sum(len(c.text) for c in chunks)
        print(f"{doc.sheet}: {len(doc.lines)} lines, {len(chunks)} chunks, {chars} chunk chars")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "windows")
