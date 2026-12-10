import datetime
import re
import zipfile
from io import BytesIO
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from openpyxl import Workbook
from openpyxl.worksheet._read_only import ReadOnlyWorksheet

from manuspectrum.analysis_batches import settings_store
from manuspectrum.analysis_batches.sources import table
from manuspectrum.analysis_batches.sources.base import Claim
from manuspectrum.constants.analysis_batches import (
    TABLE_MAX_COLUMNS,
    TABLE_MAX_ROWS,
    TABLE_SCAN_ROWS,
)
from tests import matching_fixtures

CODES = {"X": "xrf"}
SHELFMARK = "AB12"
HEADERS = ("Code", "Folio", "Zone", "Prélèvement")
ROWS = (("X03", "12v", "rouge", "oui"), ("X04", "13", "bleu", ""))


def setUpModule():
    global _patches
    _patches = matching_fixtures.patches()


def tearDownModule():
    matching_fixtures.stop(_patches)


def xlsx(rows, headers=HEADERS, formulas=False):
    book = Workbook()
    sheet = book.active
    if headers:
        sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def csv_bytes(rows, headers=HEADERS, delimiter=";"):
    lines = [delimiter.join(headers)] + [delimiter.join(r) for r in rows]
    return "\n".join(lines).encode("utf-8")


def run(rows, name="points.xlsx", headers=HEADERS, known=None):
    t = table.read_table(xlsx(rows, headers), name)
    mapping = table.map_columns(t.headers, known or {})
    return table.partials(t, mapping, SHELFMARK, CODES)


class ReadTableTests(SimpleTestCase):
    def test_an_xlsx_and_a_csv_read_the_same(self):
        a = table.read_table(xlsx(ROWS), "points.xlsx")
        b = table.read_table(csv_bytes(ROWS), "points.csv")
        self.assertEqual(a.headers, b.headers)
        self.assertEqual(a.rows, b.rows)
        self.assertEqual(a.name, "points.xlsx")

    def test_a_csv_delimiter_and_encoding_are_sniffed(self):
        data = (
            csv_bytes(ROWS, delimiter="\t")
            .decode()
            .replace("rouge", "é")
            .encode("cp1252")
        )
        t = table.read_table(data, "p.txt")
        self.assertEqual(t.rows[0], ("X03", "12v", "é", "oui"))
        t = table.read_table(csv_bytes(ROWS, delimiter=","), "p.csv")
        self.assertEqual(t.headers, HEADERS)

    def test_a_tab_separated_table_saved_as_utf16_with_a_bom_keeps_its_accents(self):
        text = csv_bytes(ROWS, delimiter="\t").decode()
        data = text.encode("utf-16")
        self.assertTrue(data.startswith((b"\xff\xfe", b"\xfe\xff")))
        t = table.read_table(data, "p.txt")
        self.assertEqual(t.headers, HEADERS)
        self.assertEqual(t.rows[0], ("X03", "12v", "rouge", "oui"))

    def test_a_formula_cell_gives_its_value_not_its_text(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["Code", "Point"])
        sheet.append(["X03", 2])
        sheet.append(["X04", "=B2+1"])
        out = BytesIO()
        book.save(out)
        # openpyxl writes no cached value: data_only gives None, never "=B2+1".
        t = table.read_table(out.getvalue(), "f.xlsx")
        self.assertEqual(t.rows[0], ("X03", "2"))
        self.assertNotIn("=B2+1", t.rows[1])

    def dated(self, value, number_format):
        book = Workbook()
        sheet = book.active
        sheet.append(["Code", "Date"])
        sheet.append(["X03", value])
        sheet["B2"].number_format = number_format
        out = BytesIO()
        book.save(out)
        return table.read_table(out.getvalue(), "d.xlsx")

    def test_a_date_cell_formatted_without_a_day_is_read_as_a_month(self):
        for number_format in ("mm/yyyy", "mmm-yy", 'mmmm "of" yyyy', "m/yy"):
            with self.subTest(number_format):
                t = self.dated(datetime.datetime(2026, 2, 1), number_format)
                self.assertEqual(t.rows[0], ("X03", "02/2026"))

    def test_a_date_cell_formatted_with_a_day_stays_a_day(self):
        for number_format in ("dd/mm/yyyy", "yyyy-mm-dd", "dddd d mmmm yyyy"):
            with self.subTest(number_format):
                t = self.dated(datetime.datetime(2026, 2, 1), number_format)
                self.assertEqual(t.rows[0], ("X03", "01/02/2026"))

    def test_a_month_cell_gives_the_month_range_as_a_date_claim(self):
        t = self.dated(datetime.datetime(2026, 2, 1), "mm/yyyy")
        found, _ = table.partials(t, {"Code": "code", "Date": "date"}, SHELFMARK, CODES)
        (claim,) = [c for c in found[0].claims if c.field == "date"]
        self.assertEqual(claim.value, {"start": "2026-02-01", "end": "2026-02-28"})

    def test_empty_rows_are_skipped_and_too_many_rows_refused(self):
        t = table.read_table(
            xlsx([("X03", "1", "", ""), (None,) * 4, ("X04",) * 4]), "a.xlsx"
        )
        self.assertEqual(len(t.rows), 2)
        big = [("X03", "1", "", "")] * (TABLE_MAX_ROWS + 1)
        with self.assertRaisesMessage(ValueError, "table_too_long"):
            table.partials(
                table.read_table(csv_bytes(big), "b.csv"),
                {"Code": "code"},
                SHELFMARK,
                CODES,
            )


def million_row_sheet():
    book = Workbook()
    book.active.append(["Code", "Zone"])
    book.active.append(["X03", "rouge"])
    out = BytesIO()
    book.save(out)
    source = zipfile.ZipFile(BytesIO(out.getvalue()))
    rewritten = BytesIO()
    with zipfile.ZipFile(rewritten, "w") as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                text = data.decode()
                text = re.sub(
                    r'<dimension ref="[^"]*"/>',
                    '<dimension ref="A1:XFD1048576"/>',
                    text,
                )
                text = text.replace(
                    "</sheetData>",
                    '<row r="1048576"><c r="A1048576" t="inlineStr"><is><t>far</t></is>'
                    "</c></row></sheetData>",
                )
                data = text.encode()
            target.writestr(info, data)
    return rewritten.getvalue()


class LimitsTests(SimpleTestCase):
    def test_a_sheet_declaring_a_million_rows_is_read_up_to_the_scan_only(self):
        data = million_row_sheet()
        real, seen = ReadOnlyWorksheet.iter_rows, []

        def counted(sheet, *args, **kwargs):
            for row in real(sheet, *args, **kwargs):
                seen.append(row)
                yield row

        with mock.patch.object(ReadOnlyWorksheet, "iter_rows", counted):
            read = table.read_table(data, "huge.xlsx")
        self.assertLessEqual(len(seen), TABLE_SCAN_ROWS)
        self.assertEqual(
            (read.headers, read.rows), (("Code", "Zone"), (("X03", "rouge"),))
        )
        self.assertTrue(read.truncated)

    def test_a_small_table_with_a_stray_cell_far_down_is_read(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["Code", "Zone"])
        for n in range(99):
            sheet.append([f"X{n + 1}", "rouge"])
        sheet["A25000"] = " "
        out = BytesIO()
        book.save(out)
        read = table.read_table(out.getvalue(), "stray.xlsx")
        self.assertEqual(len(read.rows), 99)
        self.assertTrue(read.truncated)

    def test_a_table_read_whole_is_not_truncated(self):
        self.assertFalse(table.read_table(xlsx(ROWS), "a.xlsx").truncated)
        self.assertFalse(table.read_table(csv_bytes(ROWS), "a.csv").truncated)

    def test_a_csv_followed_by_empty_lines_is_read(self):
        data = csv_bytes(ROWS) + b"\n;;;" * (TABLE_SCAN_ROWS + 5)
        read = table.read_table(data, "empty-tail.csv")
        self.assertEqual(len(read.rows), 2)

    def test_a_part_larger_than_the_bound_is_refused(self):
        data = xlsx(ROWS)
        with mock.patch.object(table, "TABLE_PART_MAX_BYTES", 100):
            with self.assertRaisesMessage(ValueError, "table_too_long"):
                table.read_table(data, "big.xlsx")
        self.assertEqual(len(table.read_table(data, "ok.xlsx").rows), 2)

    def test_a_file_that_is_not_a_workbook_is_unreadable(self):
        with self.assertRaisesMessage(ValueError, "unreadable_table"):
            table.read_table(b"PK not a workbook", "broken.xlsx")

    def test_a_row_wider_than_the_bound_is_refused_at_once(self):
        wide = ";".join(f"c{i}" for i in range(TABLE_MAX_COLUMNS + 1))
        data = "\n".join([wide] + ["X03;a"] * 30000).encode()
        seen = []
        original = table._grid_text

        def counting(raw):
            for item in original(raw):
                seen.append(item)
                yield item

        with mock.patch.object(table, "_grid_text", counting):
            with self.assertRaisesMessage(ValueError, "table_too_wide"):
                table.read_table(data, "w.csv")
        self.assertEqual(len(seen), 1)

    def test_a_header_wider_than_the_limit_is_refused(self):
        wide = tuple(f"c{i}" for i in range(TABLE_MAX_COLUMNS + 1))
        with self.assertRaisesMessage(ValueError, "table_too_wide"):
            table.read_table(xlsx([], headers=wide), "w.xlsx")
        with self.assertRaisesMessage(ValueError, "table_too_wide"):
            table.read_table(csv_bytes([], headers=wide), "w.csv")

    def test_a_text_table_with_too_many_lines_is_refused(self):
        lines = "\n".join(["Code;Zone"] + ["X03;a"] * (TABLE_SCAN_ROWS + 5))
        with self.assertRaisesMessage(ValueError, "table_too_long"):
            table.read_table(lines.encode(), "long.csv")

    def test_more_data_rows_than_the_limit_are_refused_in_a_sheet(self):
        big = [("X03", "1", "", "")] * (TABLE_MAX_ROWS + 1)
        with self.assertRaisesMessage(ValueError, "table_too_long"):
            table.read_table(xlsx(big), "b.xlsx")


class HeaderLineTests(SimpleTestCase):
    def sheet(self, cells):
        book = Workbook()
        sheet = book.active
        for (row, col), value in cells.items():
            sheet.cell(row=row, column=col, value=value)
        out = BytesIO()
        book.save(out)
        return out.getvalue()

    def test_a_title_row_above_the_header_is_skipped(self):
        data = self.sheet(
            {
                (1, 1): "Campagne mars 2026",
                (3, 1): "Code",
                (3, 2): "Zone",
                (4, 1): "X03",
                (4, 2): "rouge",
            }
        )
        t = table.read_table(data, "points.xlsx")
        self.assertEqual(t.headers[:2], ("Code", "Zone"))
        self.assertEqual(t.header_line, 3)
        self.assertEqual(t.rows[0][:2], ("X03", "rouge"))

    def test_a_remembered_header_finds_the_header_line(self):
        data = self.sheet(
            {
                (1, 1): "Intro",
                (2, 1): "Opérateur",
                (2, 2): "Valeur",
                (3, 1): "Ana",
                (3, 2): "1",
            }
        )
        t = table.read_table(
            data, "p.xlsx", known={"operateur": "note", "valeur": "point"}
        )
        self.assertEqual(t.header_line, 2)

    def test_a_header_with_two_known_names_is_not_replaced_by_a_later_line(self):
        data = b"Code;Folio;Remarques\nX03;12v;a\nX04;13;b\nPoint;Note;x\n"
        read = table.read_table(data, "p.csv")
        self.assertEqual((read.header_line, read.headers[0]), (1, "Code"))
        self.assertEqual(len(read.rows), 3)

    def test_an_ignored_header_does_not_count_as_recognised(self):
        data = b"Titre;Auteur;Autre\nCode;Zone;x\nX03;rouge;1\n"
        read = table.read_table(
            data, "p.csv", known={"titre": "ignore", "auteur": "ignore"}
        )
        self.assertEqual(read.header_line, 2)

    def test_a_line_of_values_above_the_table_is_never_the_header(self):
        data = (
            b"Date;22/03/2024\nOperator;MH\nCode;Folio;Note\n"
            b"XRF1;12v;ok\nXRF2;13r;ok\n"
        )
        read = table.read_table(data, "p.csv")
        self.assertEqual((read.header_line, read.headers[0]), (3, "Code"))
        self.assertEqual(len(read.rows), 2)

    def test_a_line_with_a_number_is_never_the_header(self):
        data = b"Code;Folio;3\nXRF1;12v;ok\n"
        read = table.read_table(data, "p.csv")
        self.assertEqual(read.header_line, 1)
        data = b"Note;12\nCode;Folio\nXRF1;12v\n"
        read = table.read_table(data, "p.csv")
        self.assertEqual(read.header_line, 2)

    def test_without_a_known_header_the_first_line_is_the_header(self):
        t = table.read_table(csv_bytes(ROWS, headers=("a", "b", "c", "d")), "p.csv")
        self.assertEqual((t.header_line, t.headers[0]), (1, "a"))

    def test_a_title_then_a_header_with_one_known_column_is_found(self):
        data = self.sheet(
            {
                (1, 1): "Table S2 \u2014 measurements",
                (6, 1): "Operator",
                (6, 2): "Date",
                (6, 3): "Remarks",
                (7, 1): "Ana",
                (7, 2): "12/02/2026",
            }
        )
        t = table.read_table(data, "s2.xlsx")
        self.assertEqual(
            (t.header_line, t.headers), (6, ("Operator", "Date", "Remarks"))
        )
        self.assertEqual(t.lines, (7,))

    def test_a_data_line_lower_down_never_replaces_a_header_with_a_known_column(self):
        data = b"Ref.;Folio;Other\nA1;12v;a\nA2;13r;b\nPoint;Note;x\n"
        read = table.read_table(data, "p.csv")
        self.assertEqual((read.header_line, read.headers[0]), (1, "Ref."))
        self.assertEqual(len(read.rows), 3)

    def test_a_one_cell_line_is_never_the_header_even_with_a_known_word(self):
        read = table.read_table(b"Notes\nPoint;Folio\nP1;12v\n", "p.csv")
        self.assertEqual((read.header_line, read.headers), (2, ("Point", "Folio")))
        read = table.read_table(b"Notes\nPoint;Other\nP1;a\n", "p.csv")
        self.assertEqual((read.header_line, read.headers), (2, ("Point", "Other")))

    def test_a_known_column_after_the_search_window_is_not_a_header(self):
        lines = ["x;y"] * table.HEADER_SEARCH_LINES + ["Code;Zone", "X03;rouge"]
        read = table.read_table("\n".join(lines).encode(), "p.csv")
        self.assertEqual(read.header_line, 1)

    def test_blank_lines_do_not_shift_locators(self):
        data = self.sheet(
            {(1, 1): "Code", (1, 2): "Zone", (4, 1): "X03", (4, 2): "rouge"}
        )
        t = table.read_table(data, "points.xlsx")
        self.assertEqual(t.lines, (4,))
        mapping = table.map_columns(t.headers, {})
        (partial,) = table.partials(t, mapping, SHELFMARK, CODES)[0]
        locators = {c.locator for c in partial.claims}
        self.assertEqual(locators, {"points.xlsx!A4", "points.xlsx!B4"})
        self.assertEqual(partial.anchors, ("line:4",))

    def test_text_tables_keep_their_line_numbers_too(self):
        data = b"Titre\n\nCode;Zone\nX03;rouge\n"
        t = table.read_table(data, "p.csv")
        self.assertEqual((t.header_line, t.lines), (3, (4,)))


class ChosenHeaderTests(SimpleTestCase):
    TEXT = "Campagne mars;;\nCode;Zone;Reste\nX03;rouge;a\nX04;bleu;b\n"

    def test_a_chosen_line_is_the_header_in_place_of_the_detected_one(self):
        found = table.read_table(self.TEXT.encode(), "p.csv", header_line=3)
        self.assertEqual((found.header_line, found.headers), (3, ("X03", "rouge", "a")))
        self.assertEqual(found.rows, (("X04", "bleu", "b"),))
        self.assertEqual(found.lines, (4,))

    def test_without_a_chosen_line_the_detection_stays(self):
        found = table.read_table(self.TEXT.encode(), "p.csv")
        self.assertEqual((found.header_line, found.headers[0]), (2, "Code"))

    def test_a_chosen_line_that_holds_nothing_leaves_the_detection(self):
        found = table.read_table(self.TEXT.encode(), "p.csv", header_line=9)
        self.assertEqual(found.header_line, 2)

    def test_the_table_keeps_its_first_eight_lines_whatever_the_header(self):
        lines = "\n".join(f"L{n};x" for n in range(1, 12))
        found = table.read_table(lines.encode(), "p.csv", header_line=4)
        self.assertEqual([n for n, _ in found.preview], [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(found.preview[3][1], ("L4", "x"))

    def test_read_gives_the_table_and_the_mapping_the_build_uses(self):
        found, mapping = table.read(self.TEXT.encode(), "p.csv", {}, header_line=2)
        self.assertEqual(found.header_line, 2)
        self.assertEqual(mapping, {"Code": "code", "Zone": "word", "Reste": None})

    def test_the_summary_shows_lines_columns_and_what_is_recognised(self):
        found, mapping = table.read(self.TEXT.encode(), "p.csv", {"reste": "ignore"})
        shown = table.summary(found, mapping)
        self.assertEqual(shown["header_line"], 2)
        self.assertEqual(shown["line_numbers"], [1, 2, 3, 4])
        self.assertEqual(shown["lines"][1], ["Code", "Zone", "Reste"])
        self.assertEqual(
            shown["columns"],
            [
                {"header": "Code", "key": "Code", "field": "code", "ignored": False},
                {"header": "Zone", "key": "Zone", "field": "word", "ignored": False},
                {"header": "Reste", "key": "Reste", "field": None, "ignored": True},
            ],
        )
        self.assertEqual((shown["recognised"], shown["total"]), (2, 3))

    def test_the_summary_cuts_cells_and_lines(self):
        long = "x" * 200
        data = "\n".join(f"Code;{long}" for _ in range(12)).encode()
        found, mapping = table.read(data, "p.csv", {})
        shown = table.summary(found, mapping)
        self.assertEqual(len(shown["lines"]), table.SUMMARY_LINES)
        self.assertEqual(len(shown["lines"][0][1]), table.SUMMARY_CELL_MAX)

    def test_a_column_carries_the_whole_header_a_decision_names(self):
        named, endless = "h" * 120, "e" * 201
        found, mapping = table.read(
            f"Code;{named};{endless}\nA1;x;y".encode(), "p.csv", {}
        )
        columns = table.summary(found, mapping)["columns"]
        self.assertEqual(
            [(len(c["header"]), c["key"]) for c in columns],
            [(4, "Code"), (80, named), (80, None)],
        )


class MapColumnsTests(TestCase):
    def test_a_remembered_name_wins_for_the_first_line_of_a_long_header(self):
        header = "Code labo\n(interne)"
        self.assertEqual(
            table.map_columns((header,), {"code labo": "code"})[header], "code"
        )

    def test_a_remembered_ignore_wins_over_a_built_in_first_line(self):
        header = "Full file name\n(see the standard)"
        known = {"full file name": "ignore"}
        self.assertEqual(table.map_columns((header,), known)[header], "ignore")

    def test_built_in_headers_are_mapped(self):
        got = table.map_columns(
            ("Code", "Folio", "Zone", "Prélèvement", "Opérateur"), {}
        )
        self.assertEqual(
            got,
            {
                "Code": "code",
                "Folio": "folio",
                "Zone": "word",
                "Prélèvement": "sample",
                "Opérateur": None,
            },
        )

    def test_a_remembered_column_is_mapped(self):
        user = User.objects.create_user("colu", password="x")
        settings_store.remember(user, "column", "Opérateur", "note")
        known = settings_store.load(user, "column")
        got = table.map_columns(("Code", " opérateur "), known)
        self.assertEqual(got["Code"], "code")
        self.assertEqual(got[" opérateur "], "note")

    def test_a_remembered_header_wins_and_an_invalid_field_is_unknown(self):
        got = table.map_columns(("Code", "Date"), {"code": "note", "date": "bogus"})
        self.assertEqual(got, {"Code": "note", "Date": None})


class IgnoredColumnTests(SimpleTestCase):
    def test_an_ignored_header_maps_to_no_field(self):
        got = table.map_columns(("Code", "Opérateur"), {"operateur": "ignore"})
        self.assertEqual(got, {"Code": "code", "Opérateur": "ignore"})

    def test_an_ignored_header_is_not_unknown_and_gives_no_claim(self):
        found, unknown = run(
            [("X03", "1", "Ana")],
            headers=("Code", "Folio", "Opérateur"),
            known={"operateur": "ignore"},
        )
        self.assertEqual(unknown, [])
        self.assertEqual({c.field for c in found[0].claims}, {"code", "folio"})


class PartialsTests(SimpleTestCase):
    def test_a_row_becomes_a_partial_with_located_claims(self):
        found, unknown = run(ROWS)
        self.assertEqual(unknown, [])
        first = found[0]
        self.assertEqual(first.family, "xrf")
        self.assertEqual(first.number, "3")
        self.assertEqual(first.folio, "12v")
        self.assertEqual(first.code, "X03")
        self.assertIn(
            Claim("sample", True, "oui", "table", "points.xlsx!D2"), first.claims
        )
        self.assertIn(
            Claim("word", "rouge", "rouge", "table", "points.xlsx!C2"), first.claims
        )
        second = found[1]
        self.assertEqual(second.folio, "13")
        self.assertIn(
            Claim("sample", False, "", "table", "points.xlsx!D3"), second.claims
        )

    def test_an_empty_sample_cell_claims_nothing_when_no_line_says_yes(self):
        found, _ = run([("X03", "12v", "", ""), ("X04", "13", "", "")])
        for partial in found:
            self.assertNotIn("sample", {c.field for c in partial.claims})

    def test_an_explicit_no_is_a_claim_even_when_no_line_says_yes(self):
        found, _ = run([("X03", "12v", "", "non"), ("X04", "13", "", "")])
        self.assertIn(
            Claim("sample", False, "non", "table", "points.xlsx!D2"), found[0].claims
        )
        self.assertNotIn("sample", {c.field for c in found[1].claims})

    def test_an_empty_sample_cell_is_a_no_when_a_line_of_the_column_says_yes(self):
        found, _ = run([("X03", "12v", "", "x"), ("X04", "13", "", "")])
        self.assertIn(
            Claim("sample", False, "", "table", "points.xlsx!D3"), found[1].claims
        )

    def test_the_folio_column_wins_over_the_code(self):
        found, _ = run([("X03f5v", "12v", "", "")])
        self.assertEqual(found[0].folio, "12v")
        found, _ = run([("X03f5v", "", "", "")])
        self.assertEqual(found[0].folio, "5v")

    def test_a_month_date_is_the_whole_month(self):
        for text, want in (
            ("02/2026", {"start": "2026-02-01", "end": "2026-02-28"}),
            ("02/2024", {"start": "2024-02-01", "end": "2024-02-29"}),
            ("04/2026", {"start": "2026-04-01", "end": "2026-04-30"}),
        ):
            found, _ = run([("X03", text)], headers=("Code", "Date"))
            claim = next(c for c in found[0].claims if c.field == "date")
            self.assertEqual(claim.value, want)
            self.assertEqual(claim.raw, text)

    def test_full_dates(self):
        for text, want in (
            ("12/02/2026", "2026-02-12"),
            ("12.02.2026", "2026-02-12"),
            ("2026-02-12", "2026-02-12"),
            ("garbage", None),
            ("13/13/2026", None),
        ):
            found, _ = run([("X03", text)], headers=("Code", "Date"))
            claim = next(c for c in found[0].claims if c.field == "date")
            self.assertEqual(claim.value, want, text)
            self.assertEqual(claim.raw, text)

    def test_a_spreadsheet_date_cell_is_its_iso_date(self):
        found, _ = run(
            [("X03", datetime.datetime(2026, 2, 12))], headers=("Code", "Date")
        )
        claim = next(c for c in found[0].claims if c.field == "date")
        self.assertEqual((claim.value, claim.raw), ("2026-02-12", "12/02/2026"))

    def test_a_compact_date_is_the_iso_day(self):
        for text, want in (
            ("20240322", "2024-03-22"),
            ("12345678", None),
            ("20241345", None),
            ("18991231", None),
            ("21000101", None),
            ("2024032", None),
        ):
            found, _ = run([("X03", text)], headers=("Code", "Date"))
            claim = next(c for c in found[0].claims if c.field == "date")
            self.assertEqual(claim.value, want, text)

    def test_a_compact_date_in_a_spreadsheet_number_cell(self):
        found, _ = run([("X03", 20240322)], headers=("Code", "Date"))
        claim = next(c for c in found[0].claims if c.field == "date")
        self.assertEqual(claim.value, "2024-03-22")

    def test_an_unknown_column_is_reported_not_dropped(self):
        found, unknown = run(
            [("X03", "1", "Ana")], headers=("Code", "Folio", "Opérateur")
        )
        self.assertEqual(unknown, ["Opérateur"])
        self.assertEqual(len(found), 1)

    def test_a_row_without_code_keeps_its_values_and_an_empty_row_goes(self):
        found, _ = run([("", "rouge"), ("", "")], headers=("Code", "Zone"))
        self.assertEqual(len(found), 1)
        self.assertEqual(
            (found[0].code, found[0].family, found[0].number), (None, None, None)
        )

    def test_a_column_letter_past_z(self):
        headers = tuple(f"h{i}" for i in range(26)) + ("Code",)
        found, _ = run([("",) * 26 + ("X03",)], headers=headers)
        self.assertIn(
            Claim("code", "X03", "X03", "table", "points.xlsx!AA2"), found[0].claims
        )

    def test_an_instrument_cell_has_the_shape_of_a_header_instrument(self):
        found, _ = run([("X03", "Elio")], headers=("Code", "Instrument"))
        claim = next(c for c in found[0].claims if c.field == "instrument")
        self.assertEqual(claim.value, {"name": "Elio", "serial": None})
        self.assertEqual(claim.raw, "Elio")


class FileColumnTests(SimpleTestCase):
    def test_every_file_header_maps_to_the_file_field(self):
        names = (
            "Fichier",
            "File",
            "filename",
            "File name",
            "Nom du fichier",
            "Nom de fichier",
            "Spectrum file",
        )
        mapped = table.map_columns(names, {})
        self.assertEqual(set(mapped.values()), {"file"})

    def test_a_bare_spectrum_column_is_not_a_file_column(self):
        mapped = table.map_columns(("Spectrum", "Spectre"), {})
        self.assertEqual(set(mapped.values()), {None})

    def test_a_file_cell_that_is_a_bare_number_sets_no_stem_but_stays_a_claim(self):
        found, _ = run([("X03", "12v", "1")], headers=("Code", "Folio", "File"))
        (partial,) = found
        self.assertIsNone(partial.stem)
        claim = next(c for c in partial.claims if c.field == "file")
        self.assertEqual(claim.value, "1")

    def test_a_file_cell_sets_the_stem_and_keeps_the_code_reading(self):
        found, _ = run(
            [("X03", "12v", "asd/Blue_1_spectrum.spx")],
            headers=("Code", "Folio", "File"),
        )
        (partial,) = found
        self.assertEqual(partial.stem, "blue_1")
        self.assertEqual(
            (partial.family, partial.number, partial.folio), ("xrf", "3", "12v")
        )
        claim = next(c for c in partial.claims if c.field == "file")
        self.assertEqual(claim.value, "asd/Blue_1_spectrum.spx")

    def test_a_file_cell_with_a_folder_gives_the_folded_folder(self):
        found, _ = run(
            [("X03", "Run1\\Sub/Blue_1.spx"), ("X04", "Blue_2.spx")],
            headers=("Code", "File"),
        )
        self.assertEqual([p.folder for p in found], ["run1/sub", ""])
        self.assertEqual([p.stem for p in found], ["blue_1", "blue_2"])

    def test_a_line_without_a_file_has_no_stem(self):
        found, _ = run([("X03", "")], headers=("Code", "File"))
        self.assertIsNone(found[0].stem)

    def test_a_line_with_only_a_file_is_kept(self):
        found, _ = run([("", "blue_1.spx")], headers=("Code", "File"))
        self.assertEqual([p.stem for p in found], ["blue_1"])


class IdentifyingCellTests(SimpleTestCase):
    def test_a_table_with_no_identifying_column_lists_no_measurement(self):
        found, _ = run(
            [("2026-02-12", "dated to the tenth century"), ("2026-02-13", "")],
            headers=("Date", "Note"),
        )
        self.assertEqual(found, [])

    def test_a_table_with_only_a_page_column_lists_measurements(self):
        found, _ = run([("12v", "2026-02-12")], headers=("Folio", "Date"))
        self.assertEqual([p.folio for p in found], ["12v"])

    def test_a_header_on_several_lines_is_known_by_its_first_line(self):
        header = "Full file name\n(see the naming standard)"
        mapping = table.map_columns((header, "Remarks"), {})
        self.assertEqual(mapping[header], "file")

    def test_a_remembered_header_on_several_lines_wins_over_its_first_line(self):
        header = "Full file name\n(see the naming standard)"
        known = {table.fold(header.strip()): "code"}
        self.assertEqual(table.map_columns((header,), known)[header], "code")
