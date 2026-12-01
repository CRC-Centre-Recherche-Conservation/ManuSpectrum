"""The nature of a deposited file, from its name, folder and first bytes."""

from manuspectrum.constants.analysis_batches import (
    DOCUMENT_SUFFIXES,
    IMAGE_SUFFIXES,
)
from manuspectrum.measurement_files import intake
from manuspectrum.measurement_files.converters import registry

ANNOTATE_ON_MARKERS = ("All_points_x_y", "Coordinates")
TEXT_SUFFIXES = (".csv", ".txt", ".tsv")
DELIMITERS = (";", "\t", ",")
MIN_TABLE_COLUMNS = 3


def nature_of(name: str, relative_dir: str, head: bytes) -> str:
    """Tell what a deposited file is: one of ``NATURES``.

    Rules, first match wins: a file that is no measurement by name or folder is
    ``ignored``; a document or image suffix, then ``.xlsx``, decide by suffix
    (case-insensitive); a text file whose first line holds every Annotate-On
    marker is ``annotations``; a text file whose head a measurement reader
    recognises (``converters.registry.detect``, so numeric columns after a
    textual header block) is a ``measure``; a text file whose first line has at least three
    cells, none a number, and whose second line has a cell that is neither empty
    nor a number is a ``table``. Anything else is a ``measure``: the converters
    and the measurement pipeline decide down to unsupported or unreadable.
    """
    if intake._not_measure(name, relative_dir):
        return "ignored"
    suffix = _suffix(name)
    if suffix in DOCUMENT_SUFFIXES:
        return "document"
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix == ".xlsx":
        return "table"
    if suffix in TEXT_SUFFIXES:
        lines = head.decode("utf-8-sig", errors="replace").splitlines()
        if lines and all(marker in lines[0] for marker in ANNOTATE_ON_MARKERS):
            return "annotations"
        if registry.detect(head):
            return "measure"
        if _is_lab_table(lines):
            return "table"
    return "measure"


def _suffix(name):
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


def _is_number(cell):
    try:
        float(cell.strip().replace(",", "."))
    except ValueError:
        return False
    return True


def _cells(line):
    delimiter = max(DELIMITERS, key=line.count)
    return line.split(delimiter)


def _is_lab_table(lines):
    if len(lines) < 2:
        return False
    header = _cells(lines[0])
    if len(header) < MIN_TABLE_COLUMNS or any(_is_number(c) for c in header):
        return False
    return any(c.strip() and not _is_number(c) for c in _cells(lines[1]))
