from django.conf import settings
from django.test import SimpleTestCase

from manuspectrum.iiif.data import media_type
from manuspectrum.utils.spectrum_preview import is_raw_instrument


class MzxmlTests(SimpleTestCase):
    def test_both_spellings_of_the_extension_are_uploadable(self):
        self.assertIn("mzxml", settings.FILE_TYPES)
        self.assertIn("mzXML", settings.FILE_TYPES)

    def test_an_mzxml_file_is_a_raw_instrument_file(self):
        self.assertTrue(is_raw_instrument("X01_f1r.mzXML"))
        self.assertTrue(is_raw_instrument("x01_f1r.mzxml"))

    def test_an_mzxml_file_is_served_as_octet_stream_whatever_its_stored_type(self):
        self.assertEqual(
            media_type("X01_f1r.mzXML", "application/xml"), "application/octet-stream"
        )
        self.assertEqual(
            media_type("X01_f1r.mzxml", "text/xml"), "application/octet-stream"
        )
