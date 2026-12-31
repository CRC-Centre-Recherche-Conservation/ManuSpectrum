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

The tiles of a resource the row creates are inserted in bulk when nothing
Arches runs on a single tile save could act on them (``_bulk_tile``,
``ANALYSIS_BATCH_BULK_WRITE``); every other tile, including each tile added
to a stored resource, goes through ``Tile.save``.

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
     "embargo": [resource ids], "spot": {"key", "identifier"} or None,
     "whole_document": the row creates an Analysis observing the Document itself,
     "to_translate": how many notes the row stored in the run's language only,
     "files": [File ids of the macro/micro views the row stored; present only then]}

``key`` is what the plan's placeholder ``new:<model>:<key>`` carries, so a
later chunk, a retry or another context finds the resource again
(``created``, ``plan.context``).

``write_run`` is the phase of a whole run, called by the Celery task
``manuspectrum.analysis_write``: chunks of ``ROW_CHUNK`` rows, then the files.
"""

import copy
import logging
import mimetypes
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import F, Func, JSONField, Value
from django.utils import timezone
from elasticsearch import ConnectionError as SearchConnectionError
from elasticsearch import ConnectionTimeout

from arches.app.datatypes.datatypes import DataTypeFactory
from arches.app.models.models import (
    ConstraintModel,
    Function,
    FunctionXGraph,
    IIIFManifest,
    Node,
    NodeGroup,
    ResourceInstance,
    TileModel,
)
from arches.app.models.resource import Resource
from arches.app.models.tile import Tile
from arches.app.utils.permission_backend import assign_perm, user_can_edit_resource
from arches.extensions.controlled_lists.models import ListItem

from manuspectrum.accounts import embargo
from manuspectrum.analysis_batches import geometry, manifests, plan
from manuspectrum.analysis_batches import rows as batch_rows
from manuspectrum.analysis_batches.intake import check_kind
from manuspectrum.analysis_batches.sources.files import READABLE_OUTCOMES
from manuspectrum.constants.analysis_batches import IMAGES_WAITING
from manuspectrum.iiif import frame_writes
from manuspectrum.measurement_files import intake, staging
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.writer import (
    Refused,
    digest,
    pause,
    save_tile,
    stop_requested,
)
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from manuspectrum.observability import metrics
from manuspectrum.utils import bulk_tiles
from manuspectrum.utils.file_entries import build_file_entry
from manuspectrum.utils.public_visibility import anonymous_user
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.utils.values import present

logger = logging.getLogger(__name__)

UNREACHABLE = (SearchConnectionError, ConnectionTimeout)
"""Errors that mean the search engine cannot be reached: no further attempt of the pass is worth making."""

ROW_ERRORS = (
    "not_ready",
    "not_editable",
    "not_creatable",
    "analysis_missing",
    "target_missing",
    "list_item_missing",
    "write_failed",
    "not_permitted",
    "image_service",
    "image_format",
)
"""``error`` codes of a row the writer refused or could not write. The last three
are those of a written row whose images could not be published (``_write_images``)."""

ROW_CHUNK = 5
IMAGING_ROLE = "imaging"
VIEW_ROLE = "micro"
ALREADY_PROVIDED = "already_provided"
NOTE_SORTORDER = 1
_NODE_OF_KEY = {"target": "component_observed"}


@dataclass
class RowResult:
    row_id: str
    state: str
    error: str = ""


@dataclass
class _Memo:
    """What one chunk reads once: the tile values of list items, the nodes of a nodegroup, the datatype factory, and what decides whether a tile may go in bulk (the graph functions per graph, a global function, the constraint and file facts per nodegroup, the nodes per graph)."""

    items: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    factory: object = None
    functions: dict = field(default_factory=dict)
    global_function: object = None
    facts: dict = field(default_factory=dict)
    nodes: dict = field(default_factory=dict)
    nodegroups: dict = field(default_factory=dict)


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
    """The nodegroup *op* writes (``plan.op_group``)."""
    return plan.op_group(ctx, op)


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
            raise Refused("list_item_missing")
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
        features = value if isinstance(value, list) else [value]
        return {"type": "FeatureCollection", "features": features}
    if datatype == "file-list":
        return list(value)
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
    return not present(value)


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
    """Save *tile* through Arches, trusted for the zones it carries; returns the digest of the stored data."""
    return save_tile(tile, run.transaction_id, run.user, edit_type, trusted=True)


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


@dataclass
class _Bulk:
    """What one row inserts in bulk: the resources it created, the tiles staged for the next insert (parents first) and, per resource, the tiles inserted whose edit-log rows are written last."""

    made: dict = field(default_factory=dict)
    staged: list = field(default_factory=list)
    inserted: dict = field(default_factory=dict)


def _graph_functions(ctx, graph_id):
    """The ``triggering_nodegroups`` of each graph function Arches could run on a tile of *graph_id*, read once per chunk.

    The rule of ``Tile._getFunctionClassInstances``: a ``FunctionXGraph`` of
    the graph that is not of type ``primarydescriptors``.
    """
    memo = _memo(ctx)
    if graph_id not in memo.functions:
        memo.functions[graph_id] = [
            (config or {}).get("triggering_nodegroups")
            for config in FunctionXGraph.objects.filter(graph_id=graph_id)
            .exclude(function__functiontype="primarydescriptors")
            .values_list("config", flat=True)
        ]
    return memo.functions[graph_id]


def _function_runs(ctx, graph_id, group):
    """Whether a graph function (one triggered by *group* or by every nodegroup) or a global function runs on a tile of *group*."""
    memo = _memo(ctx)
    if memo.global_function is None:
        memo.global_function = Function.objects.filter(functiontype="global").exists()
    if memo.global_function:
        return True
    return any(
        isinstance(triggers, list) and (triggers == [] or group in triggers)
        for triggers in _graph_functions(ctx, graph_id)
    )


def _group_facts(ctx, group):
    """``(constrained, holds_files)`` of *group*: its card carries a unique constraint, one of its nodes is a file list. Read once per chunk."""
    memo = _memo(ctx)
    if group not in memo.facts:
        memo.facts[group] = (
            ConstraintModel.objects.filter(card__nodegroup_id=group).exists(),
            Node.objects.filter(nodegroup_id=group, datatype="file-list").exists(),
        )
    return memo.facts[group]


def _nodegroup_row(ctx, group):
    """The ``NodeGroup`` of *group*, read once per chunk: a tile built with it does not fetch it again for each check ``Tile`` runs."""
    memo = _memo(ctx)
    if group not in memo.nodegroups:
        memo.nodegroups[group] = NodeGroup.objects.get(pk=group)
    return memo.nodegroups[group]


def _bulk_tile(ctx, bulk, tile):
    """Whether the new *tile* is inserted in bulk rather than saved by ``Tile.save``.

    Only a tile of a resource this row created, on which nothing runs that a
    bulk insert skips: no graph function and no global function triggered by
    its nodegroup (``_function_runs``), no unique constraint on its card (the
    check reads the tiles already stored, and a bulk insert has stored none of
    its siblings), no file list, no annotation or geometry zone (the tile
    ``pre_save`` receiver of ``iiif.frame_writes`` acts on those).
    """
    if not getattr(settings, "ANALYSIS_BATCH_BULK_WRITE", True):
        return False
    graph_id = bulk.made.get(str(tile.resourceinstance_id), (None,))[0]
    if graph_id is None:
        return False
    group = str(tile.nodegroup_id)
    constrained, holds_files = _group_facts(ctx, group)
    return not (
        constrained
        or holds_files
        or _function_runs(ctx, graph_id, group)
        or frame_writes.holders(tile)
    )


def _stage_tile(ctx, bulk, tile):
    """Run on *tile*, through Arches, what ``Tile.save`` runs before its insert, then hold it for ``_insert_staged``.

    ``validate``, the datatypes' ``pre_tile_save``, ``check_for_missing_nodes``,
    ``check_for_constraint_violation`` and ``populate_missing_nodes``, in the
    order of ``Tile.save`` (a refusal raises as it does there).

    Raises ``ValueError`` when the tile's serialized graph gives no node table
    or a key of ``tile.data`` is not a node of it: ``Tile.save`` fails on such
    a tile (it reads each node of ``tile.data`` in the serialized graph).
    """
    memo = _memo(ctx)
    memo.factory = memo.factory or DataTypeFactory()
    graph_id = bulk.made[str(tile.resourceinstance_id)][0]
    if graph_id not in memo.nodes:
        memo.nodes[graph_id] = bulk_tiles.nodes_by_id(tile.serialized_graph)
    nodes = memo.nodes[graph_id]
    if not nodes or any(str(key) not in nodes for key in tile.data):
        raise ValueError("a node of the tile is not in the serialized graph")
    tile.validate([])
    bulk_tiles.run_hook([tile], memo.nodes[graph_id], memo.factory, "pre_tile_save")
    tile.check_for_missing_nodes()
    tile.check_for_constraint_violation()
    tile.populate_missing_nodes()
    bulk.staged.append(tile)


def _insert_staged(ctx, bulk):
    """Insert the staged tiles with one ``bulk_create`` (parents first) and run their ``post_tile_save`` hooks, each tile after the whole insert.

    The hooks give the resource-instance datatype its ``resource_x_resource``
    rows. A ``Tile.save`` of the row's other tiles, a descriptor refresh or
    the end of the row waits for this insert: call it first.
    """
    if not bulk.staged:
        return
    staged, bulk.staged = bulk.staged, []
    TileModel.objects.bulk_create(
        [
            TileModel(
                tileid=tile.tileid,
                resourceinstance_id=tile.resourceinstance_id,
                nodegroup_id=tile.nodegroup_id,
                parenttile_id=tile.parenttile_id,
                data=tile.data,
                sortorder=tile.sortorder,
                provisionaledits=tile.provisionaledits,
            )
            for tile in staged
        ]
    )
    for tile in staged:
        bulk.inserted.setdefault(str(tile.resourceinstance_id), []).append(tile)
        tile.datatype_post_save_actions()


def _finish_bulk(run, ctx, bulk, journal):
    """End of a row's bulk write: insert what is staged, refresh the descriptors, then write the ``tile create`` edit-log rows with the run's user and transaction id and read the digests back.

    A row that inserted at least one tile in bulk refreshes the descriptors of
    every record it wrote to, once, at the end: first the records it created,
    in creation order (a Sample is named before the Analysis that cites it),
    whether or not they received bulk tiles, then the stored records it added
    a tile to or filled, in journal order, each once (the row holds their
    lock). Each tile ``Tile.save`` wrote refreshed its own record as it went,
    before the later records of the row were named: a name or description
    that reads another record is only right after this pass. A row that
    inserted nothing in bulk is left as ``Tile.save`` left it.

    ``Tile.save`` writes no ``note`` on the rows of a tile it is not told is a
    resource creation, and the rows here carry none either.
    """
    _insert_staged(ctx, bulk)
    if not bulk.inserted:
        return
    stored = []
    for entry in [*journal["tiles"], *journal["fills"]]:
        resource = entry["resource"]
        if resource not in bulk.made and resource not in stored:
            stored.append(resource)
    fresh = Resource.objects.select_related("graph__publication").in_bulk(
        [*bulk.made, *stored]
    )
    fresh = {str(pk): resource for pk, resource in fresh.items()}
    bulk_tiles.save_descriptors(
        [fresh[pk] for pk in [*bulk.made, *stored] if pk in fresh]
    )
    for pk in bulk.made:
        if pk in bulk.inserted:
            bulk_tiles.write_edit_log(
                bulk.inserted[pk],
                fresh[pk],
                run.user,
                run.transaction_id,
                note=None,
            )
    ids = [tile.tileid for tiles in bulk.inserted.values() for tile in tiles]
    for tile_id, data in TileModel.objects.filter(pk__in=ids).values_list(
        "tileid", "data"
    ):
        journal["digests"][str(tile_id)] = digest(data)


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


def lock_resources(ids):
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
        held.update(lock_resources(wanted))
    for stored in sorted(ids):
        if stored not in held:
            analysis = row.analysis_id is not None and stored == str(row.analysis_id)
            raise Refused("analysis_missing" if analysis else "target_missing")


def _reload_tiles(ctx, analysis):
    """Replace the context's stored tiles of *analysis* by a fresh read (the caller holds its lock)."""
    ctx.tiles[analysis] = plan.read_tiles([analysis], set(ctx.parents))[analysis]


def _create_resource(run, ctx, op, journal, key, bulk):
    resource = Resource(graph_id=ctx.graphs[op.model], principaluser_id=run.user.id)
    resource.save(user=run.user, index=False, transaction_id=run.transaction_id)
    stored = str(resource.pk)
    bulk.made[stored] = (str(ctx.graphs[op.model]), resource)
    ctx.resolved[op.resource] = stored
    journal["resources"].append({"id": stored, "model": op.model, "key": key})
    if op.model == "analysis":
        journal["analysis"] = stored
    if (
        run.options.get("embargo")
        and op.model not in settings.SHARED_RECORD_GRAPH_SLUGS
    ):
        transaction.on_commit(lambda: _record_restriction(stored, run.user))
        assign_perm(embargo.NO_ACCESS, anonymous_user(), resource)
        journal["embargo"].append(stored)


def _parent_tile(ctx, resource, group, placed):
    """The id of the tile *group*'s parent nodegroup holds on *resource*: the one this row wrote, else the stored one (first by sort order), else ``None``."""
    parent = ctx.parents.get(group)
    if parent is None:
        return None
    if (resource, parent) in placed:
        return placed[(resource, parent)]
    return (
        TileModel.objects.filter(resourceinstance_id=resource, nodegroup_id=parent)
        .order_by("sortorder", "tileid")
        .values_list("tileid", flat=True)
        .first()
    )


def _add_tile(run, ctx, op, journal, resolve, placed, bulk):
    """Add the tile *op* describes and journal it.

    A tile of a nested card hangs under the tile of its parent nodegroup on
    the same resource (``_parent_tile``; the ops are ordered parents first);
    *placed* records the tile this row added per ``(resource, nodegroup)``.
    A tile that goes in bulk (``_bulk_tile``) is staged and inserted with the
    others (``_insert_staged``); any other tile first waits for the staged
    ones, so its parent and its siblings are stored, then is saved.
    """
    group = _nodegroup(ctx, op)
    resource = resolve(op.resource)
    held = bulk.made.get(resource)
    tile = Tile(
        tileid=uuid.uuid4(),
        **(
            {"resourceinstance": held[1], "nodegroup": _nodegroup_row(ctx, group)}
            if held
            else {"resourceinstance_id": resource, "nodegroup_id": group}
        ),
        parenttile_id=_parent_tile(ctx, resource, group, placed),
        data=tile_data(ctx, op, resolve),
        sortorder=NOTE_SORTORDER if op.role == "note" else 0,
    )
    if _bulk_tile(ctx, bulk, tile):
        _stage_tile(ctx, bulk, tile)
        journal["tiles"].append(
            {"id": str(tile.tileid), "resource": resource, "role": op.role}
        )
    else:
        _insert_staged(ctx, bulk)
        _save_tile(run, tile, journal, op.role)
    placed.setdefault((resource, group), str(tile.tileid))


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


def _view_entries(run, op, journal, created):
    """The ``file-list`` entries of the views *op* names: each staged image stored as a ``File`` (listed in *created* and in ``journal["files"]``) and described the way the file widget does.

    ``Refused("write_failed")`` when a staged image is gone.
    """
    wanted = op.values[VIEW_ROLE]
    found = {
        str(item.pk): item
        for item in MeasurementItem.objects.filter(run=run, pk__in=wanted)
    }
    entries = []
    for item_id in wanted:
        item = found.get(item_id)
        if item is None:
            raise Refused("write_failed")
        try:
            data = staging.read(run.id, item.staged_name)
        except FileNotFoundError:
            raise Refused("write_failed")
        stored = files_writer._stored(
            created,
            f"{item.id}-{staging.bounded_name(staging.safe_name(item.source_name))}",
            data,
        )
        journal.setdefault("files", []).append(str(stored.fileid))
        entries.append(
            build_file_entry(
                file_id=stored.fileid,
                name=item.source_name,
                path=stored.path.name,
                size=len(data),
                content_type=mimetypes.guess_type(item.source_name)[0]
                or "application/octet-stream",
                last_modified=int(time.time() * 1000),
            )
        )
    return entries


def _drop_bytes(stored):
    """Remove the bytes of the ``File`` rows in *stored* (their rows go with the rolled-back transaction)."""
    for row in stored:
        if row.path and row.path.name:
            row.path.storage.delete(row.path.name)


def _spot_of(row, ops):
    for op in ops:
        if op.kind == "tile" and op.model == "analysis" and op.role == "point":
            return {
                "key": plan.spot_key(row),
                "identifier": op.values["an_identifier"][settings.LANGUAGE_CODE],
            }
    return None


def _depth(ctx, op):
    """How many ancestors the nodegroup of a ``tile`` op has (0 for any other op): the sort key that puts parents before children."""
    if op.kind != "tile":
        return 0
    depth, group = 0, ctx.parents.get(_nodegroup(ctx, op))
    while group:
        depth, group = depth + 1, ctx.parents.get(group)
    return depth


def _execute(run, ctx, row, fresh):
    """Run the ops of *fresh* in order, parents of nested cards first; returns the journal."""
    journal = {
        "action": fresh.action,
        "analysis": str(row.analysis_id) if row.analysis_id else None,
        "resources": [],
        "tiles": [],
        "fills": [],
        "digests": {},
        "embargo": [],
        "spot": _spot_of(row, fresh.ops) if fresh.action != "nothing" else None,
        "whole_document": fresh.action == "create"
        and plan.WARN_TARGETS_DOCUMENT in fresh.warnings,
        "to_translate": sum(
            op.kind == "tile" and op.role == "note" for op in fresh.ops
        ),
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
    pending = [op for op in ops if op.kind == "tile" and op.role == IMAGING_ROLE]
    ops = [op for op in ops if op not in pending]
    if pending:
        journal["manifest"] = {
            "globalid": None,
            "files": [],
            "items": [],
            "todo": [str(item.id) for item in ctx.images.get(str(row.id), ())],
            "done": False,
        }

    def resolve(reference):
        return ctx.resolved[reference] if _placeholder(reference) else reference

    placed, bulk, kept_files = {}, _Bulk(), []
    try:
        for op in sorted(ops, key=lambda op: _depth(ctx, op)):
            if op.kind == "resource":
                _create_resource(
                    run, ctx, op, journal, op.resource.split(":", 2)[2], bulk
                )
            elif op.kind == "tile":
                if op.role == VIEW_ROLE:
                    op = replace(
                        op,
                        values={VIEW_ROLE: _view_entries(run, op, journal, kept_files)},
                    )
                _add_tile(run, ctx, op, journal, resolve, placed, bulk)
            else:
                _fill_tile(run, ctx, op, journal, resolve)
        _finish_bulk(run, ctx, bulk, journal)
    except BaseException:
        _drop_bytes(kept_files)
        raise
    return journal


def _refuse_hidden(run, row, stored):
    """Refuse the row when a stored resource it touches, or the run's Document, was restricted for the run's user since the plan.

    The Analysis the row completes is ``not_editable``, any other resource or
    the Document ``target_missing``. The hidden set is read once per chunk
    (``measurement_files.writer._hidden``).
    """
    hidden = files_writer.hidden_ids(run)
    if row.analysis_id and str(row.analysis_id) in hidden:
        raise Refused("not_editable")
    if str(run.document_id) in hidden or hidden.intersection(stored):
        raise Refused("target_missing")


def _write_locked(run, ctx, row):
    """The body of ``write_row`` inside the row's savepoint: lock, plan again, execute; returns the journal."""
    before = _claims(ctx)
    preview = plan.plan_row(ctx, row)
    _restore(ctx, before)
    if preview.action == "blocked":
        raise Refused(_refusal(preview.blockers))
    held = {}
    _lock_all(row, _stored_ids(ctx, row, preview.ops), held)
    if row.analysis_id:
        analysis = str(row.analysis_id)
        if not user_can_edit_resource(run.user, resource=held[analysis]):
            raise Refused("not_editable")
        _reload_tiles(ctx, analysis)
    fresh = plan.plan_row(ctx, row)
    if fresh.action == "blocked":
        raise Refused(_refusal(fresh.blockers))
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
        except Refused as refused:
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


@contextmanager
def chunk_lock(key):
    """Hold the PostgreSQL session advisory lock *key* for the block; yields whether it was taken.

    A worker that dies releases it with its connection. The write holds one
    per Document (``write_key``), the undo one per run: a lock is what makes
    the chunks it names run one at a time, whatever redelivers or re-sends a
    task.
    """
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


def write_key(run):
    """The chunk lock key of *run*'s writes: its Document (every run has one).

    Spots are numbered from the identifiers the Document holds when a chunk's
    context is built; two campaigns on one Document write one chunk at a
    time, each building its context after the other's commit.
    """
    return f"ms-analysis-write:doc:{run.document_id}"


def _skipped(run):
    """The ids of the rows the write leaves alone: those the plan blocks.

    Read from ``run.options["write_skipped"]``, which the write and retry
    routes set (the dry run's blocked rows, or ``None``); when it is absent
    the run is planned once and the answer kept. A Document the user can no
    longer read plans nothing: no row is skipped and the chunk fails its rows.
    """
    found = run.options.get("write_skipped")
    if found is None:
        try:
            found = sorted(plan.blocked_ids(plan.plan_run(run)))
        except PermissionDenied:
            return []
        batch_rows.set_options(run, write_skipped=found)
    return found


def _ready_rows(run, count, skipped=()):
    return list(
        AnalysisRow.objects.filter(run=run, state="ready")
        .exclude(pk__in=skipped)
        .order_by("position", "id")[:count]
    )


def _read_frames(run, rows):
    """``{service: Frame | None}`` of the images the *rows*' positions and the export's component zones name, one read per distinct service.

    Reads the image descriptions over the network: called before any
    transaction of the chunk. A position the Document's manifest does not
    match names no service and is not read.
    """
    manifest_url, canvases = geometry.document_canvases(run.document_id)
    services = geometry.services_of(rows, canvases, plan.zone_positions(run.options))
    return geometry.frames_for(services, manifest_url) if services else {}


def _index_pass(touched):
    """``(done, reachable)``: the ids of *touched* indexed, and whether the search engine answered.

    ``reachable`` is false at the first connection-level error
    (``elasticsearch.ConnectionError`` / ``ConnectionTimeout``): the pass
    stops there, since every further attempt would fail the same way.
    """
    try:
        return files_writer.index_batch(touched), True
    except SoftTimeLimitExceeded:
        raise
    except UNREACHABLE:
        logger.exception("analysis write: the search engine is unreachable")
        return set(), False
    except Exception:
        logger.exception("analysis write: indexing failed")
    done = set()
    for resource_id in sorted(touched):
        try:
            done |= files_writer.index_batch({resource_id})
        except SoftTimeLimitExceeded:
            raise
        except UNREACHABLE:
            logger.exception("analysis write: the search engine is unreachable")
            return done, False
        except Exception:
            logger.exception("analysis write: indexing one resource failed")
    return done, True


def index_resources(touched):
    """Index the resources of *touched* in one bulk pass (``files_writer.index_batch``); returns the ids that are done.

    Done is every id (indexed, or gone from the database). When the pass
    fails, which is logged, each id is indexed alone, so one resource that
    cannot be indexed leaves out only itself; the rows whose records are not
    all done stay unmarked for ``_index_pending``. A connection-level error
    (search engine unreachable or timing out) ends the pass at once with what
    is done, so an outage costs one attempt per call.
    ``SoftTimeLimitExceeded`` is raised.
    """
    return _index_pass(touched)[0]


def _mark_indexed(rows, done):
    """Set ``"indexed": true`` in the journal of each of *rows* (``AnalysisRow`` with their journal loaded) whose resources are all in *done*; one statement."""
    ids = [
        row.pk
        for row in rows
        if row.written is not None and _touched(row.written) <= done
    ]
    if ids:
        AnalysisRow.objects.filter(pk__in=ids).update(
            written=Func(
                F("written"),
                Value({"indexed": True}, output_field=JSONField()),
                arg_joiner=" || ",
                template="%(expressions)s",
                output_field=JSONField(),
            )
        )


def _index_pending(run):
    """Index the records of ``written`` rows whose journal lacks ``indexed``, ``ROW_CHUNK`` rows per pass.

    Called at the start of every chunk and at the hand-over: a chunk killed
    between a row's commit and its index pass leaves its rows unmarked, and
    the next call indexes them first. A row that stays unmarked after its pass
    is skipped, so the rows behind it are reached; an unreachable search
    engine ends the call.
    """
    skipped = []
    while True:
        rows = list(
            AnalysisRow.objects.filter(run=run, state="written")
            .exclude(written__has_key="indexed")
            .exclude(pk__in=skipped)
            .order_by("position", "id")[:ROW_CHUNK]
        )
        if not rows:
            return
        touched = set()
        for row in rows:
            touched |= _touched(row.written or {})
        done, reachable = _index_pass(touched)
        _mark_indexed(rows, done)
        if not reachable:
            return
        skipped.extend(
            row.pk for row in rows if not _touched(row.written or {}) <= done
        )


def _write_rows(run, ctx, rows):
    """Write *rows* in order on one context, the stop flag read between rows; the touched resources are indexed whatever happens, and the rows whose records all are indexed are marked."""
    touched = set()
    wrote = []
    stopped = False
    try:
        for index, row in enumerate(rows):
            if index and stop_requested(run):
                stopped = True
                break
            if write_row(run, row.pk, ctx, touched).state == "written":
                wrote.append(row.pk)
    finally:
        done = index_resources(touched)
        _mark_indexed(AnalysisRow.objects.filter(pk__in=wrote, state="written"), done)
    return pause(run) if stopped else True


def _hand_files(run):
    """Give the files of the rows that were written to the files writer; keep every other file out of it.

    Idempotent, one transaction under the run lock. A ``prepared`` file whose
    row is ``written``, whose journal names an Analysis and whose outcome is
    readable, and which is not set aside, is ``ready`` for that Analysis; any
    other ``prepared`` file that was ``ready`` (its row failed, was never
    ready, or it has none) goes back to ``pending``. A file the Analysis
    already holds (cause ``already_provided``) is a question: it is handed
    over only once the person has decided to add it, and stays ``pending``
    before that. The answer « add » is kept where the hand-over cannot erase
    it, ``options["added_files"]`` (item ids, written by the decisions view
    and read here from the locked run): an ``already_provided`` file is
    decided when its ``decision`` is ``ready`` or its id is in that list (the
    answer of a row that failed once and is retried).
    """
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().filter(pk=run.pk).first()
        added = set((locked.options if locked else run.options).get("added_files", ()))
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
                if (
                    item.cause == ALREADY_PROVIDED
                    and item.decision != "ready"
                    and str(item.id) not in added
                ):
                    continue
                if (str(item.chosen_analysis_id), item.decision) != (analysis, "ready"):
                    item.chosen_analysis_id, item.decision = analysis, "ready"
                    item.save(update_fields=["chosen_analysis_id", "decision"])
            elif item.decision == "ready":
                item.decision = "pending"
                item.save(update_fields=["decision"])


def _fail_rows(rows, error):
    """Fail the ``ready`` *rows* (a list of rows or a queryset of them) with *error* in one statement.

    Each row failed counts ``metrics.analysis_row("failed")`` once, after commit.
    """
    if not hasattr(rows, "update"):
        rows = AnalysisRow.objects.filter(pk__in=[r.pk for r in rows])
    failed = rows.filter(state="ready").update(state="failed", error=error)
    for _ in range(failed):
        transaction.on_commit(lambda: metrics.analysis_row("failed"))


def _images_waiting(run):
    return AnalysisRow.objects.filter(run=run).filter(IMAGES_WAITING)


def reset_image_failures(run) -> int:
    """Put the written rows whose images failed to publish back to waiting; returns how many.

    The row keeps its Analysis and its journal; the next write publishes its
    images again from the first.
    """
    return (
        AnalysisRow.objects.filter(
            run=run, state="written", written__manifest__done=False
        )
        .exclude(error="")
        .update(error="", updated_at=timezone.now())
    )


def _reset_manifest(run, row):
    """Remove the manifest the journal of *row* names (and any the run made that no journal names) and put its images back to do, in their order."""
    journal = row.written
    state = journal["manifest"]
    named = (
        list(IIIFManifest.objects.filter(globalid=state["globalid"]))
        if state["globalid"]
        else []
    )
    for manifest in [*named, *manifests.leftovers(run)]:
        manifests.remove(manifest)
    manifests.forget_inflight(run, [row])
    state.update(
        globalid=None, files=[], items=[], todo=[*state["items"], *state["todo"]]
    )
    row.save(update_fields=["written", "updated_at"])


def _fail_images(run, row, code):
    """Leave *row* written without its images: no manifest stays online, the error says why."""
    row.refresh_from_db()
    _reset_manifest(run, row)
    row.error = code
    row.save(update_fields=["error", "updated_at"])
    transaction.on_commit(lambda: metrics.analysis_image("failed"))


def _layer_tiles(tile):
    """The tiles below *tile*, nearest first: what the imaging-layers function added under the manifest tile."""
    found, frontier = [], [tile.tileid]
    while frontier:
        level = list(
            TileModel.objects.filter(parenttile_id__in=frontier).order_by(
                "sortorder", "tileid"
            )
        )
        found.extend(level)
        frontier = [child.tileid for child in level]
    return found


def _attach_manifest(run, row, manifest):
    """Write the tile that names *manifest* on the row's Analysis, journal it and the layer tiles Arches' function proposed, and end the row's images, in one transaction.

    The Analysis is locked and its rights read again; the tile hangs under the
    stored tile of its parent card. The journal loses ``indexed`` so the next
    chunk indexes the Analysis again.
    """
    node = role_node(*ROLES[IMAGING_ROLE])
    group = str(node.nodegroup_id)
    with transaction.atomic():
        row = AnalysisRow.objects.select_for_update().get(pk=row.pk)
        analysis = str(row.analysis_id)
        held = lock_resources({analysis})
        if analysis not in held:
            raise Refused("analysis_missing")
        if not user_can_edit_resource(run.user, resource=held[analysis]):
            raise Refused("not_editable")
        _refuse_hidden(run, row, {analysis})
        if TileModel.objects.filter(
            resourceinstance_id=analysis, nodegroup_id=group
        ).exists():
            raise Refused("write_failed")
        parent = (
            NodeGroup.objects.filter(pk=group)
            .values_list("parentnodegroup_id", flat=True)
            .first()
        )
        parent_tile = (
            TileModel.objects.filter(resourceinstance_id=analysis, nodegroup_id=parent)
            .order_by("sortorder", "tileid")
            .values_list("tileid", flat=True)
            .first()
            if parent
            else None
        )
        data = {
            str(pk): None
            for pk in Node.objects.filter(nodegroup_id=group)
            .exclude(datatype="semantic")
            .values_list("nodeid", flat=True)
        }
        data[str(node.nodeid)] = f"/manifest/{manifest.globalid}"
        tile = Tile(
            tileid=uuid.uuid4(),
            resourceinstance_id=analysis,
            nodegroup_id=group,
            parenttile_id=parent_tile,
            data=data,
            sortorder=0,
        )
        journal = row.written
        _save_tile(run, tile, journal, IMAGING_ROLE)
        for layer in _layer_tiles(tile):
            journal["digests"][str(layer.tileid)] = digest(layer.data)
            journal["tiles"].append(
                {
                    "id": str(layer.tileid),
                    "resource": analysis,
                    "role": "layer",
                }
            )
        journal.pop("indexed", None)
        journal["manifest"]["done"] = True
        row.written = journal
        row.save(update_fields=["written", "updated_at"])


def _publish_next(run, row):
    """Make the next image of *row* public: one view call, then the journal; the last image also ends the row (``_attach_manifest``)."""
    state = row.written["manifest"]
    manifest = None
    if state["globalid"] is None:
        for leftover in manifests.leftovers(run):
            manifests.remove(leftover)
    else:
        manifest = IIIFManifest.objects.filter(globalid=state["globalid"]).first()
        if manifest is None or manifests.canvas_count(manifest) != len(state["items"]):
            _reset_manifest(run, row)
            state, manifest = row.written["manifest"], None
    if state.get("inflight"):
        manifests.forget_inflight(run, [row])
    if state["todo"]:
        item = MeasurementItem.objects.filter(run=run, pk=state["todo"][0]).first()
        if item is None:
            raise Refused("image_service")

        def journal_stored(name):
            state["inflight"] = name
            row.save(update_fields=["written", "updated_at"])

        manifest = (
            manifests.create(run, "", item, journal_stored)
            if manifest is None
            else manifests.add(run, manifest, item, journal_stored)
        )
        state.pop("inflight", None)
        state.update(
            globalid=str(manifest.globalid),
            files=[str(found.pk) for found in manifests.files_of(manifest)],
            items=[*state["items"], str(item.id)],
            todo=state["todo"][1:],
        )
        row.save(update_fields=["written", "updated_at"])
        transaction.on_commit(lambda: metrics.analysis_image("published"))
    if not state["todo"]:
        _attach_manifest(run, row, manifest)


def _forget_cut_call(row):
    """Drop ``manifest.inflight`` from *row*'s journal: the view removed the file of a call the time limit cut."""
    state = (row.written or {}).get("manifest") or {}
    if state.pop("inflight", None):
        row.save(update_fields=["written", "updated_at"])


def _write_images(run):
    """Publish one image of the first written row that waits for its images; returns whether there was one.

    One image per call (the view's own bound is the task's 45 s). A failure
    removes the row's manifest and leaves the row ``written`` with the error
    (``reset_image_failures`` takes it up again); the time limit is a pause,
    not a failure: it is raised, the journal telling the next call where to go
    on. The stored name of the image the view is reading is journaled
    (``manifest.inflight``) so a call killed there is cleaned by the next one,
    by the undo or by the leftover sweep.
    """
    row = _images_waiting(run).order_by("position", "id").first()
    if row is None:
        return False
    try:
        if not files_writer.user_may_work(run):
            raise Refused("not_permitted")
        _publish_next(run, row)
    except SoftTimeLimitExceeded:
        _forget_cut_call(row)
        raise
    except Refused as refused:
        _fail_images(run, row, refused.code)
    except Exception:
        logger.exception("analysis write: publishing the images of a row failed")
        _fail_images(run, row, "image_service")
    return True


def _write_phase(run, chunk):
    """One call of the write phase: rows while some are ``ready`` and not blocked by the plan (``_skipped``), then the images of the written rows (``_write_images``), then the hand-over and the files.

    A stop request always puts the run back to ``review`` (``pause``),
    whatever rows or files are left; writing it again takes up what remains.
    A call that goes on first indexes the records of written rows not yet
    marked ``indexed`` (``_index_pending``).
    """
    if stop_requested(run):
        return pause(run)
    _index_pending(run)
    if AnalysisRow.objects.filter(
        run=run, state="ready"
    ).exists() and not files_writer.user_may_work(run):
        _fail_rows(AnalysisRow.objects.filter(run=run, state="ready"), "not_editable")
    rows = _ready_rows(run, chunk or ROW_CHUNK, _skipped(run))
    if not rows:
        if _write_images(run):
            return True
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
    when another call holds the run's Document (``write_key``); otherwise truthy. While rows are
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
    check_kind(run)
    run.refresh_from_db()
    run._ms_permitted = {}
    if run.state != "writing":
        return False
    with chunk_lock(write_key(run)) as held:
        if not held:
            return intake.WAIT
        intake.beat(run.pk)
        try:
            return _write_phase(run, chunk)
        finally:
            intake.beat(run.pk)
