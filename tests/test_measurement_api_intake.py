import hashlib
import io
import json
import lzma
import os
import shutil
import tempfile
import threading
import uuid
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.models import Sum
from django.test.utils import CaptureQueriesContext
from django.utils import timezone, translation
from django.utils.translation import gettext
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from arches.app.models import models
from arches.app.utils.permission_backend import assign_perm

from manuspectrum.constants.measurement_files import REFUSAL_LABELS
from manuspectrum.constants.xy_presets import DATA_FILE_NODE_ID
from manuspectrum.measurement_files import catalogue as catalogue_module
from manuspectrum.measurement_files import intake, prepare, staging
from manuspectrum.permissions import memo
from manuspectrum.models import MeasurementItem, MeasurementRun
from manuspectrum.views import measurement_files as views
from tests.test_measurement_catalogue import CatalogueCase


def zip_bytes(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return buffer.getvalue()


def bare(rows):
    return [{k: v for k, v in row.items() if k != "label"} for row in rows]


class IntakeCase(CatalogueCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.editor)

    def create_run(self, user=None, **extra):
        payload = {
            "workflow_id": str(uuid.uuid4()),
            "document_id": str(self.document.pk),
            "language": "en",
            **extra,
        }
        client = self.client
        return (
            client.post(
                reverse("api-measurement-run-create"),
                json.dumps(payload),
                content_type="application/json",
            ),
            payload,
        )

    def make_run(self, user=None, **kw):
        values = {
            "id": uuid.uuid4(),
            "user": user or self.editor,
            "document_id": self.document.pk,
            "language": "en",
        }
        values.update(kw)
        return MeasurementRun.objects.create(**values)

    def url(self, name, run):
        return reverse(f"api-measurement-{name}", args=[run.id])

    def upload(self, run, files, paths=None, **extra):
        data = {"files": files}
        if paths is not None:
            data["paths"] = paths
        return self.client.post(self.url("files", run), data, **extra)

    def set_widget(self, config):
        node = models.Node.objects.get(pk=DATA_FILE_NODE_ID)
        card, _ = models.CardModel.objects.get_or_create(
            graph=node.graph,
            nodegroup=node.nodegroup,
            defaults={"name": "files", "active": True},
        )
        widget = models.Widget.objects.first()
        models.CardXNodeXWidget.objects.update_or_create(
            node=node,
            card=card,
            widget=widget,
            defaults={"config": config, "label": "Files"},
        )


class RunCreationTests(IntakeCase):
    def test_creates_a_run_and_is_idempotent(self):
        response, payload = self.create_run()
        self.assertEqual(response.status_code, 201)
        run = response.json()["run"]
        self.assertEqual(run["id"], payload["workflow_id"])
        self.assertEqual(run["state"], "collecting")
        again = self.client.post(
            reverse("api-measurement-run-create"),
            json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(MeasurementRun.objects.count(), 1)

    def test_a_repeated_workflow_id_of_another_kind_is_not_found(self):
        run = self.make_run(kind="analyses")
        response, _ = self.create_run(workflow_id=str(run.pk))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.content, b"")

    def test_another_users_workflow_id_is_a_bodyless_404(self):
        other = User.objects.create_user("other_ed", password="pw")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        run = self.make_run(user=other)
        response = self.client.post(
            reverse("api-measurement-run-create"),
            json.dumps(
                {
                    "workflow_id": str(run.id),
                    "document_id": str(self.document.pk),
                    "language": "en",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual((response.status_code, response.content), (404, b""))
        self.assertEqual(self.client.get(self.url("run", run)).status_code, 404)

    def test_a_run_taken_by_another_user_between_the_check_and_the_create_is_a_404(
        self,
    ):
        other = User.objects.create_user("racer_ed", password="pw")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        run = self.make_run(user=other)
        real = MeasurementRun.objects.filter
        misses = []

        def blind_once(*args, **kwargs):
            if "pk" in kwargs and not misses:
                misses.append(1)
                return real(pk__in=[])
            return real(*args, **kwargs)

        with mock.patch.object(MeasurementRun.objects, "filter", blind_once):
            response = self.client.post(
                reverse("api-measurement-run-create"),
                json.dumps(
                    {
                        "workflow_id": str(run.id),
                        "document_id": str(self.document.pk),
                        "language": "en",
                    }
                ),
                content_type="application/json",
            )
        self.assertEqual((response.status_code, response.content), (404, b""))
        self.assertEqual(misses, [1])

    def test_non_editor_is_refused(self):
        viewer = User.objects.create_user("plain_user", password="pw")
        self.client.force_login(viewer)
        response, _ = self.create_run()
        self.assertEqual(response.status_code, 403)

    def test_unknown_document_and_bad_input(self):
        response, _ = self.create_run(document_id=str(uuid.uuid4()))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], "document_unavailable")
        response, _ = self.create_run(language="xx")
        self.assertEqual(response.status_code, 400)
        response, _ = self.create_run(workflow_id="nope")
        self.assertEqual(response.status_code, 400)

    def test_document_without_an_editable_analysis_is_refused(self):
        for analysis in (self.a_link, self.a_name, self.a_raw):
            assign_perm("no_access_to_resourceinstance", self.editor, analysis)
        response, _ = self.create_run()
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"], "no_editable_analysis")

    def test_run_status(self):
        run = self.make_run()
        MeasurementItem.objects.create(
            run=run, origin="upload", source_name="a.0", sha256="a" * 64, size=1
        )
        with (
            mock.patch.object(intake.catalogue, "document_status") as status,
            mock.patch.object(intake.catalogue, "document_analyses") as cards,
        ):
            body = self.client.get(self.url("run", run)).json()
        status.assert_not_called()
        cards.assert_not_called()
        self.assertNotIn("document_status", body)
        self.assertEqual(body["state"], "collecting")
        self.assertEqual(body["counts"]["total"], 1)
        self.assertEqual(body["counts"]["queued"], 1)
        self.assertEqual(len(body["recent"]), 1)
        full = self.client.get(self.url("run", run) + "?with=status").json()
        self.assertEqual(full["document_status"]["analyses"], 4)


class UploadActivityTests(IntakeCase):
    def test_an_upload_refreshes_the_run_activity(self):
        from datetime import timedelta

        run = self.make_run()
        old = timezone.now() - timedelta(days=31)
        MeasurementRun.objects.filter(pk=run.pk).update(updated_at=old)
        response = self.upload(run, [SimpleUploadedFile("a.mca", b"alpha")])
        self.assertEqual(response.status_code, 200, response.content)
        run.refresh_from_db()
        self.assertGreater(run.updated_at, old + timedelta(days=30))


class RunViewTests(IntakeCase):
    def item(self, run, name, **extra):
        return MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            **extra,
        )

    def test_a_run_of_another_kind_is_not_found(self):
        run = self.make_run(kind="analyses")
        response = self.client.get(self.url("run", run))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.content, b"")

    def test_the_run_names_its_stop_and_its_end(self):
        run = self.make_run(state="writing", stop_requested=True)
        body = self.client.get(self.url("run", run)).json()
        self.assertTrue(body["stop_requested"])
        self.assertIsNone(body["finished_at"])
        MeasurementRun.objects.filter(pk=run.pk).update(
            state="written", stop_requested=False, finished_at=timezone.now()
        )
        body = self.client.get(self.url("run", run)).json()
        self.assertFalse(body["stop_requested"])
        self.assertTrue(body["finished_at"])

    def test_recent_lists_the_items_touched_last_with_untouched_ones_after(self):
        run = self.make_run(state="writing")
        now = timezone.now()
        queued = self.item(run, "queued.mca")
        newest = self.item(run, "newest.mca", state="written", touched_at=now)
        older = self.item(
            run,
            "older.mca",
            state="written",
            touched_at=now - timedelta(minutes=5),
            claimed_at=now,
        )
        body = self.client.get(self.url("run", run)).json()
        self.assertEqual(
            [i["name"] for i in body["recent"]],
            [newest.source_name, older.source_name, queued.source_name],
        )

    def test_the_summary_counts_what_the_screens_show(self):
        run = self.make_run(state="review")
        analysis = str(self.a_link.pk)
        self.item(run, "ready.mca", state="prepared", decision="ready", outcome="csv")
        self.item(
            run,
            "ready2.mca",
            state="prepared",
            decision="ready",
            outcome="raw_only",
        )
        self.item(
            run,
            "decide.mca",
            state="prepared",
            decision="pending",
            outcome="csv",
            cause="near_name",
        )
        self.item(
            run,
            "none.mca",
            state="prepared",
            decision="pending",
            outcome="csv",
            cause="no_analysis",
        )
        self.item(
            run,
            "aside.mca",
            state="prepared",
            decision="aside",
            outcome="csv",
            cause="in_database",
        )
        self.item(run, "later.mca")
        self.item(
            run,
            "done.mca",
            state="written",
            decision="ready",
            outcome="csv",
            cause="already_provided",
            proposed_analysis_id=analysis,
            written={"tiles": [{"id": "1", "role": "raw"}, {"id": "2", "role": "csv"}]},
        )
        summary = self.client.get(self.url("run", run)).json()["summary"]
        self.assertEqual(
            summary["review"],
            {"ready": 2, "to_decide": 1, "no_analysis": 1, "aside": 1},
        )
        self.assertEqual(summary["decisions"], {"pending": 2, "ready": 3, "aside": 1})
        self.assertEqual(summary["outcomes"], {"csv": 5, "raw_only": 1})
        self.assertEqual(
            summary["written"],
            {
                "raw_files": 1,
                "csv_files": 1,
                "tiles": 2,
                "analyses": 1,
                "same_format": 1,
            },
        )
        self.assertIsNone(summary["undo"])

    def test_the_summary_carries_the_undo_counts(self):
        run = self.make_run(state="undone")
        self.item(
            run,
            "gone.mca",
            state="removed",
            written={"undone": {"outcome": "removed", "analysis": "a", "label": ""}},
        )
        self.item(
            run,
            "kept.mca",
            state="kept",
            written={
                "undone": {"outcome": "kept_modified", "analysis": "a", "label": "A"}
            },
        )
        undo = self.client.get(self.url("run", run)).json()["summary"]["undo"]
        self.assertEqual(
            undo,
            {
                "removed": 1,
                "already_gone": 0,
                "kept_modified": 1,
                "not_editable": 0,
                "failed": 0,
            },
        )

    def test_a_poll_costs_a_bounded_number_of_queries(self):
        run = self.make_run(state="review")
        for number in range(30):
            self.item(run, f"f{number}.mca", state="prepared", decision="ready")
        with CaptureQueriesContext(connection) as captured:
            self.client.get(self.url("run", run))
        self.assertLess(len(captured), 14)


class RunDocumentTests(IntakeCase):
    def post(self, payload):
        return self.client.post(
            reverse("api-measurement-run-create"),
            json.dumps(payload),
            content_type="application/json",
        )

    def payload(self, run, **extra):
        return {
            "workflow_id": str(run.id),
            "document_id": str(self.document.pk),
            "language": "en",
            **extra,
        }

    def test_a_repeated_workflow_id_with_the_same_choice_returns_the_run(self):
        response, payload = self.create_run(project_id=str(self.p1.pk))
        again = self.post(payload)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["run"]["id"], payload["workflow_id"])

    def test_another_project_once_the_run_holds_files_is_a_409(self):
        run = self.make_run(project_id=self.p1.pk)
        MeasurementItem.objects.create(
            run=run, origin="upload", source_name="a.0", sha256="a" * 64, size=1
        )
        response = self.post(self.payload(run, project_id=str(self.p2.pk)))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(), {"error": "run_document_mismatch", "message": mock.ANY}
        )
        run.refresh_from_db()
        self.assertEqual(run.project_id, self.p1.pk)

    def test_another_document_once_the_run_holds_files_is_a_409(self):
        run = self.make_run()
        MeasurementItem.objects.create(
            run=run, origin="upload", source_name="a.0", sha256="a" * 64, size=1
        )
        other = self.new_resource("document", "Another")
        payload = self.payload(run, document_id=str(other.pk))
        self.assertEqual(self.post(payload).status_code, 409)

    def test_a_collecting_run_without_files_takes_the_new_project(self):
        run = self.make_run(project_id=self.p1.pk)
        snapshot = staging.run_dir(run.id) / "catalogue.json"
        snapshot.write_text("{}")
        response = self.post(self.payload(run, project_id=str(self.p2.pk)))
        self.assertEqual(response.status_code, 200, response.content)
        run.refresh_from_db()
        self.assertEqual(run.project_id, self.p2.pk)
        self.assertEqual(response.json()["run"]["project_id"], str(self.p2.pk))
        self.assertFalse(snapshot.exists())

    def test_a_collecting_run_without_files_takes_no_project_when_none_is_given(self):
        run = self.make_run(project_id=self.p1.pk)
        self.assertEqual(self.post(self.payload(run)).status_code, 200)
        run.refresh_from_db()
        self.assertIsNone(run.project_id)

    def test_the_new_document_of_an_empty_run_is_checked_like_a_new_run(self):
        run = self.make_run()
        response = self.post(self.payload(run, document_id=str(uuid.uuid4())))
        self.assertEqual(response.status_code, 404)
        run.refresh_from_db()
        self.assertEqual(run.document_id, self.document.pk)

    def test_a_run_past_collecting_keeps_its_document(self):
        run = self.make_run(state="review", project_id=self.p1.pk)
        response = self.post(self.payload(run, project_id=str(self.p2.pk)))
        self.assertEqual(response.status_code, 409)


class DocumentRouteTests(IntakeCase):
    def test_the_picker_lists_the_documents_with_an_editable_analysis(self):
        body = self.client.get(reverse("api-measurement-documents")).json()
        found = {d["id"]: d["name"] for d in body["documents"]}
        self.assertEqual(found[str(self.document.pk)], "Catalogue manuscript")

    def test_the_picker_filters_by_project_and_name(self):
        url = reverse("api-measurement-documents")
        project = self.client.get(url, {"project": str(self.p1.pk)}).json()
        self.assertEqual(len(project["documents"]), 1)
        self.assertEqual(
            self.client.get(url, {"q": "nothing like it"}).json(),
            {"documents": [], "more": False},
        )
        self.assertEqual(
            len(self.client.get(url, {"q": "CATALOGUE"}).json()["documents"]), 1
        )
        self.assertEqual(self.client.get(url, {"project": "nope"}).status_code, 400)

    def test_the_status_card_needs_no_run(self):
        url = reverse("api-measurement-document-status", args=[self.document.pk])
        body = self.client.get(url).json()["document_status"]
        self.assertEqual(body["analyses"], 4)
        scoped = self.client.get(url, {"project": str(self.p1.pk)}).json()
        self.assertEqual(scoped["document_status"]["analyses"], 2)
        self.assertEqual(self.client.get(url, {"project": "x"}).status_code, 400)

    def counted(self, call):
        with CaptureQueriesContext(connection) as queries:
            call()
        return len(queries)

    def test_the_routes_query_count_does_not_grow_with_the_analyses(self):
        status = reverse("api-measurement-document-status", args=[self.document.pk])
        calls = {
            "status": lambda: self.client.get(status),
            "documents": lambda: self.client.get(reverse("api-measurement-documents")),
            "runs": lambda: self.create_run(),
        }
        self.add_analyses(2)
        for call in calls.values():
            call()
        self.add_analyses(4)
        few = {name: self.counted(call) for name, call in calls.items()}
        self.add_analyses(6)
        many = {name: self.counted(call) for name, call in calls.items()}
        for name in calls:
            self.assertLess(many[name] - few[name], 6, (name, few, many))

    def test_a_request_leaves_no_memo_behind(self):
        url = reverse("api-measurement-document-status", args=[self.document.pk])
        self.client.get(url)
        self.assertIsNone(memo.current(self.editor))

    def test_an_unknown_document_has_a_bodyless_404(self):
        url = reverse("api-measurement-document-status", args=[uuid.uuid4()])
        response = self.client.get(url)
        self.assertEqual((response.status_code, response.content), (404, b""))

    def test_both_routes_need_the_resource_editor_group(self):
        viewer = User.objects.create_user("plain_user_2", password="pw")
        self.client.force_login(viewer)
        for url in (
            reverse("api-measurement-documents"),
            reverse("api-measurement-document-status", args=[self.document.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 403)


class MaxFileBytesTests(IntakeCase):
    def test_follows_the_widget_config(self):
        self.set_widget({"maxFilesize": 10})
        self.assertEqual(intake.max_file_bytes(), 10 * 1024 * 1024)
        self.set_widget({"maxFilesize": "2"})
        self.assertEqual(intake.max_file_bytes(), 2 * 1024 * 1024)

    def test_falls_back_without_a_stated_limit(self):
        self.assertEqual(
            intake.max_file_bytes(), settings.MEASUREMENT_DEFAULT_MAX_FILE_MB << 20
        )
        self.set_widget({})
        self.assertEqual(intake.max_file_bytes(), 10 * 1024 * 1024)
        self.set_widget({"maxFilesize": "many"})
        self.assertEqual(intake.max_file_bytes(), 10 * 1024 * 1024)

    def test_the_byte_size_of_the_node_applies_with_the_widget_size(self):
        self.set_widget({"maxFilesize": 10})
        models.Node.objects.filter(pk=DATA_FILE_NODE_ID).update(
            config={"maxFileSize": 3 * 1024 * 1024}
        )
        self.assertEqual(intake.max_file_bytes(), 3 * 1024 * 1024)
        models.Node.objects.filter(pk=DATA_FILE_NODE_ID).update(
            config={"maxFileSize": 30 * 1024 * 1024}
        )
        self.assertEqual(intake.max_file_bytes(), 10 * 1024 * 1024)


class UploadTests(IntakeCase):
    def test_two_files_are_staged_with_their_hash(self):
        run = self.make_run()
        response = self.upload(
            run,
            [SimpleUploadedFile("a.mca", b"alpha"), SimpleUploadedFile("b.0", b"beta")],
            ["", "sub/dir"],
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body["accepted"]), 2)
        self.assertEqual(bare(body["rejected"]), [])
        item = MeasurementItem.objects.get(run=run, source_name="b.0")
        self.assertEqual(item.sha256, hashlib.sha256(b"beta").hexdigest())
        self.assertEqual(item.relative_dir, "sub/dir")
        self.assertEqual(staging.read(run.id, item.staged_name), b"beta")
        self.assertTrue(item.staged_name.startswith(str(item.id)))

    def test_a_file_one_byte_over_the_limit_is_too_large(self):
        self.set_widget({"maxFilesize": 1})
        run = self.make_run()
        limit = 1024 * 1024
        response = self.upload(
            run,
            [
                SimpleUploadedFile("ok.mca", b"x" * limit),
                SimpleUploadedFile("big.mca", b"y" * (limit + 1)),
            ],
        )
        body = response.json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["ok.mca"])
        self.assertEqual(
            bare(body["rejected"]), [{"name": "big.mca", "reason": "too_large"}]
        )
        self.assertEqual(MeasurementItem.objects.filter(run=run).count(), 1)

    def test_a_duplicate_is_rejected_and_not_stored_twice(self):
        run = self.make_run()
        self.upload(run, [SimpleUploadedFile("a.mca", b"same")])
        body = self.upload(
            run,
            [
                SimpleUploadedFile("copy.mca", b"same"),
                SimpleUploadedFile("n.mca", b"n"),
            ],
        ).json()
        self.assertEqual(
            bare(body["rejected"]), [{"name": "copy.mca", "reason": "duplicate"}]
        )
        self.assertEqual(MeasurementItem.objects.filter(run=run).count(), 2)

    def test_the_fifty_first_file_of_a_request_is_a_400(self):
        run = self.make_run()
        files = [SimpleUploadedFile(f"f{i}.mca", f"c{i}".encode()) for i in range(51)]
        response = self.upload(run, files)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "too_many_files")
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_fifty_files_are_accepted(self):
        run = self.make_run()
        files = [SimpleUploadedFile(f"f{i}.mca", f"c{i}".encode()) for i in range(50)]
        self.assertEqual(len(self.upload(run, files).json()["accepted"]), 50)

    def test_system_files_are_not_measures(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile(".DS_Store", b"x"),
                SimpleUploadedFile("note.mca", b"y"),
            ],
            ["", "__MACOSX/sub"],
        ).json()
        self.assertEqual(
            sorted(r["reason"] for r in bare(body["rejected"])), ["not_measure"] * 2
        )
        self.assertEqual(body["accepted"], [])

    def test_hostile_names_stay_inside_the_staging_directory(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile("../../etc/passwd.txt", b"one"),
                SimpleUploadedFile("a..b.mca", b"two"),
                SimpleUploadedFile("c\x00d‮.mca", b"three"),
            ],
            ["../../x", "/abs/../dir", "a\\b/./c"],
        ).json()
        self.assertEqual(len(body["accepted"]), 3, body)
        directory = staging.run_dir(run.id).resolve()
        for item in MeasurementItem.objects.filter(run=run):
            self.assertNotIn("..", item.relative_dir.split("/"))
            self.assertFalse(item.relative_dir.startswith("/"))
            self.assertNotIn("/", item.source_name)
            self.assertEqual((directory / item.staged_name).resolve().parent, directory)
        self.assertEqual(
            sorted(MeasurementItem.objects.values_list("relative_dir", flat=True)),
            ["a/b/c", "abs/dir", "x"],
        )

    def test_run_full_files(self):
        run = self.make_run()
        with override_settings(MEASUREMENT_MAX_RUN_FILES=1):
            body = self.upload(
                run,
                [SimpleUploadedFile("a.mca", b"1"), SimpleUploadedFile("b.mca", b"2")],
            ).json()
        self.assertEqual(
            bare(body["rejected"]), [{"name": "b.mca", "reason": "run_full_files"}]
        )

    def test_upload_is_for_the_owner_of_a_collecting_run(self):
        other = User.objects.create_user("other_ed2", password="pw")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        theirs = self.make_run(user=other)
        self.assertEqual(
            self.upload(theirs, [SimpleUploadedFile("a.mca", b"1")]).status_code, 404
        )
        mine = self.make_run(state="preparing")
        self.assertEqual(
            self.upload(mine, [SimpleUploadedFile("a.mca", b"1")]).status_code, 409
        )

    def test_a_declared_length_over_the_zip_cap_is_refused_before_reading(self):
        run = self.make_run()
        with override_settings(MEASUREMENT_MAX_ZIP_BYTES=100):
            response = self.upload(
                run,
                [SimpleUploadedFile("p.zip", zip_bytes([("a.mca", os_random(500))]))],
                QUERY_STRING="zip=1",
            )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["error"], "request_too_large")

    def test_a_request_over_the_cap_that_is_not_a_zip_is_413(self):
        run = self.make_run()
        with override_settings(MEASUREMENT_MAX_REQUEST_BYTES=100):
            response = self.upload(run, [SimpleUploadedFile("a.mca", b"x" * 500)])
            self.assertEqual(response.status_code, 413)
            archive = zip_bytes([("a.mca", b"x" * 500)])
            ok = self.upload(
                run, [SimpleUploadedFile("pack.zip", archive)], QUERY_STRING="zip=1"
            )
        self.assertEqual(ok.status_code, 200)

    def test_a_request_over_the_cap_is_refused_before_its_body_is_parsed(self):
        run = self.make_run()
        archive = zip_bytes([("a.mca", b"x" * 500)])
        parse = "django.core.handlers.wsgi.WSGIRequest._load_post_and_files"
        with override_settings(MEASUREMENT_MAX_REQUEST_BYTES=100):
            for query in ("", "zip=0", "zip=yes"):
                with self.subTest(query=query):
                    with mock.patch(parse, side_effect=AssertionError("parsed")):
                        response = self.upload(
                            run,
                            [SimpleUploadedFile("pack.zip", archive)],
                            QUERY_STRING=query,
                        )
                    self.assertEqual(response.status_code, 413)
                    self.assertEqual(response.json()["error"], "request_too_large")
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_the_zip_flag_raises_the_cap_to_the_zip_cap_only(self):
        run = self.make_run()
        archive = zip_bytes([("a.mca", os_random(1000))])
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, MEASUREMENT_MAX_ZIP_BYTES=300
        ):
            response = self.upload(
                run, [SimpleUploadedFile("pack.zip", archive)], QUERY_STRING="zip=1"
            )
        self.assertEqual(response.status_code, 413)

    def test_the_zip_flag_does_not_admit_anything_but_one_zip(self):
        run = self.make_run()
        archive = zip_bytes([("a.mca", b"x" * 500)])
        with override_settings(MEASUREMENT_MAX_REQUEST_BYTES=100):
            for files in (
                [SimpleUploadedFile("a.mca", b"x" * 500)],
                [
                    SimpleUploadedFile("pack.zip", archive),
                    SimpleUploadedFile("b.mca", b"y"),
                ],
            ):
                response = self.upload(run, files, QUERY_STRING="zip=1")
                self.assertEqual(response.status_code, 413)
                self.assertEqual(response.json()["error"], "request_too_large")
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())


class DottedNameTests(IntakeCase):
    def test_runs_of_dots_in_a_name_are_staged_whole(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile("spectre...csv", b"one"),
                SimpleUploadedFile("Fol. 3r....txt", b"two"),
            ],
        ).json()
        self.assertEqual(len(body["accepted"]), 2, body)
        for item in MeasurementItem.objects.filter(run=run):
            self.assertNotIn("..", item.staged_name)
            self.assertEqual(
                staging.read(run.id, item.staged_name),
                {"spectre...csv": b"one", "Fol. 3r....txt": b"two"}[item.source_name],
            )

    def test_a_zip_member_with_runs_of_dots_is_accepted(self):
        run = self.make_run()
        archive = zip_bytes([("dir/Fol. 3r....txt", b"x"), ("b...csv", b"y")])
        response = self.upload(run, [SimpleUploadedFile("p.zip", archive)])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.json()["accepted"]), 2)


class TypeWhitelistTests(IntakeCase):
    def test_a_workbook_is_judged_by_its_own_extension(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("xl/workbook.xml", "<workbook/>")
        self.assertTrue(intake._archive_allowed(data.getvalue(), "x.xlsx"))
        self.assertFalse(intake._archive_allowed(data.getvalue(), "x.zip"))

    def test_bytes_that_only_start_like_a_zip_are_refused(self):
        self.assertFalse(intake.content_allowed(b"PK\x03\x04" + b"\x00" * 40, "x.zip"))

    def test_an_extension_outside_the_site_whitelist_is_refused(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile("x.html", b"<b>1</b>"),
                SimpleUploadedFile("x.MCA", b"upper"),
                SimpleUploadedFile("noextension", b"bare"),
                SimpleUploadedFile("x.wdf", b"wdf"),
                SimpleUploadedFile("y.spa", b"spa"),
            ],
        ).json()
        self.assertEqual(
            sorted((r["name"], r["reason"]) for r in bare(body["rejected"])),
            [
                ("noextension", "type_not_allowed"),
                ("x.html", "type_not_allowed"),
            ],
        )
        self.assertEqual(
            sorted(i["name"] for i in body["accepted"]), ["x.MCA", "x.wdf", "y.spa"]
        )

    def test_case_variants_and_opus_numbers_are_accepted_and_other_types_are_not(self):
        run = self.make_run()
        names = ["X.SPA", "X.CSV", "sample.12", "x.HTML", "x.svg", "x.12a"]
        body = self.upload(
            run, [SimpleUploadedFile(name, b"1" + name.encode()) for name in names]
        ).json()
        self.assertEqual(
            sorted(i["name"] for i in body["accepted"]),
            ["X.CSV", "X.SPA", "sample.12"],
        )
        self.assertEqual(
            sorted(r["name"] for r in bare(body["rejected"])),
            ["x.12a", "x.HTML", "x.svg"],
        )

    def test_the_whitelist_is_the_site_setting(self):
        run = self.make_run()
        with override_settings(FILE_TYPES=["mca"]):
            body = self.upload(
                run,
                [SimpleUploadedFile("a.mca", b"1"), SimpleUploadedFile("b.csv", b"2")],
            ).json()
        self.assertEqual(
            bare(body["rejected"]), [{"name": "b.csv", "reason": "type_not_allowed"}]
        )

    def test_opus_numbers_follow_the_site_setting(self):
        run = self.make_run()
        files = lambda: [SimpleUploadedFile(n, n.encode()) for n in ("a.0", "a.12")]
        with override_settings(FILE_TYPES=["mca"]):
            refused = self.upload(run, files()).json()
        self.assertEqual(
            sorted((r["name"], r["reason"]) for r in bare(refused["rejected"])),
            [("a.0", "type_not_allowed"), ("a.12", "type_not_allowed")],
        )
        with override_settings(FILE_TYPES=["0"]):
            accepted = self.upload(run, files()).json()["accepted"]
        self.assertEqual(sorted(i["name"] for i in accepted), ["a.0", "a.12"])

    def test_a_content_of_another_type_is_refused_whatever_its_name(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile("renamed.mca", b"MZ" + bytes(64)),
                SimpleUploadedFile("renamed.0", b"\x7fELF" + bytes(64)),
                SimpleUploadedFile("program.exe.txt", b"MZ" + bytes(64)),
                SimpleUploadedFile("real.mca", b"<<PMCA SPECTRUM>>"),
                SimpleUploadedFile("note.pdf", b"%PDF-1.4 x"),
            ],
        ).json()
        self.assertEqual(
            sorted((r["name"], r["reason"]) for r in bare(body["rejected"])),
            [
                ("program.exe.txt", "content_not_allowed"),
                ("renamed.0", "content_not_allowed"),
                ("renamed.mca", "content_not_allowed"),
            ],
        )
        self.assertEqual(
            sorted(i["name"] for i in body["accepted"]), ["note.pdf", "real.mca"]
        )

    def test_the_content_rule_is_the_site_setting(self):
        pdf = lambda: [SimpleUploadedFile("a.mca", b"%PDF-1.4 x")]
        run = self.make_run()
        with override_settings(FILE_TYPES=["mca"]):
            body = self.upload(run, pdf()).json()
        self.assertEqual(
            bare(body["rejected"]), [{"name": "a.mca", "reason": "content_not_allowed"}]
        )
        with override_settings(FILE_TYPES=["mca"], FILE_TYPE_CHECKING=False):
            self.assertEqual(len(self.upload(run, pdf()).json()["accepted"]), 1)

    def test_an_archive_passes_only_with_allowed_members(self):
        run = self.make_run()
        good = zip_bytes([("a.mca", b"1")])
        bad = zip_bytes([("a.mca", b"1"), ("d/x.exe", b"2")])
        body = self.upload(
            run,
            [
                SimpleUploadedFile("good.mca", good),
                SimpleUploadedFile("bad.mca", bad),
                SimpleUploadedFile("cut.mca", bad[:60]),
            ],
        ).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["good.mca"])
        self.assertEqual(
            sorted((r["name"], r["reason"]) for r in bare(body["rejected"])),
            [("bad.mca", "content_not_allowed"), ("cut.mca", "content_not_allowed")],
        )

    def test_a_zip_member_content_is_judged_too(self):
        run = self.make_run()
        archive = zip_bytes([("ok.mca", b"1"), ("renamed.mca", b"MZ" + bytes(64))])
        body = self.upload(run, [SimpleUploadedFile("p.zip", archive)]).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["ok.mca"])
        self.assertEqual(
            bare(body["rejected"]),
            [{"name": "renamed.mca", "reason": "content_not_allowed"}],
        )

    def test_a_zip_member_is_judged_like_an_upload_and_the_zip_itself_is_not(self):
        run = self.make_run()
        archive = zip_bytes([("ok.mca", b"1"), ("bad.html", b"2"), ("d/x.exe", b"3")])
        with override_settings(FILE_TYPES=["mca"]):
            body = self.upload(run, [SimpleUploadedFile("p.zip", archive)]).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["ok.mca"])
        self.assertEqual(
            sorted((r["name"], r["reason"]) for r in bare(body["rejected"])),
            [("bad.html", "type_not_allowed"), ("x.exe", "type_not_allowed")],
        )


class ZipUnreadableMemberTests(IntakeCase):
    """A member whose data cannot be read is rejected alone."""

    def corrupt_first_member(self):
        payload = bytes(range(256)) * 40
        archive = bytearray(zip_bytes([("a.mca", payload), ("b.mca", b"fine")]))
        start = 30 + len("a.mca")
        for offset in range(start, start + 24):
            archive[offset] ^= 0xFF
        return bytes(archive)

    def test_a_corrupt_deflate_stream_rejects_that_member_only(self):
        run = self.make_run()
        response = self.upload(
            run, [SimpleUploadedFile("p.zip", self.corrupt_first_member())]
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["b.mca"])
        self.assertEqual(
            bare(body["rejected"]), [{"name": "a.mca", "reason": "unreadable"}]
        )
        self.assertEqual(MeasurementItem.objects.filter(run=run).count(), 1)

    def test_every_decoder_failure_is_an_unreadable_member(self):
        archive = zip_bytes([("a.mca", b"1"), ("b.mca", b"2")])
        for error in (zlib.error("x"), OSError("bz"), lzma.LZMAError("x"), EOFError()):
            with self.subTest(error=type(error).__name__):
                run = self.make_run()
                real = zipfile.ZipExtFile.read
                calls = []

                def read(handle, size=-1, _error=error):
                    calls.append(handle.name)
                    if handle.name == "a.mca":
                        raise _error
                    return real(handle, size)

                with mock.patch.object(zipfile.ZipExtFile, "read", read):
                    body = self.upload(
                        run, [SimpleUploadedFile("p.zip", archive)]
                    ).json()
                self.assertEqual([i["name"] for i in body["accepted"]], ["b.mca"])
                self.assertEqual(
                    bare(body["rejected"]), [{"name": "a.mca", "reason": "unreadable"}]
                )

    def test_a_disk_failure_while_staging_a_member_still_surfaces(self):
        run = self.make_run()
        archive = zip_bytes([("a.mca", b"1")])
        with mock.patch.object(intake.staging, "store", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                intake.expand_zip(run, io.BytesIO(archive))
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())


class CollectingTests(IntakeCase):
    def stale_run(self):
        run = self.make_run()
        stale = MeasurementRun.objects.get(pk=run.pk)
        MeasurementRun.objects.filter(pk=run.pk).update(state="preparing")
        return run, stale

    def test_an_upload_that_lost_the_run_to_the_preparation_is_refused(self):
        run, stale = self.stale_run()
        result = intake.accept_upload(stale, "late.mca", "", io.BytesIO(b"late"))
        self.assertEqual(result, intake.Rejection("late.mca", "run_not_collecting"))
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_a_late_selection_of_stored_files_is_refused(self):
        run, stale = self.stale_run()
        file_id = StoredTests.file_id(self, self.a_raw, "c.mca")
        accepted, rejected = intake.select_stored(stale, self.editor, [file_id])
        self.assertEqual(accepted, [])
        self.assertEqual([r.reason for r in rejected], ["run_not_collecting"])
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_the_route_answers_409_when_the_run_is_no_longer_collecting(self):
        run = self.make_run(state="preparing")
        response = self.upload(run, [SimpleUploadedFile("late.mca", b"late")])
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(), {"error": "run_not_collecting", "message": mock.ANY}
        )

    def test_an_error_carries_its_message_in_the_run_language(self):
        run = self.make_run(state="review", language="fr")
        response = self.upload(run, [SimpleUploadedFile("late.mca", b"late")])
        body = response.json()
        self.assertEqual(body["error"], "run_not_collecting")
        with translation.override("fr"):
            expected = gettext(REFUSAL_LABELS["run_not_collecting"])
        self.assertNotEqual(expected, REFUSAL_LABELS["run_not_collecting"])
        self.assertEqual(body["message"], expected)

    def test_an_error_without_a_run_follows_the_request_language(self):
        response = self.client.get(
            reverse("api-measurement-documents"),
            {"project": "nope"},
            HTTP_ACCEPT_LANGUAGE="fr",
        )
        with translation.override("fr"):
            expected = gettext(REFUSAL_LABELS["bad_request"])
        self.assertEqual(response.json()["message"], expected)

    def test_rejections_carry_their_label(self):
        run = self.make_run(language="fr")
        response = self.upload(
            run,
            [SimpleUploadedFile("a.mca", b"a"), SimpleUploadedFile("a.mca", b"a")],
        )
        rejected = response.json()["rejected"]
        self.assertEqual([r["reason"] for r in rejected], ["duplicate"])
        with translation.override("fr"):
            expected = gettext(REFUSAL_LABELS["duplicate"])
        self.assertEqual(rejected[0]["label"], expected)

    def test_the_caps_are_decided_under_the_run_lock_not_on_a_stale_count(self):
        run = self.make_run()
        with override_settings(MEASUREMENT_MAX_RUN_FILES=1):
            with mock.patch.object(
                intake,
                "_run_usage",
                side_effect=[(0, 0), (1, 1)],
            ):
                first = intake.accept_upload(run, "a.mca", "", io.BytesIO(b"a"))
                second = intake.accept_upload(run, "b.mca", "", io.BytesIO(b"b"))
        self.assertIsInstance(first, MeasurementItem)
        self.assertEqual(second, intake.Rejection("b.mca", "run_full_files"))


class UploadPacketTests(IntakeCase):
    def packet(self, run, count, prefix="p"):
        files = [
            SimpleUploadedFile(f"{prefix}{n}.mca", f"{prefix} bytes {n}".encode())
            for n in range(count)
        ]
        with CaptureQueriesContext(connection) as queries:
            response = self.upload(run, files)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json(), queries

    def locks(self, queries):
        return [q for q in queries.captured_queries if "FOR UPDATE" in q["sql"]]

    def test_a_packet_reads_the_size_limit_once(self):
        run = self.make_run()
        with mock.patch.object(
            intake, "max_file_bytes", wraps=intake.max_file_bytes
        ) as spy:
            body, _ = self.packet(run, 3)
        self.assertEqual(len(body["accepted"]), 3)
        self.assertEqual(spy.call_count, 1)

    def test_a_packet_locks_the_run_once(self):
        run = self.make_run()
        _, queries = self.packet(run, 3)
        self.assertEqual(len(self.locks(queries)), 1)

    def test_the_query_count_of_a_packet_does_not_grow_with_its_files(self):
        self.packet(self.make_run(), 1)
        small, large = self.make_run(), self.make_run()
        _, few = self.packet(small, 3)
        _, many = self.packet(large, 12)
        self.assertEqual(len(many), len(few))

    def test_the_same_bytes_twice_in_one_packet_keep_the_first(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile("first.mca", b"same"),
                SimpleUploadedFile("second.mca", b"same"),
            ],
        ).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["first.mca"])
        self.assertEqual(
            bare(body["rejected"]), [{"name": "second.mca", "reason": "duplicate"}]
        )
        self.assertEqual(len(os.listdir(staging.run_dir(run.id))), 1)

    def test_a_refused_file_leaves_no_staged_bytes(self):
        run = self.make_run()
        self.upload(run, [SimpleUploadedFile("a.mca", b"same")])
        kept = MeasurementItem.objects.get(run=run)
        self.upload(run, [SimpleUploadedFile("again.mca", b"same")])
        self.assertEqual(
            [n for n in os.listdir(staging.run_dir(run.id))],
            [kept.staged_name],
        )

    def test_run_full_files_falls_on_the_files_past_the_cap_in_order(self):
        run = self.make_run()
        with override_settings(MEASUREMENT_MAX_RUN_FILES=2):
            body = self.upload(
                run,
                [SimpleUploadedFile(f"{n}.mca", f"b{n}".encode()) for n in "abc"],
            ).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["a.mca", "b.mca"])
        self.assertEqual(
            bare(body["rejected"]), [{"name": "c.mca", "reason": "run_full_files"}]
        )
        self.assertEqual(len(os.listdir(staging.run_dir(run.id))), 2)

    def test_a_zip_is_inserted_in_batches_of_the_request_bound(self):
        run = self.make_run()
        archive = zip_bytes([(f"m{n}.mca", f"data {n}".encode()) for n in range(5)])
        with override_settings(MEASUREMENT_MAX_REQUEST_FILES=2):
            with CaptureQueriesContext(connection) as queries:
                body = self.upload(
                    run, [SimpleUploadedFile("pack.zip", archive)]
                ).json()
        self.assertEqual(len(body["accepted"]), 5)
        self.assertEqual(len(self.locks(queries)), 3)

    def test_results_keep_the_order_of_the_packet(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile("a.mca", b"1"),
                SimpleUploadedFile("bad.exe", b"2"),
                SimpleUploadedFile("c.mca", b"3"),
                SimpleUploadedFile("d.mca", b"1"),
            ],
        ).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["a.mca", "c.mca"])
        self.assertEqual(
            bare(body["rejected"]),
            [
                {"name": "bad.exe", "reason": "type_not_allowed"},
                {"name": "d.mca", "reason": "duplicate"},
            ],
        )

    def test_a_staging_failure_in_a_packet_leaves_no_bytes_and_no_item(self):
        run = self.make_run()
        real = intake.staging.store
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk")
            return real(*args, **kwargs)

        with mock.patch.object(intake.staging, "store", side_effect=flaky):
            with self.assertRaises(OSError):
                self.upload(
                    run,
                    [
                        SimpleUploadedFile("a.mca", b"1"),
                        SimpleUploadedFile("b.mca", b"2"),
                    ],
                )
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())
        self.assertEqual(os.listdir(staging.run_dir(run.id)), [])


class RefusedBytesCleanupTests(IntakeCase):
    def failing_once(self):
        real = intake.staging.remove_item
        calls = []

        def remove(run_id, item_id):
            calls.append(item_id)
            if len(calls) == 1:
                raise OSError("busy")
            return real(run_id, item_id)

        return mock.patch.object(intake.staging, "remove_item", side_effect=remove)

    def test_a_failed_removal_of_refused_bytes_keeps_the_kept_items_bytes(self):
        run = self.make_run()
        self.upload(run, [SimpleUploadedFile("a.mca", b"same")])
        with self.failing_once():
            response = self.upload(
                run,
                [
                    SimpleUploadedFile("again.mca", b"same"),
                    SimpleUploadedFile("b.mca", b"new"),
                ],
            )
        self.assertEqual(response.status_code, 200, response.content)
        kept = MeasurementItem.objects.get(run=run, source_name="b.mca")
        self.assertEqual(staging.read(run.id, kept.staged_name), b"new")

    def test_a_failed_removal_in_a_zip_batch_keeps_the_inserted_items_bytes(self):
        run = self.make_run()
        self.upload(run, [SimpleUploadedFile("a.mca", b"same")])
        archive = zip_bytes([("dupe.mca", b"same"), ("ok.mca", b"ok")])
        with self.failing_once():
            results = intake.expand_zip(run, io.BytesIO(archive))
        kept = MeasurementItem.objects.get(run=run, source_name="ok.mca")
        self.assertEqual(staging.read(run.id, kept.staged_name), b"ok")
        self.assertEqual(len(results), 2)

    def test_a_zip_failing_after_a_flush_keeps_inserted_batches_and_drops_the_pending_one(
        self,
    ):
        run = self.make_run()
        archive = zip_bytes([(f"m{n}.mca", f"data {n}".encode()) for n in range(4)])
        real = intake.staging.store
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 4:
                raise OSError("disk")
            return real(*args, **kwargs)

        with override_settings(MEASUREMENT_MAX_REQUEST_FILES=2):
            with mock.patch.object(intake.staging, "store", side_effect=flaky):
                with self.assertRaises(OSError):
                    intake.expand_zip(run, io.BytesIO(archive))
        names = sorted(
            MeasurementItem.objects.filter(run=run).values_list(
                "source_name", flat=True
            )
        )
        self.assertEqual(names, ["m0.mca", "m1.mca"])
        self.assertEqual(len(os.listdir(staging.run_dir(run.id))), 2)


class StagingFailureTests(IntakeCase):
    def test_a_file_that_cannot_be_staged_leaves_no_item_and_the_error_surfaces(self):
        run = self.make_run()
        with mock.patch.object(intake.staging, "store", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                intake.accept_upload(run, "a.mca", "", io.BytesIO(b"1"))
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())


class NameBoundTests(IntakeCase):
    def test_a_long_non_ascii_name_is_staged_within_the_file_system_limit(self):
        run = self.make_run()
        name = "é" * 195 + ".mca"
        response = self.upload(run, [SimpleUploadedFile(name, b"long")])
        self.assertEqual(response.status_code, 200, response.content)
        item = MeasurementItem.objects.get(run=run)
        self.assertLessEqual(len(item.staged_name.encode("utf-8")), 255)
        self.assertTrue(item.staged_name.endswith(".mca"))
        self.assertEqual(staging.read(run.id, item.staged_name), b"long")
        self.assertEqual(item.source_name, name)


class ZipTests(IntakeCase):
    def test_zip_members_are_expanded_with_their_folder(self):
        run = self.make_run()
        archive = zip_bytes(
            [
                ("top.mca", b"one"),
                ("nested/deep/b.0", b"two"),
                ("__MACOSX/nested/._b.0", b"junk"),
                ("../evil/c.mca", b"three"),
                ("empty/", b""),
            ]
        )
        body = self.upload(run, [SimpleUploadedFile("pack.zip", archive)]).json()
        self.assertEqual(len(body["accepted"]), 3, body)
        self.assertEqual([r["reason"] for r in bare(body["rejected"])], ["not_measure"])
        dirs = {
            i.source_name: i.relative_dir
            for i in MeasurementItem.objects.filter(run=run)
        }
        self.assertEqual(dirs, {"top.mca": "", "b.0": "nested/deep", "c.mca": "evil"})
        self.assertFalse(
            [p for p in staging.run_dir(run.id).iterdir() if p.suffix == ".zip"]
        )

    def test_the_limit_is_read_once_for_the_whole_archive(self):
        run = self.make_run()
        archive = zip_bytes([(f"m{n}.mca", f"data {n}".encode()) for n in range(5)])
        with mock.patch.object(
            intake, "max_file_bytes", wraps=intake.max_file_bytes
        ) as spy:
            body = self.upload(run, [SimpleUploadedFile("pack.zip", archive)]).json()
        self.assertEqual(len(body["accepted"]), 5)
        self.assertEqual(spy.call_count, 1)

    def test_the_zip_is_not_kept(self):
        run = self.make_run()
        self.upload(run, [SimpleUploadedFile("pack.zip", zip_bytes([("a.mca", b"1")]))])
        names = [p.name for p in staging.run_dir(run.id).iterdir()]
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].endswith("-a.mca"))

    def test_too_many_entries_refuses_the_whole_zip(self):
        run = self.make_run()
        archive = zip_bytes([(f"f{i}.mca", str(i).encode()) for i in range(4)])
        with override_settings(MEASUREMENT_MAX_RUN_FILES=3):
            response = self.upload(run, [SimpleUploadedFile("p.zip", archive)])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "zip_too_many_entries")
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_a_high_ratio_refuses_the_zip_before_extracting(self):
        run = self.make_run()
        archive = zip_bytes([("bomb.mca", b"\0" * 200_000)])
        with mock.patch.object(intake, "accept_upload") as accept:
            response = self.upload(run, [SimpleUploadedFile("p.zip", archive)])
        self.assertEqual(response.json()["error"], "zip_ratio")
        accept.assert_not_called()

    def test_total_uncompressed_size_refuses_the_zip(self):
        run = self.make_run()
        archive = zip_bytes([("a.mca", os_random(300)), ("b.mca", os_random(300))])
        with override_settings(MEASUREMENT_MAX_RUN_BYTES=500):
            response = self.upload(run, [SimpleUploadedFile("p.zip", archive)])
        self.assertEqual(response.json()["error"], "zip_too_large_uncompressed")

    def test_a_member_over_the_file_limit_is_rejected_alone(self):
        self.set_widget({"maxFilesize": 1})
        run = self.make_run()
        archive = zip_bytes(
            [("big.mca", os_random(1024 * 1024 + 1)), ("ok.mca", os_random(10))]
        )
        body = self.upload(run, [SimpleUploadedFile("p.zip", archive)]).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["ok.mca"])
        self.assertEqual(
            bare(body["rejected"]), [{"name": "big.mca", "reason": "too_large"}]
        )

    def test_a_lying_central_directory_is_caught_while_streaming(self):
        run = self.make_run()
        archive = bytearray(zip_bytes([("a.mca", os_random(5000))]))
        # file_size in the central directory (offset 24 of the record).
        position = archive.rfind(b"PK\x01\x02")
        archive[position + 24 : position + 28] = (10).to_bytes(4, "little")
        response = self.upload(run, [SimpleUploadedFile("p.zip", bytes(archive))])
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            bare(response.json()["rejected"]),
            [{"name": "a.mca", "reason": "unreadable"}],
        )

    def test_one_member_packed_far_beyond_the_ratio_refuses_the_zip_even_when_the_total_is_fine(
        self,
    ):
        run = self.make_run()
        archive = zip_bytes(
            [("bomb.mca", b"\0" * 200_000), ("noise.mca", os_random(200_000))]
        )
        response = self.upload(run, [SimpleUploadedFile("p.zip", archive)])
        self.assertEqual(response.json()["error"], "zip_ratio")
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_an_encrypted_member_is_rejected_alone(self):
        run = self.make_run()
        archive = bytearray(zip_bytes([("locked.mca", b"one"), ("open.mca", b"two")]))
        position = archive.find(b"PK\x01\x02")
        archive[position + 8] |= 0x1
        body = self.upload(run, [SimpleUploadedFile("p.zip", bytes(archive))]).json()
        self.assertEqual([i["name"] for i in body["accepted"]], ["open.mca"])
        self.assertEqual(
            bare(body["rejected"]), [{"name": "locked.mca", "reason": "encrypted"}]
        )

    def test_members_past_the_file_cap_of_the_run_are_rejected_as_run_full_files(self):
        run = self.make_run()
        with override_settings(MEASUREMENT_MAX_RUN_FILES=4):
            self.upload(run, [SimpleUploadedFile("x.mca", b"7")])
            self.upload(run, [SimpleUploadedFile("y.mca", b"8")])
            archive = zip_bytes([("a.mca", b"1"), ("b.mca", b"2"), ("c.mca", b"3")])
            body = self.upload(run, [SimpleUploadedFile("p.zip", archive)]).json()
        self.assertEqual(len(body["accepted"]), 2)
        self.assertEqual(
            {r["reason"] for r in bare(body["rejected"])}, {"run_full_files"}
        )
        self.assertEqual(len(bare(body["rejected"])), 1)

    def test_a_member_stream_refuses_to_outgrow_its_declared_size_or_budget(self):
        over = intake._Member(io.BytesIO(b"x" * 20), 10, {"left": 1000})
        with self.assertRaises(intake.ZipRefused):
            over.read(20)
        budget = intake._Member(io.BytesIO(b"x" * 20), 20, {"left": 5})
        with self.assertRaises(intake.ZipRefused):
            budget.read(20)

    def test_an_unreadable_zip_is_a_code(self):
        run = self.make_run()
        response = self.upload(run, [SimpleUploadedFile("p.zip", b"not a zip")])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "zip_bad_zip")

    def test_a_zip_with_other_files_is_refused(self):
        run = self.make_run()
        body = self.upload(
            run,
            [
                SimpleUploadedFile("p.zip", zip_bytes([("a.mca", b"1")])),
                SimpleUploadedFile("b.mca", b"2"),
            ],
        ).json()
        self.assertEqual(
            bare(body["rejected"]), [{"name": "p.zip", "reason": "zip_alone"}]
        )
        self.assertEqual(len(body["accepted"]), 1)


def os_random(size):
    import os

    return os.urandom(size)


class InsertTests(IntakeCase):
    def new_item(self, run, sha, size=1):
        return MeasurementItem(
            run=run,
            origin="upload",
            source_name="a.mca",
            sha256=sha * 64,
            size=size,
            touched_at=timezone.now(),
        )

    def test_insert_refuses_a_run_at_the_file_cap(self):
        run = self.make_run()
        self.new_item(run, "a").save()
        with override_settings(MEASUREMENT_MAX_RUN_FILES=1):
            reason = intake._insert(run, self.new_item(run, "b"))
        self.assertEqual(reason, "run_full_files")
        self.assertEqual(run.items.count(), 1)

    def test_insert_refuses_an_item_over_the_byte_cap(self):
        run = self.make_run()
        self.new_item(run, "a", size=5).save()
        with override_settings(MEASUREMENT_MAX_RUN_BYTES=10):
            reason = intake._insert(run, self.new_item(run, "b", size=6))
        self.assertEqual(reason, "run_full_bytes")
        self.assertEqual(run.items.count(), 1)

    def test_insert_reports_a_duplicate_and_keeps_the_first_row(self):
        run = self.make_run()
        first = self.new_item(run, "a")
        first.save()
        reason = intake._insert(run, self.new_item(run, "a"))
        self.assertEqual(reason, "duplicate")
        self.assertEqual(list(run.items.values_list("pk", flat=True)), [first.pk])

    def test_accept_upload_returns_the_staging_refusal(self):
        run = self.make_run()
        result = intake.accept_upload(run, "tool.exe", "", io.BytesIO(b"abc"))
        self.assertEqual(result, intake.Rejection("tool.exe", "type_not_allowed"))
        self.assertEqual(run.items.count(), 0)


class StoredTests(IntakeCase):
    def file_id(self, analysis, name):
        for card in self.cards().values():
            for stored in card.files:
                if stored.name == name and card.id == str(analysis.pk):
                    return stored.file_id

    def test_lists_raw_files_without_twin_grouped_by_format(self):
        run = self.make_run()
        body = self.client.get(self.url("stored", run)).json()
        found = {f["format"]: [x["name"] for x in f["files"]] for f in body["formats"]}
        self.assertEqual(found, {"mca": ["c.mca"]})
        self.assertEqual([f["label"] for f in body["formats"]], [".MCA"])

    def test_selects_a_stored_raw_file(self):
        run = self.make_run()
        file_id = self.file_id(self.a_raw, "c.mca")
        response = self.client.post(
            self.url("stored", run),
            json.dumps({"file_ids": [file_id]}),
            content_type="application/json",
        )
        body = response.json()
        self.assertEqual(len(body["accepted"]), 1, body)
        item = MeasurementItem.objects.get(run=run)
        self.assertEqual(item.origin, "stored")
        self.assertEqual(str(item.source_file_id), file_id)
        self.assertEqual(str(item.source_analysis_id), str(self.a_raw.pk))
        self.assertEqual(item.sha256, hashlib.sha256(b"raw").hexdigest())
        again = self.client.post(
            self.url("stored", run),
            json.dumps({"file_ids": [file_id]}),
            content_type="application/json",
        ).json()
        self.assertEqual(bare(again["rejected"])[0]["reason"], "duplicate")

    def test_refuses_a_file_of_another_document_or_with_a_twin(self):
        elsewhere = self.new_resource("analysis", "Elsewhere")
        foreign = self.stored_file(elsewhere, "z.mca", b"z")
        twin = self.file_id(self.a_link, "a.mca")
        run = self.make_run()
        body = self.client.post(
            self.url("stored", run),
            json.dumps({"file_ids": [foreign, twin, str(uuid.uuid4())]}),
            content_type="application/json",
        ).json()
        self.assertEqual(body["accepted"], [])
        self.assertEqual(
            {r["reason"] for r in bare(body["rejected"])}, {"not_in_document"}
        )
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def select(self, run, file_id):
        return intake.select_stored(run, self.editor, [file_id])

    def test_a_stored_file_over_the_limit_is_refused_before_it_is_hashed(self):
        run = self.make_run()
        file_id = self.file_id(self.a_raw, "c.mca")
        with override_settings(MEASUREMENT_DEFAULT_MAX_FILE_MB=0.000002):
            with mock.patch.object(intake.catalogue, "stored_sha256") as hashing:
                accepted, rejected = self.select(run, file_id)
        self.assertEqual(accepted, [])
        self.assertEqual([r.reason for r in rejected], ["too_large"])
        hashing.assert_not_called()
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_stored_files_count_against_the_bytes_of_the_run(self):
        run = self.make_run()
        file_id = self.file_id(self.a_raw, "c.mca")
        with override_settings(MEASUREMENT_MAX_RUN_BYTES=2):
            with mock.patch.object(intake.catalogue, "stored_sha256") as hashing:
                accepted, rejected = self.select(run, file_id)
        self.assertEqual([r.reason for r in rejected], ["run_full_bytes"])
        hashing.assert_not_called()

    def test_a_stored_file_that_grew_after_selection_fails_its_item(self):
        run = self.make_run()
        file_id = self.file_id(self.a_raw, "c.mca")
        accepted, _ = self.select(run, file_id)
        self.assertEqual(len(accepted), 1)
        MeasurementRun.objects.filter(pk=run.pk).update(state="preparing")
        run.refresh_from_db()
        with override_settings(MEASUREMENT_DEFAULT_MAX_FILE_MB=0.000002):
            prepare.prepare_run(run)
        item = MeasurementItem.objects.get(run=run)
        self.assertEqual((item.state, item.error), ("failed", "stored_too_large"))

    def test_a_file_of_a_retired_analysis_is_refused_as_not_editable(self):
        self.stored_file(self.a_retired, "r.mca", b"raw")
        file_id = self.file_id(self.a_retired, "r.mca")
        run = self.make_run()
        accepted, rejected = self.select(run, file_id)
        self.assertEqual(accepted, [])
        self.assertEqual(
            [(r.name, r.reason) for r in rejected], [("r.mca", "not_editable")]
        )

    def test_a_file_whose_bytes_are_gone_is_refused_as_missing(self):
        file_id = self.file_id(self.a_raw, "c.mca")
        row = models.File.objects.get(pk=file_id)
        row.path.storage.delete(row.path.name)
        accepted, rejected = self.select(self.make_run(), file_id)
        self.assertEqual(accepted, [])
        self.assertEqual([(r.name, r.reason) for r in rejected], [("c.mca", "missing")])

    def test_a_file_that_can_be_sized_but_not_read_is_refused_as_missing(self):
        file_id = self.file_id(self.a_raw, "c.mca")
        row = models.File.objects.get(pk=file_id)
        path = row.path.path
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        run = self.make_run()
        accepted, rejected = self.select(run, file_id)
        self.assertEqual(accepted, [])
        self.assertEqual([r.reason for r in rejected], ["missing"])
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_bad_body(self):
        run = self.make_run()
        response = self.client.post(
            self.url("stored", run),
            json.dumps({"file_ids": ["x"]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


class PrepareTests(IntakeCase):
    def test_prepare_enqueues_the_task_after_commit(self):
        run = self.make_run()
        MeasurementItem.objects.create(
            run=run, origin="upload", source_name="a.0", sha256="a" * 64, size=1
        )
        with mock.patch.object(intake, "current_app") as app:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url("prepare", run))
            self.assertEqual(response.status_code, 202)
            app.send_task.assert_called_once_with(
                "manuspectrum.measurement_prepare", args=[str(run.id)]
            )
            again = self.client.post(self.url("prepare", run))
            self.assertEqual(again.status_code, 200)
            app.send_task.assert_called_once()
        run.refresh_from_db()
        self.assertEqual(run.state, "preparing")

    def test_prepare_needs_files_and_a_collecting_run(self):
        empty = self.make_run()
        self.assertEqual(self.client.post(self.url("prepare", empty)).status_code, 409)
        written = self.make_run(state="written")
        self.assertEqual(
            self.client.post(self.url("prepare", written)).status_code, 409
        )


class RouteEdgeTests(IntakeCase):
    def other_user(self, name="route_other"):
        user = User.objects.create_user(name, password="pw")
        user.groups.add(Group.objects.get(name="Resource Editor"))
        return user

    def post_json(self, url, payload):
        return self.client.post(
            url, json.dumps(payload), content_type="application/json"
        )

    def test_a_create_body_that_is_not_an_object_is_a_bad_request(self):
        response = self.client.post(
            reverse("api-measurement-run-create"),
            "[1]",
            content_type="application/json",
        )
        self.assertEqual(
            (response.status_code, response.json()["error"]), (400, "bad_request")
        )
        self.assertFalse(MeasurementRun.objects.exists())

    def test_a_create_body_nested_beyond_the_parser_is_a_bad_request(self):
        response = self.client.post(
            reverse("api-measurement-run-create"),
            "[" * 100000,
            content_type="application/json",
        )
        self.assertEqual(
            (response.status_code, response.json()["error"]), (400, "bad_request")
        )
        self.assertFalse(MeasurementRun.objects.exists())

    def test_an_empty_run_moved_to_a_document_without_editable_analysis_is_refused(
        self,
    ):
        run = self.make_run()
        empty = self.new_resource("document", "Document with no analysis")
        response, _ = self.create_run(
            workflow_id=str(run.id), document_id=str(empty.pk)
        )
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (422, "no_editable_analysis"),
        )
        run.refresh_from_db()
        self.assertEqual(run.document_id, self.document.pk)

    def test_the_status_is_left_out_when_the_document_became_unreadable(self):
        run = self.make_run()
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.document)
        response = self.client.get(self.url("run", run), {"with": "status"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["document_status"])

    def test_a_length_that_is_not_a_number_carries_no_file(self):
        run = self.make_run()
        response = self.upload(
            run, [SimpleUploadedFile("a.mca", b"1")], CONTENT_LENGTH="many"
        )
        self.assertEqual(
            (response.status_code, response.json()["error"]), (400, "no_files")
        )
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_a_request_without_files_is_a_bad_request(self):
        run = self.make_run()
        response = self.client.post(self.url("files", run), {})
        self.assertEqual(
            (response.status_code, response.json()["error"]), (400, "no_files")
        )

    def test_paths_must_match_the_files(self):
        run = self.make_run()
        response = self.upload(
            run,
            [SimpleUploadedFile("a.mca", b"1"), SimpleUploadedFile("b.mca", b"2")],
            paths=["only/one"],
        )
        self.assertEqual(
            (response.status_code, response.json()["error"]), (400, "paths_mismatch")
        )
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def stale(self, run):
        """The run as a request read it, ``collecting``, while the row has moved on."""
        seen = MeasurementRun.objects.get(pk=run.pk)
        MeasurementRun.objects.filter(pk=run.pk).update(state="preparing")
        return mock.patch.object(views.RunBase, "own_run", return_value=seen)

    def test_an_upload_that_lost_the_run_meanwhile_is_a_409(self):
        run = self.make_run()
        with self.stale(run):
            response = self.upload(run, [SimpleUploadedFile("a.mca", b"1")])
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (409, "run_not_collecting"),
        )
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_a_selection_that_lost_the_run_meanwhile_is_a_409(self):
        run = self.make_run()
        file_id = StoredTests.file_id(self, self.a_raw, "c.mca")
        with self.stale(run):
            response = self.post_json(self.url("stored", run), {"file_ids": [file_id]})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (409, "run_not_collecting"),
        )
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_a_selection_on_a_run_past_collecting_is_a_409(self):
        run = self.make_run(state="review")
        file_id = StoredTests.file_id(self, self.a_raw, "c.mca")
        response = self.post_json(self.url("stored", run), {"file_ids": [file_id]})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (409, "run_not_collecting"),
        )

    def test_the_stored_and_prepare_routes_of_another_users_run_are_bodyless_404s(self):
        run = self.make_run(user=self.other_user())
        file_id = StoredTests.file_id(self, self.a_raw, "c.mca")
        for response in (
            self.client.get(self.url("stored", run)),
            self.post_json(self.url("stored", run), {"file_ids": [file_id]}),
            self.client.post(self.url("prepare", run)),
        ):
            self.assertEqual((response.status_code, response.content), (404, b""))
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())
        run.refresh_from_db()
        self.assertEqual(run.state, "collecting")

    def test_a_retry_is_refused_outside_review_and_written(self):
        run = self.make_run()
        response = self.client.post(self.url("retry", run))
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (409, "run_not_retryable"),
        )

    def test_the_undo_of_an_undone_run_is_a_no_op(self):
        run = self.make_run(state="undone")
        response = self.client.post(self.url("undo", run))
        self.assertEqual(
            (response.status_code, response.json()), (200, {"state": "undone"})
        )


class ConcurrentIntakeTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.user = User.objects.create_user("editor-race", password="x")
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.user,
            document_id=uuid.uuid4(),
            language="en",
        )
        self._media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._media, True)
        media = override_settings(MEDIA_ROOT=self._media)
        media.enable()
        self.addCleanup(media.disable)

    def race(self, count, **limits):
        """Run *count* uploads of different bytes at once; each reads the run's usage and waits for the others first."""
        meeting = threading.Barrier(count)
        real = intake._run_usage

        def usage(run):
            found = real(run)
            try:
                meeting.wait(timeout=1.5)
            except threading.BrokenBarrierError:
                pass
            return found

        def go(number):
            try:
                return intake.accept_upload(
                    self.run,
                    f"m{number}.mca",
                    "",
                    io.BytesIO(f"bytes {number}".encode()),
                )
            finally:
                connection.close()

        with override_settings(**limits):
            with mock.patch.object(intake, "_run_usage", usage):
                with ThreadPoolExecutor(max_workers=count) as pool:
                    return list(pool.map(go, range(count)))

    def test_parallel_uploads_cannot_exceed_the_file_cap(self):
        results = self.race(3, MEASUREMENT_MAX_RUN_FILES=2)
        accepted = [r for r in results if isinstance(r, MeasurementItem)]
        self.assertEqual(len(accepted), 2, results)
        self.assertEqual(MeasurementItem.objects.filter(run=self.run).count(), 2)
        self.assertEqual(
            [r.reason for r in results if isinstance(r, intake.Rejection)],
            ["run_full_files"],
        )

    def test_parallel_uploads_cannot_exceed_the_byte_cap(self):
        results = self.race(2, MEASUREMENT_MAX_RUN_BYTES=10)
        accepted = [r for r in results if isinstance(r, MeasurementItem)]
        self.assertEqual(len(accepted), 1, results)
        self.assertEqual(
            [r.reason for r in results if isinstance(r, intake.Rejection)],
            ["run_full_bytes"],
        )
        self.assertLessEqual(
            MeasurementItem.objects.filter(run=self.run).aggregate(s=Sum("size"))["s"],
            10,
        )

    def test_parallel_packets_with_the_same_bytes_accept_it_once(self):
        meeting = threading.Barrier(2)

        def go(number):
            try:
                item = intake.stage_upload(
                    self.run,
                    f"m{number}.mca",
                    "",
                    io.BytesIO(b"same bytes"),
                    limit=1 << 20,
                )
                try:
                    meeting.wait(timeout=2)
                except threading.BrokenBarrierError:
                    pass
                return intake.insert_staged(self.run, [item])[0]
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(go, range(2)))
        self.assertEqual(
            len([r for r in results if isinstance(r, MeasurementItem)]), 1, results
        )
        self.assertEqual(
            [r.reason for r in results if isinstance(r, intake.Rejection)],
            ["duplicate"],
        )
        self.assertEqual(len(os.listdir(staging.run_dir(self.run.id))), 1)


class RunFilesListTests(IntakeCase):
    def test_lists_the_uploads_of_the_run_by_name_in_any_state(self):
        run = self.make_run()
        self.upload(
            run,
            [SimpleUploadedFile("b.mca", b"bb"), SimpleUploadedFile("a.mca", b"aa")],
        )
        MeasurementItem.objects.filter(run=run, source_name="b.mca").update(
            state="prepared"
        )
        file_id = StoredTests.file_id(self, self.a_raw, "c.mca")
        self.client.post(
            self.url("stored", run),
            json.dumps({"file_ids": [file_id]}),
            content_type="application/json",
        )
        body = self.client.get(self.url("files", run)).json()
        self.assertEqual(
            [(i["name"], i["state"]) for i in body["items"]],
            [("a.mca", "queued"), ("b.mca", "prepared")],
        )

    def test_another_users_run_is_a_bodyless_404(self):
        other = User.objects.create_user("other_list", password="pw")
        run = self.make_run(user=other)
        response = self.client.get(self.url("files", run))
        self.assertEqual((response.status_code, response.content), (404, b""))


class RunRemoveTests(IntakeCase):
    def remove(self, run, body):
        return self.client.post(
            self.url("remove", run), json.dumps(body), content_type="application/json"
        )

    def test_removing_an_upload_by_item_id_drops_the_row_and_the_staged_bytes(self):
        run = self.make_run()
        self.upload(run, [SimpleUploadedFile("a.mca", b"aa")])
        item = MeasurementItem.objects.get(run=run)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.remove(run, {"item_ids": [str(item.id)]})
        self.assertEqual(response.json(), {"removed": 1})
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())
        with self.assertRaises(FileNotFoundError):
            staging.read(run.id, item.staged_name)
        again = self.upload(run, [SimpleUploadedFile("a.mca", b"aa")]).json()
        self.assertEqual(len(again["accepted"]), 1, again)

    def test_removing_a_stored_file_by_file_id_unselects_it(self):
        run = self.make_run()
        file_id = StoredTests.file_id(self, self.a_raw, "c.mca")
        self.client.post(
            self.url("stored", run),
            json.dumps({"file_ids": [file_id]}),
            content_type="application/json",
        )
        response = self.remove(run, {"file_ids": [file_id]})
        self.assertEqual(response.json(), {"removed": 1})
        listed = self.client.get(self.url("stored", run)).json()
        self.assertEqual(
            [f["selected"] for g in listed["formats"] for f in g["files"]], [False]
        )

    def test_unknown_ids_count_as_zero(self):
        run = self.make_run()
        response = self.remove(
            run, {"item_ids": [str(uuid.uuid4())], "file_ids": [str(uuid.uuid4())]}
        )
        self.assertEqual(response.json(), {"removed": 0})

    def test_a_run_past_collecting_is_a_409(self):
        run = self.make_run(state="preparing")
        response = self.remove(run, {"item_ids": [str(uuid.uuid4())]})
        self.assertEqual(
            (response.status_code, response.json()),
            (409, {"error": "run_not_collecting", "message": mock.ANY}),
        )

    def test_a_missing_list_or_a_malformed_uuid_is_a_400(self):
        run = self.make_run()
        for body in ({}, {"item_ids": ["x"]}, {"file_ids": "nope"}, {"item_ids": 3}):
            with self.subTest(body=body):
                response = self.remove(run, body)
                self.assertEqual(
                    (response.status_code, response.json()),
                    (400, {"error": "bad_request", "message": mock.ANY}),
                )
        bad = self.client.post(
            self.url("remove", run), "[1]", content_type="application/json"
        )
        self.assertEqual(bad.status_code, 400)

    def test_another_users_run_is_a_bodyless_404(self):
        other = User.objects.create_user("other_rm", password="pw")
        run = self.make_run(user=other)
        response = self.remove(run, {"item_ids": [str(uuid.uuid4())]})
        self.assertEqual((response.status_code, response.content), (404, b""))


class RunLimitsTests(IntakeCase):
    def test_the_limits_come_from_the_settings_and_the_widget(self):
        run = self.make_run()
        body = self.client.get(self.url("run", run), {"with": "limits"}).json()
        self.assertEqual(
            body["limits"],
            {
                "request_files": 50,
                "request_bytes": 26214400,
                "zip_bytes": 104857600,
                "file_bytes": 10485760,
                "run_files": 500,
                "run_bytes": 524288000,
                "used_files": 0,
                "used_bytes": 0,
            },
        )
        self.set_widget({"maxFilesize": 4})
        body = self.client.get(self.url("run", run), {"with": "limits"}).json()
        self.assertEqual(body["limits"]["file_bytes"], 4194304)

    def test_the_limits_report_what_the_run_holds(self):
        run = self.make_run()
        self.upload(
            run,
            [SimpleUploadedFile("a.mca", b"abc"), SimpleUploadedFile("b.mca", b"de")],
        )
        body = self.client.get(self.url("run", run), {"with": "limits"}).json()
        self.assertEqual(
            (body["limits"]["used_files"], body["limits"]["used_bytes"]), (2, 5)
        )

    def test_settings_changes_are_reported(self):
        run = self.make_run()
        with override_settings(MEASUREMENT_MAX_RUN_FILES=7):
            body = self.client.get(self.url("run", run), {"with": "limits"}).json()
        self.assertEqual(body["limits"]["run_files"], 7)

    def test_with_is_a_comma_list(self):
        run = self.make_run()
        both = self.client.get(self.url("run", run), {"with": "status,limits"}).json()
        self.assertIn("limits", both)
        self.assertIn("document_status", both)
        plain = self.client.get(self.url("run", run)).json()
        self.assertNotIn("limits", plain)
        self.assertNotIn("document_status", plain)
        only = self.client.get(self.url("run", run), {"with": "status"}).json()
        self.assertNotIn("limits", only)

    def test_the_undo_report_is_computed_once_per_call(self):
        run = self.make_run(state="undone")
        with mock.patch.object(
            views.undo,
            "report",
            return_value={
                "removed": 0,
                "already_gone": 0,
                "kept_modified": [],
                "not_editable": [],
                "failed": 0,
            },
        ) as report:
            body = self.client.get(self.url("run", run)).json()
        self.assertEqual(report.call_count, 1)
        self.assertIn("report", body)


class DocumentPayloadTests(IntakeCase):
    def test_the_status_names_its_document(self):
        url = reverse("api-measurement-document-status", args=[self.document.pk])
        body = self.client.get(url).json()
        self.assertEqual(
            body["document"],
            {"id": str(self.document.pk), "name": "Catalogue manuscript"},
        )
        self.assertIn("document_status", body)

    def make_documents(self, names):
        for name in names:
            document = self.new_resource("document", name)
            analysis = self.new_resource("analysis", f"An {name}")
            self.tile(analysis, "component_observed", self.refs(document))

    def test_the_picker_ignores_accents_and_case(self):
        self.make_documents(["Évêque de Paris"])
        url = reverse("api-measurement-documents")
        found = self.client.get(url, {"q": "eveque"}).json()["documents"]
        self.assertEqual([d["name"] for d in found], ["Évêque de Paris"])
        found = self.client.get(url, {"q": "ÉVÊQUE"}).json()["documents"]
        self.assertEqual(len(found), 1)

    def test_the_picker_says_when_there_are_more(self):
        self.make_documents(["Zdoc 1", "Zdoc 2", "Zdoc 3"])
        url = reverse("api-measurement-documents")
        with mock.patch.object(views.catalogue, "EDITABLE_DOCUMENTS_LIMIT", 2):
            body = self.client.get(url, {"q": "zdoc"}).json()
        self.assertEqual((len(body["documents"]), body["more"]), (2, True))
        with mock.patch.object(views.catalogue, "EDITABLE_DOCUMENTS_LIMIT", 3):
            body = self.client.get(url, {"q": "zdoc"}).json()
        self.assertEqual((len(body["documents"]), body["more"]), (3, False))


class ConcurrentRemoveTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.user = User.objects.create_user("editor-remove-race", password="x")
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(), user=self.user, document_id=uuid.uuid4(), language="en"
        )
        self._media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._media, True)
        media = override_settings(MEDIA_ROOT=self._media)
        media.enable()
        self.addCleanup(media.disable)

    def test_preparation_waits_for_a_removal_that_holds_the_run_lock(self):
        items = [
            intake.accept_upload(
                self.run, f"m{n}.mca", "", io.BytesIO(f"b{n}".encode())
            )
            for n in range(3)
        ]
        paused, release = threading.Event(), threading.Event()
        real_q = intake.Q

        def pausing_q(*args, **kwargs):
            paused.set()
            release.wait(timeout=10)
            return real_q(*args, **kwargs)

        def remove():
            try:
                with mock.patch.object(intake, "Q", pausing_q):
                    return intake.remove_items(self.run, item_ids=[items[0].id])
            finally:
                connection.close()

        def prepare_now():
            try:
                with mock.patch.object(intake.current_app, "send_task"):
                    return intake.start_preparation(self.run)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            removal = pool.submit(remove)
            self.assertTrue(paused.wait(timeout=10))
            preparation = pool.submit(prepare_now)
            done, _ = wait([preparation], timeout=1)
            blocked = not done
            release.set()
            removed, started = removal.result(), preparation.result()
        self.assertTrue(blocked, "start_preparation did not wait for the run lock")
        self.assertEqual((removed, started), (1, "started"))
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "preparing")
        rows = MeasurementItem.objects.filter(run=self.run)
        self.assertEqual(rows.count(), 2)
        for row in rows:
            self.assertTrue(staging.read(self.run.id, row.staged_name))

    def test_a_failing_byte_cleanup_does_not_undo_a_committed_removal(self):
        item = intake.accept_upload(self.run, "m.mca", "", io.BytesIO(b"b"))
        with mock.patch.object(
            intake.staging, "remove_item", side_effect=PermissionError("denied")
        ):
            removed = intake.remove_items(self.run, item_ids=[item.id])
        self.assertEqual(removed, 1)
        self.assertFalse(MeasurementItem.objects.filter(pk=item.pk).exists())


class AnyDocumentPickerTests(IntakeCase):
    def bare_document(self, name="Bare manuscript"):
        return self.new_resource("document", name)

    def listed(self, **query):
        return self.client.get(reverse("api-measurement-documents"), query)

    def test_the_default_list_omits_a_document_without_analysis(self):
        bare = self.bare_document()
        ids = {d["id"] for d in self.listed().json()["documents"]}
        self.assertNotIn(str(bare.pk), ids)
        self.assertIn(str(self.document.pk), ids)

    def test_holding_any_lists_it_too_with_the_same_shape(self):
        bare = self.bare_document()
        body = self.listed(holding="any").json()
        found = {d["id"]: d["name"] for d in body["documents"]}
        self.assertEqual(found[str(bare.pk)], "Bare manuscript")
        self.assertIn(str(self.document.pk), found)
        self.assertEqual(set(body), {"documents", "more"})
        self.assertEqual(set(body["documents"][0]), {"id", "name"})

    def test_holding_editable_is_the_default(self):
        bare = self.bare_document()
        ids = {d["id"] for d in self.listed(holding="editable").json()["documents"]}
        self.assertNotIn(str(bare.pk), ids)

    def test_any_other_value_is_a_400(self):
        self.assertEqual(self.listed(holding="all").status_code, 400)

    def test_any_keeps_the_name_filter_the_cap_and_the_order(self):
        for name in ("Ydoc 1", "Ydoc 2", "Ydoc 3"):
            self.bare_document(name)
        with mock.patch.object(views.catalogue, "EDITABLE_DOCUMENTS_LIMIT", 2):
            body = self.listed(holding="any", q="ydoc").json()
        self.assertEqual(
            ([d["name"] for d in body["documents"]], body["more"]),
            (["Ydoc 1", "Ydoc 2"], True),
        )

    def test_any_lists_only_the_documents_the_user_reads(self):
        hidden = self.bare_document("Hidden manuscript")
        with mock.patch.object(
            catalogue_module,
            "user_can_read_resource",
            side_effect=lambda user, resource=None, **kw: resource.pk != hidden.pk,
        ):
            ids = {d["id"] for d in self.listed(holding="any").json()["documents"]}
        self.assertNotIn(str(hidden.pk), ids)
        self.assertIn(str(self.document.pk), ids)
