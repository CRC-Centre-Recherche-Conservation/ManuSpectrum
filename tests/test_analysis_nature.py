from django.test import SimpleTestCase

from manuspectrum.analysis_batches.nature import nature_of
from tests.measurement_fixtures import elio_mca


class NatureOfTests(SimpleTestCase):
    def test_a_pdf_is_a_document(self):
        self.assertEqual(nature_of("rapport.PDF", "", b"%PDF-1.7"), "document")

    def test_a_tiff_is_an_image(self):
        self.assertEqual(nature_of("S1_map2-As.tif", "cartes", b"II*\x00"), "image")

    def test_a_bitmap_is_an_image(self):
        self.assertEqual(nature_of("S1_Front_M1.bmp", "", b"BM\x00\x00"), "image")
        self.assertEqual(nature_of("map (Fe K12).BMP", "cartes", b""), "image")

    def test_an_xlsx_is_a_table(self):
        self.assertEqual(nature_of("mesures.xlsx", "", b"PK\x03\x04"), "table")

    def test_an_annotate_on_export_is_recognised(self):
        head = "﻿Name;Type;Value;Coordinates;All_points_x_y\nX01;marker;;;\n".encode()
        self.assertEqual(nature_of("export.csv", "", head), "annotations")

    def test_a_lab_table_in_csv_is_a_table(self):
        head = b"code;folio;zone;date\nX01;1v;rouge;12/02/2026\n"
        self.assertEqual(nature_of("points.csv", "", head), "table")

    def test_a_two_column_spectrum_stays_a_measure(self):
        head = b"wavelength,reflectance\n350,0.12\n351,0.13\n"
        self.assertEqual(nature_of("S1_f1v_F07.csv", "", head), "measure")

    def test_a_two_column_table_with_a_text_header_and_numbers_is_a_measure(self):
        self.assertEqual(nature_of("x.csv", "", b"energie;coups\n1.2;40\n"), "measure")

    def test_a_three_column_spectrum_with_a_header_stays_a_measure(self):
        head = b"nm\tsample\treference\n350\t0.12\t0.98\n"
        self.assertEqual(nature_of("S1_f1v_F07.txt", "", head), "measure")

    def test_a_text_spectrum_with_a_textual_header_block_is_a_measure(self):
        head = b"".join(
            [
                b"sample;S1;f12v\n",
                b"operator;ana;lab\n",
                *[b"%d;%d;%d\n" % (350 + n, n, n + 1) for n in range(8)],
            ]
        )
        self.assertEqual(nature_of("S1_f12v_F07.csv", "", head), "measure")

    def test_a_macos_resource_fork_is_ignored(self):
        self.assertEqual(nature_of("._S1.mca", "", b""), "ignored")

    def test_an_instrument_file_is_a_measure(self):
        head = elio_mca([1, 2, 3, 4])[:4096]
        self.assertEqual(nature_of("S1_f1v_X01.mca", "", head), "measure")

    def test_a_decimal_comma_and_scientific_notation_are_numbers(self):
        head = b"a;b;c\n1,5;2e-3;x\n"
        self.assertEqual(nature_of("t.csv", "", head), "table")
        head = b"a;b;c\n1,5;2e-3;-4\n"
        self.assertEqual(nature_of("t.csv", "", head), "measure")

    def test_a_header_with_a_number_is_not_a_table(self):
        head = b"code;1;zone\nX01;a;b\n"
        self.assertEqual(nature_of("t.csv", "", head), "measure")

    def test_a_table_without_a_second_line_is_a_measure(self):
        self.assertEqual(nature_of("t.csv", "", b"code;folio;zone\n"), "measure")

    def test_suffixes_are_case_insensitive_and_tsv_is_text(self):
        head = b"code\tfolio\tzone\nX01\t1v\trouge\n"
        self.assertEqual(nature_of("T.TSV", "", head), "table")
        self.assertEqual(nature_of("P.JPEG", "", b""), "image")
