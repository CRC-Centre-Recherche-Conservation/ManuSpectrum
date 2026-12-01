import datetime
from io import BytesIO

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from openpyxl import Workbook

from manuspectrum.analysis_batches import settings_store
from manuspectrum.analysis_batches.sources import table
from manuspectrum.analysis_batches.sources.base import Claim
from manuspectrum.constants.analysis_batches import TABLE_MAX_ROWS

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
