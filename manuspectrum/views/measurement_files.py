"""Measurement-files batch API, parts 1 and 2: runs, uploads, stored files, prepare, review.

Back-office endpoints for Resource Editors, below the language boundary. A run
is visible only to its creator (a bodyless 404 otherwise). Errors carry a
reason code and its wording (``message``; ``label`` on a rejected or skipped
row) in the run's language, or the request's for a route without a run.
Request bounds are checked from ``Content-Length`` before the body is read,
then again on what was received.
"""

import json
import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotFound, JsonResponse
from django.db import transaction
from django.db.models import F
from django.utils import timezone, translation
from django.utils.cache import patch_cache_control
from django.utils.decorators import method_decorator
from django.utils.translation import gettext
from django.views import View

from arches.app.models.models import GraphModel
from arches.app.utils.decorators import group_required
from arches.app.utils.permission_backend import (
    get_createable_resource_types,
    user_is_resource_reviewer,
)

from manuspectrum.constants.measurement_files import (
    CAUSES,
    ERROR_LABELS,
    ITEM_STATES,
    REASON_LABELS,
    REFUSAL_LABELS,
)
from manuspectrum.constants.xy_presets import XY_PRESETS
from manuspectrum.measurement_files import catalogue, decisions, intake, matching
from manuspectrum.measurement_files import prepare, staging, undo, writer
from manuspectrum.measurement_files import technique as technique_rules
from manuspectrum.measurement_files.catalogue import analysis_state
from manuspectrum.measurement_files.converters.base import UNREADABLE_LABELS
from manuspectrum.permissions.memo import resource_permission_memo
from manuspectrum.utils.role_links import graph_id_of
from manuspectrum.models import (
    MeasurementItem,
    MeasurementNameCode,
    MeasurementRun,
    RendererConfig,
)
from manuspectrum.utils.uuids import as_uuid

RECENT_ITEMS = 20
ITEMS_PER_PAGE = 200


def _json(payload, status=200):
    response = JsonResponse(payload, status=status, safe=False)
    patch_cache_control(response, private=True, no_store=True)
    return response


def _refusal_label(reason):
    return gettext(REFUSAL_LABELS[reason]) if reason in REFUSAL_LABELS else ""


def _error(reason, status, language=None, label=_refusal_label):
    """``{"error": code, "message": text}``; the text is in *language* (a run's), else the request's.

    *label* turns a reason into its sentence.
    """
    if language is None:
        message = label(reason)
    else:
        with translation.override(language):
            message = label(reason)
    return _json({"error": reason, "message": message}, status)


def _no_constant(name):
    raise ValueError(name)


def _finite(text):
    number = float(text)
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(text)
    return number


def json_body(request):
    """The JSON object of the request, or ``None`` (unreadable, too deeply nested, a non-finite number, not an object)."""
    try:
        data = json.loads(
            request.body or b"{}", parse_constant=_no_constant, parse_float=_finite
        )
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def error_label(item):
    """The sentence of an item's ``error`` in the active language, or empty."""
    return gettext(ERROR_LABELS[item.error]) if item.error in ERROR_LABELS else ""


def _item(item, language):
    """One uploaded item as the files list and the progress screens show it; ``error_label`` is in *language*."""
    with translation.override(language):
        shown = error_label(item)
    return {
        "id": str(item.id),
        "origin": item.origin,
        "name": item.source_name,
        "relative_dir": item.relative_dir,
        "size": item.size,
        "sha256": item.sha256,
        "state": item.state,
        "outcome": item.outcome,
        "error": item.error,
        "error_label": shown,
    }


def _run(run):
    return {
        "id": str(run.id),
        "state": run.state,
        "document_id": str(run.document_id),
        "project_id": str(run.project_id) if run.project_id else None,
        "language": run.language,
    }


def _rejections(rejected, language, label=_refusal_label):
    with translation.override(language):
        return [
            {"name": r.name, "reason": r.reason, "label": label(r.reason)}
            for r in rejected
        ]


def _counts(run):
    counts = {state: 0 for state in ITEM_STATES}
    for item_state in run.items.values_list("state", flat=True):
        counts[item_state] += 1
    counts["total"] = sum(counts.values())
    return counts


PLANNED_STATES = ("prepared", "claimed", "written", "failed")
DISPLAY_KIND = {"technique": "auto", "chosen": "chosen", "converter": "chosen"}


def _summary(run, report=None):
    """Counts the review, progress and result screens show, from one ``values_list``.

    ``decisions`` and ``outcomes`` count the items that reached ``prepared``
    or later; ``review`` splits them as ready, to decide, no analysis and
    aside; ``planned`` counts what the ready items add (same keys as
    ``written`` plus ``displays``: CSV files by ``auto``, ``chosen`` or
    ``none``), a written item by the roles of its record; ``written``
    counts what the run added (raw files, CSV files,
    tiles, Analyses touched, files added next to one of the same format);
    ``undo`` carries the counts of *report*, the undo report the caller
    already holds (``None`` outside ``undoing`` and ``undone``).
    """
    rows = run.items.values_list(
        "id",
        "paired_item_id",
        "origin",
        "source_name",
        "display_source",
        "state",
        "decision",
        "outcome",
        "cause",
        "written",
        "chosen_analysis_id",
        "proposed_analysis_id",
    )
    decisions_count = {"pending": 0, "ready": 0, "aside": 0}
    outcomes = {}
    review = {"ready": 0, "to_decide": 0, "no_analysis": 0, "aside": 0}
    written = {
        "raw_files": 0,
        "csv_files": 0,
        "tiles": 0,
        "analyses": 0,
        "same_format": 0,
    }
    planned = {
        "raw_files": 0,
        "csv_files": 0,
        "tiles": 0,
        "analyses": 0,
        "same_format": 0,
        "displays": {"auto": 0, "chosen": 0, "none": 0},
    }
    rows = list(rows)
    shapes = {row[0]: (row[2], row[3], row[7], row[4], None) for row in rows}
    analyses = set()
    planned_analyses = set()
    for (
        _id,
        partner_id,
        origin,
        name,
        display,
        state,
        decision,
        outcome,
        cause,
        record,
        chosen,
        proposed,
    ) in rows:
        if state not in ("queued", "claimed"):
            decisions_count[decision] += 1
            outcomes[outcome] = outcomes.get(outcome, 0) + 1
        if state == "prepared":
            if decision == "ready":
                review["ready"] += 1
            elif decision == "aside":
                review["aside"] += 1
            elif cause == "no_analysis":
                review["no_analysis"] += 1
            else:
                review["to_decide"] += 1
        if decision == "ready" and state in PLANNED_STATES:
            item = shapes[_id]
            partner = shapes.get(partner_id)
            if state == "written":
                roles = [t.get("role") for t in (record or {}).get("tiles", ())]
            else:
                roles = list(writer.planned_roles(item, partner))
            planned["raw_files"] += roles.count("raw")
            planned["csv_files"] += roles.count("csv")
            planned["tiles"] += len(roles)
            if roles:
                planned_analyses.add(str(chosen or proposed))
            if "csv" in roles:
                source = writer.planned_display_source(item, partner)
                planned["displays"][DISPLAY_KIND.get(source, "none")] += 1
            if cause == "already_provided":
                planned["same_format"] += 1
        if state == "written" and record and "tiles" in record:
            roles = [t.get("role") for t in record["tiles"]]
            written["raw_files"] += roles.count("raw")
            written["csv_files"] += roles.count("csv")
            written["tiles"] += len(roles)
            if roles:
                analyses.add(str(chosen or proposed))
            if cause == "already_provided":
                written["same_format"] += 1
    written["analyses"] = len(analyses)
    planned["analyses"] = len(planned_analyses)
    return {
        "planned": planned,
        "decisions": decisions_count,
        "outcomes": outcomes,
        "review": review,
        "written": written,
        "undo": (
            {
                "removed": report["removed"],
                "already_gone": report["already_gone"],
                "kept_modified": len(report["kept_modified"]),
                "not_editable": len(report["not_editable"]),
                "failed": report["failed"],
            }
            if report
            else None
        ),
    }


def discard_run(locked, *managers):
    """End a locked run that wrote nothing: its decisions, its items and the rows of each of *managers* go, its staging directory goes once the transaction commits, and the run is ``undone``.

    Shared by both workflows' ``POST undo``; the caller holds the run's row
    lock, and locks follow the order of the write: the run, its items, its rows.
    """
    locked.decisions.all().delete()
    locked.items.all().delete()
    for manager in managers:
        manager.all().delete()
    transaction.on_commit(lambda: staging.remove_run(locked.id))
    intake.transition(
        locked.pk,
        locked.state,
        "undone",
        stop_requested=False,
        finished_at=timezone.now(),
    )


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class RunBase(View):
    kind = "files"

    def dispatch(self, request, *args, **kwargs):
        with resource_permission_memo(request.user):
            return super().dispatch(request, *args, **kwargs)

    def own_run(self, request, run_id):
        run = MeasurementRun.objects.filter(
            pk=run_id, user=request.user, kind=self.kind
        ).first()
        if run is not None:
            run.user = request.user
        return run


class RunCreateView(RunBase):
    """201 for a new run, 200 when the same user repeats a ``workflow_id`` (idempotent)."""

    def post(self, request):
        data = json_body(request)
        if data is None:
            return _error("bad_request", 400)
        workflow_id = as_uuid(data.get("workflow_id"))
        document_id = as_uuid(data.get("document_id"))
        project_raw = data.get("project_id")
        project_id = as_uuid(project_raw) if project_raw else None
        language = data.get("language")
        if (
            workflow_id is None
            or document_id is None
            or (project_raw and project_id is None)
            or language not in {code for code, _ in settings.LANGUAGES}
        ):
            return _error("bad_request", 400)
        existing = MeasurementRun.objects.filter(pk=workflow_id).first()
        if existing is not None:
            if existing.user_id != request.user.pk or existing.kind != self.kind:
                return HttpResponseNotFound()
            return self._existing(request, existing, document_id, project_id)
        try:
            cards = catalogue.document_analyses(document_id, request.user, project_id)
        except PermissionDenied:
            return _error("document_unavailable", 404, language)
        if not any(card.editable for card in cards):
            return _error("no_editable_analysis", 422, language)
        run, created = MeasurementRun.objects.get_or_create(
            pk=workflow_id,
            defaults={
                "user": request.user,
                "document_id": document_id,
                "project_id": project_id,
                "language": language,
            },
        )
        if run.user_id != request.user.pk or run.kind != self.kind:
            return HttpResponseNotFound()
        return _json({"run": _run(run)}, 201 if created else 200)

    def _existing(self, request, run, document_id, project_id):
        """The run a repeated ``workflow_id`` names (see ``move_empty_run``).

        The new document must hold an Analysis the user may edit.
        """

        def check(run):
            try:
                cards = catalogue.document_analyses(
                    document_id, request.user, project_id
                )
            except PermissionDenied:
                return _error("document_unavailable", 404, run.language)
            if not any(card.editable for card in cards):
                return _error("no_editable_analysis", 422, run.language)

        moved, refusal = move_empty_run(run, document_id, project_id, _error, check)
        return refusal or _json({"run": _run(moved)}, 200)


def move_empty_run(run, document_id, project_id, error, check):
    """The run a repeated ``workflow_id`` names: ``(run, None)``, or ``(None, refusal)``.

    The same document and project: the stored run. Another one: 409
    ``run_document_mismatch`` once the run holds items or left ``collecting``;
    otherwise the run, locked, takes the new document and project once
    ``check(locked_run)`` (the view's own check on the new document: a refusal
    response or ``None``) accepts them, and its catalogue snapshot is dropped.
    *error* is the view's ``_error``.
    """
    if (run.document_id, run.project_id) == (document_id, project_id):
        return run, None
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        if locked.state != "collecting" or locked.items.exists():
            return None, error("run_document_mismatch", 409, run.language)
        refusal = check(locked)
        if refusal is not None:
            return None, refusal
        locked.document_id, locked.project_id = document_id, project_id
        locked.save(update_fields=["document_id", "project_id", "updated_at"])
        snapshot = staging.root() / str(locked.id) / prepare.CATALOGUE_FILE
        snapshot.unlink(missing_ok=True)
    return locked, None


def limits():
    """The bounds that apply to the uploads of a run: the six measurement keys."""
    return {
        "request_files": settings.MEASUREMENT_MAX_REQUEST_FILES,
        "request_bytes": settings.MEASUREMENT_MAX_REQUEST_BYTES,
        "zip_bytes": settings.MEASUREMENT_MAX_ZIP_BYTES,
        "file_bytes": intake.max_file_bytes(),
        "run_files": settings.MEASUREMENT_MAX_RUN_FILES,
        "run_bytes": settings.MEASUREMENT_MAX_RUN_BYTES,
    }


class RunView(RunBase):
    """State, counts, ``summary``, ``ready_to_write``, the last items and the stop and end markers.

    ``recent`` lists the 20 items touched last. ``report`` (the undo report)
    comes with ``undoing`` and ``undone``. ``?with=`` takes a comma list:
    ``status`` adds ``document_status`` (about five queries per Analysis, so
    polls leave it out), ``limits`` adds the bounds that apply to this run's
    uploads (``request_*``, ``zip_bytes``, ``file_bytes``, ``run_*``).
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        intake.resume_if_stalled(run)
        run.refresh_from_db()
        wanted = set(request.GET.get("with", "").split(","))
        recent = run.items.order_by(F("touched_at").desc(nulls_last=True), "-id")[
            :RECENT_ITEMS
        ]
        report = undo.report(run) if run.state in ("undoing", "undone") else None
        payload = {
            "state": run.state,
            "stop_requested": run.stop_requested,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "counts": _counts(run),
            "summary": _summary(run, report),
            "ready_to_write": decisions.ready_to_write(run),
            "recent": [_item(i, run.language) for i in recent],
        }
        if report is not None:
            payload["report"] = report
        if "status" in wanted:
            try:
                payload["document_status"] = catalogue.document_status(
                    run.document_id, request.user, run.project_id
                )
            except PermissionDenied:
                payload["document_status"] = None
        if "limits" in wanted:
            payload["limits"] = limits()
        return _json(payload)


def upload_request(request, run, error, closed, alone_bytes=0, alone_admits=None):
    """The checks of a deposit request: ``(files, paths, None)``, or ``(None, None, refusal)``.

    Order: declared ``Content-Length`` against the request cap (the ZIP cap for
    ``?zip=1``, *alone_bytes* for ``?alone=1`` when the view allows it),
    ``closed(run)`` (a refusal response or ``None``: the view's own state
    check), then ``files`` present and bounded, ``paths`` matching them, and
    anything but one ZIP part held to the request cap. A view that allows
    ``?alone=1`` passes *alone_bytes* (the largest lone part) and
    *alone_admits(name, folder)* (the nature that may travel alone): a lone
    part it admits may exceed the request cap. *error* is the view's ``_error``
    (its labels).
    """
    length = request.META.get("CONTENT_LENGTH")
    try:
        length = int(length) if length else 0
    except ValueError:
        length = 0
    zipped = request.GET.get("zip") == "1"
    alone = bool(alone_bytes) and request.GET.get("alone") == "1" and not zipped
    if zipped:
        cap = settings.MEASUREMENT_MAX_ZIP_BYTES
    elif alone:
        cap = max(alone_bytes, settings.MEASUREMENT_MAX_REQUEST_BYTES)
    else:
        cap = settings.MEASUREMENT_MAX_REQUEST_BYTES
    if length > cap:
        return None, None, error("request_too_large", 413, run.language)
    refusal = closed(run)
    if refusal is not None:
        return None, None, refusal
    files = request.FILES.getlist("files")
    if not files:
        return None, None, error("no_files", 400, run.language)
    if len(files) > settings.MEASUREMENT_MAX_REQUEST_FILES:
        return None, None, error("too_many_files", 400, run.language)
    paths = request.POST.getlist("paths")
    if len(paths) not in (0, len(files)):
        return None, None, error("paths_mismatch", 400, run.language)
    alone_zip = zipped and len(files) == 1 and files[0].name.lower().endswith(".zip")
    alone_part = (
        alone
        and len(files) == 1
        and alone_admits(files[0].name, paths[0] if paths else "")
    )
    if length > settings.MEASUREMENT_MAX_REQUEST_BYTES and not (
        alone_zip or alone_part
    ):
        return None, None, error("request_too_large", 413, run.language)
    return files, paths, None


class RunFilesView(RunBase):
    """``GET``: the run's uploaded items, any state, by name.

    ``POST``: add uploaded files (multipart ``files``, ``paths``) to a collecting run.

    The declared ``Content-Length`` is compared with
    ``MEASUREMENT_MAX_REQUEST_BYTES`` before the body is parsed. A client
    sending one ZIP part announces it with ``?zip=1``, which raises that bound
    to ``MEASUREMENT_MAX_ZIP_BYTES``; once parsed, anything but exactly one ZIP
    part is held to the lower bound again (413 ``request_too_large``).
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        items = run.items.filter(origin="upload").order_by("source_name", "id")
        return _json({"items": [_item(i, run.language) for i in items]})

    @staticmethod
    def closed(run):
        if run.state != "collecting":
            return _error("run_not_collecting", 409, run.language)

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        files, paths, refusal = upload_request(request, run, _error, self.closed)
        if refusal is not None:
            return refusal
        limit = intake.max_file_bytes()
        results, staged = [], []
        try:
            for number, upload in enumerate(files):
                relative_dir = paths[number] if paths else ""
                if upload.name.lower().endswith(".zip"):
                    if len(files) > 1:
                        results.append(intake.Rejection(upload.name, "zip_alone"))
                        continue
                    try:
                        results.extend(intake.expand_zip(run, upload, limit=limit))
                    except intake.ZipRefused as refused:
                        return _error(f"zip_{refused.reason}", 400, run.language)
                else:
                    item = intake.stage_upload(
                        run, upload.name, relative_dir, upload, limit=limit
                    )
                    if isinstance(item, MeasurementItem):
                        staged.append((len(results), item))
                    results.append(item)
            for (slot, _), result in zip(
                staged, intake.insert_staged(run, [i for _, i in staged])
            ):
                results[slot] = result
        except BaseException:
            intake.discard_staged(run, [i for _, i in staged])
            raise
        accepted, rejected = [], []
        for result in results:
            (rejected if isinstance(result, intake.Rejection) else accepted).append(
                result
            )
        if not accepted and any(r.reason == "run_not_collecting" for r in rejected):
            return _error("run_not_collecting", 409, run.language)
        return _json(
            {
                "accepted": [_item(i, run.language) for i in accepted],
                "rejected": _rejections(rejected, run.language),
            }
        )


class RunStoredView(RunBase):
    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        selected = {
            str(f)
            for f in run.items.filter(origin="stored").values_list(
                "source_file_id", flat=True
            )
        }
        groups = {}
        for card, stored in intake.stored_candidates(run, request.user):
            key = "opus" if stored.extension.isdigit() else stored.extension
            groups.setdefault(key, []).append(
                {
                    "file_id": stored.file_id,
                    "name": stored.name,
                    "analysis_id": card.id,
                    "analysis_name": card.name,
                    "editable": card.editable,
                    "selected": stored.file_id in selected,
                }
            )
        return _json(
            {
                "formats": [
                    {
                        "format": k,
                        "label": "OPUS" if k == "opus" else f".{k.upper()}",
                        "files": v,
                    }
                    for k, v in sorted(groups.items())
                ]
            }
        )

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        ids = data.get("file_ids") if data else None
        if not isinstance(ids, list) or not ids or not all(as_uuid(i) for i in ids):
            return _error("bad_request", 400, run.language)
        if run.state != "collecting":
            return _error("run_not_collecting", 409, run.language)
        accepted, rejected = intake.select_stored(
            run, request.user, [str(as_uuid(i)) for i in ids]
        )
        if not accepted and any(r.reason == "run_not_collecting" for r in rejected):
            return _error("run_not_collecting", 409, run.language)
        return _json(
            {
                "accepted": [_item(i, run.language) for i in accepted],
                "rejected": _rejections(rejected, run.language),
            }
        )


class RunRemoveView(RunBase):
    """``POST {item_ids?, file_ids?}``: take files out of a collecting run.

    ``item_ids`` name items, ``file_ids`` stored files by their source file;
    unknown ids count as 0. 400 ``bad_request`` without either list or with a
    malformed uuid, 409 ``run_not_collecting`` once the run moved on.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        if data is None:
            return _error("bad_request", 400, run.language)
        lists = {}
        for key in ("item_ids", "file_ids"):
            if key not in data:
                continue
            values = data[key]
            if not isinstance(values, list) or not all(as_uuid(v) for v in values):
                return _error("bad_request", 400, run.language)
            lists[key] = [as_uuid(v) for v in values]
        if not lists:
            return _error("bad_request", 400, run.language)
        try:
            removed = intake.remove_items(run, **lists)
        except intake.NotCollecting:
            return _error("run_not_collecting", 409, run.language)
        return _json({"removed": removed})


class RunPrepareView(RunBase):
    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        if run.state == "collecting" and not run.items.exists():
            return _error("no_files", 409, run.language)
        outcome = intake.start_preparation(run)
        if outcome == "refused":
            return _error("run_not_collecting", 409, run.language)
        return _json({"state": "preparing"}, 202 if outcome == "started" else 200)


def _enqueue_write(run_id):
    transaction.on_commit(lambda: intake.send(intake.WRITE_TASK, run_id))


class RunWriteView(RunBase):
    """``POST``: start writing a reviewed run; 409 unless it is in ``review`` with nothing pending."""

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        with transaction.atomic():
            locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
            if locked.state == "writing":
                return _json({"state": "writing"})
            if locked.state != "review":
                return _error("run_not_in_review", 409, run.language)
            if not decisions.ready_to_write(locked):
                return _error("items_pending", 409, run.language)
            if not locked.items.filter(state="prepared", decision="ready").exists():
                return _error("nothing_to_write", 409, run.language)
            intake.transition(
                run.pk,
                "review",
                "writing",
                stop_requested=False,
                heartbeat_at=timezone.now(),
            )
            _enqueue_write(run.id)
        return _json({"state": "writing"}, 202)


class RunRetryView(RunBase):
    """``POST``: put the items the writer failed back to ``ready`` and write again.

    409 ``items_pending`` while a reviewed run still has an item to decide,
    as for ``write``.
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        with transaction.atomic():
            locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
            if locked.state not in ("review", "written"):
                return _error("run_not_retryable", 409, run.language)
            if locked.state == "review" and not decisions.ready_to_write(locked):
                return _error("items_pending", 409, run.language)
            changed = writer.reset_write_failures(locked, timezone.now())
            if not changed:
                return _error("nothing_to_retry", 409, run.language)
            intake.transition(
                run.pk,
                ("review", "written"),
                "writing",
                stop_requested=False,
                finished_at=None,
                heartbeat_at=timezone.now(),
            )
            _enqueue_write(run.id)
        return _json({"state": "writing", "retried": changed}, 202)


class RunStopView(RunBase):
    """``POST``: ask a writing run to stop after the Analysis it is on."""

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


class RunBatchUndoView(RunBase):
    """``POST``: undo what the run added (« Supprimer »).

    A ``writing`` or ``preparing`` run is refused (409 ``writing`` /
    ``preparing``): stop it, or let it finish. A run with nothing written only
    loses its staging, items and decisions and is ``undone`` at once;
    otherwise it goes to ``undoing`` and the task does the rest. A run ends
    ``undone`` only when no item failed: while some did it stays ``undoing``
    with its report, and a new call puts the failed items back and sends the
    task again. A repeated call while the undo is running, or once ``undone``,
    is a no-op.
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
            if locked.state in ("writing", "preparing"):
                return _error(locked.state, 409, run.language)
            if not locked.items.filter(state="written").exists():
                discard_run(locked)
                return _json({"state": "undone", "report": undo.report(locked)})
            intake.transition(
                locked.pk,
                locked.state,
                "undoing",
                stop_requested=False,
                finished_at=None,
                heartbeat_at=timezone.now(),
            )
            transaction.on_commit(lambda: intake.send(intake.UNDO_TASK, run.id))
        return _json({"state": "undoing"}, 202)

    @staticmethod
    def _retry(locked):
        """A run already ``undoing``: put its failed items back; send the task when none other is left to a live chain."""
        idle = not undo.roots_left(locked)
        retried = undo.reset_failed(locked)
        if not retried:
            return _json({"state": "undoing"})
        if idle:
            transaction.on_commit(lambda: intake.send(intake.UNDO_TASK, locked.id))
            intake.beat(locked.pk)
        return _json({"state": "undoing", "retried": retried}, 202)


def _last_action(run):
    """The newest decision, ``{id, action, items, codes, created_at, journal}``, or ``None`` when the log is empty.

    ``journal`` is the length of the run's decision log: how many undos remain.
    """
    last = run.decisions.first()
    if last is None:
        return None
    return {
        "id": last.pk,
        "action": last.action,
        "items": len(last.before.get("items", {})),
        "codes": len(last.before.get("codes", {})),
        "created_at": last.created_at.isoformat(),
        "journal": run.decisions.count(),
    }


def display_names(items):
    """``{config id: name}`` of the displays *items* name, the seeded presets included."""
    ids = {i.display_config_id for i in items if i.display_config_id}
    names = dict(
        RendererConfig.objects.filter(pk__in=ids).values_list("configid", "name")
    )
    for preset in XY_PRESETS.values():
        names.setdefault(uuid.UUID(preset["config_id"]), preset["name"])
    return names


def _folio(item):
    return next((t["piece"] for t in item.tokens if t["meaning"] == "folio"), "")


def reason_label(item):
    """The wording of an item's ``reason``, in the active language.

    Chosen in this order: the contract label (``REASON_LABELS``) when the
    cause is ``csv_contract``, since a lone CSV refused for a contract code is
    stored as ``unreadable`` and ``non_finite`` must not get the spectrum
    wording; then ``UNREADABLE_LABELS`` for a converter code on an
    ``unreadable`` item; then ``REASON_LABELS`` for any other reason. Empty
    when none applies, as for ``raw_only`` / ``too_large``, which the cause
    label already says.
    """
    if item.cause == "csv_contract" and item.reason in REASON_LABELS:
        return gettext(REASON_LABELS[item.reason])
    if item.outcome == "unreadable" and item.reason in UNREADABLE_LABELS:
        return gettext(UNREADABLE_LABELS[item.reason])
    if item.reason in REASON_LABELS:
        return gettext(REASON_LABELS[item.reason])
    return ""


def review_display(item, names):
    """``{config_id, name, source, auto}``: the display of *item* as the review table and the file menus read it; *names* comes from ``display_names``."""
    return {
        "config_id": str(item.display_config_id) if item.display_config_id else None,
        "name": names.get(item.display_config_id),
        "source": item.display_source,
        "auto": item.display_source == "technique",
    }


def _review_item(item, cards, names):
    """One row of the review table; call under ``translation.override(run.language)``."""
    target = item.chosen_analysis_id or item.proposed_analysis_id
    card = cards.get(str(target)) if target else None
    return {
        "id": str(item.id),
        "origin": item.origin,
        "name": item.source_name,
        "relative_dir": item.relative_dir,
        "format": item.detected_format,
        "outcome": item.outcome,
        "state": item.state,
        "decision": item.decision,
        "cause": item.cause,
        "assignable": decisions.assignable(item),
        "cause_label": gettext(CAUSES[item.cause]) if item.cause in CAUSES else "",
        "reason": item.reason,
        "reason_label": reason_label(item),
        "error": item.error,
        "error_label": error_label(item),
        "content_family": matching.family_of(item.content_preset),
        "analysis": {"id": str(target), "label": card.name} if card else None,
        "proposed_analysis_id": (
            str(item.proposed_analysis_id)
            if item.proposed_analysis_id and str(item.proposed_analysis_id) in cards
            else None
        ),
        "technique": (
            {
                "preset": card.technique_preset,
                "label": card.technique_label.get(translation.get_language())
                or next(iter(card.technique_label.values()), ""),
            }
            if card
            else None
        ),
        "display": review_display(item, names),
        "tokens": item.tokens,
        "paired_item_id": str(item.paired_item_id) if item.paired_item_id else None,
        "group_folio": _folio(item),
    }


class RunItemsView(RunBase):
    """The review table: one row per file, filtered, grouped and paged (200 per page).

    ``decision`` is ``pending``, ``ready`` or ``aside``, ``state`` the item's
    own state (``prepared``, ``written``, ``failed``…), ``cause`` a
    key of ``CAUSES``, ``q`` a case- and accent-insensitive search over the
    file, folder, analysis, folio sources, technique and name pieces, ``group``
    one of ``folio``, ``technique``, ``state`` (sets ``group`` on each row and
    sorts by it). ``ready_to_write`` is true when no prepared item is pending.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        decision, cause = request.GET.get("decision"), request.GET.get("cause")
        state = request.GET.get("state")
        if state and state not in ITEM_STATES:
            return _error("bad_request", 400, run.language)
        group = request.GET.get("group", "")
        if group not in ("", "folio", "technique", "state"):
            return _error("bad_request", 400, run.language)
        try:
            page = max(int(request.GET.get("page", 1)), 1)
        except ValueError:
            return _error("bad_request", 400, run.language)
        cards = {c.id: c for c in prepare.load_snapshot(run)[0]}
        rows = run.items.exclude(state__in=("queued", "claimed", "removed"))
        if decision:
            rows = rows.filter(decision=decision)
        if state:
            rows = rows.filter(state=state)
        if cause:
            rows = rows.filter(cause=cause)
        rows = list(rows.order_by("relative_dir", "source_name", "id"))
        needle = catalogue.fold(request.GET.get("q", "")).strip()
        if needle:
            rows = [i for i in rows if needle in self._haystack(i, cards)]
        with translation.override(run.language):
            names = display_names(rows)
            data = [_review_item(i, cards, names) for i in rows]
        for row in data:
            row["group"] = {
                "folio": row["group_folio"],
                "technique": (row["technique"] or {}).get("label", ""),
                "state": row["decision"],
            }.get(group, "")
        if group:
            data.sort(
                key=lambda r: (catalogue.fold(r["group"]), r["relative_dir"], r["name"])
            )
        total = len(data)
        start = (page - 1) * ITEMS_PER_PAGE
        return _json(
            {
                "items": data[start : start + ITEMS_PER_PAGE],
                "total": total,
                "page": page,
                "pages": max(-(-total // ITEMS_PER_PAGE), 1),
                "ready_to_write": decisions.ready_to_write(run),
                "last_action": _last_action(run),
            }
        )

    @staticmethod
    def _haystack(item, cards):
        target = item.chosen_analysis_id or item.proposed_analysis_id
        card = cards.get(str(target)) if target else None
        parts = [item.source_name, item.relative_dir]
        parts += [t["piece"] for t in item.tokens]
        if card:
            parts += [card.name, *card.folio_sources, *card.technique_label.values()]
        return catalogue.fold(" ".join(parts))


def _causes(run):
    """Every cause a prepared item of *run* carries: ``{cause, label, actions, pending, settled}``, most pending first.

    ``validate`` is offered only when a pending item of the cause has an
    Analysis to validate.
    """
    counts = {}
    with_target = set()
    for cause, decision, chosen, proposed in (
        run.items.filter(state="prepared")
        .exclude(cause="")
        .values_list("cause", "decision", "chosen_analysis_id", "proposed_analysis_id")
    ):
        entry = counts.setdefault(cause, [0, 0])
        entry[decision == "pending"] += 1
        if decision == "pending" and (chosen or proposed):
            with_target.add(cause)
    with translation.override(run.language):
        rows = [
            {
                "cause": cause,
                "label": gettext(CAUSES[cause]) if cause in CAUSES else cause,
                "actions": [
                    action
                    for action in decisions.CAUSE_ACTIONS.get(cause, ())
                    if action != "validate" or cause in with_target
                ],
                "pending": pending,
                "settled": settled,
            }
            for cause, (settled, pending) in counts.items()
        ]
    rows.sort(key=lambda r: (-r["pending"], -(r["pending"] + r["settled"]), r["cause"]))
    return rows


class RunCausesView(RunBase):
    """Every cause a prepared item carries, with the actions each offers.

    ``pending`` counts the items of the cause still to decide, ``settled`` the
    others (decided or set aside). Most pending first, then most items. The
    cause stays on an item once decided, so ``items?cause=`` lists both.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        return _json(_causes(run))


def _incoming(run):
    """``{analysis id: [entry]}``: the files of the batch each Analysis receives.

    An entry is ``{id, name, decision, origin, state, roles, source_file_id}``
    for an item not set aside, in a state of ``PLANNED_STATES``; ``roles``
    come from ``writer.planned_roles`` (the record's tiles once written, none
    for a failed write, which stays listed but adds nothing), and the
    ``catalogue.json`` snapshot nothing removes stays the *before* picture.
    """
    rows = list(
        run.items.values_list(
            "id",
            "paired_item_id",
            "origin",
            "source_name",
            "display_source",
            "state",
            "decision",
            "outcome",
            "written",
            "chosen_analysis_id",
            "proposed_analysis_id",
            "source_file_id",
        )
    )
    shapes = {row[0]: (row[2], row[3], row[7], row[4], None) for row in rows}
    found = {}
    for (
        item_id,
        partner_id,
        origin,
        name,
        _display,
        state,
        decision,
        _outcome,
        record,
        chosen,
        proposed,
        source_file,
    ) in rows:
        target = chosen or proposed
        if decision == "aside" or state not in PLANNED_STATES or not target:
            continue
        if state == "failed":
            roles = ()
        elif state == "written":
            roles = tuple(t.get("role") for t in (record or {}).get("tiles", ()))
        else:
            roles = writer.planned_roles(shapes[item_id], shapes.get(partner_id))
        found.setdefault(str(target), []).append(
            {
                "id": str(item_id),
                "name": name,
                "decision": decision,
                "origin": origin,
                "state": state,
                "roles": roles,
                "source_file_id": str(source_file) if source_file else None,
            }
        )
    return found


def _totals_of(cards, incoming):
    totals = {"analyses": len(cards), "complete_before": 0, "complete_after": 0}
    for card in cards:
        ready = [e for e in incoming.get(card.id, ()) if e["decision"] == "ready"]
        totals["complete_before"] += analysis_state(card.files) == "complete"
        totals["complete_after"] += analysis_state(card.files, ready) == "complete"
    return totals


def _analysis_totals(run):
    """``{analyses, complete_before, complete_after}`` of the run's catalogue snapshot and incoming files."""
    cards, _ = prepare.load_snapshot(run)
    return _totals_of(cards, _incoming(run))


def _creation(run):
    """``{graph_id, name}`` of the Analysis model when the run's user may create one, else None.

    Only a run in ``review`` offers it; the name is the model's, in the run's
    language. Two rights are Arches': creating (Resource Editor and the write
    right on the model, ``get_createable_resource_types``) and reviewing
    (``user_is_resource_reviewer``), since the edits of a user who does not
    review are provisional and the catalogue reads none of them.
    """
    if run.state != "review" or not user_is_resource_reviewer(run.user):
        return None
    graph_id = graph_id_of("analysis")
    if graph_id is None:
        return None
    if str(graph_id) not in {str(g) for g in get_createable_resource_types(run.user)}:
        return None
    graph = GraphModel.objects.filter(pk=graph_id).first()
    if graph is None:
        return None
    with translation.override(run.language):
        return {"graph_id": str(graph_id), "name": str(graph.name)}


class RunAnalysesView(RunBase):
    """The analysis picker and the per-analysis view, read from the run's catalogue snapshot (never the database).

    Every card of the snapshot is a row, ``editable: false`` for the ones the
    user may not edit. ``q`` searches name, folio sources and technique;
    ``technique`` is a preset key or a technique id; ``folio`` a folio such as
    ``1r`` or ``f1r``; ``item`` marks the analysis proposed for that item and
    warns when it already holds a file of the item's format. ``hidden`` counts
    analyses matching ``q`` that the technique and folio filters leave out.
    ``technique_editable`` says whether the run's user may change its technique
    now (``technique.editable_ids``: shown to nobody whose change would wait for
    a reviewer); ``techniques`` lists the items of the technique list, in the
    run's language, only when one card is.
    ``files`` lists what it holds (``name``, ``raw``, ``csv_twin``);
    ``incoming`` the items of this batch it receives that are not set aside and
    are ``prepared``, ``claimed``, ``written`` or ``failed`` (each with its
    ``state``), and ``receives`` is the length of that list; ``after`` is its
    state (``catalogue.analysis_state``) counting only the ``ready`` ones, a
    failed write adding nothing.
    ``totals`` counts every card of the snapshot, whatever ``q``,
    ``technique`` and ``folio`` say, so the rows can sum to less than
    ``analyses``. ``create`` is ``_creation(run)``, left out (``None``) when ``q`` searches; ``project`` says whether the run is
    scoped to a Project. ``refresh`` names an
    Analysis made during the review: when the snapshot lacks it, the snapshot
    is dropped and read again once, so an Analysis linked to the Document (and
    Project) is listed.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        cards, shelfmark = prepare.load_snapshot(run)
        fresh = as_uuid(request.GET.get("refresh"))
        if (
            fresh
            and run.state == "review"
            and str(fresh) not in {card.id for card in cards}
        ):
            (staging.root() / str(run.id) / prepare.CATALOGUE_FILE).unlink(
                missing_ok=True
            )
            cards, shelfmark = prepare.load_snapshot(run)
        codes = {c.code: c.family for c in run.user.measurement_name_codes.all()}
        item = None
        if request.GET.get("item"):
            item = run.items.filter(pk=as_uuid(request.GET["item"])).first()
            if item is None:
                return HttpResponseNotFound()
        needle = catalogue.fold(request.GET.get("q", "")).strip()
        technique = request.GET.get("technique", "")
        folio = request.GET.get("folio", "").strip().lower()
        if folio and not folio.startswith("f"):
            folio = f"f{folio}"
        incoming = _incoming(run)
        out, hidden = [], 0
        totals = _totals_of(cards, incoming)
        changeable = technique_rules.editable_ids(run, cards)
        with translation.override(run.language), matching.one_version():
            for card in cards:
                if needle and needle not in catalogue.fold(
                    " ".join(
                        [card.name, *card.folio_sources, *card.technique_label.values()]
                    )
                ):
                    continue
                keys = matching.analysis_keys(card, codes, shelfmark)
                if (
                    technique
                    and technique != card.technique_preset
                    and technique not in card.technique_ids
                ) or (folio and folio not in keys.folios):
                    hidden += 1
                    continue
                out.append(
                    {
                        "id": card.id,
                        "name": card.name,
                        "technique": {
                            "preset": card.technique_preset,
                            "label": card.technique_label.get(
                                translation.get_language()
                            )
                            or next(iter(card.technique_label.values()), ""),
                            "ids": list(card.technique_ids),
                        },
                        "folios": sorted(keys.folios),
                        "already": len(card.files),
                        "receives": len(incoming.get(card.id, ())),
                        "proposed": bool(
                            item and str(item.proposed_analysis_id) == card.id
                        ),
                        "same_format": bool(
                            item and prepare._already_provided(item, card)
                        ),
                        "editable": card.editable,
                        "technique_editable": card.id in changeable,
                        "files": [
                            {
                                "name": f.name,
                                "raw": f.is_raw,
                                "csv_twin": f.has_csv_twin,
                            }
                            for f in card.files
                        ],
                        "incoming": [
                            {
                                k: e[k]
                                for k in ("id", "name", "decision", "origin", "state")
                            }
                            for e in incoming.get(card.id, ())
                        ],
                        "after": analysis_state(
                            card.files,
                            [
                                e
                                for e in incoming.get(card.id, ())
                                if e["decision"] == "ready"
                            ],
                        ),
                    }
                )
        return _json(
            {
                "analyses": out,
                "hidden": hidden,
                "totals": totals,
                "create": None if request.GET.get("q") else _creation(run),
                "project": bool(run.project_id),
                "techniques": (
                    technique_rules.list_items(run.language) if changeable else []
                ),
            }
        )


class RunDecisionsView(RunBase):
    """``POST {action, item_ids | cause | all_pending, params}``: one action, one journal row; see ``decisions``.

    Exactly one of ``item_ids``, ``cause`` and ``all_pending`` selects the
    items; ``validate_codes`` and ``technique`` take none. The answer carries what the review
    screen shows (``review``, ``causes``, ``totals``). ``GET`` lists the
    choices made (``decisions.list_decisions``), newest first.
    """

    def get(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        return _json(decisions.list_decisions(run))

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request)
        if data is None or not isinstance(data.get("action"), str):
            return _error("bad_request", 400, run.language)
        selectors = [k for k in ("item_ids", "cause", "all_pending") if k in data]
        if data.get("action") in decisions.NO_SELECTION and not data.get("item_ids"):
            selectors = [k for k in selectors if k != "item_ids"]
            if selectors:
                return _error("bad_request", 400, run.language)
        elif len(selectors) > 1:
            return _error("bad_request", 400, run.language)
        if "all_pending" in data and data["all_pending"] is not True:
            return _error("bad_request", 400, run.language)
        try:
            result = decisions.apply_action(
                run.pk,
                data.get("action"),
                data.get("item_ids"),
                data.get("params", {}),
                cause=data.get("cause"),
                all_pending=data.get("all_pending") is True,
            )
        except decisions.ActionError as refused:
            return _error(refused.reason, refused.status, run.language)
        return _json(_decision_answer(run, result["changed"], result["skipped"]))


class RunUndoView(RunBase):
    """``POST [{decision | all, last}]``: undo the newest decision, remove one, or remove all.

    ``decision`` is the id of the one to remove alone
    (``decisions.remove_decision``), ``all`` true removes every decision of
    the run; at most one of them. ``last`` is the id of the newest decision the
    client saw. The answer is the decision answer plus ``undone`` (the action
    of the decision removed), ``undone_count`` (rows deleted, the removed one
    included) and ``dropped`` (later decisions that no longer applied and were
    deleted) and ``asked_again`` (files a replayed answer no longer applies to).
    """

    def post(self, request, run_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        data = json_body(request) if request.content_type == "application/json" else {}
        if data is None or not set(data) <= {"decision", "all", "last"}:
            return _error("bad_request", 400, run.language)
        one, last = data.get("decision"), data.get("last")
        for value in (one, last):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int)
            ):
                return _error("bad_request", 400, run.language)
        everything = data.get("all")
        if (everything is not None and everything is not True) or (
            everything and one is not None
        ):
            return _error("bad_request", 400, run.language)
        try:
            if one is not None:
                action, count, dropped, asked = decisions.remove_decision(
                    run.pk, one, last
                )
            else:
                action, count = decisions.undo_decisions(
                    run.pk, everything=bool(everything), last=last
                )
                dropped = asked = 0
        except decisions.ActionError as refused:
            return _error(refused.reason, refused.status, run.language)
        return _json(
            {
                **_decision_answer(run, 0, []),
                "undone": action,
                "undone_count": count,
                "dropped": dropped,
                "asked_again": asked,
            }
        )


def _skipped(run, skipped):
    with translation.override(run.language):
        return [{**row, "label": _refusal_label(row["reason"])} for row in skipped]


def _decision_answer(run, changed, skipped):
    return {
        "changed": changed,
        "skipped": _skipped(run, skipped),
        "ready_to_write": decisions.ready_to_write(run),
        "last_action": _last_action(run),
        "review": _summary(run)["review"],
        "causes": _causes(run),
        "totals": _analysis_totals(run),
    }


class RunPreviewView(RunBase):
    """One item's preview as JSON: ``csv`` (the staged CSV text, or null), ``description`` (``{en, fr}``), ``display``, ``facts``, ``warnings``.

    The CSV rides inside a JSON body so one request carries everything the
    preview shows. It is the converted CSV, or the lab's own for a lone CSV.
    ``private, no-store``. A bodyless 404 for an item stored in an Analysis the
    user can no longer read (``prepare.stored_guard``): its CSV and description
    are that file's content.
    """

    def get(self, request, run_id, item_id):
        run = self.own_run(request, run_id)
        if run is None:
            return HttpResponseNotFound()
        payload = preview_payload(run, item_id)
        if payload is None:
            return HttpResponseNotFound()
        return _json(payload)


def preview_payload(run, item_id):
    """The preview of the item *item_id* of *run* (see ``RunPreviewView``), or ``None`` for an unknown item or one the user may no longer read.

    Shared by the measurement and the analysis-campaign routes: the item's
    staged CSV and description, its display and the facts and warnings the
    read recorded.
    """
    item = run.items.filter(pk=item_id).first()
    if item is None or (
        item.origin == "stored"
        and not prepare.stored_guard(run)(item.source_analysis_id)
    ):
        return None
    csv_text = description = None
    for name in (f"{item.id}-{prepare.CONVERTED_SUFFIX}",) + (
        (item.staged_name,) if item.origin == "upload" and item.outcome == "csv" else ()
    ):
        try:
            csv_text = staging.read(run.id, name).decode("utf-8")
            break
        except (OSError, ValueError):
            continue
    try:
        description = json.loads(
            staging.read(run.id, f"{item.id}-{prepare.DESCRIPTION_SUFFIX}")
        )
    except (OSError, ValueError):
        pass
    config = RendererConfig.objects.filter(pk=item.display_config_id).first()
    return {
        "csv": csv_text,
        "description": description,
        "display": {
            "config_id": (
                str(item.display_config_id) if item.display_config_id else None
            ),
            "name": config.name if config else None,
            "config": config.config if config else None,
            "source": item.display_source,
        },
        "facts": item.facts,
        "warnings": item.warnings,
    }


class DocumentsView(RunBase):
    """``GET ?project=&q=``: the Documents the editor can add measurement files to (step 1 picker).

    ``{documents: [{id, name}], more}``: the Documents with an Analysis they
    may edit, at most ``catalogue.EDITABLE_DOCUMENTS_LIMIT``, by name, and
    whether others matched; ``project`` narrows to a Project's Documents and
    Analyses, ``q`` keeps names containing it (case and accents ignored).
    ``holding=any`` lists every Document the user reads, with or without an
    Analysis (the campaign workflow creates its first ones); any other value
    than ``editable`` (the default) or ``any`` is a 400.
    """

    def get(self, request):
        project_raw = request.GET.get("project")
        project_id = as_uuid(project_raw) if project_raw else None
        holding = request.GET.get("holding", "editable")
        if (project_raw and project_id is None) or holding not in catalogue.HOLDINGS:
            return _error("bad_request", 400)
        limit = catalogue.EDITABLE_DOCUMENTS_LIMIT
        found = catalogue.editable_documents(
            request.user, project_id, request.GET.get("q", ""), limit + 1, holding
        )
        return _json({"documents": found[:limit], "more": len(found) > limit})


class DocumentStatusView(RunBase):
    """``GET <document>/status?project=``: the status card of step 1, before any run exists.

    ``document_status`` is the payload of ``?with=status`` of a run
    (``catalogue.document_status``) and ``document`` is ``{id, name}``; 404 when the Document is missing or the editor cannot read it.
    """

    def get(self, request, document_id):
        project_raw = request.GET.get("project")
        project_id = as_uuid(project_raw) if project_raw else None
        if project_raw and project_id is None:
            return _error("bad_request", 400)
        try:
            status = catalogue.document_status(document_id, request.user, project_id)
            name = catalogue.document_name(document_id, request.user)
        except PermissionDenied:
            return HttpResponseNotFound()
        return _json(
            {
                "document_status": status,
                "document": {"id": str(document_id), "name": name},
            }
        )


class CodesView(RunBase):
    """The signed-in editor's dictionary of file-name codes (spec 7.3).

    ``GET`` lists it; ``POST {code, family}`` adds or changes an entry (201 or
    200); ``DELETE ?code=`` (or ``{code}`` in the body) removes one. Codes are
    unique per user whatever their case.
    """

    def get(self, request):
        rows = MeasurementNameCode.objects.filter(user=request.user).order_by(
            "code", "id"
        )
        return _json(
            {
                "codes": [
                    {
                        "code": r.code,
                        "family": r.family,
                        "created_at": r.created_at.isoformat(),
                        "last_used_at": (
                            r.last_used_at.isoformat() if r.last_used_at else None
                        ),
                    }
                    for r in rows
                ],
                "families": sorted(decisions.FAMILIES | {matching.IGNORE}),
                "family_words": decisions.family_words(),
                "common": [
                    {"code": code, "family": family}
                    for code, family in sorted(
                        (key.upper(), value)
                        for key, value in matching.all_codes().items()
                    )
                ],
            }
        )

    def post(self, request):
        data = json_body(request)
        code, family = (data or {}).get("code"), (data or {}).get("family")
        if not decisions.clean_code(code):
            return _error("bad_code", 400)
        if not decisions.clean_family(family):
            return _error("bad_family", 400)
        code = code.strip()
        existed = MeasurementNameCode.objects.filter(
            user=request.user, code__iexact=code
        ).exists()
        try:
            decisions.write_codes(request.user, {code: family})
        except decisions.ActionError as refused:
            return _error(refused.reason, refused.status)
        return _json({"code": code, "family": family}, 200 if existed else 201)

    def delete(self, request):
        code = request.GET.get("code") or (json_body(request) or {}).get("code")
        if not isinstance(code, str) or not code.strip():
            return _error("bad_request", 400)
        deleted, _ = MeasurementNameCode.objects.filter(
            user=request.user, code__iexact=code.strip()
        ).delete()
        return _json({}, 200) if deleted else HttpResponseNotFound()
