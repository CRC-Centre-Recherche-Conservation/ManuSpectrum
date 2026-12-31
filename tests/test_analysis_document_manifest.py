"""The Document's manifest route of the campaign (``document-manifest``) and the page labels a folio accepts.

Usage:
    python manage.py test tests.test_analysis_document_manifest --settings=tests.test_settings --noinput
"""

import uuid
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.cache import caches
from django.db import connection
from django.test.utils import CaptureQueriesContext

from arches.app.models.models import (
    CardModel,
    EditLog,
    GraphModel,
    IIIFManifest,
    NodeGroup,
    ResourceInstance,
    TileModel,
    Widget,
)
from arches.app.utils.permission_backend import assign_perm

from manuspectrum.analysis_batches import geometry
from manuspectrum.analysis_batches import rows as batch_rows
from manuspectrum.models import AnalysisRow, MeasurementRun
from manuspectrum.utils import manifest_registry
from manuspectrum.views import analysis_batches as batch_views
from tests.test_analysis_api import ApiCase
from tests.test_analysis_geometry import MANIFEST, manifest_of
from tests.test_measurement_catalogue import RETIRED


def stored_manifest(count=3, transaction=None):
    """A registered local manifest of *count* canvases, started under *transaction*."""
    globalid = uuid.uuid4()
    return IIIFManifest.objects.create(
        label="Document",
        url=f"/manifest/{globalid}",
        globalid=globalid,
        manifest=manifest_of(count),
        transactionid=transaction or uuid.uuid4(),
    )


class DocumentManifestCase(ApiCase):
    def setUp(self):
        super().setUp()
        Widget.objects.get_or_create(
            name="manifest-widget",
            defaults={
                "component": "views/components/widgets/manifest-widget",
                "datatype": "manifest",
            },
        )
        self.run = self.make_batch(state="collecting")
        self.node = self.nodes[("document", "facsimiles")]
        self.tx = batch_views.document_manifest_transaction(self.run)
        CardModel.objects.get_or_create(
            graph=self.node.graph,
            nodegroup=self.node.nodegroup,
            defaults={"name": "facsimiles", "active": True},
        )
        published = SimpleNamespace(
            serialized_graph={
                "nodes": [{"nodeid": str(self.node.nodeid), "datatype": "manifest"}],
                "cards": [],
                "widgets": [],
            }
        )
        patched = mock.patch.object(
            GraphModel, "get_published_graph", return_value=published
        )
        patched.start()
        self.addCleanup(patched.stop)
        indexed = mock.patch.object(batch_views.files_writer, "index_touched")
        self.indexed = indexed.start()
        self.addCleanup(indexed.stop)

    def route(self, run=None):
        return self.name("document-manifest", run or self.run)

    def post(self, body, run=None):
        return self.send("post", self.route(run), body)

    def tiles(self, document=None):
        return TileModel.objects.filter(
            resourceinstance=document or self.document,
            nodegroup_id=self.node.nodegroup_id,
        )

    def attach_existing(self, value, document=None):
        return TileModel.objects.create(
            resourceinstance=document or self.document,
            nodegroup_id=self.node.nodegroup_id,
            data={str(self.node.nodeid): value},
        )

    def attached_value(self, document=None):
        return self.tiles(document).get().data[str(self.node.nodeid)]


class StateTests(DocumentManifestCase):
    def test_a_document_without_manifest_has_none_and_names_the_transaction(self):
        response = self.send("get", self.route())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "state": "none",
                "manifest": None,
                "views": None,
                "transaction_id": str(self.tx),
            },
        )
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertIn("private", response.headers["Cache-Control"])

    def test_the_transaction_is_the_runs_own_and_not_the_runs_write_transaction(self):
        self.assertNotEqual(self.tx, self.run.transaction_id)
        self.assertEqual(self.tx, batch_views.document_manifest_transaction(self.run))
        other = self.make_batch()
        self.assertNotEqual(self.tx, batch_views.document_manifest_transaction(other))

    def test_a_manifest_this_run_started_is_resumed(self):
        row = stored_manifest(3, self.tx)
        body = self.send("get", self.route()).json()
        self.assertEqual(
            (body["state"], body["manifest"], body["views"]),
            ("started", row.url, 3),
        )

    def test_a_manifest_of_another_run_is_not_resumed(self):
        stored_manifest(3, uuid.uuid4())
        self.assertEqual(self.send("get", self.route()).json()["state"], "none")

    def test_an_attached_manifest_is_named_with_its_views(self):
        row = stored_manifest(4, self.tx)
        self.attach_existing(row.url)
        body = self.send("get", self.route()).json()
        self.assertEqual(
            (body["state"], body["manifest"], body["views"]), ("attached", row.url, 4)
        )

    def test_a_facsimile_that_is_not_a_manifest_still_counts_as_attached(self):
        self.attach_existing("https://example.org/scan")
        body = self.send("get", self.route()).json()
        self.assertEqual(
            (body["state"], body["manifest"], body["views"]), ("attached", None, None)
        )

    def test_the_state_is_read_in_any_state_of_the_run(self):
        for state in ("collecting", "review", "writing", "written"):
            run = self.make_batch(state=state)
            self.assertEqual(self.send("get", self.route(run)).status_code, 200, state)

    def test_the_run_of_another_user_or_kind_is_a_bodyless_404(self):
        other = User.objects.create_user("manifest_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        foreign = self.make_batch(user=other)
        files = self.make_run(kind="files")
        for run in (foreign, files):
            for method in ("get", "post"):
                answer = (
                    self.client.get(self.route(run))
                    if method == "get"
                    else self.post({"url": "https://h/m"}, run)
                )
                self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_the_state_costs_the_same_whatever_the_canvases(self):
        counts = []
        self.send("get", self.route())
        for canvases in (3, 300):
            run = self.make_batch()
            stored_manifest(canvases, batch_views.document_manifest_transaction(run))
            with CaptureQueriesContext(connection) as queries:
                answer = self.send("get", self.route(run))
            self.assertEqual(answer.json()["views"], canvases)
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])


class DocumentImageTests(DocumentManifestCase):
    def image(self, document=None):
        return self.client.get(
            self.name("document-image", document_id=(document or self.document).pk)
        )

    def test_a_document_without_a_facsimile_has_none(self):
        self.assertEqual(self.image().json(), {"state": "none", "views": None})

    def test_a_document_holding_photographs_is_attached_whatever_the_public_manifest_says(
        self,
    ):
        row = stored_manifest(3, self.tx)
        self.attach_existing(row.url)
        self.assertEqual(self.image().json(), {"state": "attached", "views": 3})

    def test_a_facsimile_that_is_not_a_manifest_is_attached_without_a_count(self):
        self.attach_existing("https://example.org/scan")
        self.assertEqual(self.image().json(), {"state": "attached", "views": None})

    def test_an_unreadable_document_is_a_404(self):
        answer = self.image(SimpleNamespace(pk=uuid.uuid4()))
        self.assertEqual(answer.status_code, 404)


class RegisterTests(DocumentManifestCase):
    def register(self, row=None, outcome="registered", error=None):
        patched = mock.patch.object(
            batch_views.manifest_registry,
            "register_remote_manifest",
            side_effect=error,
            return_value=(row, outcome),
        )
        mocked = patched.start()
        self.addCleanup(patched.stop)
        return mocked

    def test_a_pasted_address_is_registered_and_attached(self):
        row = stored_manifest(5)
        registered = self.register(row)
        response = self.post({"url": " https://remote.example/m "})
        self.assertEqual(response.status_code, 200, response.content)
        registered.assert_called_once_with("https://remote.example/m")
        self.assertEqual(
            response.json(),
            {
                "state": "attached",
                "manifest": row.url,
                "views": 5,
                "placeable": 5,
                "transaction_id": str(self.tx),
            },
        )
        self.assertEqual(self.attached_value(), row.url)

    def test_the_views_without_an_image_service_are_counted_apart(self):
        row = stored_manifest(4)
        row.manifest = manifest_of(4, unserved=(2, 3))
        row.save()
        self.register(row)
        body = self.post({"url": "https://remote.example/m"}).json()
        self.assertEqual((body["views"], body["placeable"]), (4, 2))

    def test_the_tile_is_final_and_names_the_user_outside_the_runs_transaction(self):
        row = stored_manifest(2)
        self.register(row)
        self.post({"url": "https://remote.example/m"})
        tile = self.tiles().get()
        self.assertIsNone(tile.provisionaledits)
        logged = EditLog.objects.filter(tileinstanceid=str(tile.tileid))
        self.assertEqual(logged.count(), 1)
        entry = logged.get()
        self.assertEqual(str(entry.userid), str(self.editor.pk))
        self.assertEqual(entry.edittype, "tile create")
        self.assertNotEqual(str(entry.transactionid), str(self.run.transaction_id))
        self.assertNotEqual(str(entry.transactionid), str(self.tx))

    def test_the_document_is_indexed_after_the_commit(self):
        self.register(stored_manifest(2))
        with self.captureOnCommitCallbacks(execute=True):
            self.post({"url": "https://remote.example/m"})
        self.indexed.assert_called_once_with([str(self.document.pk)])

    def test_a_document_with_a_manifest_refuses_before_any_network_read(self):
        self.attach_existing("/manifest/" + str(uuid.uuid4()))
        registered = self.register(stored_manifest(2))
        response = self.post({"url": "https://remote.example/m"})
        self.assertEqual(
            (response.status_code, response.json()["error"]), (409, "has_manifest")
        )
        self.assertTrue(response.json()["message"])
        registered.assert_not_called()
        self.assertEqual(self.tiles().count(), 1)

    def test_a_second_attach_is_refused_and_keeps_the_first(self):
        first = stored_manifest(2)
        self.register(first)
        self.assertEqual(self.post({"url": "https://a.example/m"}).status_code, 200)
        again = self.post({"url": "https://b.example/m"})
        self.assertEqual(
            (again.status_code, again.json()["error"]), (409, "has_manifest")
        )
        self.assertEqual(self.attached_value(), first.url)

    def test_an_empty_facsimile_tile_is_filled_not_doubled(self):
        empty = self.attach_existing(None)
        row = stored_manifest(2)
        self.register(row)
        response = self.post({"url": "https://remote.example/m"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.tiles().count(), 1)
        self.assertEqual(self.tiles().get().pk, empty.pk)
        self.assertEqual(self.attached_value(), row.url)

    def test_each_failure_of_the_registry_is_a_worded_refusal_and_attaches_nothing(
        self,
    ):
        for reason, status in (
            (manifest_registry.INVALID_URL, 400),
            (manifest_registry.REJECTED, 400),
            (manifest_registry.NOT_IIIF, 400),
            (manifest_registry.CANVAS_MISMATCH, 400),
            (manifest_registry.UNREACHABLE, 502),
        ):
            with self.subTest(reason=reason):
                self.register(
                    error=manifest_registry.ManifestRegistrationError(reason, "x")
                )
                response = self.post({"url": "https://remote.example/m"})
                self.assertEqual(
                    (response.status_code, response.json()["error"]), (status, reason)
                )
                self.assertTrue(response.json()["message"])
                self.assertFalse(self.tiles().exists())

    def test_a_local_address_that_names_no_manifest_is_refused(self):
        self.register(None, "local")
        response = self.post({"url": f"/manifest/{uuid.uuid4()}"})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (400, "unknown_manifest"),
        )
        self.assertFalse(self.tiles().exists())

    def test_a_manifest_without_a_view_is_refused(self):
        self.register(stored_manifest(0))
        response = self.post({"url": "https://remote.example/m"})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (422, "empty_manifest"),
        )
        self.assertFalse(self.tiles().exists())


class UnattachedManifestTests(DocumentManifestCase):
    def discard(self):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.name("undo", self.run))

    def test_a_pasted_address_removes_the_manifest_this_run_started(self):
        started = stored_manifest(2, self.tx)
        row = stored_manifest(5)
        patched = mock.patch.object(
            batch_views.manifest_registry,
            "register_remote_manifest",
            return_value=(row, "registered"),
        )
        patched.start()
        self.addCleanup(patched.stop)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post({"url": "https://remote.example/m"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(IIIFManifest.objects.filter(pk=started.pk).exists())
        self.assertTrue(IIIFManifest.objects.filter(pk=row.pk).exists())

    def test_a_discarded_run_removes_the_manifest_it_started(self):
        started = stored_manifest(2, self.tx)
        other = stored_manifest(2, uuid.uuid4())
        self.assertEqual(self.discard().status_code, 200)
        self.assertFalse(IIIFManifest.objects.filter(pk=started.pk).exists())
        self.assertTrue(IIIFManifest.objects.filter(pk=other.pk).exists())

    def test_a_discarded_run_keeps_the_manifest_its_document_holds(self):
        attached = stored_manifest(2, self.tx)
        self.attach_existing(attached.url)
        self.assertEqual(self.discard().status_code, 200)
        self.assertTrue(IIIFManifest.objects.filter(pk=attached.pk).exists())


class CreatedRouteTests(DocumentManifestCase):
    def test_a_manifest_this_run_started_is_attached(self):
        row = stored_manifest(2, self.tx)
        response = self.post({"manifest": row.url})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["state"], "attached")
        self.assertEqual(self.attached_value(), row.url)

    def test_the_absolute_form_of_the_address_names_the_same_manifest(self):
        row = stored_manifest(2, self.tx)
        public = settings.PUBLIC_SERVER_ADDRESS.rstrip("/")
        response = self.post({"manifest": f"{public}{row.url}"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.attached_value(), row.url)

    def test_a_manifest_of_another_transaction_is_refused(self):
        row = stored_manifest(2)
        response = self.post({"manifest": row.url})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (400, "unknown_manifest"),
        )
        self.assertFalse(self.tiles().exists())

    def test_the_manifest_of_the_runs_write_transaction_is_not_the_documents(self):
        row = stored_manifest(2, self.run.transaction_id)
        response = self.post({"manifest": row.url})
        self.assertEqual(response.json()["error"], "unknown_manifest")

    def test_an_unknown_or_remote_address_is_refused(self):
        for address in (f"/manifest/{uuid.uuid4()}", "https://remote.example/m"):
            response = self.post({"manifest": address})
            self.assertEqual(response.json()["error"], "unknown_manifest", address)
        self.assertFalse(self.tiles().exists())

    def test_a_started_manifest_without_a_view_is_refused(self):
        row = stored_manifest(0, self.tx)
        response = self.post({"manifest": row.url})
        self.assertEqual(response.json()["error"], "empty_manifest")

    def test_the_cost_does_not_grow_with_the_canvases(self):
        counts = []
        warm = self.make_batch()
        self.post(
            {
                "manifest": stored_manifest(
                    2, batch_views.document_manifest_transaction(warm)
                ).url
            },
            warm,
        )
        for canvases in (3, 300):
            run = self.make_batch()
            row = stored_manifest(
                canvases, batch_views.document_manifest_transaction(run)
            )
            document = self.new_resource("document", f"Doc {canvases}")
            MeasurementRun.objects.filter(pk=run.pk).update(document_id=document.pk)
            with CaptureQueriesContext(connection) as queries:
                answer = self.post({"manifest": row.url}, run)
            self.assertEqual(answer.status_code, 200, answer.content)
            self.assertEqual(self.attached_value(document), row.url)
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])


class BodyTests(DocumentManifestCase):
    def test_a_malformed_body_is_a_bad_request(self):
        row = stored_manifest(2, self.tx)
        for body in (
            {},
            {"url": "https://h/m", "manifest": row.url},
            {"url": 12},
            {"url": ""},
            {"manifest": None},
            {"url": "x" * 3000},
            {"other": "https://h/m"},
        ):
            response = self.post(body)
            self.assertEqual(
                (response.status_code, response.json()["error"]),
                (400, "bad_request"),
                body,
            )
        garbled = self.client.post(self.route(), "[1", content_type="application/json")
        self.assertEqual(garbled.status_code, 400)
        self.assertFalse(self.tiles().exists())

    def test_a_run_that_is_not_editable_is_busy(self):
        row = stored_manifest(2, self.tx)
        for state in ("preparing", "writing", "written", "undone"):
            MeasurementRun.objects.filter(pk=self.run.pk).update(state=state)
            response = self.post({"manifest": row.url})
            self.assertEqual(
                (response.status_code, response.json()["error"]), (409, "busy"), state
            )
        self.assertFalse(self.tiles().exists())

    def test_a_document_the_user_cannot_read_is_unavailable(self):
        row = stored_manifest(2, self.tx)
        with mock.patch.object(
            batch_views.catalogue,
            "document_name",
            side_effect=batch_views.PermissionDenied,
        ):
            response = self.post({"manifest": row.url})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (404, "document_unavailable"),
        )
        self.assertFalse(self.tiles().exists())


class GuardTests(DocumentManifestCase):
    def setUp(self):
        super().setUp()
        self.row = stored_manifest(2, self.tx)

    def refused(self):
        response = self.post({"manifest": self.row.url})
        self.assertEqual(
            (response.status_code, response.json()["error"]), (403, "not_editable")
        )
        self.assertTrue(response.json()["message"])
        self.assertFalse(self.tiles().exists())

    def test_a_document_the_user_may_not_edit_is_refused(self):
        ResourceInstance.objects.filter(pk=self.document.pk).update(
            resource_instance_lifecycle_state_id=RETIRED
        )
        self.refused()

    def test_a_closed_facsimile_nodegroup_is_refused(self):
        group = NodeGroup.objects.get(pk=self.node.nodegroup_id)
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("read_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        self.refused()

    def test_a_user_who_left_the_editor_group_is_refused_by_the_view(self):
        self.editor.groups.clear()
        response = self.post({"manifest": self.row.url})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.tiles().exists())


class FolioLabelTests(ApiCase):
    """D8: a ``folio`` without a digit is a page label of the Document's manifest."""

    def setUp(self):
        super().setUp()
        self.run = self.make_batch(state="review")
        self.row = AnalysisRow.objects.create(
            run=self.run,
            position=0,
            key="r0",
            origin="sources",
            cells={},
            state="draft",
        )
        manifest = manifest_of(2)
        manifest["sequences"][0]["canvases"][0]["label"] = "Front cover"
        manifest["sequences"][0]["canvases"][1]["label"] = "f2r"
        patched = mock.patch.object(
            geometry,
            "document_canvases",
            return_value=(MANIFEST, geometry.canvases_of(manifest)),
        )
        patched.start()
        self.addCleanup(patched.stop)

    def folio(self):
        self.row.refresh_from_db()
        return self.row.cells["folio"]["value"]

    def test_a_label_of_the_manifest_is_stored_as_the_label(self):
        batch_rows.set_cells(self.run, [self.row.id], "folio", "  front COVER ")
        self.assertEqual(self.folio(), "Front cover")

    def test_a_label_that_is_not_a_page_of_the_manifest_is_refused(self):
        with self.assertRaisesMessage(ValueError, "bad_value"):
            batch_rows.set_cells(self.run, [self.row.id], "folio", "Back cover")
        self.assertNotIn("folio", self.row.cells)

    def test_a_text_with_a_digit_keeps_the_page_key_rule(self):
        batch_rows.set_cells(self.run, [self.row.id], "folio", "F. 012 R")
        self.assertEqual(self.folio(), "12r")

    def test_an_empty_or_blank_text_is_refused(self):
        for value in ("", "   ", 5):
            with self.assertRaisesMessage(ValueError, "bad_value"):
                batch_rows.set_cells(self.run, [self.row.id], "folio", value)

    def test_a_document_without_manifest_accepts_no_label(self):
        with mock.patch.object(geometry, "document_canvases", return_value=("", [])):
            with self.assertRaisesMessage(ValueError, "bad_value"):
                batch_rows.set_cells(self.run, [self.row.id], "folio", "Front cover")

    def test_the_manifest_is_read_only_for_a_folio_without_digit(self):
        with mock.patch.object(geometry, "document_canvases") as read:
            batch_rows.set_cells(self.run, [self.row.id], "folio", "12v")
        read.assert_not_called()

    def test_a_placement_takes_a_label_too(self):
        batch_rows.place(self.run, [{"row": str(self.row.id), "folio": "Front cover"}])
        self.assertEqual(self.folio(), "Front cover")

    def test_the_label_goes_through_the_row_route(self):
        answer = self.send(
            "patch",
            self.name("row", self.run, row_id=self.row.id),
            {"field": "folio", "value": "front cover"},
        )
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(self.folio(), "Front cover")
        refused = self.send(
            "patch",
            self.name("row", self.run, row_id=self.row.id),
            {"field": "folio", "value": "Back cover"},
        )
        self.assertEqual(refused.status_code, 400)
