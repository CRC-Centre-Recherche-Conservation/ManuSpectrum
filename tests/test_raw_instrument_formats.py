from django.conf import settings
from django.test import SimpleTestCase, override_settings

from manuspectrum.iiif.data import media_type
from manuspectrum.views.explorer.values import file_entries


@override_settings(PUBLIC_SERVER_ADDRESS="https://manuspectrum.example/")
class MzxmlTests(SimpleTestCase):
    def test_both_spellings_of_the_extension_are_uploadable(self):
        self.assertIn("mzxml", settings.FILE_TYPES)
        self.assertIn("mzXML", settings.FILE_TYPES)

    def test_an_mzxml_file_is_a_raw_instrument_file(self):
        entries = [
            {
                "file_id": "6f1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
                "name": "X01_f1r.mzXML",
                "size": 100,
                "type": "application/xml",
                "url": "/files/f-mzxml",
            },
        ]

        (entry,) = file_entries(entries, language="en", configs={}, kind="measurement")

        self.assertEqual(entry["role"], "raw")
        self.assertEqual(entry["dataKind"], "file")

    def test_an_mzxml_file_is_served_as_octet_stream_whatever_its_stored_type(self):
        self.assertEqual(
            media_type("X01_f1r.mzXML", "application/xml"), "application/octet-stream"
        )
        self.assertEqual(
            media_type("X01_f1r.mzxml", "text/xml"), "application/octet-stream"
        )



@override_settings(PUBLIC_SERVER_ADDRESS="https://manuspectrum.example/")
class InstrumentFormatTests(SimpleTestCase):
    raw_formats = ("spc", "spa", "spx", "wdf")

    def test_the_instrument_formats_are_uploadable(self):
        for extension in (*self.raw_formats, "0", "1", "9"):
            with self.subTest(extension=extension):
                self.assertIn(extension, settings.FILE_TYPES)

    def test_each_format_is_a_raw_instrument_file(self):
        for extension in self.raw_formats:
            entries = [
                {
                    "file_id": "0c2d4e6f-8a1b-4c3d-9e5f-7a9b1c3d5e7f",
                    "name": f"X01_f1r.{extension}",
                    "size": 100,
                    "type": "application/octet-stream",
                    "url": f"/files/f-{extension}",
                },
            ]
            with self.subTest(extension=extension):
                (entry,) = file_entries(
                    entries, language="en", configs={}, kind="measurement"
                )
                self.assertEqual(entry["role"], "raw")
                self.assertEqual(entry["dataKind"], "file")

    def test_each_format_is_served_as_octet_stream_whatever_its_stored_type(self):
        for extension in self.raw_formats:
            with self.subTest(extension=extension):
                self.assertEqual(
                    media_type(f"X01_f1r.{extension}", "audio/ogg"),
                    "application/octet-stream",
                )
                self.assertEqual(
                    media_type(f"X01_f1r.{extension.upper()}", "text/xml"),
                    "application/octet-stream",
                )
