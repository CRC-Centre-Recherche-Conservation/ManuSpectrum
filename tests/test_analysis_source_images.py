import uuid
from dataclasses import replace

from django.contrib.auth.models import User
from django.test import TestCase

from arches.extensions.controlled_lists.models import ListItemValue

from manuspectrum.analysis_batches import closeups
from manuspectrum.analysis_batches.sources import images
from manuspectrum.analysis_batches.sources.base import Partial
from manuspectrum.measurement_files import decisions
from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS
from manuspectrum.models import MeasurementItem, MeasurementRun
from tests.test_analysis_targets import make_list
from tests.test_measurement_catalogue import CatalogueCase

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


class ImagesCase(TestCase):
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


class ImagesSourceTests(ImagesCase):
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


class FolderAcquisitionTests(ImagesCase):
    def maps(self, names, folder="MAXRF/f1"):
        return [self.image(name, folder) for name in names]

    def test_maps_named_by_element_in_a_subfolder_are_one_group_coded_by_the_folder(
        self,
    ):
        items = self.maps(["Fe.png", "Cu.png", "Pb.png"])
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(left, [])
        (partial,) = partials
        self.assertEqual((partial.kind, partial.code), ("imaging", "f1"))
        self.assertEqual(partial.grouping, "folder")
        self.assertEqual(
            partial.item_ids,
            tuple(str(i.id) for i in sorted(items, key=lambda i: i.source_name)),
        )
        self.assertEqual(partial.anchors, tuple(f"item:{i}" for i in partial.item_ids))
        self.assertEqual([c.value for c in partial.claims if c.field == "code"], ["f1"])

    def test_two_images_make_no_folder_group(self):
        items = self.maps(["Fe.png", "Cu.png"])
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 2)

    def test_the_drop_root_makes_no_folder_group(self):
        items = self.maps(["Fe.png", "Cu.png", "Pb.png"], "")
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 3)

    def test_consecutive_numbers_make_no_folder_group(self):
        items = self.maps(["1.png", "2.png", "3.png"])
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 3)

    def test_names_that_are_measurement_codes_make_no_folder_group(self):
        items = self.maps(["X01.png", "X02.png", "X03.png"])
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 3)

    def test_a_split_anchor_sends_the_images_back_to_the_isolated_rule(self):
        items = self.maps(["Fe.png", "Cu.png", "Pb.png"])
        splits = [{"anchors": [f"item:{items[0].id}", f"item:{items[1].id}"]}]
        partials, left = images.partials(items, "", CODES, splits)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 3)

    def test_a_split_of_another_folder_leaves_this_one_grouped(self):
        items = self.maps(["Fe.png", "Cu.png", "Pb.png"])
        partials, _left = images.partials(items, "", CODES, [{"anchors": ["item:x"]}])
        self.assertEqual(len(partials), 1)

    def test_macro_photos_naming_a_measurement_make_no_folder_group(self):
        items = self.maps(
            ["X3_f12v_macro.jpg", "X4_f12v_macro.jpg", "X5_f12v_macro.jpg"], "photos"
        )
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 3)

    def test_plain_words_in_a_subfolder_make_no_folder_group(self):
        items = self.maps(["front.jpg", "back.jpg", "spine.jpg"], "Macro")
        partials, left = images.partials(items, "", CODES)
        self.assertEqual(partials, [])
        self.assertEqual(len(left), 3)

    def test_bands_in_a_subfolder_are_one_folder_group(self):
        items = self.maps(["UV.png", "VIS.png", "NIR.png"], "MSI")
        (partial,) = images.partials(items, "", CODES)[0]
        self.assertEqual(partial.grouping, "folder")

    def test_wavelength_bands_are_one_folder_group(self):
        items = self.maps(["365nm.jpg", "450nm.jpg", "940nm.jpg"], "MSI/f1")
        (partial,) = images.partials(items, "", CODES)[0]
        self.assertEqual((partial.grouping, partial.code), ("folder", "f1"))

    def test_single_letters_that_are_not_elements_make_no_folder_group(self):
        for names in (["A.jpg", "B.jpg", "C.jpg"], ["Ab.jpg", "Ok.jpg", "Up.jpg"]):
            partials, left = images.partials(self.maps(names, "Macro"), "", CODES)
            self.assertEqual((partials, len(left)), ([], 3), names)

    def test_images_another_rule_groups_are_not_taken(self):
        items = self.maps([f"S1_f1v_map2-{e}.png" for e in ("As", "Ca", "Cu")])
        partials, left = images.partials(items, "", CODES)
        self.assertEqual([p.code for p in partials], ["S1_f1v_map2"])
        self.assertEqual(partials[0].grouping, "")


MEASURE = Partial(
    code="S1_f12v_X01",
    family="xrf",
    number="1",
    folio="12v",
    stem="s1_f12v_x01",
    item_ids=("measure-1",),
    anchors=("item:measure-1",),
)
LIMITS = closeups.Limits(
    suffixes=(".jpg", ".jpeg", ".png", ".bmp"), max_bytes=1000, max_files=2
)


class IsolatedImageTests(ImagesCase):
    """The images that form no group: a view of the measurement their name codes, else an analysis of their own."""

    def place(self, names, found=(MEASURE,), choices=None, limits=LIMITS, **fields):
        items = [self.image(name) for name in names]
        for item in items:
            for key, value in fields.items():
                setattr(item, key, value)
        return items, images.place_isolated(
            list(found), items, choices or {}, limits, "", CODES
        )

    def test_a_name_carrying_the_code_of_a_measurement_attaches_the_image(self):
        (item,), (found, targets, _) = self.place(["S1_f12v_X01_loupe.jpg"])
        (partial,) = found
        self.assertEqual(partial.item_ids, ("measure-1", str(item.id)))
        self.assertEqual(partial.anchors, ("item:measure-1", f"item:{item.id}"))
        self.assertEqual(targets, {str(item.id): "S1_f12v_X01"})

    def test_a_name_without_a_measurement_is_an_analysis_of_its_own(self):
        (item,), (found, targets, _) = self.place(["S1_f12v_X09_loupe.jpg"])
        self.assertEqual(found[0], MEASURE)
        (own,) = found[1:]
        self.assertEqual((own.kind, own.family, own.number), ("imaging", None, None))
        self.assertEqual(own.item_ids, (str(item.id),))
        self.assertEqual(own.anchors, (f"item:{item.id}",))
        self.assertEqual(own.folio, "12v")
        self.assertEqual(targets, {str(item.id): None})
        by_field = {c.field: c for c in own.claims}
        self.assertEqual(by_field["technique"].value, decisions.MACRO_MICRO)
        self.assertEqual(by_field["code"].value, "S1_f12v_X09_loupe")

    def test_the_person_may_make_an_attached_image_an_analysis_of_its_own(self):
        item = self.image("S1_f12v_X01_loupe.jpg")
        found, _, _ = images.place_isolated(
            [MEASURE], [item], {str(item.id): "own"}, LIMITS, "", CODES
        )
        self.assertEqual(found[0], MEASURE)
        self.assertEqual(found[1].item_ids, (str(item.id),))

    def test_attach_without_a_measurement_of_that_name_is_an_analysis_of_its_own(self):
        item = self.image("S1_f12v_X09_loupe.jpg")
        found, _, _ = images.place_isolated(
            [MEASURE], [item], {str(item.id): "attach"}, LIMITS, "", CODES
        )
        self.assertEqual(found[1].kind, "imaging")

    def test_an_image_the_card_refuses_by_format_is_set_aside_with_the_reason(self):
        (item,), (found, targets, refused) = self.place(["S1_f12v_X01_loupe.tif"])
        self.assertEqual(found, [MEASURE])
        self.assertEqual(refused, {str(item.id): "closeup_format"})

    def test_an_image_over_the_card_size_is_set_aside_with_the_reason(self):
        (item,), (found, _, refused) = self.place(["S1_f12v_X01_loupe.jpg"], size=1001)
        self.assertEqual(found, [MEASURE])
        self.assertEqual(refused, {str(item.id): "closeup_too_large"})

    def test_an_image_of_no_measurement_the_card_refuses_is_set_aside_too(self):
        (item,), (found, _, refused) = self.place(["S1_f12v_X09_loupe.tif"])
        self.assertEqual(found, [MEASURE])
        self.assertEqual(refused, {str(item.id): "closeup_format"})

    def test_an_image_the_card_takes_is_not_refused(self):
        _, (_, _, refused) = self.place(["S1_f12v_X09_loupe.jpg"])
        self.assertEqual(refused, {})

    def test_the_widget_count_keeps_the_first_images_by_name(self):
        names = [f"S1_f12v_X01_{w}.jpg" for w in ("a", "b", "c")]
        items, (found, targets, _) = self.place(names)
        self.assertEqual(
            found[0].item_ids, ("measure-1", *(str(i.id) for i in items[:2]))
        )
        self.assertEqual(found[1].item_ids, (str(items[2].id),))

    def test_two_measurements_with_that_code_are_no_target(self):
        twin = replace(MEASURE, stem="s1_f12v_x01_bis", item_ids=("measure-2",))
        (item,), (found, _, _) = self.place(
            ["S1_f12v_X01_loupe.jpg"], found=(MEASURE, twin)
        )
        self.assertEqual(found[:2], [MEASURE, twin])
        self.assertEqual(found[2].item_ids, (str(item.id),))

    def test_a_measurement_on_another_page_is_no_target(self):
        _, (found, _, _) = self.place(["S1_f13r_X01_loupe.jpg"])
        self.assertEqual(len(found), 2)


MAXRF_ITEM, MSI_ITEM, POINT_ITEM = (str(uuid.uuid4()) for _ in range(3))
XRF_POINT_ITEM = next(i for i, p in TECHNIQUE_PRESETS.items() if p == "xrf")


class FolderTechniqueTests(CatalogueCase):
    """The technique of a folder group is read from every segment of its path."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_list(
            cls,
            ("analysis", "analysis_technique_used"),
            [
                (
                    MAXRF_ITEM,
                    "macro X-ray fluorescence imaging",
                    "imagerie par fluorescence X macro",
                ),
                (MSI_ITEM, "multispectral imaging", "imagerie multispectrale"),
                (XRF_POINT_ITEM, "XRF", "FX"),
                (POINT_ITEM, "Other", "Autre"),
            ],
        )
        for item, text in (
            (MAXRF_ITEM, "MA-XRF"),
            (MSI_ITEM, "MSI"),
            (MSI_ITEM, "SHARED"),
            (MAXRF_ITEM, "SHARED"),
            (XRF_POINT_ITEM, "XRF-PT"),
        ):
            ListItemValue.objects.create(
                list_item_id=item, valuetype_id="altLabel", language_id="en", value=text
            )

    def setUp(self):
        super().setUp()
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.document.pk,
            language="en",
            kind="analyses",
        )

    def folder_partial(self, folder, names=("Fe.png", "Cu.png", "Pb.png")):
        items = [
            MeasurementItem.objects.create(
                run=self.run,
                origin="upload",
                source_name=name,
                relative_dir=folder,
                sha256=uuid.uuid4().hex + uuid.uuid4().hex,
                size=1,
                state="prepared",
                outcome="csv",
                nature="image",
            )
            for name in names
        ]
        (partial,) = images.partials(items, "", CODES)[0]
        return partial

    def claims(self, partial, field):
        return [c.value for c in partial.claims if c.field == field]

    def test_a_segment_naming_an_imaging_technique_is_claimed(self):
        partial = self.folder_partial("MAXRF/f1")
        self.assertEqual(self.claims(partial, "technique"), [MAXRF_ITEM])
        self.assertEqual(self.claims(partial, "folio"), ["1"])
        self.assertIsNone(partial.family)

    def test_the_leaf_read_as_a_family_code_claims_no_technique(self):
        partial = self.folder_partial("X/f1")
        self.assertEqual(self.claims(partial, "technique"), [])
        self.assertEqual(self.claims(partial, "folio"), ["1"])
        self.assertIsNone(partial.family)

    def test_a_multispectral_folder_claims_its_technique_when_the_list_has_it(self):
        partial = self.folder_partial("MSI/f2", ("UV.png", "VIS.png", "NIR.png"))
        self.assertEqual(self.claims(partial, "technique"), [MSI_ITEM])

    def test_a_segment_naming_a_point_technique_claims_nothing(self):
        partial = self.folder_partial("XRF/f1")
        self.assertEqual(self.claims(partial, "technique"), [])

    def test_a_segment_is_matched_without_hyphens_case_or_spaces(self):
        partial = self.folder_partial("scans/ma xrf/f3")
        self.assertEqual(self.claims(partial, "technique"), [MAXRF_ITEM])

    def test_an_alternate_label_shared_by_two_items_names_none(self):
        partial = self.folder_partial("SHARED/f1")
        self.assertEqual(self.claims(partial, "technique"), [])

    def test_an_alternate_label_of_a_point_technique_claims_nothing(self):
        partial = self.folder_partial("XRF-PT/f1")
        self.assertEqual(self.claims(partial, "technique"), [])
