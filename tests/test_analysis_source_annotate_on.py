import csv
import io

from django.test import SimpleTestCase

from manuspectrum.analysis_batches.sources import annotate_on
from manuspectrum.constants.analysis_batches import TABLE_MAX_ROWS
from manuspectrum.constants.measurement_files import LAB_SHORT_FORMS as COMMON_CODES
from tests import matching_fixtures

HEADERS = (
    "Name", "Type", "Value", "Units", "Character", "Character type", "Reference",
    "Tags", "Author", "Place", "dpiX", "dpiY", "File", "Folder", "Note", "X", "Y",
    "W", "H", "Coordinates", "All_points_x_y", "Picture Tags", "Basis of Record",
    "Catalog Number", "Collection Code", "Collection ID", "Collection Name",
    "DWCA ID", "Family", "Genus", "Institution Code", "Institution ID",
    "Institution Name", "Modified", "Scientific Name", "Specific Epithet",
    "Collector name", "Collect number", "Date of collect", "Latitude", "Longitude",
    "Created", "Family", "Genus", "Higher Classification",
    "Identification Verification Status", "Modified", "Scientific Name",
    "Scientific Name Authorship", "Specific Epithet", "Taxon ID", "Catalog Number",
    "Reference", "Family", "Genus", "Scientific name", "Collection number", "Title",
    "Creator", "Subject/Keywords", "Description", "Publisher", "Contributor",
    "Date", "Type", "Format", "Identifier", "Source", "Language", "Relation",
    "Coverage / place", "Rights Usage Terms", "Contact", "Dimensions", "Resolution",
    "Orientation",
)  # fmt: skip

IMAGE = "https://iiif.example.test/iiif/2/page31v"


def setUpModule():
    global _patches
    _patches = matching_fixtures.patches()


def tearDownModule():
    matching_fixtures.stop(_patches)


def line(**fields):
    """A data line: keys are header names, ``Name#2`` for a repeated header."""
    base = {
        "Name": "XRF_03",
        "Type": "marker",
        "Character": "XRF",
        "X": "303.0",
        "Y": "421.5",
        "Reference#2": IMAGE,
        "Identifier": "31v",
        "Dimensions": "729 x 1000",
    }
    base.update(fields)
    return base


def export_bytes(lines, extra_columns=(), encoding="utf-8-sig"):
    headers = list(HEADERS)
    if extra_columns:
        at = headers.index("Tags") + 1
        headers[at:at] = extra_columns
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(headers)
    for fields in lines:
        row = [""] * len(headers)
        for key, value in fields.items():
            header, _, nth = key.partition("#")
            seen = 0
            for i, h in enumerate(headers):
                if h == header:
                    seen += 1
                    if seen == int(nth or 1):
                        row[i] = value
                        break
        writer.writerow(row)
    return out.getvalue().encode(encoding)


def read(lines, **kw):
    return annotate_on.read_export(
        export_bytes(lines, **kw), "export.csv", "MS 99", COMMON_CODES
    )


def claims(partial, field):
    return [c for c in partial.claims if c.field == field]


class ReadExportTests(SimpleTestCase):
    def test_a_marker_is_a_point_position(self):
        export = read([line()])
        (partial,) = export.partials
        (claim,) = claims(partial, "position")
        self.assertEqual(
            claim.value,
            {
                "image": IMAGE,
                "width": 729,
                "height": 1000,
                "shape": "point",
                "x": 303.0,
                "y": 421.5,
            },
        )
        self.assertEqual(claim.source, "annotations")
        self.assertEqual(claim.locator, "export.csv line 2")
        self.assertEqual(partial.family, "xrf")
        self.assertEqual(partial.number, "3")
        self.assertEqual(partial.code, "XRF_03")

    def test_a_rectangle_keeps_its_size_with_decimal_commas(self):
        export = read(
            [
                line(
                    Type="rectangle",
                    X="190,6117",
                    Y="20,5",
                    W="519,6656",
                    H="30,25",
                    Character="sXRF",
                )
            ]
        )
        (partial,) = export.partials
        value = claims(partial, "position")[0].value
        self.assertEqual(value["shape"], "rect")
        self.assertEqual(value["x"], 190.6117)
        self.assertEqual(value["w"], 519.6656)
        self.assertEqual(value["h"], 30.25)
        self.assertEqual(partial.kind, "imaging")

    def test_the_image_address_is_the_second_reference_column(self):
        export = read([line(**{"Reference": "wrong", "Reference#2": IMAGE})])
        value = claims(export.partials[0], "position")[0].value
        self.assertEqual(value["image"], IMAGE)

    def test_the_page_comes_from_identifier(self):
        (partial,) = read([line()]).partials
        self.assertEqual(partial.folio, "31v")
        self.assertEqual(claims(partial, "folio")[0].value, "31v")

    def test_tags_become_words_without_the_technique(self):
        (partial,) = read(
            [line(Character="FORS", Name="F_01", Tags="FORS, rouge")]
        ).partials
        words = claims(partial, "word")
        self.assertEqual([c.value for c in words], ["rouge"])
        self.assertEqual(claims(partial, "technique")[0].value, "fors")

    def test_an_added_column_does_not_shift_the_reading(self):
        lines = [line(Tags="XRF, bleu"), line(Name="XRF_04", X="10", Y="20")]
        self.assertEqual(read(lines), read(lines, extra_columns=("Nouveau",)))

    def test_the_new_model_genres_are_read(self):
        export = read(
            [
                line(Name="P_01", Character="Ponctuelle", X="10"),
                line(Name="I_01", Character="Imagerie_Chimique", X="500"),
                line(Name="C_01", Character="Composant", Tags="Composant, initiale"),
                line(Name="E_01", Character="Echantillon", X="900", Y="900"),
            ]
        )
        kinds = {p.code: p.kind for p in export.partials}
        self.assertEqual(kinds["P_01"], "point")
        self.assertEqual(kinds["I_01"], "imaging")
        self.assertEqual(kinds["E_01"], "point")
        self.assertNotIn("C_01", kinds)
        (zone,) = export.component_zones
        self.assertEqual(zone["label"], "C_01")
        self.assertEqual(zone["folio"], "31v")
        self.assertEqual(zone["tags"], ["initiale"])
        self.assertEqual(zone["position"]["shape"], "point")
        self.assertEqual(export.unknown_genres, ())

    def test_an_unknown_genre_is_reported(self):
        export = read(
            [line(Name="Z_01", Character="Autre"), line(Name="Z_02", Character="Autre")]
        )
        self.assertEqual(export.unknown_genres, ("Autre",))
        self.assertEqual(len(export.partials), 2)
        self.assertEqual(export.partials[0].kind, "point")

    def test_a_sample_mark_ticks_the_nearest_measure_of_its_page(self):
        export = read(
            [
                line(Name="XRF_01", X="100", Y="100"),
                line(Name="XRF_02", X="400", Y="400"),
                line(Name="P_1", Character="P", X="405", Y="396"),
                line(Name="P_2", Character="P", X="700", Y="900"),
                line(Name="XRF_09", Identifier="32r", X="402", Y="400"),
            ]
        )
        by_code = {p.code: p for p in export.partials}
        (tick,) = claims(by_code["XRF_02"], "sample")
        self.assertIs(tick.value, True)
        self.assertEqual(tick.raw, "P_1")
        self.assertEqual(claims(by_code["XRF_01"], "sample"), [])
        self.assertEqual(claims(by_code["XRF_09"], "sample"), [])
        lone = by_code["P_2"]
        self.assertTrue(claims(lone, "sample")[0].value)
        self.assertEqual(claims(lone, "technique"), [])
        self.assertNotIn("P_1", by_code)

    def test_a_zone_is_anchored_by_its_line_and_a_sample_adds_its_own(self):
        export = read(
            [
                line(Name="XRF_01", X="100", Y="100"),
                line(Name="XRF_02", X="400", Y="400"),
                line(Name="P_1", Character="P", X="405", Y="396"),
                line(Name="P_2", Character="P", X="700", Y="900"),
            ]
        )
        by_code = {p.code: p for p in export.partials}
        self.assertEqual(by_code["XRF_01"].anchors, ("line:2",))
        self.assertEqual(by_code["XRF_02"].anchors, ("line:3", "line:4"))
        self.assertEqual(by_code["P_2"].anchors, ("line:5",))

    def test_the_page_falls_back_to_the_folio_read_in_the_name(self):
        (partial,) = read([line(Name="XRF_03_f12v", Identifier="")]).partials
        self.assertEqual(partial.folio, "12v")
        self.assertEqual(claims(partial, "folio")[0].value, "12v")

    def test_more_than_the_row_limit_is_refused(self):
        lines = [line(Name=f"XRF_{n}") for n in range(TABLE_MAX_ROWS + 1)]
        with self.assertRaisesMessage(ValueError, "table_too_long"):
            read(lines)

    def test_unreadable_dimensions_give_no_position(self):
        (partial,) = read([line(Dimensions="n/a")]).partials
        self.assertEqual(claims(partial, "position"), [])
        self.assertEqual(len(claims(partial, "note")), 1)

    def test_the_genre_gives_the_family_the_name_lacks(self):
        (partial,) = read([line(Name="spot 7", Character="FTIR")]).partials
        (technique,) = claims(partial, "technique")
        self.assertEqual(technique.value, "ftir")
        self.assertEqual(technique.rule, "genre_of_zone")

    def test_the_name_family_wins_over_the_genre(self):
        (partial,) = read([line(Name="XRF_03", Character="FTIR")]).partials
        self.assertEqual(partial.family, "xrf")
        self.assertEqual(claims(partial, "technique")[0].rule, "")

    def test_an_unknown_type_gives_no_position(self):
        (partial,) = read([line(Type="polygon")]).partials
        self.assertEqual(claims(partial, "position"), [])

    def test_cp1252_is_read_and_an_empty_export_is_empty(self):
        export = read([line(Tags="XRF, verté")], encoding="cp1252")
        self.assertEqual(
            [c.value for c in claims(export.partials[0], "word")], ["verté"]
        )
        empty = read([])
        self.assertEqual(empty.partials, ())
        self.assertEqual(empty.component_zones, ())

    def test_a_file_without_name_header_is_refused(self):
        with self.assertRaisesMessage(ValueError, "not_an_export"):
            annotate_on.read_export(b"a;b\r\n1;2\r\n", "x.csv", "", COMMON_CODES)
