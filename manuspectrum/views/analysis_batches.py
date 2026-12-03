"""Analyses-batch API: runs, campaign options, deposits, rows and decisions.

Back-office endpoints for Resource Editors, below the language boundary. A run
of kind ``analyses`` is visible only to its creator (a bodyless 404 otherwise,
also for a run of kind ``files``). Errors are ``{"error": code}`` as in the
measurement API (``views/measurement_files``, whose helpers are shared); a
write while the run is not ``collecting`` or ``review`` is 409 ``busy``.
Nothing here writes an Arches resource.
"""

import datetime
import logging
import re
import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.http import HttpResponse, HttpResponseNotFound
from django.utils import timezone, translation
from django.utils.translation import gettext

from arches.app.utils.permission_backend import user_is_resource_reviewer

from manuspectrum.analysis_batches import intake as batch_intake
from manuspectrum.analysis_batches import plan, rows, settings_store, targets
from manuspectrum.analysis_batches import publish as batch_publish
from manuspectrum.analysis_batches import undo as batch_undo
from manuspectrum.analysis_batches import writer as batch_writer
from manuspectrum.analysis_batches.sources.table import IGNORED
from manuspectrum.constants import measurement_files as measurement_constants
from manuspectrum.constants.analysis_batches import (
    DEFAULT_PRIORITY,
    ERROR_LABELS,
    FIELD_PRIORITY,
    FIELDS,
    MAX_EXCLUDED_WORDS,
    MAX_PAIRS,
    PLAN_BLOCKERS,
    PLAN_WARNINGS,
    REFUSAL_LABELS,
    ROW_ERROR_LABELS,
    RUN_KIND,
    SETTING_KINDS,
    SOURCES,
)
from manuspectrum.measurement_files import catalogue, decisions, intake
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.catalogue import fold
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from manuspectrum.views import measurement_files as measurement_views
from manuspectrum.views.measurement_files import (
    RunBase,
    _json,
    _refusal_label,
    _uuid,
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
)
REBUILDING_KEYS = ("date_start", "date_end", "include_existing")
DECISION_KEY_MAX = 200
SETTING_KEY_MAX = 200
_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _label(reason):
    """The sentence of *reason* in the active language: the analyses tables, then the measurement ones."""
    for table in (ERROR_LABELS, REFUSAL_LABELS):
        if reason in table:
            return gettext(table[reason])
    return _refusal_label(reason)


def _error(reason, status, language=None):
    """``{"error": code, "message": text}``; the text is in *language* (a run's), else the request's."""
    if language is None:
        message = _label(reason)
    else:
        with translation.override(language):
            message = _label(reason)
    return _json({"error": reason, "message": message}, status)


def _rejections(rejected, language):
    with translation.override(language):
        return [
            {"name": r.name, "reason": r.reason, "label": _label(r.reason)}
            for r in rejected
        ]


def _body(request):
    """The JSON object of the request, or ``None`` (unreadable, too deeply nested, not an object)."""
    try:
        return measurement_views._body(request)
    except RecursionError:
        return None


def _day(value):
    """The ISO day *value* is, or ``None`` when it is no ``YYYY-MM-DD`` string."""
    if not isinstance(value, str) or not _ISO_DAY.fullmatch(value):
        return None
    try:
        return datetime.date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def clean_options(data):
    """The campaign options of *data* checked and normalised, or ``None`` when one is invalid.

    Keys outside ``OPTION_KEYS`` and values of another type are refused.
    """
    if not isinstance(data, dict) or not set(data) <= set(OPTION_KEYS):
        return None
    cleaned = {}
    for key, value in data.items():
        if key in ("date_start", "date_end"):
            day = None if value is None else _day(value)
            if value is not None and day is None:
                return None
            cleaned[key] = day
        elif key == "operators":
            ids = (
                [_uuid(v) if isinstance(v, str) else None for v in value]
                if isinstance(value, list)
                else [None]
            )
            if None in ids:
                return None
            cleaned[key] = [str(i) for i in ids]
        elif key == "place":
            if value is not None and not (isinstance(value, str) and _uuid(value)):
                return None
            cleaned[key] = str(_uuid(value)) if value else None
        elif key == "instruments":
            if not isinstance(value, dict) or not all(
                family in decisions.FAMILIES and isinstance(found, str) and _uuid(found)
                for family, found in value.items()
            ):
                return None
            cleaned[key] = {f: str(_uuid(i)) for f, i in value.items()}
        else:
            if not isinstance(value, bool):
                return None
            cleaned[key] = value
    return cleaned


def _span_valid(options):
    start, end = options.get("date_start"), options.get("date_end")
    return not (start and end and end < start)


def _build_failure(run):
    """``(reason, label)`` of the last failed build, ``("", None)`` after a good one."""
    reason = run.options.get("build_failed") or ""
    if not reason:
        return "", None
    with translation.override(run.language):
        return reason, _label(f"build_{reason}")


def _write_progress(run):
    """``(rows: {state: count}, phase)`` of the write: ``"rows"`` while a row is ready, ``"files"`` once none is, ``None`` unless the run is ``writing``."""
    counts = dict(
        AnalysisRow.objects.filter(run=run)
        .values_list("state")
        .annotate(total=Count("pk"))
        .order_by()
    )
    if run.state != "writing":
        return counts, None
    return counts, "rows" if counts.get("ready") else "files"


def _publishable(run):
    """``{"drafts": n, "can_publish": bool}`` of a written run: its resources still in Draft, and whether its creator is a reviewer."""
    return {
        "drafts": len(batch_publish.drafts(run)),
        "can_publish": user_is_resource_reviewer(run.user),
    }


def _run(run):
    reason, label = _build_failure(run)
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
        return {"code": row.error, "label": gettext(msgid)}


def _row(row, items, claims=False, language=None):
    return {
        "id": str(row.id),
        "position": row.position,
        "key": row.key,
        "kind": row.kind,
        "origin": row.origin,
        "state": row.state,
        "error": _row_error(row, language),
        "analysis_id": str(row.analysis_id) if row.analysis_id else None,
        "cells": {f: _cell(c, claims) for f, c in row.cells.items()},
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


def _items_by_row(run, row_ids=None):
    found = {}
    query = MeasurementItem.objects.filter(run=run, row__isnull=False)
    if row_ids is not None:
        query = query.filter(row_id__in=row_ids)
    for item in query.order_by("source_name", "id"):
        found.setdefault(item.row_id, []).append(item)
    return found


def _to_decide(run):
    return [
        {"kind": d.kind, "key": d.key, "rows": list(d.rows), "detail": d.detail}
        for d in rows.to_decide(run)
    ]


class BatchBase(RunBase):
    def own_run(self, request, run_id):
        run = MeasurementRun.objects.filter(
            pk=run_id, user=request.user, kind=RUN_KIND
        ).first()
        if run is not None:
            run.user = request.user
        return run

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
    A repeated ``workflow_id`` answers the stored run, whatever the body
    names.
    """

    def post(self, request):
        data = _body(request)
        if data is None:
            return _error("bad_request", 400)
        workflow_id = _uuid(data.get("workflow_id"))
        document_id = _uuid(data.get("document_id"))
        project_raw = data.get("project_id")
        project_id = _uuid(project_raw) if project_raw else None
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
            return _json({"run": _run(existing)})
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


class BatchView(BatchBase):
    """State, options, counts per nature, rows ``{total, ready}`` and the number of decisions pending."""

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        intake.resume_if_stalled(run)
        run.refresh_from_db()
        states = list(
            AnalysisRow.objects.filter(run=run).values_list("state", flat=True)
        )
        return _json(
            {
                "run": _run(run),
                "counts": batch_intake.counts(run),
                "rows": {"total": len(states), "ready": states.count("ready")},
                "to_decide": len(run.options.get("to_decide", ())),
            }
        )


class BatchOptionsView(BatchBase):
    """``PATCH``: the campaign options, merged into the run's.

    Allowed keys ``OPTION_KEYS``. A change of ``date_start``, ``date_end`` or
    ``include_existing`` on a run in ``review`` rebuilds its rows.
    """

    def patch(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        cleaned = clean_options(_body(request))
        if cleaned is None:
            return _error("bad_request", 400, run.language)
        if "instruments" in cleaned:
            cleaned["instruments"] = targets.usable_instruments(
                request.user, cleaned["instruments"]
            )
        try:
            with transaction.atomic():
                locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
                if locked.state not in EDITABLE_STATES:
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
        return _json({"run": _run(run)})


class BatchFilesView(BatchBase):
    """``POST``: deposit files (multipart ``files``, ``paths``) or one ZIP into a ``collecting`` or ``review`` run.

    Same bounds as the measurement upload: ``Content-Length`` against
    ``MEASUREMENT_MAX_REQUEST_BYTES`` (``MEASUREMENT_MAX_ZIP_BYTES`` for a
    ``?zip=1`` request) before the body is read, one ZIP part alone. A file
    added in ``review`` is taken by the next ``prepare``.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        length = request.META.get("CONTENT_LENGTH")
        try:
            length = int(length) if length else 0
        except ValueError:
            length = 0
        cap = (
            settings.MEASUREMENT_MAX_ZIP_BYTES
            if request.GET.get("zip") == "1"
            else settings.MEASUREMENT_MAX_REQUEST_BYTES
        )
        if length > cap:
            return _error("request_too_large", 413, run.language)
        if not intake.accepts_files(run):
            return self.busy(run)
        files = request.FILES.getlist("files")
        if not files:
            return _error("no_files", 400, run.language)
        if len(files) > settings.MEASUREMENT_MAX_REQUEST_FILES:
            return _error("too_many_files", 400, run.language)
        paths = request.POST.getlist("paths")
        if len(paths) not in (0, len(files)):
            return _error("paths_mismatch", 400, run.language)
        alone_zip = len(files) == 1 and files[0].name.lower().endswith(".zip")
        if length > settings.MEASUREMENT_MAX_REQUEST_BYTES and not alone_zip:
            return _error("request_too_large", 413, run.language)
        accepted, rejected = [], []
        for number, upload in enumerate(files):
            if upload.name.lower().endswith(".zip"):
                if len(files) > 1:
                    rejected.append(intake.Rejection(upload.name, "zip_alone"))
                    continue
                try:
                    items, refused = batch_intake.expand(run, upload)
                except intake.ZipRefused as refusal:
                    return _error(f"zip_{refusal.reason}", 400, run.language)
                accepted.extend(items)
                rejected.extend(refused)
                continue
            result = batch_intake.accept(
                run,
                upload.name,
                paths[number] if paths else "",
                upload,
                declared_size=upload.size,
            )
            (rejected if isinstance(result, intake.Rejection) else accepted).append(
                result
            )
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
        """Every file of the run, in a row or not, ordered and paged like the measurement review.

        The files are the run's items by folder, name and id, then the
        documents set aside at deposit (``options["set_aside"]``: named, never
        staged, so without an id). ``converted`` is true for a file read from
        a raw instrument format into a CSV, false for a CSV the lab deposited;
        ``cause`` is what holds the file back (``{"code", "label"}``, the label
        in the run's language) or ``null``. Allowed in any state.
        """
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        try:
            page = max(int(request.GET.get("page", 1)), 1)
        except ValueError:
            return _error("bad_request", 400, run.language)
        found = run.items.order_by("relative_dir", "source_name", "id")
        kept = found.count()
        documents = list(run.options.get("set_aside", []))
        total = kept + len(documents)
        start = (page - 1) * FILES_PER_PAGE
        shown = []
        if start < kept:
            with translation.override(run.language):
                shown = [_file(i) for i in found[start : start + FILES_PER_PAGE]]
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


def _document(name):
    return {
        "id": None,
        "name": name,
        "folder": "",
        "nature": "document",
        "outcome": "not_measure",
        "reason": "document_set_aside",
        "row": None,
        "state": "refused",
        "decision": "aside",
        "cause": None,
        "display": "none",
        "converted": False,
    }


def _cause(code):
    """``{"code", "label"}`` of the cause that holds a file back (the label in the active language), or ``None``."""
    if not code:
        return None
    table = measurement_constants.CAUSES
    return {"code": code, "label": gettext(table[code]) if code in table else ""}


def _file(item):
    return {
        "id": str(item.id),
        "name": item.source_name,
        "folder": item.relative_dir,
        "nature": item.nature,
        "outcome": item.outcome,
        "reason": item.reason,
        "row": str(item.row_id) if item.row_id else None,
        "state": item.state,
        "decision": item.decision,
        "cause": _cause(item.cause),
        "display": item.display_source,
        "converted": item.outcome == "csv"
        and not item.source_name.lower().endswith(".csv"),
    }


class BatchFileDecisionsView(BatchBase):
    """``POST {items, action, config?}``: one decision on deposited files of a run in ``review``.

    ``raw_only``, ``display`` (with ``config``), ``aside``, ``restore`` and
    ``add`` are the review's ``raw_only``, ``apply_display``, ``set_aside``,
    ``restore_proposal`` and ``add_anyway`` (a file the Analysis already holds
    is written only once the person has said ``add``) (``measurement_files.decisions.apply_action``, which
    holds their rules). A file of another run is a bodyless 404. The answer is
    ``{"changed", "skipped"}``.

    The answer « add » is also kept on the run, in ``options["added_files"]``
    (a list of item ids, all items of this run): ``add`` records the items
    left ``ready`` with the cause ``already_provided``, ``aside`` and
    ``restore`` forget the items they name. The writer's hand-over reads that
    list, so the answer outlives a row that fails and is retried
    (``writer._hand_files``).
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = _body(request)
        if data is None:
            return _error("bad_request", 400, run.language)
        action = FILE_ACTIONS.get(data.get("action"))
        if action is None:
            return _error("bad_action", 400, run.language)
        if run.state != "review":
            return self.busy(run)
        params = {"config_id": data.get("config")} if action == "apply_display" else {}
        try:
            result = decisions.apply_action(run.pk, action, data.get("items"), params)
        except decisions.ActionError as refused:
            if refused.reason == "unknown_item":
                return HttpResponseNotFound()
            return _error(refused.reason, refused.status, run.language)
        _remember_added(run, action, data["items"])
        return _json(
            {
                "changed": result["changed"],
                "skipped": _skipped_files(run, result["skipped"]),
            }
        )


def _remember_added(run, action, item_ids):
    """Keep ``options["added_files"]`` in step with the answer just applied to *item_ids* (items of *run*, already checked by ``apply_action``)."""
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
        return {
            "added_files": sorted(
                kept | named if action == "add_anyway" else kept - named
            )
        }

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

    ``?row=<id>&claims=1`` returns that row alone with every claim of its
    cells (404 for a row of another run). ``POST {kind?}`` adds a typed row.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        claims = request.GET.get("claims") == "1"
        query = AnalysisRow.objects.filter(run=run).order_by("position")
        if request.GET.get("row"):
            row_id = _uuid(request.GET["row"])
            query = query.filter(pk=row_id) if row_id else query.none()
            found = list(query)
            if not found:
                return HttpResponseNotFound()
        else:
            found = list(query)
        items = _items_by_row(run, [r.id for r in found])
        return _json(
            {
                "rows": [
                    _row(r, items.get(r.id, ()), claims, run.language) for r in found
                ]
            }
        )

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = _body(request)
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
        return _json({"row": _row(row, (), language=run.language)}, 201)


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
        data = _body(request)
        if (
            data is None
            or not isinstance(data.get("field"), str)
            or "value" not in data
        ):
            return _error("bad_request", 400, run.language)
        try:
            rows.set_cell(row, data["field"], data["value"])
        except AnalysisRow.DoesNotExist:
            return HttpResponseNotFound()
        except ValueError as refused:
            if str(refused) == "busy":
                return self.busy(run)
            return _error(str(refused), 400, run.language)
        items = _items_by_row(run, [row.id]).get(row.id, ())
        return _json({"row": _row(row, items, language=run.language)})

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


class BatchToDecideView(BatchBase):
    """``GET``: what the last build left to decide, ``{items: [{kind, key, rows, detail}]}``."""

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        return _json({"items": _to_decide(run)})


def _unique(found):
    return list(dict.fromkeys(found))


def _planned_row(found):
    return {
        "row": found.row_id,
        "analysis_id": found.analysis_id,
        "action": found.action,
        "blockers": found.blockers,
        "differences": found.differences,
        "warnings": found.warnings,
        "creates": _unique(op.model for op in found.ops if op.kind == "resource"),
        "tiles": _unique(op.role for op in found.ops if op.kind != "resource"),
    }


class BatchPlanView(BatchBase):
    """``GET``: the dry run, what the campaign would create, complete, leave alone or refuse.

    ``{counts, warnings, rows: [{row, analysis_id, action, blockers,
    differences, warnings, creates, tiles}], labels: {blockers, warnings}}``;
    the labels are the sentences of the codes the answer holds, in the run's
    language. Only while the run is in review (409 ``busy`` otherwise).
    Nothing is written and no image description is requested: a position whose
    image has no kept read is counted in ``zones_unchecked``.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state != "review":
            return self.busy(run)
        try:
            result = plan.plan_run(run)
        except PermissionDenied:
            return _error("document_unavailable", 404, run.language)
        rows = [_planned_row(found) for found in result.rows]
        blockers = _unique(code for r in rows for code in r["blockers"])
        warnings = _unique(
            [code for r in rows for code in r["warnings"]]
            + [w["code"] for w in result.warnings]
        )
        with translation.override(run.language):
            labels = {
                "blockers": {c: gettext(PLAN_BLOCKERS[c]) for c in blockers},
                "warnings": {c: gettext(PLAN_WARNINGS[c]) for c in warnings},
            }
        return _json(
            {
                "counts": result.counts,
                "warnings": result.warnings,
                "rows": rows,
                "labels": labels,
            }
        )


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
    is the plan's, with no network.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state != "review":
            return self.busy(run)
        try:
            result = plan.plan_run(run)
        except PermissionDenied:
            return _error("document_unavailable", 404, run.language)
        if not (_ready_to_write(run, result) or _written_rows(run)):
            return _error("nothing_to_write", 409, run.language)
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
            transaction.on_commit(
                lambda: intake.send(intake.ANALYSIS_WRITE_TASK, run.id)
            )
        run.refresh_from_db()
        return _json(_run(run), 202)


class BatchStopView(BatchBase):
    """``POST``: ask a writing run to stop after the row it is on (409 ``run_not_writing`` otherwise)."""

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        stopped = MeasurementRun.objects.filter(pk=run.pk, state="writing").update(
            stop_requested=True, updated_at=timezone.now()
        )
        if not stopped:
            return _error("run_not_writing", 409, run.language)
        return _json({"state": "writing", "stop_requested": True}, 202)


class BatchRetryView(BatchBase):
    """``POST``: put the rows and files the writer failed back and write again.

    Rows ``failed`` with a writer error go back to ``ready``, files as the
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
            files_back = locked.items.filter(
                state="failed", error__in=files_writer.WRITE_ERRORS
            ).update(
                state="prepared",
                decision="ready",
                error="",
                claimed_at=None,
                attempts=0,
                touched_at=now,
            )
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
    ``written`` row, goes to ``undoing`` and the task does the rest (202, the
    run; the rows not written stay as they are); any other state but
    ``undoing`` and ``undone`` is 409 ``busy``. A run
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
            if locked.state != "written" and not (
                locked.state == "review" and _written_rows(locked)
            ):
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


class BatchReportView(BatchBase):
    """``GET``: the report of the campaign.

    ``undoing`` and ``undone``: what the undo removed and what it kept, each
    with its reason (``undo.report``); ``written``: what the write did; 409
    ``busy`` in any other state.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state in ("undoing", "undone"):
            return _json({"state": run.state, "report": batch_undo.report(run)})
        if run.state == "written":
            return _json({"state": run.state, "report": plan.journal_counts(run)})
        return self.busy(run)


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
    ``{"name": {"en", "fr"}, "type", "colour"}`` with both languages, a type of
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
        or set(name) != {"en", "fr"}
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
        "name": {lang: name[lang].strip() for lang in ("en", "fr")},
        "type": value["type"],
        "colour": colour,
    }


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


def _remember(user, kind, key, value):
    """Store a setting; ``False`` when its folded key would not fit the column."""
    if len(fold(str(key).strip())) > SETTING_KEY_MAX:
        return False
    settings_store.remember(user, kind, key, value)
    return True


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


def _decide(run, user, kind, key, action, value):
    """Apply one decision; returns ``False`` when the kind or action is unknown.

    A genre is mapped to ``{"kind", "family"}``, any other word to a family.
    ``ValueError("bad_value")`` for a technique or component value that does not
    fit, ``ValueError("too_many")`` past a bound of the campaign.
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
    elif kind == "unknown_column" and action == "map" and text in FIELDS:
        return _remember(user, "column", key, text)
    elif kind == "unknown_column" and action == "ignore":
        return _remember(user, "column", key, IGNORED)
    elif kind == "unknown_word" and action == "map" and _is_genre(run, key):
        if _genre_value(value) is None:
            return False
        return _remember(user, "word", f"{rows.GENRE_PREFIX}{key}", value)
    elif kind == "unknown_word" and action == "map" and text in decisions.FAMILIES:
        return _remember(user, "word", key, text)
    elif kind == "unknown_word" and action == "exclude":
        rows.set_options(run, lambda o: _add_word(o, key))
    elif kind == "conflict" and action == "keep" and key in FIELDS and text in SOURCES:
        return _remember(user, "priority", key, _priority_after(key, text))
    elif kind == "ambiguous_pair" and action in ("join", "separate"):
        entry = {"action": action, "value": text if action == "join" else None}
        rows.set_options(run, lambda o: _add_pair(o, key, entry))
    elif kind == "technique" and action == "choose" and key in decisions.FAMILIES:
        if text not in targets.items_of("technique"):
            raise ValueError("bad_value")
        rows.set_options(
            run, lambda o: {"techniques": {**o.get("techniques", {}), key: text}}
        )
        return _remember(user, "technique", key, text)
    elif kind == "component" and action in ("existing", "create", "document"):
        if _pending(run, kind, key) is None:
            return False
        entry = _component_entry(run, action, value)
        rows.set_options(
            run, lambda o: {"components": {**o.get("components", {}), key: entry}}
        )
    else:
        return False
    return True


class BatchDecisionsView(BatchBase):
    """``POST {kind, key, action, value?}``: one decision, then the new to-decide list.

    ``naming_rule``/``confirm``; ``other_object``/``keep`` (the files the
    pending notice lists are read as rows) or ``set_aside`` (they stay out):
    each needs the pending notice and records its files in
    ``options["other_object"]`` (``{"keep": [item ids], "set_aside": [...]}``),
    so files deposited later are announced again; ``same_name``/``join`` (the
    files of one name in several folders are one measurement) or ``separate``
    (one per folder), recorded in ``options["same_name"]`` and also needing its
    pending notice;
    ``unknown_column``/``map`` (a field) or ``ignore``; ``unknown_word``/``map``
    (a family) or ``exclude``;
    ``conflict``/``keep`` (a source, put right after ``existing`` and ``typed``
    for that field);
    ``ambiguous_pair``/``join`` or ``separate`` (recorded in
    ``options["pairs"]``, not applied to the merge);
    ``technique``/``choose`` (value: an item of the technique list,
    ``options["techniques"]``);
    ``component``/``existing`` (value: a Component of the Document),
    ``create`` (value: ``{name: {en, fr}, type, colour}``) or ``document``,
    each needing its pending notice, in ``options["components"]``. ``map``,
    ``ignore``, ``keep`` and ``choose`` are remembered in the person's settings. A run in ``review``
    rebuilds its rows after the decision.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = _body(request)
        kind, key, action = (
            (data or {}).get("kind"),
            (data or {}).get("key"),
            (data or {}).get("action"),
        )
        value = (data or {}).get("value")
        if (
            not all(isinstance(v, str) and v for v in (kind, key, action))
            or len(key) > DECISION_KEY_MAX
            or (value is not None and not isinstance(value, (str, dict)))
        ):
            return _error("bad_request", 400, run.language)
        try:
            with transaction.atomic():
                locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
                if locked.state not in EDITABLE_STATES:
                    return self.busy(run)
                run.options = locked.options
                try:
                    decided = _decide(run, request.user, kind, key, action, value)
                except ValueError as refused:
                    if str(refused) not in ("bad_value", "too_many"):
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
        return _json({"items": _to_decide(run)})


class TechniquesView(BatchBase):
    """``GET ?family=``: ``{items: [{id, labels: {en, fr}}]}``, the technique items that family may stand for (400 for an unknown family)."""

    def get(self, request):
        family = request.GET.get("family")
        if family not in decisions.FAMILIES:
            return _error("bad_request", 400)
        return _json({"items": targets.technique_candidates(family)})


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
