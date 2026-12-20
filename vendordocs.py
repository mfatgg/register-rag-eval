"""Day 6: two vendor documents as the SunSpec corpus, one chunk per register row.

Sources (URLs, versions, terms and checksums: notes/day6.md; files stay in gitignored work/):
- SMA PDF: "SUNNY TRIPOWER 60 / SUNNY HIGHPOWER PEAK1 / SUNNY TRIPOWER STORAGE 60 -
  SunSpec Modbus Interface", STP60_SHP75_STPS60-SunSpec_Modbus-TI-en-15, version 1.5.
- Fronius register maps, SE_EI_Modbus_Sunspec_Maps_State_Codes_Events_EN.zip (v1.1.7-0),
  xlsx files read from the zip in memory (never extracted).

Every chunk has the same three lines, so grade.py and answer.py read both alike:
    SunSpec model <ids> (ID row at <n> = offset 0); <document>, <where>
    <column names>
    <number> | <the row's other cells>
<n> is the number the document prints for the model's ID row, <number> the one it prints
for this row. The chunk's `service` is the model ids joined by commas ("103", or
"101,102,103" where one table is valid for three models).

Address mapping (the frozen truth holds SunSpec offsets, ID register = offset 0):
offset = number - n, in each document's own numbering (`vendor_to_offset`).
- SMA prints absolute register numbers starting at 40001 (wire address = number - 1);
  model 103 has its ID row at 40186, so TmpCab at 40219 is offset 33.
- Fronius model sheets print a 1-based "Start Offset" (ID row = 1), so AphA at 4 is
  offset 3. Whether a document is 0- or 1-based cancels out.

SMA parsing (`parse_sma`): `pdftotext -layout` (poppler-utils, a system tool). A table row
has an anchor line "<number> [text] <CNT> <type> <access>"; its wrapped description lies
around the anchor, so the lines of each blank-line-separated block are given to the
anchors by `assign_lines()`. Page headers, footers and column headings are dropped. A
"Model ID (ID)" row opens a model (if its ids moved to the next page, they are taken from
the next row); a section heading (5.x) closes it.

Usage: python3 -I vendordocs.py work          (prints rows per document and model)
       python3 -I vendordocs.py work check    (every model row against the SunSpec truth)
"""

import html
import io
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from corpus import Chunk, sheet_paths  # noqa: E402
from corpus import load_chunks as corpus_chunks  # noqa: E402
from spotcheck import xlsx_rows  # noqa: E402
from truth import load_all  # noqa: E402

SMA_PDF = Path("sma_pdf") / "STP60_SHP75_STPS60-SunSpec_Modbus-TI-en-15.pdf"
SMA_DOC = "SMA STP60/SHP75/STPS60 SunSpec Modbus TI v1.5"
SMA_COLUMNS = "No. | Description | CNT | Type | Access"

FRONIUS_ZIP = Path("fronius_maps") / "SE_EI_Modbus_Sunspec_Maps_State_Codes_Events_EN.zip"
FRONIUS_DIR = "SE_EI_Modbus_Sunspec_Maps_State_Codes_Events/"
# (file in the zip, sheets to use). The Float file repeats the Int&SF file's 120-124 and
# 160 sheets; only its own inverter sheet (111-113) is used, so no row is indexed twice.
# The meter Float file (211-213) is left out: no question uses those models.
FRONIUS_SHEETS = (
    ("Inverter_Register_Map_Int&SF_v1.0_with_SYMOHYBRID_MODEL_124.xlsx",
     ("C001 Common", "I10X Inverter", "I120 Nameplate", "I121 Basic", "I122 Extended",
      "I123 Immediate", "I160 MultiMPPT", "IC124 Basic Storage Control")),
    ("Inverter_Register_Map_Float_v1.0_with_SYMOHYBRID_MODEL_124.xlsx", ("I11X Inverter",)),
    ("Meter_Register_Map_Int&SF_v1.0.xlsx", ("C001 Common", "M20X Meter")),
)
FRONIUS_DOC = "Fronius Datamanager register map"

TYPES = ("uint16", "int16", "uint32", "int32", "uint64", "int64", "acc16", "acc32", "acc64",
         "sunssf", "string", "enum16", "enum32", "bitfield16", "bitfield32", "float32",
         "pad", "ipaddr", "ipv6addr", "count")
ANCHOR = re.compile(r"^\s*(4\d{4})\b(.*?)\s+(\d{1,3})\s+(" + "|".join(TYPES)
                    + r")\s+(RO|RW|WO|R/W)\s*$")
HEADING = re.compile(r"^\s*(5\.\d+(?:\.\d+)?)\s+(\S.*?)\s*$")
MODEL_IDS = re.compile(r"(?<![\d.])(\d{1,3}) = ")
MOVED_IDS = re.compile(r"^((?:\d{1,3} = SunSpec .*?model\s*)+)(.*)$", re.IGNORECASE)
NOISE = (
    re.compile(r"^\s*Technical Information\s+STP60"),
    re.compile(r"STP60_SHP75.*-TI-en-\d+\s+\d*\s*$"),
    re.compile(r"SMA Solar Technology AG\s*$"),
    re.compile(r"^\s*(No\.|\(DEC\)|\(WORD\)|CNT|Type|Access|Description / Number code|"
               r"Header:|Fixed block:|Repeating block:?)\s*$"),
    re.compile(r"^\s*\(WORD\)\s+Access\s*$"),
)


@dataclass(frozen=True)
class VendorRow:
    number: int              # the row's register number as printed
    cells: tuple[str, ...]   # the row's other cells, as printed
    models: tuple[int, ...]  # SunSpec model ids; () for SMA-specific or header rows
    id_row: int | None       # number printed for the model's ID row
    doc: str
    where: str               # section and page, or sheet and row
    columns: str
    key: str                 # unique part of the chunk id


# ---- the mapping --------------------------------------------------------------------

def vendor_to_offset(number: int, id_row: int) -> int:
    """SunSpec offset (ID register = 0) of a row printed in the same numbering as the
    model's ID row. Raises if the row lies before the ID row."""
    if number < id_row:
        raise ValueError(f"number {number} lies before the model's ID row {id_row}")
    return number - id_row


def offset_to_vendor(offset: int, id_row: int) -> int:
    if offset < 0:
        raise ValueError("offset must be >= 0")
    return id_row + offset


# ---- SMA PDF ------------------------------------------------------------------------

def is_noise(line: str) -> bool:
    return any(p.search(line) for p in NOISE)


def assign_lines(block: list[str]) -> list[tuple[re.Match, list[str]]]:
    """Give the lines of one blank-line-separated block to its anchor lines.

    A "bare" anchor (no text on its own line) owns the lines between a texty anchor
    before it and itself (its wrapped cell starts above the number) and the lines after
    it; lines between two bare anchors are split in half (upper half to the upper one). A texty anchor owns the lines after it, up to the next anchor. Lines before the
    first anchor go to the first anchor. Blocks without an anchor are dropped."""
    anchors = [(i, m) for i, m in ((i, ANCHOR.match(x)) for i, x in enumerate(block)) if m]
    if not anchors:
        return []
    owned: dict[int, list[int]] = {i: [] for i, _ in anchors}
    bare = {i for i, m in anchors if not m.group(2).strip()}
    for i in range(len(block)):
        if i in owned:
            continue
        prev = max((a for a, _ in anchors if a < i), default=None)
        nxt = min((a for a, _ in anchors if a > i), default=None)
        if prev is not None and nxt is not None and prev in bare and nxt in bare:
            # between two wrapped cells: the first half ends the upper one
            between = nxt - prev - 1
            owned[prev if i - prev <= between // 2 else nxt].append(i)
        elif nxt is not None and (prev is None or (nxt in bare and prev not in bare)):
            owned[nxt].append(i)
        else:
            owned[prev].append(i)
    out = []
    for i, m in anchors:
        above = [block[j] for j in owned[i] if j < i]
        below = [block[j] for j in owned[i] if j > i]
        out.append((m, above + [m.group(2)] + below))
    return out


def _sma_row(m: re.Match, parts: list[str], section: str, page: int) -> VendorRow:
    description = " ".join(" ".join(p.split()) for p in parts if p.strip())
    number = int(m.group(1))
    return VendorRow(number, (description, m.group(3), m.group(4), m.group(5)), (), None,
                     SMA_DOC, f"{section}, page {page}", SMA_COLUMNS,
                     f"sma-{section.split(' ', 1)[0].replace('.', '_') or 'x'}-{number}")


def parse_sma(text: str) -> list[VendorRow]:
    """Every register row of the SMA allocation tables, in document order."""
    rows: list[VendorRow] = []
    state = {"section": "", "models": (), "start": None, "pending": None}

    def add(row: VendorRow) -> None:
        if state["pending"] is not None:       # ids of the last ID row moved to this row
            moved = MOVED_IDS.match(row.cells[0])
            if moved:
                ids = tuple(int(x) for x in MODEL_IDS.findall(moved.group(1)))
                head = rows[state["pending"]]
                rows[state["pending"]] = replace(
                    head, cells=(f"{head.cells[0]} {moved.group(1).strip()}",) + head.cells[1:],
                    models=ids, id_row=head.number)
                state["models"], state["start"] = ids, head.number
                row = replace(row, cells=(moved.group(2),) + row.cells[1:])
            state["pending"] = None
        if "Model ID (ID)" in row.cells[0]:
            ids = tuple(int(x) for x in MODEL_IDS.findall(row.cells[0]))
            state["models"], state["start"] = ids, row.number
            if not ids:
                state["pending"] = len(rows)
        if state["models"] and row.number >= state["start"]:
            row = replace(row, models=state["models"], id_row=state["start"])
        rows.append(row)

    def flush(block: list[str], page: int) -> None:
        for m, parts in assign_lines(block):
            add(_sma_row(m, parts, state["section"], page))

    for page_no, page in enumerate(text.split("\f"), start=1):
        block: list[str] = []
        for line in page.split("\n") + [""]:
            heading = HEADING.match(line)
            if heading and "...." not in line and not ANCHOR.match(line):
                flush(block, page_no)
                block = []
                number, title = heading.groups()
                if number.count(".") == 1:
                    state["section"] = f"{number} {' '.join(title.split())}"
                state["models"], state["start"] = (), None
            elif is_noise(line):
                continue
            elif line.strip():
                block.append(line)
            else:
                flush(block, page_no)
                block = []
    return rows


# ---- SMA superscripts (decision 2026-12-20, notes/audit.md #2b) ----------------------------
# The PDF prints a value's unit on the baseline and its scale-factor point name right
# after it as a raised, smaller word (e.g. unit V, superscript V_SF). `pdftotext -layout`
# glues the two ("in VV_SF (40199)") or, rarely, puts the raised word on a line of its
# own above the unit. The pairs come from the PDF's word boxes (`pdftotext -bbox`), not
# from a guess about unit names; the layout text is then rewritten page by page to
# "in V, scale factor V_SF (40199)". Day 6/7 indexes keep the old text (superscripts=False).

BBOX_WORD = re.compile(r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">'
                       r'(.*?)</word>')
SCALE_FACTOR = ", scale factor "


def superscript_pairs(bbox_html: str) -> list[set[tuple[str, str]]]:
    """Per page: (baseline word, superscript word) pairs. A superscript starts where a
    baseline word ends (gap < 0.5 pt), its bottom is > 3 pt higher and it is > 2 pt
    shorter (the audit's rule, notes/audit.md #2), and it names a scale factor (ends in "_SF",
    or in "-" where the name wraps to the next line, e.g. "WMax-" + "LimPct_SF";
    without this, dot leaders and the footer give chance pairs). Unlike the audit's
    replay, the two words need not be neighbours in the word list: a raised word that
    `-layout` puts on its own line can also come earlier or later in the list."""
    out = []
    for page in bbox_html.split("<page ")[1:]:
        words = [(float(a), float(b), float(c), float(d), html.unescape(t))
                 for a, b, c, d, t in BBOX_WORD.findall(page)]
        out.append({(t, n) for (_, y0, x1, y1, t) in words for (u0, v0, _u1, v1, n) in words
                    if n.endswith(("_SF", "-")) and abs(u0 - x1) < 0.5
                    and v1 < y1 - 3 and (v1 - v0) < (y1 - y0) - 2})
    return out


def _render(base: str, sup: str) -> str:
    return f"{base}{SCALE_FACTOR}{sup}"


STRAY_REACH = 16   # columns: -layout puts a lone raised word up to ~13 columns right


def _place_stray(text: list[str], i: int, base: str, sup: str) -> bool:
    """Put a superscript that sits alone on line i after "in <base>" in the next (else the
    previous) line: the occurrence that ends nearest to the superscript's column, at most
    STRAY_REACH columns left of it (or 2 right). True if placed."""
    col = len(text[i]) - len(text[i].lstrip())
    for j in (i + 1, i - 1):
        if not 0 <= j < len(text):
            continue
        hits = [m for m in re.finditer(rf"(?<=\bin ){re.escape(base)}(?![^\s,.:;])", text[j])
                if -2 <= col - m.end() <= STRAY_REACH]
        if hits:
            m = min(hits, key=lambda h: abs(col - h.end()))
            text[j] = text[j][:m.start()] + _render(base, sup) + text[j][m.end():]
            return True
    return False


def mark_page(page: str, pairs: set[tuple[str, str]]) -> tuple[str, int]:
    """One page of layout text with every superscript rendered apart, and the number of
    places rewritten. A raised word alone on its line moves into the unit's line and its
    own line is removed (not blanked: blank lines separate table blocks)."""
    done = 0
    for base, sup in sorted(pairs, key=lambda p: -len(p[0] + p[1])):
        page, n = re.subn(rf"(?<!\S){re.escape(base + sup)}(?!\w)",
                          lambda _m, b=base, s=sup: _render(b, s), page)
        done += n
    text = page.split("\n")
    placed = set()
    for i, line in enumerate(text):
        word = line.strip()
        if any(sup == word and _place_stray(text, i, base, sup)
               for base, sup in sorted(pairs)):
            placed.add(i)
    return "\n".join(x for i, x in enumerate(text) if i not in placed), done + len(placed)


def mark_superscripts(layout: str, bbox_html: str) -> tuple[str, int]:
    """The whole layout text with superscripts rendered apart, and the count of places.
    Pages are aligned by form feeds; a page count mismatch raises."""
    pages = layout.split("\f")
    pairs = superscript_pairs(bbox_html)
    if len(pages) - (pages[-1].strip() == "") != len(pairs):
        raise ValueError(f"{len(pages)} layout pages vs {len(pairs)} bbox pages")
    out, total = [], 0
    for k, page in enumerate(pages):
        text, n = mark_page(page, pairs[k] if k < len(pairs) else set())  # trailing "" page
        out.append(text)
        total += n
    return "\f".join(out), total


# ---- Fronius xlsx -------------------------------------------------------------------

def parse_fronius_sheet(rows: list[list[str]], file: str, sheet: str) -> list[VendorRow]:
    """Rows of one Fronius model sheet: column 1 is the 1-based Start Offset, the ID row
    (Name = "ID") holds the model id(s) in its last cell."""
    header = [" ".join(c.split()) for c in rows[0]]
    columns = " | ".join(header)
    models: tuple[int, ...] = ()
    id_row = None
    out = []
    for n, cells in enumerate(rows[1:], start=2):
        cells = [" ".join(c.split()) for c in cells] + [""] * (len(header) - len(cells))
        if not cells[0].isdigit():
            continue
        if cells[5] == "ID":
            models = tuple(int(x) for x in re.findall(r"\d+", cells[-1]))
            id_row = int(cells[0])
        out.append(VendorRow(int(cells[0]), tuple(cells[1:len(header)]), models, id_row,
                             f"{FRONIUS_DOC} {file.split('_v1.0')[0]}",
                             f"sheet {sheet}, row {n}", columns,
                             f"fronius-{slug(file)}-{slug(sheet)}-{n:03d}"))
    return out


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:24]


# ---- chunks -------------------------------------------------------------------------

def model_label(row: VendorRow) -> str:
    if not row.models:
        return "Not a SunSpec model row (header or vendor-specific register)"
    ids = "/".join(str(m) for m in row.models)
    return f"SunSpec model {ids} (ID row at {row.id_row} = offset 0)"


def row_text(row: VendorRow) -> str:
    return (f"{model_label(row)}; {row.doc}, {row.where}\n{row.columns}\n"
            + " | ".join((str(row.number),) + row.cells).rstrip(" |"))


def row_chunks(rows: list[VendorRow]) -> list[Chunk]:
    return [Chunk(r.key, r.doc, r.number, r.number, row_text(r),
                  ",".join(str(m) for m in r.models)) for r in rows]


CHUNK_MODEL = re.compile(r"^SunSpec model ([\d/]+) \(ID row at (\d+) = offset 0\)",
                         re.MULTILINE)
CHUNK_ROW = re.compile(r"^(\d+) \| (.*)$", re.MULTILINE)


@dataclass(frozen=True)
class ChunkRow:
    models: tuple[int, ...]
    id_row: int
    number: int
    text: str


def chunk_rows(text: str) -> list[ChunkRow]:
    """The model rows of a vendor chunk; [] for any other text (e.g. Victron)."""
    head = CHUNK_MODEL.search(text)
    if not head:
        return []
    models = tuple(int(x) for x in head.group(1).split("/"))
    id_row = int(head.group(2))
    return [ChunkRow(models, id_row, int(m.group(1)), m.group(2))
            for m in CHUNK_ROW.finditer(text) if int(m.group(1)) >= id_row]


def offsets_in(text: str, model: int) -> set[int]:
    """SunSpec offsets of the rows of `model` in a chunk text."""
    return {vendor_to_offset(r.number, r.id_row) for r in chunk_rows(text)
            if model in r.models}


# ---- cross-check against the SunSpec truth ------------------------------------------

POINT_IN_TEXT = re.compile(r"\(([A-Za-z][A-Za-z0-9_]*)\)")


@dataclass(frozen=True)
class Check:
    doc: str
    key: str
    model: int
    number: int
    offset: int
    point: str        # the vendor's point name ("" if none could be read)
    status: str       # "match", "type", "unit", "name", "offset", "no truth"
    detail: str = ""


def vendor_fields(row: VendorRow) -> tuple[list[str], str, str]:
    """(point names, type, unit) as printed. SMA: names in parentheses, unit not split
    out (it is inside the description); Fronius: the Name, Type and Units cells."""
    if row.doc == SMA_DOC:
        return POINT_IN_TEXT.findall(row.cells[0]), row.cells[2], ""
    return [row.cells[4]], row.cells[6], row.cells[7]


def norm_unit(unit: str) -> str:
    return "".join(unit.lower().split())


def cross_check(rows: list[VendorRow], facts: list) -> list[Check]:
    """Each model row against the truth fact at the same SunSpec offset.
    status: match; type / unit (point and offset agree, the field differs); name (another
    point sits at that offset in the truth); offset (the point exists in the truth at
    another offset); no truth (model or offset not in the truth: repeating groups,
    padding, models without JSON)."""
    by_offset = {(f.device, f.address): f for f in facts if f.source == "sunspec"}
    by_name = {(f.device, f.point): f for f in facts if f.source == "sunspec"}
    out = []
    for row in rows:
        if not row.models or row.number == row.id_row:
            continue
        offset = vendor_to_offset(row.number, row.id_row)
        names, vtype, unit = vendor_fields(row)
        for model in row.models:
            fact = by_offset.get((str(model), offset))
            named = [n for n in names if (str(model), n) in by_name]
            point = named[0] if named else (names[0] if names else "")
            base = dict(doc=row.doc, key=row.key, model=model, number=row.number,
                        offset=offset, point=point)
            if fact is None:
                status, detail = ("offset", f"truth offset {by_name[(str(model), point)].address}") \
                    if (str(model), point) in by_name else ("no truth", "")
            elif fact.point not in names:
                where = by_name.get((str(model), point))
                status, detail = ("offset", f"truth {point} at {where.address}, {fact.point} here") \
                    if where else ("name", f"truth: {fact.point}")
            elif "".join(vtype.lower().split()) != fact.type.lower() and not (
                    vtype.lower().startswith("string") and fact.type == "string"):
                status, detail = "type", f"{vtype} vs truth {fact.type}"
            elif unit and norm_unit(unit) != norm_unit(fact.unit):
                status, detail = "unit", f"{unit} vs truth {fact.unit}"
            else:
                status, detail = "match", ""
            out.append(Check(**base, status=status, detail=detail))
    return out


# ---- imperative shell -----------------------------------------------------------------

def _pdftotext(pdf: Path, mode: str) -> str:
    done = subprocess.run(["pdftotext", mode, "-enc", "UTF-8", str(pdf), "-"],
                          capture_output=True, check=True)
    return done.stdout.decode("utf-8")


def pdf_text(pdf: Path, superscripts: bool = True) -> str:
    """Layout text; superscripts rendered apart (day 8) unless superscripts=False (the
    day-6/7 text, kept so those indexes still rebuild byte for byte)."""
    layout = _pdftotext(pdf, "-layout")
    if not superscripts:
        return layout
    return mark_superscripts(layout, _pdftotext(pdf, "-bbox"))[0]


def fronius_rows(zip_path: Path) -> list[VendorRow]:
    out = []
    with zipfile.ZipFile(zip_path) as outer:
        for file, sheets in FRONIUS_SHEETS:
            with zipfile.ZipFile(io.BytesIO(outer.read(FRONIUS_DIR + file))) as book:
                paths = dict(sheet_paths(book.read("xl/workbook.xml"),
                                         book.read("xl/_rels/workbook.xml.rels")))
                for sheet in sheets:
                    out += parse_fronius_sheet(xlsx_rows(book, paths[sheet]), file, sheet)
    return out


def load_rows(work_dir: Path, superscripts: bool = True) -> list[VendorRow]:
    return (parse_sma(pdf_text(work_dir / SMA_PDF, superscripts))
            + fronius_rows(work_dir / FRONIUS_ZIP))


def load_chunks(work_dir: Path, superscripts: bool = True) -> list[Chunk]:
    return row_chunks(load_rows(work_dir, superscripts))


def main_check(work_dir: Path) -> None:
    checks = cross_check(load_rows(work_dir), load_all(work_dir))
    for doc in sorted({c.doc for c in checks}):
        mine = [c for c in checks if c.doc == doc]
        tally = {s: sum(c.status == s for c in mine) for s in
                 ("match", "type", "unit", "name", "offset", "no truth")}
        print(doc[:60], tally)
        for c in mine:
            if c.status not in ("match", "no truth"):
                print(f"  {c.model} {c.number} off {c.offset} {c.point}: {c.status} {c.detail}")


def main(work_dir: Path) -> None:
    counts: dict[tuple[str, str], int] = {}
    rows = load_rows(work_dir)
    for r in rows:
        key = (r.doc[:28], "/".join(map(str, r.models)) or "-")
        counts[key] = counts.get(key, 0) + 1
    for (doc, models), n in counts.items():
        print(f"{doc:28} model {models:12} {n} rows")
    print(f"{len(rows)} rows, {len({r.key for r in rows})} unique ids")



def chunks_for(work_dir: Path, chunking: str) -> list[Chunk]:
    """The chunks of one index (index.py's names): `windows` (day 3), `rows` (day 5),
    `day6` (day-5 rows + vendor rows, glued SMA text) or `day8-sma` (SMA superscripts
    apart). Standard library and pdftotext; no embeddings."""
    if chunking in ("day6", "day8-sma"):
        return corpus_chunks(work_dir, "rows") + load_chunks(
            work_dir, superscripts=chunking == "day8-sma")
    return corpus_chunks(work_dir, chunking)

if __name__ == "__main__":
    if sys.argv[2:] == ["check"]:
        main_check(Path(sys.argv[1]))
    else:
        main(Path(sys.argv[1]))
