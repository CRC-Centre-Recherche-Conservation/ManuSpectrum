"""Bulk write of tiles: the steps of ``Tile.save`` that a bulk insert replays.

A caller inserts ``Tile`` rows with ``TileModel.objects.bulk_create`` instead of
one ``Tile.save`` per tile (Arches 8.2.0a27, ``arches/app/models/tile.py``). The
functions here replay, in this order:

1. ``validate``: ``datatype.validate`` on every (tile, node) of the staged tiles;
2. ``run_hook(…, "pre_tile_save")``: the datatype ``pre_tile_save`` (before the
   write transaction opens, see ``stage``);
3. ``run_hook(…, "post_tile_save")``: the datatype ``post_tile_save``
   (``resource_x_resource`` rows of resource-instance nodes);
4. ``run_hook(…, "after_update_all")``: the datatype ``after_update_all``, once
   per datatype of a tile (``geojson_geometries``);
5. ``save_descriptors``: names and descriptions once per resource, after the
   tiles are inserted;
6. ``write_edit_log`` and ``write_creation_edit``: the ``EditLog`` rows
   ``Tile.save`` and ``Resource.save`` would have written.

What ``Tile.save`` does and these functions do not, and the caller owns:

- the graph functions of ``_getFunctionClassInstances`` (``pre_save``,
  ``post_save``, ``on_import``…);
- the model ``pre_save`` / ``post_save`` signals of ``TileModel`` (a bulk insert
  sends none);
- provisional edits (no request, no user);
- ``check_for_missing_nodes``, ``check_for_constraint_violation`` and
  ``populate_missing_nodes``;
- the indexing of each tile (the caller indexes a resource once, at the end).

The functions write nothing to the resource tables except what the hooks and
descriptors write; the caller opens and commits the transaction.
"""

import uuid

from manuspectrum.utils import edit_log


def nodes_by_id(serialized_graph):
    """Nodes of a serialized graph keyed by their id as a string."""
    return {str(n["nodeid"]): n for n in (serialized_graph or {}).get("nodes", [])}


def validate(tiles, nodes_by_id, factory):
    """Tier-2 validate-net: run ``datatype.validate()`` on every (tile, node).

    Raises ``TileValidationError`` on any ERROR-level result.
    ``strict=False`` avoids the per-ref existence check on
    resource-instance datatypes.
    """
    from arches.app.models.tile import TileValidationError
    from types import SimpleNamespace

    for tile in tiles:
        for nodeid, value in tile.data.items():
            node = nodes_by_id.get(str(nodeid))
            if node is None:
                continue
            datatype = factory.get_instance(node["datatype"])
            node_ns = SimpleNamespace(**node)
            errors = datatype.validate(value, node=node_ns, strict=False, request=None)
            for err in errors or []:
                if err.get("type") == "ERROR":
                    raise TileValidationError(err.get("message", ""))


def run_hook(tiles, nodes_by_id, factory, method_name):
    """Replay a datatype hook the bulk write skips, named by *method_name*.

    ``pre_tile_save`` / ``post_tile_save`` run for every (tile, node), as
    ``Tile.save()`` runs them:

    - ``pre_tile_save``: IIIF manifest import rewrites the URL to
      ``/manifest/{globalid}`` so Mirador can serve external manifests.
    - ``post_tile_save``: R2R relationship creation via the Arches SQL
      function that populates ``resource_x_resource``.

    ``after_update_all`` is called as ``method(tile=tile)``, once per
    datatype of a tile. ``Tile.after_update_all()`` calls it once per
    node of the nodegroup; the hook only receives the tile, so a datatype
    present on several nodes would do the same work several times (the
    geojson datatype refreshes ``geojson_geometries`` for the whole tile).
    """
    for tile in tiles:
        replayed_datatypes = set()
        for nodeid in list(tile.data.keys()):
            node = nodes_by_id.get(str(nodeid))
            if node is None:
                continue
            if method_name == "after_update_all":
                if node["datatype"] in replayed_datatypes:
                    continue
                replayed_datatypes.add(node["datatype"])
            datatype = factory.get_instance(node["datatype"])
            method = getattr(datatype, method_name)
            if method_name == "post_tile_save":
                method(tile, nodeid, request=None)
            elif method_name == "after_update_all":
                method(tile=tile)
            else:
                method(tile, nodeid)


def stage(tiles, nodes_by_id, factory):
    """Validate *tiles* and run their ``pre_tile_save`` hooks.

    Runs before the write transaction opens, never inside it:
    ``pre_tile_save`` on a IIIF manifest node fetches the manifest over
    HTTP, and a transaction held open meanwhile keeps its connection and row
    locks. Writes nothing to the resource tables. Raises what the validators
    and hooks raise (``TileValidationError``, ``requests.HTTPError``…).
    """
    validate(tiles, nodes_by_id, factory)
    run_hook(tiles, nodes_by_id, factory, "pre_tile_save")


def write_edit_log(tiles, resource, user, tx_id, note="resource creation"):
    """Build one ``EditLog`` row per tile and bulk-insert them.

    ``displayname`` is computed here, after the caller has called
    ``resource.save_descriptors()``, so the name reflects the committed
    descriptors. A tile's own ``_mspectrum_transaction_id`` wins over *tx_id*.
    ``EditLog`` is imported locally so the patch target stays
    ``arches.app.models.models.EditLog``.
    """
    from arches.app.models.models import EditLog
    from django.utils import timezone

    displayname = resource.displayname()

    user_fields = edit_log.user_fields(user)

    now = timezone.now()
    fallback_tx = tx_id or uuid.uuid4()
    edits = [
        EditLog(
            transactionid=getattr(t, "_mspectrum_transaction_id", None) or fallback_tx,
            resourcedisplayname=displayname,
            resourceclassid=str(resource.graph_id),
            resourceinstanceid=str(t.resourceinstance_id),
            nodegroupid=str(t.nodegroup_id),
            tileinstanceid=str(t.tileid),
            edittype="tile create",
            newvalue=t.data,
            oldvalue={},
            timestamp=now,
            **user_fields,
            note=note,
        )
        for t in tiles
    ]
    EditLog.objects.bulk_create(edits)


def write_creation_edit(resource, user, tx_id):
    """Write the ``create`` edit-log row of a resource created by bulk insert.

    Arches' transaction reversal (a workflow's Quit) deletes a resource by
    its ``create`` row; the bulk path writes only ``tile create`` rows, so
    without this one the reversal would leave the emptied resource.
    """
    from arches.app.models.models import EditLog
    from django.utils import timezone

    EditLog.objects.create(
        transactionid=tx_id or uuid.uuid4(),
        resourcedisplayname=resource.displayname(),
        resourceclassid=str(resource.graph_id),
        resourceinstanceid=str(resource.pk),
        edittype="create",
        timestamp=timezone.now(),
        **edit_log.user_fields(user),
    )


def save_descriptors(resources):
    """Refresh descriptors for a batch, hoisting the per-graph Node fetch
    (3N->1 per graph) and the FunctionXGraph load (N->1 per graph) while
    delegating ALL value logic to the UNMODIFIED per-resource
    save_descriptors -> MultiDescriptor pipeline (byte-identical output,
    interlink-safe because each resource is persisted before the next).

    PARTITIONS by graph_id: a batch is NOT necessarily homogeneous, and a
    single flat node list applied across graphs silently yields empty
    descriptors. `resources` MUST already be ordered parents-before-children
    so a child's resource-instance descriptor renders against a persisted
    parent, exactly as the unitary path.
    """
    from arches.app.models import models

    graph_ids = []
    for r in resources:
        gid = str(r.graph_id)
        if gid not in graph_ids:
            graph_ids.append(gid)

    node_cache = {}
    fxg_cache = {}
    for gid in graph_ids:
        node_cache[gid] = list(models.Node.objects.filter(graph_id=gid))
        fxg_cache[gid] = list(
            models.FunctionXGraph.objects.filter(
                graph_id=gid, function__functiontype="primarydescriptors"
            ).select_related("function")
        )

    for resource in resources:
        gid = str(resource.graph_id)
        resource.descriptor_function = fxg_cache[gid]
        resource.save_descriptors(context={"_prefetched_graph_nodes": node_cache[gid]})
