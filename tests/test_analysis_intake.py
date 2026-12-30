import io
from unittest import mock

from django.test import SimpleTestCase, override_settings

from manuspectrum.analysis_batches import intake as analysis_intake
from manuspectrum.measurement_files import intake, staging
from tests.test_measurement_api_intake import IntakeCase, zip_bytes

PNG = b"\x89PNG\r\n\x1a\n"


class AnalysisIntakeTests(IntakeCase):
    def analyses_run(self):
        return self.make_run(kind="analyses")

    def deposit(self, run, name, data, relative_dir=""):
        return analysis_intake.accept(run, name, relative_dir, io.BytesIO(data))

    def test_a_measure_is_staged_like_a_measurement_file(self):
        run = self.analyses_run()
        item = self.deposit(run, "S1_f12v_X03.mca", b"alpha")
        self.assertEqual((item.nature, item.state), ("measure", "queued"))
        self.assertEqual(item.decision, "pending")

    def test_an_image_is_staged_aside_with_its_nature(self):
        run = self.analyses_run()
        item = self.deposit(run, "S1_f12v_map2-Fe.png", PNG + b"-fe")
        self.assertEqual(item.nature, "image")
        self.assertEqual(
            (item.state, item.outcome, item.decision),
            ("prepared", "not_measure", "aside"),
        )
        self.assertTrue(staging.run_dir(run.pk).joinpath(item.staged_name).exists())

    def test_a_document_is_set_aside_and_not_stored(self):
        run = self.analyses_run()
        result = self.deposit(run, "rapport.pdf", b"%PDF-1.4")
        self.assertEqual(result, intake.Rejection("rapport.pdf", "document_set_aside"))
        self.assertEqual(run.items.count(), 0)
        self.assertEqual(list(staging.run_dir(run.pk).iterdir()), [])
        self.assertEqual(analysis_intake.counts(run)["set_aside"], 1)

    def test_an_empty_file_is_refused_as_empty_before_the_duplicate_rule(self):
        run = self.analyses_run()
        first = self.deposit(run, "empty.txt", b"")
        second = self.deposit(run, "other.txt", b"")
        self.assertEqual(first, intake.Rejection("empty.txt", "empty"))
        self.assertEqual(second, intake.Rejection("other.txt", "empty"))
        self.assertEqual(run.items.count(), 0)

    def test_a_picture_that_is_not_one_is_refused_as_not_an_image(self):
        run = self.analyses_run()
        for name, data in (
            ("fake.jpg", b"not a picture"),
            ("empty.jpg", b""),
            ("fake.tiff", b"<html>"),
        ):
            result = self.deposit(run, name, data)
            self.assertEqual(result.name, name)
            self.assertEqual(result.reason, "empty" if not data else "not_an_image")
        good = self.deposit(run, "ok.jpg", b"\xff\xd8\xff\xe0rest")
        self.assertEqual(good.nature, "image")

    def test_an_image_over_the_limit_is_refused(self):
        run = self.analyses_run()
        with override_settings(ANALYSIS_IMAGE_MAX_BYTES=10):
            result = self.deposit(run, "big.png", PNG + b"x" * 3)
            small = self.deposit(run, "small.png", PNG + b"x" * 2)
        self.assertEqual(result, intake.Rejection("big.png", "image_too_large"))
        self.assertEqual(small.nature, "image")

    def test_a_table_over_the_limit_is_refused(self):
        run = self.analyses_run()
        with mock.patch.object(analysis_intake, "TABLE_MAX_BYTES", 5):
            result = self.deposit(run, "points.xlsx", b"x" * 6)
        self.assertEqual(result, intake.Rejection("points.xlsx", "table_too_large"))

    def test_a_mixed_zip_counts_every_member_once(self):
        run = self.analyses_run()
        members = [
            ("S1_f1v_X01.mca", b"one"),
            ("S1_f1v_X02.mca", b"two"),
            *[(f"cartes/S1_f1v_map2-{i}.png", PNG + b"%d" % i) for i in range(14)],
            ("points.xlsx", b"PK-table"),
            ("rapport.pdf", b"%PDF"),
            ("__MACOSX/._S1_f1v_X01.mca", b"junk"),
        ]
        items, rejected = analysis_intake.expand(run, io.BytesIO(zip_bytes(members)))
        self.assertEqual(len(items), 17)
        self.assertEqual(run.items.count(), 17)
        self.assertEqual(
            sorted(r.reason for r in rejected), ["document_set_aside", "not_measure"]
        )
        self.assertEqual(
            analysis_intake.counts(run),
            {"measure": 2, "image": 14, "table": 1, "annotations": 0, "set_aside": 1},
        )

    def test_the_measurement_limit_is_read_once_per_call(self):
        run = self.analyses_run()
        members = [(f"S1_f1v_X{n:02d}.mca", b"m%d" % n) for n in range(20)]
        with mock.patch.object(
            intake, "max_file_bytes", wraps=intake.max_file_bytes
        ) as limit:
            items, _ = analysis_intake.expand(run, io.BytesIO(zip_bytes(members)))
        self.assertEqual(len(items), 20)
        self.assertEqual(limit.call_count, 1)
        with mock.patch.object(
            intake, "max_file_bytes", wraps=intake.max_file_bytes
        ) as limit:
            self.deposit(run, "S1_f1v_X30.mca", b"one")
        self.assertEqual(limit.call_count, 1)

    def test_a_campaign_has_its_own_size_cap(self):
        run = self.analyses_run()
        with override_settings(
            MEASUREMENT_MAX_RUN_BYTES=1, ANALYSIS_BATCH_MAX_RUN_BYTES=10
        ):
            kept = self.deposit(run, "S1_f1v_X01.mca", b"123456")
            refused = self.deposit(run, "S1_f1v_X02.mca", b"abcdef")
        self.assertEqual(kept.size, 6)
        self.assertEqual(refused, intake.Rejection("S1_f1v_X02.mca", "run_full_bytes"))

    def test_the_campaign_cap_bounds_the_members_of_a_zip(self):
        run = self.analyses_run()
        archive = zip_bytes([("S1_f1v_X01.mca", b"123"), ("S1_f1v_X02.mca", b"456")])
        with override_settings(
            MEASUREMENT_MAX_RUN_BYTES=1, ANALYSIS_BATCH_MAX_RUN_BYTES=100
        ):
            items, rejected = analysis_intake.expand(run, io.BytesIO(archive))
        self.assertEqual((len(items), rejected), (2, []))
        with override_settings(ANALYSIS_BATCH_MAX_RUN_BYTES=5):
            with self.assertRaises(intake.ZipRefused):
                analysis_intake.expand(run, io.BytesIO(archive))

    def test_set_aside_names_are_capped(self):
        run = self.analyses_run()
        for number in range(analysis_intake.SET_ASIDE_MAX + 3):
            self.deposit(run, f"d{number}.pdf", b"%PDF")
        run.refresh_from_db()
        self.assertEqual(len(run.options["set_aside"]), analysis_intake.SET_ASIDE_MAX)

    def test_a_run_of_kind_files_refuses_this_intake(self):
        run = self.make_run()
        with self.assertRaisesMessage(ValueError, "wrong_kind"):
            self.deposit(run, "a.mca", b"alpha")
        with self.assertRaisesMessage(ValueError, "wrong_kind"):
            analysis_intake.expand(run, io.BytesIO(zip_bytes([("a.mca", b"x")])))

    def test_the_measurement_rule_is_unchanged_without_admit(self):
        run = self.make_run()
        result = intake.accept_upload(run, "doc.xyz", "", io.BytesIO(b"x"))
        self.assertEqual(result.reason, "type_not_allowed")


class AdmitRuleTests(SimpleTestCase):
    def test_a_measurement_of_a_type_the_site_refuses_is_rejected(self):
        self.assertEqual(
            analysis_intake.admit("spectrum.qqq", "", b"1,2\n3,4\n", 10),
            intake.Rejection("spectrum.qqq", "type_not_allowed"),
        )

    def test_a_stream_that_cannot_seek_has_no_size(self):
        self.assertIsNone(analysis_intake._size_of(object()))
        self.assertEqual(analysis_intake._size_of(io.BytesIO(b"abcd")), 4)


class EmptyFileTests(SimpleTestCase):
    def test_an_empty_file_says_it_is_empty_not_that_no_reader_exists(self):
        from manuspectrum.measurement_files import prepare
        from manuspectrum.models import MeasurementItem

        for data in (b"", b"  \n"):
            item = MeasurementItem()
            prepare._convert(item, data)
            self.assertEqual((item.outcome, item.reason), ("not_measure", "empty"))
        item = MeasurementItem()
        prepare._convert(item, b"some words, no spectrum")
        self.assertEqual(item.reason, "no_reader")
