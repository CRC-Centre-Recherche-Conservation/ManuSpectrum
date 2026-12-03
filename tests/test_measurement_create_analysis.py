import uuid
from unittest import mock

from django.contrib.auth.models import Group
from django.core.cache import caches
from django.urls import reverse

from arches.app.models.models import GraphModel, NodeGroup
from arches.app.utils.permission_backend import assign_perm, remove_perm

from manuspectrum.measurement_files import catalogue
from manuspectrum.views import measurement_files as views
from tests import test_measurement_prepare as base


class CreateAnalysisTests(base.PrepareCase):
    """`create` of the analyses answer: what the Review step offers when the Analysis it needs is missing."""

    def setUp(self):
        super().setUp()
        self.editor.groups.add(Group.objects.get(name="Resource Reviewer"))
        self.client.force_login(self.editor)

    def answer(self):
        return self.client.get(
            reverse("api-measurement-analyses", args=[self.run.id])
        ).json()

    def name_graph(self, **names):
        graph = GraphModel.objects.get(pk=self.graphs["analysis"].pk)
        graph.name = names
        graph.save()

    def restrict_analysis_writes(self):
        groups = NodeGroup.objects.filter(
            node__graph=self.graphs["analysis"]
        ).distinct()
        for group in groups:
            assign_perm("read_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        return groups

    def test_an_editor_who_reviews_may_create_in_review(self):
        self.prepare_all()
        create = self.answer()["create"]
        self.assertEqual(create["graph_id"], str(self.graphs["analysis"].pk))

    def test_an_editor_who_does_not_review_gets_null(self):
        self.prepare_all()
        self.editor.groups.remove(Group.objects.get(name="Resource Reviewer"))
        self.assertIsNone(self.answer()["create"])

    def test_a_reviewer_who_does_not_edit_is_refused(self):
        self.prepare_all()
        self.editor.groups.remove(Group.objects.get(name="Resource Editor"))
        response = self.client.get(
            reverse("api-measurement-analyses", args=[self.run.id])
        )
        self.assertEqual(response.status_code, 403)

    def test_the_name_follows_the_language_of_the_run(self):
        self.name_graph(en="Analysis", fr="Analyse")
        self.prepare_all()
        self.assertEqual(self.answer()["create"]["name"], "Analysis")
        self.run.language = "fr"
        self.run.save()
        self.assertEqual(self.answer()["create"]["name"], "Analyse")

    def test_a_reader_without_the_right_gets_null(self):
        self.prepare_all()
        groups = self.restrict_analysis_writes()
        try:
            self.assertIsNone(self.answer()["create"])
        finally:
            for group in groups:
                remove_perm("read_nodegroup", self.editor, group)
            caches["user_permission"].clear()

    def test_the_answer_says_whether_the_run_has_a_project(self):
        self.prepare_all()
        self.assertIs(self.answer()["project"], False)
        self.run.project_id = self.p1.pk
        self.run.save()
        self.assertIs(self.answer()["project"], True)

    def test_without_the_analysis_model_is_null(self):
        self.prepare_all()
        with mock.patch.object(views, "graph_id_of", return_value=None):
            self.assertIsNone(self.answer()["create"])
        gone = uuid.uuid4()
        with (
            mock.patch.object(views, "graph_id_of", return_value=gone),
            mock.patch.object(
                views, "get_createable_resource_types", return_value=[str(gone)]
            ),
        ):
            self.assertIsNone(self.answer()["create"])

    def test_outside_review_is_null(self):
        self.prepare_all()
        self.run.state = "writing"
        self.run.save()
        self.assertIsNone(self.answer()["create"])


class RefreshAfterCreationTests(base.PrepareCase):
    """`?refresh=<id>`: the catalogue snapshot is read again when an Analysis made during the review is missing from it."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.editor)
        self.prepare_all()

    def ids(self, **query):
        body = self.client.get(
            reverse("api-measurement-analyses", args=[self.run.id]), query
        ).json()
        return {row["id"] for row in body["analyses"]}

    def made(self, linked):
        analysis = self.new_resource("analysis", "Made in review")
        if linked:
            self.tile(analysis, "component_observed", self.refs(self.comp1))
        return str(analysis.pk)

    def test_a_linked_analysis_appears_with_refresh_only(self):
        new = self.made(linked=True)
        self.assertNotIn(new, self.ids())
        self.assertIn(new, self.ids(refresh=new))
        self.assertIn(new, self.ids())

    def test_an_unlinked_analysis_stays_out(self):
        new = self.made(linked=False)
        self.assertNotIn(new, self.ids(refresh=new))

    def test_a_malformed_id_changes_nothing(self):
        new = self.made(linked=True)
        self.assertNotIn(new, self.ids(refresh="not-a-uuid"))

    def test_an_id_already_listed_does_not_read_the_catalogue_again(self):
        known = self.target("xrf7")
        with mock.patch.object(
            catalogue, "document_analyses", side_effect=AssertionError
        ):
            self.assertIn(known, self.ids(refresh=known))
