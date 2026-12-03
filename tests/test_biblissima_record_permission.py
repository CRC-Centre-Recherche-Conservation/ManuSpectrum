"""The Biblissima write routes apply Arches' per-record edit rule to an existing record named by the request.

Run:
    python manage.py test tests.test_biblissima_record_permission \\
        --settings="tests.test_settings" --noinput
"""

import json
import uuid
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from arches.app.models.models import (
    EditLog,
    GraphModel,
    Node,
    NodeGroup,
    ResourceInstance,
    ResourceInstanceLifecycleState,
    TileModel,
)
from arches.app.utils.permission_backend import assign_perm

from manuspectrum.views import biblissima_proxy as proxy
from tests.explorer_fixtures import ACTIVE, LIFECYCLE

NO_ACCESS = "no_access_to_resourceinstance"


class ReachedTileBuilding(Exception):
    """Marks a create that got past the project checks."""


PROJECT_NOT_FOUND = "The project chosen for this import could not be found."


class RecordPermissionCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.graphs = {
            slug: GraphModel.objects.create(
                graphid=graph_id,
                name=slug,
                slug=slug,
                isresource=True,
                is_active=True,
                resource_instance_lifecycle_id=LIFECYCLE,
            )
            for slug, graph_id in (
                ("project", proxy.PROJECT_GRAPH_ID),
                ("document", proxy.DOCUMENT_GRAPH_ID),
                ("place", proxy.PLACE_GRAPH_ID),
            )
        }
        studied = NodeGroup.objects.create(
            nodegroupid=proxy.PROJECT_STUDIED_OBJECTS_NG, cardinality="n"
        )
        Node.objects.create(
            nodeid=proxy.PROJECT_STUDIED_OBJECTS_NODE,
            graph=cls.graphs["project"],
            nodegroup=studied,
            name="studied",
            alias="studied",
            datatype="resource-instance-list",
            istopnode=False,
        )
        place_ng = NodeGroup.objects.create(
            nodegroupid=proxy.PLACE_NAME_NG, cardinality="n"
        )
        for node_id, datatype in (
            (proxy.PLACE_NAME_LABEL, "string"),
            (proxy.PLACE_NAME_LANGUAGE, "concept-list"),
            (proxy.PLACE_NAME_TYPE, "concept-list"),
        ):
            Node.objects.create(
                nodeid=node_id,
                graph=cls.graphs["place"],
                nodegroup=place_ng,
                name=node_id,
                alias=f"n{node_id[:8]}",
                datatype=datatype,
                istopnode=False,
            )
        Node.objects.create(
            nodeid=uuid.uuid4(),
            graph=cls.graphs["document"],
            nodegroup=NodeGroup.objects.create(nodegroupid=uuid.uuid4()),
            name="label",
            alias="label",
            datatype="string",
            istopnode=False,
        )
        editor_group = Group.objects.get(name="Resource Editor")
        cls.editor = User.objects.create_user("record_editor", password="pw")
        cls.editor.groups.add(editor_group)
        cls.superuser = User.objects.create_superuser("record_root", password="pw")
        cls.superuser.groups.add(editor_group)
        cls.frozen_state = ResourceInstanceLifecycleState.objects.create(
            name="Frozen",
            action_label="Freeze",
            resource_instance_lifecycle_id=LIFECYCLE,
            can_edit_resource_instances=False,
        )
        cls.project = cls.new("project")
        cls.record = cls.new("document")
        cls.place = cls.new("place")

    @classmethod
    def new(cls, slug, state=ACTIVE):
        return ResourceInstance.objects.create(
            graph=cls.graphs[slug], resource_instance_lifecycle_state_id=state
        )

    def post(self, route, user, body):
        self.client.force_login(user)
        return self.client.post(
            reverse(route), data=json.dumps(body), content_type="application/json"
        )

    def tiles(self, resource):
        return TileModel.objects.filter(resourceinstance=resource).count()

    def link(self, user, project=None, record=None):
        """Post a link and return (response, the mocked ``_link_to_project``)."""
        with (
            mock.patch.object(
                proxy.BiblissimaCreateResourceView, "_link_to_project"
            ) as write,
            mock.patch.object(proxy.BiblissimaCreateResourceView, "_defer_indexing"),
        ):
            response = self.post(
                "biblissima-link-to-project",
                user,
                {
                    "projectId": str((project or self.project).pk),
                    "resourceId": str((record or self.record).pk),
                },
            )
        return response, write


class LinkToProjectTests(RecordPermissionCase):
    def assert_refused(self, outcome, project=None):
        response, write = outcome
        self.assertEqual(response.status_code, 403)
        write.assert_not_called()
        self.assertEqual(self.tiles(project or self.project), 0)
        self.assertEqual(EditLog.objects.count(), 0)

    def assert_linked(self, outcome, project=None, record=None):
        response, write = outcome
        self.assertEqual(response.status_code, 200)
        write.assert_called_once_with(
            str((record or self.record).pk),
            str((project or self.project).pk),
            transaction_id=None,
            user=mock.ANY,
        )

    def test_editor_with_no_explicit_grant_links_the_record(self):
        self.assert_linked(self.link(self.editor))

    def test_editor_with_no_access_on_the_project_is_refused(self):
        assign_perm(NO_ACCESS, self.editor, self.project)

        self.assert_refused(self.link(self.editor))

    def test_editor_whose_group_has_no_access_on_the_project_is_refused(self):
        assign_perm(NO_ACCESS, Group.objects.get(name="Resource Editor"), self.project)

        self.assert_refused(self.link(self.editor))

    def test_editor_with_only_view_on_the_project_is_refused(self):
        assign_perm("view_resourceinstance", self.editor, self.project)

        self.assert_refused(self.link(self.editor))

    def test_editor_with_change_on_the_project_links_the_record(self):
        assign_perm("change_resourceinstance", self.editor, self.project)

        self.assert_linked(self.link(self.editor))

    def test_superuser_passes_a_no_access_grant_of_their_group(self):
        assign_perm(NO_ACCESS, Group.objects.get(name="Resource Editor"), self.project)

        self.assert_linked(self.link(self.superuser))

    def test_editor_who_cannot_read_the_linked_record_is_refused(self):
        assign_perm(NO_ACCESS, self.editor, self.record)

        self.assert_refused(self.link(self.editor))

    def test_project_in_a_state_that_forbids_editing_is_refused(self):
        frozen = self.new("project", state=self.frozen_state.pk)

        self.assert_refused(self.link(self.editor, project=frozen), project=frozen)

    def test_unknown_project_is_refused_like_an_uneditable_one(self):
        self.assert_refused(self.link(self.editor, project=mock.Mock(pk=uuid.uuid4())))

    def post_raw(self, body):
        with mock.patch.object(
            proxy.BiblissimaCreateResourceView, "_link_to_project"
        ) as write:
            response = self.post("biblissima-link-to-project", self.editor, body)
        return response, write

    def test_a_malformed_or_non_string_id_is_invalid_and_nothing_is_written(self):
        for body in (
            {"projectId": 12345, "resourceId": str(self.record.pk)},
            {
                "projectId": 11111111111111111111111111111111,
                "resourceId": str(self.record.pk),
            },
            {"projectId": "not-a-uuid", "resourceId": str(self.record.pk)},
            {"projectId": str(self.project.pk), "resourceId": 12345},
            {"projectId": [str(self.project.pk)], "resourceId": str(self.record.pk)},
        ):
            with self.subTest(body=body):
                response, write = self.post_raw(body)

                self.assertEqual(response.status_code, 400)
                write.assert_not_called()
        self.assertEqual(TileModel.objects.count(), 0)

    def test_the_write_receives_the_canonical_ids(self):
        response, write = self.post_raw(
            {
                "projectId": str(self.project.pk).upper(),
                "resourceId": "{" + str(self.record.pk) + "}",
            }
        )

        self.assertEqual(response.status_code, 200)
        write.assert_called_once_with(
            str(self.record.pk),
            str(self.project.pk),
            transaction_id=None,
            user=mock.ANY,
        )


class AddAltNameTests(RecordPermissionCase):
    def add(self, user, resource_id=None, **extra):
        """Post an alternative name and return (response, the mocked tile save)."""
        with (
            mock.patch.object(proxy.Tile, "save") as save,
            mock.patch.object(
                proxy.BiblissimaCreateResourceView, "_concept_list", return_value=[]
            ),
            mock.patch.object(
                proxy.BiblissimaCreateResourceView, "_attribute_tile_save"
            ),
            mock.patch.object(proxy.BiblissimaCreateResourceView, "_defer_indexing"),
        ):
            response = self.post(
                "biblissima-add-alt-name",
                user,
                {
                    "resourceId": (
                        resource_id if resource_id is not None else str(self.place.pk)
                    ),
                    "graphId": proxy.PLACE_GRAPH_ID,
                    "label": "Lutetia",
                    **extra,
                },
            )
        return response, save

    def test_editor_refused_on_the_record_writes_nothing(self):
        assign_perm("view_resourceinstance", self.editor, self.place)

        with mock.patch.object(
            proxy.BiblissimaCreateResourceView, "_enrich_existing_place"
        ) as enrich:
            response, save = self.add(self.editor, biblissimaQid="Q1")

        self.assertEqual(response.status_code, 403)
        save.assert_not_called()
        enrich.assert_not_called()
        self.assertEqual(self.tiles(self.place), 0)
        self.assertEqual(EditLog.objects.count(), 0)

    def test_record_in_a_state_that_forbids_editing_is_refused(self):
        frozen = self.new("place", state=self.frozen_state.pk)

        response, save = self.add(self.editor, str(frozen.pk))

        self.assertEqual(response.status_code, 403)
        save.assert_not_called()

    def test_unknown_record_is_refused(self):
        response, save = self.add(self.editor, str(uuid.uuid4()))

        self.assertEqual(response.status_code, 403)
        save.assert_not_called()

    def test_a_non_string_resource_id_is_a_bad_request(self):
        response, save = self.add(self.editor, 12345)

        self.assertEqual(response.status_code, 400)
        save.assert_not_called()

    def test_allowed_editor_adds_the_name(self):
        response, save = self.add(self.editor)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "added")
        save.assert_called_once()


class CreateWithProjectTests(RecordPermissionCase):
    def create(self, user, project):
        return self.post(
            "biblissima-create-resource",
            user,
            {
                "resourceType": "Document",
                "biblissimaData": {},
                "dependencies": {"project": str(project.pk)},
            },
        )

    def test_create_with_a_refused_project_answers_project_not_found(self):
        assign_perm(NO_ACCESS, self.editor, self.project)

        response = self.create(self.editor, self.project)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], PROJECT_NOT_FOUND)
        self.assertEqual(
            ResourceInstance.objects.filter(graph=self.graphs["document"]).count(), 1
        )
        self.assertEqual(TileModel.objects.count(), 0)

    def test_create_with_an_editable_project_passes_the_check(self):
        with mock.patch.object(
            proxy.BiblissimaCreateResourceView,
            "_create_document_tiles",
            side_effect=ReachedTileBuilding,
        ) as build:
            response = self.create(self.editor, self.project)

        build.assert_called_once()
        self.assertEqual(response.status_code, 500)

    def test_a_padded_project_id_is_checked_in_its_stripped_form(self):
        with (
            mock.patch.object(
                proxy.BiblissimaCreateResourceView,
                "_create_document_tiles",
                side_effect=ReachedTileBuilding,
            ),
            mock.patch.object(proxy, "_can_edit", return_value=True) as check,
        ):
            self.post(
                "biblissima-create-resource",
                self.editor,
                {
                    "resourceType": "Document",
                    "biblissimaData": {},
                    "dependencies": {"project": f"  {self.project.pk} "},
                },
            )

        check.assert_called_once_with(mock.ANY, str(self.project.pk))


class CreateAllWithProjectTests(RecordPermissionCase):
    def create_all(self, user, *projects):
        items = [
            {
                "clientId": f"c{index}",
                "biblissimaData": {},
                "dependencies": {"project": str(project.pk)},
            }
            for index, project in enumerate(projects)
        ]
        with (
            mock.patch(
                "arches.app.models.resource.Resource.get_serialized_graph",
                return_value={},
            ),
            mock.patch.object(
                proxy.BiblissimaCreateResourceView, "_nodes_by_id", return_value={}
            ),
        ):
            return self.post(
                "biblissima-create-all",
                user,
                {"resourceType": "Document", "items": items},
            )

    def test_an_item_naming_a_refused_project_fails_with_the_project_error(self):
        assign_perm(NO_ACCESS, self.editor, self.project)

        response = self.create_all(self.editor, self.project)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["results"],
            [{"clientId": "c0", "status": "failed", "error": PROJECT_NOT_FOUND}],
        )
        self.assertEqual(
            ResourceInstance.objects.filter(graph=self.graphs["document"]).count(), 1
        )
        self.assertEqual(TileModel.objects.count(), 0)

    def test_each_distinct_project_is_checked_once_per_request(self):
        other = self.new("project")
        assign_perm(NO_ACCESS, self.editor, self.project)
        assign_perm(NO_ACCESS, self.editor, other)

        with mock.patch.object(proxy, "_can_edit", wraps=proxy._can_edit) as check:
            response = self.create_all(
                self.editor, self.project, self.project, other, self.project
            )

        statuses = [r["status"] for r in response.json()["results"]]
        self.assertEqual(statuses, ["failed"] * 4)
        self.assertEqual(check.call_count, 2)


class CanEditTests(RecordPermissionCase):
    def test_an_id_that_names_no_record_cannot_be_edited(self):
        for resource_id in (str(uuid.uuid4()), "not-a-uuid", ""):
            with self.subTest(resource_id=resource_id):
                self.assertFalse(proxy._can_edit(self.editor, resource_id))

    def test_a_record_the_rule_allows_can_be_edited(self):
        self.assertTrue(proxy._can_edit(self.editor, str(self.project.pk)))


class CheckDuplicatesGraphTests(RecordPermissionCase):
    def check(self, graph_id):
        with mock.patch(
            "arches.app.search.search_engine_factory.SearchEngineInstance"
        ) as engine:
            response = self.post(
                "biblissima-check-duplicates",
                self.editor,
                {"graphId": graph_id, "items": [{"label": "Latin 1", "arkId": ""}]},
            )
        return response, engine

    def test_a_graph_the_import_does_not_create_is_refused_before_any_search(self):
        for graph_id in (
            "87a4319d-3ca5-43f6-88cc-a7379fba67f6",
            str(uuid.uuid4()),
            "",
        ):
            with self.subTest(graph_id=graph_id):
                response, engine = self.check(graph_id)

                self.assertEqual(response.status_code, 400)
                engine.search.assert_not_called()

    def test_a_non_string_graph_id_is_refused(self):
        for graph_id in (123, ["x"], {"a": 1}, None):
            with self.subTest(graph_id=graph_id):
                response, engine = self.check(graph_id)

                self.assertEqual(response.status_code, 400)
                engine.search.assert_not_called()

    def test_each_graph_the_import_creates_is_accepted(self):
        for graph_id in proxy.BiblissimaCreateResourceView.GRAPH_IDS.values():
            with self.subTest(graph_id=graph_id):
                response, _engine = self.check(graph_id)

                self.assertNotEqual(response.status_code, 400)
