"""A spectrum file read as a stream into the handful of points a sparkline draws.

Which extensions are readable is ``settings.XY_TEXT_FILE_FORMATS``, the same
list the XY reader and ``functions.xy_technique_config`` call canonical: an
instrument export that is not one of them is converted upstream, not parsed
here. Everything else — the binary formats, and ``.mca``, whose channel axis
means nothing without the per-file calibration in its header — has no preview.
The extension of a file's entry name, not of its stored path, names its format
(``format_source``).

The curve is the one the XY reader opens on, not the raw first two columns: the
renderer configuration stamped on the file entry says which column holds x,
which holds the measurement, and whether the measurement is a ratio against a
reference column. That corrective step is ``utils.xy_transforms``, the twin of
the reader's own. Only it is stored — the views a reader picks afterwards
(log(1/R), Kubelka-Munk) are not — so applying it reproduces the reader's
default drawing.

The canonical export reaches 2.8 MB and 136 805 points, so the preview never
holds the file in memory: the parser yields one row at a time and the decimator
keeps the extremes of a bounded number of spans. Peak memory is the same for a
ten-line file and for the largest one. ``series_points`` streams every point,
for the exports that must not decimate; ``read_series`` holds them in memory.
"""

import itertools
import math
import os
import re
from contextlib import contextmanager

from django.conf import settings

from manuspectrum.utils.xy_transforms import apply_config, is_data_row, resolve_columns

# The separators a canonical export has been seen to use, alone or repeated:
# comma first, then semicolon, tab and space, which cost nothing to accept.
_FIELDS = re.compile(r"[,;\t ]+")


def is_supported(path):
    """Whether the extension of `path` is one of `XY_TEXT_FILE_FORMATS`."""
    extension = os.path.splitext(path)[1].lstrip(".").lower()
    return extension in {
        entry.lower().lstrip(".") for entry in settings.XY_TEXT_FILE_FORMATS
    }


def format_source(path, name=None):
    """What names the format of a stored file: its entry *name* when known, else its *path*."""
    return name or path


def is_readable(path, name=None):
    """Whether ``read_series`` reads the format (``format_source``): one of `XY_TEXT_FILE_FORMATS`."""
    return is_supported(str(format_source(path, name)))


_OPUS_EXTENSION = re.compile(r"\.\d+")


def is_opus_numbered(name):
    """Whether the last extension of *name* is a bare number (OPUS numbers its files ``.0``, ``.1``, ...)."""
    extension = os.path.splitext(str(name or ""))[1]
    return bool(_OPUS_EXTENSION.fullmatch(extension))


def is_raw_instrument(name):
    """Whether *name* is a raw instrument file, which is listed and served but never read for display.

    The last extension, lower-cased, is one of ``RAW_INSTRUMENT_EXTENSIONS`` or
    an OPUS number (``is_opus_numbered``).
    """
    extension = os.path.splitext(str(name or ""))[1].lower()
    return is_opus_numbered(name) or extension in {
        entry.lower() for entry in settings.RAW_INSTRUMENT_EXTENSIONS
    }


def parse_rows(lines):
    """Yield each data row of an XY export as a list of floats.

    Blank lines, ``#`` comments and rows of a single field are skipped; a
    field that is not a number reads as NaN, which is what drops a column
    header without having to recognise one.
    """
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = [field for field in _FIELDS.split(stripped) if field]
        if len(fields) < 2:
            continue
        yield [_number(field) for field in fields]


def _number(field):
    try:
        return float(field)
    except ValueError:
        return math.nan


def is_x_reversed(config):
    """Whether the reader draws this configuration from right to left."""
    return bool(((config or {}).get("display") or {}).get("xReversed"))


def decimate(points, n):
    """Reduce a stream of points to at most `n` of them, extremes kept.

    The series is folded into spans of equal length, each holding the point of
    lowest and the point of highest y it saw; both are emitted, in x order, so
    a peak narrower than a span still reaches the drawing. The span length is
    not known in advance — the caller hands over an iterator — so it starts at
    one point and doubles whenever the spans held outgrow the budget, adjacent
    ones merging in pairs. A last pass groups what is left into exactly ``n/2``
    spans.

    Returns ``{"x", "y", "n_source", "decimated"}``, or ``None`` for a series
    of fewer than two points, which draws nothing.
    """
    budget = max(1, n // 2)
    ceiling = 2 * budget
    spans = []  # [lowest point, highest point] per span, spans in x order
    filled = 0  # points already folded into the last span
    length = 1  # points per span
    n_source = 0
    for point in points:
        n_source += 1
        if spans and filled < length:
            span = spans[-1]
            if point[1] < span[0][1]:
                span[0] = point
            if point[1] > span[1][1]:
                span[1] = point
            filled += 1
        else:
            spans.append([point, point])
            filled = 1
        if len(spans) > ceiling:
            # An even ceiling makes this length odd, so the last span is the
            # one left unpaired and `filled` still describes it.
            spans = _merge_pairs(spans)
            length *= 2

    if n_source < 2:
        return None
    if len(spans) > budget:
        spans = _regroup(spans, budget)

    xs, ys = [], []
    for low, high in spans:
        first, last = (low, high) if low[0] <= high[0] else (high, low)
        xs.append(first[0])
        ys.append(first[1])
        if last is not first:
            xs.append(last[0])
            ys.append(last[1])
    return {
        "x": xs,
        "y": ys,
        "n_source": n_source,
        "decimated": len(xs) < n_source,
    }


def _merge_pairs(spans):
    """Halve the spans held, each merged span keeping both extremes."""
    merged = []
    for index in range(0, len(spans) - 1, 2):
        left, right = spans[index], spans[index + 1]
        merged.append(
            [
                left[0] if left[0][1] <= right[0][1] else right[0],
                left[1] if left[1][1] >= right[1][1] else right[1],
            ]
        )
    if len(spans) % 2:
        merged.append(spans[-1])
    return merged


def _regroup(spans, budget):
    """Spread `spans` over exactly `budget` groups, extremes kept."""
    total = len(spans)
    groups = []
    current = -1
    for index, span in enumerate(spans):
        group = index * budget // total
        if group != current:
            groups.append([span[0], span[1]])
            current = group
        else:
            held = groups[-1]
            if span[0][1] < held[0][1]:
                held[0] = span[0]
            if span[1][1] > held[1][1]:
                held[1] = span[1]
    return groups


def open_text(path):
    """A stored text file; decoding errors are replaced rather than raised.

    A text export with one stray byte still has a spectrum in it: the
    offending row reads as NaN and is dropped on its own.
    """
    return open(path, encoding="utf-8", errors="replace")


@contextmanager
def _points(path, config):
    """The configured points of one file, streamed from a single open.

    The caller checks the format (``is_readable``).
    """
    with open_text(path) as handle:
        yield apply_config(parse_rows(handle), config)


SHAPE_MAX_CHARS = 262144
"""Characters ``file_shape`` reads at most, whatever the line structure."""


def file_shape(path, config=None):
    """``(width, drawable)`` of a stored file read under *config*.

    ``width`` is the column count of the first data row (None without one),
    ``drawable`` whether the file holds at least two points. Only the first
    ``SHAPE_MAX_CHARS`` characters are read, and a last line the bound cut is
    dropped: a file whose first two points lie beyond them is not drawable.
    The caller checks the format.
    """
    x_index = resolve_columns(config)["x"]
    widths = []

    def rows(lines):
        for row in parse_rows(lines):
            if not widths and is_data_row(row, x_index):
                widths.append(len(row))
            yield row

    with open_text(path) as handle:
        text = handle.read(SHAPE_MAX_CHARS)
    lines = text.splitlines()
    if len(text) >= SHAPE_MAX_CHARS and lines and not text.endswith(("\n", "\r")):
        lines.pop()
    points = list(itertools.islice(apply_config(rows(iter(lines)), config), 2))
    return (widths[0] if widths else None, len(points) == 2)


def series_points(path, config=None):
    """Every ``(x, y)`` of one file as the reader draws it, streamed; nothing when it holds fewer than two.

    `config` is the stored renderer configuration of the file entry, which
    decides the columns and the normalisation. The file is read one row at a
    time, never decimated; the caller checks the format (``is_readable``).
    """
    with _points(path, config) as points:
        first = list(itertools.islice(points, 2))
        if len(first) < 2:
            return
        yield from first
        yield from points


def read_series(path, config=None):
    """Every point of one file (``series_points``) held in memory, or ``None`` when it draws nothing.

    Returns ``{"x", "y", "x_reversed"}``.
    """
    xs, ys = [], []
    for x, y in series_points(path, config):
        xs.append(x)
        ys.append(y)
    if not xs:
        return None
    return {"x": xs, "y": ys, "x_reversed": is_x_reversed(config)}


def build_preview(path, n, config=None):
    """The decimated series of one file, or ``None`` when it draws nothing.

    The points are those ``read_series`` reads, streamed into ``decimate``
    without holding the series in memory.
    """
    with _points(path, config) as points:
        series = decimate(points, n)
    if series is not None:
        series["x_reversed"] = is_x_reversed(config)
    return series
