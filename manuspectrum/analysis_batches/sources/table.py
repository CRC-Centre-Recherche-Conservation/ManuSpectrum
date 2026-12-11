"""The laboratory's own table (.xlsx or text, one line per measurement) as partial records."""

import calendar
import csv
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime

from manuspectrum.analysis_batches.sources.base import (
    Claim,
    Partial,
    folder_of,
    folio_key,
    iso_day,
    stem_of,
)
from manuspectrum.constants.analysis_batches import (
    DECISION_KEY_MAX,
    DELIMITERS,
    FIELDS,
    TABLE_MAX_COLUMNS,
    TABLE_MAX_ROWS,
    TABLE_PART_MAX_BYTES,
    TABLE_SCAN_ROWS,
)
from manuspectrum.measurement_files import matching
from manuspectrum.measurement_files.converters import decode_text
from manuspectrum.measurement_files.catalogue import fold

IDENTIFYING = ("code", "file", "folio", "point")
"""The fields one of which a table must have a column for, to list measurements."""

BUILT_IN_COLUMNS = {
    **dict.fromkeys(
        ("code", "nom", "name", "analyse", "identifiant", "id", "numero"), "code"
    ),
    **dict.fromkeys(("technique", "methode", "method"), "technique"),
    **dict.fromkeys(("folio", "page", "vue", "view"), "folio"),
    "date": "date",
    **dict.fromkeys(
        ("zone", "couleur", "colour", "color", "motif", "localisation", "location"),
        "word",
    ),
    **dict.fromkeys(("prelevement", "sample", "echantillon"), "sample"),
    **dict.fromkeys(("point", "spot"), "point"),
    **dict.fromkeys(("note", "notes", "remarque", "comment", "commentaire"), "note"),
    **dict.fromkeys(("instrument", "appareil"), "instrument"),
    **dict.fromkeys(
        (
            "fichier",
            "file",
            "filename",
            "file name",
            "nom du fichier",
            "nom de fichier",
            "spectrum file",
            "full file name",
        ),
        "file",
    ),
}
IGNORED = "ignore"
SAMPLE_TRUE = ("oui", "yes", "x", "1", "true")
SAMPLE_FALSE = ("", "non", "no", "0")
HEADER_SEARCH_LINES = 50
SUMMARY_LINES = 8
SUMMARY_CELL_MAX = 80
DELIMITER_PROBE_LINES = 20
_FULL_DATE = re.compile(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})$")
_MONTH = re.compile(r"(\d{1,2})[/.\-](\d{4})$")
_COMPACT_DATE = re.compile(r"(\d{4})(\d{2})(\d{2})$")
_NUMBER = re.compile(r"[+-]?\d+(?:[.,]\d+)?")
COMPACT_DATE_FIRST_YEAR = 1990


@dataclass(frozen=True)
class Table:
    """Header, data rows and where they sit in the sheet.

    ``lines[i]`` is the 1-based sheet line of ``rows[i]`` (empty lines count);
    ``header_line`` is the sheet line of ``headers``. ``preview`` is the first
    ``SUMMARY_LINES`` non-empty lines of the sheet, ``(sheet line, cells)``,
    whatever the header. ``truncated`` is true when a sheet declared more lines
    than ``TABLE_SCAN_ROWS`` and only those were read.
    """

    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    name: str
    lines: tuple[int, ...] = ()
    header_line: int = 1
    truncated: bool = False
    preview: tuple = ()


_QUOTED_FORMAT = re.compile(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.')


def _month_format(number_format):
    """Whether a spreadsheet number format shows a month and a year but no day (``mm/yyyy``, ``mmm-yy``)."""
    shown = _QUOTED_FORMAT.sub("", number_format or "").lower()
    return "d" not in shown and "m" in shown and "y" in shown


def _text(cell, number_format=None):
    """The text of a cell value; a date formatted without a day is ``MM/YYYY``, any other date ``DD/MM/YYYY``."""
    if cell is None:
        return ""
    if isinstance(cell, (datetime, date)):
        return cell.strftime("%m/%Y" if _month_format(number_format) else "%d/%m/%Y")
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return str(cell).strip()


def _check_length(count):
    if count > TABLE_MAX_ROWS:
        raise ValueError("table_too_long")


def _check_parts(data):
    """``ValueError("unreadable_table")`` unless *data* is a ZIP, ``"table_too_long"`` when a part would inflate past ``TABLE_PART_MAX_BYTES``."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            largest = max((i.file_size for i in archive.infolist()), default=0)
    except zipfile.BadZipFile as error:
        raise ValueError("unreadable_table") from error
    if largest > TABLE_PART_MAX_BYTES:
        raise ValueError("table_too_long")


def _grid_xlsx(data, flags):
    """``(line, cells)`` of the first worksheet, at most ``TABLE_SCAN_ROWS`` lines.

    Never pads to the dimension the sheet declares. ``flags["truncated"]`` is
    set when the sheet declares more lines than were scanned.
    """
    from openpyxl import load_workbook

    _check_parts(data)
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheet = book.worksheets[0]
        scanned = 0
        for scanned, cells in enumerate(
            sheet.iter_rows(max_row=TABLE_SCAN_ROWS, max_col=TABLE_MAX_COLUMNS + 1),
            start=1,
        ):
            yield scanned, tuple(
                _text(c.value, getattr(c, "number_format", None)) for c in cells
            )
        declared = sheet.max_row
        flags["truncated"] = scanned >= TABLE_SCAN_ROWS and (
            declared is None or declared > scanned
        )
    finally:
        book.close()


def _delimiter(content):
    probe = [ln for ln in content.splitlines()[:200] if ln.strip()]
    probe = probe[:DELIMITER_PROBE_LINES]
    return max(
        DELIMITERS,
        key=lambda d: (sum(ln.count(d) for ln in probe), -DELIMITERS.index(d)),
    )


def _grid_text(data):
    """``(line, cells)`` of a delimited text; only non-empty lines count against ``TABLE_SCAN_ROWS``."""
    content = decode_text(data, errors="replace")
    reader = csv.reader(io.StringIO(content), delimiter=_delimiter(content))
    kept = 0
    for line, values in enumerate(reader, start=1):
        cells = tuple(c.strip() for c in values[: TABLE_MAX_COLUMNS + 1])
        if not any(cells):
            continue
        kept += 1
        if kept > TABLE_SCAN_ROWS:
            raise ValueError("table_too_long")
        yield line, cells


def _trimmed(values):
    cells = list(values)
    while cells and not cells[-1]:
        cells.pop()
    return tuple(cells)


def _recognised(headers, known):
    mapped = map_columns(headers, known).values()
    return sum(1 for f in mapped if f in FIELDS)


def _is_value(cell):
    """Whether *cell* reads as a date or a number, which a header never holds."""
    text = cell.strip()
    return bool(text) and (_NUMBER.fullmatch(text) or _date_value(text) is not None)


def _is_header(cells, known):
    """A cell placed as a field, two filled cells, and no cell that is a date or a number."""
    filled = sum(1 for c in cells if c.strip())
    return (
        filled >= 2
        and _recognised(cells, known) >= 1
        and not any(_is_value(c) for c in cells)
    )


def read_table(data, name, known=None, header_line=None):
    """First worksheet (values, not formulas) or delimited text as a ``Table``.

    The header is the first line, among the first ``HEADER_SEARCH_LINES``
    non-empty ones, with at least one cell ``map_columns`` places as a field
    (built-in or in *known*; an ignored header is not one), at least two
    non-empty cells and none that reads as a date or a number; without such a
    line, the first non-empty line. A *header_line* (the sheet line the person
    named) replaces that detection when the sheet has a non-empty line there.
    Lines above the header are ignored and fully empty lines skipped, but every row keeps
    its sheet line. A line of those searched wider than
    ``TABLE_MAX_COLUMNS`` is ``table_too_wide`` as soon as it is read; more
    than ``TABLE_MAX_ROWS`` data rows, a text with more than ``TABLE_SCAN_ROWS``
    non-empty lines or a workbook part larger than ``TABLE_PART_MAX_BYTES`` is
    ``table_too_long``. A sheet declaring more lines than ``TABLE_SCAN_ROWS``
    is read up to them (``Table.truncated``).
    """
    xlsx = name.lower().endswith((".xlsx", ".xlsm")) or data[:2] == b"PK"
    flags = {"truncated": False}
    grid = _grid_xlsx(data, flags) if xlsx else _grid_text(data)
    known = known or {}
    found = []
    at = chosen = None
    for line, values in grid:
        if not any(values):
            continue
        if line == header_line:
            chosen = len(found)
        if len(found) < HEADER_SEARCH_LINES:
            trimmed = _trimmed(values)
            if len(trimmed) > TABLE_MAX_COLUMNS:
                raise ValueError("table_too_wide")
            if at is None and _is_header(trimmed, known):
                at = len(found)
        found.append((line, values))
    if not found:
        return Table(headers=(), rows=(), name=name, lines=(), header_line=1)
    at = chosen if chosen is not None else at
    header_line, header = found[at or 0]
    headers = _trimmed(header)
    rows = found[(at or 0) + 1 :]
    _check_length(len(rows))
    width = len(headers)
    return Table(
        headers=headers,
        rows=tuple((values + ("",) * width)[:width] for _, values in rows),
        name=name,
        lines=tuple(line for line, _ in rows),
        header_line=header_line,
        truncated=flags["truncated"],
        preview=tuple((n, _trimmed(v)) for n, v in found[:SUMMARY_LINES]),
    )


def read(data, name, known, header_line=None):
    """``(Table, column mapping)``: the one reading the campaign build and the table route share.

    The header is *header_line* when the person chose one, else the detected
    line; the mapping is ``map_columns`` of its headers over *known*.
    """
    found = read_table(data, name, known, header_line)
    return found, map_columns(found.headers, known or {})


def summary(found, mapping):
    """What the table screen shows of a ``read`` table.

    ``header_line``, the first ``SUMMARY_LINES`` sheet lines (cells cut at
    ``SUMMARY_CELL_MAX`` characters, at most ``TABLE_MAX_COLUMNS`` columns) with
    their sheet numbers in ``line_numbers``, one entry per column with the
    field it is placed on (``None`` when none, ``ignored`` when the person left
    it out) and its ``key``, the whole header a decision names (``None`` when
    it is longer than a decision key may be), how many columns are
    ``recognised`` out of the ``total`` of named ones.
    """
    columns = []
    for header in found.headers[:TABLE_MAX_COLUMNS]:
        field = mapping.get(header)
        columns.append(
            {
                "header": header[:SUMMARY_CELL_MAX],
                "key": header if len(header) <= DECISION_KEY_MAX else None,
                "field": field if field in FIELDS else None,
                "ignored": field == IGNORED,
            }
        )
    return {
        "header_line": found.header_line,
        "line_numbers": [n for n, _ in found.preview],
        "lines": [
            [c[:SUMMARY_CELL_MAX] for c in cells[:TABLE_MAX_COLUMNS]]
            for _, cells in found.preview
        ],
        "columns": columns,
        "recognised": sum(1 for c in columns if c["field"]),
        "total": sum(1 for h in found.headers if h.strip()),
    }


def map_columns(headers, known):
    """``{header: field, ``IGNORED`` or ``None``}``; a remembered header wins over a built-in one.

    A header written on several lines is also known by its first line.

    ``IGNORED`` is a header the person chose to leave out: it maps to no
    field and is not unknown. ``None`` is a header nobody has placed.
    """
    mapping = {}
    for header in headers:
        key = fold(header.strip())
        title = fold(header.strip().splitlines()[0].strip()) if header.strip() else ""
        field = (
            known.get(key)
            or known.get(title)
            or BUILT_IN_COLUMNS.get(key)
            or BUILT_IN_COLUMNS.get(title)
        )
        mapping[header] = field if field in FIELDS or field == IGNORED else None
    return mapping


def _date_value(text):
    """ISO date, month range, or ``None``.

    Day-first for ``/``, ``.`` and ``-`` with a four-digit year last (a table
    typed in France); year-first is ISO. Eight digits are ``YYYYMMDD`` when
    they are a valid day from 1990 to next year.
    """
    text = text.strip()
    compact = _COMPACT_DATE.match(text)
    if compact:
        year = int(compact.group(1))
        if COMPACT_DATE_FIRST_YEAR <= year <= date.today().year + 1:
            return iso_day(year, int(compact.group(2)), int(compact.group(3)))
        return None
    month = _MONTH.match(text)
    if month and 1 <= int(month.group(1)) <= 12:
        m, y = int(month.group(1)), int(month.group(2))
        last = calendar.monthrange(y, m)[1]
        return {"start": f"{y:04d}-{m:02d}-01", "end": f"{y:04d}-{m:02d}-{last:02d}"}
    full = _FULL_DATE.match(text)
    if not full:
        return None
    a, b, c = full.groups()
    if len(a) == 4:
        return iso_day(int(a), int(b), int(c))
    if len(c) == 4:
        return iso_day(int(c), int(b), int(a))
    return None


def _claim(field, cell, locator):
    if field == "sample":
        key = fold(cell.strip())
        value = True if key in SAMPLE_TRUE else False if key in SAMPLE_FALSE else None
    elif field == "date":
        value = _date_value(cell)
    elif field == "folio":
        value = folio_key(cell)
    elif field == "instrument":
        value = {"name": cell, "serial": None}
    else:
        value = cell
    return Claim(field, value, cell, "table", locator)


def _says_yes(fields, rows):
    """Whether a Sample column of the table holds a true word on some line.

    Only then is an empty cell of that column a « no »; a column that never
    says yes is not a checkbox column, and its empty cells claim nothing.
    """
    columns = [i for i, f in enumerate(fields) if f == "sample"]
    return any(
        fold(row[i].strip()) in SAMPLE_TRUE
        for row in rows
        for i in columns
        if i < len(row)
    )


def partials(table, mapping, shelfmark, codes):
    """``(partials, unknown headers)``: one ``Partial`` per data row.

    The code cell gives family, number and a folio; a mapped ``folio`` cell
    that names a page wins over the folio read in the code. A ``file`` cell
    holding a letter sets the stem of the partial (``base.stem_of``): the line
    joins the file of that name, and the folders written before the name
    (``base.folder_of``) tell apart two files of one name; a bare number is no file name, and the cell
    stays a claim either way. A table gives partials only once one of its columns
    is placed on an ``IDENTIFYING`` field (a code, a file, a page or a point);
    then a row with no code keeps its other values and an empty row is
    skipped. An empty Sample cell is a claim only in a column that holds a
    true word somewhere (``_says_yes``). An ignored header is neither a field nor unknown. Locators and
    the ``line:<n>`` anchor use the sheet line of the row.
    """
    from openpyxl.utils import get_column_letter

    _check_length(len(table.rows))
    mapped = [mapping.get(h) for h in table.headers]
    fields = [f if f in FIELDS else None for f in mapped]
    unknown = [h for h, f in zip(table.headers, mapped) if f is None and h.strip()]
    found = []
    if not any(f in IDENTIFYING for f in fields):
        return found, unknown
    lines = table.lines or tuple(range(2, len(table.rows) + 2))
    checked = _says_yes(fields, table.rows)
    for number, row in zip(lines, table.rows):
        cells = [(i, f, c) for i, (f, c) in enumerate(zip(fields, row)) if f]
        if not any(c for _, _, c in cells):
            continue
        claims = [
            _claim(f, c, f"{table.name}!{get_column_letter(i + 1)}{number}")
            for i, f, c in cells
            if c or (f == "sample" and checked)
        ]
        code = next((c for _, f, c in cells if f == "code" and c), None)
        family = num = folio = None
        if code:
            reading = matching.read_name(code, "", shelfmark, codes)
            family, num, folio = reading.family, reading.number, reading.folio
            folio = folio_key(folio)
        column = next(
            (cl.value for cl in claims if cl.field == "folio" and cl.value), None
        )
        named = next(
            (c for _, f, c in cells if f == "file" and any(ch.isalpha() for ch in c)),
            None,
        )
        found.append(
            Partial(
                code=code,
                family=family,
                number=num,
                folio=column or folio,
                claims=tuple(claims),
                stem=(stem_of(named) or None) if named else None,
                folder=folder_of(named) if named else "",
                anchors=(f"line:{number}",),
            )
        )
    return found, unknown
