import tempfile
import unicodedata
import uuid
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from manuspectrum.constants import measurement_files as vocab
from manuspectrum.measurement_files import staging


class SafeNameTests(SimpleTestCase):
    def test_table(self):
        cases = {
            "../x.0": "x.0",
            "/etc/passwd": "passwd",
            "..\\..\\win\\y.0": "y.0",
            "a\x00b.0": "ab.0",
            "tab\there\n.0": "tabhere.0",
            "": "file",
            "/": "file",
            "..": "file",
            ".": "file",
            "dir/": "file",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(staging.safe_name(raw), expected)

    def test_nfc(self):
        nfd = unicodedata.normalize("NFD", "é.0")
        self.assertEqual(staging.safe_name(nfd), unicodedata.normalize("NFC", "é.0"))

    def test_length_capped(self):
        self.assertEqual(len(staging.safe_name("a" * 300 + ".0")), 200)

    def test_no_separator_survives(self):
        for raw in ("a/b\\c", "x/../y", "..%2f"):
            name = staging.safe_name(raw)
            self.assertNotIn("/", name)
            self.assertNotIn("\\", name)


class BoundedNameTests(SimpleTestCase):
    def test_a_short_name_is_unchanged(self):
        self.assertEqual(staging.bounded_name("a.0"), "a.0")
        self.assertEqual(staging.bounded_name("é" * 90), "é" * 90)

    def test_a_long_non_ascii_name_is_cut_to_the_byte_bound_keeping_its_extension(self):
        name = "é" * 195 + ".mca"
        bounded = staging.bounded_name(name)
        self.assertLessEqual(len(bounded.encode("utf-8")), staging.STAGED_NAME_BYTES)
        self.assertTrue(bounded.endswith(".mca"))
        self.assertLessEqual(len(f"{uuid.uuid4()}-{bounded}".encode("utf-8")), 255)

    def test_a_cut_never_splits_a_character(self):
        bounded = staging.bounded_name("😀" * 100 + ".0")
        bounded.encode("utf-8")
        self.assertTrue(bounded.endswith(".0"))

    def test_a_name_that_is_all_extension_is_still_bounded(self):
        bounded = staging.bounded_name("." + "x" * 400)
        self.assertLessEqual(len(bounded.encode("utf-8")), staging.STAGED_NAME_BYTES)


class LongExtensionTests(SimpleTestCase):
    def test_an_extension_over_twenty_bytes_is_cut_with_the_stem(self):
        name = "stem" * 45 + "." + "e" * 30
        bounded = staging.bounded_name(name)
        self.assertEqual(bounded, name[: staging.STAGED_NAME_BYTES])


class StagingDirTests(SimpleTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        override = override_settings(MEDIA_ROOT=self._tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.run_id = uuid.uuid4()
        self.item_id = uuid.uuid4()

    def test_remove_item_removes_only_the_files_of_that_item(self):
        other = uuid.uuid4()
        staging.store(self.run_id, self.item_id, b"a", "x.mca")
        staging.store(self.run_id, self.item_id, b"b", "converted.csv")
        keep = staging.store(self.run_id, other, b"c", "x.mca")
        staging.remove_item(self.run_id, self.item_id)
        self.assertEqual(
            sorted(p.name for p in staging.run_dir(self.run_id).iterdir()), [keep]
        )

    def test_remove_item_of_an_unstaged_run_does_nothing(self):
        staging.remove_item(uuid.uuid4(), self.item_id)

    def test_run_dir_under_media_root(self):
        path = staging.run_dir(self.run_id)
        self.assertTrue(path.is_dir())
        self.assertEqual(
            path,
            Path(self._tmp.name) / staging.STAGING_DIR / str(self.run_id),
        )
        self.assertEqual(path.stat().st_mode & 0o777, 0o750)

    def test_store_read_round_trip(self):
        name = staging.store(self.run_id, self.item_id, b"abc", "raw")
        self.assertEqual(name, f"{self.item_id}-raw")
        self.assertEqual(staging.read(self.run_id, name), b"abc")
        self.assertEqual(
            [p.name for p in staging.run_dir(self.run_id).iterdir()], [name]
        )

    def test_store_overwrites_atomically(self):
        staging.store(self.run_id, self.item_id, b"one", "csv")
        name = staging.store(self.run_id, self.item_id, b"two", "csv")
        self.assertEqual(staging.read(self.run_id, name), b"two")
        self.assertEqual(len(list(staging.run_dir(self.run_id).iterdir())), 1)

    def test_store_refuses_traversal(self):
        for suffix in ("../../escape", "/abs", "a/b"):
            with self.subTest(suffix=suffix):
                with self.assertRaises(ValueError):
                    staging.store(self.run_id, self.item_id, b"x", suffix)
        self.assertEqual(list(Path(self._tmp.name).rglob("escape")), [])

    def test_read_refuses_traversal(self):
        outside = Path(self._tmp.name) / "secret"
        outside.write_bytes(b"s")
        with self.assertRaises(ValueError):
            staging.read(self.run_id, "../../secret")

    def test_read_refuses_a_link_that_leaves_the_directory(self):
        outside = Path(self._tmp.name) / "secret"
        outside.write_bytes(b"s")
        (staging.run_dir(self.run_id) / "link").symlink_to(outside)
        with self.assertRaises(ValueError):
            staging.read(self.run_id, "link")

    def test_a_failed_write_leaves_no_temporary_file_and_raises(self):
        name = f"{self.item_id}-csv"
        (staging.run_dir(self.run_id) / name).mkdir()
        with self.assertRaises(OSError):
            staging.store(self.run_id, self.item_id, b"x", "csv")
        self.assertEqual(
            [p.name for p in staging.run_dir(self.run_id).iterdir()], [name]
        )

    def test_remove_run(self):
        staging.store(self.run_id, self.item_id, b"abc", "raw")
        staging.remove_run(self.run_id)
        self.assertFalse(
            (Path(self._tmp.name) / staging.STAGING_DIR / str(self.run_id)).exists()
        )
        staging.remove_run(self.run_id)


class VocabularyTests(SimpleTestCase):
    def test_lab_short_forms(self):
        self.assertEqual(vocab.LAB_SHORT_FORMS["IRTF"], "ftir")
        self.assertEqual(vocab.LAB_SHORT_FORMS["MALDI"], "mass_spec")
        self.assertEqual(vocab.LAB_SHORT_FORMS["F"], "fors")
        self.assertNotIn("MS", vocab.LAB_SHORT_FORMS)
        self.assertIn("MS", vocab.CODE_EXCLUSIONS)

    def test_causes_closed(self):
        self.assertEqual(len(vocab.CAUSES), 19)
        for code in ("too_large", "unreadable_raw", "csv_contract", "to_confirm"):
            self.assertIn(code, vocab.CAUSES)

    def test_settings(self):
        self.assertEqual(settings.MEASUREMENT_MAX_REQUEST_FILES, 50)
        self.assertEqual(settings.MEASUREMENT_DEFAULT_MAX_FILE_MB, 10)
        self.assertEqual(staging.STAGING_DIR, "measurement-staging")
