"""Analysis « Component observed by Analysis » as a list, and null keys of required semantic nodes.

Usage:
    python manage.py test tests.test_analysis_component_observed_list --settings="tests.test_settings"
"""

import copy
import importlib
import io
import uuid
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import Client, SimpleTestCase, TestCase, override_settings

from arches.app.models import models
from arches.app.models.graph import Graph
from arches.app.models.tile import Tile, TileValidationError

from manuspectrum.checks import check_null_semantic_keys
from manuspectrum.constants.summary_configs import SEED_CONFIGS
from manuspectrum.iiif import ids
from manuspectrum.views.summary_service import run_rollup
from manuspectrum.views.summary_service import SLUG_CACHE_KEY, graph_index_key
from tests.explorer_fixtures import CANVAS, MANIFEST, POINT, SOURCE_MANIFEST, IIIFCase
from tests.test_summary_service import (
    analysis_index,
    component_index,
    document_index,
    page,
)

migration = importlib.import_module(
    "manuspectrum.migrations.0020_analysis_component_observed_list"
)

LANGUAGES = [("en", "English"), ("fr", "French")]


def widget(name):
    return models.Widget.objects.get(name=name)


class AnalysisModel:
    """A published resource model slugged `analysis`: one observed node, one required semantic group."""

    @classmethod
    def build(cls, datatype="resource-instance", widget_name=migration.OLD_WIDGET):
        graph = Graph.objects.create_graph(name="Analysis", is_resource=True)
        graph.delete_draft_graph()
        graph = Graph.objects.get(pk=graph.pk)
        graph.slug = "analysis"
        graph.save()

        group = graph.append_node()["node"]
        group.name = group.alias = "name"
        group.isrequired = True
        label = graph.append_node(nodeid=group.nodeid)["node"]
        label.datatype = "string"
        label.name = label.alias = "label"

        observed_group = graph.append_node()["node"]
        observed_group.name = observed_group.alias = "object_observed_group"
        observed = graph.append_node(nodeid=observed_group.nodeid)["node"]
        observed.datatype = datatype
        observed.name = observed.alias = migration.ALIAS
        observed.config = {"graphs": []}
        graph.save()

        card = models.CardModel.objects.get(nodegroup_id=observed.nodegroup_id)
        models.CardXNodeXWidget.objects.create(
            card=card,
            node_id=observed.nodeid,
            widget=widget(widget_name),
            label={"en": "Component observed", "fr": "Composant observé"},
            config={},
            sortorder=0,
        )
        Graph.objects.get(pk=graph.pk).publish()
        cls.ids = {
            "graph": graph.pk,
            "group": group.nodeid,
            "label": label.nodeid,
            "observed": observed.nodeid,
        }
        return cls.ids


def published(graph_id):
    return list(
        models.PublishedGraph.objects.filter(
            publication_id=models.GraphModel.objects.get(pk=graph_id).publication_id
        )
    )


def snapshot(graph_id):
    return (
        list(models.Node.objects.order_by("nodeid").values_list("nodeid", "datatype")),
        list(
            models.CardXNodeXWidget.objects.order_by("pk").values_list(
                "pk", "widget_id"
            )
        ),
        [(p.pk, copy.deepcopy(p.serialized_graph)) for p in published(graph_id)],
        models.PublishedGraphEdit.objects.count(),
    )


@override_settings(LANGUAGES=LANGUAGES)
class MigrationTests(TestCase):
    def setUp(self):
        self.ids = AnalysisModel.build()

    def run_migration(self):
        with self.captureOnCommitCallbacks(execute=True):
            return migration.apply(connection)

    def serialized(self, language):
        row = next(p for p in published(self.ids["graph"]) if p.language_id == language)
        node = next(
            n
            for n in row.serialized_graph["nodes"]
            if n["nodeid"] == str(self.ids["observed"])
        )
        link = next(
            x
            for x in row.serialized_graph["cards_x_nodes_x_widgets"]
            if x["node_id"] == str(self.ids["observed"])
        )
        return node["datatype"], link["widget_id"]

    def test_the_node_the_widget_and_every_published_language_are_changed(self):
        counts = self.run_migration()

        self.assertEqual(counts["nodes"], 2)
        self.assertEqual(counts["published"], 2)
        self.assertEqual(
            models.Node.objects.get(pk=self.ids["observed"]).datatype,
            "resource-instance-list",
        )
        self.assertEqual(
            models.CardXNodeXWidget.objects.get(
                node_id=self.ids["observed"]
            ).widget.name,
            migration.NEW_WIDGET,
        )
        for language in ("en", "fr"):
            self.assertEqual(
                self.serialized(language),
                ("resource-instance-list", str(widget(migration.NEW_WIDGET).pk)),
            )
        edit = models.PublishedGraphEdit.objects.get()
        self.assertIn("component_observed", edit.notes)

    def test_nothing_else_in_the_serialization_changes(self):
        before = {p.pk: p.serialized_graph for p in published(self.ids["graph"])}
        self.run_migration()
        for row in published(self.ids["graph"]):
            after = copy.deepcopy(row.serialized_graph)
            expected = copy.deepcopy(before[row.pk])
            for node in expected["nodes"]:
                if node["nodeid"] == str(self.ids["observed"]):
                    node["datatype"] = "resource-instance-list"
            for link in expected["cards_x_nodes_x_widgets"]:
                if link["node_id"] == str(self.ids["observed"]):
                    link["widget_id"] = str(widget(migration.NEW_WIDGET).pk)
            self.assertEqual(after, expected)

    def test_a_second_run_changes_nothing_and_adds_no_edit(self):
        self.run_migration()
        before = snapshot(self.ids["graph"])

        counts = self.run_migration()

        self.assertEqual(counts, {"nodes": 0, "published": 0, "tiles": 0})
        self.assertEqual(snapshot(self.ids["graph"]), before)

    def test_a_database_already_changed_by_hand_is_left_alone(self):
        self.run_migration()
        models.PublishedGraphEdit.objects.all().delete()
        before = snapshot(self.ids["graph"])
        self.run_migration()
        self.assertEqual(snapshot(self.ids["graph"]), before)

    def test_a_draft_copy_of_the_node_is_changed_too(self):
        graph = models.GraphModel.objects.get(pk=self.ids["graph"])
        draft = models.GraphModel.objects.create(
            name="Analysis draft",
            isresource=True,
            source_identifier=graph,
            resource_instance_lifecycle_id=None,
        )
        node = models.Node.objects.create(
            graph=draft,
            name="observed",
            alias=migration.ALIAS,
            datatype="resource-instance",
            istopnode=True,
        )
        self.run_migration()
        node.refresh_from_db()
        self.assertEqual(node.datatype, "resource-instance-list")

    def test_a_database_without_the_analysis_graph_is_a_no_op(self):
        models.GraphModel.objects.filter(pk=self.ids["graph"]).update(slug="other")
        self.assertEqual(self.run_migration(), {"nodes": 0, "published": 0, "tiles": 0})
        self.assertEqual(
            models.Node.objects.get(pk=self.ids["observed"]).datatype,
            "resource-instance",
        )

    def test_the_summary_and_model_graph_memos_are_dropped_after_commit(self):
        graph_id = self.ids["graph"]
        cache.set(SLUG_CACHE_KEY, {"x": 1})
        cache.set(graph_index_key(graph_id), "index")
        cache.set("model-graph:en:current", "model-graph:en:abc")
        cache.set("model-graph:en:abc", {"payload": 1})

        migration.apply(connection)  # no commit callback run yet
        self.assertEqual(cache.get(SLUG_CACHE_KEY), {"x": 1})
        with self.captureOnCommitCallbacks(execute=True):
            models.Node.objects.filter(pk=self.ids["observed"]).update(
                datatype="resource-instance"
            )
            migration.apply(connection)

        for key in (
            SLUG_CACHE_KEY,
            graph_index_key(graph_id),
            "model-graph:en:current",
            "model-graph:en:abc",
        ):
            self.assertIsNone(cache.get(key), key)

    def test_the_frozen_cache_keys_match_the_live_ones(self):
        self.assertEqual(migration.SUMMARY_SLUGS_KEY, SLUG_CACHE_KEY)
        self.assertEqual(
            f"summary-graph:{self.ids['graph']}", graph_index_key(self.ids["graph"])
        )


@override_settings(LANGUAGES=LANGUAGES)
class NullSemanticKeyTests(TestCase):
    def setUp(self):
        self.ids = AnalysisModel.build(datatype="resource-instance-list")
        self.resource = models.ResourceInstance.objects.create(
            graph_id=self.ids["graph"],
            graph_publication_id=models.GraphModel.objects.get(
                pk=self.ids["graph"]
            ).publication_id,
        )
        self.group = str(self.ids["group"])
        self.label = str(self.ids["label"])

    def stored_tile(self):
        return models.TileModel.objects.create(
            resourceinstance=self.resource,
            nodegroup_id=self.ids["group"],
            data={self.group: None, self.label: "x"},
        )

    def test_tile_save_refuses_a_null_required_semantic_key_until_it_is_removed(self):
        row = self.stored_tile()
        tile = Tile.objects.get(pk=row.pk)
        with self.assertRaises(TileValidationError):
            tile.save(index=False)

        migration.remove_null_semantic_keys(connection.cursor())

        tile = Tile.objects.get(pk=row.pk)
        self.assertNotIn(self.group, tile.data)
        tile.save(index=False)

    def test_only_null_keys_of_required_semantic_nodes_are_removed(self):
        row = self.stored_tile()
        other = models.TileModel.objects.create(
            resourceinstance=models.ResourceInstance.objects.create(
                graph_id=self.ids["graph"]
            ),
            nodegroup_id=self.ids["group"],
            data={self.group: {"kept": True}, self.label: None},
        )
        migration.remove_null_semantic_keys(connection.cursor())
        row.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(row.data, {self.label: "x"})
        self.assertEqual(other.data, {self.group: {"kept": True}, self.label: None})

    def test_the_migration_removes_them(self):
        row = self.stored_tile()
        counts = migration.apply(connection)
        row.refresh_from_db()
        self.assertEqual(counts["tiles"], 1)
        self.assertEqual(row.data, {self.label: "x"})


@override_settings(LANGUAGES=LANGUAGES)
class NullSemanticCheckTests(TestCase):
    def run_check(self):
        return check_null_semantic_keys(None, ["default"])

    def setUp(self):
        self.ids = AnalysisModel.build(datatype="resource-instance-list")
        self.resource = models.ResourceInstance.objects.create(
            graph_id=self.ids["graph"]
        )

    def test_silent_on_a_clean_database(self):
        models.TileModel.objects.create(
            resourceinstance=self.resource,
            nodegroup_id=self.ids["group"],
            data={str(self.ids["label"]): "x"},
        )
        self.assertEqual(self.run_check(), [])

    def test_one_warning_with_counts_per_model_and_node(self):
        for _ in range(2):
            models.TileModel.objects.create(
                resourceinstance=models.ResourceInstance.objects.create(
                    graph_id=self.ids["graph"]
                ),
                nodegroup_id=self.ids["group"],
                data={str(self.ids["group"]): None, str(self.ids["label"]): "x"},
            )
        messages = self.run_check()
        self.assertEqual([m.id for m in messages], ["manuspectrum.W007"])
        self.assertIn("analysis.name: 2", messages[0].msg)

    def test_the_check_runs_with_migrate_style_checks(self):
        models.TileModel.objects.create(
            resourceinstance=self.resource,
            nodegroup_id=self.ids["group"],
            data={str(self.ids["group"]): None},
        )
        err = io.StringIO()
        call_command(
            "check", database=["default"], tags=["database"], stderr=err, stdout=err
        )
        self.assertIn("manuspectrum.W007", err.getvalue())


class ObservedIndex:
    """A search index of Analyses, each listing the Components it observes in ``ids``."""

    def __init__(self, observed):
        self.observed = observed

    def search(self, index=None, **kwargs):
        filters = kwargs["query"]["bool"]["filter"]
        wanted = next(
            f["nested"]["query"]["bool"]["filter"][0]["terms"]["ids.id"]
            for f in filters
            if "nested" in f
        )
        hits = [a for a, targets in self.observed.items() if set(targets) & set(wanted)]
        return page(len(hits), hits)


class SeveralComponentsSummaryTests(SimpleTestCase):
    def test_an_analysis_observing_two_components_is_counted_once_in_each(self):
        rollup = next(
            r for r in SEED_CONFIGS["component"]["rollups"] if r["key"] == "analyses"
        )
        indexes = {
            "document": document_index(),
            "component": component_index(),
            "analysis": analysis_index(),
        }
        es = ObservedIndex({"both": ["c-1", "c-2"], "only-first": ["c-1"]})
        with mock.patch(
            "manuspectrum.views.summary_service.list_labels", return_value={}
        ):
            counts = {
                component: run_rollup(
                    es,
                    "test_resources",
                    {"resourceinstanceid": component, "tiles": []},
                    rollup,
                    indexes,
                    2,
                    "en",
                )["count"]
                for component in ("c-1", "c-2")
            }
        self.assertEqual(counts, {"c-1": 2, "c-2": 1})


class SeveralComponentsIIIFTests(IIIFCase):
    def setUp(self):
        super().setUp()
        self.visitor = Client()

    def second_component(self, document):
        component = self.new_resource("component", "f. 2r — rubric")
        self.tile(component, "item_visual_is_part_of_document", self.refs(document))
        return component

    def test_the_annotation_of_an_analysis_observing_two_components_names_both(self):
        document = self.documents["open"]
        second = self.second_component(document)
        analysis = self.new_resource("analysis", "X10 — two components")
        self.tile(
            analysis,
            "component_observed",
            self.refs(self.components["open"], second),
        )
        feature = str(uuid.uuid4())
        self.zone(analysis, [(feature, CANVAS, POINT)])

        body = self.visitor.get(f"/iiif/v3/annotation/{analysis.pk}").content.decode()

        for component in (self.components["open"], second):
            self.assertIn(ids.report(component.pk), body)

    def test_an_analysis_also_observing_another_document_stays_on_its_own_canvas(self):
        other_manifest = "https://example.org/iiif/ms60/manifest"
        other_canvas = "https://example.org/iiif/ms60/canvas/f1r"
        other = self.new_resource("document", "Ms 60")
        self.tile(other, "facsimiles", other_manifest)
        other_component = self.new_resource("component", "f. 1r — Ms 60")
        self.tile(other_component, "item_visual_is_part_of_document", self.refs(other))
        analysis = self.new_resource("analysis", "X11 — two documents")
        self.tile(
            analysis,
            "component_observed",
            self.refs(self.components["open"], other_component),
        )
        feature = str(uuid.uuid4())
        self.zone(analysis, [(feature, CANVAS, POINT)])
        manifests = {
            MANIFEST: SOURCE_MANIFEST,
            other_manifest: {
                **SOURCE_MANIFEST,
                "id": other_manifest,
                "items": [{**SOURCE_MANIFEST["items"][0], "id": other_canvas}],
            },
        }
        self.fetch.side_effect = manifests.get

        def zones_of(document, page_number):
            url = f"/iiif/v3/annotation-collection/{document.pk}/page-{page_number}"
            response = self.visitor.get(url)
            self.assertEqual(response.status_code, 200, url)
            return [item["id"] for item in response.json()["items"]]

        mine = ids.annotation(analysis.pk, feature)
        self.assertIn(mine, zones_of(self.documents["open"], 1))
        self.assertNotIn(mine, zones_of(self.documents["open"], 3))
        self.assertNotIn(mine, zones_of(other, 1))
