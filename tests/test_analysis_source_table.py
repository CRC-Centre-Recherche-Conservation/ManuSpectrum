import datetime
import re
import time
import zipfile
from io import BytesIO

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from openpyxl import Workbook

from manuspectrum.analysis_batches import settings_store
from manuspectrum.analysis_batches.sources import table
from manuspectrum.analysis_batches.sources.base import Claim
from manuspectrum.constants.analysis_batches import (
    TABLE_MAX_COLUMNS,
    TABLE_MAX_ROWS,
    TABLE_SCAN_ROWS,
)

CODES = {"X": "xrf"}
SHELFMARK = "AB12"
HEADERS = ("Code", "Folio", "Zone", "Prélèvement")
ROWS = (("X03", "12v", "rouge", "oui"), ("X04", "13", "bleu", ""))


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
    def test_a_sheet_declaring_a_million_rows_is_refused_fast(self):
        data = million_row_sheet()
        started = time.monotonic()
        with self.assertRaisesMessage(ValueError, "table_too_long"):
            table.read_table(data, "huge.xlsx")
        self.assertLess(time.monotonic() - started, 1.0)

    def test_a_header_wider_than_the_limit_is_refused(self):
        wide = tuple(f"c{i}" for i in range(TABLE_MAX_COLUMNS + 1))
        with self.assertRaisesMessage(ValueError, "table_too_wide"):
            table.read_table(xlsx([], headers=wide), "w.xlsx")
        with self.assertRaisesMessage(ValueError, "table_too_wide"):
            table.read_table(csv_bytes([], headers=wide), "w.csv")

    def test_a_text_table_with_too_many_lines_is_refused(self):
        lines = "\n".join(["Code;Zone"] + [""] * (TABLE_SCAN_ROWS + 5) + ["X03;a"])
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

    def test_without_two_known_headers_the_first_line_is_the_header(self):
        t = table.read_table(csv_bytes(ROWS, headers=("a", "b", "c", "d")), "p.csv")
        self.assertEqual((t.header_line, t.headers[0]), (1, "a"))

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


class MapColumnsTests(TestCase):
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
