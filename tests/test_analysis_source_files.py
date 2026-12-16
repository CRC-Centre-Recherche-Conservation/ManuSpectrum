import uuid

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from manuspectrum.analysis_batches.sources import files
from manuspectrum.analysis_batches.sources import base
from manuspectrum.analysis_batches.sources.base import Claim, folio_key, row_key
from manuspectrum.models import MeasurementItem, MeasurementRun
from tests import matching_fixtures

CODES = {"X": "xrf"}


class RowKeyTests(SimpleTestCase):
    def test_row_key_normalises(self):
        self.assertEqual(row_key("fors", "7", "1v"), "fors:7@1v")
        self.assertEqual(row_key(None, None, None), "?:?@?")


class FolioKeyTests(SimpleTestCase):
    def test_folio_key_normalises(self):
        for text, want in (
            ("f12v", "12v"),
            ("F. 012 R", "12r"),
            ("fol 12 v", "12v"),
            ("12", "12"),
            ("12 verso", "12v"),
            ("12 recto", "12r"),
            ("", None),
            (None, None),
            ("front", None),
        ):
            self.assertEqual(folio_key(text), want, text)


class StemTests(SimpleTestCase):
    def test_stem_of_drops_folders_extensions_and_the_spectrum_word(self):
        for name, want in (
            ("a.asd.txt", "a"),
            ("asd/Blue_1_spectrum.spx", "blue_1"),
            ("txt\\R\\blue_1-Spectrum.TXT", "blue_1"),
            ("scan.0", "scan.0"),
            ("scan.12.spx", "scan.12"),
            ("Green  Reflection 10-35-24.csv", "green reflection 10-35-24"),
            ("Crème brûlée.csv", "creme brulee"),
            ("spectrum.txt", "spectrum"),
            ("Sample 1.2 test.csv", "sample 1.2 test"),
        ):
            self.assertEqual(base.stem_of(name), want, name)

    def test_only_a_declared_extension_leaves_the_stem(self):
        for name, want in (
            ("x.front.spx", "x.front"),
            ("sample.final.spx", "sample.final"),
            ("MS59.recto.spx", "ms59.recto"),
            ("x.blue.spx", "x.blue"),
            ("S1_f12v.back.spx", "s1_f12v.back"),
            ("a.asd.txt", "a"),
            ("a.SPX.TXT", "a"),
            ("notes.pdf", "notes"),
            ("photo.jpeg", "photo"),
            ("table.xlsx", "table"),
            ("a.unknown", "a.unknown"),
        ):
            self.assertEqual(base.stem_of(name), want, name)

    def test_two_sides_of_one_name_keep_two_stems(self):
        self.assertNotEqual(base.stem_of("x.front.spx"), base.stem_of("x.back.spx"))

    def test_two_measurements_numbered_by_their_extension_keep_two_stems(self):
        self.assertNotEqual(base.stem_of("scan.0"), base.stem_of("scan.1"))

    def test_a_raw_file_and_its_exported_text_share_a_stem(self):
        self.assertEqual(
            base.stem_of("asd/blue_1.asd"), base.stem_of("txt/R/blue_1.asd.txt")
        )


class FilesCase(TestCase):
    def setUp(self):
        patched = matching_fixtures.patches()
        self.addCleanup(matching_fixtures.stop, patched)
        user = User.objects.create_user("src", password="x")
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=user,
            document_id=uuid.uuid4(),
            language="en",
            kind="analyses",
        )

    def item(self, name, **kw):
        values = dict(
            run=self.run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            state="prepared",
            outcome="csv",
        )
        values.update(kw)
        return MeasurementItem.objects.create(**values)

    def partials(self, *items, **options):
        return files.read_files(items, "", CODES, **options).partials

    def partials_of(self, shelfmark, *items, **options):
        return files.read_files(items, shelfmark, CODES, **options).partials


class FilesSourceTests(FilesCase):
    def test_two_files_of_one_measure_are_one_partial(self):
        a = self.item("S1_f12v_X03.mca")
        b = self.item("S1_f12v_X03b.mca")
        (partial,) = self.partials(a, b)
        self.assertEqual(partial.family, "xrf")
        self.assertEqual(partial.number, "3")
        self.assertEqual(partial.folio, "12v")
        self.assertEqual(partial.code, "X03")
        self.assertEqual(set(partial.item_ids), {str(a.id), str(b.id)})

    def test_a_partial_anchors_every_file_in_item_order(self):
        a = self.item("S1_f12v_X03.mca")
        b = self.item("S1_f12v_X03b.mca")
        (partial,) = self.partials(a, b)
        self.assertEqual(partial.anchors, tuple(f"item:{i}" for i in partial.item_ids))
        self.assertEqual(set(partial.anchors), {f"item:{a.id}", f"item:{b.id}"})

    def date_claim(self, text):
        facts = [{"key": "acquired_at", "value": text, "unit": None}]
        (partial,) = self.partials(self.item("S1_f12v_X03.mca", facts=facts))
        return next((c for c in partial.claims if c.field == "date"), None)

    def test_header_date_iso(self):
        claim = self.date_claim("2026-02-12 14:32:05")
        self.assertEqual((claim.value, claim.rule), ("2026-02-12", ""))

    def test_header_date_unambiguous_order(self):
        claim = self.date_claim("13/02/2026 14:32")
        self.assertEqual(claim.value, "2026-02-13")
        self.assertEqual(claim.rule, "day_month_read")
        self.assertEqual(claim.raw, "13/02/2026 14:32")

    def test_header_date_ambiguous_order_keeps_both_candidates(self):
        claim = self.date_claim("12/02/2026 14:32:05")
        self.assertEqual(claim.value, {"candidates": ["2026-02-12", "2026-12-02"]})
        self.assertEqual(claim.rule, "day_month_unknown")

    def test_header_date_same_day_and_month(self):
        claim = self.date_claim("02.02.2026")
        self.assertEqual((claim.value, claim.rule), ("2026-02-02", ""))

    def test_header_date_unparseable_gives_no_claim(self):
        self.assertIsNone(self.date_claim("yesterday"))
        self.assertIsNone(self.date_claim("31/31/2026"))

    def test_two_files_with_a_family_but_no_number_stay_two_partials(self):
        a = self.item("S1_f12v_X.mca", content_preset="xrf")
        b = self.item("S1_f12v_Xb.mca", content_preset="xrf")
        found = self.partials(a, b)
        self.assertEqual(len(found), 2)
        self.assertTrue(all(p.family == "xrf" and p.folio == "12v" for p in found))
        self.assertTrue(all(len(p.item_ids) == 1 for p in found))

    def test_the_header_date_is_a_claim_with_its_source(self):
        facts = [{"key": "acquired_at", "value": "2026-02-12 14:32:05", "unit": None}]
        (partial,) = self.partials(self.item("S1_f12v_X03.mca", facts=facts))
        self.assertIn(
            Claim(
                "date", "2026-02-12", "2026-02-12 14:32:05", "header", "S1_f12v_X03.mca"
            ),
            partial.claims,
        )

    def test_an_unreadable_date_gives_no_claim(self):
        facts = [{"key": "acquired_at", "value": "yesterday", "unit": None}]
        (partial,) = self.partials(self.item("S1_f12v_X03.mca", facts=facts))
        self.assertFalse([c for c in partial.claims if c.field == "date"])

    def test_the_instrument_is_a_claim(self):
        facts = [
            {"key": "instrument", "value": "FieldSpec", "unit": None},
            {"key": "serial_number", "value": "123", "unit": None},
        ]
        (partial,) = self.partials(self.item("S1_f12v_X03.mca", facts=facts))
        claim = next(c for c in partial.claims if c.field == "instrument")
        self.assertEqual(claim.value, {"name": "FieldSpec", "serial": "123"})
        self.assertEqual(claim.source, "header")

    def test_technique_comes_from_the_content_when_known(self):
        (partial,) = self.partials(
            self.item("S1_f12v_X03.mca", content_preset="xrf_channel")
        )
        claim = next(c for c in partial.claims if c.field == "technique")
        self.assertEqual(
            (claim.value, claim.source, claim.rule),
            ("xrf", "header", "family_of_content"),
        )

    def test_technique_comes_from_the_name_without_content(self):
        (partial,) = self.partials(self.item("S1_f12v_X03.mca"))
        claim = next(c for c in partial.claims if c.field == "technique")
        self.assertEqual((claim.value, claim.source, claim.rule), ("xrf", "name", ""))

    def test_code_and_folio_claims_come_from_the_name(self):
        (partial,) = self.partials(self.item("S1_f12v_X03.mca"))
        by_field = {c.field: c for c in partial.claims}
        self.assertEqual(
            by_field["code"],
            Claim("code", "X03", "X03", "name", "S1_f12v_X03.mca"),
        )
        self.assertEqual(by_field["folio"].value, "12v")
        self.assertEqual(by_field["folio"].source, "name")

    def test_a_test_file_gives_no_partial(self):
        self.assertEqual(self.partials(self.item("S1_f12v_X03_test.mca")), [])

    def test_a_file_matched_to_an_existing_analysis_carries_its_id(self):
        target = uuid.uuid4()
        (partial,) = self.partials(
            self.item("S1_f12v_X03.mca", proposed_analysis_id=target)
        )
        self.assertEqual(partial.analysis_id, str(target))

    def test_a_name_that_says_nothing_still_gives_a_partial(self):
        item = self.item("scan0001.asd")
        (partial,) = self.partials(item)
        self.assertEqual(partial.code, "scan0001")
        self.assertEqual(partial.stem, "scan0001")
        self.assertEqual(partial.item_ids, (str(item.id),))
        self.assertEqual((partial.family, partial.number, partial.folio), (None,) * 3)

    def test_items_outside_the_rule_are_skipped(self):
        items = [
            self.item("S1_f12v_X01.mca", nature="image"),
            self.item("S1_f12v_X02.mca", state="queued"),
            self.item("S1_f12v_X04.mca", outcome="unreadable"),
            self.item("S1_f12v_X05.mca", outcome="raw_only"),
        ]
        (partial,) = self.partials(*items)
        self.assertEqual(partial.number, "5")


class StemPartialTests(FilesCase):
    def test_a_partial_carries_the_stem_of_its_files(self):
        (partial,) = self.partials(self.item("S1_f12v_X03.mca"))
        self.assertEqual(partial.stem, "s1_f12v_x03")

    def test_colour_and_rank_names_are_different_partials(self):
        found = self.partials(
            self.item("blue_1_spectrum.spx"),
            self.item("green_1_spectrum.spx"),
            self.item("red_1_spectrum.spx"),
        )
        self.assertEqual([p.stem for p in found], ["blue_1", "green_1", "red_1"])
        self.assertTrue(all(p.number == "1" and p.folio is None for p in found))

    def test_a_raw_file_and_its_text_export_are_one_partial(self):
        raw = self.item("blue_1_spectrum.spx", relative_dir="asd")
        text = self.item("blue_1_spectrum.spx.txt", relative_dir="txt/R")
        log = self.item("blue_1_spectrum.txt", relative_dir="txt/log")
        (partial,) = self.partials(raw, text, log)
        self.assertEqual(partial.stem, "blue_1")
        self.assertEqual(
            set(partial.item_ids), {str(raw.id), str(text.id), str(log.id)}
        )
        self.assertEqual(
            set(partial.anchors), {f"item:{i.id}" for i in (raw, text, log)}
        )

    def test_a_repeat_mark_joins_files_that_read_the_same_page_and_number(self):
        a = self.item("S1_f12v_X03.mca")
        b = self.item("S1_f12v_X03b.mca")
        (partial,) = self.partials(a, b)
        self.assertEqual(partial.stem, "s1_f12v_x03")
        self.assertEqual(partial.stems, ("s1_f12v_x03", "s1_f12v_x03b"))

    def test_other_words_keep_two_files_apart(self):
        found = self.partials(
            self.item("S1_f12v_X03_rouge.mca"), self.item("S1_f12v_X03_bleu.mca")
        )
        self.assertEqual(len(found), 2)

    def test_a_repeat_needs_the_page(self):
        found = self.partials(self.item("X03.mca"), self.item("X03b.mca"))
        self.assertEqual(len(found), 2)

    def test_a_separate_letter_is_not_a_repeat_mark(self):
        found = self.partials(
            self.item("S1_f12v_X03_a.mca"), self.item("S1_f12v_X03_b.mca")
        )
        self.assertEqual(len(found), 2)

    def test_a_trailing_letter_glued_to_the_last_word_is_a_repeat_mark(self):
        found = self.partials(
            self.item("S1_f12v_X03_rouge.mca"), self.item("S1_f12v_X03_rougeb.mca")
        )
        self.assertEqual(len(found), 1)

    def test_the_code_claim_ignores_the_folder_code(self):
        (partial,) = self.partials(
            self.item("F10_light green.asd", relative_dir="FORS", content_preset="fors")
        )
        code = [c.value for c in partial.claims if c.field == "code"]
        self.assertEqual(code, ["F10"])

    def test_the_code_claim_is_the_stem_as_written_without_a_code_token(self):
        (partial,) = self.partials(self.item("Blue_1_spectrum.spx", relative_dir="asd"))
        code = [c.value for c in partial.claims if c.field == "code"]
        self.assertEqual(code, ["Blue_1"])
        self.assertEqual(partial.code, "Blue_1")

    def test_a_file_naming_another_shelfmark_gives_no_partial(self):
        mine = self.item("AB12_f12v_X03.mca")
        other = self.item("Shelf4417_f10r_X04.mca")
        found = self.partials_of("AB 12", mine, other)
        self.assertEqual([p.item_ids for p in found], [(str(mine.id),)])

    def test_the_files_of_another_object_are_listed_apart(self):
        mine = self.item("AB12_f12v_X03.mca")
        other = self.item("Shelf4417_f10r_X04.mca")
        read = files.read_files([mine, other], "AB 12", CODES)
        self.assertEqual([i.id for i in read.others], [other.id])
        kept = files.read_files([mine, other], "AB 12", CODES, kept={str(other.id)})
        self.assertEqual(kept.others, [])
        self.assertEqual(len(kept.partials), 2)

    def test_a_file_with_an_alert_word_gives_no_partial_unless_kept(self):
        blank = self.item("S1_f12v_X03_blank.mca")
        self.assertEqual(self.partials(blank), [])
        found = files.read_files([blank], "", CODES, alert_kept={str(blank.id)})
        self.assertEqual([p.item_ids for p in found.partials], [(str(blank.id),)])

    def test_a_batch_that_never_names_the_document_sets_no_file_aside(self):
        items = [self.item("S1_front_M1.mca"), self.item("S2_front_M1.mca")]
        read = files.read_files(items, "AB 12", CODES)
        self.assertEqual(read.others, [])
        self.assertEqual(len(read.partials), 2)

    def test_without_a_shelfmark_no_file_names_another_object(self):
        found = self.partials(self.item("Shelf4417_f10r_X04.mca"))
        self.assertEqual(len(found), 1)


class LeadingGroupTests(FilesCase):
    def test_two_samples_named_by_a_leading_group_are_two_measurements(self):
        found = self.partials(
            self.item("S1_f12v_X03.spx"), self.item("S2_f12v_X03.spx")
        )
        self.assertEqual(len(found), 2)

    def test_two_other_manuscripts_are_two_measurements(self):
        found = self.partials_of(
            "MS 59", self.item("Ms2_f1r_XRF1.spx"), self.item("Ms39_f1r_XRF1.spx")
        )
        self.assertEqual(len(found), 2)

    def test_a_kept_file_of_another_manuscript_is_no_repeat_of_the_documents_row(self):
        mine = self.item("MS59_f12v_XRF3.spx")
        other = self.item("Shelf4417_f12v_XRF3.spx")
        found = self.partials_of("MS 59", mine, other, kept={str(other.id)})
        self.assertEqual(len(found), 2)

    def test_the_documents_own_shelfmark_is_no_word(self):
        found = self.partials_of(
            "MS 59", self.item("MS59_f12v_XRF3.spx"), self.item("MS59_f12v_XRF3b.spx")
        )
        self.assertEqual(len(found), 1)

    def test_a_leading_group_of_one_letter_names_no_other_object(self):
        mine = self.item("MS59_f12v_XRF1.spx")
        spot = self.item("P1_f12v_XRF2.spx")
        side = self.item("S1_front_M1.spx")
        other = self.item("Shelf4417_f10r_XRF1.spx")
        read = files.read_files([mine, spot, side, other], "MS 59", CODES)
        self.assertEqual([i.id for i in read.others], [other.id])
        self.assertEqual(len(read.partials), 3)

    def test_a_leading_group_of_two_letters_names_another_object(self):
        mine = self.item("MS59_f12v_XRF1.spx")
        other = self.item("Ms2_f10r_XRF1.spx")
        read = files.read_files([mine, other], "MS 59", CODES)
        self.assertEqual([i.id for i in read.others], [other.id])


class SplitStemTests(FilesCase):
    def read(self, *items, **options):
        return files.read_files(items, "", CODES, **options)

    def test_one_name_in_two_page_folders_is_two_measurements(self):
        found = self.read(
            self.item("blue_1.spx", relative_dir="f12v"),
            self.item("blue_1.spx", relative_dir="f13r"),
        ).partials
        self.assertEqual(sorted(p.folio for p in found), ["12v", "13r"])
        self.assertEqual({p.stem for p in found}, {"blue_1"})
        self.assertEqual(sorted(p.part for p in found), ["?@12v", "?@13r"])

    def test_one_number_in_two_technique_folders_is_two_measurements(self):
        found = self.read(
            self.item("1.spx", relative_dir="XRF"),
            self.item("1.txt", relative_dir="FORS"),
        ).partials
        self.assertEqual(sorted(p.family for p in found), ["fors", "xrf"])
        self.assertEqual(len({p.part for p in found}), 2)

    def test_a_folder_is_folded_and_stripped_as_the_table_side_does(self):
        from manuspectrum.analysis_batches.sources.base import folder_of

        found = self.read(
            self.item("a.spx", relative_dir="Run 1 /Sub "),
            self.item("a.spx", relative_dir="run2"),
            same_name="separate",
        ).partials
        self.assertEqual(
            sorted(p.folder for p in found),
            sorted([folder_of("Run 1 /Sub /a.spx"), "run2"]),
        )
        self.assertIn("run 1/sub", {p.folder for p in found})

    def test_a_stem_that_does_not_split_has_no_part(self):
        (partial,) = self.read(self.item("blue_1.spx", relative_dir="f12v")).partials
        self.assertEqual((partial.part, partial.folder), ("", ""))

    def test_a_file_that_reads_nothing_joins_the_first_part_it_fits(self):
        a = self.item("blue_1.spx", relative_dir="f12v")
        b = self.item("blue_1.spx", relative_dir="f13r")
        bare = self.item("blue_1.txt", relative_dir="txt")
        found = self.read(a, b, bare).partials
        first = next(p for p in found if p.folio == "12v")
        self.assertIn(str(bare.id), first.item_ids)
        self.assertEqual(len(found), 2)

    def test_the_raw_file_and_its_exports_stay_one_measurement(self):
        raw = self.item("blue_1.asd", relative_dir="asd")
        text = self.item("blue_1.asd.txt", relative_dir="txt/R")
        read = self.read(raw, text)
        self.assertEqual(len(read.partials), 1)
        self.assertEqual(read.same_name, [])


class SameNameTests(FilesCase):
    def read(self, *items, **options):
        return files.read_files(items, "", CODES, **options)

    def twins(self):
        return (
            self.item("x.spx", relative_dir="sample_1"),
            self.item("x.spx", relative_dir="sample_2"),
        )

    def test_the_same_name_in_two_folders_is_one_partial_and_announced(self):
        read = self.read(*self.twins())
        self.assertEqual(len(read.partials), 1)
        self.assertEqual(read.same_name, [["sample_1/x.spx", "sample_2/x.spx"]])

    def test_the_derivatives_of_one_measurement_are_announced(self):
        read = self.read(
            self.item("x.txt", relative_dir="txt/R"),
            self.item("x.txt", relative_dir="txt/log"),
        )
        self.assertEqual(len(read.partials), 1)
        self.assertEqual(len(read.same_name), 1)

    def test_joining_is_not_announced_again(self):
        read = self.read(*self.twins(), same_name="join")
        self.assertEqual((len(read.partials), read.same_name), (1, []))

    def test_separating_makes_a_measurement_per_folder(self):
        read = self.read(*self.twins(), same_name="separate")
        self.assertEqual(len(read.partials), 2)
        self.assertEqual(
            sorted(p.folder for p in read.partials), ["sample_1", "sample_2"]
        )
        self.assertEqual(read.same_name, [])

    def test_separating_keeps_one_folder_together(self):
        a = self.item("x.spx", relative_dir="sample_1")
        b = self.item("x.asd.txt", relative_dir="sample_1")
        read = self.read(a, b, same_name="separate")
        self.assertEqual(len(read.partials), 1)


class ClaimRuleCodeTests(FilesCase):
    def test_every_rule_a_claim_names_is_a_code_the_front_words(self):
        from manuspectrum.constants.analysis_batches import CLAIM_RULES

        facts = [{"key": "acquired_at", "value": "13/02/2026", "unit": None}]
        (partial,) = self.partials(
            self.item("S1_f12v_X03.mca", facts=facts, content_preset="xrf_channel")
        )
        rules = {c.rule for c in partial.claims if c.rule}
        self.assertEqual(rules, {"family_of_content", "day_month_read"})
        self.assertLessEqual(rules, set(CLAIM_RULES))


class SetAsideMeasurementTests(FilesCase):
    def test_a_file_set_aside_gives_no_partial(self):
        kept = self.item("S1_f12v_X03.mca")
        aside = self.item("S1_f13r_X04.mca", decision="aside")
        (partial,) = self.partials(kept, aside)
        self.assertEqual(partial.item_ids, (str(kept.id),))

    def test_a_measurement_whose_files_are_all_set_aside_goes_away(self):
        a = self.item("S1_f12v_X03.mca", decision="aside")
        b = self.item("S1_f12v_X03b.mca", decision="aside")
        self.assertEqual(self.partials(a, b), [])

    def test_a_measurement_keeps_the_file_not_set_aside(self):
        a = self.item("S1_f12v_X03.mca", decision="aside")
        b = self.item("S1_f12v_X03b.mca")
        (partial,) = self.partials(a, b)
        self.assertEqual(partial.item_ids, (str(b.id),))


class DuplicateCodeTests(FilesCase):
    def codes(self, *items):
        return sorted(p.code for p in self.partials(*items))

    def test_two_rows_with_one_code_take_their_file_stem(self):
        a = self.item("FORS_f10v_01.txt", relative_dir="drop1")
        b = self.item("FORS_f10v_02.txt", relative_dir="drop1")
        self.assertEqual(self.codes(a, b), ["FORS_f10v_01", "FORS_f10v_02"])
        claims = {
            c.value for p in self.partials(a, b) for c in p.claims if c.field == "code"
        }
        self.assertEqual(claims, {"FORS_f10v_01", "FORS_f10v_02"})

    def test_a_code_no_other_row_has_stays_the_code(self):
        a = self.item("FORS_f10v_01.txt", relative_dir="drop1")
        self.assertEqual(self.codes(a), ["FORS"])

    def test_the_comparison_ignores_case(self):
        a = self.item("fors_f10v_01.txt")
        b = self.item("FORS_f10v_02.txt")
        self.assertEqual(self.codes(a, b), ["FORS_f10v_02", "fors_f10v_01"])

    def test_a_name_with_spaces_keeps_them_in_the_code(self):
        (partial,) = self.partials(self.item("scan 7.txt"))
        self.assertEqual(partial.code, "scan 7")
