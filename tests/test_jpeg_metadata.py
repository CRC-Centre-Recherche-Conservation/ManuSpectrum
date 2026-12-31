"""A JPEG published through the Image Service Manager loses its metadata and keeps its pixels.

Usage:
    python manage.py test tests.test_jpeg_metadata --settings=tests.test_settings --noinput
"""

import io
import os
import shutil
import tempfile
import uuid
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image

from arches.app.models import models

from manuspectrum.analysis_batches import manifests
from manuspectrum.measurement_files import staging
from manuspectrum.models import MeasurementItem, MeasurementRun
from manuspectrum.utils import jpeg_metadata
from manuspectrum.views import manifest_manager

HOST = "manuspectrum.test"
ICC = b"ICC_PROFILE\x00\x01\x01" + bytes(range(200))
COMMENT = b"photographer was here"


def segments(data):
    """``[(marker, payload)]`` of the segments before the first scan, then the scan bytes from ``FFDA`` to the end."""
    assert data[:2] == b"\xff\xd8"
    found, at = [], 2
    while True:
        marker = data[at + 1]
        if marker == 0xDA:
            return found, data[at:]
        size = int.from_bytes(data[at + 2 : at + 4], "big")
        found.append((marker, data[at + 4 : at + 2 + size]))
        at += 2 + size


XMP = b"<x:xmpmeta>creator-xmp-secret</x:xmpmeta>"
KEPT = {
    0x010F: "Camera maker",
    0x0110: "Model 7",
    0x0112: 1,
    0x8298: "(c) Someone",
    0x013B: "Artist Name",
}
KEPT_EXIF = {0x9003: "2026:02:10 10:00:00", 0x8827: 200, 0x829A: (1, 125)}
GONE = {0x010E: "A caption", 0x013C: "host-1"}
GONE_EXIF = {
    0xA430: "Owner Name",
    0xA431: "BODY-123",
    0xA435: "LENS-456",
    0xA420: "UNIQUE-ID-1",
    0x9286: b"ASCII\x00\x00\x00user note",
    0x927C: b"maker-note-serial",
}


def tagged_jpeg(size=(64, 48), exif_tags=True):
    """A JPEG with identifying and technical EXIF, GPS, XMP, a comment and an ICC profile."""
    image = Image.effect_noise(size, 80).convert("RGB")
    options = {"comment": COMMENT, "icc_profile": ICC, "xmp": XMP}
    if exif_tags:
        exif = Image.Exif()
        for tag, value in {**KEPT, **GONE}.items():
            exif[tag] = value
        sub = exif.get_ifd(0x8769)
        sub.update({**KEPT_EXIF, **GONE_EXIF})
        gps = exif.get_ifd(0x8825)
        gps[1], gps[2] = "N", (48.0, 51.0, 24.0)
        options["exif"] = exif
    out = io.BytesIO()
    image.save(out, "JPEG", **options)
    return out.getvalue()


class StripTests(SimpleTestCase):
    def stripped(self, data):
        return jpeg_metadata.stripped(SimpleUploadedFile("a.jpg", data)).read()

    def exif_of(self, data):
        exif = Image.open(io.BytesIO(data)).getexif()
        return exif, exif.get_ifd(0x8769)

    def test_the_fixture_carries_what_the_rule_removes(self):
        data = tagged_jpeg()
        kinds = [marker for marker, _ in segments(data)[0]]
        self.assertEqual(kinds.count(0xE1), 2)
        self.assertTrue({0xFE, 0xE2} <= set(kinds))
        exif, sub = self.exif_of(data)
        self.assertTrue(set(GONE) <= set(exif) and set(GONE_EXIF) <= set(sub))
        self.assertIn(0x8825, exif)

    def test_what_identifies_a_person_a_place_or_a_device_goes(self):
        out = self.stripped(tagged_jpeg())
        exif, sub = self.exif_of(out)
        self.assertFalse(set(GONE) & set(exif))
        self.assertFalse(set(GONE_EXIF) & set(sub))
        self.assertNotIn(0x8825, exif)
        self.assertFalse(exif.get_ifd(0x8825))
        for secret in (b"A caption", b"BODY-123", b"maker-note-serial", XMP, COMMENT):
            self.assertNotIn(secret, out)

    def test_the_technical_metadata_stays_readable(self):
        out = self.stripped(tagged_jpeg())
        exif, sub = self.exif_of(out)
        for tag, value in KEPT.items():
            self.assertEqual(exif[tag], value, hex(tag))
        self.assertEqual(sub[0x9003], KEPT_EXIF[0x9003])
        self.assertEqual(sub[0x8827], 200)
        self.assertEqual(tuple(sub[0x829A]), KEPT_EXIF[0x829A])

    def test_a_jpeg_without_exif_keeps_its_segments_but_the_xmp_and_the_comment(self):
        data = tagged_jpeg(exif_tags=False)
        out = self.stripped(data)
        keep = lambda found: [(m, p) for m, p in found if m not in (0xE1, 0xFE)]
        self.assertEqual(segments(out)[0], keep(segments(data)[0]))
        self.assertEqual(segments(out)[1], segments(data)[1])

    def test_the_icc_profile_stays_and_no_xmp_or_comment_segment_does(self):
        found, _ = segments(self.stripped(tagged_jpeg()))
        self.assertTrue(
            any(ICC in payload for marker, payload in found if marker == 0xE2)
        )
        self.assertNotIn(0xFE, [m for m, _ in found])
        self.assertEqual([m for m, _ in found].count(0xE1), 1)

    def test_the_scan_data_is_byte_identical_and_the_pixels_are_the_same(self):
        data = tagged_jpeg()
        out = self.stripped(data)
        self.assertEqual(segments(out)[1], segments(data)[1])
        before = Image.open(io.BytesIO(data)).convert("RGB")
        after = Image.open(io.BytesIO(out)).convert("RGB")
        self.assertEqual(before.tobytes(), after.tobytes())

    def test_the_other_segments_stay_as_they_were(self):
        data = tagged_jpeg()
        keep = lambda found: [(m, p) for m, p in found if m not in (0xE1, 0xFE)]
        self.assertEqual(
            keep(segments(self.stripped(data))[0]), keep(segments(data)[0])
        )

    def test_the_bytes_after_the_end_of_image_are_dropped(self):
        out = self.stripped(tagged_jpeg() + b"trailing secret")
        self.assertTrue(out.endswith(b"\xff\xd9"))
        self.assertNotIn(b"trailing secret", out)

    def test_a_progressive_jpeg_keeps_every_scan(self):
        out = io.BytesIO()
        Image.effect_noise((80, 80), 60).convert("RGB").save(
            out, "JPEG", progressive=True, exif=Image.Exif()
        )
        data = out.getvalue()
        stripped = self.stripped(data)
        self.assertEqual(
            Image.open(io.BytesIO(data)).convert("RGB").tobytes(),
            Image.open(io.BytesIO(stripped)).convert("RGB").tobytes(),
        )
        self.assertEqual(stripped.count(b"\xff\xda"), data.count(b"\xff\xda"))

    def test_a_file_that_is_not_a_jpeg_is_handed_back_as_it_is(self):
        upload = SimpleUploadedFile("a.png", b"\x89PNG\r\n\x1a\nrest")
        self.assertIs(jpeg_metadata.stripped(upload), upload)

    def test_a_jpeg_with_a_broken_segment_raises(self):
        data = b"\xff\xd8\xff\xe1\xff\xff" + b"x" * 10
        with self.assertRaises(ValueError):
            self.stripped(data)

    def test_a_file_on_disk_is_read_through_its_descriptor(self):
        with tempfile.NamedTemporaryFile(suffix=".jpg") as handle:
            handle.write(tagged_jpeg())
            handle.flush()
            with open(handle.name, "rb") as source:
                out = jpeg_metadata.stripped(source).read()
        self.assertNotIn(b"A caption", out)


class StoredFileTests(TestCase):
    """What the Image Service Manager stores for a JPEG is the stripped file; the staged original is not touched."""

    @classmethod
    def setUpTestData(cls):
        cls.editor = User.objects.create_user("jpeg-editor")
        cls.editor.groups.add(Group.objects.get(name="Resource Editor"))

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        override = override_settings(
            MEDIA_ROOT=self.media_root,
            PUBLIC_SERVER_ADDRESS=f"https://{HOST}/",
            ALLOWED_HOSTS=[HOST],
            SECURE_PROXY_SSL_HEADER=None,
        )
        override.enable()
        self.addCleanup(override.disable)
        info = mock.Mock()
        info.json.return_value = {"width": 64, "height": 48}
        info.raise_for_status.return_value = None
        patcher = mock.patch.object(manifest_manager.requests, "get", return_value=info)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stored_bytes(self, name):
        with open(os.path.join(self.media_root, "uploadedfiles", name), "rb") as handle:
            return handle.read()

    def test_the_view_stores_a_jpeg_without_its_metadata(self):
        data = tagged_jpeg()
        self.client.force_login(self.editor)
        response = self.client.post(
            "/en/image-service-manager",
            data={
                "operation": "create",
                "manifest_title": "Folio",
                "files": [SimpleUploadedFile("folio.jpg", data, "image/jpeg")],
            },
            HTTP_HOST=HOST,
        )
        self.assertEqual(response.status_code, 200, response.content)
        stored = self.stored_bytes("folio.jpg")
        self.assertNotIn(b"A caption", stored)
        self.assertIn(b"Artist Name", stored)
        self.assertNotIn(COMMENT, stored)
        self.assertIn(b"Camera maker", stored)
        self.assertEqual(segments(stored)[1], segments(data)[1])
        self.assertEqual(models.File.objects.get().path.name, "uploadedfiles/folio.jpg")

    def test_the_campaign_publishes_a_staged_jpeg_without_metadata_and_keeps_the_staged_one(
        self,
    ):
        data = tagged_jpeg()
        run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=uuid.uuid4(),
            language="en",
            kind="analyses",
        )
        item_id = uuid.uuid4()
        item = MeasurementItem.objects.create(
            id=item_id,
            run=run,
            origin="upload",
            source_name="IMG 1.jpg",
            sha256=item_id.hex * 2,
            size=len(data),
            staged_name=staging.store(run.id, item_id, data, "IMG 1.jpg"),
            nature="image",
        )
        manifests.create(run, "", item)
        (name,) = os.listdir(os.path.join(self.media_root, "uploadedfiles"))
        stored = self.stored_bytes(name)
        self.assertNotIn(b"A caption", stored)
        self.assertIn(b"Artist Name", stored)
        self.assertEqual(segments(stored)[1], segments(data)[1])
        self.assertEqual(staging.read(run.id, item.staged_name), data)
