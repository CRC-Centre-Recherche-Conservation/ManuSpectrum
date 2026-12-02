import uuid

from django.contrib.auth.models import User
from django.test import TestCase

from manuspectrum.analysis_batches.sources import images
from manuspectrum.models import MeasurementItem, MeasurementRun

CODES = {"X": "xrf"}
ELEMENTS = (
    "As",
    "Ca",
    "Cu",
    "Fe",
    "Hg",
    "K",
    "Mn",
    "Pb",
    "S",
    "Si",
    "Sn",
    "Ti",
    "Zn",
    "Au",
)


class ImagesSourceTests(TestCase):
    def setUp(self):
        user = User.objects.create_user("img", password="x")
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=user,
            document_id=uuid.uuid4(),
            language="en",
            kind="analyses",
        )

    def image(self, name, relative_dir=""):
        return MeasurementItem.objects.create(
            run=self.run,
            origin="upload",
            source_name=name,
            relative_dir=relative_dir,
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            state="prepared",
            outcome="csv",
            nature="image",
        )

    def test_fourteen_maps_of_one_scan_are_one_imaging_partial(self):
        items = [self.image(f"S1_f1v_map2-{e}.png") for e in ELEMENTS]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(left, [])
        (partial,) = partials
        self.assertEqual(partial.kind, "imaging")
        self.assertEqual(partial.code, "S1_f1v_map2")
        self.assertEqual(partial.folio, "1v")
        self.assertEqual(len(partial.item_ids), 14)
        self.assertEqual(
            partial.item_ids,
            tuple(str(i.id) for i in sorted(items, key=lambda i: i.source_name)),
        )
        self.assertEqual(
            [c.value for c in partial.claims if c.field == "code"], ["S1_f1v_map2"]
        )

    def test_a_group_anchors_every_image_in_order(self):
        items = [self.image(f"S1_f1v_map2-{e}.png") for e in ("As", "Ca", "Cu")]
        (partial,) = images.partials(items, "", CODES)[0]
        self.assertEqual(partial.anchors, tuple(f"item:{i}" for i in partial.item_ids))

    def test_numbered_camera_files_are_not_grouped(self):
        items = [self.image(f"IMG_{n:04d}.jpg") for n in range(1, 5)]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 4)

    def test_numbered_measurement_images_are_not_grouped(self):
        items = [self.image(f"S1_f1v_X0{n}.jpg") for n in range(1, 4)]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 3)

    def test_two_photos_are_left_ungrouped(self):
        items = [self.image("S1_f1v_photo-a.jpg"), self.image("S1_f1v_photo-b.jpg")]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(left, [str(i.id) for i in items])

    def test_maps_of_two_folders_are_two_acquisitions(self):
        items = [
            self.image(f"S1_f1v_map2-{e}.png", folder)
            for folder in ("scanA", "scanB")
            for e in ("As", "Ca", "Cu")
        ]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(left, [])
        self.assertEqual(len(partials), 2)
        self.assertEqual({p.claims[0].locator for p in partials}, {"scanA", "scanB"})
        self.assertTrue(all(len(p.item_ids) == 3 for p in partials))

    def test_a_known_code_in_the_key_gives_a_technique_claim(self):
        items = [self.image(f"S1_f1v_X3-{e}.png") for e in ("As", "Ca", "Cu")]
        (partial,) = images.partials(items, "", CODES)[0]
        self.assertEqual(partial.family, "xrf")
        self.assertEqual(partial.number, "3")
        technique = [c for c in partial.claims if c.field == "technique"]
        self.assertEqual([c.value for c in technique], ["xrf"])

    def test_a_stack_named_by_wavelength_is_one_imaging_partial(self):
        items = [self.image(f"S1_f1v_ms-{w}nm.tif") for w in (365, 450, 550, 850, 940)]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(left, [])
        (partial,) = partials
        self.assertEqual((partial.kind, partial.code), ("imaging", "S1_f1v_ms"))
        self.assertEqual(len(partial.item_ids), 5)

    def test_a_stack_named_by_band_is_one_imaging_partial(self):
        items = [self.image(f"S1_f1v_{band}.tif") for band in ("UV", "Vis", "IR")]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(left, [])
        self.assertEqual(len(partials), 1)
        self.assertEqual(len(partials[0].item_ids), 3)

    def test_a_stack_named_by_bare_wavelength_is_one_imaging_partial(self):
        items = [self.image(f"S1_f1v_{w}.tif") for w in (365, 450, 940)]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(left, [])
        self.assertEqual(len(partials), 1)

    def test_photos_numbered_one_after_another_stay_apart(self):
        items = [self.image(f"P_{n}.jpg") for n in (1, 2, 3)]
        items += [self.image(f"IMG_{n:04d}.jpg") for n in (1, 2, 3)]
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 6)
