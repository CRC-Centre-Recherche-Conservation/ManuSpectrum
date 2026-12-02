from django.test import SimpleTestCase

from manuspectrum.analysis_batches import names

NO_ZONE = {"en": "", "fr": ""}
TECHNIQUE = {"en": "Portable XRF", "fr": "Fluorescence X portable"}


class FolioTextTests(SimpleTestCase):
    def test_a_page_key_gets_the_prefix(self):
        for key, expected in [
            ("12v", "f12v"),
            ("31r", "f31r"),
            ("5", "f5"),
            ("12bisv", "f12bisv"),
            ("12bis", "f12bis"),
            ("3r-4v", "f3r-4v"),
        ]:
            self.assertEqual(names.folio_text(key), expected, key)

    def test_anything_else_is_returned_as_written_and_stripped(self):
        self.assertEqual(names.folio_text("  Front cover "), "Front cover")
        self.assertEqual(names.folio_text("f12v"), "f12v")
        self.assertEqual(names.folio_text(""), "")
        self.assertEqual(names.folio_text(None), "")


class ZonePartTests(SimpleTestCase):
    def test_the_zone_is_the_component_name_without_page_and_shelfmark(self):
        self.assertEqual(
            names.zone_part("Lettrine « ET » - f31v - MS 1", "f31v", "MS 1"),
            "lettrine « ET »",
        )

    def test_only_a_leading_letter_before_lower_case_or_a_space_is_lowered(self):
        self.assertEqual(names.zone_part('"ET" initial', "", ""), '"ET" initial')
        self.assertEqual(names.zone_part("XRF map", "", ""), "XRF map")
        self.assertEqual(names.zone_part("Initial", "", ""), "initial")
        self.assertEqual(names.zone_part("A initial", "", ""), "a initial")

    def test_the_document_has_no_zone(self):
        self.assertEqual(names.zone_part("", "f31v", "MS 1"), "")

    def test_a_name_without_the_suffix_is_kept(self):
        self.assertEqual(names.zone_part("Miniature", "f31v", "MS 1"), "miniature")


class AnalysisNameTests(SimpleTestCase):
    def test_the_name_has_four_parts_and_only_the_zone_is_translated(self):
        name = names.analysis_name(
            "X03",
            {"en": '"ET" initial', "fr": "lettrine « ET »"},
            "f31v",
            "BM Avranches MS 59",
        )
        self.assertEqual(name["en"], 'X03 - "ET" initial - f31v - BM Avranches MS 59')
        self.assertEqual(
            name["fr"], "X03 - lettrine « ET » - f31v - BM Avranches MS 59"
        )

    def test_a_row_on_the_document_has_three_parts(self):
        self.assertEqual(
            names.analysis_name("X03", NO_ZONE, "f31v", "MS 1")["fr"],
            "X03 - f31v - MS 1",
        )

    def test_every_empty_part_leaves_no_separator(self):
        zone = {"en": "initial", "fr": "lettrine"}
        cases = [
            (
                ("X03", zone, "", "MS 1"),
                "X03 - initial - MS 1",
                "X03 - lettrine - MS 1",
            ),
            (("X03", zone, "f1r", ""), "X03 - initial - f1r", "X03 - lettrine - f1r"),
            (("X03", zone, "", ""), "X03 - initial", "X03 - lettrine"),
            (("X03", NO_ZONE, "", "MS 1"), "X03 - MS 1", "X03 - MS 1"),
            (("X03", NO_ZONE, "f1r", ""), "X03 - f1r", "X03 - f1r"),
            (("X03", NO_ZONE, "", ""), "X03", "X03"),
            (
                ("", zone, "f1r", "MS 1"),
                "initial - f1r - MS 1",
                "lettrine - f1r - MS 1",
            ),
        ]
        for args, en, fr in cases:
            name = names.analysis_name(*args)
            self.assertEqual((name["en"], name["fr"]), (en, fr), args)

    def test_parts_are_stripped(self):
        name = names.analysis_name(
            " X03 ", {"en": " a ", "fr": " b "}, " f1r ", " MS 1 "
        )
        self.assertEqual(
            name, {"en": "X03 - a - f1r - MS 1", "fr": "X03 - b - f1r - MS 1"}
        )


class SampleAndComponentNameTests(SimpleTestCase):
    def test_a_sample_is_named_in_both_languages(self):
        zone = {"en": "initial", "fr": "lettrine"}
        name = names.sample_name("X03", zone, "f31v", "MS 1")
        self.assertEqual(name["en"], "Sample X03 - initial - f31v - MS 1")
        self.assertEqual(name["fr"], "Prélèvement X03 - lettrine - f31v - MS 1")

    def test_a_sample_on_the_document_has_no_zone_part(self):
        name = names.sample_name("X03", NO_ZONE, "", "MS 1")
        self.assertEqual(name["en"], "Sample X03 - MS 1")
        self.assertEqual(name["fr"], "Prélèvement X03 - MS 1")

    def test_a_component_carries_its_page_and_shelfmark(self):
        name = names.component_name({"en": "Initial", "fr": "Lettrine"}, "f31v", "MS 1")
        self.assertEqual(name["en"], "Initial - f31v - MS 1")
        self.assertEqual(name["fr"], "Lettrine - f31v - MS 1")

    def test_a_component_without_folio_or_shelfmark(self):
        name = names.component_name({"en": "Initial", "fr": "Lettrine"}, "", "")
        self.assertEqual(name, {"en": "Initial", "fr": "Lettrine"})


class StatementTests(SimpleTestCase):
    def test_the_statement_drops_the_clauses_it_cannot_fill(self):
        text = names.statement(TECHNIQUE, "X03", NO_ZONE, "", "point")
        self.assertEqual(text["fr"], "Fluorescence X portable : point de mesure X03.")
        self.assertEqual(text["en"], "Portable XRF: measurement spot X03.")

    def test_the_full_statement(self):
        zone = {"en": "initial", "fr": "lettrine"}
        text = names.statement(TECHNIQUE, "X03", zone, "f31v", "point")
        self.assertEqual(
            text["en"], "Portable XRF: measurement spot X03 on initial, f. 31v."
        )
        self.assertEqual(
            text["fr"],
            "Fluorescence X portable : point de mesure X03 sur lettrine, f. 31v.",
        )

    def test_the_folio_clause_alone(self):
        text = names.statement(TECHNIQUE, "X03", NO_ZONE, "31v", "point")
        self.assertEqual(text["en"], "Portable XRF: measurement spot X03, f. 31v.")

    def test_the_imaging_statement(self):
        zone = {"en": "initial", "fr": "lettrine"}
        text = names.statement(TECHNIQUE, "M01", zone, "f31v", "imaging")
        self.assertEqual(text["en"], "Portable XRF: imaging M01 on initial, f. 31v.")
        self.assertEqual(
            text["fr"],
            "Fluorescence X portable : imagerie M01 sur lettrine, f. 31v.",
        )


class PointIdentifierTests(SimpleTestCase):
    def test_what_is_a_point_identifier(self):
        for value, expected in [
            ("f31v-P08", True),
            ("doc-P03", True),
            ("f1r-P100", True),
            (" doc-P03 ", True),
            ("X03", False),
            ("prot44", False),
            ("P03", False),
            ("FT-IR", False),
            ("f1r-P1", False),
            ("S1-P03", False),
            ("f12v-13r-P02", True),
            ("", False),
        ]:
            self.assertIs(names.is_point_identifier(value), expected, value)

    def test_a_folio_that_is_not_a_page_numbers_spots_of_the_document(self):
        self.assertEqual(names.point_identifier("upper board", set()), "doc-P01")
        self.assertTrue(
            names.is_point_identifier(names.point_identifier("f12v-13r", set()))
        )

    def test_spot_numbers_continue_those_of_the_page(self):
        self.assertEqual(
            names.point_identifier("f31v", {"f31v-P01", "f31v-P07", "f2r-P09"}),
            "f31v-P08",
        )

    def test_the_first_is_one(self):
        self.assertEqual(names.point_identifier("f31v", set()), "f31v-P01")
        self.assertEqual(names.point_identifier("f31v", {"f2r-P09", "X03"}), "f31v-P01")

    def test_numbers_pass_ninety_nine(self):
        self.assertEqual(names.point_identifier("f1r", {"f1r-P99"}), "f1r-P100")
        self.assertEqual(names.point_identifier("f1r", {"f1r-P100"}), "f1r-P101")

    def test_without_folio_the_prefix_is_doc(self):
        self.assertEqual(names.point_identifier("", set()), "doc-P01")
        self.assertEqual(
            names.point_identifier(None, {"doc-P03", "f1r-P09"}), "doc-P04"
        )

    def test_a_longer_prefix_does_not_count(self):
        self.assertEqual(
            names.point_identifier("f1r", {"xf1r-P05", "f1r-P02"}), "f1r-P03"
        )
