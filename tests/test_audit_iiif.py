"""The ``audit_iiif`` command: a read-only report of manifests, canvases and uploaded files.

Usage:
    python manage.py test tests.test_audit_iiif --settings=tests.test_settings --noinput
"""

import csv
import datetime
import io
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import (
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.test.utils import CaptureQueriesContext

from arches.app.models.models import (
    CardModel,
    DDataType,
    EditLog,
    File,
    GraphModel,
    IIIFManifest,
    Node,
    NodeGroup,
    ResourceInstance,
    TileModel,
)

from manuspectrum.management.commands.audit_iiif import Command
from manuspectrum.utils import iiif_audit

SERVER = "http://localhost:8182"


def local_manifest(label, files, gid=None):
    """A stored local manifest on *files* (``[(fileid, name)]``), canvases named like the image service manager's."""
    gid = gid or str(uuid.uuid4())
    canvases = []
    for fileid, name in files:
        service = f"{SERVER}/iiif/2/{name}"
        canvases.append(
            {
                "@id": f"{SERVER}/manifest/canvas/{fileid}.json",
                "label": name,
                "images": [
                    {
                        "resource": {
                            "@id": service + "/full/full/0/default.jpg",
                            "service": {"@id": service},
                        }
                    }
                ],
            }
        )
    return IIIFManifest.objects.create(
        label=label,
        url=f"/manifest/{gid}",
        globalid=gid,
        manifest={"@type": "sc:Manifest", "sequences": [{"canvases": canvases}]},
    )


def external_manifest(label, url, canvas_id, service):
    return IIIFManifest.objects.create(
        label=label,
        url=url,
        manifest={
            "@id": url,
            "@type": "sc:Manifest",
            "sequences": [
                {
                    "canvases": [
                        {
                            "@id": canvas_id,
                            "label": "folio 1",
                            "images": [{"resource": {"service": {"@id": service}}}],
                        }
                    ]
                }
            ],
        },
    )


class AuditFixtures:
    """Every form the audit recognises, each on its own manifest, in one graph and one nodegroup."""

    @classmethod
    def build(cls):
        DDataType.objects.get_or_create(
            datatype="manifest",
            defaults={
                "iconclass": "fa fa-file-image-o",
                "modulename": "manifest.py",
                "classname": "ManifestDataType",
                "isgeometric": False,
            },
        )
        cls.graph = GraphModel.objects.create(
            graphid=uuid.uuid4(), name="Audit", isresource=True, is_active=True
        )
        cls.group = NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="n")
        for alias, datatype in (
            ("manifest_node", "manifest"),
            ("annotation_node", "annotation"),
            ("imaging_layer_canvas", "string"),
            ("files_node", "file-list"),
        ):
            setattr(
                cls,
                alias,
                Node.objects.create(
                    nodeid=uuid.uuid4(),
                    graph=cls.graph,
                    nodegroup=cls.group,
                    name=alias,
                    alias=alias,
                    datatype=datatype,
                    istopnode=False,
                ),
            )
        cls.card = CardModel.objects.create(
            cardid=uuid.uuid4(), graph=cls.graph, nodegroup=cls.group, name="c"
        )
        cls.resource = ResourceInstance.objects.create(
            graph=cls.graph, descriptors={"en": {"name": "Folio book"}}
        )
        cls.files = {}
        for name, body in (
            ("a.jpg", b"A"),
            ("b.jpg", b"BB"),
            ("legacy.jpg", b"CCC"),
            ("layer.jpg", b"DDDD"),
            ("only.jpg", b"EEEEE"),
            ("shared.jpg", b"FFFFFF"),
            ("orphan.jpg", b"GGGGGGG"),
            ("twin.jpg", b"GGGGGGG"),
            ("gone.jpg", b"H"),
            ("prov.jpg", b"I"),
            ("cfg.jpg", b"JJ"),
            ("byid.jpg", b"K" * 8),
            ("byurl.jpg", b"L" * 9),
            ("bleu clair.0", b"M" * 10),
            ("choice.jpg", b"N" * 11),
            ("canv.jpg", b"O" * 12),
            ("int.jpg", b"P" * 13),
            ("extra.jpg", b"S" * 16),
            ("extra2.jpg", b"T" * 17),
            ("trail.jpg", b"Q" * 14),
            ("cropped.jpg", b"R" * 15),
        ):
            fileid = uuid.uuid4()
            cls.files[name] = fileid
            if name != "gone.jpg":
                (Path(cls.media) / "uploadedfiles").mkdir(exist_ok=True)
                (Path(cls.media) / "uploadedfiles" / name).write_bytes(body)
        File.objects.bulk_create(
            File(fileid=fid, path=f"uploadedfiles/{name}")
            for name, fid in cls.files.items()
        )
        on = lambda label, *names: local_manifest(  # noqa: E731
            label, [(cls.files[n], n) for n in names]
        )
        cls.bare = on("Bare uuid", "a.jpg")
        cls.other_host = on("Other host", "b.jpg")
        cls.legacy = on("Legacy service", "legacy.jpg")
        cls.layer = on("Imaging layer", "layer.jpg")
        cls.upload = on("Upload path", "only.jpg")
        cls.provisional = on("Provisional", "prov.jpg")
        cls.config = on("Card config", "cfg.jpg")
        cls.copy_one = on("Copy", "shared.jpg")
        cls.copy_two = on("Copy", "shared.jpg")
        cls.partial = on("Partial", "extra.jpg", "extra2.jpg")
        cls.pair = on("Pair", "extra.jpg")
        cls.empty = on("=Untitled()")
        cls.choice = IIIFManifest.objects.create(
            label="Choice",
            url=f"/manifest/{uuid.uuid4()}",
            manifest={
                "@type": "sc:Manifest",
                "sequences": [
                    {
                        "canvases": [
                            {
                                "@id": f"{SERVER}/manifest/canvas/{uuid.uuid4()}.json",
                                "label": "c",
                                "images": [
                                    {
                                        "resource": {
                                            "@type": "oa:Choice",
                                            "default": {
                                                "@id": f"{SERVER}/iiif/2/choice.jpg/full/full/0/default.jpg",
                                                "service": {
                                                    "@id": f"{SERVER}/iiif/2/choice.jpg"
                                                },
                                            },
                                        }
                                    }
                                ],
                            }
                        ]
                    }
                ],
            },
        )
        cls.by_uuid = IIIFManifest.objects.create(
            label="By uuid",
            url=f"/manifest/{uuid.uuid4()}",
            manifest={
                "@type": "sc:Manifest",
                "sequences": [
                    {
                        "canvases": [
                            {
                                "@id": f"{SERVER}/manifest/canvas/{cls.files['canv.jpg']}.json",
                                "label": "c",
                                "images": [
                                    {
                                        "resource": {
                                            "service": {
                                                "@id": f"{SERVER}/iiif/2/renamed.jpg"
                                            }
                                        }
                                    }
                                ],
                            }
                        ]
                    }
                ],
            },
        )
        cls.no_file = local_manifest("No file row", [(uuid.uuid4(), "nofile.jpg")])
        cls.by_int = on("By integer id", "int.jpg")
        cls.registered = external_manifest(
            "Registered with a uuid",
            f"https://iiif.library.example/iiif/manifest/{uuid.uuid4()}.json",
            "https://iiif.library.example/c/1",
            "https://iiif.library.example/img/1",
        )
        cls.registered_host = external_manifest(
            "Same host",
            "https://other-arches.example/m/1",
            "https://other-arches.example/c/1",
            "https://other-arches.example/img/1",
        )
        cls.biblissima = external_manifest(
            "Biblissima",
            "https://ext2.example/m/9",
            "https://ext2.example/c/9",
            "https://ext2.example/img/9",
        )
        cls.external = external_manifest(
            "External",
            "https://ext.example/m/1",
            "http://ext.example/c/1/",
            "https://ext.example/iiif/img1",
        )
        cls.tile(
            {
                cls.manifest_node: str(cls.bare.globalid).upper(),
            }
        )
        cls.tile(
            {
                cls.manifest_node: f"https://other.example/manifest/{cls.other_host.globalid}"
            }
        )
        cls.tile(
            {
                cls.annotation_node: {
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "id": str(uuid.uuid4()),
                            "type": "Feature",
                            "properties": {
                                "canvas": "https://legacy.example/iiifserver/iiif/2/legacy.jpg"
                            },
                            "geometry": None,
                        }
                    ],
                }
            }
        )
        cls.tile(
            {
                cls.imaging_layer_canvas: f"{SERVER}/iiif/manifest/canvas/{cls.files['layer.jpg']}.json",
                cls.files_node: [
                    {"name": "only.jpg", "url": "uploadedfiles/only.jpg"},
                ],
            }
        )
        cls.tile(
            {cls.imaging_layer_canvas: "https://ext.example/c/1"},
        )
        cls.tile(
            {},
            provisional={
                str(uuid.uuid4()): {
                    "action": "create",
                    "value": {
                        str(
                            cls.manifest_node.pk
                        ): f"/manifest/{cls.provisional.globalid}"
                    },
                }
            },
        )
        cls.tile(
            {
                cls.imaging_layer_canvas: f"https://example.test/iiif/v3/manifest/{uuid.uuid4()}",
            }
        )
        cls.ghost_manifest = str(uuid.uuid4())
        cls.ghost_canvas = str(uuid.uuid4())
        cls.tile({cls.manifest_node: f"/manifest/{cls.ghost_manifest}"})
        cls.tile({cls.manifest_node: "https://nowhere.example/manifest.json"})
        cls.tile(
            {
                cls.imaging_layer_canvas: f"{SERVER}/iiif/manifest/canvas/{cls.ghost_canvas}.json",
                cls.annotation_node: {
                    "features": [
                        {
                            "properties": {
                                "canvas": f"{SERVER}/iiifserver/iiif/2/ghost.jpg"
                            }
                        },
                        {
                            "properties": {
                                "canvas": "https://elsewhere.example/iiif/2/not-ours.jpg"
                            }
                        },
                    ]
                },
            }
        )
        cls.tile({cls.imaging_layer_canvas: cls.registered.url})
        cls.tile(
            {
                cls.annotation_node: {
                    "features": [
                        {"properties": {"manifest": "https://ext2.example/m/9"}}
                    ]
                }
            }
        )
        cls.tile(
            {
                cls.files_node: [{"file_id": str(cls.files["byid.jpg"])}],
            }
        )
        cls.tile({cls.imaging_layer_canvas: f"/files/{cls.files['byurl.jpg']}"})
        cls.tile({cls.imaging_layer_canvas: "uploadedfiles/bleu clair.0"})
        cls.tile({cls.imaging_layer_canvas: f"{SERVER}/iiif/2/choice.jpg/info.json"})
        cls.tile(
            {cls.imaging_layer_canvas: f"https://x.example/manifest/{cls.by_int.id}"}
        )
        cls.tile({cls.imaging_layer_canvas: "/iiifserver/iiif/2/rel-ghost.jpg"})
        cls.ghost_forms = str(uuid.uuid4())
        for form in ("/iiif/manifest/{}", "/fr/manifest/{}", "/manifest/{}?x=1"):
            cls.tile(
                {
                    cls.imaging_layer_canvas: "https://localhost:8000"
                    + form.format(cls.ghost_forms)
                }
            )
        cls.foreign_lang = f"https://other-arches.example/fr/manifest/{uuid.uuid4()}"
        cls.tile({cls.imaging_layer_canvas: cls.foreign_lang})
        cls.tile({cls.imaging_layer_canvas: "uploadedfiles/trail.jpg "})
        cls.tile(
            {
                cls.imaging_layer_canvas: "see https://legacy.example/iiif/2/cropped.jpg (cropped)"
            }
        )
        cls.ghost_legacy = str(uuid.uuid4())
        cls.tile(
            {
                cls.imaging_layer_canvas: f"https://legacy-host.example/manifest/{cls.ghost_legacy}"
            }
        )
        CardModel.objects.filter(pk=cls.card.pk).update(
            config={
                "defaultManifest": f"/manifest/{cls.config.globalid}",
                "thumbnail": f"{SERVER}/iiifserver/iiif/2/a.jpg/full/full/0/default.jpg",
                "other": f"{SERVER}/iiifserver/iiif/2/not-a-file.jpg",
            }
        )
        EditLog.objects.create(
            resourceinstanceid=str(cls.resource.pk),
            edittype="tile edit",
            newvalue={"x": str(cls.bare.globalid)},
            timestamp=datetime.datetime(2026, 5, 4, 12, 0),
        )

    @classmethod
    def tile(cls, data, provisional=None):
        TileModel.objects.create(
            resourceinstance=cls.resource,
            nodegroup=cls.group,
            data={str(n.pk): v for n, v in data.items()},
            provisionaledits=provisional,
        )


class AuditCase(AuditFixtures, TestCase):
    @classmethod
    def setUpClass(cls):
        cls._media = tempfile.TemporaryDirectory()
        cls.media = cls._media.name
        cls.enterClassContext(override_settings(MEDIA_ROOT=cls.media))
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._media.cleanup()

    @classmethod
    def setUpTestData(cls):
        cls.build()
        cls.facts = iiif_audit.collect()
        cls.report = iiif_audit.Report(cls.facts, checksums=True)
        cls.manifest_rows = {r["id"]: r for r in cls.report.manifests()}

    def row(self, manifest):
        return self.manifest_rows[manifest.id]

    def test_an_uppercase_bare_uuid_uses_the_manifest(self):
        row = self.row(self.bare)
        self.assertEqual(row["status"], "used")
        self.assertEqual(row["tiles_citing_manifest"], 1)
        self.assertIn(str(self.resource.pk), row["resources"])
        self.assertIn("Folio book", row["resources"])
        self.assertIn("manifest_node", row["nodes"])

    def test_the_host_of_an_absolute_local_reference_is_ignored(self):
        self.assertEqual(self.row(self.other_host)["status"], "used")

    def test_an_annotation_on_a_legacy_host_service_uses_the_image(self):
        row = self.row(self.legacy)
        self.assertEqual((row["status"], row["tiles_citing_images"]), ("used", 1))
        self.assertEqual(row["tiles_citing_manifest"], 0)

    def test_an_external_canvas_with_http_and_a_trailing_slash_is_matched(self):
        row = self.row(self.external)
        self.assertEqual(row["kind"], "external")
        self.assertEqual(
            (row["status"], row["tiles_citing_canvases"], row["canvases_cited"]),
            ("used", 1, 1),
        )

    def test_an_imaging_layer_canvas_uses_the_manifest(self):
        row = self.row(self.layer)
        self.assertEqual((row["status"], row["tiles_citing_canvases"]), ("used", 1))
        self.assertIn("imaging_layer_canvas", row["nodes"])

    def test_a_file_cited_only_by_its_uploadedfiles_path_is_used(self):
        self.assertEqual(self.row(self.upload)["status"], "used")
        files = {f["path"]: f for f in self.report.files()}
        self.assertEqual(files["uploadedfiles/only.jpg"]["status"], "used")
        self.assertEqual(files["uploadedfiles/only.jpg"]["tiles_citing"], 1)

    def test_a_provisional_edit_uses_the_manifest(self):
        row = self.row(self.provisional)
        self.assertEqual(row["status"], "used")
        self.assertIn("(provisional edit)", row["nodes"])

    def test_a_default_manifest_is_a_mention_and_does_not_use_the_manifest(self):
        self.assertEqual(self.row(self.config)["status"], "unused")
        mention = next(
            m
            for m in self.report.other_mentions()
            if m["table_column"] == "cards.config"
            and m["value"].startswith("/manifest/")
        )
        self.assertEqual((mention["rows"], mention["kind"]), (1, "manifest"))
        self.assertIn(str(self.config.id), mention["manifests"])

    def test_a_manifest_with_no_canvas_is_empty(self):
        row = self.row(self.empty)
        self.assertEqual((row["status"], row["canvases"]), ("empty", 0))
        self.assertEqual(row["hint"], "no canvas")

    def test_an_image_shared_by_two_manifests_is_hinted_both_ways(self):
        one, two = self.row(self.copy_one), self.row(self.copy_two)
        self.assertEqual(one["status"], "unused")
        self.assertEqual(one["hint"], f"same images as #{self.copy_two.id}")
        self.assertEqual(two["hint"], f"same images as #{self.copy_one.id}")
        self.assertEqual(one["same_label_manifests"], str(self.copy_two.id))
        canvas = next(
            c for c in self.report.canvases() if c["manifest_id"] == self.copy_one.id
        )
        self.assertEqual(canvas["other_canvases_same_image"], f"{self.copy_two.id}#1")

    def test_a_manifest_sharing_only_some_images_is_hinted(self):
        self.assertEqual(
            self.row(self.partial)["hint"],
            f"shares images with #{self.pair.id}",
        )

    def test_an_image_mention_outside_tiles_names_a_known_file_only(self):
        images = {
            m["value"]: m for m in self.report.other_mentions() if m["kind"] == "image"
        }
        self.assertEqual(set(images), {"a.jpg"})
        self.assertEqual(images["a.jpg"]["manifests"], str(self.bare.id))

    def test_a_storage_error_leaves_the_disk_state_unknown(self):
        with mock.patch.object(
            iiif_audit.default_storage, "exists", side_effect=OSError("down")
        ):
            report = iiif_audit.Report(self.facts)
        self.assertEqual({r["on_disk"] for r in report.files()}, {"unknown"})

    def test_an_unreadable_file_is_left_without_a_checksum(self):
        with mock.patch.object(iiif_audit, "_hash_of", side_effect=OSError("gone")):
            report = iiif_audit.Report(self.facts, checksums=True)
        self.assertEqual({r["sha256"] for r in report.files()}, {""})

    def test_node_names_skip_a_key_that_is_not_a_uuid(self):
        with connection.cursor() as cursor:
            names = iiif_audit._node_names(
                cursor, {"not-a-uuid", str(self.manifest_node.pk)}
            )
        self.assertEqual(names, {str(self.manifest_node.pk): "manifest_node"})

    def test_a_lone_unused_manifest_is_the_only_copy_of_its_images(self):
        self.assertEqual(self.row(self.config)["hint"], "only copy of these images")

    def test_the_last_edit_log_mention_is_reported(self):
        row = self.row(self.bare)
        self.assertEqual(row["last_edit_date"], "2026-05-04T12:00:00")
        self.assertEqual(row["last_edit_type"], "tile edit")
        self.assertEqual(self.row(self.legacy)["last_edit_date"], "")

    def test_dangling_references_name_the_missing_manifest_canvas_and_image(self):
        found = {(d["kind"], d["reference"]): d for d in self.report.dangling()}
        self.assertEqual(
            set(found),
            {
                ("manifest", self.ghost_manifest),
                ("external-unregistered", "https://nowhere.example/manifest.json"),
                ("manifest", self.ghost_legacy),
                ("manifest", self.ghost_forms),
                ("external-unregistered", self.foreign_lang),
                ("canvas", self.ghost_canvas),
                ("image", "ghost.jpg"),
                ("image", "rel-ghost.jpg"),
            },
        )
        self.assertEqual(found[("manifest", self.ghost_manifest)]["host"], "")
        self.assertEqual(
            found[("manifest", self.ghost_legacy)]["host"], "legacy-host.example"
        )
        self.assertEqual(found[("image", "ghost.jpg")]["host"], "localhost")
        self.assertIn(str(self.resource.pk), found[("image", "ghost.jpg")]["resources"])

    def test_canvas_rows_say_whether_the_file_row_and_the_file_exist(self):
        by_name = {c["file_name"]: c for c in self.report.canvases()}
        self.assertEqual(
            by_name["layer.jpg"]["canvas_uuid"], str(self.files["layer.jpg"])
        )
        self.assertEqual(by_name["layer.jpg"]["file_on_disk"], "yes")
        self.assertEqual(by_name["layer.jpg"]["tiles_citing_canvas"], 1)
        self.assertNotIn("folio 1", {c["label"] for c in self.report.canvases()})

    def test_files_are_used_orphan_or_missing_on_disk(self):
        files = {f["path"]: f for f in self.report.files()}
        self.assertEqual(files["uploadedfiles/orphan.jpg"]["status"], "orphan")
        self.assertEqual(files["uploadedfiles/gone.jpg"]["status"], "orphan")
        self.assertEqual(files["uploadedfiles/gone.jpg"]["on_disk"], "no")
        self.assertEqual(files["uploadedfiles/orphan.jpg"]["on_disk"], "yes")
        self.assertEqual(files["uploadedfiles/shared.jpg"]["status"], "used")
        self.assertEqual(
            files["uploadedfiles/shared.jpg"]["manifests"],
            " | ".join(sorted([str(self.copy_one.id), str(self.copy_two.id)])),
        )

    def test_checksums_are_computed_only_for_files_sharing_a_size(self):
        files = {f["path"]: f for f in self.report.files()}
        orphan, twin = (
            files["uploadedfiles/orphan.jpg"],
            files["uploadedfiles/twin.jpg"],
        )
        self.assertEqual(orphan["sha256"], twin["sha256"])
        self.assertEqual(len(orphan["sha256"]), 64)
        self.assertEqual(orphan["same_content"], twin["fileid"])
        self.assertEqual(files["uploadedfiles/legacy.jpg"]["sha256"], "")

    def test_a_registered_external_manifest_with_a_uuid_in_its_url_is_not_dangling(
        self,
    ):
        self.assertEqual(self.row(self.registered)["status"], "used")
        self.assertNotIn(
            self.registered.url,
            {d["reference"] for d in self.report.dangling()},
        )

    def test_an_external_manifest_cited_by_its_url_only_is_used(self):
        row = self.row(self.biblissima)
        self.assertEqual((row["status"], row["tiles_citing_manifest"]), ("used", 1))

    def test_a_file_cited_by_file_id_or_by_files_path_is_used(self):
        files = {f["path"]: f for f in self.report.files()}
        for name in ("byid.jpg", "byurl.jpg"):
            row = files[f"uploadedfiles/{name}"]
            self.assertEqual((row["status"], row["tiles_citing"]), ("used", 1), name)

    def test_a_local_reference_is_relative_on_our_host_or_a_manifest_path(self):
        found = {(d["kind"], d["reference"]): d for d in self.report.dangling()}
        self.assertEqual(found[("manifest", self.ghost_forms)]["host"], "localhost")
        self.assertNotIn(("manifest", self.foreign_lang.rsplit("/", 1)[1]), found)

    def test_a_name_followed_by_text_or_a_space_cites_the_file(self):
        files = {f["path"]: f for f in self.report.files()}
        for name in ("trail.jpg", "cropped.jpg"):
            row = files[f"uploadedfiles/{name}"]
            self.assertEqual((row["status"], row["tiles_citing"]), ("used", 1), name)
        listed = {d["reference"] for d in self.report.dangling()}
        self.assertEqual(
            listed & {"trail.jpg", "cropped.jpg", "cropped.jpg (cropped)"}, set()
        )

    def test_an_unregistered_url_on_the_host_of_a_registered_manifest_is_hinted(self):
        self.assertIn(
            "cited under another URL of its host?",
            self.row(self.registered_host)["hint"],
        )

    def test_a_file_name_with_a_space_is_matched(self):
        files = {f["path"]: f for f in self.report.files()}
        self.assertEqual(files["uploadedfiles/bleu clair.0"]["tiles_citing"], 1)
        self.assertNotIn(
            "bleu clair.0", {d["reference"] for d in self.report.dangling()}
        )

    def test_an_integer_manifest_id_cites_the_manifest(self):
        row = self.row(self.by_int)
        self.assertEqual((row["status"], row["tiles_citing_manifest"]), ("used", 1))

    def test_an_image_inside_a_choice_is_read(self):
        row = self.row(self.choice)
        self.assertEqual((row["status"], row["tiles_citing_images"]), ("used", 1))

    def test_a_file_whose_id_is_a_canvas_uuid_is_used_and_found_by_uuid(self):
        files = {f["path"]: f for f in self.report.files()}
        row = files["uploadedfiles/canv.jpg"]
        self.assertEqual(row["status"], "used")
        self.assertEqual(row["manifests"], str(self.by_uuid.id))
        canvas = next(
            c for c in self.report.canvases() if c["manifest_id"] == self.by_uuid.id
        )
        self.assertEqual(
            (canvas["file_row_present"], canvas["file_on_disk"]), ("yes", "yes")
        )

    def test_a_canvas_without_a_files_row_has_an_unknown_disk_state(self):
        canvas = next(
            c for c in self.report.canvases() if c["manifest_id"] == self.no_file.id
        )
        self.assertEqual(
            (canvas["file_row_present"], canvas["file_on_disk"]), ("no", "unknown")
        )

    def test_a_file_attached_to_a_tile_row_is_used(self):
        tile = TileModel.objects.first()
        File.objects.filter(fileid=self.files["orphan.jpg"]).update(tile=tile)
        facts = iiif_audit.collect()
        files = {f["path"]: f for f in iiif_audit.Report(facts).files()}
        self.assertEqual(files["uploadedfiles/orphan.jpg"]["status"], "used")


class CommandCase(AuditFixtures, TestCase):
    @classmethod
    def setUpClass(cls):
        cls._media = tempfile.TemporaryDirectory()
        cls.media = cls._media.name
        cls.enterClassContext(override_settings(MEDIA_ROOT=cls.media))
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._media.cleanup()

    @classmethod
    def setUpTestData(cls):
        cls.build()

    def run_command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        call_command("audit_iiif", *args, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_output_dir_writes_the_five_files_and_warns_about_dangling(self):
        with tempfile.TemporaryDirectory() as target:
            out, err = self.run_command("--output-dir", f"{target}/sub")
            names = sorted(p.name for p in Path(target, "sub").iterdir())
            header = Path(target, "sub", "manifests.csv").read_text(encoding="utf-8")
        self.assertEqual(
            names,
            [
                "canvases.csv",
                "dangling.csv",
                "files.csv",
                "manifests.csv",
                "other_mentions.csv",
            ],
        )
        self.assertTrue(header.startswith("﻿id,globalid,label,kind,"))
        self.assertIn("dangling references: 6", out)
        self.assertIn("external manifests not registered: 2", out)
        self.assertIn("6 dangling reference(s)", err)
        self.assertIn("do not trust", err)

    def test_report_prints_one_csv_and_checksums_add_their_columns(self):
        out, _ = self.run_command("--report", "files", "--checksums")
        rows = list(csv.DictReader(io.StringIO(out.lstrip("﻿"))))
        self.assertIn("sha256", rows[0])
        self.assertIn("on_disk", rows[0])
        self.assertTrue(rows[0]["path"].startswith("uploadedfiles/"))
        self.assertEqual(len(rows), len(self.files))

    def test_curator_text_is_neutralised_against_formulas(self):
        out, _ = self.run_command("--report", "manifests")
        rows = list(csv.DictReader(io.StringIO(out.lstrip("﻿"))))
        label = next(r["label"] for r in rows if r["id"] == str(self.empty.id))
        self.assertEqual(label, "'=Untitled()")

    def test_help_shows_the_column_lists(self):
        text = Command().create_parser("manage.py", "audit_iiif").format_help()
        self.assertIn("``manifests.csv``, one row per manifest", text)
        self.assertIn("MEDIA_HOST_DIR", text)

    def test_one_of_output_dir_and_report_is_required(self):
        with self.assertRaises(CommandError):
            self.run_command()
        with self.assertRaises(CommandError):
            self.run_command("--report", "files", "--output-dir", "x")
        with self.assertRaises(CommandError):
            self.run_command("--report", "manifests", "--checksums")

    def test_the_command_issues_no_write_statement(self):
        with CaptureQueriesContext(connection) as queries:
            with tempfile.TemporaryDirectory() as target:
                self.run_command("--output-dir", target, "--checksums")
        verbs = {q["sql"].split(None, 1)[0].upper() for q in queries.captured_queries}
        self.assertLessEqual(
            verbs,
            {
                "SELECT",
                "WITH",
                "SHOW",
                "DECLARE",
                "CLOSE",
                "FETCH",
                "SAVEPOINT",
                "RELEASE",
            },
        )


class SnapshotCase(TransactionTestCase):
    serialized_rollback = True

    def test_everything_is_read_in_one_repeatable_read_read_only_transaction(self):
        statements = []

        def record(execute, sql, params, many, context):
            statements.append(sql)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(record):
            call_command("audit_iiif", "--report", "dangling", stdout=io.StringIO())
        self.assertTrue(statements[0].startswith(iiif_audit.SNAPSHOT_SQL))
        self.assertEqual(sum(s.startswith("SET TRANSACTION") for s in statements), 1)
        writes = [
            s
            for s in statements
            if s.split(None, 1)[0].upper() in ("INSERT", "UPDATE", "DELETE")
        ]
        self.assertEqual(writes, [])

    def test_the_snapshot_refuses_a_write(self):
        with iiif_audit.read_only_snapshot():
            with connection.cursor() as cursor:
                cursor.execute("SHOW transaction_isolation")
                self.assertEqual(cursor.fetchone()[0], "repeatable read")
                with self.assertRaises(Exception) as caught:
                    cursor.execute(
                        "INSERT INTO iiif_manifests (label, url, globalid) VALUES ('x', 'y', %s)",
                        [str(uuid.uuid4())],
                    )
        self.assertIn("read-only", str(caught.exception))
        self.assertEqual(IIIFManifest.objects.count(), 0)


class HelperCase(SimpleTestCase):
    def test_a_text_naming_no_image_has_no_candidates(self):
        self.assertIsNone(iiif_audit.image_candidates("https://x.example/a"))

    def test_a_value_that_is_not_a_manifest_has_no_canvas(self):
        self.assertEqual(iiif_audit.canvases_of("text"), [])
        self.assertEqual(iiif_audit.canvases_of(None), [])

    def test_jsonb_text_that_is_not_json_reads_as_nothing(self):
        self.assertIsNone(iiif_audit._json("{broken"))
        self.assertEqual(iiif_audit._json('{"a": 1}'), {"a": 1})

    def test_a_bare_unknown_uuid_in_a_manifest_node_is_dangling(self):
        dangling = iiif_audit._Dangling()
        ghost = str(uuid.uuid4()).upper()
        iiif_audit._check_manifest_value(
            ghost, set(), set(), set(), dangling, "t1", "r1"
        )
        self.assertEqual(list(dangling.found), [("manifest", ghost.lower())])

    def test_a_manifest_node_url_that_is_a_known_url_is_not_dangling(self):
        dangling = iiif_audit._Dangling()
        iiif_audit._check_manifest_value(
            "https://ext.example/m/1/",
            set(),
            {"ext.example/m/1"},
            set(),
            dangling,
            "t1",
            "r1",
        )
        self.assertEqual(dangling.found, {})

    def test_a_language_map_gives_the_page_language_else_any(self):
        self.assertEqual(iiif_audit._plain({"en": "E", "fr": "F"}), "E")
        self.assertEqual(iiif_audit._plain({"fr": "F"}), "F")
        self.assertEqual(iiif_audit._plain("Plain"), "Plain")

    def test_a_descriptor_name_falls_back_to_another_language(self):
        self.assertEqual(iiif_audit._descriptor_name("x"), "")
        self.assertEqual(
            iiif_audit._descriptor_name({"fr": {"name": "Nom"}, "en": {"name": ""}}),
            "Nom",
        )
        self.assertEqual(iiif_audit._descriptor_name({"en": {"name": "Name"}}), "Name")

    def test_a_known_image_mention_gives_its_file_and_manifests(self):
        by_name = {"a.jpg": {3}}
        self.assertEqual(
            iiif_audit._known_image("/iiif/2/a.jpg/full", {"a.jpg"}, by_name),
            ("a.jpg", {3}),
        )
        self.assertEqual(
            iiif_audit._known_image("/iiif/2/z.jpg", {"a.jpg"}, by_name), ("", set())
        )


class NotReadOnlyCase(TransactionTestCase):
    serialized_rollback = True

    def test_a_snapshot_that_stays_writable_is_refused(self):
        with mock.patch.object(iiif_audit, "SNAPSHOT_SQL", "SELECT 1"):
            with self.assertRaises(CommandError):
                with iiif_audit.read_only_snapshot():
                    self.fail("the body must not run")
