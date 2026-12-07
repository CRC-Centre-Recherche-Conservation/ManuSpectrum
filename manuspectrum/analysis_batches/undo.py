"""« Remove this batch »: undo what an analyses campaign added, and only that.

``undo_run`` is the phase of a whole run, called by the Celery task
``manuspectrum.analysis_undo``; each call does one bounded chunk, in this order:

1. the files, by the measurement code as it is (``measurement_files.undo``);
   its ``undo_items`` undoes a chunk of items without ending the run, which
   ``undo_run`` of that module would;
2. the rows in state ``written``, last written first: one transaction per row,
   under the lock order of the write (run, row, the resources the row touches
   sorted by id), undoing its filled fields, then its tiles on resources the
   row did not create, then the Analysis it created;
3. the Samples, then the Components the run created, one transaction each;
4. the end step: the run goes ``undoing`` to ``undone``, its staging directory
   is removed and its owner gets one bell notice.

A doubt keeps. Three rules, each outcome recorded in the journal of the row
(``written["undone"]``):

- a resource the run created is deleted unless its lifecycle state is no
  longer a draft (``kept_published``), a tile it holds is not one the journals
  name or no longer has its recorded digest (``kept_modified``), another
  existing resource refers to it (``kept_linked``), or the permission framework
  says the run's user may not delete it (``not_editable``). The delete is
  ``Resource.delete`` without a user under the undo transaction id, as the
  workflow reversal does (Arches' reviewer rule of ``delete(user=…)`` concerns
  deleting someone else's data); the user is named on its ``delete`` row
  afterwards, so a Resource Editor who is not a reviewer removes their own
  campaign;
- a tile added to a resource the row did not create is deleted
  (``Tile.delete``) while its data still has the recorded digest, else kept
  (``kept_modified``); a tile that is gone is nothing to undo;
- a field filled in a stored tile is put back (``Tile.save`` of the data
  recorded before the fill) while the tile still has the digest recorded after
  it, else kept (``kept_modified``).
- the manifest of an imaging row, its ``File`` rows and their bytes go once no
  tile of the row names it (``_undo_manifest``): the campaign removes them
  itself (``manifests.remove``). A manifest whose canvases changed since is
  kept (``kept_modified``), one another tile names ``kept_linked``, one with an
  annotated canvas ``manifest_annotated``. Manifests of the run that no journal
  names are removed once the rows are done. The Document's own manifest is
  never the run's to remove.

The grants of the visitor on an embargoed resource are removed
(``embargo.remove_visitor_grants``) in the savepoint of its delete; its ``Embargo`` row follows the resource (cascade).
``written["undone"]`` is ``{"outcome": "removed"|"kept", "kept": [{"kind",
"reason", "resource"|"tile": id}], "removed": {"resources": [ids], "tiles": n,
"fills": n}}``. A row whose undo raises is rolled back, logged, and left with
``error="undo_failed"``; the run stays ``undoing`` and a new ``POST undo``
retries it.

The resources to index again after a delete or a restore (the ones whose
documents cite a deleted record, the ones a field or tile went back on) are
noted in ``run.options["index_pending"]`` in the transaction of the row, and
removed from it once their pass has succeeded. Each ``undo_run`` call retries
what is left first, and the run does not end ``undone`` while any is.
"""

import copy
import logging
from dataclasses import dataclass

from celery.exceptions import SoftTimeLimitExceeded
from django.db import transaction
from django.db.models import BooleanField, F, Func, TextField, Value
from django.db.models.functions import Cast
from django.utils import timezone, translation
from django.utils.translation import gettext

from arches.app.models.models import (
    IIIFManifest,
    Node,
    ResourceInstance,
    ResourceXResource,
    TileModel,
)
from arches.app.models.resource import Resource
from arches.app.models.tile import Tile
from arches.app.utils.permission_backend import (
    user_can_delete_resource,
    user_can_edit_resource,
)

from manuspectrum.accounts import creation, embargo
from manuspectrum.analysis_batches import manifests, plan, writer
from manuspectrum.analysis_batches.rows import set_options
from manuspectrum.analysis_batches.intake import check_kind
from manuspectrum.constants.analysis_batches import UNDO_REASONS
from manuspectrum.measurement_files import intake, staging
from manuspectrum.measurement_files import undo as files_undo
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.writer import (
    digest,
    permitted_nodegroups,
    save_tile,
    user_may_work,
)
from manuspectrum.models import AnalysisRow, MeasurementRun
from manuspectrum.observability import metrics
from manuspectrum.utils.edit_log import attribute_resource
from manuspectrum.utils.public_visibility import (
    draft_state_id_set,
    hidden_resource_ids,
)

logger = logging.getLogger(__name__)

UNDO_FAILED = "undo_failed"
UNDO_CHUNK = writer.ROW_CHUNK
UNDONE_STATES = ("undone", "kept")
"""Row states the undo has dealt with (removed, or kept after a doubt)."""
MODELS_AFTER_ROWS = ("sample", "component")
PLURALS = {"analysis": "analyses", "sample": "samples", "component": "components"}
KEPT_PUBLISHED = "kept_published"
KEPT_MODIFIED = "kept_modified"
KEPT_LINKED = "kept_linked"
NOT_EDITABLE = "not_editable"
MANIFEST_ANNOTATED = "manifest_annotated"


@dataclass
class _Facts:
    """What the journals of the run say, read once per call.

    ``expected`` maps a tile id to the digest recorded when the run created it,
    ``made`` a resource id to ``(model, row id)`` of the row that created it.
    """

    expected: dict
    made: dict


def _facts(run):
    expected, made = {}, {}
    rows = AnalysisRow.objects.filter(
        run=run, state__in=plan.SETTLED_STATES
    ).values_list("pk", "written")
    for row_id, journal in rows:
        journal = journal or {}
        digests = journal.get("digests") or {}
        for entry in journal.get("tiles", []):
            expected[entry["id"]] = digests.get(entry["id"])
        for entry in journal.get("resources", []):
            made[entry["id"]] = (entry["model"], str(row_id))
    return _Facts(expected, made)


def failed_rows(run):
    """The rows whose undo failed (they keep their state until a new undo retries them)."""
    return AnalysisRow.objects.filter(run=run, error=UNDO_FAILED)


def reset_failed(run):
    """Put the rows and the files whose undo failed back, so a new undo retries them; returns how many.

    Resources left in ``index_pending`` count as one: a new undo indexes them.
    """
    rows = failed_rows(run).update(error="", updated_at=timezone.now())
    return rows + files_undo.reset_failed(run) + bool(run.options.get(INDEX_PENDING))


def _may(run, resource, permission, nodegroup_id):
    """Whether the run's user may edit *resource* and holds *permission* on the nodegroup (read through the permission framework once per call)."""
    return str(nodegroup_id) in permitted_nodegroups(
        run, permission
    ) and user_can_edit_resource(run.user, resource=resource)


def _locked_tile(tile_id):
    return Tile.objects.select_for_update().filter(pk=tile_id).first()


def _restore(run, tile, old, tx):
    """Save *old* back into *tile* the way the writer saves: validated, no user, trusted writes."""
    tile.data = copy.deepcopy(old)
    save_tile(tile, tx, run.user, "tile edit", trusted=True)


CITING_DATATYPES = ("resource-instance", "resource-instance-list")
CITES = "$.*.resourceId ? (@ == $id)"


class _Cites(Func):
    """``jsonb_path_exists(tiledata, CITES, {"id": <resource id>})``: whether a value of the tile holds that resource id."""

    function = "jsonb_path_exists"
    output_field = BooleanField()

    def __init__(self, resource_id):
        path = Func(Value(CITES), function="", template="(%(expressions)s)::jsonpath")
        variables = Func(
            Value("id"),
            Cast(Value(str(resource_id)), TextField()),
            function="jsonb_build_object",
        )
        super().__init__(F("data"), path, variables)


def _linked(instance):
    """Whether another existing resource refers to *instance*.

    Two sources, either is enough: a relation row from another existing
    resource, and a tile of another resource, in the nodegroup of a
    resource-instance or resource-instance-list node, with a value whose
    ``resourceId`` is the id of *instance*. The tile source answers for a
    citation whose relation row is missing; it is one query, one pass over
    the tiles of those nodegroups, with the id passed as a bound parameter to
    ``jsonb_path_exists``.
    """
    sources = (
        ResourceXResource.objects.filter(to_resource_id=instance.pk)
        .exclude(from_resource_id=instance.pk)
        .exclude(from_resource_id__isnull=True)
        .values_list("from_resource_id", flat=True)
    )
    if ResourceInstance.objects.filter(pk__in=list(sources)).exists():
        return True
    citing = Node.objects.filter(datatype__in=CITING_DATATYPES)
    return (
        TileModel.objects.filter(nodegroup_id__in=citing.values("nodegroup_id"))
        .exclude(resourceinstance_id=instance.pk)
        .filter(_Cites(instance.pk))
        .exists()
    )


def _verdict(instance, facts, drafts):
    """The reason to keep a resource the run created, or ``None`` when it may go.

    Its tiles are locked before their digests are compared, so an edit cannot
    slip in between the check and the delete.
    """
    if str(instance.resource_instance_lifecycle_state_id) not in drafts:
        return KEPT_PUBLISHED
    tiles = TileModel.objects.select_for_update().filter(resourceinstance=instance)
    for tile in tiles.order_by("pk"):
        recorded = facts.expected.get(str(tile.pk))
        if recorded is None or recorded != digest(tile.data):
            return KEPT_MODIFIED
    if _linked(instance):
        return KEPT_LINKED
    return None


def _delete_resource(run, instance, tx, restricted, attempted, related):
    """Delete *instance* through Arches; returns whether it went.

    The permission framework is asked first (``user_can_delete_resource`` for
    the run's user), then the resource goes by ``Resource.delete`` without a
    user, as the workflow reversal and the workflow cleanup do, and the user is
    named on its ``delete`` row afterwards. The visitor's restriction is removed
    first when the journal names the resource; both happen in one savepoint.

    The delete defers its indexing (``index=False``): the resource's index
    entries go in the same savepoint (``unindex_resources``) and the
    resources whose documents cite it are added to *related*, for the caller
    to index in one pass once the transaction has committed.
    """
    if not user_can_delete_resource(run.user, resource=instance):
        return False
    resource = Resource.objects.get(pk=instance.pk)
    attempted.append(str(instance.pk))
    with transaction.atomic():
        if restricted:
            embargo.remove_visitor_grants(instance)
        resource.delete(index=False, transaction_id=tx)
        related.update(files_writer.unindex_resources([instance.pk]))
        attribute_resource(tx, instance.pk, run.user, "delete")
    return True


INDEX_PENDING = "index_pending"
INDEX_FAILED = "index_failed"
"""Set when an undo stopped with ``index_pending`` left; counted as one failure by ``report`` until the next call."""
INDEX_TRIES = "index_tries"
INDEX_TRIES_MAX = 3
"""Undo calls that end with only ``index_pending`` left before the undo gives up on indexing it (``_give_up_indexing``)."""


def _owe_index(run, ids):
    """Note *ids* in ``run.options["index_pending"]``, in the caller's transaction."""
    if ids:
        set_options(
            run,
            lambda options: {
                INDEX_PENDING: sorted(
                    set(options.get(INDEX_PENDING, ())) | {str(i) for i in ids}
                )
            },
        )


def _index(run, ids):
    """Index *ids* (``writer.index_resources``) and drop the ones done from ``index_pending``."""
    done = writer.index_resources(ids)
    if done & set(run.options.get(INDEX_PENDING, ())):
        set_options(
            run,
            lambda options: {
                INDEX_PENDING: [
                    i for i in options.get(INDEX_PENDING, ()) if i not in done
                ]
            },
        )


def _give_up_indexing(run):
    """End an undo that only waits for the search engine: log the ids left and finish.

    After ``INDEX_TRIES_MAX`` calls that ended with nothing but
    ``index_pending`` left, the ids are logged (``logger.error``) and dropped:
    every record the campaign made is gone, and the documents of resources
    that cited a deleted one are rebuilt by the next ``es reindex_database``.
    """
    left = sorted(run.options.get(INDEX_PENDING, ()))
    logger.error(
        "analysis undo %s: %d resources could not be indexed after %d calls, "
        "reindex them: %s",
        run.pk,
        len(left),
        INDEX_TRIES_MAX,
        ", ".join(left),
    )
    set_options(run, **{INDEX_PENDING: [], INDEX_FAILED: False, INDEX_TRIES: 0})
    _finish(run)


def _kept(kind, reason, **ids):
    return {"kind": kind, "reason": reason, **ids}


def _manifest_named_elsewhere(globalid):
    """Whether a tile names the manifest *globalid* (the row's own manifest tile is gone by then)."""
    nodegroups = Node.objects.filter(datatype="manifest").values("nodegroup_id")
    return (
        TileModel.objects.filter(nodegroup_id__in=nodegroups)
        .annotate(text=Cast("data", TextField()))
        .filter(text__contains=str(globalid))
        .exists()
    )


def _undo_manifest(journal, removed, kept):
    """Remove the manifest the journal of a row names, with its ``File`` rows and bytes, once no tile of the row names it.

    It stays while the row's manifest tile does (that tile or its Analysis is
    kept), and is kept, with a reason, when its canvases are no longer the
    journaled ones (``kept_modified``), another tile names it (``kept_linked``)
    or a canvas carries an annotation (``manifest_annotated``). A manifest the
    journal names without a tile (the images were not finished) goes the same
    way.
    """
    state = journal.get("manifest") or {}
    held = [t["id"] for t in journal.get("tiles", []) if t.get("role") == "imaging"]
    if not state.get("globalid") or TileModel.objects.filter(pk__in=held).exists():
        return
    manifest = IIIFManifest.objects.filter(globalid=state["globalid"]).first()
    if manifest is None:
        return
    if manifests.canvas_count(manifest) != len(state["items"]) or {
        str(found.pk) for found in manifests.files_of(manifest)
    } != set(state["files"]):
        reason = KEPT_MODIFIED
    elif _manifest_named_elsewhere(manifest.globalid):
        reason = KEPT_LINKED
    elif manifests.remove(manifest) == "in_use":
        reason = MANIFEST_ANNOTATED
    else:
        removed["manifests"] += 1
        return
    kept.append(
        _kept(
            "manifest",
            reason,
            manifest=str(manifest.globalid),
            resource=journal.get("analysis"),
        )
    )


def _row_undo(run, row, facts, drafts, tx, attempted, touched):
    """Undo what the written *row* holds (filled fields, added tiles, its Analysis); returns nothing, the row is updated.

    Tiles added to a stored resource are taken last first, so a child the
    row added goes before the parent tile it hangs under. A tile under which
    another tile still hangs when its turn comes (a child changed since, one
    someone added) is kept as ``kept_modified``: deleting it would delete
    them with it.
    """
    journal = row.written or {}
    digests = journal.get("digests") or {}
    made = journal.get("resources", [])
    own = {m["id"] for m in made}
    fills, tiles = journal.get("fills", []), journal.get("tiles", [])
    wanted = own | {t["resource"] for t in tiles} | {f["resource"] for f in fills}
    held = writer.lock_resources(wanted)
    removed = {"resources": [], "tiles": 0, "fills": 0, "manifests": 0}
    kept = []
    for fill in reversed(fills):
        tile = _locked_tile(fill["tile"])
        resource = held.get(fill["resource"])
        if tile is None or resource is None:
            continue
        if digest(tile.data) != digests.get(fill["tile"]):
            reason = KEPT_MODIFIED
        elif not _may(run, resource, "models.write_nodegroup", tile.nodegroup_id):
            reason = NOT_EDITABLE
        else:
            _restore(run, tile, fill["old"], tx)
            removed["fills"] += 1
            touched.add(fill["resource"])
            continue
        kept.append(_kept("fill", reason, tile=fill["tile"], resource=fill["resource"]))
    for added in reversed(tiles):
        if added["resource"] in own:
            continue
        tile = _locked_tile(added["id"])
        resource = held.get(added["resource"])
        if tile is None or resource is None:
            continue
        if digest(tile.data) != digests.get(added["id"]):
            reason = KEPT_MODIFIED
        elif not _may(run, resource, "models.delete_nodegroup", tile.nodegroup_id):
            reason = NOT_EDITABLE
        elif TileModel.objects.filter(parenttile_id=tile.pk).exists():
            reason = KEPT_MODIFIED
        else:
            files_undo.delete_tile(run, tile, tx)
            removed["tiles"] += 1
            touched.add(added["resource"])
            continue
        kept.append(_kept("tile", reason, tile=added["id"], resource=added["resource"]))
    restricted = set(journal.get("embargo", []))
    for entry in made:
        instance = held.get(entry["id"])
        if entry["model"] != "analysis" or instance is None:
            continue
        reason = _verdict(instance, facts, drafts)
        if reason is None and not _delete_resource(
            run, instance, tx, entry["id"] in restricted, attempted, touched
        ):
            reason = NOT_EDITABLE
        if reason:
            kept.append(_kept("analysis", reason, resource=entry["id"]))
        else:
            removed["resources"].append(entry["id"])
    _undo_manifest(journal, removed, kept)
    journal["undone"] = {
        "outcome": "kept" if kept else "removed",
        "kept": kept,
        "removed": removed,
    }
    row.written, row.error = journal, ""
    row.state = "kept" if kept else "undone"
    row.save(update_fields=["state", "error", "written", "updated_at"])
    outcome = "kept" if kept else "removed"
    transaction.on_commit(lambda: metrics.analysis_row(outcome))


def _fail_row(row_id):
    AnalysisRow.objects.filter(pk=row_id).update(
        error=UNDO_FAILED, updated_at=timezone.now()
    )


def _undo_row(run, row_id, facts, drafts, touched):
    """Undo the row *row_id* in one transaction (run, row, resources); a failure rolls it back and marks it ``undo_failed``."""
    tx = files_undo.undo_transaction_id(run)
    attempted, done = [], set()
    try:
        with transaction.atomic():
            MeasurementRun.objects.select_for_update().filter(pk=run.pk).first()
            row = (
                AnalysisRow.objects.select_for_update()
                .filter(pk=row_id, run=run, state="written")
                .first()
            )
            if row is None:
                return
            _row_undo(run, row, facts, drafts, tx, attempted, done)
            _owe_index(run, done)
        touched.update(done)
    except SoftTimeLimitExceeded:
        writer.index_resources(attempted)
        raise
    except Exception:
        logger.exception("analysis undo: a row failed")
        writer.index_resources(attempted)
        _fail_row(row_id)


def _settled(journal):
    """The resource ids a settled row's undo has already decided."""
    undone = (journal or {}).get("undone") or {}
    ids = set((undone.get("removed") or {}).get("resources", []))
    ids.update(
        k["resource"]
        for k in undone.get("kept", [])
        if k["kind"] in ("analysis", "sample", "component")
    )
    return ids


def _pending(run, model):
    """``[(row id, resource id)]`` of the resources of *model* a settled row created that still exist and are undecided, last row first."""
    found = []
    rows = AnalysisRow.objects.filter(run=run, state__in=UNDONE_STATES, error="")
    for row_id, journal in rows.order_by("-position").values_list("pk", "written"):
        settled = _settled(journal)
        found.extend(
            (str(row_id), made["id"])
            for made in (journal or {}).get("resources", [])
            if made["model"] == model and made["id"] not in settled
        )
    existing = {
        str(pk)
        for pk in ResourceInstance.objects.filter(
            pk__in=[resource for _row, resource in found]
        ).values_list("pk", flat=True)
    }
    return [pair for pair in found if pair[1] in existing]


def _record(row, model, resource_id, reason):
    """Note the decision about a Sample or Component in its row's ``undone``; a kept one turns the row ``kept``."""
    journal = row.written
    undone = journal["undone"]
    if reason is None:
        undone["removed"]["resources"].append(resource_id)
        return
    undone["kept"].append(_kept(model, reason, resource=resource_id))
    undone["outcome"] = "kept"
    row.state = "kept"


def _undo_resource(run, row_id, resource_id, facts, drafts, touched):
    """Decide one Sample or Component of the run in one transaction (run, owner row, resource); the resources to index afterwards are added to *touched*."""
    tx = files_undo.undo_transaction_id(run)
    attempted, related = [], set()
    try:
        with transaction.atomic():
            MeasurementRun.objects.select_for_update().filter(pk=run.pk).first()
            row = (
                AnalysisRow.objects.select_for_update()
                .filter(pk=row_id, run=run, state__in=UNDONE_STATES)
                .first()
            )
            if row is None or resource_id in _settled(row.written):
                return
            instance = writer.lock_resources({resource_id}).get(resource_id)
            if instance is None:
                return
            model = facts.made[resource_id][0]
            reason = _verdict(instance, facts, drafts)
            restricted = resource_id in set(row.written.get("embargo", []))
            if reason is None and not _delete_resource(
                run, instance, tx, restricted, attempted, related
            ):
                reason = NOT_EDITABLE
            _record(row, model, resource_id, reason)
            row.save(update_fields=["state", "written", "updated_at"])
            _owe_index(run, related)
        touched.update(related)
    except SoftTimeLimitExceeded:
        writer.index_resources(attempted)
        raise
    except Exception:
        logger.exception("analysis undo: a resource failed")
        writer.index_resources(attempted)
        _fail_row(row_id)


def _counts(run):
    """``(removed, kept)`` totals the notice states: every record, tile, field and file removed, every entry kept."""
    out = report(run)
    return sum(out["removed"].values()), len(out["kept"])


def _message(run):
    removed, kept = _counts(run)
    with translation.override(run.language):
        return gettext(
            "Analysis campaign removed - removed: %(removed)d, kept: %(kept)d."
        ) % {"removed": removed, "kept": kept}


def _finish(run):
    """End the undo: ``undone`` only when nothing is left, failed or waiting to be indexed, decided under the run's row lock; returns whether it is."""
    from arches.app.tasks import notify_completion

    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        if (
            locked.options.get(INDEX_PENDING)
            or AnalysisRow.objects.filter(run=run, state="written").exists()
            or failed_rows(run).exists()
            or files_undo.failed_items(run).exists()
            or files_undo.roots_left(run)
            or any(_pending(run, model) for model in MODELS_AFTER_ROWS)
        ):
            return False
        moved = intake.transition(
            run.pk, "undoing", "undone", finished_at=timezone.now()
        )
    staging.remove_run(run.id)
    run.refresh_from_db()
    if moved:
        metrics.measurement_run("undone")
        notify_completion(_message(run), run.user)
    return True


def _undo_files(run, chunk, touched):
    """One chunk of the files; ``None`` when none was left to undo, else what ``undo_run`` answers.

    A chunk that ended the files still answers truthy: the next call checks
    for failed files before the rows start.
    """
    if not files_undo.roots_left(run):
        return None
    more = files_undo.undo_items(run, chunk, touched)
    return intake.WAIT if more == intake.WAIT else True


def _undo_rows(run, chunk):
    """One chunk of the written rows, last written first; returns whether rows are left to do.

    When the run's user may no longer work (``user_may_work``: account disabled
    or out of « Resource Editor ») no row is undone: the chunk's rows keep their
    state and get ``undo_failed``, for a later retry.
    """
    ids = list(
        AnalysisRow.objects.filter(run=run, state="written", error="")
        .order_by("-position", "-id")
        .values_list("pk", flat=True)[: chunk or UNDO_CHUNK]
    )
    if ids and not user_may_work(run):
        AnalysisRow.objects.filter(pk__in=ids, state="written").update(
            error=UNDO_FAILED, updated_at=timezone.now()
        )
        return True
    touched = set()
    try:
        facts, drafts = _facts(run), draft_state_id_set()
        for row_id in ids:
            _undo_row(run, row_id, facts, drafts, touched)
    finally:
        _index(run, touched)
    return bool(ids)


def _undo_resources(run, chunk):
    """One chunk of Samples, then Components, once no row is left; returns whether resources are left to do.

    When the run's user may no longer work, nothing is decided: the owner rows
    of the chunk get ``undo_failed`` and the resources stay undecided for a retry.
    """
    facts, drafts = _facts(run), draft_state_id_set()
    for model in MODELS_AFTER_ROWS:
        pending = _pending(run, model)
        if pending and not user_may_work(run):
            for row_id in {row for row, _resource in pending[: chunk or UNDO_CHUNK]}:
                _fail_row(row_id)
            return True
        if pending:
            touched = set()
            try:
                for row_id, resource_id in pending[: chunk or UNDO_CHUNK]:
                    _undo_resource(run, row_id, resource_id, facts, drafts, touched)
            finally:
                _index(run, touched)
            return True
    return False


def _undo_leftovers(run):
    """Remove the manifests the run made that no journal names (a write killed between the view's answer and the journal)."""
    for manifest in manifests.leftovers(run):
        manifests.remove(manifest)


def _step(run, chunk):
    if run.options.get(INDEX_FAILED):
        set_options(run, **{INDEX_FAILED: False})
    _index(run, set(run.options.get(INDEX_PENDING, ())))
    touched = set()
    try:
        more = _undo_files(run, chunk, touched)
    finally:
        _index(run, touched)
    if more:
        return more
    files_undo.settle_partners(run)
    if files_undo.failed_items(run).exists():
        return False
    if _undo_rows(run, chunk):
        return True
    if AnalysisRow.objects.filter(run=run, state="written").exists():
        return False
    if failed_rows(run).exists():
        return False
    _undo_leftovers(run)
    if _undo_resources(run, chunk):
        return True
    if not _finish(run) and run.options.get(INDEX_PENDING):
        tries = run.options.get(INDEX_TRIES, 0) + 1
        if tries < INDEX_TRIES_MAX:
            set_options(run, **{INDEX_FAILED: True, INDEX_TRIES: tries})
        else:
            _give_up_indexing(run)
    return False


def undo_run(run, *, chunk=None):
    """Undo one chunk of *run* synchronously; returns whether work remains.

    Same contract as ``measurement_files.undo.undo_run``: truthy while work
    remains, ``intake.WAIT`` (truthy) when another call holds the run or when
    the files' chunk moved none, ``False`` when the run is not ``undoing``, at
    the end, or when only failed items or rows are left (the run stays
    ``undoing`` until a new ``POST undo`` puts them back). The files go first;
    rows and resources wait while a file's undo has failed (a retry may still
    remove its tiles). The heartbeat is set at the start and the
    end of the call. A run of another kind raises ``ValueError("wrong_kind")``.
    """
    check_kind(run)
    run.refresh_from_db()
    run._ms_permitted = {}
    if run.state != "undoing":
        return False
    with writer.chunk_lock(f"ms-analysis-undo:{run.pk}") as held:
        if not held:
            return intake.WAIT
        intake.beat(run.pk)
        try:
            return _step(run, chunk)
        finally:
            intake.beat(run.pk)


def _names(ids, language):
    """``{resource id: display name}`` for *ids*, in *language* (any other when it has none)."""
    with translation.override(language):
        return {
            str(r.pk): creation.resource_label(r)
            for r in ResourceInstance.objects.filter(pk__in=list(ids))
        }


def readable_names(ids, run, hidden=None):
    """``{resource id: name}`` for *ids*, in the run's language, without the resources in ``hidden_resource_ids`` of the run's user (read when *hidden* is ``None``)."""
    if hidden is None:
        hidden = hidden_resource_ids(run.user)
    return {k: v for k, v in _names(ids, run.language).items() if k not in hidden}


def report(run):
    """What the undo did: ``{"removed": counts, "kept": [entries], "failed": n}``.

    ``removed`` counts what went, by kind (analyses, samples, components,
    tiles and fields of stored resources, files); each ``kept`` entry is
    ``{"kind", "id", "name", "reason", "label"}`` (the name of the resource it
    belongs to, the sentence of the reason in the run's language). The name is
    blank when that resource, or the run's Document, is in
    ``hidden_resource_ids`` of the run's user (read once, only when something
    was kept). An undo that stopped with resources left to index counts one
    failure (``INDEX_FAILED``): another call retries them.
    """
    removed = dict.fromkeys(
        ("analyses", "samples", "components", "tiles", "fills", "files", "manifests"),
        0,
    )
    entries, models, failed = [], {}, 0
    rows = AnalysisRow.objects.filter(run=run).order_by("position", "id")
    for row in rows:
        journal = row.written or {}
        for entry in journal.get("resources", []):
            models[entry["id"]] = entry["model"]
        failed += row.error == UNDO_FAILED
        undone = journal.get("undone")
        if not undone:
            continue
        for resource_id in undone["removed"]["resources"]:
            removed[PLURALS[models[resource_id]]] += 1
        removed["tiles"] += undone["removed"]["tiles"]
        removed["fills"] += undone["removed"]["fills"]
        removed["manifests"] += undone["removed"].get("manifests", 0)
        for kept in undone["kept"]:
            entries.append(
                {
                    "kind": kept["kind"],
                    "id": kept.get("tile") or kept.get("manifest") or kept["resource"],
                    "of": kept.get("resource"),
                    "reason": kept["reason"],
                }
            )
    for item in run.items.order_by("source_name", "id"):
        undone = (item.written or {}).get("undone")
        failed += item.state == "failed" and item.error == files_undo.UNDO_FAILED
        if not undone:
            continue
        if undone["outcome"] == "removed":
            removed["files"] += len((item.written or {}).get("files", []))
        elif undone["outcome"] in ("kept_modified", "not_editable"):
            tiles = (item.written or {}).get("tiles") or [{"id": str(item.id)}]
            entries.append(
                {
                    "kind": "tile",
                    "id": tiles[0]["id"],
                    "of": undone["analysis"],
                    "reason": undone["outcome"],
                }
            )
    names = {}
    if entries:
        hidden = hidden_resource_ids(run.user)
        if str(run.document_id) not in hidden:
            names = readable_names({e["of"] for e in entries if e["of"]}, run, hidden)
    with translation.override(run.language):
        kept = [
            {
                "kind": e["kind"],
                "id": e["id"],
                "name": names.get(e["of"], ""),
                "reason": e["reason"],
                "label": gettext(UNDO_REASONS[e["reason"]]),
            }
            for e in entries
        ]
    failed += bool(run.options.get(INDEX_FAILED))
    return {"removed": removed, "kept": kept, "failed": failed}
