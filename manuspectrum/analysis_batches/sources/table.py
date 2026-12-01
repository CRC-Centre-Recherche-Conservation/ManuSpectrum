"""The laboratory's own table (.xlsx or text, one line per measurement) as partial records."""

import calendar
import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime

from manuspectrum.analysis_batches.sources.base import Claim, Partial, folio_key
from manuspectrum.constants.analysis_batches import FIELDS, TABLE_MAX_ROWS
from manuspectrum.measurement_files import matching
from manuspectrum.measurement_files.catalogue import fold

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
}
IGNORED = "ignore"
SAMPLE_TRUE = ("oui", "yes", "x", "1", "true")
SAMPLE_FALSE = ("", "non", "no", "0")
DELIMITERS = (";", "\t", ",")
_FULL_DATE = re.compile(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})$")
_MONTH = re.compile(r"(\d{1,2})[/.\-](\d{4})$")


@dataclass(frozen=True)
class Table:
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    name: str


def _text(cell):
    if cell is None:
        return ""
    if isinstance(cell, datetime):
        return cell.strftime("%d/%m/%Y")
    if isinstance(cell, date):
        return cell.strftime("%d/%m/%Y")
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return str(cell).strip()


def _check_length(count):
    if count > TABLE_MAX_ROWS:
        raise ValueError("table_too_long")


def _grid_xlsx(data):
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        for values in book.worksheets[0].iter_rows(values_only=True):
            yield tuple(_text(c) for c in values)
    finally:
        book.close()


def _grid_text(data):
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp1252", errors="replace")
    first = next((ln for ln in content.splitlines() if ln.strip()), "")
    delimiter = max(DELIMITERS, key=lambda d: (first.count(d), -DELIMITERS.index(d)))
    for values in csv.reader(io.StringIO(content), delimiter=delimiter):
        yield tuple(c.strip() for c in values)


def read_table(data, name):
    """First worksheet (values, not formulas) or delimited text as a ``Table``.

    The first non-empty line is the header; fully empty lines are skipped.
    """
    xlsx = name.lower().endswith((".xlsx", ".xlsm")) or data[:2] == b"PK"
    grid = _grid_xlsx(data) if xlsx else _grid_text(data)
    headers, rows = None, []
    for values in grid:
        if not any(values):
            continue
        if headers is None:
            headers = values
            continue
        rows.append(values)
        _check_length(len(rows))
    headers = headers or ()
    width = len(headers)
    return Table(
        headers=headers,
        rows=tuple((r + ("",) * width)[:width] for r in rows),
        name=name,
    )


def map_columns(headers, known):
    """``{header: field, ``IGNORED`` or ``None``}``; a remembered header wins over a built-in one.

    ``IGNORED`` is a header the person chose to leave out: it maps to no
    field and is not unknown. ``None`` is a header nobody has placed.
    """
    mapping = {}
    for header in headers:
        key = fold(header.strip())
        field = known.get(key) or BUILT_IN_COLUMNS.get(key)
        mapping[header] = field if field in FIELDS or field == IGNORED else None
    return mapping


def _letter(index):
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _iso(year, month, day):
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _date_value(text):
    """ISO date, month range, or ``None``.

    Day-first for ``/``, ``.`` and ``-`` with a four-digit year last (a table
    typed in France); year-first is ISO.
    """
    text = text.strip()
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
        return _iso(int(a), int(b), int(c))
    if len(c) == 4:
        return _iso(int(c), int(b), int(a))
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


def partials(table, mapping, shelfmark, codes):
    """``(partials, unknown headers)``: one ``Partial`` per data row.

    The code cell gives family, number and a folio; a mapped ``folio`` cell
    that names a page wins over the folio read in the code. A row with no code
    and no other value is skipped. An ignored header is neither a field nor
    unknown.
    """
    _check_length(len(table.rows))
    mapped = [mapping.get(h) for h in table.headers]
    fields = [f if f in FIELDS else None for f in mapped]
    unknown = [h for h, f in zip(table.headers, mapped) if f is None and h.strip()]
    found = []
    for number, row in enumerate(table.rows, start=2):
        cells = [(i, f, c) for i, (f, c) in enumerate(zip(fields, row)) if f]
        if not any(c for _, _, c in cells):
            continue
        claims = [
            _claim(f, c, f"{table.name}!{_letter(i)}{number}")
            for i, f, c in cells
            if c or f == "sample"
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
        found.append(
            Partial(
                code=code,
                family=family,
                number=num,
                folio=column or folio,
                claims=tuple(claims),
            )
        )
    return found, unknown
