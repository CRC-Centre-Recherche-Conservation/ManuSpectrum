"""Analyses-batch API: runs, campaign options, deposits, rows and decisions.

Back-office endpoints for Resource Editors, below the language boundary. A run
of kind ``analyses`` is visible only to its creator (a bodyless 404 otherwise,
also for a run of kind ``files``). Errors are ``{"error": code}`` as in the
measurement API (``views/measurement_files``, whose helpers are shared); a
write while the run is not ``collecting`` or ``review`` is 409 ``busy``.
Nothing here writes an Arches resource.
"""

import json
import logging
import uuid
from collections import Counter
from functools import partial

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseNotFound
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.cache import patch_cache_control
from django.utils.text import get_text_list
from django.utils.http import content_disposition_header
from django.utils.translation import gettext, gettext_noop

from arches.app.models.models import IIIFManifest, ResourceInstance, TileModel
from arches.app.models.tile import Tile
from arches.app.utils.permission_backend import (
    user_can_edit_resource,
    user_is_resource_reviewer,
)

from manuspectrum.analysis_batches import closeups, geometry, manifests
from manuspectrum.analysis_batches import merge as merge_module
from manuspectrum.analysis_batches import placement
from manuspectrum.analysis_batches import intake as batch_intake
from manuspectrum.analysis_batches import names as batch_names
from manuspectrum.analysis_batches import plan, rows, settings_store, targets
from manuspectrum.analysis_batches import previews as batch_previews
from manuspectrum.analysis_batches import publish as batch_publish
from manuspectrum.analysis_batches import undo as batch_undo
from manuspectrum.analysis_batches import workbook as batch_workbook
from manuspectrum.analysis_batches import writer as batch_writer
from manuspectrum.analysis_batches.nature import nature_of
from manuspectrum.analysis_batches.sources import table
from manuspectrum.analysis_batches.sources.table import IGNORED
from manuspectrum.constants import measurement_files as measurement_constants
from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS
from manuspectrum.constants.analysis_batches import (
    DECISION_KEY_MAX,
    DEFAULT_PRIORITY,
    ERROR_LABELS,
    FIELD_PRIORITY,
    FIELDS,
    IMAGES_WAITING,
    MANIFEST_SUFFIXES,
    MAX_BULK_ROWS,
    MAX_EXCLUDED_WORDS,
    MAX_GROUPS,
    MAX_PAIRS,
    PLAN_BLOCKERS,
    PLAN_WARNINGS,
    REFUSAL_LABELS,
    ROW_ERROR_LABELS,
    RUN_KIND,
    SETTING_KINDS,
    SOURCES,
    TABLE_HEADER_MAX_LINE,
    TABLE_MAX_BYTES,
    TO_DECIDE_LABELS,
    image_suffixes,
)
from manuspectrum.iiif import language as lang
from manuspectrum.iiif.facts import names_of
from manuspectrum.iiif.sources import canvases_of
from manuspectrum.measurement_files import (
    catalogue,
    decisions,
    intake,
    matching,
    staging,
)
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.catalogue import fold
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from manuspectrum.views import measurement_files as measurement_views
from manuspectrum.views.explorer import export
from manuspectrum.permissions.memo import resource_permission_memo
from manuspectrum.utils import manifest_registry
from manuspectrum.utils.dates import valid_day
from manuspectrum.utils.public_visibility import readable_nodegroup_ids
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.utils.uuids import as_uuid
from manuspectrum.utils.workflows import viewable_workflow_slugs
from manuspectrum.views.measurement_files import (
    RunBase,
    _json,
    _refusal_label,
    discard_run,
    json_body,
    move_empty_run,
    upload_request,
)

logger = logging.getLogger(__name__)

EDITABLE_STATES = rows.EDITABLE_STATES
FILES_PER_PAGE = measurement_views.ITEMS_PER_PAGE
FILE_ACTIONS = {
    "raw_only": "raw_only",
    "display": "apply_display",
    "aside": "set_aside",
    "restore": "restore_proposal",
    "add": "add_anyway",
    "keep": "keep",
    "attach": "attach",
    "own": "own",
}
OPTION_KEYS = (
    "date_start",
    "date_end",
    "operators",
    "place",
    "embargo",
    "include_existing",
    "instruments",
)
SHOWN_OPTIONS = OPTION_KEYS + (
    "naming_rule_confirmed",
    "excluded_words",
    "pairs",
    "techniques",
    "components",
    "other_object",
    "same_name",
    "removed_sources",
    "table_headers",
    "ungrouped_images",
    "image_choices",
    "image_targets",
    "answers",
    "write_skipped",
)
ALERT_TOKEN = {"meaning": "alert"}
REBUILDING_KEYS = ("date_start", "date_end", "include_existing")
ROW_EDIT_ERRORS = frozenset(
    {"bad_request", "bad_value", "unknown_field", "type_stored", "too_many"}
)
"""The refusals of a typed edit that are an error code of the API."""
SETTING_KEY_MAX = 200


def _formats_text():
    """The formats the macro/micro card takes, in the active language (« JPG, PNG or BMP »); reads the card's limits."""
    return get_text_list(closeups.formats(closeups.limits()), gettext("or"))


def _worded(msgid, formats=None):
    """*msgid* in the active language; ``%(formats)s`` is the formats the macro/micro card takes (*formats*, ``_formats_text``, spares reading them again)."""
    text = gettext(msgid)
    if "%(formats)s" in text:
        text = text % {"formats": formats if formats is not None else _formats_text()}
    return text


def _label(reason):
    """The sentence of *reason* in the active language: the analyses tables, then the measurement ones."""
    for table in (ERROR_LABELS, REFUSAL_LABELS):
        if reason in table:
            return _worded(table[reason])
    return _refusal_label(reason)


_error = partial(measurement_views._error, label=_label)
_rejections = partial(measurement_views._rejections, label=_label)


def clean_options(data):
    """The campaign options of *data* checked and normalised, or ``None`` when one is invalid.

    Keys outside ``OPTION_KEYS`` and values of another type are refused.
    """
    if not isinstance(data, dict) or not set(data) <= set(OPTION_KEYS):
        return None
    cleaned = {}
    for key, value in data.items():
        if key in ("date_start", "date_end"):
            day = None if value is None else valid_day(value)
            if value is not None and day is None:
                return None
            cleaned[key] = day
        elif key == "operators":
            ids = (
                [as_uuid(v) if isinstance(v, str) else None for v in value]
                if isinstance(value, list)
                else [None]
            )
            if None in ids:
                return None
            cleaned[key] = [str(i) for i in ids]
        elif key == "place":
            if value is not None and not (isinstance(value, str) and as_uuid(value)):
                return None
            cleaned[key] = str(as_uuid(value)) if value else None
        elif key == "instruments":
            if not isinstance(value, dict) or not all(
                family in decisions.FAMILIES
                and isinstance(found, str)
                and as_uuid(found)
                for family, found in value.items()
            ):
                return None
            cleaned[key] = {f: str(as_uuid(i)) for f, i in value.items()}
        else:
            if not isinstance(value, bool):
                return None
            cleaned[key] = value
    return cleaned


def _span_valid(options):
    start, end = options.get("date_start"), options.get("date_end")
    return not (start and end and end < start)


def _build_failure(run, language=None):
    """``(reason, label)`` of the last failed build, ``("", None)`` after a good one; the label is in *language* (the run's by default)."""
    reason = run.options.get("build_failed") or ""
    if not reason:
        return "", None
    with translation.override(language or run.language):
        return reason, _label(f"build_{reason}")


def _write_progress(run):
    """``(rows: {state: count}, phase)`` of the write: ``"rows"`` while a row is ready, ``"images"`` while a written row waits for its images, ``"files"`` once none does, ``None`` unless the run is ``writing``.

    The rows the plan blocks (``options["write_skipped"]``) are not counted
    ``ready`` in any state: the write does not attempt them.
    """
    counts = dict(
        AnalysisRow.objects.filter(run=run)
        .values_list("state")
        .annotate(total=Count("pk"))
        .order_by()
    )
    skipped = run.options.get("write_skipped") or ()
    if skipped and run.state in ("writing", "written", "review"):
        counts["ready"] = (
            counts.get("ready", 0)
            - AnalysisRow.objects.filter(run=run, state="ready", pk__in=skipped).count()
        )
    if run.state != "writing":
        return counts, None
    if counts.get("ready"):
        return counts, "rows"
    if AnalysisRow.objects.filter(run=run).filter(IMAGES_WAITING).exists():
        return counts, "images"
    return counts, "files"


def _publishable(run):
    """``{"drafts": n, "can_publish": bool}`` of a written run: its resources still in Draft, and whether its creator is a reviewer."""
    return {
        "drafts": len(batch_publish.drafts(run)),
        "can_publish": user_is_resource_reviewer(run.user),
    }


def _run(run, language=None):
    """The run's payload; its sentences are in *language* (the run's by default)."""
    reason, label = _build_failure(run, language)
    counts, phase = _write_progress(run)
    shown = _publishable(run) if run.state == "written" else {}
    return {
        **shown,
        "id": str(run.id),
        "state": run.state,
        "kind": run.kind,
        "document_id": str(run.document_id),
        "project_id": str(run.project_id) if run.project_id else None,
        "language": run.language,
        "options": {k: v for k, v in run.options.items() if k in SHOWN_OPTIONS},
        "build_failed": reason,
        "build_failed_label": label,
        "rows": counts,
        "phase": phase,
    }


def _cell(cell, claims):
    shown = {k: cell.get(k) for k in ("value", "degree", "source", "conflict")}
    if claims:
        shown["claims"] = cell.get("claims", [])
    return shown


def _row_error(row, language):
    """``{"code", "label"}`` of the row's error, the sentence in *language* (blank for a code this server does not know), else ``None``."""
    if not row.error:
        return None
    msgid = ROW_ERROR_LABELS.get(row.error)
    if msgid is None:
        return {"code": row.error, "label": ""}
    with translation.override(language):
        return {"code": row.error, "label": _worded(msgid)}


def _row(
    row,
    items,
    stored,
    claims=False,
    language=None,
    index=None,
    grouped=None,
    gathered=frozenset(),
):
    """The row's payload; *stored* the analyses that hold a zone (``placement.stored_zones``), *index* the pages of the Document (``geometry.page_index``).

    ``page`` is the canvas of the page the row sits on and ``page_by`` what
    says so, ``"image"`` (its position, or the zone a stored Analysis holds,
    names that page's image) or ``"folio"``, both ``null`` when it sits on
    none (``geometry.page_of``); ``frame_pages`` is, for a row holding
    positions, the canvas of the page of each position in order
    (``null`` for one that sits on none), empty without a position;
    ``positions`` counts the positions the row holds and ``position_pages`` the
    labels of the pages they sit on, once each in order; ``stored_position`` is the centre of the
    zone a stored Analysis holds, a position in the pixels of its frame,
    else ``null``. ``type`` is the analysis type (``targets.row_type``);
    ``grouping`` is ``{count, names, by, positions_gathered}`` for a row that
    gathers files the campaign grouped (*grouped*, ``options["grouped"]``: ``by``
    is ``hand`` or ``folder``; ``positions_gathered`` is true when the hand
    join brought positions from the rows it joined (*gathered*, the row ids
    of ``_gathered_rows``), which the person checks at Location), else ``null`` (``group`` is the Component group key).
    """
    centre = stored.get(str(row.analysis_id)) if isinstance(stored, dict) else None
    held = (row.cells.get("position") or {}).get("value")
    page, page_by = (
        geometry.page_of(
            centre or held,
            (row.cells.get("folio") or {}).get("value"),
            index,
        )
        if index
        else (None, None)
    )
    held_positions = placement.frames_of(held)
    frame_pages = (
        [geometry.page_of(frame, None, index)[0] for frame in held_positions]
        if index
        else []
    )
    position_pages = (
        [
            index.labels[canvas]
            for canvas in dict.fromkeys(c for c in frame_pages if index.labels.get(c))
        ]
        if index
        else []
    )
    return {
        "id": str(row.id),
        "position": row.position,
        "key": row.key,
        "kind": row.kind,
        "type": targets.row_type(row.kind, row.cells),
        "origin": row.origin,
        "state": row.state,
        "error": _row_error(row, language),
        "analysis_id": str(row.analysis_id) if row.analysis_id else None,
        "group": targets.group_of(row.cells, row.analysis_id),
        "grouping": (
            {
                "count": len(items),
                "names": [i.source_name for i in items],
                "by": (grouped or {}).get(str(row.id)),
                "positions_gathered": str(row.id) in gathered,
            }
            if (grouped or {}).get(str(row.id))
            else None
        ),
        "cells": {f: _cell(c, claims) for f, c in row.cells.items()},
        "missing": plan.missing_fields(row),
        "placement": placement.state_of(row.cells, row.analysis_id, stored),
        "page": page,
        "page_by": page_by,
        "positions": len(held_positions),
        "position_pages": position_pages,
        "frame_pages": frame_pages,
        "stored_position": centre,
        "files": [
            {
                "id": str(i.id),
                "name": i.source_name,
                "nature": i.nature,
                "outcome": i.outcome,
            }
            for i in items
        ],
    }


def _rows(run, found, claims=False, language=None):
    """The payloads of *found* rows: their files and the zones their analyses hold read once for all; the sentences are in *language* (the run's by default)."""
    items = _items_by_row(run, [r.id for r in found])
    stored = placement.stored_zones(r.analysis_id for r in found)
    gathered = _gathered_rows(run, found)
    index = _page_index(run, found, stored)
    return [
        _row(
            r,
            items.get(r.id, ()),
            stored,
            claims,
            language or run.language,
            index,
            run.options.get("grouped"),
            gathered,
        )
        for r in found
    ]


def _gathered_rows(run, found):
    """The ids (text) of the rows of *found* whose hand grouping brought positions from the rows it joined (``positions_gathered`` of its group entry)."""
    entries = [
        set(e["anchors"])
        for e in targets.anchor_sets(run.options.get("groups"), 2)
        if e.get("positions_gathered")
    ]
    return frozenset(
        str(r.id)
        for r in found
        if any(set(r.anchors or ()) & anchors for anchors in entries)
    )


def _page_index(run, found, stored=None):
    """``geometry.page_index`` of the Document's pages when a row of *found* holds a position, a folio or a stored zone (*stored*) to lay on them, else ``None``: one manifest read per listing."""
    if not run.document_id or not (
        any(stored.values() if isinstance(stored, dict) else ())
        or any(
            (r.cells.get("position") or {}).get("value")
            or (r.cells.get("folio") or {}).get("value")
            for r in found
        )
    ):
        return None
    _, canvases = geometry.document_canvases(run.document_id)
    return geometry.page_index(geometry.pages_of(canvases))


def _items_by_row(run, row_ids=None):
    found = {}
    query = MeasurementItem.objects.filter(run=run, row__isnull=False)
    if row_ids is not None:
        query = query.filter(row_id__in=row_ids)
    for item in query.order_by("source_name", "id"):
        found.setdefault(item.row_id, []).append(item)
    return found


def _pair_name(name):
    """The row key *name* of an ``ambiguous_pair`` notice as a person reads it: a file row by its folder and stem, a line by its technique, number and page."""
    if name.startswith(merge_module.FILE_PREFIX):
        return name[len(merge_module.FILE_PREFIX) :].split("|")[0]
    family, _, rest = name.partition(":")
    number, _, folio = rest.partition("@")
    if family in decisions.FAMILIES and number and folio:
        label = gettext(decisions.FAMILY_LABELS.get(family, family))
        found = f"{label} {number}" if number != "?" else label
        return found if folio == "?" else f"{found}, {batch_names.folio_text(folio)}"
    return name


def _detail(item):
    """The ``detail`` of a to-decide *item* as shown: the row keys of an ``ambiguous_pair`` worded."""
    detail = item.detail
    if item.kind != "ambiguous_pair" or "names" not in detail:
        return detail
    return {**detail, "names": [_pair_name(n) for n in detail["names"]]}


def _shown(item, language):
    """The ``detail`` of *item* as shown (``_detail``) with the technique candidates in the order of *language* (``targets.ordered_techniques``)."""
    detail = _detail(item)
    if item.kind != "technique" or not detail.get("candidates"):
        return detail
    by_id = {c["id"]: c for c in detail["candidates"]}
    order = targets.ordered_techniques(
        {i: c["labels"] for i, c in by_id.items()}, language
    )
    return {**detail, "candidates": [by_id[i] for i in order]}


def _to_decide(run, language=None):
    """The items the last build left to decide, each with ``label``, the sentence of its kind in *language* (the run's by default), and ``answered`` (``{value, from}``) when the person already answered it.

    ``answered`` is left out of an item nobody answered. The technique
    candidates are listed in the order of *language*.
    """
    language = language or run.language
    answered = _answered(run)
    with translation.override(language):
        return [
            {
                "kind": d.kind,
                "key": d.key,
                "rows": list(d.rows),
                "detail": _shown(d, language),
                "label": gettext(TO_DECIDE_LABELS[d.kind]),
                **(
                    {"answered": answered[(d.kind, d.key)]}
                    if (d.kind, d.key) in answered
                    else {}
                ),
            }
            for d in rows.to_decide(run)
        ]


class BatchBase(RunBase):
    kind = RUN_KIND

    @staticmethod
    def busy(run):
        return _error("busy", 409, run.language)

    @staticmethod
    def storage_unavailable(run):
        logger.exception("analyses batch %s: deposited files unreadable", run.id)
        return _error("storage_unavailable", 503, run.language)


class BatchCreateView(BatchBase):
    """201 for a new run, 200 when the same user repeats a ``workflow_id``.

    The document must be readable by the user (404 ``document_unavailable``);
    a ``workflow_id`` of another user or of a ``files`` run is a bodyless 404.
    A repeated ``workflow_id`` answers the stored run; one naming another
    document or project moves a ``collecting`` run that holds no item and is
    a 409 ``run_document_mismatch`` otherwise.
    """

    def post(self, request):
        data = json_body(request)
        if data is None:
            return _error("bad_request", 400)
        workflow_id = as_uuid(data.get("workflow_id"))
        document_id = as_uuid(data.get("document_id"))
        project_raw = data.get("project_id")
        project_id = as_uuid(project_raw) if project_raw else None
        language = data.get("language")
        options = clean_options(data.get("options", {}))
        if options is not None and "instruments" in options:
            options["instruments"] = targets.usable_instruments(
                request.user, options["instruments"]
            )
        if (
            workflow_id is None
            or document_id is None
            or (project_raw and project_id is None)
            or language not in {code for code, _ in settings.LANGUAGES}
            or options is None
            or not _span_valid(options)
        ):
            return _error("bad_request", 400)
        existing = MeasurementRun.objects.filter(pk=workflow_id).first()
        if existing is not None:
            if existing.user_id != request.user.pk or existing.kind != RUN_KIND:
                return HttpResponseNotFound()
            return self._existing(request, existing, document_id, project_id)
        try:
            catalogue.document_name(document_id, request.user)
        except PermissionDenied:
            return _error("document_unavailable", 404, language)
        run, created = MeasurementRun.objects.get_or_create(
            pk=workflow_id,
            defaults={
                "user": request.user,
                "document_id": document_id,
                "project_id": project_id,
                "language": language,
                "kind": RUN_KIND,
                "options": options,
            },
        )
        if run.user_id != request.user.pk or run.kind != RUN_KIND:
            return HttpResponseNotFound()
        return _json({"run": _run(run)}, 201 if created else 200)

    def _existing(self, request, run, document_id, project_id):
        """The run a repeated ``workflow_id`` names (``move_empty_run``).

        The new document must be readable by the user (404
        ``document_unavailable``).
        """

        def check(run):
            try:
                catalogue.document_name(document_id, request.user)
            except PermissionDenied:
                return _error("document_unavailable", 404, run.language)

        moved, refusal = move_empty_run(run, document_id, project_id, _error, check)
        return refusal or _json({"run": _run(moved)})


class BatchView(BatchBase):
    """State, options, counts per nature, rows ``{total, ready}`` and the number of decisions pending.

    ``progress`` is the measurement run answer's ``counts`` (files per state
    and ``total``) while the run is ``preparing``, ``null`` otherwise.

    ``?with=limits`` adds ``limits``: the measurement bounds
    (``measurement_views.limits()``) plus ``image_bytes`` (a lone image) and
    ``table_bytes``. Other ``with`` values are ignored.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        intake.resume_if_stalled(run)
        run.refresh_from_db()
        states = list(
            AnalysisRow.objects.filter(run=run).values_list("state", flat=True)
        )
        payload = {
            "run": _run(run, _shown_language(request, run)),
            "counts": batch_intake.counts(run),
            "rows": {"total": len(states), "ready": states.count("ready")},
            "to_decide": len(run.options.get("to_decide", ())),
            "progress": (
                measurement_views._counts(run) if run.state == "preparing" else None
            ),
        }
        if "limits" in request.GET.get("with", "").split(","):
            payload["limits"] = {
                **measurement_views.limits(),
                "image_bytes": settings.ANALYSIS_IMAGE_MAX_BYTES,
                "table_bytes": TABLE_MAX_BYTES,
            }
        return _json(payload)


class BatchOptionsView(BatchBase):
    """``PATCH``: the campaign options, merged into the run's.

    Allowed keys ``OPTION_KEYS``. A change of ``date_start``, ``date_end`` or
    ``include_existing`` on a run in ``review`` rebuilds its rows.
    """

    def patch(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        cleaned = clean_options(json_body(request))
        if cleaned is None:
            return _error("bad_request", 400, run.language)
        if "instruments" in cleaned:
            cleaned["instruments"] = targets.usable_instruments(
                request.user, cleaned["instruments"]
            )
        try:
            with transaction.atomic():
                try:
                    locked = rows.editable_run(run.pk)
                except ValueError:
                    return self.busy(run)
                if not _span_valid({**locked.options, **cleaned}):
                    return _error("bad_request", 400, run.language)
                changed = any(locked.options.get(k) != cleaned[k] for k in cleaned)
                rebuild = locked.state == "review" and any(
                    locked.options.get(k) != cleaned[k]
                    for k in cleaned
                    if k in REBUILDING_KEYS
                )
                if changed:
                    rows.set_options(run, **cleaned)
                if rebuild:
                    rows.build_rows(run)
        except OSError:
            return self.storage_unavailable(run)
        return _json({"run": _run(run, _shown_language(request, run))})


class BatchFilesView(BatchBase):
    """``POST``: deposit files (multipart ``files``, ``paths``) or one ZIP into a ``collecting`` or ``review`` run.

    Same bounds as the measurement upload: ``Content-Length`` against
    ``MEASUREMENT_MAX_REQUEST_BYTES`` (``MEASUREMENT_MAX_ZIP_BYTES`` for a
    ``?zip=1`` request) before the body is read, one ZIP part alone. A
    ``?alone=1`` request carries one image part and may reach
    ``ANALYSIS_IMAGE_MAX_BYTES``; once the part is read, anything else is held
    to the request cap again. A file added in ``review`` is taken by the next
    ``prepare``.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        files, paths, refusal = upload_request(
            request,
            run,
            _error,
            lambda run: None if intake.accepts_files(run) else self.busy(run),
            alone_bytes=settings.ANALYSIS_IMAGE_MAX_BYTES,
            alone_admits=lambda name, folder: nature_of(name, folder, b"") == "image",
        )
        if refusal is not None:
            return refusal
        limit = intake.max_file_bytes()
        results, singles = [], []
        for number, upload in enumerate(files):
            if upload.name.lower().endswith(".zip"):
                if len(files) > 1:
                    results.append(intake.Rejection(upload.name, "zip_alone"))
                    continue
                try:
                    items, refused = batch_intake.expand(run, upload)
                except intake.ZipRefused as refusal:
                    return _error(f"zip_{refusal.reason}", 400, run.language)
                results.extend([*items, *refused])
                continue
            singles.append(
                (upload.name, paths[number] if paths else "", upload, upload.size)
            )
        results.extend(batch_intake.accept_many(run, singles, limit=limit))
        accepted = [r for r in results if not isinstance(r, intake.Rejection)]
        rejected = [r for r in results if isinstance(r, intake.Rejection)]
        if not accepted and any(r.reason == "run_not_collecting" for r in rejected):
            return self.busy(run)
        return _json(
            {
                "accepted": [
                    {"id": str(i.id), "name": i.source_name, "nature": i.nature}
                    for i in accepted
                ],
                "rejected": _rejections(rejected, run.language),
                "counts": batch_intake.counts(run),
            }
        )

    def get(self, request, run_id):
        """The files of the run in the review-row shape of ``_file``, ordered and paged like the measurement review.

        The files are the run's items by folder, name and id, then the
        documents set aside at deposit (``options["set_aside"]``: named, never
        staged, so without an id). ``converted`` is true for a file read from
        a raw instrument format into a CSV, false for a CSV the lab deposited;
        ``cause`` is what holds the file back (``{"code", "label"}``, the label
        in the run's language) or ``null``. Allowed in any state.

        ``?row=<id>``: the files of that row, in one page, without the
        documents (a bodyless 404 for a row that is not this run's).
        ``?unplaced=1``: the measurements of no row (not the tables or the exports), without the documents.
        ``?aside=1``: the files set aside (``decision`` ``aside``, the images that belong to a row and the tables and
        exports not removed excepted: the campaign reads them), the
        measurements whose name carries an alert word and that were not put
        back (``options["kept_files"]``), then the documents.
        """
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        try:
            page = max(int(request.GET.get("page", 1)), 1)
        except ValueError:
            return _error("bad_request", 400, run.language)
        found = run.items.order_by("relative_dir", "source_name", "id")
        row = request.GET.get("row")
        if row is not None:
            return self._row_files(run, row)
        if request.GET.get("unplaced") == "1":
            found = found.filter(row__isnull=True, nature="measure")
        documents = list(run.options.get("set_aside", []))
        if request.GET.get("aside") == "1":
            kept_back = {str(i) for i in run.options.get("kept_files") or ()}
            removed = {str(i) for i in run.options.get("removed_sources") or ()}
            found = found.filter(
                Q(decision="aside")
                & ~_GROUPED_IMAGE
                & ~(Q(nature__in=rows.SOURCE_NATURES) & ~Q(pk__in=removed))
                | Q(nature="measure", tokens__contains=[ALERT_TOKEN])
                & ~Q(pk__in=kept_back)
            )
        elif request.GET.get("unplaced") == "1":
            documents = []
        kept = found.count()
        total = kept + len(documents)
        start = (page - 1) * FILES_PER_PAGE
        shown = []
        if start < kept:
            shown = _files(run, found[start : start + FILES_PER_PAGE])
        room = FILES_PER_PAGE - len(shown)
        first = max(start - kept, 0)
        shown += [_document(name) for name in documents[first : first + room]]
        return _json(
            {
                "files": shown,
                "total": total,
                "page": page,
                "pages": max(-(-total // FILES_PER_PAGE), 1),
            }
        )

    @staticmethod
    def _row_files(run, row):
        """The files of the row *row*, in one unpaged page; a bodyless 404 for a row that is not this run's."""
        row_id = as_uuid(row)
        if (
            row_id is None
            or not AnalysisRow.objects.filter(run=run, pk=row_id).exists()
        ):
            return HttpResponseNotFound()
        found = run.items.filter(row_id=row_id).order_by(
            "relative_dir", "source_name", "id"
        )
        shown = _files(run, found)
        return _json({"files": shown, "total": len(shown), "page": 1, "pages": 1})


def _document(name):
    return {
        "id": None,
        "closeup": None,
        "name": name,
        "folder": "",
        "nature": "document",
        "outcome": "not_measure",
        "reason": "document_set_aside",
        "reason_label": "",
        "row": None,
        "state": "refused",
        "decision": "aside",
        "cause": None,
        "display": {"config_id": None, "name": None, "source": "none", "auto": False},
        "technique": None,
        "content_family": None,
        "added": False,
        "alert": False,
        "kept": False,
        "removed": False,
        "error": "",
        "error_label": "",
        "converted": False,
    }


def _cause(code, formats=None):
    """``{"code", "label"}`` of the cause that holds a file back (the label in the active language, ``_worded``), or ``None``."""
    if not code:
        return None
    table = {**ERROR_LABELS, **measurement_constants.CAUSES}
    return {
        "code": code,
        "label": _worded(table[code], formats) if code in table else "",
    }


def _error_label(item, formats=None):
    """The sentence of an item's ``error`` in the active language, or empty: the analyses tables first, then the measurement ones."""
    if item.error in ERROR_LABELS:
        return _worded(ERROR_LABELS[item.error], formats)
    return measurement_views.error_label(item)


def _technique(item, techniques, listed):
    """``{"family", "preset"}`` of the technique cell of the row holding *item*, or ``None`` without one.

    ``preset`` is the preset of the technique item chosen for that family
    (``options["techniques"]``), ``None`` while none is chosen: it is what the
    display menu matches against a configuration.
    """
    family = ((item.row.cells if item.row_id else None) or {}).get("technique") or {}
    family = family.get("value")
    if not family:
        return None
    chosen = family if family in listed else techniques.get(family)
    return {"family": family, "preset": TECHNIQUE_PRESETS.get(chosen)}


def _closeup(item, isolated, targets):
    """``{"mode": "attach" | "own", "target"}`` of an isolated image (one of the run's ``ungrouped_images``), else ``None``.

    ``attach``: the image is a macro/micro view of the measurement its name
    codes (it belongs to a row of kind ``point``); ``own``: it is the macro/micro
    imaging analysis of a row of its own. ``target`` is the code of the
    measurement its name codes, ``None`` when it codes none.
    """
    key = str(item.id)
    if key not in isolated:
        return None
    attached = item.row_id is not None and item.row.kind == "point"
    return {"mode": "attach" if attached else "own", "target": targets.get(key)}


_GROUPED_IMAGE = Q(nature="image", row__isnull=False)
"""An image that belongs to a row (an acquisition, a macro/micro view): the measurement pipeline marks every image ``aside``, the campaign uses it."""


def _file(
    item,
    names,
    techniques,
    added,
    kept,
    closeup=None,
    removed=(),
    listed=(),
    formats=None,
):
    """One file in the review-row shape the measurement front reads (``display``, ``technique``, ``outcome``…).

    *names* is ``measurement_views.display_names``, *techniques* the run's
    ``options["techniques"]``, *added* and *kept* the ids of
    ``options["added_files"]`` and ``options["kept_files"]``; the labels follow the
    active language. ``alert`` is true for a
    measurement whose name carries an alert word (the build leaves it out
    unless ``kept``). *closeup* is ``_closeup``'s answer. An image that belongs
    to a row is ``ready``, never set aside, whatever the measurement pipeline
    stored.
    *formats* is ``_formats_text``, read once by the caller for a list.
    """
    belongs = item.nature == "image" and item.row_id is not None
    return {
        "id": str(item.id),
        "closeup": closeup,
        "name": item.source_name,
        "folder": item.relative_dir,
        "nature": item.nature,
        "outcome": item.outcome,
        "reason": item.reason,
        "reason_label": measurement_views.reason_label(item),
        "row": str(item.row_id) if item.row_id else None,
        "state": item.state,
        "decision": "ready" if belongs else item.decision,
        "cause": None if belongs else _cause(item.cause, formats),
        "display": measurement_views.review_display(item, names),
        "technique": _technique(item, techniques, listed),
        "content_family": matching.family_of(item.content_preset),
        "added": str(item.id) in added,
        "alert": item.nature == "measure"
        and any(t.get("meaning") == ALERT_TOKEN["meaning"] for t in item.tokens),
        "kept": str(item.id) in kept,
        "removed": str(item.id) in removed,
        "error": item.error,
        "error_label": _error_label(item, formats),
        "converted": item.outcome == "csv"
        and not item.source_name.lower().endswith(".csv"),
    }


def _files(run, items):
    """The files of *items* (a query of this run's items) in the shape of ``_file``, worded in the request's language."""
    found = list(items.select_related("row"))
    techniques = run.options.get("techniques") or {}
    added = {str(i) for i in run.options.get("added_files") or ()}
    kept = {str(i) for i in run.options.get("kept_files") or ()}
    removed = {str(i) for i in run.options.get("removed_sources") or ()}
    isolated = set(run.options.get("ungrouped_images") or ())
    image_targets = run.options.get("image_targets") or {}
    listed = targets.items_of("technique")
    names = measurement_views.display_names(found)
    formats = _formats_text()
    return [
        _file(
            i,
            names,
            techniques,
            added,
            kept,
            _closeup(i, isolated, image_targets),
            removed,
            listed,
            formats,
        )
        for i in found
    ]


class BatchFilePreviewView(BatchBase):
    """``GET``: the preview of one deposited file, the measurement answer (``measurement_views.preview_payload``).

    ``{csv, description, display, facts, warnings}``. A bodyless 404 for an
    unknown file or one of another run. Allowed in any state.
    """

    def get(self, request, run_id, item_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        payload = measurement_views.preview_payload(run, item_id)
        if payload is None:
            return HttpResponseNotFound()
        return _json(payload)


class BatchImageView(BatchBase):
    """``GET ?w=256|1024``: the JPEG preview of one deposited image, ``private, no-store``.

    Built once when the run is prepared (``analysis_batches.previews``) from
    the staged file, which is never served. A bodyless 404 for another size,
    an unknown file, a file of another run or user or that is not an image,
    and an image that has no preview (``image_unreadable``). Allowed in any
    state.
    """

    def get(self, request, run_id, item_id):
        run = self.own_run(request, run_id)
        size = request.GET.get("w", "")
        if run is None or size not in map(str, batch_previews.SIZES):
            return HttpResponseNotFound()
        item = run.items.filter(pk=item_id, nature="image").first()
        if item is None:
            return HttpResponseNotFound()
        try:
            with staging.open_stream(
                run.id, batch_previews.name_of(item.id, int(size))
            ) as handle:
                body = handle.read()
        except OSError:
            return HttpResponseNotFound()
        response = HttpResponse(body, content_type="image/jpeg")
        patch_cache_control(response, private=True, no_store=True)
        return response


class BatchFileDecisionsView(BatchBase):
    """``POST {items, action, config?}``: one decision on deposited files of a run in ``review``.

    ``raw_only``, ``display`` (with ``config``), ``aside``, ``restore`` and
    ``add`` are the review's ``raw_only``, ``apply_display``, ``set_aside``,
    ``restore_proposal`` and ``add_anyway`` (a file the Analysis already holds
    is written only once the person has said ``add``) (``measurement_files.decisions.apply_action``, which
    holds their rules). A file of another run is a bodyless 404. The answer is
    ``{"changed", "skipped"}``.

    ``keep`` puts back a file the name reader set aside for an alert word: its
    id goes to ``options["kept_files"]`` and the rows are rebuilt in the same
    request; ``aside`` and ``restore`` forget it. The rows are also rebuilt
    after a ``restore`` that changed a file (it reads the name again and may
    change the Analysis proposed) and after an ``aside`` that changed one: a
    file set aside is no longer read, so the measurement it alone makes goes
    and a row with another file stays; the other actions change nothing the
    rows read. A file that is no
    measurement is skipped as ``not_measure``, one not ``prepared`` as
    ``not_prepared``; nothing kept is 422 ``nothing_changed``.

    The answer « add » is also kept on the run, in ``options["added_files"]``
    (a list of item ids, all items of this run): ``add`` records the items
    left ``ready`` with the cause ``already_provided``, ``aside`` and
    ``restore`` forget the items they name. The writer's hand-over reads that
    list, so the answer outlives a row that fails and is retried
    (``writer._hand_files``).

    A table or an Annotate-On export is removed with ``aside`` and brought back
    with ``restore``, in ``collecting`` or ``review`` (its item is the only one
    named: a request that mixes sources and measurements is 400). A source set
    aside is no longer read: the rows it alone made go, the others lose its
    claims, the header line chosen for it is forgotten. It is recorded in
    ``options["removed_sources"]``, flagged ``removed`` in ``GET files`` and
    no longer listed by ``GET tables``. Another state is 409 ``busy``, a source
    already in the asked state 422 ``nothing_changed``.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        if data is None:
            return _error("bad_request", 400, run.language)
        action = data.get("action")
        action = FILE_ACTIONS.get(action) if isinstance(action, str) else None
        if action is None:
            return _error("bad_action", 400, run.language)
        if action in ("set_aside", "restore_proposal"):
            sources, others = self._split_sources(run, data.get("items"))
            if sources and others:
                return _error("bad_request", 400, run.language)
            if sources:
                return self._source_decision(run, sources, action)
        if run.state != "review":
            return self.busy(run)
        try:
            with transaction.atomic():
                try:
                    rows.editable_run(run.pk)
                except ValueError:
                    return self.busy(run)
                run.refresh_from_db(fields=["options"])
                response, rebuild = self._decide(run, data, action)
                if rebuild:
                    rows.build_rows(run)
        except OSError:
            return self.storage_unavailable(run)
        return response

    @staticmethod
    def _split_sources(run, item_ids):
        """``(sources, others)``: the named items of this run that are tables or exports, and the other ids named (unknown ones included)."""
        if not isinstance(item_ids, list):
            return [], []
        wanted = {as_uuid(i) for i in item_ids}
        if None in wanted:
            return [], []
        sources = list(
            MeasurementItem.objects.filter(
                run=run, pk__in=wanted, nature__in=rows.SOURCE_NATURES
            )
        )
        return sources, wanted - {i.pk for i in sources}

    def _source_decision(self, run, sources, action):
        """Remove the tables and exports *sources* (``set_aside``) or put them back (``restore_proposal``): ``options["removed_sources"]``, then the rows are rebuilt."""
        remove = action == "set_aside"
        named = {str(i.pk) for i in sources}
        changed = []
        try:
            with transaction.atomic():
                try:
                    locked = rows.editable_run(run.pk)
                except ValueError:
                    return self.busy(run)
                run.refresh_from_db(fields=["options"])
                held = {str(i) for i in run.options.get("removed_sources") or ()}
                changed = sorted(named - held if remove else named & held)
                if not changed:
                    return _error("nothing_changed", 422, run.language)
                shared = set(
                    run.items.filter(nature="table")
                    .exclude(pk__in=changed)
                    .values_list("source_name", flat=True)
                )
                names = {
                    i.source_name
                    for i in sources
                    if str(i.pk) in changed and i.source_name not in shared
                }
                rows.set_options(
                    run,
                    lambda o: {
                        "removed_sources": sorted(
                            held | set(changed) if remove else held - set(changed)
                        ),
                        "table_headers": _headers_after(o, changed, names, remove),
                    },
                )
                if locked.state == "review":
                    rows.build_rows(run)
        except OSError:
            return self.storage_unavailable(run)
        return _json({"changed": len(changed), "skipped": []})

    def _decide(self, run, data, action):
        """``(response, rebuild)``: the answer, and whether it changed what the rows are made of."""
        if action == "keep":
            response = self._keep(run, data.get("items"))
            return response, response.status_code == 200
        if action in CLOSEUP_ACTIONS:
            response, changed = self._closeup(run, data.get("items"), action)
            return response, changed
        params = {"config_id": data.get("config")} if action == "apply_display" else {}
        asides = _asides(run, data.get("items"))
        try:
            result = decisions.apply_action(run.pk, action, data.get("items"), params)
        except decisions.ActionError as refused:
            if refused.reason == "unknown_item":
                return HttpResponseNotFound(), False
            return _error(refused.reason, refused.status, run.language), False
        _remember_added(run, action, data["items"])
        rebuild = bool(result["changed"]) and (
            action in ("restore_proposal", "set_aside")
            or asides != _asides(run, data.get("items"))
        )
        return (
            _json(
                {
                    "changed": result["changed"],
                    "skipped": _skipped_files(run, result["skipped"]),
                }
            ),
            rebuild,
        )

    def _closeup(self, run, item_ids, action):
        """``(response, changed)``: ``attach`` makes isolated images macro/micro views of the measurement their name codes, ``own`` makes each the macro/micro imaging analysis of its own row.

        The answer is kept in ``options["image_choices"]`` (``{item id: action}``,
        read again at every rebuild). Every image is judged alone: one that cannot
        take the answer is in ``skipped`` with its reason (``closeups.refusal`` for
        the card's limits, ``closeup_no_row`` when its name codes no measurement,
        ``closeup_written`` once its row or the measurement's is written,
        ``closeup_not_isolated`` for any other file) and nothing is changed for it.
        """
        if (
            not isinstance(item_ids, list)
            or not item_ids
            or any(as_uuid(i) is None for i in item_ids)
        ):
            return _error("bad_request", 400, run.language), False
        wanted = {as_uuid(i) for i in item_ids}
        found = list(
            MeasurementItem.objects.filter(run=run, pk__in=wanted).select_related("row")
        )
        if len(found) != len(wanted):
            return HttpResponseNotFound(), False
        refusals = _closeup_refusals(run, found, action)
        accepted = [str(i.pk) for i in found if str(i.pk) not in refusals]
        if accepted:
            rows.set_options(
                run,
                lambda options: {
                    "image_choices": {
                        **(options.get("image_choices") or {}),
                        **{i: action for i in accepted},
                    }
                },
            )
        skipped = [{"id": i, "reason": r} for i, r in refusals.items()]
        return (
            _json({"changed": len(accepted), "skipped": _skipped_files(run, skipped)}),
            bool(accepted),
        )

    def _keep(self, run, item_ids):
        if (
            not isinstance(item_ids, list)
            or not item_ids
            or any(as_uuid(i) is None for i in item_ids)
        ):
            return _error("bad_request", 400, run.language)
        wanted = {as_uuid(i) for i in item_ids}
        found = list(MeasurementItem.objects.filter(run=run, pk__in=wanted))
        if len(found) != len(wanted):
            return HttpResponseNotFound()
        skipped, named = [], []
        for item in sorted(found, key=lambda i: str(i.pk)):
            if item.nature != "measure":
                skipped.append({"id": str(item.pk), "reason": "not_measure"})
            elif item.state != "prepared":
                skipped.append({"id": str(item.pk), "reason": "not_prepared"})
            else:
                named.append(str(item.pk))
        added = []

        def update(options):
            held = {str(i) for i in options.get("kept_files") or ()}
            added.extend(i for i in named if i not in held)
            return {"kept_files": sorted(held | set(named))}

        if not named:
            return _error("nothing_changed", 422, run.language)
        rows.set_options(run, update)
        if not added:
            return _error("nothing_changed", 422, run.language)
        return _json({"changed": len(added), "skipped": _skipped_files(run, skipped)})


def _headers_after(options, item_ids, names, removed):
    """The ``table_headers`` once the tables *item_ids* are *removed* or back: a removed table forgets its header line (*names* are the file names of the earlier shape no other table shares)."""
    headers = dict(options.get("table_headers") or {})
    if removed:
        for key in item_ids:
            headers.pop(key, None)
        for name in names:
            headers.pop(name, None)
    return headers


CLOSEUP_ACTIONS = ("attach", "own")


def _asides(run, item_ids):
    """The ids among *item_ids* of the run's files that are set aside: what an action moves in or out of the rows."""
    wanted = {as_uuid(i) for i in item_ids} if isinstance(item_ids, list) else set()
    return set(
        MeasurementItem.objects.filter(
            run=run, pk__in=wanted - {None}, decision="aside"
        ).values_list("pk", flat=True)
    )


def _closeup_refusals(run, items, action):
    """``{item id: reason}`` of the *items* that cannot take *action* (``attach`` or ``own``), in file-name order."""
    isolated = set(run.options.get("ungrouped_images") or ())
    targets = run.options.get("image_targets") or {}
    settled = {
        (row.cells.get("code") or {}).get("value")
        for row in AnalysisRow.objects.filter(run=run, state__in=plan.SETTLED_STATES)
    }
    limits = closeups.limits()
    held = Counter(
        targets[str(i.pk)]
        for i in MeasurementItem.objects.filter(
            run=run, pk__in=isolated
        ).select_related("row")
        if i.row_id and i.row.kind == "point" and targets.get(str(i.pk))
    )
    refused = {}
    for item in sorted(items, key=lambda i: (i.relative_dir, i.source_name, str(i.pk))):
        key, target = str(item.pk), targets.get(str(item.pk))
        if item.nature != "image" or key not in isolated:
            reason = "closeup_not_isolated"
        elif item.state != "prepared":
            reason = "not_prepared"
        elif (item.row_id and item.row.state in plan.SETTLED_STATES) or (
            action == "attach" and target is not None and target in settled
        ):
            reason = "closeup_written"
        elif action == "attach" and target is None:
            reason = "closeup_no_row"
        elif action == "attach":
            reason = closeups.refusal(limits, item, held[target])
        else:
            reason = closeups.refusal(limits, item)
        if reason:
            refused[key] = reason
        elif action == "attach":
            held[target] += 1
    return refused


def _remember_added(run, action, item_ids):
    """Keep ``options["added_files"]`` and ``options["kept_files"]`` in step with the answer just applied to *item_ids* (items of *run*, already checked by ``apply_action``).

    ``aside`` and ``restore`` forget a file put back with ``keep``.
    """
    if action not in ("add_anyway", "set_aside", "restore_proposal"):
        return
    named = {str(uuid.UUID(str(i))) for i in item_ids}
    if action == "add_anyway":
        named = {
            str(pk)
            for pk in MeasurementItem.objects.filter(
                run=run,
                pk__in=named,
                state="prepared",
                decision="ready",
                cause=batch_writer.ALREADY_PROVIDED,
            ).values_list("pk", flat=True)
        }

    def update(options):
        kept = {str(i) for i in options.get("added_files") or ()}
        found = {
            "added_files": sorted(
                kept | named if action == "add_anyway" else kept - named
            )
        }
        if action != "add_anyway":
            put_back = {str(i) for i in options.get("kept_files") or ()}
            found["kept_files"] = sorted(put_back - named)
        return found

    rows.set_options(run, update)


def _skipped_files(run, skipped):
    with translation.override(run.language):
        return [{**row, "label": _label(row["reason"])} for row in skipped]


class BatchPrepareView(BatchBase):
    """``POST``: prepare the run's files; 202 when started or already running, 409 ``busy`` otherwise."""

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if intake.start_preparation(run) == "refused":
            return self.busy(run)
        return _json({"state": "preparing"}, 202)


class BatchRowsView(BatchBase):
    """``GET``: the rows by position, cells without their claims.

    Every row carries ``group``: the key of its Component group
    (``targets.group_of``, the key of the ``component`` notice and of the
    decision), ``null`` for a row on a stored Analysis or without a word.
    ``?row=<id>&claims=1`` returns that row alone with every claim of its
    cells (404 for a row of another run). ``POST {kind?}`` adds a typed row.
    ``PATCH {rows: [ids, at most 500], field, value}`` types one value into
    many rows at once: all or nothing, ``{rows: [row]}``; a row gone or of
    another run is a bodyless 404, a row already written or a run not
    editable a 409 ``busy``.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        claims = request.GET.get("claims") == "1"
        query = AnalysisRow.objects.filter(run=run).order_by("position")
        if request.GET.get("row"):
            row_id = as_uuid(request.GET["row"])
            query = query.filter(pk=row_id) if row_id else query.none()
            found = list(query)
            if not found:
                return HttpResponseNotFound()
        else:
            found = list(query)
        return _json({"rows": _rows(run, found, claims, _shown_language(request, run))})

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        if data is None:
            return _error("bad_request", 400, run.language)
        try:
            row = rows.add_row(run, data.get("kind", "point"))
        except ValueError as refused:
            if str(refused) == "busy":
                return self.busy(run)
            if str(refused) == "too_many":
                return _error("too_many", 400, run.language)
            return _error("bad_request", 400, run.language)
        return _json(
            {"row": _row(row, (), frozenset(), language=_shown_language(request, run))},
            201,
        )

    def patch(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        if (
            data is None
            or not isinstance(data.get("field"), str)
            or "value" not in data
        ):
            return _error("bad_request", 400, run.language)
        try:
            with transaction.atomic():
                found = rows.set_cells(
                    run, data.get("rows"), data["field"], data["value"]
                )
                _refresh_notices(run, data["field"])
                found = _rebuilt(run, data["field"], found)
        except OSError:
            return self.storage_unavailable(run)
        except AnalysisRow.DoesNotExist:
            return HttpResponseNotFound()
        except ValueError as refused:
            if str(refused) == "busy":
                return self.busy(run)
            if str(refused) not in ROW_EDIT_ERRORS:
                raise
            return _error(str(refused), 400, run.language)
        return _json(
            {"rows": _rows(run, found, language=_shown_language(request, run))}
        )


class BatchPlacementsView(BatchBase):
    """``POST {items: [{row, position?, point?, folio?, confirm?}]}``: place several rows, one value per row, at most 500, all or nothing.

    ``position`` is the row's whole new value, whatever the gesture (add,
    remove, move or keep one of several positions: the client sends the list
    it wants): a position in pixels of the full-size image
    (``{image, width, height, shape, x, y[, w, h]}``), ``{"frames": [position,
    ...]}`` for several (points and rectangles mixed, several per page, in
    order, at most 500; an exact duplicate is dropped and a list left with one
    position is that position), ``{"shape": "none"}``
    (decided: no position) or ``null`` (the typed value is taken away: an
    export position comes back, to check). Any kind of row takes either form.
    The value replaces the typed one as sent; a stale client overwrites. ``confirm: true`` makes the row's
    own export position a typed one (it takes no ``position``); its image must
    be one of the Document's. ``point`` and ``folio`` type those cells in the
    same call. ``zones`` (``{key: bool}``, the ``key`` of the ``pages``
    ``component_zones``) records that Component zones of the export were checked
    on the image (or not any more); ``items`` may then be empty. Answers
    ``{rows: [row], confirmed_zones: [key]}``.
    Only while the run is ``collecting`` or ``review``: 409 ``busy`` for a
    run in another state or a row already written; a row gone or of another
    run is a bodyless 404; 400 ``bad_request``, ``bad_value``,
    ``zone_not_in_document`` (the image is no service or canvas of the
    Document) or ``zone_without_service``.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        if data is None:
            return _error("bad_request", 400, run.language)
        try:
            with transaction.atomic():
                found = rows.place(run, data.get("items"), data.get("zones"))
                if any(
                    {"folio", "position", "confirm"} & set(i) for i in data["items"]
                ):
                    _refresh_notices(run, "position")
        except AnalysisRow.DoesNotExist:
            return HttpResponseNotFound()
        except ValueError as refused:
            if str(refused) == "busy":
                return self.busy(run)
            return _error(str(refused), 400, run.language)
        run.refresh_from_db(fields=["options"])
        return _json(
            {
                "rows": _rows(run, found, language=_shown_language(request, run)),
                "confirmed_zones": sorted(
                    {
                        targets.zone_key(z)
                        for z in run.options.get("component_zones") or ()
                        if targets.confirmed_position(run.options, z)
                    }
                ),
            }
        )


def _rebuilt(run, field, found):
    """*found* rows read again after a typed edit of *field*: a ``type`` edit on a run in ``review`` rebuilds the rows (the row kind, technique and position follow the type), else they are returned as they are."""
    if field != "type" or run.state != "review":
        return found
    run.refresh_from_db(fields=["options"])
    rows.build_rows(run)
    return list(
        AnalysisRow.objects.filter(pk__in=[r.pk for r in found]).order_by(
            "position", "id"
        )
    )


def _refresh_notices(run, field):
    """After a typed edit of *field* on a run in ``review``: rebuild the notices it can change (``rows.NOTICE_FIELDS``)."""
    if field in rows.NOTICE_FIELDS and run.state == "review":
        run.refresh_from_db(fields=["options"])
        rows.refresh_notices(run)


class BatchRowView(BatchBase):
    """``PATCH {field, value}`` types one cell; ``DELETE`` removes a typed row (409 ``not_typed`` otherwise)."""

    def row_of(self, run, row_id):
        return AnalysisRow.objects.filter(run=run, pk=row_id).first()

    def patch(self, request, run_id, row_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        row = self.row_of(run, row_id)
        if row is None:
            return HttpResponseNotFound()
        data = json_body(request)
        if (
            data is None
            or not isinstance(data.get("field"), str)
            or "value" not in data
        ):
            return _error("bad_request", 400, run.language)
        try:
            with transaction.atomic():
                rows.set_cell(row, data["field"], data["value"])
                _refresh_notices(run, data["field"])
                _rebuilt(run, data["field"], [row])
                row = AnalysisRow.objects.get(pk=row.pk)
        except OSError:
            return self.storage_unavailable(run)
        except AnalysisRow.DoesNotExist:
            return HttpResponseNotFound()
        except ValueError as refused:
            if str(refused) == "busy":
                return self.busy(run)
            if str(refused) not in ROW_EDIT_ERRORS:
                raise
            return _error(str(refused), 400, run.language)
        (shown,) = _rows(run, [row], language=_shown_language(request, run))
        return _json({"row": shown})

    def delete(self, request, run_id, row_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        row = self.row_of(run, row_id)
        if row is None:
            return HttpResponseNotFound()
        try:
            rows.delete_row(row)
        except AnalysisRow.DoesNotExist:
            return HttpResponseNotFound()
        except ValueError as refused:
            if str(refused) == "busy":
                return self.busy(run)
            return _error(str(refused), 409, run.language)
        response = HttpResponse(status=204)
        response["Cache-Control"] = "private, no-store"
        return response


def _decided(run):
    """``[{"key", "rows", "decision"}]``: the Component groups already decided that a person may still change (no row of the group written), in the shape of a ``component`` notice with the stored choice in place of ``detail``."""
    choices = run.options.get("components") or {}
    return [
        {"key": key, "rows": group["rows"], "decision": choices[key]}
        for key, group in rows.component_groups(run).items()
        if key in choices and not group["fixed"]
    ]


class BatchToDecideView(BatchBase):
    """``GET``: what the last build left to decide, ``{items: [{kind, key, rows, detail}], decided: [{key, rows, decision}]}``.

    ``decided`` lists the Component groups that hold a stored choice and no
    written row: they have no notice, and ``POST decisions`` changes them.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        return _json(
            {
                "items": _to_decide(run, _reader_language(request, run)),
                "decided": _decided(run),
            }
        )


class BatchPagesView(BatchBase):
    """``GET``: the pages of the Document, ``{manifest, viewer_manifest, pages, export}``, in any state of the run.

    ``pages`` has one entry per canvas of the Document's registered manifest:
    ``{canvas, label, folio, service, width, height, placeable, reason}``
    (``folio`` the page key of the label or ``null``, ``reason``
    ``"no_service"`` with ``placeable`` false for a canvas without image
    service). ``viewer_manifest`` is the Presentation 2 manifest the Arches
    viewer reads. A Document without a registered manifest has ``manifest`` and
    ``viewer_manifest`` ``null`` and no page. ``export`` counts the positions
    an annotation export gave the rows (``zones``, confirmed ones included) and those that sit on a
    page (``matched``: the position names its image, else its row's folio is
    the page's), and lists its Component zones (``component_zones``:
    ``{key, label, folio, canvas, by, position, confirmed}``, the position in the
    pixels of its image, ``canvas`` the page it sits on or ``null`` and ``by`` why
    (``image`` or ``folio``, as a row's ``page_by``),
    ``confirmed`` whether it was checked on the image; zones of one key are
    checked together, as the first of them says). ``zone_node`` is the node id
    of an Analysis's zone (what the viewer's features carry as ``nodeId``).
    Database only:
    nothing is fetched.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        found = geometry.document_pages(run.document_id)
        entries = [
            (claim["value"], (cells.get("folio") or {}).get("value"))
            for cells in AnalysisRow.objects.filter(run=run).values_list(
                "cells", flat=True
            )
            for claim in (cells.get("position") or {}).get("claims") or ()
            if claim.get("source") == "annotations"
        ]
        node = role_node(*ROLES["zone"])
        found["zone_node"] = str(node.nodeid) if node else None
        first = {}
        found["export"] = {
            **geometry.export_counts(entries, found["pages"]),
            "component_zones": [
                {
                    **zone,
                    "key": targets.zone_key(zone),
                    "confirmed": targets.confirmed_position(
                        run.options, first.setdefault(targets.zone_key(zone), zone)
                    ),
                }
                for zone in geometry.export_zones(
                    run.options.get("component_zones") or (), found["pages"]
                )
            ],
        }
        return _json(found)


DOCUMENT_MANIFEST_LABELS = {
    "has_manifest": gettext_noop("This document already has a manifest."),
    "not_editable": gettext_noop(
        "You cannot add a manifest to this document: its record or its "
        "facsimile field is closed to you."
    ),
    "unknown_manifest": gettext_noop("This manifest was not started by this campaign."),
    "empty_manifest": gettext_noop("This manifest has no image."),
    "invalid_url": gettext_noop("This is not a valid manifest URL."),
    "rejected": gettext_noop("This URL cannot be used."),
    "unreachable": gettext_noop("This URL could not be reached: try again later."),
    "not_iiif": gettext_noop("This URL does not return a IIIF manifest."),
    "canvas_mismatch": gettext_noop("This manifest does not hold the expected images."),
}
"""Wording of the refusals of ``document-manifest``; the other codes are the campaign's and the measurement ones."""
MANIFEST_ADDRESS_MAX = 2000
REGISTRATION_STATUS = {manifest_registry.UNREACHABLE: 502}
"""The status of a registry failure; the others are a 400."""


def _manifest_label(reason):
    if reason in DOCUMENT_MANIFEST_LABELS:
        return gettext(DOCUMENT_MANIFEST_LABELS[reason])
    return _label(reason)


_manifest_error = partial(measurement_views._error, label=_manifest_label)


document_manifest_transaction = manifests.document_transaction


def _facsimile_tiles(document_id):
    """``(node, [tile rows])``: the Document's facsimile node and its tiles, in stored order."""
    node = role_node(*ROLES["doc_manifest"])
    tiles = TileModel.objects.filter(
        resourceinstance_id=document_id, nodegroup_id=node.nodegroup_id
    ).order_by("sortorder", "tileid")
    return node, list(tiles)


def _holds_facsimile(node, tiles):
    return any((tile.data or {}).get(str(node.nodeid)) for tile in tiles)


def _manifest_state(run):
    """``{state, manifest, views, transaction_id}`` of the run's Document: ``attached`` (it holds a facsimile), ``started`` (this run created a manifest nothing names yet) or ``none``."""
    transaction_id = document_manifest_transaction(run)
    node, tiles = _facsimile_tiles(run.document_id)
    found = {
        "state": "none",
        "manifest": None,
        "views": None,
        "transaction_id": str(transaction_id),
    }
    if _holds_facsimile(node, tiles):
        url, canvases = geometry.document_canvases(run.document_id)
        found.update(
            state="attached", manifest=url or None, views=len(canvases) if url else None
        )
        return found
    started = IIIFManifest.objects.filter(transactionid=transaction_id).last()
    if started is not None:
        found.update(
            state="started",
            manifest=started.url,
            views=len(canvases_of(started.manifest)),
        )
    return found


class BatchDocumentImageView(BatchBase):
    """``GET``: ``{state, views}`` of a Document's image, before any run exists.

    ``state`` is ``attached`` when the Document holds a facsimile (``views``:
    the canvases of its stored manifest, ``null`` when the facsimile is not a
    manifest) and ``none`` otherwise. It reads the Document's own tiles, not
    the public manifest route, which answers 404 for a Document that holds
    photographs but no placed analysis. 404 ``document_unavailable`` for a
    Document the user cannot read.
    """

    def get(self, request, document_id):
        try:
            catalogue.document_name(document_id, request.user)
        except PermissionDenied:
            return _error("document_unavailable", 404)
        node, tiles = _facsimile_tiles(document_id)
        if not _holds_facsimile(node, tiles):
            return _json({"state": "none", "views": None})
        url, canvases = geometry.document_canvases(document_id)
        return _json({"state": "attached", "views": len(canvases) if url else None})


class BatchDocumentManifestView(BatchBase):
    """``GET``: ``{state, manifest, views, transaction_id}`` of the Document's manifest, in any state of the run.

    ``state`` is ``attached`` (the Document holds a facsimile; ``manifest`` is
    its stored address and ``views`` its image count, both ``null`` when the
    facsimile is not a manifest), ``started`` (this run created a manifest
    through the core route under ``transaction_id`` and nothing names it yet)
    or ``none``. ``transaction_id`` is the one the core route is posted with.

    ``POST``: attach a manifest to the Document, ``{"url": <address>}`` (read
    and registered through ``manifest_registry.register_remote_manifest``) or
    ``{"manifest": <stored address>}`` (a manifest this run started). Answers
    ``{state: "attached", manifest, views, placeable, transaction_id}``
    (``placeable``: the views with an image service). 400 ``bad_request``, the
    registry's ``invalid_url``, ``rejected``, ``not_iiif``, ``canvas_mismatch``
    (502 for ``unreachable``), ``unknown_manifest``; 422 ``empty_manifest``; 403
    ``not_editable`` unless the user may edit the Document and write its
    facsimile nodegroup; 404 ``document_unavailable``; 409 ``has_manifest``
    (checked before any network read) and ``busy`` (the run is neither
    ``collecting`` nor ``review``). The tile is final (not a provisional edit),
    saved under its own transaction id and attributed to the user in the edit
    log; the Document is indexed after the commit.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        return _json(_manifest_state(run))

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        address = self._address(data)
        if address is None:
            return _manifest_error("bad_request", 400, run.language)
        if run.state not in EDITABLE_STATES:
            return self.busy(run)
        refusal = self._refusal(run)
        if refusal is not None:
            return refusal
        row = self._manifest(run, address, "url" in data)
        if not isinstance(row, IIIFManifest):
            return row
        views = canvases_of(row.manifest)
        if not views:
            return _manifest_error("empty_manifest", 422, run.language)
        with transaction.atomic():
            try:
                rows.editable_run(run.pk)
            except ValueError:
                return self.busy(run)
            ResourceInstance.objects.select_for_update().get(pk=run.document_id)
            node, tiles = _facsimile_tiles(run.document_id)
            if _holds_facsimile(node, tiles):
                return _manifest_error("has_manifest", 409, run.language)
            self._save(run, node, tiles, row)
            manifests.remove_unattached(run)
        transaction.on_commit(
            lambda: files_writer.index_touched([str(run.document_id)])
        )
        return _json(
            {
                "state": "attached",
                "manifest": row.url,
                "views": len(views),
                "placeable": sum(1 for v in views if v["image"]["service"]),
                "transaction_id": str(document_manifest_transaction(run)),
            }
        )

    @staticmethod
    def _address(data):
        """The one address of the body (``url`` or ``manifest``), or ``None``."""
        if data is None or len(data) != 1 or set(data) - {"url", "manifest"}:
            return None
        (value,) = data.values()
        if (
            not isinstance(value, str)
            or not 0 < len(value.strip()) <= MANIFEST_ADDRESS_MAX
        ):
            return None
        return value.strip()

    def _refusal(self, run):
        """The answer that stops the call before any network read, or ``None``: an unreadable Document, one the user may not edit, one that already holds a facsimile."""
        try:
            catalogue.document_name(run.document_id, run.user)
        except PermissionDenied:
            return _manifest_error("document_unavailable", 404, run.language)
        node, tiles = _facsimile_tiles(run.document_id)
        document = ResourceInstance.objects.filter(pk=run.document_id).first()
        if (
            document is None
            or not user_can_edit_resource(run.user, resource=document)
            or str(node.nodegroup_id)
            not in files_writer.permitted_nodegroups(run, "models.write_nodegroup")
        ):
            return _manifest_error("not_editable", 403, run.language)
        if _holds_facsimile(node, tiles):
            return _manifest_error("has_manifest", 409, run.language)
        return None

    def _manifest(self, run, address, remote):
        """The registered ``IIIFManifest`` *address* names, or the refusal to answer.

        A remote *address* is read outside any transaction; a stored one must
        be a manifest created under the run's Document transaction.
        """
        if remote:
            try:
                row, _outcome = manifest_registry.register_remote_manifest(address)
            except manifest_registry.ManifestRegistrationError as refused:
                return _manifest_error(
                    refused.reason,
                    REGISTRATION_STATUS.get(refused.reason, 400),
                    run.language,
                )
        else:
            _local, row = manifest_registry.local_row(address)
            if row is not None and row.transactionid != document_manifest_transaction(
                run
            ):
                row = None
        if row is None:
            return _manifest_error("unknown_manifest", 400, run.language)
        return row

    @staticmethod
    def _save(run, node, tiles, row):
        """Write the facsimile value into the Document's empty tile, or a new one."""
        value = f"/manifest/{row.globalid}"
        if tiles:
            tile = Tile.objects.get(pk=tiles[0].pk)
            tile.data[str(node.nodeid)] = value
            edit = "tile edit"
        else:
            tile = Tile(
                tileid=uuid.uuid4(),
                resourceinstance_id=run.document_id,
                nodegroup_id=node.nodegroup_id,
                data={str(node.nodeid): value},
                sortorder=0,
            )
            edit = "tile create"
        files_writer.save_tile(tile, uuid.uuid4(), run.user, edit)


def _unique(found):
    return list(dict.fromkeys(found))


NAMED_DIFFERENCES = ("operators", "place", "target")


def _named(differences, names):
    """*differences* with ``stored_names`` and ``yours_names`` beside the ids of the ones on a list of records (parallel to ``stored`` and ``yours``)."""
    return [
        (
            {
                **d,
                "stored_names": [names.get(i, "") for i in d["stored"]],
                "yours_names": d.get("yours_names")
                or [names.get(i, "") for i in d["yours"]],
            }
            if d["field"] in NAMED_DIFFERENCES
            else d
        )
        for d in differences
    ]


def _planned_row(found, names):
    return {
        "row": found.row_id,
        "analysis_id": found.analysis_id,
        "name": found.name,
        "action": found.action,
        "blockers": found.blockers,
        "differences": _named(found.differences, names),
        "warnings": found.warnings,
        "zone_state": found.zone_state,
        "creates": _unique(op.model for op in found.ops if op.kind == "resource"),
        "tiles": _unique(op.role for op in found.ops if op.kind != "resource"),
        "images": found.images,
        "public_at_creation": found.public_at_creation,
    }


def _difference_names(run, plans):
    """``{id: name}`` of the records the plan's list differences hold: one query for the whole plan, ``""`` (absent) for a record the run's user may not read."""
    ids = {
        i
        for found in plans
        for d in found.differences
        if d["field"] in NAMED_DIFFERENCES
        for i in (*d["stored"], *d["yours"])
    }
    return batch_undo.readable_names(ids, run) if ids else {}


class BatchPlanView(BatchBase):
    """``GET``: the dry run, what the campaign would create, complete, leave alone or refuse.

    ``{counts, warnings, rows: [{row, analysis_id, name, action, blockers,
    differences, warnings, zone_state, creates, tiles, images,
    public_at_creation}], labels: {blockers, warnings}}``; ``images`` is the
    number of images the row publishes and ``public_at_creation`` says they are
    online (served by the image server, embargo or not) once the row is
    written; ``zone_state`` is what became of the row's position
    (``placed``, ``estimated``, ``unchecked``, ``unplaced``, ``to_check``,
    ``none`` or empty); ``counts.zones``, ``zones_estimated``,
    ``zones_unchecked`` and ``zones_to_check`` count positions (the last the
    positions of rows blocked by an export position nobody confirmed); a
    difference on ``operators``, ``place`` or ``target`` also holds ``stored_names`` and
    ``yours_names``, the names parallel to ``stored`` and ``yours`` (``""`` for
    a record the user may not read);
    the labels are the sentences of the codes the answer holds, in the
    language of the page (``?lang=``, the run's by default). ``name`` is the ``{en, fr}`` name an Analysis to create will get
    (``null`` for a row that does not create). Only while the run is in review (409 ``busy`` otherwise).
    Nothing is written and no image description is requested: a position whose
    image has no kept read is counted in ``zones_unchecked``.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state != "review":
            return self.busy(run)
        language = _shown_language(request, run)
        try:
            result = plan.plan_run(run)
        except PermissionDenied:
            return _error("document_unavailable", 404, language)
        names = _difference_names(run, result.rows)
        rows = [_planned_row(found, names) for found in result.rows]
        blockers = _unique(code for r in rows for code in r["blockers"])
        warnings = _unique(
            [code for r in rows for code in r["warnings"]]
            + [w["code"] for w in result.warnings]
        )
        with translation.override(language):
            formats = _formats_text()
            labels = {
                "blockers": {c: _worded(PLAN_BLOCKERS[c], formats) for c in blockers},
                "warnings": {c: _worded(PLAN_WARNINGS[c], formats) for c in warnings},
            }
        return _json(
            {
                "counts": result.counts,
                "warnings": result.warnings,
                "rows": rows,
                "labels": labels,
            }
        )


def _holds_written(run):
    """Whether a row or a file of *run* is ``written``."""
    return _written_rows(run) or run.items.filter(state="written").exists()


def _written_rows(run):
    """Whether a row of *run* is ``written``: the campaign then has its files and its end step to reach."""
    return AnalysisRow.objects.filter(run=run, state="written").exists()


def _ready_to_write(run, result):
    """Whether a row that is ``ready`` would create or complete an Analysis."""
    ready = {
        str(pk)
        for pk in AnalysisRow.objects.filter(run=run, state="ready").values_list(
            "pk", flat=True
        )
    }
    return any(
        found.row_id in ready and found.action in ("create", "complete")
        for found in result.rows
    )


class BatchWriteView(BatchBase):
    """``POST``: write the campaign, rows then files; the answer is the run (202).

    409 ``busy`` unless the run is in ``review`` (a second call finds it
    ``writing``), 409 ``nothing_to_write`` unless a ready row would create or
    complete an Analysis or a row is ``written`` (a stopped campaign is always
    finished by writing again: its files and its end step remain). The dry run
    is the plan's, with no network; the rows it blocks are left out of the write
    (``options["write_skipped"]``) and stay in the table.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state != "review":
            return self.busy(run)
        language = _shown_language(request, run)
        try:
            result = plan.plan_run(run)
        except PermissionDenied:
            return _error("document_unavailable", 404, language)
        if not (_ready_to_write(run, result) or _written_rows(run)):
            return _error("nothing_to_write", 409, language)
        with transaction.atomic():
            moved = intake.transition(
                run.pk,
                "review",
                "writing",
                stop_requested=False,
                heartbeat_at=timezone.now(),
            )
            if not moved:
                return self.busy(run)
            rows.set_options(run, write_skipped=sorted(plan.blocked_ids(result)))
            transaction.on_commit(
                lambda: intake.send(intake.ANALYSIS_WRITE_TASK, run.id)
            )
        run.refresh_from_db()
        return _json(_run(run, language), 202)


class BatchStopView(BatchBase, measurement_views.RunStopView):
    """``POST``: ask a writing run to stop after the row it is on (409 ``run_not_writing`` otherwise)."""


class BatchRetryView(BatchBase):
    """``POST``: put the rows and files the writer failed back and write again.

    Rows ``failed`` with a writer error go back to ``ready``, written rows whose
    images could not be published go back to waiting for them, files as the
    measurement retry puts them back; allowed from ``review`` and ``written``
    (409 ``run_not_retryable``), 409 ``nothing_to_retry`` when nothing failed.
    The answer is the run and the numbers put back.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        with transaction.atomic():
            locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
            if locked.state not in ("review", "written"):
                return _error("run_not_retryable", 409, run.language)
            now = timezone.now()
            rows_back = AnalysisRow.objects.filter(
                run=locked, state="failed", error__in=batch_writer.ROW_ERRORS
            ).update(state="ready", error="", updated_at=now)
            rows_back += batch_writer.reset_image_failures(locked)
            files_back = files_writer.reset_write_failures(locked, now)
            if not (rows_back or files_back):
                return _error("nothing_to_retry", 409, run.language)
            intake.transition(
                run.pk,
                ("review", "written"),
                "writing",
                stop_requested=False,
                finished_at=None,
                heartbeat_at=now,
            )
            rows.set_options(locked, write_skipped=None)
            transaction.on_commit(
                lambda: intake.send(intake.ANALYSIS_WRITE_TASK, run.id)
            )
        run.refresh_from_db()
        return _json(
            {**_run(run), "retried": {"rows": rows_back, "files": files_back}}, 202
        )


class BatchUndoView(BatchBase):
    """``POST``: remove what the campaign added and nobody changed (« Supprimer ce lot »).

    A ``written`` run, or a stopped one in ``review`` with at least one
    ``written`` row or file, goes to ``undoing`` and the task does the rest
    (202, the run; the rows not written stay as they are). A run in
    ``collecting`` or ``review`` with nothing written loses its staging,
    decisions, items and rows and is ``undone`` at once (200, no task);
    ``preparing`` and ``writing`` are 409 ``busy``. A run
    already ``undoing`` puts its failed rows and files back and sends the task
    again (202 with ``retried``), or is left alone when none failed; a run
    already ``undone`` is a no-op (200). The report is ``GET report``.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        with transaction.atomic():
            locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
            if locked.state == "undone":
                return _json({"state": "undone"})
            if locked.state == "undoing":
                return self._retry(locked)
            if locked.state in rows.EDITABLE_STATES and not _holds_written(locked):
                return self._discard(locked)
            if locked.state != "written" and locked.state != "review":
                return self.busy(run)
            intake.transition(
                locked.pk,
                ("written", "review"),
                "undoing",
                stop_requested=False,
                finished_at=None,
                heartbeat_at=timezone.now(),
            )
            transaction.on_commit(
                lambda: intake.send(intake.ANALYSIS_UNDO_TASK, run.id)
            )
        run.refresh_from_db()
        return _json(_run(run), 202)

    @staticmethod
    def _discard(locked):
        """A run in ``collecting`` or ``review`` that wrote nothing: ``discard_run`` with its rows; no task is sent.

        Locks in the order of the write and the undo: the run, then its items,
        then its rows. The Document manifest the run started and nothing names goes too.
        """
        manifests.remove_unattached(locked)
        discard_run(locked, locked.rows)
        return _json({"state": "undone"})

    @staticmethod
    def _retry(locked):
        """A run already ``undoing``: put its failed rows and files back and send the task."""
        retried = batch_undo.reset_failed(locked)
        if not retried:
            return _json({"state": "undoing"})
        transaction.on_commit(lambda: intake.send(intake.ANALYSIS_UNDO_TASK, locked.id))
        intake.beat(locked.pk)
        return _json({"state": "undoing", "retried": retried}, 202)


class BatchPublishView(BatchBase):
    """``POST``: publish what the campaign created (« Publier »), for a reviewer.

    409 ``busy`` unless the run is ``written``; 403 ``not_reviewer`` for a
    creator who is not a reviewer, before any change. The answer is
    ``{"published", "left"}``: ``left`` counts the created resources not moved
    (already published, no single next state, a failure).
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state != "written":
            return self.busy(run)
        try:
            counts = batch_publish.publish(run, request.user)
        except PermissionDenied:
            return _error("not_reviewer", 403, run.language)
        return _json(counts)


CREATED_CSV_COLUMNS = (
    "code",
    "name",
    "technique",
    "folio",
    "action",
    "address",
    "to_translate",
)
"""The keys of a created-Analyses line, in the order of the CSV columns."""
CREATED_CSV_HEADERS = {
    "code": gettext_noop("Code"),
    "name": gettext_noop("Name"),
    "technique": gettext_noop("Technique"),
    "folio": gettext_noop("Folio"),
    "action": gettext_noop("Action"),
    "address": gettext_noop("Address"),
    "to_translate": gettext_noop("Notes to translate"),
}
"""The header of each column, a msgid worded in the run's language."""


def _reader_language(request, run):
    """The language the page is read in (``en`` or ``fr``): ``?lang=`` of the request, else the negotiated one, else the run's; ``None`` for a ``?lang=`` that is no site language.

    The route sits below the language boundary, so the page's language
    reaches it only through ``?lang=``.
    """
    known = {code for code, _ in settings.LANGUAGES}
    asked = request.GET.get("lang")
    if asked is not None:
        return asked if asked in known else None
    active = (translation.get_language() or "").split("-")[0]
    return active if active in known else run.language


def _shown_language(request, run):
    """The language the screen words its sentences in: ``_reader_language``, the run's for a ``?lang=`` that is no site language.

    What is written into records keeps the run's language.
    """
    return _reader_language(request, run) or run.language


def _created_csv(run, user):
    """The Analyses *run* created or completed, one line each, as a ``text/csv`` attachment (``campaign-<run id>.csv``).

    Columns ``CREATED_CSV_COLUMNS`` in that order, headed by
    ``CREATED_CSV_HEADERS`` in the run's language; the address is the Arches report of the
    Analysis on ``PUBLIC_SERVER_ADDRESS``, in the run's language;
    ``to_translate`` is the number of notes the row stored in the run's
    language only, empty for none and for an Analysis it completed. The writer
    is the Explorer export's (``export.csv_bytes``: UTF-8 with a byte order
    mark, cells opening a formula neutralised). Never gzipped.
    """
    resources = [
        r for r in plan.journal_resources(run, user) if r["model"] == "analysis"
    ]
    found_rows = {
        str(row.pk): row
        for row in run.rows.filter(pk__in=[r["row"] for r in resources])
    }
    base = settings.PUBLIC_SERVER_ADDRESS.rstrip("/")
    lines = []
    with translation.override(run.language):
        for found in resources:
            row = found_rows[found["row"]]
            cell = row.cells
            folio = (cell.get("folio") or {}).get("value")
            lines.append(
                {
                    "code": (cell.get("code") or {}).get("value"),
                    "name": found["name"],
                    "technique": (cell.get("technique") or {}).get("value"),
                    "folio": batch_names.folio_text(folio) if folio else "",
                    "action": found["action"],
                    "address": base + reverse("resource_report", args=[found["id"]]),
                    "to_translate": (
                        (row.written or {}).get("to_translate", 0)
                        if found["action"] == "created"
                        else 0
                    )
                    or "",
                }
            )
    with translation.override(run.language):
        headers = [gettext(CREATED_CSV_HEADERS[key]) for key in CREATED_CSV_COLUMNS]
    response = HttpResponse(
        export.csv_bytes(
            headers,
            [
                dict(zip(headers, (line[key] for key in CREATED_CSV_COLUMNS)))
                for line in lines
            ],
        ),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = content_disposition_header(
        True, f"campaign-{run.id}.csv"
    )
    response["Cache-Control"] = "private, no-store"
    return response


class BatchReportView(BatchBase):
    """``GET``: the report of the campaign.

    ``undoing`` and ``undone``: what the undo removed and what it kept, each
    with its reason (``undo.report``); ``written``: what the write did, the
    resource names in the language of ``?lang=`` (400 ``bad_request`` for an
    unknown one); 409 ``busy`` in any other state.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state in ("undoing", "undone"):
            return _json({"state": run.state, "report": batch_undo.report(run)})
        if run.state != "written":
            return self.busy(run)
        if request.GET.get("format") == "csv":
            return _created_csv(run, request.user)
        if request.GET.get("format"):
            return _error("bad_request", 400, run.language)
        language = _reader_language(request, run)
        if language is None:
            return _error("bad_request", 400, run.language)
        report = {
            **plan.journal_counts(run),
            "resources": plan.journal_resources(run, request.user, language),
        }
        return _json({"state": run.state, "report": report})


WORKBOOK_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


class BatchWorkbookView(BatchBase):
    """``GET``: the workbook of the run to fill in, an ``.xlsx`` attachment (``campaign-<run id>.xlsx``).

    Built by ``analysis_batches.workbook`` in the run's language; 409 ``busy``
    unless the run is ``collecting`` or ``review``. ``private, no-store``,
    never gzipped.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state not in rows.EDITABLE_STATES:
            return self.busy(run)
        response = HttpResponse(
            batch_workbook.build(run),
            content_type=WORKBOOK_CONTENT_TYPE,
        )
        response["Content-Disposition"] = content_disposition_header(
            True, f"campaign-{run.id}.xlsx"
        )
        response["Cache-Control"] = "private, no-store"
        return response


def _priority_after(field, source):
    """The remembered order for *field* with *source* right after ``existing`` and ``typed``."""
    order = list(FIELD_PRIORITY.get(field, DEFAULT_PRIORITY))
    fixed = [s for s in ("existing", "typed") if s in order]
    if source in fixed:
        return order
    return [*fixed, source, *(s for s in order if s not in fixed and s != source)]


def _add_word(options, word):
    words = list(options.get("excluded_words", []))
    if word not in words:
        if len(words) >= MAX_EXCLUDED_WORDS:
            raise ValueError("too_many")
        words.append(word)
    return {"excluded_words": words}


def _add_pair(options, key, entry):
    pairs = dict(options.get("pairs", {}))
    if key not in pairs and len(pairs) >= MAX_PAIRS:
        raise ValueError("too_many")
    return {"pairs": {**pairs, key: entry}}


def _component_entry(run, action, value):
    """The ``options["components"]`` entry of a component decision, or ``ValueError("bad_value")``.

    ``existing`` takes the id of a Component of the run's Document, ``create`` a
    ``{"name": {language: text}, "type", "colour"}`` with every language, a type of
    the component type list and a colour of the colour list or ``None``.
    """
    if action == "document":
        return {"action": "document"}
    if action == "existing":
        if value not in {
            str(c) for c in catalogue.document_components(run.document_id)
        }:
            raise ValueError("bad_value")
        return {"action": "existing", "component": value}
    if not isinstance(value, dict) or not set(value) <= {"name", "type", "colour"}:
        raise ValueError("bad_value")
    name = value.get("name")
    colour = value.get("colour")
    if (
        not isinstance(name, dict)
        or set(name) != set(lang.languages())
        or not all(
            isinstance(t, str) and t.strip() and len(t) <= rows.TEXT_MAX
            for t in name.values()
        )
        or value.get("type") not in targets.items_of("comp_type")
        or (colour is not None and colour not in targets.items_of("comp_colour"))
    ):
        raise ValueError("bad_value")
    return {
        "action": "create",
        "name": {code: name[code].strip() for code in lang.languages()},
        "type": value["type"],
        "colour": colour,
    }


def _header_line(run, key, value):
    """The ``options["table_headers"]`` after choosing sheet line *value* as the header of the table file *key*, stored under the item id.

    ``ValueError("bad_value")`` unless *key* names one table of the run (its item id, or a file name no other table has) and
    *value* is a whole line number from 1 to ``TABLE_HEADER_MAX_LINE``.
    """
    item = _table_item(run, key)
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not value.isdigit()
        or not 1 <= int(value) <= TABLE_HEADER_MAX_LINE
        or item is None
    ):
        raise ValueError("bad_value")
    return {
        "table_headers": {
            **(run.options.get("table_headers") or {}),
            str(item.pk): int(value),
        }
    }


def _table_item(run, key):
    """The table file of *run* that *key* names: its item id, or its file name when no other table has it; ``None`` otherwise."""
    if not isinstance(key, str):
        return None
    tables = run.items.filter(nature="table")
    item_id = as_uuid(key)
    found = list(
        (tables.filter(pk=item_id) if item_id else tables.filter(source_name=key))[:2]
    )
    return found[0] if len(found) == 1 else None


def _genre_value(value):
    """``{"kind", "family"}`` of a genre decision, or ``None`` when it is not one the export reader understands."""
    if (
        isinstance(value, dict)
        and set(value) == {"kind", "family"}
        and value["kind"] in ("point", "imaging")
        and (value["family"] is None or value["family"] in decisions.FAMILIES)
    ):
        return value
    return None


def _answer(run, user, kind, key, value, remember):
    """Keep an answer: on the run, or in the person's settings alone when *remember*; ``False`` when its folded key would not fit the column.

    A remembered answer replaces the run's own answer for that key, so the
    setting is what applies and its removal takes effect on this campaign.
    """
    if len(fold(str(key).strip())) > SETTING_KEY_MAX:
        return False
    if remember:
        settings_store.remember(user, kind, key, value)
        rows.set_options(run, lambda o: settings_store.dropped(o, kind, key))
    else:
        rows.set_options(run, lambda o: settings_store.answered(o, kind, key, value))
    return True


ANSWER_SETTINGS = {
    "unknown_column": "column",
    "unknown_word": "word",
    "conflict": "priority",
}
"""The setting kind that holds the answer to each kind of notice."""


def _answer_keys(kind, key):
    """The folded setting keys an answer to the notice *kind*/*key* may sit under."""
    if kind == "unknown_word":
        return (key, f"{rows.GENRE_PREFIX}{key}")
    return (key,)


def _forget(run, kind, key):
    """Remove this campaign's answer to the notice *kind*/*key*; ``False`` for a kind that has none.

    ``kind`` is the notice's (``unknown_column``, ``unknown_word``,
    ``conflict``) or the setting's (``column``, ``word``, ``priority``); a
    ``technique`` choice is removed from ``options["techniques"]``, the
    ``same_name`` choice and the confirmed ``naming_rule`` are cleared, an
    ``ambiguous_pair`` answer is removed from ``options["pairs"]``, and a
    word excluded for the campaign is let back in (``unknown_word``). What the
    person's settings hold is left to « Your settings ».
    """
    if kind == "same_name" and key == "files":
        rows.set_options(run, same_name=None)
        return True
    if kind == "naming_rule" and key == "files":
        rows.set_options(run, naming_rule_confirmed=False)
        return True
    if kind == "group":
        return _forget_group(run, key)
    if kind == "ambiguous_pair":
        rows.set_options(
            run,
            lambda o: {
                "pairs": {k: v for k, v in (o.get("pairs") or {}).items() if k != key}
            },
        )
        return True
    if kind == "technique":
        rows.set_options(
            run,
            lambda o: {
                "techniques": {
                    k: v for k, v in (o.get("techniques") or {}).items() if k != key
                }
            },
        )
        return True
    if kind in ANSWER_SETTINGS:
        setting, keys = ANSWER_SETTINGS[kind], _answer_keys(kind, key)
    elif kind in ANSWER_SETTINGS.values():
        setting, keys = kind, (key,)
    else:
        return False
    rows.set_options(
        run,
        lambda o: {
            **settings_store.dropped(o, setting, *keys),
            **(_without_word(o, key) if kind in ("unknown_word", "word") else {}),
        },
    )
    return True


def _group_rows(run, ids, least):
    """The rows of *run* named by *ids* (``least`` to ``MAX_BULK_ROWS`` distinct row ids), in the order *ids* gives them; ``None`` when the list is malformed or names a row the run lacks."""
    found = [as_uuid(i) for i in ids] if isinstance(ids, list) else []
    if not least <= len(found) <= MAX_BULK_ROWS or None in found:
        return None
    found = list(dict.fromkeys(found))
    held = {
        r.pk: r
        for r in AnalysisRow.objects.select_for_update().filter(run=run, pk__in=found)
    }
    if len(held) != len(found) or len(found) < least:
        return None
    return [held[pk] for pk in found]


def _joined(run, value):
    """Record the grouping of the rows ``value["rows"]``; ``False`` for a malformed value, ``ValueError`` ``group_written``, ``group_typed``, ``group_kinds``, ``group_analyses`` or ``too_many`` otherwise.

    The first row of the list is the head. The set of anchors of the rows
    replaces every grouping it meets; the entry keeps the head's own anchors
    (``head``) and what the other rows held (``parts``) so that a separation
    gives each row back, and the entries it replaced (``replaced``) so that the
    separation reinstates them. ``positions_gathered`` records that the join
    brought positions from the other rows and that the group holds two or more.
    """
    chosen = _group_rows(run, value.get("rows") if isinstance(value, dict) else None, 2)
    if chosen is None:
        return False
    if any(r.state in rows.FIXED_STATES for r in chosen):
        raise ValueError("group_written")
    if any(r.origin == "typed" for r in chosen):
        raise ValueError("group_typed")
    if len({targets.row_type(r.kind, r.cells) for r in chosen}) > 1:
        raise ValueError("group_kinds")
    if len({str(r.analysis_id) for r in chosen if r.analysis_id}) > 1:
        raise ValueError("group_analyses")
    held = {a for r in chosen for a in r.anchors or ()}
    if len(held) < 2:
        return False
    entries = targets.anchor_sets(run.options.get("groups"), 2)
    kept = [e for e in entries if not held & set(e["anchors"])]
    dropped = [e for e in entries if held & set(e["anchors"])]
    old_parts = [p for e in dropped for p in e.get("parts", ())]
    absorbed = {a for p in old_parts for a in p["anchors"]}
    skip = [p["row"] for p in old_parts]
    head, others = chosen[0], chosen[1:]
    head_anchors = [a for a in head.anchors or () if a not in absorbed]
    parts = [
        *old_parts,
        *(
            {
                **rows.hand_part(r, skip),
                "anchors": [a for a in r.anchors or () if a not in absorbed],
            }
            for r in others
        ),
    ]
    anchors = list(
        dict.fromkeys([*head_anchors, *(a for p in parts for a in p["anchors"])])
    )
    if len(anchors) < 2:
        return False
    if len(kept) >= MAX_GROUPS:
        raise ValueError("too_many")
    brought = [
        frame
        for part in parts
        for claim in part["claims"]
        if claim["field"] == "position"
        for frame in placement.frames_of(claim["value"])
    ]
    own = placement.frames_of((head.cells.get("position") or {}).get("value"))
    distinct = {json.dumps(f, sort_keys=True) for f in (*own, *brought)}
    gathered = bool(brought) and len(distinct) >= 2
    rows.set_options(
        run,
        groups=[
            *kept,
            {
                "anchors": anchors,
                "head": head_anchors,
                "parts": parts,
                **({"positions_gathered": True} if gathered else {}),
                "replaced": [
                    {k: v for k, v in e.items() if k != "replaced"} for e in dropped
                ],
            },
        ],
    )
    return True


def _separated(run, value):
    """Undo the grouping of the row ``value["row"]``: a hand grouping is dropped and the groupings it replaced come back (it is kept in ``options["unjoined"]`` until the next build gives every row back its files and typed values), a folder acquisition is added to ``options["splits"]``; ``False`` for a malformed value, ``ValueError`` ``group_written``, ``group_not_separable`` (a row that is no grouping) or ``too_many``."""
    chosen = _group_rows(
        run, [value.get("row")] if isinstance(value, dict) else None, 1
    )
    if chosen is None:
        return False
    (row,) = chosen
    if row.state in rows.FIXED_STATES:
        raise ValueError("group_written")
    by = (run.options.get("grouped") or {}).get(str(row.id))
    held = set(row.anchors or ())
    if by == "hand":
        entries = targets.anchor_sets(run.options.get("groups"), 2)
        undone = [e for e in entries if held & set(e["anchors"])]
        rows.set_options(
            run,
            groups=[
                *(e for e in entries if not held & set(e["anchors"])),
                *(r for e in undone for r in e.get("replaced", ())),
            ][:MAX_GROUPS],
            unjoined=[{k: v for k, v in e.items() if k != "replaced"} for e in undone],
        )
    elif by == "folder":
        splits = targets.anchor_sets(run.options.get("splits"), 1)
        if len(splits) >= MAX_GROUPS:
            raise ValueError("too_many")
        mine = [a for a in row.anchors if a.startswith("item:")]
        rows.set_options(run, splits=[*splits, {"anchors": mine}])
    else:
        raise ValueError("group_not_separable")
    return True


def _forget_group(run, key):
    """Drop the groupings and separations that meet the row *key* (a row id of the run); ``False`` when no such row."""
    chosen = _group_rows(run, [key], 1)
    if chosen is None:
        return False
    held = set(chosen[0].anchors or ())
    rows.set_options(
        run,
        groups=[
            e
            for e in targets.anchor_sets(run.options.get("groups"), 2)
            if not held & set(e["anchors"])
        ],
        splits=[
            e
            for e in targets.anchor_sets(run.options.get("splits"), 1)
            if not held & set(e["anchors"])
        ],
    )
    return True


def _without_word(options, word):
    """The ``excluded_words`` key of *options* without *word*, whatever its case."""
    gone = fold(str(word).strip())
    return {
        "excluded_words": [
            w for w in options.get("excluded_words", ()) if fold(w.strip()) != gone
        ]
    }


def _answered(run):
    """``{(kind, key): {"value", "from"}}`` of the notices of the last build the person already answered: ``from`` is ``campaign`` or ``settings``."""
    found = {}
    for item in run.options.get("to_decide", ()):
        setting = ANSWER_SETTINGS.get(item["kind"])
        if setting is None:
            continue
        for key in _answer_keys(item["kind"], item["key"]):
            value, origin = settings_store.origin(run, setting, key)
            if origin:
                found[(item["kind"], item["key"])] = {"value": value, "from": origin}
                break
    return found


def _is_genre(run, key):
    """Whether the build asks about *key* as a genre (``detail.field == "genre"``)."""
    return any(
        d["kind"] == "unknown_word"
        and d["key"] == key
        and d["detail"].get("field") == "genre"
        for d in run.options.get("to_decide", ())
    )


def _pending(run, kind, key):
    """The notice of *kind* and *key* the last build left to decide, or ``None``."""
    return next(
        (
            d
            for d in run.options.get("to_decide", ())
            if d["kind"] == kind and d["key"] == key
        ),
        None,
    )


def _other_object_after(current, action, ids):
    """``{"keep": [...], "set_aside": [...]}`` with *ids* moved to the *action* list."""
    current = current if isinstance(current, dict) else {}
    other = "set_aside" if action == "keep" else "keep"
    chosen = list(dict.fromkeys([*current.get(action, ()), *ids]))
    rest = [i for i in current.get(other, ()) if i not in ids]
    return {action: chosen, other: rest}


def _decide(run, user, kind, key, action, value, remember=False):
    """Apply one decision; returns ``False`` when the kind or action is unknown.

    A genre is mapped to ``{"kind", "family"}``, any other word to a family.
    ``ValueError("bad_value")`` for a technique, component or table header value
    that does not fit, ``ValueError("too_many")`` past a bound of the campaign.
    """
    text = value if isinstance(value, str) else None
    if kind == "naming_rule" and action == "confirm":
        rows.set_options(run, lambda o: {"naming_rule_confirmed": True})
    elif (
        kind == "other_object"
        and key == "files"
        and action in rows.OTHER_OBJECT_CHOICES
    ):
        notice = _pending(run, kind, key)
        if notice is None:
            return False
        ids = [str(i) for i in notice["detail"].get("items", ())]
        rows.set_options(
            run,
            lambda o: {
                "other_object": _other_object_after(o.get("other_object"), action, ids)
            },
        )
    elif kind == "same_name" and key == "files" and action in rows.SAME_NAME_CHOICES:
        if _pending(run, kind, key) is None:
            return False
        rows.set_options(run, lambda o: {"same_name": action})
    elif kind == "table_header" and action == "set":
        update = _header_line(run, key, value)
        rows.set_options(run, lambda o: update)
    elif kind == "unknown_column" and action == "map" and text in FIELDS:
        return _answer(run, user, "column", key, text, remember)
    elif kind == "unknown_column" and action == "ignore":
        return _answer(run, user, "column", key, IGNORED, remember)
    elif kind == "unknown_word" and action == "map" and _is_genre(run, key):
        if _genre_value(value) is None:
            return False
        return _answer(run, user, "word", f"{rows.GENRE_PREFIX}{key}", value, remember)
    elif kind == "unknown_word" and action == "map" and text in decisions.FAMILIES:
        return _answer(run, user, "word", key, text, remember)
    elif kind == "unknown_word" and action == "exclude":
        rows.set_options(run, lambda o: _add_word(o, key))
    elif kind == "conflict" and action == "keep" and key in FIELDS and text in SOURCES:
        return _answer(run, user, "priority", key, _priority_after(key, text), remember)
    elif kind == "group" and action == "join":
        return _joined(run, value)
    elif kind == "group" and action == "separate":
        return _separated(run, value)
    elif kind == "ambiguous_pair" and action in ("join", "separate"):
        entry = {"action": action, "value": text if action == "join" else None}
        rows.set_options(run, lambda o: _add_pair(o, key, entry))
    elif kind == "technique" and action == "choose" and key in decisions.FAMILIES:
        if text not in targets.items_of("technique"):
            raise ValueError("bad_value")
        rows.set_options(
            run, lambda o: {"techniques": {**o.get("techniques", {}), key: text}}
        )
        if remember:
            settings_store.remember(user, "technique", key, text)
    elif kind == "component" and action in ("existing", "create", "document"):
        group = rows.component_groups(run).get(key)
        if _pending(run, kind, key) is None and group is None:
            return False
        if group and group["fixed"]:
            raise ValueError("busy")
        entry = _component_entry(run, action, value)
        rows.set_options(
            run, lambda o: {"components": {**o.get("components", {}), key: entry}}
        )
    else:
        return False
    return True


class BatchDecisionsView(BatchBase):
    """``POST {kind, key, action, value?, remember?}``: one decision, then the new to-decide list.

    ``POST {kind, key, forget: true}`` removes this campaign's answer to that
    notice (``unknown_column``, ``unknown_word``, ``conflict``, or the setting
    kind ``column``, ``word``, ``priority``; a ``technique`` choice, the
    ``same_name`` choice and the ``naming_rule`` confirmation too: their
    question comes back) and rebuilds the rows; the person's settings are not touched (400 for a kind
    that holds no answer).

    ``naming_rule``/``confirm``; ``other_object``/``keep`` (the files the
    pending notice lists are read as rows) or ``set_aside`` (they stay out):
    each needs the pending notice and records its files in
    ``options["other_object"]`` (``{"keep": [item ids], "set_aside": [...]}``),
    so files deposited later are announced again; ``same_name``/``join`` (the
    files of one name in several folders are one measurement) or ``separate``
    (one per folder), recorded in ``options["same_name"]`` and also needing its
    pending notice;
    ``table_header``/``set`` (key: a table's item id, or its file name when no other
    table has it, value: the sheet line,
    1 to ``TABLE_HEADER_MAX_LINE``, that is its header, in
    ``options["table_headers"]``);
    ``unknown_column``/``map`` (a field) or ``ignore``; ``unknown_word``/``map``
    (a family) or ``exclude``;
    ``conflict``/``keep`` (a source, put right after ``existing`` and ``typed``
    for that field);
    ``group``/``join`` (value ``{rows: [row ids]}``, at least two, none written,
    none typed, of one analysis type, at most one stored analysis: the head is
    the first id sent; recorded as a set of anchors in ``options["groups"]``,
    with the head's anchors, what the other rows held and the groupings it
    replaced) and ``group``/``separate`` (value ``{row: id}``: a hand grouping
    is dropped, the groupings it replaced come back and it goes to
    ``options["unjoined"]`` until the next build; a folder acquisition goes to
    ``options["splits"]``); refused with 409 ``group_written`` (a row is
    written) or 400 ``group_typed``, ``group_kinds``, ``group_analyses``,
    ``group_not_separable``, ``too_many``; a field ``type`` typed on a stored
    analysis is refused with 400 ``type_stored`` by the row routes;
    ``forget`` with ``kind: "group"`` and a row id as key drops the
    groupings and separations that row meets;
    ``ambiguous_pair``/``join`` or ``separate`` (recorded in
    ``options["pairs"]``, not applied to the merge);
    ``technique``/``choose`` (value: an item of the technique list,
    ``options["techniques"]``);
    ``component``/``existing`` (value: a Component of the Document),
    ``create`` (value: ``{name: {en, fr}, type, colour}``) or ``document``,
    each needing its pending notice or, to change it, a decided group (a row to
    create names it) none of whose rows is written (409 ``busy`` otherwise);
    in ``options["components"]``. ``map``,
    ``ignore``, ``keep`` and ``choose`` answer for this campaign (the
    answer is kept in ``options["answers"]``, ``{kind: {folded key: value}}``,
    ``technique`` in ``options["techniques"]``); with ``remember: true`` (a
    bool, ``false`` by default) a column, word or priority answer is stored in
    the person's settings only, and replaces this campaign's own answer for
    that key (a ``technique`` choice, which has no setting that applies, is
    kept on the campaign and also remembered). A run in ``review`` rebuilds
    its rows after the decision. Each item of the answer that the person
    answered carries ``answered: {value, from: "campaign" | "settings"}``.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        kind, key, action = (
            (data or {}).get("kind"),
            (data or {}).get("key"),
            (data or {}).get("action"),
        )
        value = (data or {}).get("value")
        remember = (data or {}).get("remember", False)
        forget = (data or {}).get("forget", False)
        if kind == "group" and key is None:
            key = (
                str(value["row"])
                if forget is True and isinstance(value, dict) and value.get("row")
                else ""
            )
        if (
            not (isinstance(kind, str) and kind and isinstance(key, str))
            or not (key or kind == "group")
            or not (isinstance(action, str) and action or forget is True)
            or len(key) > DECISION_KEY_MAX
            or (value is not None and not isinstance(value, (str, dict)))
            or not isinstance(remember, bool)
            or not isinstance(forget, bool)
        ):
            return _error("bad_request", 400, run.language)
        try:
            with transaction.atomic():
                try:
                    locked = rows.editable_run(run.pk)
                except ValueError:
                    return self.busy(run)
                run.options = locked.options
                try:
                    decided = (
                        _forget(run, kind, key)
                        if forget
                        else _decide(
                            run, request.user, kind, key, action, value, remember
                        )
                    )
                except ValueError as refused:
                    if str(refused) == "busy":
                        return self.busy(run)
                    if str(refused) == "group_written":
                        return _error("group_written", 409, run.language)
                    if str(refused) not in (
                        "bad_value",
                        "too_many",
                        "group_kinds",
                        "group_analyses",
                        "group_typed",
                        "group_not_separable",
                    ):
                        raise
                    return _error(str(refused), 400, run.language)
                if not decided:
                    return _error("bad_request", 400, run.language)
                rows.touch(run)
                run.refresh_from_db(fields=["options", "state"])
                if run.state == "review":
                    rows.build_rows(run)
        except OSError:
            return self.storage_unavailable(run)
        return _json(
            {
                "items": _to_decide(run, _reader_language(request, run)),
                "decided": _decided(run),
            }
        )


class TechniquesView(BatchBase):
    """``GET ?family=``: ``{items: [{id, labels: {language: label}}]}``, the technique items that family may stand for, main techniques first (``targets.ordered_techniques``, labels sorted in the language of ``?lang=``, else of the request; 400 for an unknown family).

    Without ``family``: every item of the technique list in that order, each
    with its ``family`` (``null`` when it has no XY preset).
    """

    def get(self, request):
        asked = request.GET.get("lang")
        language = (
            asked
            if asked in {code for code, _ in settings.LANGUAGES}
            else translation.get_language() or settings.LANGUAGE_CODE
        )
        family = request.GET.get("family")
        if family is None:
            return _json({"items": targets.technique_items(language)})
        if family not in decisions.FAMILIES:
            return _error("bad_request", 400)
        return _json({"items": targets.technique_candidates(family, language)})


class BatchTablesView(BatchBase):
    """``GET``: ``{tables: [{item, name, error?, header_line, lines, line_numbers, columns, recognised, total}]}``, the deposited tables as the build reads them.

    Each table is read from its staged file by ``sources.table.read`` with the
    run's chosen header lines and the person's column settings, the same call
    the build makes, and shown by ``table.summary``. A table that cannot be
    read has an ``error`` code and no lines. Any run state; 503
    ``storage_unavailable`` when the staging cannot be read.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        known = settings_store.for_run(run, "column")
        listed = []
        removed = {str(i) for i in run.options.get("removed_sources") or ()}
        items = run.items.filter(nature="table", state__in=("prepared", "failed"))
        for item in items.order_by("relative_dir", "source_name", "id"):
            if str(item.pk) in removed:
                continue
            entry = {"item": str(item.pk), "name": item.source_name}
            try:
                if item.state == "failed":
                    raise ValueError(item.error)
                data = staging.read(run.id, item.staged_name)
                found, mapping = table.read(
                    data, item.source_name, known, rows.table_header(run.options, item)
                )
                entry.update(table.summary(found, mapping))
            except FileNotFoundError:
                entry.update(_unread("staged_missing"))
            except OSError:
                return self.storage_unavailable(run)
            except Exception as error:
                entry.update(_unread(rows.failure_of(error)))
            listed.append(entry)
        return _json({"tables": listed})


def _unread(reason):
    return {
        "error": reason,
        "header_line": None,
        "line_numbers": [],
        "lines": [],
        "columns": [],
        "recognised": 0,
        "total": 0,
    }


class BatchTargetsView(BatchBase):
    """``GET``: what the campaign may point its rows at, in the run's language.

    ``{components: [{id, name}], samples: [{id, name}], component_types:
    [{id, labels}], colours: [{id, labels}]}``: the Components of the run's
    Document and the Samples taken from it or from them that the user reads
    (``catalogue.readable_rows``, ``plan.document_samples``), named by one
    descriptor read, then the two lists a new Component is chosen from
    (``targets.items_of``). Any run state.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        user, document = request.user, str(run.document_id)
        stored = catalogue.document_components(document)
        with resource_permission_memo(user):
            parts = catalogue.readable_rows(user, stored) if stored else {}
            samples = plan.document_samples(user, document, stored)
        names = names_of([*parts, *samples], readable_nodegroup_ids(user))

        def listed(ids):
            return sorted(
                (
                    {
                        "id": str(i),
                        "name": lang.text_in(names.get(str(i), {}), run.language),
                    }
                    for i in ids
                ),
                key=lambda entry: (entry["name"].casefold(), entry["id"]),
            )

        return _json(
            {
                "components": listed(parts),
                "samples": listed(samples),
                "component_types": targets.labelled(targets.items_of("comp_type")),
                "colours": targets.labelled(targets.items_of("comp_colour")),
            }
        )


class BatchFieldsView(BatchBase):
    """``GET``: ``{field: {graphids}}`` for ``project``, ``operators``, ``place``, ``instrument``, ``component`` and ``sample``, the models each picker of the campaign offers (``targets.field_graphs``), and ``workflows``: the slugs of the workflow plugins the caller may view (``utils.workflows.viewable_workflow_slugs``), what the screens may link to.

    It also carries what the screens state about the server's own bounds and
    vocabularies: ``image_max_bytes`` (a lone image), ``image_suffixes`` and
    ``manifest_suffixes`` (with the dot), ``closeup`` (``formats``: the
    upper-case names of the macro/micro card's formats, ``suffixes``,
    ``max_bytes``), ``bulk_max``, ``decision_key_max``, ``staging_days``,
    ``families`` (``{family: {language: word}}``) and ``languages``.
    """

    def get(self, request):
        found = closeups.limits()
        return _json(
            {
                **targets.field_graphs(),
                "workflows": viewable_workflow_slugs(request.user),
                "image_max_bytes": settings.ANALYSIS_IMAGE_MAX_BYTES,
                "image_suffixes": list(image_suffixes()),
                "manifest_suffixes": list(MANIFEST_SUFFIXES),
                "closeup": {
                    "formats": closeups.formats(found),
                    "suffixes": list(found.suffixes),
                    "max_bytes": found.max_bytes,
                },
                "bulk_max": MAX_BULK_ROWS,
                "decision_key_max": DECISION_KEY_MAX,
                "staging_days": settings.MEASUREMENT_STAGING_DAYS,
                "families": decisions.family_words(),
                "languages": lang.languages(),
            }
        )


class BatchSettingsView(BatchBase):
    """``GET``: the caller's remembered choices, ``{column, word, priority}``."""

    def get(self, request):
        return _json({k: settings_store.load(request.user, k) for k in SETTING_KINDS})


class BatchSettingView(BatchBase):
    """``DELETE``: forget one remembered choice (204; 400 for an unknown kind)."""

    def delete(self, request, kind, key):
        if kind not in SETTING_KINDS:
            return _error("bad_request", 400)
        settings_store.forget(request.user, kind, key)
        response = HttpResponse(status=204)
        response["Cache-Control"] = "private, no-store"
        return response
