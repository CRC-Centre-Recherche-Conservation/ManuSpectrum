"""``GET /api/explorer/series.csv``: the Selection's spectra in long format (spec §11.2).

One row per point, ``curve,analysis,file,x,y``, after lines opening with ``#``
that name the Selection, its drafts, each analysis's
permalink and, per curve, its licence, attribution, renderer configuration,
axes and raw file. The curve is the one the XY reader draws: the file's renderer
configuration decides its columns and normalisation; it is never decimated.
"""

import csv
import datetime
import os
import re

from django.conf import settings
from django.http import HttpResponseBadRequest, StreamingHttpResponse
from django.utils import translation
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _
from django.views import View

from manuspectrum.iiif.sources import absolute_url
from manuspectrum.iiif.xy_reading import axes
from manuspectrum.utils.spectrum_preview import file_shape, is_readable, read_series
from manuspectrum.utils.xy_transforms import processing, processing_statement
from manuspectrum.views.explorer.api import _not_found
from manuspectrum.views.explorer.scopes import (
    ScopeError,
    export_language,
    kept_files,
    resolve_scope,
    scope_files,
)
from manuspectrum.views.explorer.service import (
    Values,
    analysis_files,
    permalink,
    renderer_configs,
)

HEADER = ("curve", "analysis", "file", "x", "y")
ROWS_PER_CHUNK = 2000
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_FORMULA_CELL = re.compile(r"(^|[,;])([ ]*[=+\-@\t\r])")


class _Line:
    """A file-like object whose ``write`` returns what ``csv.writer`` wrote."""

    def write(self, value):
        return value


def _clean(text):
    """Curator text on one line: control characters and line breaks become spaces, outer spaces dropped."""
    return _CONTROL.sub(" ", str(text or "")).strip(" ")


def neutralise(text):
    """Curator text made safe for a spreadsheet, on one line.

    Control characters become spaces, double quotes single quotes, and a
    part that a spreadsheet splitting on ``,`` or ``;`` would read as
    opening a formula (``=``, ``+``, ``-``, ``@``, tab or carriage return,
    after optional spaces), the start of the text included, gets a leading
    ``'`` (OWASP CSV injection). The Compare workshop's CSV applies the same
    rule (``neutraliseText`` in ``views/Compare/workshop.ts``); both are
    pinned by ``tests/fixtures/csv/formula-cells.json``.
    """
    return _FORMULA_CELL.sub(r"\1'\2", _clean(text).replace('"', "'"))


def _comment(text):
    """One comment line opening with ``#``, safe to open in a spreadsheet (``neutralise``).

    ``pandas.read_csv(comment="#")`` and R's ``read.csv(comment.char="#")``
    skip the line.
    """
    return f"# {neutralise(text)}\r\n"


def _file_url(entry, entries):
    """Absolute URL of the raw file paired with *entry*, else of *entry* itself."""
    paired = next((e for e in entries if e.get("id") == entry.get("pairedWith")), None)
    return absolute_url((paired or entry).get("downloadUrl")) or ""


def _curve_line(number, name, entry, entries, config, config_id, width):
    licence = entry.get("license") or {}
    parts = [f"c{number}: {name} — {entry.get('name') or ''}"]
    if licence:
        text = licence["label"]["value"]
        if licence.get("url"):
            text += f" ({licence['url']})"
        parts.append(_("licence %(licence)s") % {"licence": text})
    if licence.get("attribution"):
        parts.append(_("attribution %(text)s") % {"text": licence["attribution"]})
    parts.append(
        _("configuration %(name)s")
        % {"name": (config or {}).get("presetKey") or config_id or "-"}
    )
    x_label, y_label = axes(config)
    if x_label:
        parts.append(_("x axis %(label)s") % {"label": x_label})
    applied = processing(config, width)
    if y_label and applied != "mismatch":
        parts.append(_("y axis %(label)s") % {"label": y_label})
    parts.append(
        _("processing %(statement)s") % {"statement": processing_statement(applied)}
    )
    parts.append(_("raw file %(url)s") % {"url": _file_url(entry, entries)})
    return "; ".join(parts)


def _plan(scope):
    """``(comment lines, curves)`` of *scope*; each curve is ``(label, analysis id, file id, path, config)``.

    A readable XY entry ``scope_files`` refuses is left out without a line.
    One under a no-derivatives licence, one in a format ``read_series`` does
    not read (``is_readable``), over ``SPECTRUM_PREVIEW_MAX_BYTES`` or holding
    fewer than two points (``file_shape``) gets a comment line naming its file
    and is never read whole. Each curve's line names its axes when its
    configuration states them and what the configuration did to its values
    (``processing``); the y title is left out when the file lacks the
    reference column its configuration expects (``mismatch``).
    """
    values = Values(list(scope.analyses), ["files", "micro", "imaging"], scope.reader)
    configs = renderer_configs(values, scope.analyses)
    comments = [
        _("%(site)s: spectra of a Selection") % {"site": settings.APP_TITLE},
        _("Generated on %(date)s") % {"date": datetime.date.today().isoformat()},
    ]
    if scope.drafts:
        comments.append(_("Contains drafts"))
    curves, per_analysis, per_curve = [], [], []
    entries_of = {
        analysis_id: kept_files(
            scope,
            analysis_id,
            analysis_files(
                analysis_id,
                scope.reader,
                scope.language,
                values=values,
                configs=configs,
                read=scope.read_manifest,
            ),
        )
        for analysis_id in scope.analyses
    }
    readable_of = {
        analysis_id: [
            e
            for e in entries
            if e.get("dataKind") == "xy" and e.get("role") == "readable"
        ]
        for analysis_id, entries in entries_of.items()
    }
    paths = scope_files(
        scope,
        [(a, e.get("id")) for a, readable in readable_of.items() for e in readable],
    )
    for analysis_id in scope.analyses:
        name = scope.bundle.by_id[analysis_id]["name"]["value"]
        entries, readable = entries_of[analysis_id], readable_of[analysis_id]
        listed = False
        for entry in readable:
            path = paths.get((analysis_id, entry.get("id")))
            if path is None:
                continue
            listed = True
            licence = entry.get("license") or {}
            if licence.get("noDerivatives"):
                per_curve.append(
                    _(
                        "excluded: %(file)s — licence %(licence)s forbids derivatives; raw file: %(url)s"
                    )
                    % {
                        "file": entry.get("name") or "",
                        "licence": licence.get("url") or licence["label"]["value"],
                        "url": _file_url(entry, entries),
                    }
                )
                continue
            try:
                too_large = os.path.getsize(path) > settings.SPECTRUM_PREVIEW_MAX_BYTES
            except OSError:
                continue
            config_id = (entry.get("viewer") or {}).get("rendererConfigId")
            stored = configs.get(config_id)
            config = stored.config if stored else {}
            shape = None
            if not too_large and is_readable(path, entry.get("name")):
                try:
                    shape = file_shape(path, config)
                except OSError:
                    shape = None
            if shape is None or not shape[1]:
                per_curve.append(
                    _("not in the CSV: %(file)s; file: %(url)s")
                    % {
                        "file": entry.get("name") or "",
                        "url": absolute_url(entry.get("downloadUrl")) or "",
                    }
                )
                continue
            number = len(curves) + 1
            per_curve.append(
                _curve_line(number, name, entry, entries, config, config_id, shape[0])
            )
            curves.append((f"c{number}", analysis_id, entry["id"], path, config))
        if listed:
            per_analysis.append(f"{name}: {permalink(analysis_id)}")
    return comments + per_analysis + per_curve, curves


def _rows(curves):
    writer = csv.writer(_Line(), lineterminator="\r\n")
    yield writer.writerow(HEADER)
    for label, analysis_id, file_id, path, config in curves:
        try:
            series = read_series(path, config)
        except OSError:
            series = None
        if not series:
            continue
        chunk = []
        for x, y in zip(series["x"], series["y"]):
            chunk.append(
                writer.writerow((label, analysis_id, file_id, repr(x), repr(y)))
            )
            if len(chunk) == ROWS_PER_CHUNK:
                yield "".join(chunk)
                chunk = []
        if chunk:
            yield "".join(chunk)


def series_lines(scope):
    """The body of ``series.csv`` for an ``ids`` *scope*, as an iterator of text chunks.

    The comment lines are built at once, in ``scope.language``, with every
    database read; the iterator then reads one file at a time, whole
    (``read_series``), and writes its points with ``repr(float)``.
    """
    with translation.override(scope.language):
        comments, curves = _plan(scope)
    head = "".join(_comment(line) for line in comments)

    def body():
        yield head
        yield from _rows(curves)

    return body()


class ExplorerSeriesView(View):
    """``GET /api/explorer/series.csv?ids=…[&lang=]``: the Selection's spectra, a private download.

    Only an ``ids`` scope; any other scope, malformed parameters or an
    unknown language answer a bodyless 400, a Selection with nothing visible
    the bodyless 404. The body streams uncompressed.
    """

    def get(self, request):
        if "ids" not in request.GET:
            return HttpResponseBadRequest()
        try:
            language = export_language(request.GET)
            scope = resolve_scope(request.GET, language)
        except ScopeError:
            return HttpResponseBadRequest()
        if scope is None:
            return _not_found()
        response = StreamingHttpResponse(
            series_lines(scope), content_type="text/csv; charset=utf-8"
        )
        response["Content-Disposition"] = content_disposition_header(
            True, f"manuspectrum-series-{scope.digest}.csv"
        )
        response["Cache-Control"] = "private, no-store"
        return response
