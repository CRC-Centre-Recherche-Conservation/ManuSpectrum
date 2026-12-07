"""The technique of an Analysis, changed from the Review step.

The technique is the node ``analysis_technique_used`` of the Analysis model (a
``reference`` node on a controlled list), found by role like the catalogue does.
``editable_ids`` says which Analyses of a run's catalogue the run's user may
correct, and ``list_items`` gives the list's items for the picker. ``change``
writes the Analysis's technique tile; the decisions journal
(``decisions._change_technique``) calls it and re-evaluates the files of the
run. A change is never undone from the workflow: the person picks the earlier
technique again.

The right is the one whose change takes effect at once, because the tile is
saved with no user and no request (Arches would turn the edit of a user who is
not a Resource Reviewer into a provisional one that waits for a review, and
tells no reviewer): the user is an active « Resource Editor », may edit the
Analysis (``user_can_edit_resource``), may write the technique nodegroup, and
is either a Resource Reviewer or the creator of the Analysis
(``accounts.creation.creators_of``). The write is saved under its own
transaction id, the author is named on its edit-log rows afterwards, and the
Analysis is indexed on commit.

A technique node that holds several references is replaced by the one chosen.
``record`` (what ``change`` returns) is the journal's account of the write:
``{analysis_id, tile_id, created, before, after, labels}``.
"""

import uuid
from collections import defaultdict
from types import SimpleNamespace

from arches.app.models.models import ResourceInstance, TileModel
from arches.app.models.tile import Tile
from arches.app.utils.permission_backend import (
    user_can_edit_resource,
    user_is_resource_reviewer,
)
from arches.extensions.controlled_lists.models import ListItem

from manuspectrum.accounts.creation import creators_of
from manuspectrum.measurement_files import catalogue, prepare, staging, writer
from manuspectrum.measurement_files.decisions import ActionError
from manuspectrum.utils.edit_log import attribute
from manuspectrum.utils.public_visibility import hidden_resource_ids
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.views.summary_service import GraphIndex


def _node():
    return role_node(*ROLES["technique"])


def _list_id():
    """Id of the controlled list of the technique node, or None."""
    slug, alias = ROLES["technique"]
    index = GraphIndex.for_slug(slug)
    return index.lists.get(alias) if index else None


def _can_write_nodegroup(run, node):
    scope = SimpleNamespace(file_group=str(node.nodegroup_id), parent_group=None)
    return writer.nodegroups_allow(run, "models.write_nodegroup", scope)


def editable_ids(run, cards):
    """Ids of the *cards* whose technique the run's user may change now; none outside ``review``.

    A card must be ``editable`` in the snapshot. One reviewer check, one
    creators query and one nodegroup read serve every card.
    """
    node = _node()
    if (
        run.state != "review"
        or not _list_id()
        or not writer.user_may_work(run)
        or not _can_write_nodegroup(run, node)
    ):
        return set()
    ids = [card.id for card in cards if card.editable]
    if not ids or user_is_resource_reviewer(run.user):
        return set(ids)
    return {i for i, creator in creators_of(ids).items() if creator == run.user.pk}


def list_items(language):
    """``[{id, label, depth}]``: the items of the technique list in tree order, labelled in *language*."""
    list_id = _list_id()
    if not list_id:
        return []
    children = defaultdict(list)
    for row in ListItem.objects.filter(list_id=list_id).with_list_item_labels():
        children[row.parent_id].append(row)
    found = []

    def walk(parent, depth):
        for row in sorted(children[parent], key=lambda r: r.sortorder):
            label = row.find_best_label(language) or row.uri
            found.append({"id": str(row.id), "label": label, "depth": depth})
            walk(row.id, depth + 1)

    walk(None, 0)
    return found


def drop_snapshot(run):
    """Forget the run's catalogue snapshot; the next read builds it again from the database."""
    (staging.root() / str(run.id) / prepare.CATALOGUE_FILE).unlink(missing_ok=True)


def mark_touched(run):
    run.__dict__["_ms_technique_touched"] = True


def touched(run):
    return run.__dict__.get("_ms_technique_touched", False)


def _tile_of(analysis_id, node):
    """The tile the catalogue reads the technique from: the last one holding a value, else the last one."""
    tiles = list(
        TileModel.objects.select_for_update()
        .filter(resourceinstance_id=analysis_id, nodegroup_id=node.nodegroup_id)
        .order_by("sortorder", "tileid")
    )
    filled = [
        t for t in tiles if (t.data or {}).get(str(node.nodeid)) not in (None, "", [])
    ]
    return (filled or tiles or [None])[-1]


def _value(tile_row, node):
    return ((tile_row.data or {}).get(str(node.nodeid)) or None) if tile_row else None


def _ids(value):
    return catalogue._technique(value)[0] if value else ()


def _allowed(run, row, node):
    """Whether the run's user may write the technique of the locked Analysis *row*."""
    analysis_id = str(row.pk)
    hidden = hidden_resource_ids(run.user)
    if (
        not writer.user_may_work(run)
        or analysis_id in hidden
        or str(run.document_id) in hidden
        or not user_can_edit_resource(run.user, resource=row)
        or not _can_write_nodegroup(run, node)
    ):
        return False
    reviewer = user_is_resource_reviewer(run.user, resource=row)
    return reviewer or creators_of([analysis_id]).get(analysis_id) == run.user.pk


def _locked(analysis_id):
    return (
        ResourceInstance.objects.select_for_update(of=("self",))
        .select_related("resource_instance_lifecycle_state")
        .filter(pk=analysis_id)
        .first()
    )


def _save(run, row, node, tile_row, value):
    """Save *value* as the technique of *row* (a new tile when *tile_row* is None); returns the tile."""
    transaction_id = uuid.uuid4()
    nodeid = str(node.nodeid)
    if tile_row is None:
        tile = Tile(
            tileid=uuid.uuid4(),
            resourceinstance_id=row.pk,
            nodegroup_id=node.nodegroup_id,
            data={nodeid: value},
            sortorder=0,
        )
        edit_type = "tile create"
    else:
        tile = Tile.objects.select_for_update().get(pk=tile_row.pk)
        tile.data[nodeid] = value
        edit_type = "tile edit"
    tile.validate([])
    tile.save(index=False, transaction_id=transaction_id)
    attribute(transaction_id, tile.tileid, run.user, edit_type)
    writer._index_after_commit(str(row.pk), None)
    mark_touched(run)
    return tile


def change(run, analysis_id, item_id):
    """Write the list item *item_id* as the technique of the Analysis; returns the journal ``record``.

    Under the run lock and the Analysis lock, in the caller's transaction.
    Raises ``ActionError``: ``not_editable`` (403) when the right is gone,
    ``not_in_document`` (409), ``bad_technique`` (400) for an id outside the
    node's list, ``nothing_changed`` (422) when the Analysis already holds it.
    """
    node = _node()
    row = _locked(analysis_id)
    if node is None or row is None or not _allowed(run, row, node):
        raise ActionError("not_editable", 403)
    if not catalogue.observes_document(analysis_id, run.document_id, run.project_id):
        raise ActionError("not_in_document", 409)
    try:
        wanted = uuid.UUID(str(item_id))
    except ValueError:
        raise ActionError("bad_technique")
    item = ListItem.objects.filter(pk=wanted, list_id=_list_id()).first()
    if item is None:
        raise ActionError("bad_technique")
    tile_row = _tile_of(analysis_id, node)
    before = _value(tile_row, node)
    if _ids(before) == (str(wanted),):
        raise ActionError("nothing_changed", 422)
    after = [item.build_tile_value()]
    tile = _save(run, row, node, tile_row, after)
    return {
        "analysis_id": str(analysis_id),
        "tile_id": str(tile.tileid),
        "created": tile_row is None,
        "before": before,
        "after": after,
        "labels": {
            "before": catalogue._technique(before)[1] if before else {},
            "after": catalogue._technique(after)[1],
        },
    }
