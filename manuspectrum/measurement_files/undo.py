"""« Supprimer »: undo exactly what a measurement-files run added.

``undo_run`` takes one chunk of ``written`` items, groups them by Analysis and
calls ``undo_analysis`` once per Analysis; the Celery task
``manuspectrum.measurement_undo`` calls it again while work remains. At the end
the run is ``undone`` and its staging directory is removed.

Only what the run created is ever touched, and only while it is still as the
writer left it:

- a recorded tile whose stored data no longer has the recorded digest was
  edited since: the whole item is kept, with its ``File`` rows
  (``kept_modified``);
- a recorded tile that is gone counts as ``already_gone``;
- a parent tile is deleted only when the run created it, it is unedited and no
  child tile is left under it; one the run only filled (its ``Filename`` and
  ``Format`` nodes) is emptied again under the same conditions;
- tiles and ``File`` rows the run did not record are never read for deletion.

One Analysis is undone in one transaction holding a lock on the run row, then on its row (the writer takes them in the same order). Arches
removes the bytes of a ``File`` in its ``post_delete`` signal, at once, and a
``File`` row follows its tile on delete: the rows are detached from their tiles
first, the tiles are deleted, and the rows are deleted on commit, so a rolled
back undo keeps tiles, rows and bytes. Tile deletions go under the undo
transaction id (``undo_transaction_id``, never the run's own, which Arches'
workflow reversal would replay), with no user, and the author is named on their
``tile delete`` rows afterwards.

``item.written["undone"]`` records the outcome of an item
(``{"outcome", "analysis", "label"}``) and ``report`` is read from it.
"""

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass

from celery.exceptions import SoftTimeLimitExceeded
from django.db import transaction
from django.utils import timezone

from arches.app.models.models import File, ResourceInstance, TileModel
from arches.app.models.tile import Tile
from arches.app.utils.permission_backend import user_can_edit_resource

from manuspectrum.measurement_files import decisions, intake, prepare, staging
from manuspectrum.measurement_files.writer import (
    WRITE_CHUNK,
    _index_after_commit,
    index_touched,
    _scope,
    digest,
    nodegroups_allow,
    save_tile,
    user_may_work,
)
from manuspectrum.models import MeasurementItem, MeasurementRun
from manuspectrum.observability import metrics
from manuspectrum.utils.edit_log import attribute
from manuspectrum.utils.public_visibility import hidden_resource_ids

logger = logging.getLogger(__name__)

UNDO_FAILED = "undo_failed"
OUTCOME_STATE = {
    "removed": "removed",
    "already_gone": "removed",
    "skipped": "removed",
    "kept_modified": "kept",
    "not_editable": "kept",
}


@dataclass
class UndoResult:
    item_id: str
    state: str
    outcome: str


def undo_transaction_id(run):
    """The edit-log transaction id of the run's undo: a random UUID stored on the run, made once.

    A stale copy of the run reads the stored value; two concurrent first calls
    end on the same id (the conditional update sets it only while it is empty).
    """
    if run.undo_transaction_id is None:
        MeasurementRun.objects.filter(
            pk=run.pk, undo_transaction_id__isnull=True
        ).update(undo_transaction_id=uuid.uuid4())
        run.undo_transaction_id = (
            MeasurementRun.objects.filter(pk=run.pk)
            .values_list("undo_transaction_id", flat=True)
            .get()
        )
    return run.undo_transaction_id


def _is_root(item):
    written = item.written or {}
    return "tiles" in written or "skipped" in written


def _labels(run):
    try:
        return {c.id: c.name for c in prepare.load_snapshot(run)[0]}
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        logger.exception("measurement undo: catalogue snapshot unreadable")
        return {}


def _recorded_tiles(written):
    return [t["id"] for t in written.get("tiles", [])]


def _outcome(written):
    """``(outcome, present tiles)`` of one item against the tiles that exist now.

    The recorded tiles are locked before their digests are compared, so an
    edit cannot slip in between the check and the delete.
    """
    ids = _recorded_tiles(written)
    if not ids:
        return "skipped", []
    present = {
        str(t.pk): t
        for t in Tile.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    }
    if not present:
        return "already_gone", []
    digests = written.get("digests", {})
    for tile_id, tile in present.items():
        if digests.get(tile_id) != digest(tile.data):
            return "kept_modified", []
    return "removed", list(present.values())


def delete_tile(run, tile, tx):
    """Delete *tile* inside transaction *tx* and name the run's user on its edit-log row."""
    tile_id = tile.tileid
    tile.delete(index=False, transaction_id=tx)
    attribute(tx, tile_id, run.user, "tile delete")


def _drop_files(file_ids):
    for row in File.objects.filter(pk__in=file_ids):
        row.delete()


def _created_parents(run, analysis_id):
    """``{parent tile id: recorded digest}`` of the parents the run created in *analysis_id*."""
    recorded = {}
    for written in run.items.values_list("written", flat=True):
        parent = (written or {}).get("parent_tile") or {}
        if parent.get("created"):
            recorded[parent["id"]] = (written.get("digests") or {}).get(parent["id"])
    if not recorded:
        return {}
    ours = TileModel.objects.filter(
        pk__in=list(recorded), resourceinstance_id=analysis_id
    ).values_list("pk", flat=True)
    return {str(pk): recorded[str(pk)] for pk in ours}


def _drop_parents(run, analysis_id, tx):
    """Delete the unedited, childless parent tiles the run created; returns whether one went."""
    gone = False
    for parent_id, recorded in _created_parents(run, analysis_id).items():
        if TileModel.objects.filter(parenttile_id=parent_id).exists():
            continue
        parent = Tile.objects.filter(pk=parent_id).first()
        if parent is None or recorded != digest(parent.data):
            continue
        delete_tile(run, parent, tx)
        gone = True
    return gone


def _restore_parents(run, analysis_id, tx):
    """Empty the nodes of existing parent tiles the run filled; returns whether one was.

    A parent is restored only while it is as the writer left it (digest) and
    no tile the run recorded is left under it.
    """
    recorded, tiles = {}, set()
    for written in run.items.values_list("written", flat=True):
        written = written or {}
        tiles.update(t["id"] for t in written.get("tiles", []))
        filled = written.get("parent_filled")
        if filled:
            recorded[filled["id"]] = (
                (written.get("digests") or {}).get(filled["id"]),
                filled["nodes"],
            )
    restored = False
    for parent_id, (stored, nodes) in recorded.items():
        parent = Tile.objects.filter(
            pk=parent_id, resourceinstance_id=analysis_id
        ).first()
        if parent is None or stored != digest(parent.data):
            continue
        if TileModel.objects.filter(parenttile_id=parent_id, pk__in=tiles).exists():
            continue
        parent.data = {**parent.data, **{node: None for node in nodes}}
        save_tile(parent, tx, run.user, "tile edit")
        restored = True
    return restored


def undo_analysis(run, analysis_id, items, touched=None):
    """Undo the written *items* of one Analysis in one transaction; returns their ``UndoResult``.

    An item already undone, or no longer ``written``, is skipped. An Analysis
    the run's user can no longer edit, or whose file-list nodegroup or
    ``Data resource`` parent the user may no longer delete from, keeps its items
    (``not_editable``). When the user left « Resource Editor » or the account is
    disabled (``user_may_work``), the items are ``failed`` with ``undo_failed``
    instead: the run stays ``undoing`` until a new ``POST undo`` by a user
    with their rights retries them. The Analysis is indexed once on commit when
    something was removed, or added to the *touched* set for the caller's
    ``index_touched``.
    """
    analysis_id = str(analysis_id)
    tx = undo_transaction_id(run)
    labels = _labels(run)
    results, counted = [], []
    with transaction.atomic():
        MeasurementRun.objects.select_for_update().filter(pk=run.pk).first()
        row = (
            ResourceInstance.objects.select_for_update(of=("self",))
            .select_related("resource_instance_lifecycle_state")
            .filter(pk=analysis_id)
            .first()
        )
        permitted = user_may_work(run)
        editable = (
            row is not None
            and permitted
            and user_can_edit_resource(run.user, resource=row)
            and nodegroups_allow(run, "models.delete_nodegroup", _scope(analysis_id))
        )
        fresh = MeasurementItem.objects.select_for_update(of=("self",)).filter(
            pk__in=[i.pk for i in items], state="written"
        )
        received = False
        for item in fresh:
            if not _is_root(item):
                continue
            written = item.written or {}
            if not permitted:
                item.state, item.error = "failed", UNDO_FAILED
                item.touched_at = timezone.now()
                item.save()
                results.append(UndoResult(str(item.pk), "failed", UNDO_FAILED))
                continue
            if row is None:
                outcome, present = _outcome(written)[0], []
            elif not editable:
                outcome, present = "not_editable", []
            else:
                outcome, present = _outcome(written)
            if outcome == "removed":
                files = written.get("files", [])
                File.objects.filter(pk__in=files).update(tile=None)
                for tile in present:
                    delete_tile(run, tile, tx)
                received = True
                transaction.on_commit(lambda ids=files: _drop_files(ids))
            state = OUTCOME_STATE[outcome]
            written["undone"] = {
                "outcome": outcome,
                "analysis": analysis_id,
                "label": labels.get(analysis_id, ""),
            }
            item.state, item.written = state, written
            item.touched_at = timezone.now()
            item.save()
            MeasurementItem.objects.filter(
                run=run, state="written", written__with=str(item.pk)
            ).update(state=state, touched_at=timezone.now())
            results.append(UndoResult(str(item.pk), state, outcome))
            counted.append((item.detected_format, state))
        if row is not None and editable:
            dropped = _drop_parents(run, analysis_id, tx)
            restored = _restore_parents(run, analysis_id, tx)
            received = received or dropped or restored
        if received:
            _index_after_commit(analysis_id, touched)
    for format_name, state in counted:
        metrics.measurement_file(format_name, state)
    return results


def _analysis_of(item):
    analysis_id = decisions.effective_analysis(item)
    if analysis_id is None:
        for tile_id in _recorded_tiles(item.written or {}):
            tile = TileModel.objects.filter(pk=tile_id).first()
            if tile is not None:
                return tile.resourceinstance_id
    return analysis_id


def settle_partners(run):
    """Move written partners whose root is gone to their root's state."""
    for partner in run.items.filter(state="written", written__has_key="with"):
        root = run.items.filter(pk=partner.written["with"]).first()
        if root is not None and root.state == "failed":
            continue
        state = root.state if root and root.state != "written" else "removed"
        MeasurementItem.objects.filter(pk=partner.pk).update(
            state=state, touched_at=timezone.now()
        )


def roots_left(run):
    """Whether a written item of *run* still waits for its undo."""
    return any(_is_root(i) for i in run.items.filter(state="written"))


def failed_items(run):
    """The items whose undo failed (they stay in ``failed`` until a new undo retries them)."""
    return run.items.filter(state="failed", error=UNDO_FAILED)


def _finish(run):
    """End the undo: ``undone`` only when no item failed; the run stays ``undoing`` otherwise.

    Decided under the run's row lock, where a retry (``POST undo``) cannot
    slip in between the checks. Returns whether the run is ``undone``.
    """
    settle_partners(run)
    with transaction.atomic():
        MeasurementRun.objects.select_for_update().get(pk=run.pk)
        if failed_items(run).exists() or roots_left(run):
            return False
        moved = intake.transition(
            run.pk, "undoing", "undone", finished_at=timezone.now()
        )
    staging.remove_run(run.id)
    if moved:
        metrics.measurement_run("undone")
    run.refresh_from_db()
    return True


def undo_run(run, *, chunk=None):
    """Undo one chunk of *run* synchronously; returns whether work remains.

    ``intake.WAIT`` (truthy) when work remains but the chunk moved no item; this
    happens only when ``undo_analysis`` leaves every root of the chunk ``written``
    (a ``POST undo`` retry putting failed items back during the chunk can also
    raise the count, which adds one pause);
    ``False`` when the run is not ``undoing``, once nothing is left to undo, or
    when only failed items are left. An Analysis that fails goes to ``failed``
    with ``error="undo_failed"`` and keeps what it holds; the run is
    ``undone`` (its staging removed) only when none failed, otherwise it stays
    ``undoing`` and a new ``POST undo`` retries them. The run's heartbeat is set
    at the start and the end of the chunk.
    """
    run.refresh_from_db()
    run._ms_permitted = {}
    if run.state != "undoing":
        return False
    intake.beat(run.pk)
    try:
        return _undo_chunk(run, chunk)
    finally:
        intake.beat(run.pk)


_FINISH = object()


def _undo_chunk(run, chunk):
    """Undo the chunk, index its Analyses, then end the phase when nothing is left.

    The index pass is one bulk pass at the end of the chunk. A hard kill in the
    middle of a chunk can leave its committed Analyses unindexed until the next
    index of those resources.
    """
    touched = set()
    try:
        more = undo_items(run, chunk, touched)
    finally:
        index_touched(sorted(touched))
    if more is _FINISH:
        _finish(run)
        return False
    return more


def undo_items(run, chunk, touched):
    """Undo one chunk of written root items, adding the Analyses touched to *touched*; returns the chunk verdict (``True`` while items remain, else ``intake.WAIT`` or the finish marker)."""
    roots = [i for i in run.items.filter(state="written").order_by("id") if _is_root(i)]
    items = roots[: chunk or WRITE_CHUNK]
    groups = defaultdict(list)
    for item in items:
        groups[_analysis_of(item)].append(item)
    for analysis_id, members in groups.items():
        try:
            if analysis_id is None:
                raise ValueError("no analysis")
            undo_analysis(run, analysis_id, members, touched)
        except SoftTimeLimitExceeded:
            raise
        except Exception:
            logger.exception("measurement analysis undo failed")
            ids = [m.pk for m in members]
            MeasurementItem.objects.filter(pk__in=ids, state="written").update(
                state="failed", error=UNDO_FAILED, touched_at=timezone.now()
            )
    left = sum(1 for i in run.items.filter(state="written") if _is_root(i))
    if left:
        return True if left < len(roots) else intake.WAIT
    return _FINISH


def report(run):
    """What the undo did: ``removed`` and ``already_gone`` counts, the items kept and the ones that failed.

    The label of a kept item is the one the undo recorded, blank when the
    Analysis or the run's Document is in ``hidden_resource_ids`` of the user.
    """
    hidden = document_hidden = None
    out = {
        "removed": 0,
        "already_gone": 0,
        "kept_modified": [],
        "not_editable": [],
        "failed": 0,
    }
    for item in run.items.order_by("source_name", "id"):
        undone = (item.written or {}).get("undone")
        if item.state == "failed" and item.error == UNDO_FAILED:
            out["failed"] += 1
        elif not undone:
            continue
        elif undone["outcome"] == "removed":
            out["removed"] += 1
        elif undone["outcome"] == "already_gone":
            out["already_gone"] += 1
        elif undone["outcome"] in ("kept_modified", "not_editable"):
            if hidden is None:
                hidden = hidden_resource_ids(run.user)
                document_hidden = str(run.document_id) in hidden
            out[undone["outcome"]].append(
                {
                    "item": str(item.id),
                    "name": item.source_name,
                    "analysis": undone["analysis"],
                    "label": (
                        ""
                        if document_hidden or undone["analysis"] in hidden
                        else undone["label"]
                    ),
                }
            )
    return out


def reset_failed(run):
    """Put the items whose undo failed back to ``written`` so a new undo retries them."""
    return failed_items(run).update(
        state="written", error="", touched_at=timezone.now()
    )
