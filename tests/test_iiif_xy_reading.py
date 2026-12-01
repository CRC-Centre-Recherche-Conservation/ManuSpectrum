"""The ``xyReading`` extension of spectrum bodies, its CSV header and its JSON Schema (C4).

Usage:
    python manage.py test tests.test_iiif_xy_reading --settings=tests.test_settings
"""

import json
import shutil
import tempfile
import uuid
from collections import namedtuple
from pathlib import Path
from unittest import mock

from django.test import Client, SimpleTestCase, override_settings
from jsonschema import Draft7Validator

from manuspectrum.constants.xy_presets import XY_PRESETS
from manuspectrum.iiif import ids, xy_reading
from manuspectrum.models import RendererConfig
from manuspectrum.utils import spectrum_preview
from tests.explorer_fixtures import FEATURES, IIIFCase

SCHEMA = Path(xy_reading.__file__).parent / "schemas" / "xy-reading-1.schema.json"
FIXTURES = Path(__file__).parent / "fixtures" / "xy"
FORS = XY_PRESETS["fors"]["config"]
XRF = XY_PRESETS["xrf"]["config"]
ND = {"id": "CC-BY-ND-4.0", "url": "https://creativecommons.org/licenses/by-nd/4.0/"}


def raw_file(name="S.csv"):
    """A measurement file of the ``xy`` fixtures, as the reading functions take it."""
    return xy_reading.RawFile(
        id="0f3a9c2d-0000-4000-8000-0000000000c7",
        name=name,
        media_type="text/csv",
        path=str(FIXTURES / name),
    )


ShapedFile = namedtuple("ShapedFile", "id name media_type path shape")


def validator():
    with SCHEMA.open(encoding="utf-8") as handle:
        return Draft7Validator(json.load(handle))


class HeaderTests(SimpleTestCase):
    def header(self, x, y):
        return xy_reading.csv_header({"display": {"xAxisLabel": x, "yAxisLabel": y}})

    def test_the_preset_titles_are_the_header(self):
        self.assertEqual(
            xy_reading.csv_header(FORS), ("Wavelength (nm)", "Reflectance (0-1)")
        )

    def test_a_title_parse_float_reads_as_a_number_is_prefixed(self):
        self.assertEqual(self.header("2θ (°)", "1/R"), ("X 2θ (°)", "Y 1/R"))
        self.assertEqual(self.header(".5 mm", "Infinity"), ("X .5 mm", "Y Infinity"))

    def test_a_y_title_matching_an_x_pattern_is_prefixed(self):
        for title in ("Channel counts", "Energy", "time (s)", "Index", "nm", "keV"):
            with self.subTest(title=title):
                self.assertEqual(self.header("Wavelength", title)[1], f"Y {title}")

    def test_commas_and_line_breaks_leave_the_titles(self):
        self.assertEqual(
            self.header("Energy, keV", 'Counts\n"raw"'),
            ("Energy; keV", "Counts 'raw'"),
        )

    def test_an_empty_title_is_x_or_y(self):
        self.assertEqual(xy_reading.csv_header({}), ("x", "y"))
        self.assertEqual(xy_reading.csv_header(None), ("x", "y"))


class ReadingTests(SimpleTestCase):
    def raw(self, name="S.csv"):
        return raw_file(name)

    def test_the_clean_body_reads_its_two_columns(self):
        reading = xy_reading.xy_reading(self.raw(), FORS)

        self.assertEqual(reading["type"], "XYReading")
        self.assertEqual(
            reading["dialect"],
            {"delimiter": ",", "headerRowCount": 1, "encoding": "utf-8"},
        )
        self.assertEqual(
            reading["columns"],
            [{"index": 0, "role": "x"}, {"index": 1, "role": "yLeft"}],
        )
        self.assertEqual(
            reading["x"], {"label": {"none": ["Wavelength (nm)"]}, "reversed": False}
        )
        self.assertEqual(
            reading["y"], [{"axis": "left", "label": {"none": ["Reflectance (0-1)"]}}]
        )
        self.assertEqual(reading["corrections"], [])

    def test_the_raw_reading_names_what_apply_config_honours(self):
        derived = xy_reading.xy_reading(self.raw(), FORS)["derivedFrom"]

        self.assertEqual(derived["id"], ids.data_raw(self.raw().id))
        self.assertEqual(derived["type"], "Dataset")
        self.assertEqual(derived["format"], "text/csv")
        self.assertEqual(
            derived["xyReading"]["columns"],
            [
                {"index": 0, "role": "x"},
                {"index": 1, "role": "yLeft"},
                {"index": 2, "role": "reference"},
            ],
        )
        self.assertNotIn("dialect", derived["xyReading"])
        self.assertNotIn("x", derived["xyReading"])

    def test_reference_normalize_is_a_correction_on_the_raw_file_only(self):
        reading = xy_reading.xy_reading(self.raw(), FORS)
        raw = reading["derivedFrom"]["xyReading"]

        self.assertEqual(raw["multiY"], "reference-normalize")
        self.assertEqual(
            raw["corrections"],
            [
                {
                    "type": "reference-normalize",
                    "expression": "(y - dark) / (reference - dark)",
                    "darkDefault": 0,
                    "epsilon": 1e-12,
                    "onInvalid": "drop-point",
                }
            ],
        )
        xrf = xy_reading.xy_reading(self.raw(), XRF)["derivedFrom"]["xyReading"]
        self.assertNotIn("multiY", xrf)
        self.assertEqual(xrf["corrections"], [])

    def test_a_curator_config_reads_like_a_preset(self):
        config = {"display": {"xAxisLabel": "Depth (µm)", "yAxisLabel": "Signal"}}

        reading = xy_reading.xy_reading(self.raw(), config)

        self.assertEqual(reading["x"]["label"], {"none": ["Depth (µm)"]})
        self.assertNotIn("quantity", reading["x"])
        self.assertNotIn("unit", reading["y"][0])

    def test_a_preset_reads_the_titles_and_direction_stored_in_its_row(self):
        stored = {
            **XRF,
            "display": {
                "xAxisLabel": "Energy (eV)",
                "yAxisLabel": "Net counts",
                "xReversed": True,
            },
        }

        reading = xy_reading.xy_reading(self.raw(), stored)

        self.assertEqual(reading["x"]["label"], {"none": ["Energy (eV)"]})
        self.assertIs(reading["x"]["reversed"], True)
        self.assertEqual(reading["y"][0]["label"], {"none": ["Net counts"]})
        self.assertEqual(xy_reading.csv_header(stored), ("Energy (eV)", "Net counts"))

    def test_every_preset_serialises_to_a_schema_valid_xy_reading(self):
        check = validator()
        for key, preset in XY_PRESETS.items():
            with self.subTest(key=key):
                reading = xy_reading.xy_reading(self.raw(), preset["config"])
                errors = sorted(check.iter_errors(reading), key=str)
                self.assertEqual(errors, [])
                raw = reading["derivedFrom"]["xyReading"]
                self.assertEqual(sorted(check.iter_errors(raw), key=str), [])

    def test_the_schema_refuses_an_unknown_role(self):
        reading = xy_reading.xy_reading(self.raw(), FORS)
        reading["columns"][0]["role"] = "z"

        self.assertTrue(list(validator().iter_errors(reading)))


class WidthTests(SimpleTestCase):
    def test_the_raw_reading_lists_only_the_columns_the_file_holds(self):
        reading = xy_reading.raw_reading(FORS, 2)

        self.assertEqual(
            reading["columns"],
            [{"index": 0, "role": "x"}, {"index": 1, "role": "yLeft"}],
        )
        self.assertNotIn("multiY", reading)
        self.assertEqual(reading["corrections"], [])

    def test_the_raw_reading_of_a_file_holding_the_reference_is_the_correction(self):
        reading = xy_reading.raw_reading(FORS, 3)

        self.assertEqual(reading["multiY"], "reference-normalize")
        self.assertEqual(len(reading["corrections"]), 1)
        self.assertEqual(xy_reading.raw_reading(FORS), reading)

    def test_a_mismatch_publishes_no_y_title_and_the_fallback_header(self):
        shaped = ShapedFile(
            "f", "S.csv", "text/csv", str(FIXTURES / "S.csv"), (2, True)
        )

        reading = xy_reading.xy_reading(shaped, FORS)

        self.assertEqual(reading["y"], [{"axis": "left"}])
        self.assertEqual(xy_reading.csv_header(FORS, 2), ("Wavelength (nm)", "y"))
        self.assertEqual(
            xy_reading.csv_header(FORS, 3), ("Wavelength (nm)", "Reflectance (0-1)")
        )
        self.assertEqual(
            xy_reading.csv_header(FORS), ("Wavelength (nm)", "Reflectance (0-1)")
        )


class CleanCsvTests(SimpleTestCase):
    def test_the_clean_csv_is_streamed_from_the_file(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory, True)
        path = directory / "big.csv"
        path.write_text("".join(f"{350 + i},{i}\n" for i in range(10000)))
        parsed = []
        parse_rows = spectrum_preview.parse_rows

        def counted(lines):
            for row in parse_rows(lines):
                parsed.append(row)
                yield row

        with mock.patch.object(spectrum_preview, "parse_rows", counted):
            chunks = xy_reading.csv_lines(
                xy_reading.RawFile("f", "big.csv", "text/csv", str(path)), {}
            )
            header, first = next(chunks), next(chunks)
            parsed_early = len(parsed)
            rest = "".join(chunks)

        self.assertEqual(header, "x,y\r\n")
        self.assertLess(parsed_early, 10000)
        self.assertEqual(len((first + rest).splitlines()), 10000)

    def test_a_file_of_one_point_has_no_clean_csv(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, directory, True)
        path = directory / "one.csv"
        path.write_text("1,2\n")

        self.assertIsNone(
            xy_reading.csv_lines(
                xy_reading.RawFile("f", "one.csv", "text/csv", str(path)), {}
            )
        )


class BodyTests(IIIFCase):
    def setUp(self):
        super().setUp()
        self.visitor = Client()
        self.fors = str(uuid.uuid4())
        RendererConfig.objects.create(
            configid=self.fors, rendererid=uuid.uuid4(), name="FORS", config=FORS
        )

    def annotation(self):
        response = self.visitor.get(
            f"/iiif/v3/annotation/{self.analyses['open'].pk}/{FEATURES['open']}"
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def body(self, file_id, annotation=None):
        wanted = (ids.data_series(file_id), ids.data_raw(file_id))
        return next(
            b for b in (annotation or self.annotation())["body"] if b["id"] in wanted
        )

    def test_a_readable_file_is_a_clean_csv_body(self):
        file_id = self.stored_file(
            self.analyses["open"], "S.csv", b"350,1,10\n351,2,10\n", config=self.fors
        )

        body = self.body(file_id)

        self.assertEqual(body["id"], ids.data_series(file_id))
        self.assertEqual(body["type"], "Dataset")
        self.assertEqual(body["format"], "text/csv")
        self.assertEqual(body["label"]["en"], ["S.csv, series"])
        self.assertEqual(body["xyReading"]["derivedFrom"]["id"], ids.data_raw(file_id))

    def test_the_reading_names_its_documentation_and_the_raw_file_its_services(self):
        file_id = self.stored_file(
            self.analyses["open"], "S.csv", b"350,1,10\n351,2,10\n", config=self.fors
        )

        body = self.body(file_id)
        derived = body["xyReading"]["derivedFrom"]

        self.assertEqual(body["xyReading"]["conformsTo"], ids.xy_doc())
        self.assertEqual(derived["xyReading"]["conformsTo"], ids.xy_doc())
        self.assertEqual(derived["service"], body["service"])

    def test_the_page_lists_our_context_first_and_p3_last(self):
        self.stored_file(
            self.analyses["open"], "S.csv", b"350,1,10\n351,2,10\n", config=self.fors
        )
        document = self.documents["open"].pk

        page = self.visitor.get(
            f"/iiif/v3/annotation-collection/{document}/page-1"
        ).json()
        annotation = self.annotation()

        for doc in (page, annotation):
            self.assertEqual(
                doc["@context"],
                [
                    ids.xy_context(),
                    "http://iiif.io/api/auth/2/context.json",
                    "http://iiif.io/api/presentation/3/context.json",
                ],
            )

    def test_a_page_without_xy_reading_does_not_list_our_context(self):
        document = self.documents["open"].pk

        page = self.visitor.get(
            f"/iiif/v3/annotation-collection/{document}/page-1"
        ).json()

        self.assertEqual(
            page["@context"], "http://iiif.io/api/presentation/3/context.json"
        )

    def test_the_body_of_an_nd_csv_is_the_raw_file_with_its_reading(self):
        file_id = self.stored_file(
            self.analyses["open"],
            "S.csv",
            b"350,1,10\n351,2,10\n",
            config=self.fors,
            licence=ND,
        )

        body = self.body(file_id)

        self.assertEqual(body["id"], ids.data_raw(file_id))
        self.assertEqual(body["format"], "text/csv")
        self.assertEqual(body["xyReading"]["multiY"], "reference-normalize")
        self.assertNotIn("derivedFrom", body["xyReading"])

    def test_the_body_of_an_instrument_file_is_the_raw_file_without_a_reading(self):
        file_id = self.stored_file(
            self.analyses["open"], "X.mca", (FIXTURES / "elio_xrf.mca").read_bytes()
        )

        body = self.body(file_id)

        self.assertEqual(body["id"], ids.data_raw(file_id))
        self.assertEqual(body["format"], "application/octet-stream")
        self.assertNotIn("xyReading", body)

    def test_the_body_of_an_unreadable_raw_file_has_no_reading(self):
        file_id = self.stored_file(self.analyses["open"], "X.spc", b"\x00\x01")

        body = self.body(file_id)

        self.assertEqual(body["id"], ids.data_raw(file_id))
        self.assertEqual(body["format"], "application/octet-stream")
        self.assertNotIn("xyReading", body)

    def test_a_two_column_file_under_fors_reads_without_reference_or_correction(self):
        file_id = self.stored_file(
            self.analyses["open"],
            "R.csv",
            b"350,0.1\n351,0.2\n",
            config=self.fors,
        )

        body = self.body(file_id)

        self.assertEqual(body["id"], ids.data_series(file_id))
        reading = body["xyReading"]
        self.assertEqual(reading["y"], [{"axis": "left"}])
        raw = reading["derivedFrom"]["xyReading"]
        self.assertEqual(
            raw["columns"], [{"index": 0, "role": "x"}, {"index": 1, "role": "yLeft"}]
        )
        self.assertNotIn("multiY", raw)
        self.assertEqual(raw["corrections"], [])

    def test_a_three_column_file_under_fors_keeps_its_label_and_correction(self):
        file_id = self.stored_file(
            self.analyses["open"], "S.csv", b"350,1,10\n351,2,10\n", config=self.fors
        )

        reading = self.body(file_id)["xyReading"]

        self.assertEqual(
            reading["y"], [{"axis": "left", "label": {"none": ["Reflectance (0-1)"]}}]
        )
        self.assertEqual(
            reading["derivedFrom"]["xyReading"]["multiY"], "reference-normalize"
        )

    def test_the_raw_reading_of_a_two_column_nd_file_lists_the_columns_it_holds(self):
        file_id = self.stored_file(
            self.analyses["open"],
            "R.csv",
            b"350,0.1\n351,0.2\n",
            config=self.fors,
            licence=ND,
        )

        reading = self.body(file_id)["xyReading"]

        self.assertEqual(
            reading["columns"],
            [{"index": 0, "role": "x"}, {"index": 1, "role": "yLeft"}],
        )
        self.assertNotIn("multiY", reading)
        self.assertEqual(reading["corrections"], [])

    def test_an_oversized_two_column_file_under_fors_lists_the_columns_it_holds(self):
        file_id = self.stored_file(
            self.analyses["open"],
            "Big.csv",
            b"350,0.1\n351,0.2\n352,0.3\n",
            config=self.fors,
        )

        with override_settings(SPECTRUM_PREVIEW_MAX_BYTES=5):
            body = self.body(file_id)

        self.assertEqual(body["id"], ids.data_raw(file_id))
        self.assertEqual(
            body["xyReading"]["columns"],
            [{"index": 0, "role": "x"}, {"index": 1, "role": "yLeft"}],
        )
        self.assertNotIn("multiY", body["xyReading"])

    def test_a_file_without_a_data_row_is_the_raw_body(self):
        file_id = self.stored_file(
            self.analyses["open"], "H.csv", b"wavelength,y\n", config=self.fors
        )

        body = self.body(file_id)

        self.assertEqual(body["id"], ids.data_raw(file_id))

    def test_v2_carries_the_reading_and_our_context(self):
        self.stored_file(
            self.analyses["open"], "S.csv", b"350,1,10\n351,2,10\n", config=self.fors
        )

        annotation = self.visitor.get(
            f"/iiif/v2/annotation/{self.analyses['open'].pk}"
        ).json()

        self.assertEqual(
            annotation["@context"],
            [ids.xy_context(), "http://iiif.io/api/presentation/2/context.json"],
        )
        dataset = next(
            r for r in annotation["resource"] if r["@type"] == "dctypes:Dataset"
        )
        self.assertEqual(dataset["xyReading"]["type"], "XYReading")
