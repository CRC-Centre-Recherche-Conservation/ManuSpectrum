"""The analyses campaign calls Arches' Image Service Manager view from a task.

Usage:
    python manage.py test tests.test_analysis_manifests --settings=ms82_test_settings --noinput
"""

import os
import shutil
import tempfile
import uuid
from unittest import mock

import requests
from django.contrib.auth.models import Group, User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from arches.app.models import models

from manuspectrum.analysis_batches import manifests
from manuspectrum.measurement_files import staging
from manuspectrum.measurement_files.writer import Refused
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from manuspectrum.views import manifest_manager

PUBLIC = "https://manuspectrum.test/"
HOST = "manuspectrum.test"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
INFO = {"width": 640, "height": 480}


def answer(payload):
    response = mock.Mock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


class ManifestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.editor = User.objects.create_user("manifest-editor")
        cls.editor.groups.add(Group.objects.get(name="Resource Editor"))
        cls.guest = User.objects.create_user("manifest-guest")
        cls.guest.groups.add(Group.objects.get(name="Guest"))

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        override = override_settings(
            MEDIA_ROOT=self.media_root,
            PUBLIC_SERVER_ADDRESS=PUBLIC,
            ALLOWED_HOSTS=[HOST],
            SECURE_PROXY_SSL_HEADER=None,
        )
        override.enable()
        self.addCleanup(override.disable)
        patcher = mock.patch.object(
            manifest_manager.requests, "get", return_value=answer(INFO)
        )
        self.get = patcher.start()
        self.addCleanup(patcher.stop)

    def run_of(self, user=None):
        return MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=user or self.editor,
            document_id=uuid.uuid4(),
            language="en",
            kind="analyses",
        )

    def item(self, run, name="X05-2 Ca K.tif"):
        item_id = uuid.uuid4()
        stored = staging.store(run.id, item_id, PNG, name)
        return MeasurementItem.objects.create(
            id=item_id,
            run=run,
            origin="upload",
            source_name=name,
            sha256=item_id.hex * 2,
            size=len(PNG),
            staged_name=stored,
            nature="image",
        )

    def uploaded(self):
        folder = os.path.join(self.media_root, "uploadedfiles")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


class CreateTests(ManifestCase):
    def test_the_manifest_and_its_canvases_name_the_public_address(self):
        run = self.run_of()

        manifest = manifests.create(run, "Campaign", self.item(run))

        self.assertTrue(manifest.manifest["@id"].startswith(f"{PUBLIC}manifest/"))
        (canvas,) = manifest.manifest["sequences"][0]["canvases"]
        service = canvas["images"][0]["resource"]["service"]["@id"]
        self.assertTrue(service.startswith(f"{PUBLIC}iiifserver/iiif/2/"))

    def test_the_address_is_the_public_one_whatever_the_proxy_setting(self):
        run = self.run_of()
        with override_settings(
            PUBLIC_SERVER_ADDRESS="http://dev.example:8000/",
            ALLOWED_HOSTS=["dev.example"],
            SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        ):
            manifest = manifests.create(run, "Campaign", self.item(run))

        self.assertTrue(
            manifest.manifest["@id"].startswith("http://dev.example:8000/manifest/")
        )

    def test_the_manifest_carries_the_transaction_of_the_run(self):
        run = self.run_of()

        manifest = manifests.create(run, "Campaign", self.item(run))

        self.assertEqual(manifest.transactionid, run.transaction_id)
        self.assertEqual(manifest.label, "Campaign")

    def test_the_canvas_label_is_the_stem_of_the_staged_name(self):
        run = self.run_of()

        manifest = manifests.create(run, "Campaign", self.item(run, "X05-2 Ca K.tif"))

        (canvas,) = manifest.manifest["sequences"][0]["canvases"]
        self.assertEqual(canvas["label"], "X05-2 Ca K")

    def test_the_bytes_are_copied_not_moved(self):
        run = self.run_of()
        item = self.item(run)

        manifests.create(run, "Campaign", item)

        self.assertEqual(staging.read(run.id, item.staged_name), PNG)
        self.assertEqual(self.uploaded(), ["X05-2_Ca_K.tif"])

    def test_the_info_json_read_has_a_timeout(self):
        run = self.run_of()

        manifests.create(run, "Campaign", self.item(run))

        (call,) = self.get.call_args_list
        self.assertIsNotNone(call.kwargs.get("timeout"))

    def test_a_user_outside_the_groups_gets_nothing_created(self):
        run = self.run_of(self.guest)

        with self.assertRaises(Refused) as caught:
            manifests.create(run, "Campaign", self.item(run))

        self.assertEqual(caught.exception.code, "not_permitted")
        self.assertFalse(models.IIIFManifest.objects.exists())
        self.assertFalse(models.File.objects.exists())
        self.assertEqual(self.uploaded(), [])

    def test_a_failed_info_json_leaves_no_file_row_and_no_bytes(self):
        run = self.run_of()
        self.get.side_effect = requests.ConnectionError("down")

        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(Refused) as caught:
                manifests.create(run, "Campaign", self.item(run))

        self.assertEqual(caught.exception.code, "image_service")
        self.assertFalse(models.IIIFManifest.objects.exists())
        self.assertFalse(models.File.objects.exists())
        self.assertEqual(self.uploaded(), [])

    def test_a_failure_spares_a_file_stored_meanwhile_under_the_same_prefix(self):
        run = self.run_of()
        meanwhile = []

        def failing(url, **kwargs):
            meanwhile.append(
                models.File.objects.create(
                    path=ContentFile(b"another", name="X05-2_Ca_K_other.tif")
                )
            )
            raise requests.ConnectionError("down")

        self.get.side_effect = failing

        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(Refused):
                manifests.create(run, "Campaign", self.item(run))

        self.assertEqual(
            list(models.File.objects.values_list("pk", flat=True)),
            [meanwhile[0].pk],
        )
        self.assertEqual(self.uploaded(), ["X05-2_Ca_K_other.tif"])

    def test_the_stored_name_is_given_before_the_info_json_is_read(self):
        run = self.run_of()
        names = []
        self.get.side_effect = lambda url, **kwargs: (
            self.assertEqual(names, ["X05-2_Ca_K.tif"]) or answer(INFO)
        )

        manifests.create(run, "Campaign", self.item(run), names.append)

        self.assertEqual(names, ["X05-2_Ca_K.tif"])

    def test_a_failure_spares_a_file_that_was_there_before(self):
        run = self.run_of()
        kept = models.File.objects.create(
            path=ContentFile(b"earlier", name="X05-2_Ca_K.tif")
        )
        self.get.side_effect = requests.ConnectionError("down")

        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(Refused):
                manifests.create(run, "Campaign", self.item(run))

        self.assertTrue(models.File.objects.filter(pk=kept.pk).exists())
        self.assertEqual(len(self.uploaded()), 1)

    def test_a_format_the_view_skips_is_refused_and_leaves_nothing(self):
        run = self.run_of()

        with self.assertRaises(Refused) as caught:
            manifests.create(run, "Campaign", self.item(run, "map.bmp"))

        self.assertEqual(caught.exception.code, "image_format")
        self.assertFalse(models.IIIFManifest.objects.exists())
        self.assertEqual(self.uploaded(), [])


class AddTests(ManifestCase):
    def test_a_second_image_becomes_a_second_canvas_of_the_same_manifest(self):
        run = self.run_of()
        manifest = manifests.create(run, "Campaign", self.item(run, "a.tif"))

        added = manifests.add(run, manifest, self.item(run, "b.tif"))

        self.assertEqual(added.pk, manifest.pk)
        labels = [c["label"] for c in added.manifest["sequences"][0]["canvases"]]
        self.assertEqual(labels, ["a", "b"])
        self.assertEqual(added.transactionid, run.transaction_id)
        self.assertEqual(models.IIIFManifest.objects.count(), 1)

    def test_a_failed_info_json_keeps_the_manifest_as_it_was(self):
        run = self.run_of()
        manifest = manifests.create(run, "Campaign", self.item(run, "a.tif"))
        self.get.side_effect = requests.ConnectionError("down")

        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(Refused):
                manifests.add(run, manifest, self.item(run, "b.tif"))

        manifest.refresh_from_db()
        self.assertEqual(len(manifest.manifest["sequences"][0]["canvases"]), 1)
        self.assertEqual(models.File.objects.count(), 1)
        self.assertEqual(self.uploaded(), ["a.tif"])

    def test_a_format_the_view_skips_is_refused_not_ignored(self):
        run = self.run_of()
        manifest = manifests.create(run, "Campaign", self.item(run, "a.tif"))

        with self.assertRaises(Refused) as caught:
            manifests.add(run, manifest, self.item(run, "b.bmp"))

        self.assertEqual(caught.exception.code, "image_format")
        self.assertEqual(self.uploaded(), ["a.tif"])


class FilesAndRemoveTests(ManifestCase):
    def two_images(self):
        run = self.run_of()
        manifest = manifests.create(run, "Campaign", self.item(run, "a.tif"))
        return run, manifests.add(run, manifest, self.item(run, "b.tif"))

    def test_files_of_names_the_file_row_of_each_canvas(self):
        _, manifest = self.two_images()

        found = manifests.files_of(manifest)

        self.assertEqual(
            sorted(os.path.basename(f.path.name) for f in found), ["a.tif", "b.tif"]
        )

    def test_remove_deletes_the_manifest_the_file_rows_and_the_bytes(self):
        _, manifest = self.two_images()

        with self.captureOnCommitCallbacks(execute=True):
            outcome = manifests.remove(manifest)

        self.assertEqual(outcome, "removed")
        self.assertFalse(models.IIIFManifest.objects.exists())
        self.assertFalse(models.File.objects.exists())
        self.assertEqual(self.uploaded(), [])

    def test_a_canvas_that_carries_an_annotation_keeps_everything(self):
        _, manifest = self.two_images()
        service = manifest.manifest["sequences"][0]["canvases"][0]["images"][0][
            "resource"
        ]["service"]["@id"]

        with mock.patch.object(
            models.VwAnnotation.objects,
            "all",
            return_value=[mock.Mock(canvas=service)],
        ):
            with self.captureOnCommitCallbacks(execute=True):
                outcome = manifests.remove(manifest)

        self.assertEqual(outcome, "in_use")
        self.assertTrue(models.IIIFManifest.objects.filter(pk=manifest.pk).exists())
        self.assertEqual(models.File.objects.count(), 2)
        self.assertEqual(self.uploaded(), ["a.tif", "b.tif"])


class LeftoverTests(ManifestCase):
    def test_a_manifest_of_the_run_that_no_journal_names_is_a_leftover(self):
        run = self.run_of()
        named = manifests.create(run, "named", self.item(run, "a.tif"))
        loose = manifests.create(run, "loose", self.item(run, "b.tif"))
        AnalysisRow.objects.create(
            run=run,
            position=1,
            key="r",
            origin="sources",
            state="written",
            written={"manifest": {"globalid": str(named.globalid)}},
        )

        self.assertEqual([m.pk for m in manifests.leftovers(run)], [loose.pk])

    def test_a_manifest_of_another_run_is_not_this_runs(self):
        run, other = self.run_of(), self.run_of()
        manifests.create(other, "other", self.item(other))

        self.assertEqual(manifests.leftovers(run), [])

    def test_a_manifest_the_caller_knows_is_not_a_leftover(self):
        run = self.run_of()
        document = manifests.create(run, "document", self.item(run))

        self.assertEqual(manifests.leftovers(run, known=[str(document.globalid)]), [])


class ForgetInflightTests(ManifestCase):
    NAME = "X05-2_Ca_K.tif"

    def journaled(self, run, name=None):
        return AnalysisRow.objects.create(
            run=run,
            position=1,
            key="r",
            origin="sources",
            state="written",
            written={"manifest": {"globalid": None, "inflight": name or self.NAME}},
        )

    def stored(self, name=None):
        return models.File.objects.create(
            path=ContentFile(b"bytes", name=name or self.NAME)
        )

    def test_the_file_of_an_interrupted_call_is_removed_and_the_key_cleared(self):
        run = self.run_of()
        row = self.journaled(run)
        orphan = self.stored()

        manifests.forget_inflight(run)

        self.assertFalse(models.File.objects.filter(pk=orphan.pk).exists())
        row.refresh_from_db()
        self.assertNotIn("inflight", row.written["manifest"])

    def test_a_later_upload_under_the_same_name_survives_a_second_pass(self):
        run = self.run_of()
        self.journaled(run)
        self.stored()
        manifests.forget_inflight(run)
        newcomer = self.stored()

        manifests.forget_inflight(run)

        self.assertTrue(models.File.objects.filter(pk=newcomer.pk).exists())

    def test_the_rows_handed_in_are_cleared_too(self):
        run = self.run_of()
        row = self.journaled(run)
        self.stored()

        manifests.forget_inflight(run, [row])

        self.assertNotIn("inflight", row.written["manifest"])
        row.refresh_from_db()
        self.assertNotIn("inflight", row.written["manifest"])


class NamedElsewhereTests(ManifestCase):
    def setUp(self):
        super().setUp()
        graph = models.GraphModel.objects.create(
            name="named elsewhere", isresource=True
        )
        group = models.NodeGroup.objects.create()
        models.DDataType.objects.get_or_create(
            datatype="manifest",
            defaults={
                "iconclass": "fa fa-file",
                "modulename": "manifest.py",
                "classname": "ManifestDataType",
                "defaultconfig": {},
                "isgeometric": False,
            },
        )
        self.node = models.Node.objects.create(
            graph=graph,
            nodegroup=group,
            name="manifest",
            datatype="manifest",
            istopnode=False,
        )

    def tile(self, **fields):
        graph = self.node.graph
        resource = models.ResourceInstance.objects.create(graph=graph)
        return models.TileModel.objects.create(
            resourceinstance=resource,
            nodegroup_id=self.node.nodegroup_id,
            **{"data": {}, **fields},
        )

    def test_a_manifest_a_tile_names_is_named(self):
        globalid = uuid.uuid4()
        self.tile(data={str(self.node.nodeid): f"/manifest/{globalid}"})
        self.assertTrue(manifests.named_elsewhere(globalid))

    def test_a_manifest_a_pending_provisional_edit_names_is_named(self):
        globalid = uuid.uuid4()
        self.tile(
            provisionaledits={
                "7": {"value": {"n": f"/manifest/{globalid}"}, "status": "review"}
            }
        )
        self.assertTrue(manifests.named_elsewhere(globalid))

    def test_a_manifest_no_tile_names_is_not(self):
        self.tile()
        self.assertFalse(manifests.named_elsewhere(uuid.uuid4()))
