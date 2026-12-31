"""The workbook a campaign offers to fill in, read back by the ordinary table source.

Sheet 1 is the data sheet (the table reader takes the first worksheet and
no other): one line per measurement file of the run, headers on line 1 in the
run's language. Sheet 2 is an example of filled lines, never read; sheet 3 is
the notice, sheet 4 holds the lists the cells are validated against. Each
column explains itself three times from one table (``COLUMN_HELP``): an input
message on its cells, a comment on its header and a line of the notice.
Headers and values are words ``sources/table.py`` already reads (``HEADERS``,
the labels of the technique list, ``SAMPLE_WORDS``), so the workbook carries
no marker and is read back by no rule of its own.

Every cell is text: a value opening with ``=``, ``+``, ``-`` or ``@`` is never a
formula, and control characters are stripped.
"""

import io

from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext, gettext_noop
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from manuspectrum.analysis_batches import geometry, targets
from manuspectrum.analysis_batches import names as batch_names
from manuspectrum.analysis_batches.rows import FIXED_STATES
from manuspectrum.analysis_batches.sources.base import folio_key, stem_of
from manuspectrum.measurement_files.decisions import MACRO_MICRO
from manuspectrum.models import AnalysisRow, MeasurementItem
from manuspectrum.utils.dates import valid_day
from manuspectrum.utils.values import present

HEADERS = {
    "en": [
        ("code", "Code"),
        ("file", "File"),
        ("technique", "Technique"),
        ("folio", "Folio"),
        ("date", "Date"),
        ("word", "Zone"),
        ("sample", "Sample"),
        ("point", "Point"),
        ("note", "Note"),
    ],
    "fr": [
        ("code", "Code"),
        ("file", "Fichier"),
        ("technique", "Technique"),
        ("folio", "Folio"),
        ("date", "Date"),
        ("word", "Zone"),
        ("sample", "Prélèvement"),
        ("point", "Point"),
        ("note", "Note"),
    ],
}
"""``{language: [(field, header)]}``: the built-in words of the table reader, in the order of the columns."""
SAMPLE_WORDS = {"en": ("yes", "no"), "fr": ("oui", "non")}
DEFAULT_LANGUAGE = "en"
SHOWN_DEGREES = ("read", "typed")
"""Degrees of a cell the workbook pre-fills; a deduced or assumed value is left for the person to state."""
TEXT = "@"
LISTS_COLUMNS = {"technique": "A", "sample": "B", "folio": "C"}
COLUMN_HELP = {
    "code": gettext_noop(
        "The analysis code; the family, the number and the page are read from it"
    ),
    "file": gettext_noop(
        "The name of the measurement file as uploaded, with its folder only when two files share a name"
    ),
    "technique": gettext_noop("A technique of the Lists sheet"),
    "folio": gettext_noop(
        "The page, as the manifest of the document names it when it has one (Lists sheet)"
    ),
    "date": gettext_noop("The day of the measurement, written {date_form}"),
    "word": gettext_noop(
        "A word locating the measurement: a colour, a motif, a place on the page"
    ),
    "sample": gettext_noop("Whether a sample was taken: {yes} or {no}"),
    "point": gettext_noop("The identifier of the measurement point"),
    "note": gettext_noop("Free text"),
}
"""``{field: msgid}``: what a column expects, shown as input message, header comment and notice line; the example comes from ``example_lines``."""
DATE_FORMS = {"en": "year-month-day", "fr": "jour/mois/année"}
EXAMPLE_DATES = {"en": "2026-03-14", "fr": "14/03/2026"}
EXAMPLES = {
    "en": {
        "word": ("blue", "red initial", "gold", "green"),
        "note": ("", "", "Measured through the varnish.", ""),
    },
    "fr": {
        "word": ("bleu", "initiale rouge", "or", "vert"),
        "note": ("", "", "Mesuré à travers le vernis.", ""),
    },
}
"""Fictitious words of the example lines, per language; the other cells are synthetic or come from the lists."""
PROMPT_TITLE_MAX = 32
PROMPT_MAX = 255
WIDTHS = {"code": 14, "file": 34, "folio": 12, "date": 12, "word": 24, "note": 40}


def folio_choices(document_id, canvases=None):
    """The canvas labels of the Document's stored manifest that name a page, one per page (the first label of a page key), in the manifest's order; none without a registered manifest. *canvases* spares reading them again."""
    if canvases is None:
        _, canvases = geometry.document_canvases(document_id)
    seen, choices = set(), []
    for canvas in canvases:
        label = str(canvas.get("label") or "").strip()
        key = folio_key(label)
        if key and key not in seen:
            seen.add(key)
            choices.append(label)
    return choices


def _technique_word(family, run, items, language):
    """The cell text of a technique: the label, in *language*, of the item the cell holds or of the item chosen for its family (``options["techniques"]``); empty when only a family is known."""
    if not isinstance(family, str) or family == MACRO_MICRO:
        return ""
    chosen = targets.technique_item(family, run.options, items)
    return items[chosen][language] if chosen else ""


def _shown(row, field):
    """The value of *field* of *row* when it was read or typed, else ``None``."""
    cell = row.cells.get(field) or {}
    if cell.get("degree") in SHOWN_DEGREES and present(cell.get("value")):
        return cell["value"]
    return None


def _file_names(items):
    """``{item id: cell text}``: the file name, with its folder when another file of the run bears the same name in another folder."""
    folders = {}
    for item in items:
        folders.setdefault(stem_of(item.source_name), set()).add(item.relative_dir)
    return {
        item.id: (
            f"{item.relative_dir.strip('/')}/{item.source_name}"
            if len(folders[stem_of(item.source_name)]) > 1
            and item.relative_dir.strip("/")
            else item.source_name
        )
        for item in items
    }


def lines(run, choices=None):
    """One ``{field: text}`` per row of *run* holding a measurement file, in the order of the rows.

    Imaging rows and rows in a fixed state (``rows.FIXED_STATES``) are left out;
    *choices* is ``folio_choices`` when the caller holds it. A cell is written only when its value was read
    or typed; the instrument, the position and a range of dates are never
    written, a zone only when the row has exactly one. The file is the first
    one of the row by name. An empty cell is the empty string.
    """
    found = [
        r
        for r in AnalysisRow.objects.filter(run=run).order_by("position", "id")
        if r.kind != "imaging" and r.state not in FIXED_STATES
    ]
    items = list(
        MeasurementItem.objects.filter(
            run=run, row__in=found, nature="measure"
        ).order_by("source_name", "id")
    )
    first = {}
    for item in items:
        first.setdefault(item.row_id, item)
    names = _file_names(list(first.values()))
    if choices is None:
        choices = folio_choices(run.document_id)
    pages = {folio_key(label): label for label in reversed(choices)}
    language = run.language if run.language in SAMPLE_WORDS else DEFAULT_LANGUAGE
    yes, no = SAMPLE_WORDS[language]
    items = targets.items_of("technique")
    out = []
    for row in found:
        item = first.get(row.id)
        if item is None:
            continue
        line = dict.fromkeys((f for f, _ in HEADERS[language]), "")
        line["file"] = names[item.id]
        for field in ("code", "point", "note"):
            value = _shown(row, field)
            if isinstance(value, str):
                line[field] = value
        value = _shown(row, "technique")
        line["technique"] = _technique_word(value, run, items, language)
        value = _shown(row, "folio")
        if isinstance(value, str):
            line["folio"] = pages.get(value) or batch_names.folio_text(value)
        value = _shown(row, "date")
        if valid_day(value):
            line["date"] = value
        value = _shown(row, "word")
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list) and len(value) == 1 and isinstance(value[0], str):
            line["word"] = value[0]
        value = row.cells.get("sample") or {}
        if value.get("degree") in SHOWN_DEGREES and isinstance(
            value.get("value"), bool
        ):
            line["sample"] = yes if value["value"] else no
        out.append(line)
    return out


def example_lines(language, techniques, folios):
    """Four fictitious ``{field: text}`` lines: points with a technique and a page, one with a sample, one with a note, one with a file in a subfolder.

    Techniques are the first labels of the technique list and folios the first
    choices of the document, else ``12r`` and ``12v``; an empty technique list
    leaves the cell empty. Dates are written as the language writes them.
    """
    words = EXAMPLES[language]
    yes, no = SAMPLE_WORDS[language]
    pages = list(folios[:2]) or ["12r", "12v"]
    pages += pages[-1:] * (2 - len(pages))
    tech = list(techniques[:2])
    tech += tech[-1:] * (2 - len(tech)) if tech else ["", ""]
    names = ("XRF_12r_P1.csv", "XRF_12r_P2.csv", "XRF_12v_P1.csv", "raw/XRF_12v_P2.csv")
    samples = ("", yes, no, "")
    return [
        {
            "code": f"X{n + 1}",
            "file": names[n],
            "technique": tech[n // 2],
            "folio": pages[n // 2],
            "date": EXAMPLE_DATES[language],
            "word": words["word"][n],
            "sample": samples[n],
            "point": f"P{n % 2 + 1}",
            "note": words["note"][n],
        }
        for n in range(4)
    ]


def column_help(language, examples):
    """``{field: (explanation, example sentence)}`` in the current translation.

    The example of a column is the first filled cell of *examples* in it.
    """
    yes, no = SAMPLE_WORDS[language]
    out = {}
    for field, msgid in COLUMN_HELP.items():
        explanation = gettext(msgid).format(
            date_form=DATE_FORMS[language], yes=yes, no=no
        )
        value = next((e[field] for e in examples if e[field]), "")
        out[field] = (explanation, gettext("Example: {value}").format(value=value))
    return out


def _clean(value):
    return ILLEGAL_CHARACTERS_RE.sub("", str(value))


def _put(sheet, row, column, value, bold=False):
    """Write *value* as text at (*row*, *column*): a string that opens like a formula stays a string."""
    cell = sheet.cell(row=row, column=column)
    cell.value = _clean(value)
    cell.data_type = "s"
    cell.number_format = TEXT
    if bold:
        cell.font = Font(bold=True)
    return cell


def _comment(text):
    """A header comment sized to show *text* whole."""
    comment = Comment(text, "ManuSpectrum")
    comment.width = 320
    comment.height = 60 + 18 * (len(text) // 42 + 1)
    return comment


def build(run):
    """The workbook of *run* as ``.xlsx`` bytes, texts in the run's language.

    Sheet 1 the lines of ``lines`` under the headers of ``HEADERS``, frozen on
    line 1 and text-formatted; every column carries an input message and a
    header comment from ``COLUMN_HELP``. Sheet 2 the example lines
    (``example_lines``) under the same headers, then a sentence saying it is
    never read; sheet 3 the notice; sheet 4 the lists (technique labels, sample
    words, folio choices). The technique and sample cells are validated against
    their list, the folio cell too with a warning (a folio outside the list is
    accepted); no folio list without a manifest. A column without list only
    carries its input message.
    """
    language = run.language if run.language in HEADERS else DEFAULT_LANGUAGE
    headers = HEADERS[language]
    _, canvases = geometry.document_canvases(run.document_id)
    folios = folio_choices(run.document_id, canvases)
    techniques = [
        labels[language]
        for labels in targets.ordered_techniques(
            targets.items_of("technique"), language
        ).values()
    ]
    examples = example_lines(language, techniques, folios)
    with translation.override(language):
        titles = (
            gettext("Measurements"),
            gettext("Example"),
            gettext("Notice"),
            gettext("Lists"),
        )
        example_note = gettext(
            "This sheet is an example: it is never read. Fill in the « Measurements » sheet."
        )
        help_texts = column_help(language, examples)
        notice = [
            gettext("Enter the information the files do not provide."),
            gettext(
                "One line per measurement file. Keep the headers on the first line."
            ),
            gettext(
                "Leave a cell empty to keep the value read from the file or its name."
            ),
            gettext("Technique: choose a technique from the reference list."),
            gettext(
                "A value that differs from the one read in a file name is reported as « Conflicting values between sources »."
            ),
            gettext(
                "Upload this workbook again with the other files; it is read like any other table."
            ),
        ]
        notice += [
            f"{header}: {help_texts[field][0]}. {help_texts[field][1]}"
            for field, header in headers
        ]
    book = Workbook()
    data = book.active
    data.title = titles[0]
    sample = book.create_sheet(titles[1])
    sheet = book.create_sheet(titles[2])
    lists = book.create_sheet(titles[3])
    for target in (data, sample):
        for column, (field, header) in enumerate(headers, start=1):
            _put(target, 1, column, header, bold=True)
            target.column_dimensions[get_column_letter(column)].width = WIDTHS.get(
                field, 16
            )
            target.column_dimensions[get_column_letter(column)].number_format = TEXT
        target.freeze_panes = "A2"
    for column, (field, header) in enumerate(headers, start=1):
        explanation, example = help_texts[field]
        data.cell(row=1, column=column).comment = _comment(f"{explanation}. {example}")
    for number, line in enumerate(lines(run, folios), start=2):
        for column, (field, _) in enumerate(headers, start=1):
            _put(data, number, column, line[field])
    for number, line in enumerate(examples, start=2):
        for column, (field, _) in enumerate(headers, start=1):
            _put(sample, number, column, line[field])
    _put(sample, len(examples) + 3, 1, example_note).font = Font(
        italic=True, color="808080"
    )

    choices = {
        "technique": techniques,
        "sample": list(SAMPLE_WORDS[language]),
        "folio": folios,
    }
    for field, values in choices.items():
        column = ord(LISTS_COLUMNS[field]) - ord("A") + 1
        header = next(h for f, h in headers if f == field)
        _put(lists, 1, column, header, bold=True)
        lists.column_dimensions[LISTS_COLUMNS[field]].width = 24
        for number, value in enumerate(values, start=2):
            _put(lists, number, column, value)
    last = settings.MEASUREMENT_MAX_RUN_FILES + 1
    for column, (field, header) in enumerate(headers, start=1):
        values = choices.get(field)
        explanation, example = help_texts[field]
        options = {
            "allow_blank": True,
            "showInputMessage": True,
            "promptTitle": header,
            "prompt": f"{explanation}. {example}",
        }
        if values:
            letter = LISTS_COLUMNS[field]
            validation = DataValidation(
                type="list",
                formula1=f"'{lists.title}'!${letter}$2:${letter}${len(values) + 1}",
                errorStyle="warning" if field in ("folio", "technique") else "stop",
                showErrorMessage=True,
                **options,
            )
        else:
            validation = DataValidation(**options)
        validation.add(
            f"{get_column_letter(column)}2:{get_column_letter(column)}{last}"
        )
        data.add_data_validation(validation)

    sheet.column_dimensions["A"].width = 100
    for number, text in enumerate(notice, start=1):
        cell = _put(sheet, number, 1, text, bold=number == 1)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
