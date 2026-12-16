"""``manuspectrum.utils.bulk_tiles`` against the real database."""

import uuid
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase

from arches.app.datatypes.datatypes import DataTypeFactory
from arches.app.models.models import (
    EditLog,
    CardModel,
    Function,
    FunctionXGraph,
    GraphModel,
    Node,
    NodeGroup,
    ResourceInstance,
    ResourceXResource,
    TileModel,
)
from arches.app.models.resource import Resource
from arches.app.models.tile import Tile, TileValidationError

from manuspectrum.utils import bulk_tiles
from tests.test_measurement_writer import publish_graph

FOLIO = {lang: {"value": "Folio one", "direction": "ltr"} for lang in ("en", "fr")}


class BulkTilesCase(TestCase):
    """One graph with a resource-instance node and a string node, two resources."""

    @classmethod
    def setUpTestData(cls):
        cls.graph = GraphModel.objects.create(
            graphid=uuid.uuid4(),
            name="Bulk",
            slug="bulk-tiles",
            isresource=True,
            is_active=True,
        )
        cls.link_group = NodeGroup.objects.create(
            nodegroupid=uuid.uuid4(), cardinality="n"
        )
        cls.name_group = NodeGroup.objects.create(
            nodegroupid=uuid.uuid4(), cardinality="n"
        )
        cls.link_config = {
            "graphs": [
                {
                    "graphid": str(cls.graph.graphid),
                    "relationship": "",
                    "inverseRelationship": "",
                }
            ]
        }
        cls.link_node = Node.objects.create(
            nodeid=uuid.uuid4(),
            name="link",
            alias="link",
            datatype="resource-instance",
            graph=cls.graph,
            nodegroup=cls.link_group,
            istopnode=False,
            config=cls.link_config,
        )
        cls.name_node = Node.objects.create(
            nodeid=uuid.uuid4(),
            name="label",
            alias="label",
            datatype="string",
            graph=cls.graph,
            nodegroup=cls.name_group,
            istopnode=False,
        )
        for group in (cls.link_group, cls.name_group):
            CardModel.objects.create(
                cardid=uuid.uuid4(), graph=cls.graph, nodegroup=group, name="card"
            )
        publish_graph(cls.graph)
        cls.function = Function.objects.get_or_create(
            classname="PrimaryDescriptorsFunction",
            defaults={
                "functionid": uuid.uuid4(),
                "name": "Primary descriptors",
                "functiontype": "primarydescriptors",
                "modulename": "primary_descriptors.py",
                "defaultconfig": {},
            },
        )[0]
        FunctionXGraph.objects.create(
            graph=cls.graph,
            function=cls.function,
            config={
                "descriptor_types": {
                    key: {
                        "nodegroup_id": str(cls.name_group.pk),
                        "string_template": "<label>",
                    }
                    for key in ("name", "description", "map_popup")
                }
            },
        )
        cls.user = User.objects.create_user(
            "bulk_writer",
            email="bulk@manuspectrum.test",
            first_name="Bea",
            last_name="Bulk",
        )

    def new_resource(self):
        resource = Resource.objects.get(
            pk=ResourceInstance.objects.create(graph=self.graph).pk
        )
        resource.serialized_graph = {
            "root": {"ontologyclass": None},
            "nodes": [
                {
                    "nodeid": str(node.pk),
                    "name": node.name,
                    "datatype": node.datatype,
                    "nodegroup_id": str(node.nodegroup_id),
                    "config": node.config,
                }
                for node in (self.link_node, self.name_node)
            ],
        }
        return resource

    def tile(self, resource, group, data):
        return TileModel(
            tileid=uuid.uuid4(),
            resourceinstance_id=resource.pk,
            nodegroup_id=group.pk,
            data=data,
            sortorder=0,
        )

    def link_data(self, target):
        return {
            str(self.link_node.pk): [
                {
                    "resourceId": str(target.pk),
                    "ontologyProperty": "",
                    "inverseOntologyProperty": "",
                    "resourceXresourceId": str(uuid.uuid4()),
                }
            ]
        }


class HookTests(BulkTilesCase):
    def test_post_tile_save_creates_the_relation_row_of_a_bulk_inserted_tile(self):
        source, target = self.new_resource(), self.new_resource()
        tile = self.tile(source, self.link_group, self.link_data(target))
        TileModel.objects.bulk_create([tile])
        nodes = bulk_tiles.nodes_by_id(source.get_serialized_graph())

        bulk_tiles.run_hook([tile], nodes, DataTypeFactory(), "post_tile_save")

        row = ResourceXResource.objects.get(tile_id=tile.tileid)
        self.assertEqual(row.from_resource_id, source.pk)
        self.assertEqual(row.to_resource_id, target.pk)
        self.assertEqual(row.node_id, self.link_node.pk)

    def test_nodes_by_id_keys_by_string_id_and_tolerates_none(self):
        resource = self.new_resource()
        nodes = bulk_tiles.nodes_by_id(resource.get_serialized_graph())
        self.assertEqual(set(nodes), {str(self.link_node.pk), str(self.name_node.pk)})
        self.assertEqual(bulk_tiles.nodes_by_id(None), {})

    def test_stage_raises_on_an_error_level_validation_result(self):
        resource = self.new_resource()
        tile = self.tile(resource, self.name_group, {str(self.name_node.pk): "x"})
        nodes = bulk_tiles.nodes_by_id(resource.get_serialized_graph())
        factory = mock.Mock()
        factory.get_instance.return_value.validate.return_value = [
            {"type": "ERROR", "message": "refused"}
        ]

        with self.assertRaises(TileValidationError):
            bulk_tiles.stage([tile], nodes, factory)

    def test_after_update_all_runs_once_per_datatype_of_a_tile(self):
        resource = self.new_resource()
        data = {str(self.name_node.pk): "a", str(self.link_node.pk): []}
        tile = self.tile(resource, self.name_group, data)
        nodes = bulk_tiles.nodes_by_id(resource.get_serialized_graph())
        factory = mock.Mock()

        bulk_tiles.run_hook([tile], nodes, factory, "after_update_all")

        self.assertEqual(factory.get_instance.call_count, 2)


class EditLogTests(BulkTilesCase):
    def test_write_edit_log_writes_one_tile_create_row_per_tile(self):
        resource = self.new_resource()
        tiles = [
            self.tile(resource, self.name_group, {str(self.name_node.pk): name})
            for name in ("one", "two")
        ]
        TileModel.objects.bulk_create(tiles)
        tx = uuid.uuid4()

        bulk_tiles.write_edit_log(tiles, resource, self.user, tx)

        rows = EditLog.objects.filter(
            resourceinstanceid=str(resource.pk), edittype="tile create"
        )
        self.assertEqual(rows.count(), 2)
        self.assertEqual(
            {r.tileinstanceid for r in rows}, {str(t.tileid) for t in tiles}
        )
        for row in rows:
            self.assertEqual(row.transactionid, tx)
            self.assertEqual(row.userid, str(self.user.id))
            self.assertEqual(row.user_username, "bulk_writer")
            self.assertEqual(row.user_firstname, "Bea")
            self.assertEqual(row.user_lastname, "Bulk")
            self.assertEqual(row.user_email, "bulk@manuspectrum.test")
            self.assertEqual(row.resourceclassid, str(self.graph.pk))
            self.assertEqual(row.note, "resource creation")
            self.assertEqual(row.oldvalue, {})

    def test_a_tile_transaction_wins_over_the_given_one_and_the_note_is_named(self):
        resource = self.new_resource()
        tile = self.tile(resource, self.name_group, {str(self.name_node.pk): "x"})
        own = uuid.uuid4()
        tile._mspectrum_transaction_id = own
        TileModel.objects.bulk_create([tile])

        bulk_tiles.write_edit_log(
            tiles=[tile], resource=resource, user=None, tx_id=uuid.uuid4(), note="added"
        )

        row = EditLog.objects.get(tileinstanceid=str(tile.tileid))
        self.assertEqual(row.transactionid, own)
        self.assertEqual(row.note, "added")
        self.assertFalse(row.userid)

    def test_write_creation_edit_writes_the_create_row(self):
        resource = self.new_resource()
        tx = uuid.uuid4()

        bulk_tiles.write_creation_edit(resource, self.user, tx)

        row = EditLog.objects.get(
            resourceinstanceid=str(resource.pk), edittype="create"
        )
        self.assertEqual(row.transactionid, tx)
        self.assertEqual(row.userid, str(self.user.id))
        self.assertEqual(row.resourceclassid, str(self.graph.pk))


class DescriptorTests(BulkTilesCase):
    def test_save_descriptors_names_the_resource_as_resource_save_descriptors_does(
        self,
    ):
        saved = self.new_resource()
        tile = Tile(
            resourceinstance=saved,
            nodegroup_id=str(self.name_group.pk),
            data={str(self.name_node.pk): FOLIO},
        )
        tile.save(index=False)
        saved = Resource.objects.get(pk=saved.pk)
        saved.descriptor_function = None
        saved.save_descriptors()

        bulk = self.new_resource()
        TileModel.objects.bulk_create(
            [self.tile(bulk, self.name_group, {str(self.name_node.pk): FOLIO})]
        )
        bulk_tiles.save_descriptors([bulk])

        reference = Resource.objects.get(pk=saved.pk).descriptors
        result = Resource.objects.get(pk=bulk.pk).descriptors
        self.assertEqual(result["en"]["name"], "Folio one")
        self.assertEqual(result, reference)
