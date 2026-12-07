"""Analysis « Component observed by Analysis »: one resource becomes a list of resources.

The node `component_observed` of the `analysis` model goes from
`resource-instance` (select widget) to `resource-instance-list` (multiselect
widget). Stored values are unchanged: both datatypes store a list.

Arches builds its in-memory graph from the published serialization, so the
published rows of the model's current publication are edited in place, only
where they still hold the old value, and one `published_graph_edits` row says
so. Everything is raw SQL: no current model code runs here.

Also removes from `tiles.tiledata` the keys of required semantic nodes whose
value is JSON null (Arches never stores a semantic node; such a key makes
`Tile.save` refuse the tile, « This card requires values for the following »).

Forward only and idempotent: a database already changed by hand, or without the
Analysis model (`load_package` brings the new datatype itself), is left alone.
"""

import datetime
import json
import uuid

from django.conf import settings
from django.core.cache import cache
from django.db import migrations, transaction

ALIAS = "component_observed"
GRAPH_SLUG = "analysis"
OLD_DATATYPE = "resource-instance"
NEW_DATATYPE = "resource-instance-list"
OLD_WIDGET = "resource-instance-select-widget"
NEW_WIDGET = "resource-instance-multiselect-widget"

# Formats of manuspectrum.views.summary_service (graph_index_key, SLUG_CACHE_KEY)
# and manuspectrum.views.model_graph (pointer key), frozen here.
SUMMARY_SLUGS_KEY = "summary-graph-slugs"


def _target_nodes(cursor, graphid):
    """Ids of the node in the model and in its draft copies."""
    cursor.execute(
        """
        SELECT n.nodeid::text
        FROM nodes n
        JOIN graphs g ON g.graphid = n.graphid
        WHERE n.alias = %s AND (g.graphid = %s OR g.source_identifier = %s)
        """,
        [ALIAS, graphid, graphid],
    )
    return [row[0] for row in cursor.fetchall()]


def _widget_ids(cursor):
    cursor.execute(
        "SELECT name, widgetid::text FROM widgets WHERE name IN (%s, %s)",
        [OLD_WIDGET, NEW_WIDGET],
    )
    found = dict(cursor.fetchall())
    return found.get(OLD_WIDGET), found.get(NEW_WIDGET)


def _convert_nodes(cursor, node_ids, old_widget, new_widget):
    cursor.execute(
        "UPDATE nodes SET datatype = %s WHERE nodeid::text = ANY(%s) AND datatype = %s",
        [NEW_DATATYPE, node_ids, OLD_DATATYPE],
    )
    changed = cursor.rowcount
    if old_widget and new_widget:
        cursor.execute(
            """
            UPDATE cards_x_nodes_x_widgets SET widgetid = %s
            WHERE nodeid::text = ANY(%s) AND widgetid = %s
            """,
            [new_widget, node_ids, old_widget],
        )
        changed += cursor.rowcount
    return changed


def convert_serialization(document, node_ids, old_widget, new_widget):
    """Edit one serialized graph in place; return whether anything changed."""
    changed = False
    for node in document.get("nodes") or []:
        if node.get("nodeid") in node_ids and node.get("datatype") == OLD_DATATYPE:
            node["datatype"] = NEW_DATATYPE
            changed = True
    for link in document.get("cards_x_nodes_x_widgets") or []:
        if (
            old_widget
            and new_widget
            and link.get("node_id") in node_ids
            and link.get("widget_id") == old_widget
        ):
            link["widget_id"] = new_widget
            changed = True
    return changed


def _convert_publication(cursor, publicationid, node_ids, old_widget, new_widget):
    cursor.execute(
        "SELECT id, serialized_graph::text FROM published_graphs WHERE publicationid = %s",
        [publicationid],
    )
    changed = 0
    for row_id, text in cursor.fetchall():
        if not text:
            continue
        document = json.loads(text)
        if convert_serialization(document, node_ids, old_widget, new_widget):
            cursor.execute(
                "UPDATE published_graphs SET serialized_graph = %s::jsonb WHERE id = %s",
                [json.dumps(document), row_id],
            )
            changed += 1
    if changed:
        cursor.execute(
            """
            INSERT INTO published_graph_edits (edit_id, edit_time, publicationid, notes)
            VALUES (%s, %s, %s, %s)
            """,
            [
                str(uuid.uuid4()),
                datetime.datetime.now(datetime.timezone.utc),
                publicationid,
                f"{ALIAS}: {OLD_DATATYPE} to {NEW_DATATYPE} (migration 0020)",
            ],
        )
    return changed


def remove_null_semantic_keys(cursor):
    """Drop the null keys of required semantic nodes; return the tiles changed."""
    cursor.execute("""
        UPDATE tiles t
        SET tiledata = t.tiledata - a.keys
        FROM (
            SELECT t2.tileid, array_agg(n.nodeid::text) AS keys
            FROM tiles t2
            JOIN nodes n ON n.nodegroupid = t2.nodegroupid
            JOIN graphs g ON g.graphid = n.graphid
            WHERE n.datatype = 'semantic'
              AND n.isrequired
              AND g.isresource
              AND g.source_identifier IS NULL
              AND t2.tiledata -> n.nodeid::text = 'null'::jsonb
            GROUP BY t2.tileid
        ) a
        WHERE t.tileid = a.tileid
        """)
    return cursor.rowcount


def drop_caches(graphid):
    """Forget what was memoised from the old datatype, once the transaction commits."""
    keys = [SUMMARY_SLUGS_KEY, f"summary-graph:{graphid}"]
    for code, _name in settings.LANGUAGES:
        pointer = f"model-graph:{code}:current"
        previous = cache.get(pointer)
        keys.extend([pointer, previous] if previous else [pointer])
    cache.delete_many(keys)


def apply(connection):
    """Run the whole change on *connection*; return the counts changed."""
    counts = {"nodes": 0, "published": 0, "tiles": 0}
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT graphid::text, publicationid::text FROM graphs "
            "WHERE slug = %s AND source_identifier IS NULL",
            [GRAPH_SLUG],
        )
        graph = cursor.fetchone()
        if graph:
            graphid, publicationid = graph
            node_ids = _target_nodes(cursor, graphid)
            old_widget, new_widget = _widget_ids(cursor)
            if node_ids:
                counts["nodes"] = _convert_nodes(
                    cursor, node_ids, old_widget, new_widget
                )
                if publicationid:
                    counts["published"] = _convert_publication(
                        cursor, publicationid, set(node_ids), old_widget, new_widget
                    )
            if counts["nodes"] or counts["published"]:
                transaction.on_commit(lambda: drop_caches(graphid))
        counts["tiles"] = remove_null_semantic_keys(cursor)
    return counts


def forwards(apps, schema_editor):
    apply(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [("manuspectrum", "0019_fors_reflectance_preset")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
