"""Write path of an analyses batch: one row, one transaction, add only.

``write_row`` turns the plan of one row (``plan.plan_row``) into Components,
Samples, Analyses and tiles through Arches' own save paths: a resource by
``Resource.save`` (the ``create`` edit-log row carries the run's user and
transaction id, the lifecycle state is the model's initial one), a tile by
``Tile.save`` without user and request (so a Resource Editor who is not a
reviewer is not turned into a provisional edit), under the run's transaction
id; the author of a tile is named afterwards (``utils.edit_log.attribute``).
Nothing that is stored is overwritten: a recognised analysis gets new tiles
and fills only the nodes of a stored tile that are still empty.

The row runs under the lock order of « Fichiers de mesure », extended: the run
row, the row, then the stored resources the plan touches or links to, sorted
by id (``FOR NO KEY UPDATE``: a concurrent writer of the same analysis waits,
a tile insert that points at the row does not). The plan is computed again
under those locks, the stored tiles of the recognised analysis having been
read again, and that fresh plan is what runs: a field another run filled in
the meantime is left as it is.

A refusal or an unexpected failure rolls back everything the row wrote (a
savepoint), leaves the row ``failed`` with a short ``error`` and lets the
other rows go on. ``SoftTimeLimitExceeded`` rolls back too and is raised: the
row stays ``ready``.

``AnalysisRow.written`` is the journal the undo reads::

    {"action", "analysis": id or None,
     "resources": [{"id", "model", "key"}],
     "tiles": [{"id", "resource", "role"}],
     "fills": [{"tile", "resource", "old": tile data before}],
     "digests": {tile id: digest of the data stored after the write},
     "embargo": [resource ids], "spot": {"key", "identifier"} or None}

``key`` is what the plan's placeholder ``new:<model>:<key>`` carries, so a
later chunk, a retry or another context finds the resource again
(``created``, ``plan.context``).

``write_run`` is the phase of a whole run, called by the Celery task
``manuspectrum.analysis_write``: chunks of ``ROW_CHUNK`` rows, then the files.
"""

import copy
import logging
import uuid
from collections import defaultdict
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

from celery.exceptions import SoftTimeLimitExceeded
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import connection, transaction

from arches.app.datatypes.datatypes import DataTypeFactory
from arches.app.models.models import Node, ResourceInstance, TileModel
from arches.app.models.resource import Resource
from arches.app.models.tile import Tile
from arches.app.utils.permission_backend import assign_perm, user_can_edit_resource
from arches.extensions.controlled_lists.models import ListItem

from manuspectrum.accounts import embargo
from manuspectrum.analysis_batches import geometry, plan
from manuspectrum.analysis_batches.sources.files import READABLE_OUTCOMES
from manuspectrum.constants.analysis_batches import RUN_KIND
from manuspectrum.iiif import frames
from manuspectrum.measurement_files import intake
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.writer import digest
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from manuspectrum.observability import metrics
from manuspectrum.utils.edit_log import attribute
from manuspectrum.utils.public_visibility import anonymous_user

logger = logging.getLogger(__name__)

ROW_ERRORS = (
    "not_ready",
    "not_editable",
    "not_creatable",
    "analysis_missing",
    "target_missing",
    "list_item_missing",
    "write_failed",
)
"""``error`` codes of a row the writer refused or could not write."""

ROW_CHUNK = 5
EMBARGOED_MODELS = ("analysis", "sample")
NOTE_SORTORDER = 1
_NODE_OF_KEY = {"target": "component_observed"}
_EMPTY = (None, "", [], {})


class _Refused(Exception):
    """The row cannot be written; *code* is its ``error``."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass
class RowResult:
    row_id: str
    state: str
    error: str = ""


@dataclass
class _Memo:
    """What one chunk reads once: the tile values of list items, the nodes of a nodegroup, the datatype factory."""

    items: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    factory: object = None


def _memo(ctx):
    """The ``_Memo`` of *ctx*, kept on the context of the chunk."""
    if ctx.write_memo is None:
        ctx.write_memo = _Memo()
    return ctx.write_memo


def _placeholder(reference):
    return isinstance(reference, str) and reference.startswith("new:")


def _as_list(value):
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _node(ctx, key):
    return ctx.nodes.get(_NODE_OF_KEY.get(key, key))


def _nodegroup(ctx, op):
    """The nodegroup the keys of *op* share."""
    groups = {str(_node(ctx, key).nodegroup_id) for key in op.values}
    if len(groups) != 1:
        raise ValueError("an operation writes more than one nodegroup")
    return groups.pop()


def _list_item(ctx, item_id):
    """The tile value of a list item, read once per chunk; ``list_item_missing`` when it is gone or has no label."""
    memo = _memo(ctx)
    if item_id not in memo.items:
        try:
            found = ListItem.objects.filter(pk=item_id).with_list_item_labels().first()
        except (ValueError, ValidationError):
            found = None
        value = found.build_tile_value() if found is not None else None
        if not value or not value.get("labels"):
            raise _Refused("list_item_missing")
        memo.items[item_id] = value
    return memo.items[item_id]


def _group_nodes(ctx, nodegroup_id):
    """The ids of the nodes a tile of *nodegroup_id* holds (semantic nodes hold none), read once per chunk."""
    memo = _memo(ctx)
    if nodegroup_id not in memo.groups:
        memo.groups[nodegroup_id] = [
            str(pk)
            for pk in Node.objects.filter(nodegroup_id=nodegroup_id)
            .exclude(datatype="semantic")
            .values_list("nodeid", flat=True)
        ]
    return memo.groups[nodegroup_id]


def _node_value(ctx, node, value, resolve):
    """The stored form of *value* for *node*, by the node's datatype."""
    if value is None:
        return None
    datatype = node.datatype
    if datatype == "string":
        return {
            language: {"value": text, "direction": "ltr"}
            for language, text in value.items()
        }
    if datatype == "reference":
        return [_list_item(ctx, item) for item in _as_list(value)]
    if datatype in ("resource-instance", "resource-instance-list"):
        return [
            {
                "resourceId": resolve(reference),
                "relationship": "",
                "inverseRelationship": "",
                "resourceXresourceId": "",
            }
            for reference in _as_list(value)
        ]
    if datatype == "date":
        memo = _memo(ctx)
        memo.factory = memo.factory or DataTypeFactory()
        return memo.factory.get_instance("date").transform_value_for_tile(value)
    if datatype in ("annotation", "geojson-feature-collection"):
        return {"type": "FeatureCollection", "features": [value]}
    raise ValueError(f"no writer for the datatype {datatype}")


def tile_data(ctx, op, resolve):
    """``{node id: value}`` of the tile *op* adds: the values of ``Op.values`` in the stored form of their node, every other node of the nodegroup ``None``.

    Texts become the string datatype's per-language value, list items the
    list of their ``build_tile_value()`` (``list_item_missing`` when one is
    gone), resources the list of relation objects Arches' resource-instance
    datatype takes (a single-valued node takes a list of one), dates the date
    datatype's ``transform_value_for_tile``, a zone a feature collection.
    *resolve* turns a stored id or a placeholder into the stored id.
    """
    data = {node: None for node in _group_nodes(ctx, _nodegroup(ctx, op))}
    for key, value in op.values.items():
        node = _node(ctx, key)
        data[str(node.nodeid)] = _node_value(ctx, node, value, resolve)
    return data


def _blank(value):
    if isinstance(value, dict) and value.get("type") == "FeatureCollection":
        return not value.get("features")
    return value in _EMPTY


def _fill_value(current, new):
    """``(value, changed)``: *new* set into *current* only where *current* is still empty (per language for a text)."""
    if isinstance(new, dict) and all(isinstance(v, dict) for v in new.values()):
        merged = dict(current) if isinstance(current, dict) else {}
        changed = False
        for language, entry in new.items():
            held = merged.get(language)
            if _blank(held.get("value") if isinstance(held, dict) else held):
                merged[language] = entry
                changed = True
        return merged, changed
    if _blank(current):
        return new, True
    return current, False


def _persist(run, tile, edit_type):
    """Save *tile* through Arches and name the run's user on its edit-log row; returns the digest of the stored data."""
    tile.validate([])
    with frames.trusted_writes():
        tile.save(index=False, transaction_id=run.transaction_id)
    attribute(run.transaction_id, tile.tileid, run.user, edit_type)
    return digest(TileModel.objects.get(pk=tile.tileid).data)


def _save_tile(run, tile, journal, role):
    """Add the new *tile* and journal it: its id, resource, role and digest."""
    journal["digests"][str(tile.tileid)] = _persist(run, tile, "tile create")
    journal["tiles"].append(
        {
            "id": str(tile.tileid),
            "resource": str(tile.resourceinstance_id),
            "role": role,
        }
    )


def created(run, model, key):
    """The id of the resource of *model* a row of *run* already wrote for *key* (a Component group, a spot or a row), or ``None``."""
    journals = AnalysisRow.objects.filter(
        run=run,
        state__in=plan.JOURNALED_STATES,
        written__resources__contains=[{"model": model, "key": key}],
    ).values_list("written", flat=True)[:1]
    for journal in journals:
        for made in journal["resources"]:
            if made["model"] == model and made["key"] == key:
                return made["id"]
    return None


def _claims(ctx):
    """What the context holds that planning a row adds to: restored when the row does not write."""
    return (
        set(ctx.planned_components),
        set(ctx.planned_samples),
        dict(ctx.planned_spots),
        len(ctx.taken),
        dict(ctx.resolved),
    )


def _restore(ctx, claims):
    components, samples, spots, taken, resolved = claims
    ctx.planned_components, ctx.planned_samples = set(components), set(samples)
    ctx.planned_spots = dict(spots)
    del ctx.taken[taken:]
    ctx.resolved.clear()
    ctx.resolved.update(resolved)


def _refusal(blockers):
    for code in (plan.BLOCK_NOT_CREATABLE, plan.BLOCK_NOT_EDITABLE):
        if code in blockers:
            return code
    return "not_ready"


def _stored_ids(ctx, row, ops):
    """The stored resources *ops* touch or link to, as ids."""
    found = {str(row.analysis_id)} if row.analysis_id else set()
    for op in ops:
        if not _placeholder(op.resource):
            found.add(op.resource)
        for key, value in op.values.items():
            node = _node(ctx, key)
            if node is not None and node.datatype.startswith("resource-instance"):
                found.update(
                    reference
                    for reference in _as_list(value)
                    if reference and not _placeholder(reference)
                )
    return found


def _lock(ids):
    """``{id: ResourceInstance}`` of the stored *ids* that exist, locked in id order."""
    rows = (
        ResourceInstance.objects.select_for_update(of=("self",), no_key=True)
        .select_related("resource_instance_lifecycle_state")
        .filter(pk__in=sorted(ids))
        .order_by("pk")
    )
    return {str(r.pk): r for r in rows}


def _lock_all(row, ids, held):
    """Lock *ids* (those not in *held*), refuse when one is gone; the recognised analysis is ``analysis_missing``, any other ``target_missing``."""
    wanted = set(ids) - set(held)
    if wanted:
        held.update(_lock(wanted))
    for stored in sorted(ids):
        if stored not in held:
            analysis = row.analysis_id is not None and stored == str(row.analysis_id)
            raise _Refused("analysis_missing" if analysis else "target_missing")


def _reload_tiles(ctx, analysis):
    """Replace the context's stored tiles of *analysis* by a fresh read (the caller holds its lock)."""
    wanted = {
        str(node.nodegroup_id)
        for node in ctx.nodes.values()
        if node is not None and node.nodegroup_id
    }
    fresh = defaultdict(list)
    for tile in TileModel.objects.filter(
        resourceinstance_id=analysis, nodegroup_id__in=wanted
    ).order_by("sortorder", "tileid"):
        fresh[str(tile.nodegroup_id)].append(tile)
    ctx.tiles[analysis] = fresh


def _create_resource(run, ctx, op, journal, key):
    resource = Resource(graph_id=ctx.graphs[op.model], principaluser_id=run.user.id)
    resource.save(user=run.user, index=False, transaction_id=run.transaction_id)
    stored = str(resource.pk)
    ctx.resolved[op.resource] = stored
    journal["resources"].append({"id": stored, "model": op.model, "key": key})
    if op.model == "analysis":
        journal["analysis"] = stored
    if run.options.get("embargo") and op.model in EMBARGOED_MODELS:
        transaction.on_commit(lambda: _record_restriction(stored, run.user))
        assign_perm(embargo.NO_ACCESS, anonymous_user(), resource)
        journal["embargo"].append(stored)


def _add_tile(run, ctx, op, journal, resolve):
    data = tile_data(ctx, op, resolve)
    tile = Tile(
        tileid=uuid.uuid4(),
        resourceinstance_id=resolve(op.resource),
        nodegroup_id=_nodegroup(ctx, op),
        data=data,
        sortorder=NOTE_SORTORDER if op.role == "note" else 0,
    )
    _save_tile(run, tile, journal, op.role)


def _fill_tile(run, ctx, op, journal, resolve):
    """Set the nodes of *op* that are still empty in the stored tile; a tile that is gone or has nothing empty any more is left."""
    tile = Tile.objects.filter(pk=op.tile).first()
    if tile is None:
        return
    old = copy.deepcopy(tile.data)
    changed = False
    for key, value in op.values.items():
        node = str(_node(ctx, key).nodeid)
        merged, did = _fill_value(
            tile.data.get(node), _node_value(ctx, _node(ctx, key), value, resolve)
        )
        if did:
            tile.data[node] = merged
            changed = True
    if not changed:
        return
    journal["digests"][str(tile.tileid)] = _persist(run, tile, "tile edit")
    journal["fills"].append(
        {
            "tile": str(tile.tileid),
            "resource": str(tile.resourceinstance_id),
            "old": old,
        }
    )


def _spot_of(row, ops):
    for op in ops:
        if op.kind == "tile" and op.model == "analysis" and op.role == "point":
            return {
                "key": plan.spot_key(row),
                "identifier": op.values["an_identifier"]["en"],
            }
    return None


def _execute(run, ctx, row, fresh):
    """Run the ops of *fresh* in order; returns the journal."""
    journal = {
        "action": fresh.action,
        "analysis": str(row.analysis_id) if row.analysis_id else None,
        "resources": [],
        "tiles": [],
        "fills": [],
        "digests": {},
        "embargo": [],
        "spot": _spot_of(row, fresh.ops) if fresh.action != "nothing" else None,
    }
    ops = list(fresh.ops)
    reused = set()
    for op in ops:
        if op.kind == "resource":
            found = created(run, op.model, op.resource.split(":", 2)[2])
            if found:
                ctx.resolved[op.resource] = found
                reused.add(op.resource)
    ops = [op for op in ops if op.resource not in reused]

    def resolve(reference):
        return ctx.resolved[reference] if _placeholder(reference) else reference

    for op in ops:
        if op.kind == "resource":
            _create_resource(run, ctx, op, journal, op.resource.split(":", 2)[2])
        elif op.kind == "tile":
            _add_tile(run, ctx, op, journal, resolve)
        else:
            _fill_tile(run, ctx, op, journal, resolve)
    return journal


def _refuse_hidden(run, row, stored):
    """Refuse the row when a stored resource it touches, or the run's Document, was restricted for the run's user since the plan.

    The Analysis the row completes is ``not_editable``, any other resource or
    the Document ``target_missing``. The hidden set is read once per chunk
    (``measurement_files.writer._hidden``).
    """
    hidden = files_writer._hidden(run)
    if row.analysis_id and str(row.analysis_id) in hidden:
        raise _Refused("not_editable")
    if str(run.document_id) in hidden or hidden.intersection(stored):
        raise _Refused("target_missing")


def _write_locked(run, ctx, row):
    """The body of ``write_row`` inside the row's savepoint: lock, plan again, execute; returns the journal."""
    before = _claims(ctx)
    preview = plan.plan_row(ctx, row)
    _restore(ctx, before)
    if preview.action == "blocked":
        raise _Refused(_refusal(preview.blockers))
    held = {}
    _lock_all(row, _stored_ids(ctx, row, preview.ops), held)
    if row.analysis_id:
        analysis = str(row.analysis_id)
        if not user_can_edit_resource(run.user, resource=held[analysis]):
            raise _Refused("not_editable")
        _reload_tiles(ctx, analysis)
    fresh = plan.plan_row(ctx, row)
    if fresh.action == "blocked":
        raise _Refused(_refusal(fresh.blockers))
    stored = _stored_ids(ctx, row, fresh.ops)
    _lock_all(row, stored, held)
    _refuse_hidden(run, row, stored)
    return _execute(run, ctx, row, fresh)


def _touched(journal):
    ids = {made["id"] for made in journal["resources"]}
    ids.update(made["resource"] for made in journal["tiles"])
    ids.update(made["resource"] for made in journal["fills"])
    return ids


def _record_restriction(stored, user):
    try:
        embargo.record_restriction(stored, by=user)
    except Exception:
        logger.exception("analysis write: recording an embargo failed")


def write_row(run, row_id, ctx, touched):
    """Write the row *row_id* of *run* in one transaction; returns its ``RowResult``.

    Locks the run (it must be ``writing``) then the row (it must be
    ``ready``), else writes nothing and answers the row's state. The ids of
    the resources created or touched join *touched* once the transaction
    commits; the caller indexes them. With ``options["embargo"]`` each created
    Analysis and Sample is hidden from the visitor through
    ``permission_backend.assign_perm`` and gets its ``Embargo`` row, set by the
    run's user, on commit (the callback is registered before the grant so it
    runs before the receiver that records a grant with no user).
    """
    claims = _claims(ctx)
    with transaction.atomic():
        state = (
            MeasurementRun.objects.select_for_update()
            .filter(pk=run.pk)
            .values_list("state", flat=True)
            .first()
        )
        row = AnalysisRow.objects.select_for_update().filter(pk=row_id, run=run).first()
        if row is None or state != "writing" or row.state != "ready":
            return RowResult(str(row_id), row.state if row else "")
        try:
            with transaction.atomic():
                journal = _write_locked(run, ctx, row)
        except SoftTimeLimitExceeded:
            _restore(ctx, claims)
            raise
        except _Refused as refused:
            error = refused.code
        except Exception:
            logger.exception("analysis write: a row failed")
            error = "write_failed"
        else:
            row.state, row.error, row.written = "written", "", journal
            if journal["analysis"]:
                row.analysis_id = journal["analysis"]
            row.save(
                update_fields=["state", "error", "written", "analysis_id", "updated_at"]
            )
            ids = _touched(journal)
            transaction.on_commit(lambda: touched.update(ids))
            outcome = {"create": "created", "complete": "completed"}.get(
                journal["action"]
            )
            if outcome:
                transaction.on_commit(lambda: metrics.analysis_row(outcome))
            return RowResult(str(row.pk), "written")
        _restore(ctx, claims)
        row.state, row.error = "failed", error
        row.save(update_fields=["state", "error", "updated_at"])
        transaction.on_commit(lambda: metrics.analysis_row("failed"))
        return RowResult(str(row.pk), "failed", error)


def _stop_requested(run):
    return MeasurementRun.objects.filter(pk=run.pk, stop_requested=True).exists()


def _pause(run):
    """Put a stopped run back to ``review``, what is written kept."""
    intake.transition(run.pk, "writing", "review", stop_requested=False)
    run.refresh_from_db()
    return False


@contextmanager
def _chunk_lock(run):
    """Hold the run's chunk lock for the block; yields whether it was taken.

    A PostgreSQL session advisory lock on the run: one call of ``write_run``
    works on a run at a time, whatever redelivers or re-sends the task, and a
    worker that dies releases it with its connection. The contexts of two
    chunks of one run would otherwise number the spots of a Component group
    from different pasts.
    """
    key = f"ms-analysis-write:{run.pk}"
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", [key])
        held = cursor.fetchone()[0]
    try:
        yield held
    finally:
        if held:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_unlock(hashtextextended(%s, 0))", [key]
                )


def _ready_rows(run, count):
    return list(
        AnalysisRow.objects.filter(run=run, state="ready").order_by("position", "id")[
            :count
        ]
    )


def _read_frames(run, rows):
    """``{service: Frame | None}`` of the images the *rows*' positions name, one read per distinct service.

    Reads the image descriptions over the network: called before any
    transaction of the chunk. A position the Document's manifest does not
    match names no service and is not read.
    """
    manifest_url, canvases = geometry.document_canvases(run.document_id)
    services = {}
    for row in rows:
        position = (row.cells.get("position") or {}).get("value")
        if not isinstance(position, Mapping):
            continue
        try:
            services[geometry.canvas_for(position, canvases)["image"]["service"]] = 1
        except (geometry.Unplaced, KeyError, TypeError):
            continue
    return geometry.frames_for(list(services), manifest_url) if services else {}


def _index(touched):
    """Index each resource of *touched* once through Arches; a resource that is gone is skipped, a failure is logged."""
    for resource_id in sorted(touched):
        try:
            Resource.objects.get(pk=resource_id).index()
        except ObjectDoesNotExist:
            continue
        except SoftTimeLimitExceeded:
            raise
        except Exception:
            logger.exception("analysis write: indexing failed")


def _write_rows(run, ctx, rows):
    """Write *rows* in order on one context, the stop flag read between rows; the touched resources are indexed whatever happens."""
    touched = set()
    stopped = False
    try:
        for index, row in enumerate(rows):
            if index and _stop_requested(run):
                stopped = True
                break
            write_row(run, row.pk, ctx, touched)
    finally:
        _index(touched)
    return _pause(run) if stopped else True


def _hand_files(run):
    """Give the files of the rows that were written to the files writer; keep every other file out of it.

    Idempotent, one transaction under the run lock. A ``prepared`` file whose
    row is ``written``, whose journal names an Analysis and whose outcome is
    readable, and which is not set aside, is ``ready`` for that Analysis; any
    other ``prepared`` file that was ``ready`` (its row failed, was never
    ready, or it has none) goes back to ``pending``.
    """
    with transaction.atomic():
        MeasurementRun.objects.select_for_update().filter(pk=run.pk).first()
        analyses = {
            row_id: (written or {}).get("analysis")
            for row_id, written in AnalysisRow.objects.filter(
                run=run, state="written"
            ).values_list("pk", "written")
        }
        items = MeasurementItem.objects.select_for_update().filter(
            run=run, state="prepared"
        )
        for item in items.exclude(decision="aside"):
            analysis = analyses.get(item.row_id)
            if analysis and item.outcome in READABLE_OUTCOMES:
                if (str(item.chosen_analysis_id), item.decision) != (analysis, "ready"):
                    item.chosen_analysis_id, item.decision = analysis, "ready"
                    item.save(update_fields=["chosen_analysis_id", "decision"])
            elif item.decision == "ready":
                item.decision = "pending"
                item.save(update_fields=["decision"])


def _fail_rows(rows, error):
    """Fail the ``ready`` *rows* (a list of rows or a queryset of them) with *error* in one statement."""
    if not hasattr(rows, "update"):
        rows = AnalysisRow.objects.filter(pk__in=[r.pk for r in rows])
    rows.filter(state="ready").update(state="failed", error=error)


def _write_phase(run, chunk):
    if _stop_requested(run):
        return _pause(run)
    rows = _ready_rows(run, chunk or ROW_CHUNK)
    if rows and not files_writer.user_may_work(run):
        _fail_rows(AnalysisRow.objects.filter(run=run, state="ready"), "not_editable")
        rows = []
    if not rows:
        _hand_files(run)
        return files_writer.write_run(run, chunk=chunk)
    try:
        ctx = plan.context(run, _read_frames(run, rows))
    except PermissionDenied:
        _fail_rows(rows, "target_missing")
        return True
    return _write_rows(run, ctx, rows)


def write_run(run, *, chunk=None):
    """Write one chunk of *run* synchronously; returns whether work remains.

    Same contract as ``measurement_files.writer.write_run``: ``False`` when the
    run is not ``writing``, when a stop was requested (the run goes back to
    ``review``, what is written kept) or at the end; ``intake.WAIT`` (truthy)
    when another call holds the run; otherwise truthy. While rows are
    ``ready``, one call takes the first ``chunk`` (``ROW_CHUNK``) of them by
    position, reads the images they name before any transaction, writes each on
    one context and indexes what was touched; it answers truthy even after the
    last row, the files and the end of the run being the next calls. When no
    row is ``ready`` the files of the written rows are handed over
    (``_hand_files``) and the files writer takes the call: it writes them, ends
    the run and notifies its owner. ``SoftTimeLimitExceeded`` rises after the
    index pass, the row it interrupted staying ``ready``; a Document the user
    can no longer read fails the chunk's rows (``target_missing``). The
    heartbeat is set at the start and the end of the call. The rights of the
    run's user are read again at each chunk (``files_writer.user_may_work``): an
    account that is disabled or no longer in « Resource Editor » fails every
    ``ready`` row with ``not_editable`` and the call goes on to the files.
    """
    if run.kind != RUN_KIND:
        raise ValueError("wrong_kind")
    run.refresh_from_db()
    run._ms_permitted = {}
    if run.state != "writing":
        return False
    with _chunk_lock(run) as held:
        if not held:
            return intake.WAIT
        intake.beat(run.pk)
        try:
            return _write_phase(run, chunk)
        finally:
            intake.beat(run.pk)
