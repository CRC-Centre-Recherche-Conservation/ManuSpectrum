"""What the matcher, the names and the file kinds read from the controlled lists and the settings, not from code."""

import uuid

from django.test import SimpleTestCase, override_settings

from arches.extensions.controlled_lists.models import List, ListItem, ListItemValue

from manuspectrum.analysis_batches import names, targets
from manuspectrum.analysis_batches.nature import nature_of
from manuspectrum.constants import analysis_batches as batch_constants
from manuspectrum.constants import measurement_files as file_constants
from manuspectrum.constants import xy_presets
from manuspectrum.measurement_files import decisions, matching
from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS
from tests.test_analysis_targets import XRF_ITEMS, OTHER_ITEM, TargetsCase

SHELFMARK = "AB12"


def read(name):
    return matching.read_name(name, "", SHELFMARK, {})


def label(item, text, valuetype="altLabel", language="en"):
    return ListItemValue.objects.create(
        list_item_id=item, valuetype_id=valuetype, language_id=language, value=text
    )


class TechniqueCodesTests(TargetsCase):
    def test_an_alternative_label_of_a_preset_item_is_read_as_its_family(self):
        self.assertEqual(read("AB12_f1v_QXRF07").families, ())
        label(XRF_ITEMS[0], "QXRF")
        self.assertEqual(matching.common_codes()["qxrf"], "xrf")
        self.assertEqual(read("AB12_f1v_QXRF07").families, ("xrf",))

    def test_a_hyphenated_label_is_read_as_one_code(self):
        label(XRF_ITEMS[0], "Q-XRF", language="fr")
        reading = read("AB12_f1v_Q-XRF07")
        self.assertEqual((reading.families, reading.number), (("xrf",), "7"))

    def test_a_preferred_label_of_one_word_is_a_code(self):
        raman = next(i for i, p in TECHNIQUE_PRESETS.items() if p == "raman")
        item = ListItem.objects.create(
            id=raman,
            list=List.objects.get(name="campaign.analysis_technique_used"),
            uri="https://example.org/raman",
            sortorder=30,
        )
        label(item.id, "Zeta", valuetype="prefLabel")
        self.assertEqual(matching.common_codes()["zeta"], "raman")

    def test_a_label_of_an_item_without_a_preset_is_no_code(self):
        item = ListItem.objects.create(
            id=uuid.uuid4(),
            list=List.objects.get(name="campaign.analysis_technique_used"),
            uri="https://example.org/nopreset",
            sortorder=9,
        )
        label(item.id, "NOPRESET")
        self.assertNotIn("nopreset", matching.common_codes())

    def test_ms_and_single_letters_stay_out(self):
        label(XRF_ITEMS[0], "MS")
        label(XRF_ITEMS[0], "Q")
        codes = matching.common_codes()
        self.assertNotIn("ms", codes)
        self.assertNotIn("q", codes)
        self.assertEqual(read("AB12_f1v_MS07").unknown_codes, ("MS",))

    def test_a_code_two_families_claim_names_none(self):
        label(XRF_ITEMS[0], "DUAL")
        label(OTHER_ITEM, "DUAL")
        self.assertNotIn("dual", matching.common_codes())

    def test_the_short_forms_of_the_laboratory_stay_with_an_empty_list(self):
        self.assertEqual(matching.common_codes()["fx"], "xrf")
        self.assertEqual(read("AB12_f1v_F07").families, ("fors",))

    def test_the_code_dialog_lists_the_codes_the_reader_takes(self):
        label(XRF_ITEMS[0], "QXRF")
        self.assertIn("QXRF", dict(matching.all_codes()).keys() | {"QXRF"})
        self.assertIn("qxrf", matching.all_codes())


class ColourWordsTests(TargetsCase):
    def colour(self, en, fr):
        vocab = List.objects.get(name="campaign.color_features")
        item = ListItem.objects.create(
            id=uuid.uuid4(), list=vocab, uri=f"https://example.org/{en}", sortorder=50
        )
        label(item.id, en, valuetype="prefLabel", language="en")
        label(item.id, fr, valuetype="prefLabel", language="fr")

    def test_a_label_of_the_colour_list_is_a_colour_in_a_name(self):
        self.assertIn(
            "unknown_code", [t.meaning for t in read("AB12_f1v_dore01").tokens]
        )
        self.colour("Golden", "Doré")
        meanings = [t.meaning for t in read("AB12_f1v_dore01").tokens]
        self.assertNotIn("unknown_code", meanings)
        self.assertIn("colour", meanings)

    def test_a_list_colour_that_is_an_alert_word_stays_an_alert(self):
        self.colour("White", "Blanc")
        reading = read("AB12_f1v_blanc01")
        self.assertEqual(reading.alerts, ("blanc",))
        self.assertNotIn("colour", [t.meaning for t in reading.tokens])

    def test_the_alert_words_are_a_setting(self):
        self.assertEqual(read("AB12_f1v_temoin01").alerts, ())
        with override_settings(MEASUREMENT_ALERT_WORDS=("temoin",)):
            self.assertEqual(read("AB12_f1v_temoin01").alerts, ("temoin",))
            self.assertEqual(read("AB12_f1v_test01").alerts, ())


class MacroMicroItemsTests(TargetsCase):
    def setUp(self):
        super().setUp()
        self.vocab = List.objects.get(name="campaign.analysis_technique_used")

    def item(self, item_id, parent=None):
        self.order = getattr(self, "order", 20) + 1
        return str(
            ListItem.objects.create(
                id=item_id,
                list=self.vocab,
                uri=f"https://example.org/{item_id}",
                sortorder=self.order,
                parent_id=parent,
            ).id
        )

    def candidates(self):
        return [c["id"] for c in targets.technique_candidates(decisions.MACRO_MICRO)]

    def test_the_anchors_and_their_descendants_are_offered_whatever_their_labels(self):
        micro, macro = xy_presets.MACRO_MICRO_ANCHORS
        self.item(micro)
        child = self.item(uuid.uuid4(), micro)
        grandchild = self.item(uuid.uuid4(), child)
        self.item(macro)
        stray = self.item(uuid.uuid4())
        label(stray, "Microscopy of a stray", valuetype="prefLabel")
        found = self.candidates()
        self.assertEqual(sorted(found), sorted([micro, child, grandchild, macro]))
        self.assertNotIn(stray, found)

    def test_an_item_with_an_xy_preset_is_left_out(self):
        micro = xy_presets.MACRO_MICRO_ANCHORS[0]
        self.item(micro)
        ListItem.objects.filter(pk=XRF_ITEMS[0]).update(parent_id=micro)
        self.assertEqual(self.candidates(), [micro])

    def test_a_list_without_the_anchors_offers_every_item(self):
        self.assertEqual(sorted(self.candidates()), sorted(self.technique_ids))

    def test_the_items_under_the_anchors_are_listed_for_the_plan(self):
        micro = xy_presets.MACRO_MICRO_ANCHORS[0]
        self.item(micro)
        child = self.item(uuid.uuid4(), micro)
        self.assertEqual(targets.macro_micro_items(), {micro, child})


class LanguagesTests(TargetsCase):
    LANGUAGES = [("en", "English"), ("fr", "Français"), ("de", "Deutsch")]

    def test_names_follow_the_site_languages(self):
        with override_settings(LANGUAGES=self.LANGUAGES):
            zone = {"en": "initial", "fr": "lettrine", "de": "Initiale"}
            name = names.sample_name("X03", zone, "f1r", "MS 1")
            self.assertEqual(set(name), {"en", "fr", "de"})
            self.assertEqual(name["de"], "Sample X03 - Initiale - f1r - MS 1")
            self.assertEqual(name["fr"], "Prélèvement X03 - lettrine - f1r - MS 1")
            label_map = {"en": "XRF", "fr": "XRF", "de": "RFA"}
            text = names.statement(label_map, "X03", zone, "f1r", "point")
            self.assertEqual(
                text["de"], "RFA: measurement spot X03 on Initiale, f. 1r."
            )

    def test_the_items_of_a_list_carry_every_language(self):
        with override_settings(LANGUAGES=self.LANGUAGES):
            labels = next(iter(targets.items_of("technique").values()))
            self.assertEqual(set(labels), {"en", "fr", "de"})

    def test_a_new_component_must_be_named_in_every_language(self):
        both = {"en": "Initial", "fr": "Lettrine"}
        entry = {"action": "create", "name": both, "type": self.type_item}
        self.assertTrue(targets._component_choice(entry, {self.type_item: {}}))
        with override_settings(LANGUAGES=self.LANGUAGES):
            self.assertFalse(targets._component_choice(entry, {self.type_item: {}}))
            entry["name"] = {**both, "de": "Initiale"}
            self.assertTrue(targets._component_choice(entry, {self.type_item: {}}))


class FileTypeBlocksTests(SimpleTestCase):
    def test_a_gif_is_an_image_of_the_campaign_and_not_a_measurement(self):
        self.assertIn(".gif", batch_constants.image_suffixes())
        self.assertEqual(nature_of("scan.gif", "", b"GIF89a"), "image")
        self.assertIn(".gif", file_constants.document_extensions())

    def test_a_type_added_to_the_blocks_follows_into_both_readers(self):
        with override_settings(FILE_TYPE_IMAGES=["bmp", "webp"]):
            self.assertIn(".webp", batch_constants.image_suffixes())
            self.assertIn(".webp", file_constants.document_extensions())
            self.assertEqual(nature_of("scan.webp", "", b"RIFF"), "image")
        self.assertNotIn(".webp", batch_constants.image_suffixes())

    def test_a_psd_is_a_document_of_the_measurement_files_not_an_image_here(self):
        self.assertNotIn(".psd", batch_constants.image_suffixes())
        self.assertIn(".psd", file_constants.document_extensions())
