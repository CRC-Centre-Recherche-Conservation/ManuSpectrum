"""Write path of a measurement-files run: it only adds.

``write_run`` takes one chunk of ``prepared`` + ``ready`` items, groups them by
Analysis and calls ``write_analysis`` once per Analysis; the Celery task
``manuspectrum.measurement_write`` and the management command both call it.

Nothing that existed is saved, changed or deleted: the writer creates new
``File`` rows, new tiles (a new ``Data resource`` parent tile when the Analysis
has none) and the ``tile create`` edit-log rows of those tiles, never a
``create`` row and never a ``save`` of an existing tile. Tiles are saved
without user or request (so a Resource Editor who is not a reviewer is not
turned into a provisional edit), under the run's transaction id, validated by
the writer itself, and the author is named on their ``tile create`` rows
afterwards (``utils.edit_log.attribute``).

An item is refused (``failed``, ``not_editable``) when the user may not write
the file-list nodegroup or its ``Data resource`` parent (``nodegroups_allow``), or
is no longer an active member of « Resource Editor » (``user_may_work``), or the
Analysis or the run's Document is in ``hidden_resource_ids`` (both read again
at each chunk),
``type_not_allowed`` when the extension of a file it would add is outside
``settings.FILE_TYPES``, and ``bytes_missing`` when a staged file is gone.

``write_analysis`` is one transaction holding a lock on the Analysis row. The
Analysis is read again under that lock (still there, still editable) and an
item whose bytes the Analysis already carries (``msSourceSha256`` of a CSV, or
the hash of a stored file) is marked written without writing anything, so two
runs adding the same file to the same Analysis add it once. Each item runs in
its own savepoint: a failure deletes the ``File`` rows it created (Arches'
``post_delete`` removes the bytes), rolls back its tiles and leaves the item
``failed`` with a short ``error`` code, and the other items go on. Each
chunk indexes the Analyses that received a tile in one bulk pass at its end
(``index_touched``), before the run is ended. A hard kill (``time_limit``, the
OOM killer) in the middle of a chunk can leave that chunk's committed Analyses
unindexed until the next index of those resources.

``item.written`` records what an item added, for the undo:
``{"tiles": [{"id", "role"}], "files": [id], "parent_tile": {"id", "created"},
"digests": {tile id: sha1 of the canonical JSON of the stored tile data}}``.
The ``Data resource`` tile of an Analysis also receives the original names and
MIME types of the files a write added (``_name_files``): ``parent_filled``
(``{"id", "nodes": [node id]}``) records the empty nodes an existing parent had
filled, with the parent's digest after the fill, so the undo can empty them
again; a created parent is journaled with its digest after the fill.
"""

import hashlib
import json
import logging
import mimetypes
import os
import time
import uuid
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, field

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import F, Q
from django.db.models.functions import Greatest
from django.utils import timezone, translation
from django.utils.translation import gettext

from arches.app.models.models import File, NodeGroup, ResourceInstance, TileModel
from arches.app.models.system_settings import settings as arches_settings
from arches.app.models.tile import Tile
from arches.app.utils import import_class_from_string
from arches.app.search.elasticsearch_dsl_builder import Bool, Ids, Nested, Query, Terms
from arches.app.search.mappings import RESOURCES_INDEX, TERMS_INDEX
from arches.app.search.search_engine_factory import SearchEngineInstance as se
from arches.app.utils.index_database import index_resources_using_singleprocessing
from arches.app.utils.permission_backend import (
    get_nodegroups_by_perm,
    group_required as permission_group_required,
    user_can_edit_resource,
)

from manuspectrum.constants.analysis_batches import RUN_KIND
from manuspectrum.constants.licenses import LICENSE_KEY, default_license
from manuspectrum.constants.xy_presets import (
    CONFIG_SOURCE_KEY,
    CONFIG_SOURCE_MANUAL,
    XY_RENDERER_ID,
)
from manuspectrum.iiif import frames
from manuspectrum.measurement_files import (
    catalogue,
    decisions,
    intake,
    prepare,
    staging,
)
from manuspectrum.measurement_files.converters import csv_name
from manuspectrum.models import MeasurementItem, MeasurementRun
from manuspectrum.observability import metrics
from manuspectrum.utils.edit_log import attribute
from manuspectrum.utils.file_entries import (
    blank_localized_string,
    build_file_entry,
    configured_languages,
)
from manuspectrum.utils.public_visibility import hidden_resource_ids
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES

logger = logging.getLogger(__name__)

WRITE_CHUNK = 10
ALREADY_WRITTEN = "already_written"
UNCONVERTED = prepare.UNCONVERTED
WRITE_ERRORS = (
    "analysis_missing",
    "not_editable",
    "no_analysis",
    "nothing_to_write",
    "pair_incomplete",
    "too_large",
    "bytes_missing",
    "not_in_document",
    "write_failed",
    "write_timeout",
)
"""``error`` codes of an item the writer refused or could not write; the ones
``retry`` puts back. ``prepare`` and ``missing`` belong to the preparation."""


def reset_write_failures(run, now) -> int:
    """Put the run's items the writer failed (``WRITE_ERRORS``) back to ``prepared`` and ``ready``; their count."""
    return run.items.filter(state="failed", error__in=WRITE_ERRORS).update(
        state="prepared",
        decision="ready",
        error="",
        claimed_at=None,
        attempts=0,
        touched_at=now,
    )


class Refused(Exception):
    """The item or row cannot be written; *code* is its ``error``."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass
class ItemResult:
    item_id: str
    state: str
    error: str = ""
    files: int = 0


@dataclass
class _Scope:
    """What one Analysis holds, read under its lock."""

    resource_id: str
    node_id: str
    file_group: str
    parent_group: str | None
    filename_node: str | None = None
    mime_node: str | None = None
    named: list = field(default_factory=list)
    languages: list = field(default_factory=configured_languages)
    hashes: dict = field(default_factory=dict)


def digest(data) -> str:
    """SHA-1 of the canonical JSON of a tile's data."""
    return hashlib.sha1(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _index_resource(resource_id):
    from arches.app.models.resource import Resource

    try:
        Resource.objects.get(pk=resource_id).index()
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        logger.exception("measurement write: indexing failed")


def _index_after_commit(analysis_id, touched):
    """Index the Analysis once the transaction commits, or note it in *touched*.

    With ``touched=None`` (a direct caller) the Analysis is indexed on commit;
    with a set, the chunk's caller indexes the whole set through
    ``index_touched``.
    """
    if touched is None:
        transaction.on_commit(lambda: _index_resource(analysis_id))
    else:
        transaction.on_commit(lambda: touched.add(analysis_id))


def index_batch(resource_ids):
    """Index the resources *resource_ids* in one bulk pass; returns the ids that are done.

    ``Resource.index()`` (``arches/app/models/resource.py``, Arches 8.2.0a27)
    pings Celery once per resource in its custom-index branch
    (``task_management.check_if_celery_available``, about 1 s each).
    ``index_resources_using_singleprocessing``
    (``arches/app/utils/index_database.py``) indexes the resources and their
    terms with no ping, one refresh and the stored descriptors, and its
    documents equal those of ``Resource.index()`` (``root_ontology_class``
    included; the ``resource_indexed`` signal ``index()`` sends has no
    receiver). It skips the custom indexes, which are fed here the way
    ``Resource.index()`` feeds them without a worker: each entry of
    ``ELASTICSEARCH_CUSTOM_INDEXES`` gets ``get_documents_to_index(resource,
    tiles)`` and ``index_document`` for every resource, whatever
    ``should_update_asynchronously`` says.

    A resource that is gone from the database is done. The pass is
    all-or-nothing: an exception (not caught here) means none of the ids is
    done. Returns a new set of *resource_ids*.
    """
    done = set(resource_ids)
    if not done:
        return done
    from arches.app.models.resource import Resource

    index_resources_using_singleprocessing(
        Resource.objects.filter(pk__in=done),
        batch_size=max(len(done), 1),
        quiet=True,
    )
    _feed_custom_indexes(done)
    return done


def _feed_custom_indexes(resource_ids):
    """Give each custom index the documents of the resources *resource_ids*, in the process (see ``index_batch``)."""
    entries = arches_settings.ELASTICSEARCH_CUSTOM_INDEXES
    if not entries:
        return
    from arches.app.models.resource import Resource

    tiles = defaultdict(list)
    for tile in TileModel.objects.filter(resourceinstance_id__in=resource_ids):
        tiles[str(tile.resourceinstance_id)].append(tile)
    indexes = [
        import_class_from_string(entry["module"])(entry["name"]) for entry in entries
    ]
    for resource in Resource.objects.filter(pk__in=resource_ids):
        for es_index in indexes:
            document, document_id = es_index.get_documents_to_index(
                resource, tiles[str(resource.pk)]
            )
            es_index.index_document(document=document, id=document_id)


RELATED_LIMIT = 10000
"""Most resources ``unindex_resources`` reads back as citing the deleted ones (Elasticsearch's ``max_result_window``)."""


def unindex_resources(resource_ids):
    """Remove the index entries of the resources *resource_ids*, which are being deleted; returns the ids of the other resources whose documents cite them.

    The part of ``Resource.delete_index`` (``arches/app/models/resource.py``,
    Arches 8.2.0a27) that does not index: it deletes their terms, their
    document and their documents in every custom index, and reads the
    documents that cite them (nested ``ids``). ``delete_index`` re-indexes
    each of those through ``Resource.index()`` (a Celery ping each, and only
    the first 10 hits); the caller gives the returned ids to ``index_batch``
    once the resources are gone. Use it with ``Resource.delete(index=False)``,
    as Arches' comment there requires. A failure is raised.
    """
    ids = sorted({str(pk) for pk in resource_ids})
    if not ids:
        return set()
    terms = Query(se)
    terms.add_query(Bool().filter(Terms(field="resourceinstanceid", terms=ids)))
    terms.delete(index=TERMS_INDEX)
    citing = Query(se, limit=RELATED_LIMIT, source=False)
    citing.add_query(
        Bool().filter(Nested(path="ids", query=Terms(field="ids.id", terms=ids)))
    )
    related = {
        hit["_id"] for hit in citing.search(index=RESOURCES_INDEX)["hits"]["hits"]
    } - set(ids)
    documents = Query(se)
    documents.add_query(Ids(ids=ids))
    documents.delete(index=RESOURCES_INDEX)
    for entry in arches_settings.ELASTICSEARCH_CUSTOM_INDEXES:
        index = import_class_from_string(entry["module"])(entry["name"])
        index.delete_resources(resources=[ResourceInstance(pk=pk) for pk in ids])
    return related


def index_touched(analysis_ids):
    """Index the Analyses *analysis_ids* in one bulk pass (``index_batch``); a failure is logged, never raised."""
    try:
        index_batch(analysis_ids)
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        logger.exception("measurement write: indexing failed")


def _scope(analysis_id):
    node = role_node(*ROLES["files"])
    parent_group = (
        NodeGroup.objects.filter(pk=node.nodegroup_id)
        .values_list("parentnodegroup_id", flat=True)
        .first()
    )
    parent_group = str(parent_group) if parent_group else None
    return _Scope(
        resource_id=analysis_id,
        node_id=str(node.nodeid),
        file_group=str(node.nodegroup_id),
        parent_group=parent_group,
        filename_node=_parent_node("an_filename", parent_group),
        mime_node=_parent_node("an_mime_type", parent_group),
    )


def _parent_node(role, parent_group):
    """The id of the *role* node when it sits in the ``Data resource`` nodegroup, else None."""
    node = role_node(*ROLES[role])
    if node is None or parent_group is None or str(node.nodegroup_id) != parent_group:
        return None
    return str(node.nodeid)


def permitted_nodegroups(run, permission) -> set:
    """The ids (text) of the nodegroups the run's user holds *permission* on, read through the permission framework once per run object."""
    memo = run.__dict__.setdefault("_ms_permitted", {})
    if permission not in memo:
        memo[permission] = {
            str(pk) for pk in get_nodegroups_by_perm(run.user, permission)
        }
    return memo[permission]


def nodegroups_allow(run, permission, scope) -> bool:
    """Whether the run's user holds *permission* on the file-list nodegroup and its parent.

    *permission* is ``models.write_nodegroup`` or ``models.delete_nodegroup``,
    read through the permission framework once per chunk (``write_run`` and
    ``undo_run`` reset the memo kept on the run object).
    """
    permitted = permitted_nodegroups(run, permission)
    groups = [scope.file_group, scope.parent_group]
    return all(group in permitted for group in groups if group)


def user_may_work(run) -> bool:
    """Whether the run's user may still write or undo: an active account of the « Resource Editor » group.

    The rule the views apply (``group_required("Resource Editor")``,
    superusers included), read once per chunk and kept on the run object with
    the nodegroup permissions.
    """
    memo = run.__dict__.setdefault("_ms_permitted", {})
    if "user" not in memo:
        memo["user"] = bool(
            run.user.is_active
            and permission_group_required(run.user, "Resource Editor")
        )
    return memo["user"]


def hidden_ids(run):
    """The ids hidden from the run's user, read once per run object."""
    memo = run.__dict__.setdefault("_ms_permitted", {})
    if "hidden" not in memo:
        memo["hidden"] = hidden_resource_ids(run.user)
    return memo["hidden"]


def _entries(scope):
    tiles = TileModel.objects.filter(
        resourceinstance_id=scope.resource_id, nodegroup_id=scope.file_group
    )
    return [
        entry
        for tile in tiles
        for entry in ((tile.data or {}).get(scope.node_id) or [])
        if isinstance(entry, dict)
    ]


def _already_there(item, entries, scope, *, own_bytes):
    """Whether the Analysis already holds the bytes of *item*.

    A CSV converted from the same source says so in ``msSourceSha256``;
    *own_bytes* (a raw file kept alone, a lab CSV) is looked up by the hash of
    the stored files of the same size, each hashed once per ``write_analysis``
    (``scope.hashes``).
    """
    if any(e.get("msSourceSha256") == item.sha256 for e in entries):
        return True
    if not own_bytes:
        return False
    for entry in entries:
        file_id = entry.get("file_id")
        if not file_id or entry.get("size") not in (None, item.size):
            continue
        if file_id not in scope.hashes:
            scope.hashes[file_id] = catalogue.stored_sha256(file_id, scope.resource_id)
        if scope.hashes[file_id] == item.sha256:
            return True
    return False


def _stored(created, name, data):
    row = File(fileid=uuid.uuid4(), path=ContentFile(data, name=name))
    created.append(row)
    row.save()
    return row


def _description(text_by_language, languages):
    description = {}
    for code in languages:
        slot = blank_localized_string(code)[code]
        slot["value"] = (text_by_language or {}).get(code, "")
        description[code] = slot
    return description


def _display_keys(item):
    if item.display_source in ("chosen", "converter") and item.display_config_id:
        return {
            "rendererConfig": str(item.display_config_id),
            CONFIG_SOURCE_KEY: CONFIG_SOURCE_MANUAL,
            "renderer": XY_RENDERER_ID,
        }
    if item.display_source == "none":
        return {CONFIG_SOURCE_KEY: CONFIG_SOURCE_MANUAL}
    return {}


def save_tile(tile, tx, user, edit_type, trusted=False) -> str:
    """Validate and save *tile* through Arches under transaction *tx* (no index), name *user* on its edit-log row, and return the digest of the stored data.

    *trusted* saves inside ``frames.trusted_writes`` (a tile that carries zones).
    """
    tile.validate([])
    with frames.trusted_writes() if trusted else nullcontext():
        tile.save(index=False, transaction_id=tx)
    attribute(tx, tile.tileid, user, edit_type)
    return digest(TileModel.objects.get(pk=tile.tileid).data)


def _save_tile(run, tile, written, role):
    written["digests"][str(tile.tileid)] = save_tile(
        tile, run.transaction_id, run.user, "tile create"
    )
    if role != "parent":
        written["tiles"].append({"id": str(tile.tileid), "role": role})


def _parent(run, scope, written):
    """The id of the Data resource tile, created once when the Analysis has none.

    Looked up at each call: a parent created by an item whose savepoint was
    rolled back must not be named by the next one.
    """
    if scope.parent_group is None:
        return None
    existing = (
        TileModel.objects.filter(
            resourceinstance_id=scope.resource_id, nodegroup_id=scope.parent_group
        )
        .order_by("sortorder", "tileid")
        .first()
    )
    if existing is not None:
        parent = written.setdefault(
            "parent_tile", {"id": str(existing.tileid), "created": False}
        )
        return parent["id"]
    tile = Tile(
        tileid=uuid.uuid4(),
        resourceinstance_id=scope.resource_id,
        nodegroup_id=scope.parent_group,
        data={},
        sortorder=0,
    )
    _save_tile(run, tile, written, "parent")
    written["parent_tile"] = {"id": str(tile.tileid), "created": True}
    return str(tile.tileid)


def _name_files(run, scope, roots):
    """Fill the empty names of the ``Data resource`` tile with the originals *roots* wrote.

    Filename holds the deposited source names and Format their MIME types
    (``_raw_type``, the raw entry's rule), in file order, each once, joined by
    ``; ``. A node that already holds a value is never replaced; the tile is
    saved only when a node was empty. A parent the write created is journaled
    with its digest after the fill; an existing one records the nodes it
    received (``parent_filled``) for the undo.
    """
    if not roots or scope.parent_group is None:
        return
    names, types = [], []
    for root in roots:
        if root.source_name not in names:
            names.append(root.source_name)
        mime = _raw_type(root.source_name)
        if mime not in types:
            types.append(mime)
    wanted = {
        node: "; ".join(values)
        for node, values in (
            (scope.filename_node, names),
            (scope.mime_node, types),
        )
        if node
    }
    parent_id = roots[0].written["parent_tile"]["id"]
    parent = Tile.objects.select_for_update().get(pk=parent_id)
    data = dict(parent.data or {})
    filled = [node for node in wanted if data.get(node) in (None, "")]
    if not filled:
        return
    for node in filled:
        data[node] = wanted[node]
    parent.data = data
    stored = save_tile(parent, run.transaction_id, run.user, "tile edit")
    keeper = next(
        (r for r in roots if r.written["parent_tile"]["created"]),
        roots[0],
    )
    keeper.written["digests"][parent_id] = stored
    if not keeper.written["parent_tile"]["created"]:
        keeper.written["parent_filled"] = {"id": parent_id, "nodes": filled}
    keeper.save()


def _add_file_tile(
    run, scope, created, written, role, stem, name, data, content_type, **extra
):
    """Store *data* as a new ``File`` and a new file-list tile; returns the entry."""
    row = _stored(
        created, f"{stem}-{staging.bounded_name(staging.safe_name(name))}", data
    )
    written["files"].append(str(row.fileid))
    entry = build_file_entry(
        file_id=row.fileid,
        name=name,
        path=row.path.name,
        size=len(data),
        content_type=content_type,
        last_modified=int(time.time() * 1000),
        **extra,
    )
    tile = Tile(
        tileid=uuid.uuid4(),
        resourceinstance_id=scope.resource_id,
        nodegroup_id=scope.file_group,
        parenttile_id=_parent(run, scope, written),
        data={scope.node_id: [entry]},
        sortorder=0,
    )
    _save_tile(run, tile, written, role)
    return entry


def _raw_type(name):
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def _is_lone_csv(item):
    return item.origin == "upload" and prepare._is_csv_name(item.source_name)


def free_name(name, entries):
    """*name*, or ``stem-2.ext``, ``stem-3.ext``… when an entry of the Analysis already bears it."""
    taken = {str(e.get("name", "")).casefold() for e in entries}
    if name.casefold() not in taken:
        return name
    stem, extension = os.path.splitext(name)
    number = 2
    while f"{stem}-{number}{extension}".casefold() in taken:
        number += 1
    return f"{stem}-{number}{extension}"


def planned_roles(item, partner=None):
    """The roles an item adds, without reading bytes: ``("raw", "csv")``, ``("csv",)``, ``("raw",)`` or ``()``.

    *item* is ``(origin, name, outcome, display_source, paired_outcome)``;
    *partner*, a tuple of the same shape for the paired item, replaces
    ``paired_outcome`` when given. The branches are those of ``_plan`` and
    ``_pair``: a pair is written from its unreadable raw item, whose partner
    is the lab CSV, so the CSV item of a pair adds nothing by itself.
    """
    origin, name, outcome, _display, paired_outcome = item
    if partner is not None:
        paired_outcome = partner[2]
    if outcome in UNCONVERTED and paired_outcome == "csv":
        return ("raw", "csv") if origin == "upload" else ("csv",)
    if outcome == "csv" and paired_outcome in UNCONVERTED:
        return ()
    if origin == "upload" and prepare._is_csv_name(name):
        return ("csv",)
    if outcome == "csv":
        return ("raw", "csv") if origin == "upload" else ("csv",)
    if outcome == "raw_only" and origin == "upload":
        return ("raw",)
    return ()


def planned_display_source(item, partner=None):
    """The display source stamped on the CSV an item writes (the lab CSV's, for a pair)."""
    if partner is not None and item[2] in UNCONVERTED:
        return partner[3]
    return item[3]


def _plan(run, item, lab_csv):
    """What an item adds: ``(raw bytes or None, csv spec or None)``.

    The CSV spec is ``(name, bytes, description or None, linked)``; *linked*
    says the CSV names its raw file. A converted CSV over the viewer limit
    leaves the raw file alone (``raw_only``, ``too_large``); any other CSV
    over it is refused.
    """
    read = staging.read
    raw = read(run.id, item.staged_name) if item.origin == "upload" else None
    if lab_csv is not None:
        spec = (lab_csv.source_name, read(run.id, lab_csv.staged_name), None, True)
    elif item.outcome == "csv" and _is_lone_csv(item):
        raw, spec = None, (item.source_name, raw, None, False)
    elif item.outcome == "csv":
        description = json.loads(
            read(run.id, f"{item.id}-{prepare.DESCRIPTION_SUFFIX}").decode("utf-8")
        )
        converted = read(run.id, f"{item.id}-{prepare.CONVERTED_SUFFIX}")
        spec = (csv_name(item.source_name), converted, description, True)
        if len(converted) > settings.SPECTRUM_PREVIEW_MAX_BYTES:
            if raw is None:
                raise Refused("too_large")
            item.outcome, item.reason = "raw_only", "too_large"
            return raw, None
    elif item.outcome == "raw_only":
        return raw, None
    else:
        raise Refused("nothing_to_write")
    if len(spec[1]) > settings.SPECTRUM_PREVIEW_MAX_BYTES:
        raise Refused("too_large")
    return raw, spec


def _raw_license(entries, file_id):
    for entry in entries:
        if str(entry.get("file_id")) == str(file_id) and isinstance(
            entry.get(LICENSE_KEY), dict
        ):
            return dict(entry[LICENSE_KEY]) or None
    return None


def _write_item(run, scope, item, lab_csv):
    """Write one item (and the lab CSV of its pair) in a savepoint; returns its ``written`` record."""
    created = []
    written = {"tiles": [], "files": [], "digests": {}}
    try:
        with transaction.atomic():
            entries = _entries(scope)
            try:
                raw, spec = _plan(run, item, lab_csv)
            except FileNotFoundError:
                raise Refused("bytes_missing")
            for name in (
                item.source_name if raw is not None else None,
                spec and spec[0],
            ):
                if name is not None and not intake.type_allowed(name):
                    raise Refused("type_not_allowed")
            own = item.origin == "upload" and (spec is None or not spec[3])
            if _already_there(item, entries, scope, own_bytes=own):
                return {"skipped": ALREADY_WRITTEN}
            raw_id = item.source_file_id if item.origin == "stored" else None
            licence = _raw_license(entries, raw_id) if raw_id else None
            stem = str(item.id)
            if raw is not None:
                entry = _add_file_tile(
                    run,
                    scope,
                    created,
                    written,
                    "raw",
                    stem,
                    item.source_name,
                    raw,
                    _raw_type(item.source_name),
                )
                raw_id = entry["file_id"]
            if spec is not None:
                name, data, description, linked = spec
                name = free_name(name, entries)
                extra = _display_keys(lab_csv if lab_csv is not None else item)
                if description is not None:
                    extra["description"] = _description(description, scope.languages)
                if linked:
                    extra["msSourceFileId"] = str(raw_id)
                    extra["msSourceSha256"] = item.sha256
                extra[LICENSE_KEY] = licence or default_license()
                _add_file_tile(
                    run,
                    scope,
                    created,
                    written,
                    "csv",
                    stem,
                    name,
                    data,
                    "text/csv",
                    **extra,
                )
            return written
    except BaseException:
        for row in created:
            if row.path and row.path.name:
                row.path.storage.delete(row.path.name)
        raise


def _pair(item):
    """``(raw item, lab CSV item or None)``: a pair is written from its raw item."""
    partner = item.paired_item
    if partner is not None:
        if item.outcome == "csv" and partner.outcome in UNCONVERTED:
            return partner, item
        if item.outcome in UNCONVERTED and partner.outcome == "csv":
            return item, partner
    return item, None


def _fail(ids, error):
    MeasurementItem.objects.filter(pk__in=ids).update(
        state="failed", error=error, claimed_at=None, touched_at=timezone.now()
    )


OPEN = ("claimed", "prepared")


def _write_group(run, scope, item):
    """Write *item* and its pair partner; returns the results and whether a tile was added.

    The root of a group that added tiles is appended to ``scope.named``.
    """
    root, lab = _pair(item)
    locked = {
        m.pk: m
        for m in MeasurementItem.objects.select_for_update().filter(
            pk__in=[m.pk for m in (root, lab) if m is not None]
        )
    }
    root = locked[root.pk]
    lab = locked[lab.pk] if lab is not None else None
    members = [m for m in (root, lab) if m is not None]
    if root.state == "written":
        return [], False
    if any(m.state not in OPEN for m in members):
        _fail([m.pk for m in members], "pair_incomplete")
        return [
            ItemResult(str(m.pk), "failed", "pair_incomplete") for m in members
        ], False
    try:
        written = _write_item(run, scope, root, lab)
    except Refused as refused:
        _fail([m.pk for m in members], refused.code)
        return [ItemResult(str(m.pk), "failed", refused.code) for m in members], False
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        logger.exception("measurement item write failed")
        _fail([m.pk for m in members], "write_failed")
        return [ItemResult(str(m.pk), "failed", "write_failed") for m in members], False
    results = []
    for member in members:
        member.state, member.error, member.claimed_at = "written", "", None
        member.attempts, member.touched_at = 0, timezone.now()
        member.written = written if member is root else {"with": str(root.pk)}
        member.save()
        results.append(
            ItemResult(
                str(member.pk), "written", files=len(member.written.get("files", []))
            )
        )
    if written.get("tiles"):
        scope.named.append(root)
    return results, bool(written.get("tiles"))


def _components(run):
    """The Document's Components, read once per run object (a chunk)."""
    if getattr(run, "_ms_components", None) is None:
        run._ms_components = catalogue.document_components(run.document_id)
    return run._ms_components


def _drop_staged(run, item_ids):
    """Remove the staged bytes of items now written (the database holds them)."""
    for item_id in item_ids:
        staging.remove_item(run.id, item_id)


def write_analysis(run, analysis_id, items, touched=None):
    """Add the files of *items* to the Analysis *analysis_id* in one transaction; returns their ``ItemResult``.

    The run row is locked first (the undo takes the same locks in the same
    order: run, then Analysis); when the run is no longer ``writing`` nothing is
    written and the claimed items go back to ``prepared``. An item refused or
    failed is ``failed`` with its ``error``; the others are ``written``. When the Analysis received a tile it is
    indexed once on commit, or, given a *touched* set, added to it on commit for
    the caller to index in bulk (``index_touched``).
    """
    analysis_id = str(analysis_id)
    ids = [i.pk for i in items]
    results, received = [], False
    with transaction.atomic():
        state = (
            MeasurementRun.objects.select_for_update()
            .filter(pk=run.pk)
            .values_list("state", flat=True)
            .first()
        )
        if state != "writing":
            _release(items)
            return []
        row = (
            ResourceInstance.objects.select_for_update(of=("self",))
            .select_related("resource_instance_lifecycle_state")
            .filter(pk=analysis_id)
            .first()
        )
        if row is None:
            error = "analysis_missing"
        elif (
            not user_may_work(run)
            or analysis_id in hidden_ids(run)
            or str(run.document_id) in hidden_ids(run)
            or not user_can_edit_resource(run.user, resource=row)
        ):
            error = "not_editable"
        elif not catalogue.observes_document(
            analysis_id, run.document_id, run.project_id, _components(run)
        ):
            error = "not_in_document"
        else:
            error = ""
        scope = _scope(analysis_id) if not error else None
        if scope is not None and not nodegroups_allow(
            run, "models.write_nodegroup", scope
        ):
            error = "not_editable"
        if error:
            _fail(ids, error)
            return [ItemResult(str(i), "failed", error) for i in ids]
        fresh = {
            i.pk: i
            for i in MeasurementItem.objects.select_for_update(of=("self",))
            .select_related("paired_item")
            .filter(pk__in=ids)
        }
        for item_id in ids:
            item = fresh.get(item_id)
            if item is not None and item.state in OPEN:
                found, added = _write_group(run, scope, item)
                results += found
                received = received or added
        try:
            with transaction.atomic():
                _name_files(run, scope, scope.named)
        except SoftTimeLimitExceeded:
            raise
        except Exception:
            logger.exception("measurement data resource names not written")
        if received:
            _index_after_commit(analysis_id, touched)
        done = [r.item_id for r in results if r.state == "written"]
        if done:
            transaction.on_commit(lambda: _drop_staged(run, done))
    return results


def _count(results):
    """Count each ``ItemResult`` by the format of its item and its state (``written`` or ``failed``)."""
    try:
        formats = {
            str(pk): name
            for pk, name in MeasurementItem.objects.filter(
                pk__in=[r.item_id for r in results]
            ).values_list("pk", "detected_format")
        }
        for result in results:
            metrics.measurement_file(formats.get(result.item_id, ""), result.state)
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        logger.warning("measurement write: files not counted", exc_info=True)


def _failed_results(members, error):
    return [ItemResult(str(m.pk), "failed", error) for m in members]


def _release(items, *, refund=True):
    """Put claimed *items* back to ``prepared``; *refund* gives back the attempt of items that never ran."""
    MeasurementItem.objects.filter(
        pk__in=[i.pk for i in items], state="claimed"
    ).update(
        state="prepared",
        claimed_at=None,
        touched_at=timezone.now(),
        **({"attempts": Greatest(F("attempts") - 1, 0)} if refund else {}),
    )


def _remaining(run):
    return run.items.filter(
        Q(state="claimed") | Q(state="prepared", decision="ready")
    ).exists()


def stop_requested(run):
    """Whether a stop was asked for *run*."""
    return MeasurementRun.objects.filter(pk=run.pk, stop_requested=True).exists()


def _analysis_message(run):
    """The bell notice of an analyses campaign, counted from the journals of its rows and files (``plan.journal_counts``)."""
    from manuspectrum.analysis_batches.plan import journal_counts

    with translation.override(run.language):
        return gettext(
            "Analysis campaign - created: %(created)d, completed: %(completed)d, files: %(files)d, failed: %(failed)d."
        ) % journal_counts(run)


def _message(run):
    if run.kind == RUN_KIND:
        return _analysis_message(run)
    items = run.items.filter(state="written")
    files = analyses = 0
    touched = set()
    for item in items:
        files += len((item.written or {}).get("files", []))
        if (item.written or {}).get("tiles"):
            touched.add(decisions.effective_analysis(item))
    analyses = len(touched)
    failed = run.items.filter(state="failed").count()
    with translation.override(run.language):
        return gettext(
            "Measurement files - added: %(files)d, analyses: %(analyses)d, failed: %(failed)d."
        ) % {"files": files, "analyses": analyses, "failed": failed}


def _finish(run):
    """End the phase: only the call whose conditional update moved the run notifies and counts."""
    from arches.app.tasks import notify_completion

    moved = intake.transition(
        run.pk, "writing", "written", finished_at=timezone.now(), stop_requested=False
    )
    run.refresh_from_db()
    if not moved:
        return
    metrics.measurement_run("written")
    notify_completion(_message(run), run.user)


def write_run(run, *, chunk=None):
    """Write one chunk of *run* synchronously; returns whether items remain.

    ``intake.WAIT`` (truthy) when items remain but the chunk claimed none (the
    rest are fresh claims); ``False`` when the run is not ``writing``, when a stop was requested (the
    run goes back to ``review``, written items kept) or once nothing is left
    (the run is ``written`` and its owner gets a bell notice, once). The stop is
    read between Analyses; the items of the Analyses not reached go back to
    ``prepared``, their attempt refunded. The run's heartbeat is set at the
    start and the end of the chunk.
    """
    run.refresh_from_db()
    run._ms_permitted = {}
    if run.state != "writing":
        return False
    intake.beat(run.pk)
    try:
        return _write_chunk(run, chunk)
    finally:
        intake.beat(run.pk)


_FINISH = object()


def _write_chunk(run, chunk):
    """Write the chunk, index its Analyses, then end the phase when nothing is left.

    The index pass comes before ``_finish`` so the run is never ``written``
    (nor its owner notified) ahead of the index.
    """
    touched = set()
    try:
        more = _write_items(run, chunk, touched)
    finally:
        index_touched(sorted(touched))
    if more is _FINISH:
        _finish(run)
        return False
    return more


def _write_items(run, chunk, touched):
    if stop_requested(run):
        return pause(run)
    items = prepare.claim(run, ("prepared",), chunk or WRITE_CHUNK, decision="ready")
    groups = defaultdict(list)
    for item in items:
        groups[decisions.effective_analysis(item)].append(item)
    pending = list(groups.items())
    for index, (analysis_id, members) in enumerate(pending):
        if index and stop_requested(run):
            _release([item for _, rest in pending[index:] for item in rest])
            return pause(run)
        try:
            if analysis_id is None:
                _fail([m.pk for m in members], "no_analysis")
                _count(_failed_results(members, "no_analysis"))
            else:
                _count(write_analysis(run, analysis_id, members, touched))
        except SoftTimeLimitExceeded:
            _release(members, refund=False)
            _release([item for _, rest in pending[index + 1 :] for item in rest])
            raise
        except Exception:
            logger.exception("measurement analysis write failed")
            _fail([m.pk for m in members], "write_failed")
            _count(_failed_results(members, "write_failed"))
    if _remaining(run):
        return True if items else intake.WAIT
    return _FINISH


def pause(run):
    """Put a stopped run back to ``review``, what is written kept; ``False``."""
    intake.transition(run.pk, "writing", "review", stop_requested=False)
    run.refresh_from_db()
    return False
