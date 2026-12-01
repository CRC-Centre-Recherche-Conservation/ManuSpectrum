import uuid

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

from manuspectrum.analysis_batches.sources import files
from manuspectrum.analysis_batches.sources.base import Claim, folio_key, row_key
from manuspectrum.models import MeasurementItem, MeasurementRun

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


class FilesSourceTests(TestCase):
    def setUp(self):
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

    def partials(self, *items):
        return files.partials(items, "AB 12", CODES)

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
        self.assertEqual(claim.rule, "day and month order read from the values")
        self.assertEqual(claim.raw, "13/02/2026 14:32")

    def test_header_date_ambiguous_order_keeps_both_candidates(self):
        claim = self.date_claim("12/02/2026 14:32:05")
        self.assertEqual(claim.value, {"candidates": ["2026-02-12", "2026-12-02"]})
        self.assertEqual(claim.rule, "day and month order unknown")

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
            ("xrf", "header", "family of the file content"),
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
        self.assertIsNone(partial.code)
        self.assertEqual(partial.item_ids, (str(item.id),))
        self.assertTrue(
            row_key(partial.family, partial.number, partial.folio) == "?:?@?"
        )

    def test_items_outside_the_rule_are_skipped(self):
        items = [
            self.item("S1_f12v_X01.mca", nature="image"),
            self.item("S1_f12v_X02.mca", state="queued"),
            self.item("S1_f12v_X04.mca", outcome="unreadable"),
            self.item("S1_f12v_X05.mca", outcome="raw_only"),
        ]
        (partial,) = self.partials(*items)
        self.assertEqual(partial.number, "5")
