from django.test import SimpleTestCase

from manuspectrum.measurement_files import matching
from manuspectrum.measurement_files.catalogue import AnalysisCard
from tests import matching_fixtures

SHELFMARK = "AB12"


def setUpModule():
    global _patches
    _patches = matching_fixtures.patches()


def tearDownModule():
    matching_fixtures.stop(_patches)


def card(card_id, name, preset, sources=None, editable=True):
    return AnalysisCard(
        id=card_id,
        name=name,
        technique_ids=(),
        technique_label={},
        technique_preset=preset,
        folio_sources=tuple(sources if sources is not None else [name]),
        files=(),
        parent_tile_id=None,
        projects=(),
        editable=editable,
    )


CARDS = [
    card("a1", "AB12 f126v F21", "fors"),
    card("a2", "AB12 f1 F07", "fors"),
    card("a3", "AB12 f1v F07", "fors"),
    card("a4", "AB12 f1v IR07", "ftir"),
    card("a5", "AB12 f1v XRF 01", "xrf"),
    card("a6", "AB12 f31v IR09", "ftir"),
    card("a7", "AB12 f31v F09", "fors"),
    card("a8", "AB12 f1v F11", "fors"),
    card("a9", "AB12 f40 F05", "fors"),
    card("a10", "AB12 f40 F05", "fors"),
    card("a11", "AB12 f50 IR03", "ftir_reflection"),
    card("a12", "AB12 f60 F02", "fors", editable=False),
    card("a13", "F21", "fors", sources=["F21", "f77r"]),
    card("a14", "AB12 f42 IR05", "ftir_reflection"),
    card("a15", "X03 f55v AB12", "xrf", sources=["X03 f55v AB12", "f54r AB12"]),
]


def run(name, content, relative_dir="", codes=None, cards=CARDS):
    codes = codes or {}
    reading = matching.read_name(name, relative_dir, SHELFMARK, codes)
    return matching.propose(reading, content, cards, codes, shelfmark=SHELFMARK)


class ProposalTests(SimpleTestCase):
    def test_table(self):
        cases = [
            ("Ab12-f126v-F21", "fors", "", {}, "a1", None),
            ("AB12_f1_F07", "fors", "", {}, "a2", None),
            ("Ab12f1v_Ff07", "fors", "", {}, None, "unknown_codes"),
            ("Ab12f1v_Ff07", "fors", "", {"ff": "fors"}, "a3", None),
            ("Ab12f1v_Ffsc11test", "fors", "", {}, None, "unknown_codes"),
            ("Ab12f1v_Ffsc11test", "fors", "", {"ffsc": "fors"}, None, "name_alert"),
            ("Ab12f1v_Ffsc11test", "fors", "", {"ffsc": "ignore"}, None, "name_alert"),
            ("Ab12f31v_09b_rouge_64sc.0", "ftir", "", {}, "a6", "to_confirm"),
            ("2031-0042-AB12-f1V-bleu-X01_spectrum.mca", "xrf", "", {}, "a5", None),
            ("AB12_F07", "fors", "f1v", {}, "a3", None),
            ("F11", "fors", "AB12/f1v/FORS", {}, "a8", None),
            ("AB12_f1v_07", "fors", "FORS", {}, "a3", None),
            ("AB12_f1v_07", "ftir", "", {}, "a4", None),
            ("XY99_f1v_F07", "fors", "", {}, None, "other_shelfmark"),
            ("Ms60-f1v-F07", "fors", "", {}, None, "other_shelfmark"),
            ("AB12_f40_F05", "fors", "", {}, None, "near_name"),
            ("AB12_f50_IR03", "ftir_reflection", "", {}, "a11", None),
            ("AB12_f50_IR03", "ftir", "", {}, "a11", None),
            ("AB12_f1v_F07", "ftir", "", {}, None, "format_vs_technique"),
            ("AB12_f31v_09", "ftir", "", {}, "a6", None),
            ("AB12_f31v_09", "fors", "", {}, "a7", None),
            ("AB12_F07", "fors", "", {}, None, "no_analysis"),
            ("AB12_f1_F99", "fors", "", {}, None, "no_analysis"),
            ("AB12_f1_F07", None, "", {}, "a2", None),
            ("AB12_f1v_07", None, "", {}, None, "no_analysis"),
            ("AB12_f1_F07_blanc", "fors", "", {}, None, "name_alert"),
            ("AB12_f1_F07_ref", "fors", "", {}, None, "name_alert"),
            ("AB12_f1_F07_Test", "fors", "", {}, None, "name_alert"),
            ("2031-0042_AB12_f1_F07", "fors", "", {}, "a2", None),
            ("ab-12_f1_F07", "fors", "", {}, "a2", None),
            ("AB 12 f1 F07.spx", "fors", "", {}, "a2", None),
            ("f1v_F07", "fors", "", {}, "a3", None),
            ("AB12_F1V_F07", "fors", "", {}, "a3", None),
            ("AB12_f1_09b", "fors", "", {}, None, "no_analysis"),
            ("AB12_f1_F007", "fors", "", {}, "a2", None),
            ("AB12_f1_FORS046", "fors", "", {}, None, "no_analysis"),
            ("AB12_f126v_FORS021", "fors", "", {}, "a1", None),
            ("AB12_f60_F02", "fors", "", {}, None, "no_analysis"),
            ("AB12_f77r_F21", "fors", "", {}, "a13", None),
            ("AB12_f126v_F21", "fors", "batch\\day", {}, "a1", None),
            ("AB12_f1_F07", "xrf", "", {}, None, "format_vs_technique"),
            ("AB12_f1v_pointe_3", "fors", "", {}, None, "unknown_codes"),
            ("", "fors", "", {}, None, "no_analysis"),
            ("AB12f42_05_bleu.0", "ftir_reflection", "", {}, "a14", None),
            (
                "2020-0401-AB12-f55V-parchemin-X03_spectrum.mca",
                "xrf",
                "",
                {},
                "a15",
                None,
            ),
            (
                "2020-0401-AB12-f54r-parchemin-X03_spectrum.mca",
                "xrf",
                "",
                {},
                "a15",
                None,
            ),
            ("AB12_f42_F05", "ftir_reflection", "", {}, None, "format_vs_technique"),
            ("AB12_f1v_F07", "fors", "f2r", {}, None, "no_analysis"),
            ("AB12_f1v_F07", "fors", "f1v", {}, "a3", None),
            ("AB12_f1_F07_IR07", "fors", "", {}, None, "format_vs_technique"),
            ("AB12_f1_F07_F08", "fors", "", {}, "a2", "to_confirm"),
            ("AB12_f1v_07", "xrf", "", {}, None, "format_vs_technique"),
            ("AB12_fol_F07", "fors", "", {}, None, "no_analysis"),
        ]
        for name, content, folder, codes, expected, cause in cases:
            with self.subTest(name=name, content=content, folder=folder):
                proposal = run(name, content, folder, codes)
                self.assertEqual(proposal.analysis_id, expected)
                self.assertEqual(proposal.cause, cause)

    def test_two_cards_fit_proposes_nothing(self):
        proposal = run("AB12_f40_F05", "fors")
        self.assertIsNone(proposal.analysis_id)
        self.assertEqual(proposal.candidates, ("a10", "a9"))

    def test_a_single_close_candidate_is_proposed_to_be_confirmed(self):
        proposal = run("Ab12f31v_09b_rouge_64sc.0", "ftir")
        self.assertEqual(
            (proposal.analysis_id, proposal.cause, proposal.candidates),
            ("a6", "to_confirm", ("a6",)),
        )

    def test_a_single_candidate_with_two_numbers_is_proposed_to_be_confirmed(self):
        reading = matching.read_name("AB12_f1_F07_F08", "", SHELFMARK, {})
        keyed = matching.keyed_cards(CARDS, {}, SHELFMARK)
        one = [(c, k) for c, k in keyed if c.id == "a2"]
        proposal = matching.propose(reading, "fors", CARDS, {}, SHELFMARK, one)
        self.assertEqual((proposal.analysis_id, proposal.cause), ("a2", "to_confirm"))

    def test_two_candidates_with_two_numbers_stay_a_similar_name(self):
        cards = [
            card("b1", "AB12 f1 F07", "fors"),
            card("b2", "AB12 f1 F08", "fors"),
        ]
        proposal = run("AB12_f1_F07_F08", "fors", cards=cards)
        self.assertEqual(
            (proposal.analysis_id, proposal.cause, proposal.candidates),
            (None, "near_name", ("b1", "b2")),
        )

    def test_no_candidate_proposes_nothing(self):
        proposal = run("AB12_f1_F99", "fors")
        self.assertEqual((proposal.analysis_id, proposal.cause), (None, "no_analysis"))

    def test_format_mismatch_names_candidates(self):
        proposal = run("AB12_f1v_F07", "ftir")
        self.assertEqual(proposal.candidates, ("a3",))

    def test_no_card_at_all(self):
        proposal = run("AB12_f1_F07", "fors", cards=[])
        self.assertEqual(proposal.cause, "no_analysis")


class GluedLetterTests(SimpleTestCase):
    def read(self, name):
        return matching.read_name(name, "", SHELFMARK, {})

    def test_a_letter_glued_to_the_number_of_a_code_is_a_near_name(self):
        for name in (
            "AB12_f1v_XRF_01a",
            "AB12_f1v_XRF01a",
            "AB12_f1v_XRF 01a",
            "AB12_f1_F07b",
            "AB12_f1v_XRF01f",
            "AB12_f1v_XRF01x",
            "AB12_f1v_XRF01r",
        ):
            with self.subTest(name=name):
                reading = self.read(name)
                self.assertTrue(reading.near)
        proposal = run("AB12_f1v_XRF01a", "xrf")
        self.assertEqual((proposal.analysis_id, proposal.cause), ("a5", "to_confirm"))
        proposal = run("AB12_f1_F07b", "fors")
        self.assertEqual((proposal.analysis_id, proposal.cause), ("a2", "to_confirm"))

    def test_a_one_letter_code_of_the_user_as_last_letter_is_a_near_name(self):
        reading = matching.read_name("AB12_f1v_XRF01b", "", SHELFMARK, {"b": "xrf"})
        self.assertTrue(reading.near)

    def test_the_letter_joins_the_code_token(self):
        reading = self.read("AB12_f1v_XRF01a")
        code = [t for t in reading.tokens if t.meaning == "code"]
        self.assertEqual([t.piece for t in code], ["XRF01a"])
        self.assertEqual(reading.pairs, (("xrf", "1"),))
        self.assertEqual(reading.pairs, self.read("AB12_f1v_XRF01").pairs)

    def test_what_is_not_a_glued_letter_stays_exact(self):
        for name in (
            "AB12_f1v_XRF_01",
            "AB12_f1v_XRF_01_a",
            "AB12_f1v_XRF01sc",
            "AB12_f1v_XRF01scans",
            "AB12_f1v_XRF01ab",
        ):
            with self.subTest(name=name):
                self.assertFalse(self.read(name).near)

    def test_a_folio_side_already_taken_is_not_a_glued_letter(self):
        reading = self.read("AB12_f1v_F07")
        self.assertFalse(reading.near)
        self.assertEqual(reading.folio, "f1v")

    def test_an_analysis_name_reads_the_same_numbers_with_or_without_the_letter(self):
        plain = matching.analysis_keys(
            card("x", "AB12 f1v XRF 01", "xrf"), {}, SHELFMARK
        )
        glued = matching.analysis_keys(
            card("y", "AB12 f1v XRF 01", "xrf", sources=["AB12 f1v XRF 01a"]),
            {},
            SHELFMARK,
        )
        self.assertEqual(plain.numbers, glued.numbers)
        self.assertEqual(glued.numbers, frozenset({"1"}))


class FolioConflictTests(SimpleTestCase):
    def test_a_folio_in_the_name_and_another_in_the_folder_is_no_folio(self):
        reading = matching.read_name("AB12_f1v_F07", "f2r", SHELFMARK, {})
        self.assertIsNone(reading.folio)

    def test_a_folio_word_with_no_number_after_it_stays_a_word(self):
        reading = matching.read_name("AB12_fol_F07", "", SHELFMARK, {})
        self.assertIsNone(reading.folio)
        self.assertIn(("fol", "word"), [(t.piece, t.meaning) for t in reading.tokens])


class ReadingTests(SimpleTestCase):
    def read(self, name, relative_dir="", codes=None):
        return matching.read_name(name, relative_dir, SHELFMARK, codes or {})

    def meanings(self, reading):
        return [(t.piece, t.meaning, t.source) for t in reading.tokens]

    def test_folio_form_and_number(self):
        reading = self.read("Ab12-f126v-F21")
        self.assertEqual(
            (reading.folio, reading.family, reading.number), ("f126v", "fors", "21")
        )
        self.assertEqual(
            self.meanings(reading),
            [
                ("Ab12", "shelfmark", "name"),
                ("f126v", "folio", "name"),
                ("F21", "code", "common"),
            ],
        )

    def test_recto_without_side(self):
        self.assertEqual(self.read("AB12_f1_F07").folio, "f1")
        self.assertEqual(self.read("AB12_f001_F07").folio, "f1")

    def test_sequence_scans_colour_word(self):
        reading = self.read("2031-0042-AB12-f1V-bleu-X01_spectrum.mca")
        self.assertEqual(
            [t.meaning for t in reading.tokens],
            ["sequence", "shelfmark", "folio", "colour", "code", "word"],
        )
        reading = self.read("Ab12f31v_09b_rouge_64sc.0")
        self.assertIn("scans", [t.meaning for t in reading.tokens])
        self.assertEqual(reading.number, "9")

    def test_folder_folio_and_family_sources(self):
        reading = self.read("AB12_F07", "campaign/f1v/FORS")
        self.assertEqual(reading.folio, "f1v")
        self.assertEqual(reading.family, "fors")
        self.assertEqual(
            {t.source for t in reading.tokens if t.meaning in ("folio", "code")},
            {"folder", "common"},
        )

    def test_dictionary_source(self):
        reading = self.read("Ab12f1v_Ff07", codes={"ff": "fors"})
        self.assertEqual(reading.family, "fors")
        self.assertIn(("Ff07", "code", "dictionary"), self.meanings(reading))

    def test_unknown_codes_and_alerts(self):
        reading = self.read("Ab12f1v_Ffsc11test")
        self.assertEqual(reading.unknown_codes, ("Ffsc",))
        self.assertEqual(reading.alerts, ("test",))
        self.assertIsNone(reading.number)

    def test_other_shelfmark(self):
        self.assertTrue(self.read("XY99_f1v_F07").other_shelfmark)
        self.assertFalse(self.read("AB12_f1v_F07").other_shelfmark)
        self.assertTrue(self.read("Ffsc11_f1v").other_shelfmark)

    def test_without_a_document_shelfmark_a_leading_group_is_read_as_a_shelfmark(self):
        reading = matching.read_name("AB12_f3r_XRF01.spx", "", "", {})
        self.assertFalse(reading.other_shelfmark)
        self.assertIn(
            ("AB12", "shelfmark"), [(t.piece, t.meaning) for t in reading.tokens]
        )
        self.assertNotIn("AB12", reading.unknown_codes)

    def test_with_a_document_shelfmark_another_one_is_still_flagged(self):
        reading = matching.read_name("AB12_f3r_XRF01.spx", "", "CD 9", {})
        self.assertTrue(reading.other_shelfmark)

    def test_without_a_document_shelfmark_the_analysis_is_proposed(self):
        reading = matching.read_name("AB12_f1v_F07", "", "", {})
        proposal = matching.propose(reading, "fors", CARDS, {}, shelfmark="")
        self.assertEqual((proposal.analysis_id, proposal.cause), ("a3", None))

    def test_ms_is_never_a_technique_code(self):
        reading = self.read("MS60_f1v_F07")
        self.assertTrue(reading.other_shelfmark)
        self.assertEqual(reading.families, ("fors",))
        reading = self.read("AB12_f1v_MS07")
        self.assertEqual(reading.families, ())
        self.assertEqual(reading.unknown_codes, ("MS",))

    def test_common_codes_by_family(self):
        cases = {
            "fors": ("F07", "FORS07"),
            "ftir": ("IR07", "IRTF07", "FTIR07", "ATR07", "FT-IR07", "ft-ir_07"),
            "xrf": ("X07", "XRF07", "FX07", "EDXRF07", "ED-XRF07", "PXRF07"),
            "raman": ("R07", "RAMAN07", "SERS07"),
            "xrd": ("DRX07", "XRD07"),
            "uv_vis": ("UV07", "UVVIS07", "UV-VIS07", "uv-vis_07"),
            "libs": ("LIBS07",),
            "mass_spec": ("MALDI07",),
        }
        for family, codes in cases.items():
            for code in codes:
                with self.subTest(code=code):
                    reading = self.read(f"AB12_f1v_{code}")
                    self.assertEqual(reading.families, (family,))
                    self.assertEqual(reading.number, "7")
                    self.assertEqual(reading.unknown_codes, ())

    def test_hyphenated_code_is_one_token(self):
        reading = self.read("AB12_f1v_FT-IR_07")
        self.assertEqual(
            [(t.piece, t.meaning) for t in reading.tokens][-1], ("FTIR07", "code")
        )

    def test_hyphenated_code_in_a_folder(self):
        reading = self.read("AB12_f1v_07", "UV-VIS")
        self.assertEqual(reading.families, ("uv_vis",))

    def test_one_letter_code_needs_a_number(self):
        for name in ("AB12_f1v_X", "AB12_f1v_R", "AB12_f1v_F"):
            with self.subTest(name=name):
                reading = self.read(name)
                self.assertEqual(reading.families, ())
                self.assertEqual(reading.pairs, ())

    def test_ftir_reflection_is_ftir(self):
        self.assertEqual(matching.family_of("ftir_reflection"), "ftir")
        self.assertEqual(matching.family_of("xrf_channel"), "xrf")
        self.assertIsNone(matching.family_of(None))

    def test_every_seeded_preset_has_one_of_the_ten_families(self):
        from manuspectrum.constants.xy_presets import XY_PRESETS

        families = {
            "fors",
            "ftir",
            "xrf",
            "raman",
            "mass_spec",
            "xrd",
            "uv_vis",
            "libs",
            "luminescence",
            "colorimetry",
        }
        for key in XY_PRESETS:
            with self.subTest(key=key):
                self.assertIn(matching.family_of(key), families)
        self.assertEqual(matching.family_of("fors_reflectance"), "fors")

    def test_axis_unit_fallback_without_a_preset(self):
        cases = {
            "Energy (keV)": "xrf",
            "Channel": "xrf",
            "Raman shift (cm\u207b\u00b9)": "raman",
            "Wavenumber (cm-1)": "ftir",
            "cm\u207b\u00b9": "ftir",
            "m/z": "mass_spec",
            "2\u03b8 (\u00b0)": "xrd",
            "2Theta": "xrd",
            "Wavelength (nm)": "fors",
            "nm": "fors",
            "Time (s)": None,
            "Enmity": None,
            None: None,
            "": None,
        }
        for label, family in cases.items():
            with self.subTest(label=label):
                self.assertEqual(matching.family_of(None, label), family)

    def test_a_preset_wins_over_the_axis_label(self):
        self.assertEqual(matching.family_of("fors", "Energy (keV)"), "fors")


class AnalysisKeysTests(SimpleTestCase):
    def test_name_carries_everything(self):
        keys = matching.analysis_keys(CARDS[0], {}, shelfmark=SHELFMARK)
        self.assertEqual(
            (keys.folio, keys.family, keys.numbers), ("f126v", "fors", {"21"})
        )

    def test_folio_from_component_source(self):
        keys = matching.analysis_keys(CARDS[12], {}, shelfmark=SHELFMARK)
        self.assertEqual((keys.folio, keys.numbers), ("f77r", {"21"}))

    def test_reflection_family(self):
        keys = matching.analysis_keys(CARDS[10], {}, shelfmark=SHELFMARK)
        self.assertEqual(keys.family, "ftir")

    def test_two_folios_mean_none(self):
        both = card("z", "AB12 f1 F07", "fors", sources=["f1v", "f2v", "F07"])
        keys = matching.analysis_keys(both, {}, shelfmark=SHELFMARK)
        self.assertIsNone(keys.folio)
        self.assertEqual(keys.folios, {"f1v", "f2v"})


class SuperscriptDigitTests(SimpleTestCase):
    def test_a_superscript_or_circled_digit_is_text_not_a_number(self):
        for text in ("AB12_f1_F07²", "AB12 f1 ① F07", "AB12/note ³/f1", "f²"):
            with self.subTest(text=text):
                reading = matching.read_name(text, "", SHELFMARK, {})
                self.assertIsNotNone(reading)

    def test_a_location_note_with_a_superscript_still_proposes(self):
        reading = matching.read_name("AB12_f1_F07", "AB12/zone ²", SHELFMARK, {})
        proposal = matching.propose(reading, "fors", CARDS, {}, shelfmark=SHELFMARK)
        self.assertEqual(proposal.analysis_id, "a2")
