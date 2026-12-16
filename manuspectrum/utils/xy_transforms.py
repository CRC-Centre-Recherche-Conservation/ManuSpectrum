"""Python twin of ``media/js/utils/xy-transforms.js`` ``referenceNormalize``;
the preset rule lives in ``constants/xy_presets.py``.

The corrective step a renderer configuration declares is applied twice in this
project: in the browser by the XY reader, over the parsed file, and here, over
the stream the spectrum preview decimates. The file itself never travels to the
popup — two hundred points do — so the arithmetic is reimplemented rather than
shared, and it must not drift:

- ``tests/fixtures/xy/fors_reference.{csv,expected.json}`` is read by a test on
  each side, so the two implementations are compared against the same numbers;
- ``SUPPORTED_ROLES`` and ``SUPPORTED_MULTI_Y`` are asserted against every
  preset, so a preset declaring a correction this module does not implement
  fails the suite instead of being drawn raw under an axis naming a quantity it
  never computed.
"""

import math

from django.utils.translation import gettext, gettext_noop

# What this twin implements. A preset outside these is a preset whose curve the
# preview cannot reproduce.
SUPPORTED_ROLES = frozenset({"x", "yLeft", "reference", "dark"})
SUPPORTED_MULTI_Y = frozenset({"separate", "reference-normalize"})

# A denominator below this is noise; the reader drops the point rather than
# plot the ratio (EPSILON in xy-transforms.js).
EPSILON = 1e-12

_ROLE_KEYS = {"x": "x", "yLeft": "y", "reference": "reference", "dark": "dark"}

# What was applied to a curve, as a closed vocabulary (``processing``) and the
# statement each key is worded with (``processing_statement``).
PROCESSING_STATEMENTS = {
    "computed": gettext_noop(
        "Data calibrated by ManuSpectrum: reflectance R = (S − D) / (W − D), "
        "the sample signal (S) corrected for the dark signal (D, 0 when the "
        "file gives none) and referenced to the white standard (W)."
    ),
    "supplied": gettext_noop(
        "Values as deposited in the file, not processed by ManuSpectrum."
    ),
    "mismatch": gettext_noop(
        "Values as deposited in the file. The configuration expects a white "
        "standard column this file does not hold."
    ),
}


def resolve_columns(config, width=None):
    """The column index of each role the preview reads, or ``None``.

    ``display.columnAssignments`` of the renderer configuration names them; the
    first assignment of a role wins, so a file with several measurement columns
    is drawn on its first one. A configuration that assigns nothing — and a file
    that carries none — reads column 0 against column 1, the shape of a
    canonical export. Given the *width* of the file (its column count), a
    reference or dark column at or past it is ``None``: the file does not hold it.
    """
    columns = _assigned_columns(config)
    if width is None:
        return columns
    return {
        key: (
            None
            if key in ("reference", "dark") and index is not None and index >= width
            else index
        )
        for key, index in columns.items()
    }


def _assigned_columns(config):
    columns = {"x": 0, "y": 1, "reference": None, "dark": None}
    display = (config or {}).get("display") or {}
    assignments = display.get("columnAssignments")
    if not isinstance(assignments, list):
        return columns
    taken = set()
    for assignment in assignments:
        if not isinstance(assignment, dict):
            continue
        key = _ROLE_KEYS.get(assignment.get("role"))
        if key is None or key in taken:
            continue
        try:
            index = int(assignment.get("columnIndex"))
        except (TypeError, ValueError):
            continue
        if index < 0:
            continue
        columns[key] = index
        taken.add(key)
    return columns


def multi_y_handling(config):
    """``reference-normalize``, or ``separate`` for anything else."""
    handling = (config or {}).get("multiYHandling")
    return handling if handling == "reference-normalize" else "separate"


def processing(config, width):
    """What the reader does to the curve of a file *width* columns wide: ``computed``, ``supplied`` or ``mismatch``.

    ``computed``: the configuration normalises against a reference column and
    the file holds it. ``mismatch``: it does, and the file does not.
    ``supplied``: anything else, the values stand as the file gives them.
    Without a *width* (no data row) the configuration alone answers.
    """
    named = _assigned_columns(config)["reference"]
    if multi_y_handling(config) != "reference-normalize" or named is None:
        return "supplied"
    if width is not None and named >= width:
        return "mismatch"
    return "computed"


def processing_statement(key):
    """The statement of a ``processing`` key, in the active language."""
    return gettext(PROCESSING_STATEMENTS[key])


def reference_normalize(row_values, columns):
    """``(y - dark) / (reference - dark)`` for one row, or NaN.

    Dark is zero when the configuration names no dark column. NaN stands for
    every row the reader leaves out of the chart: one too short for its
    columns, and one whose denominator is not finite or is too small to divide
    by.
    """
    try:
        measurement = row_values[columns["y"]]
        dark = 0.0 if columns["dark"] is None else row_values[columns["dark"]]
        denominator = row_values[columns["reference"]] - dark
    except (IndexError, TypeError):
        return math.nan
    if not math.isfinite(denominator) or abs(denominator) < EPSILON:
        return math.nan
    return (measurement - dark) / denominator


def is_data_row(row, x_index):
    """Whether the row reaches the x column with a finite x."""
    return len(row) > x_index and math.isfinite(row[x_index])


def apply_config(rows, config):
    """Yield the ``(x, y)`` the XY reader plots, row by row.

    The file's column count is the length of its first data row, the first row
    holding a finite x; rows before it (headers read as NaN) are skipped. A
    reference column the file does not hold means no normalisation: y is the
    measurement column as it stands. A dark column the file does not hold is
    zero. Under ``reference-normalize`` with a reference column, y is the
    normalised ratio. Once the count is fixed, a row too short for a column it
    needs, or holding a value that is not finite, is left out — as it is left
    out of the chart.
    """
    columns = resolve_columns(config)
    x_index, y_index = columns["x"], columns["y"]
    normalize = False
    counted = False
    for row in rows:
        if not counted:
            if not is_data_row(row, x_index):
                continue
            counted = True
            columns = resolve_columns(config, len(row))
            normalize = (
                multi_y_handling(config) == "reference-normalize"
                and columns["reference"] is not None
            )
        try:
            x = row[x_index]
            y = reference_normalize(row, columns) if normalize else row[y_index]
        except IndexError:
            continue
        if math.isfinite(x) and math.isfinite(y):
            yield (x, y)
