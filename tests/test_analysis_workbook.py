import io
import uuid
from unittest import mock

from django.utils import timezone
from arches.extensions.controlled_lists.models import ListItem, ListItemValue
from openpyxl import load_workbook

from manuspectrum.analysis_batches import geometry, rows, workbook
from manuspectrum.analysis_batches.sources import table
from manuspectrum.analysis_batches.sources.base import folio_key
from manuspectrum.measurement_files.decisions import FAMILIES, MACRO_MICRO
from manuspectrum.models import AnalysisRow, MeasurementItem
from tests.test_analysis_api import CAMPAIGN, ApiCase
from tests.test_analysis_targets import OTHER_ITEM, XRF_ITEMS, make_list

LABELS = ["1r", "1v", "f. 2r", "Plat supérieur", "Garde 3", "folio 2r"]
"""Canvas labels of a manuscript: two do not name a page, one repeats another."""


def canvases(labels):
    return [
        {"id": f"c{n}", "label": label, "image": {}} for n, label in enumerate(labels)
    ]


def cell(value, degree="read"):
    return {
        "value": value,
        "degree": degree,
        "source": "table",
        "conflict": False,
        "claims": [],
    }


TECHNIQUES = [
    (XRF_ITEMS[0], "Handheld XRF", "Fluorescence X de poche"),
    (XRF_ITEMS[1], "Portable XRF", "Fluorescence X portable"),
    (OTHER_ITEM, "Other technique", "Autre technique"),
]
"""The technique list of the test database: ids of three presets, labels in both languages."""


MAIN_FIRST = ["Handheld XRF", "Portable XRF", "Other technique"]
"""The order of the list sheet: techniques with an XY configuration by family, then the others."""


class WorkbookCase(ApiCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_list(cls, ("analysis", "analysis_technique_used"), TECHNIQUES)

    def make_row(self, run, order, name="X1_f1r.mca", kind="point", **cells):
        row = AnalysisRow.objects.create(
            run=run,
            position=order,
            key=f"k{order}",
            origin="sources",
            kind=kind,
            cells={f: v if isinstance(v, dict) else cell(v) for f, v in cells.items()},
            state="draft",
        )
        if name:
            self.measure(run, name, row=row)
        return row

    def run_with(self, **options):
        return self.make_batch(state="review", **{**CAMPAIGN, **options})

    def sheets(self, run, labels=()):
        with mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m" if labels else "", canvases(labels)),
        ):
            data = workbook.build(run)
        return load_workbook(io.BytesIO(data)), data

    def read_back(self, data):
        found, mapping = table.read(data, "campaign.xlsx", {})
        return found, mapping

    def lines_of(self, data):
        found, mapping = self.read_back(data)
        fields = [mapping[h] for h in found.headers]
        return [dict(zip(fields, row)) for row in found.rows]


class HeaderTests(WorkbookCase):
    def test_every_header_of_both_languages_reads_as_its_field(self):
        for language in ("en", "fr"):
            run = self.run_with()
            run.language = language
            _, data = self.sheets(run)
            found, mapping = self.read_back(data)
            expected = [field for field, _ in workbook.HEADERS[language]]
            self.assertEqual([mapping[h] for h in found.headers], expected, language)
            self.assertEqual(
                list(found.headers), [h for _, h in workbook.HEADERS[language]]
            )

    def test_the_headers_are_the_built_in_words_and_nothing_else(self):
        for language, entries in workbook.HEADERS.items():
            for field, header in entries:
                self.assertEqual(
                    table.BUILT_IN_COLUMNS.get(table.fold(header)), field, header
                )

    def test_the_french_headers_name_the_sample_and_the_file(self):
        fr = dict(workbook.HEADERS["fr"])
        self.assertEqual((fr["sample"], fr["file"]), ("Prélèvement", "Fichier"))


class TechniqueListTests(WorkbookCase):
    def column(self, run):
        book, _ = self.sheets(run)
        return [c.value for c in book.worksheets[1]["A"] if c.value][1:]

    def test_no_hand_written_technique_vocabulary_is_left(self):
        self.assertFalse(hasattr(workbook, "TECHNIQUE_WORDS"))
        self.assertFalse(hasattr(workbook, "technique_words"))

    def test_the_technique_list_offers_the_labels_of_the_database_list_main_ones_first(
        self,
    ):
        self.assertEqual(
            self.column(self.run_with()),
            MAIN_FIRST,
        )

    def test_the_labels_are_those_of_the_run_language(self):
        run = self.run_with()
        run.language = "fr"
        self.assertEqual(
            self.column(run),
            ["Fluorescence X de poche", "Fluorescence X portable", "Autre technique"],
        )

    def test_an_item_added_to_the_list_appears_without_any_code_change(self):
        item = ListItem.objects.create(
            list=ListItem.objects.get(pk=XRF_ITEMS[0]).list,
            uri="https://example.org/new-technique",
            sortorder=9,
        )
        ListItemValue.objects.create(
            list_item=item, valuetype_id="prefLabel", language_id="en", value="Aardvark"
        )
        self.assertEqual(self.column(self.run_with())[-1], "Aardvark")

    def test_a_chosen_item_is_written_as_its_label(self):
        run = self.run_with(techniques={"xrf": XRF_ITEMS[1]})
        self.make_row(run, 0, technique="xrf")
        _, data = self.sheets(run)
        (line,) = self.lines_of(data)
        self.assertEqual(line["technique"], "Portable XRF")

    def test_a_family_without_a_chosen_item_leaves_the_cell_empty(self):
        run = self.run_with(techniques={"xrf": str(uuid.uuid4())})
        self.make_row(run, 0, technique="xrf")
        self.make_row(run, 1, name="B.mca", technique="uv_vis")
        found = workbook.lines(run)
        self.assertEqual([line["technique"] for line in found], ["", ""])

    def test_an_item_that_has_no_xy_preset_is_written_as_a_label_the_list_offers(self):
        run = self.run_with()
        self.make_row(run, 0, technique=OTHER_ITEM)
        run.language = "fr"
        (line,) = workbook.lines(run)
        self.assertEqual(line["technique"], "Autre technique")
        self.assertIn(line["technique"], self.column(run))

    def test_the_chosen_item_follows_the_label_language(self):
        run = self.run_with(techniques={"xrf": XRF_ITEMS[0]})
        run.language = "fr"
        self.make_row(run, 0, technique="xrf")
        (line,) = workbook.lines(run)
        self.assertEqual(line["technique"], "Fluorescence X de poche")


class BlankWorkbookTests(WorkbookCase):
    def get(self, run):
        with mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m", canvases(LABELS)),
        ):
            return self.client.get(self.name("workbook", run))

    def test_a_run_without_a_row_gets_the_headers_the_lists_and_the_notice(self):
        for state in ("collecting", "review"):
            with self.subTest(state=state):
                run = self.make_batch(state=state, **CAMPAIGN)
                answer = self.get(run)
                self.assertEqual(answer.status_code, 200)
                book = load_workbook(io.BytesIO(answer.content))
                data, lists, notice = book.worksheets
                self.assertEqual(
                    [c.value for c in data[1]],
                    [h for _, h in workbook.HEADERS["en"]],
                )
                self.assertEqual(data.max_row, 1)
                self.assertEqual(
                    [c.value for c in lists["A"] if c.value][1:],
                    MAIN_FIRST,
                )
                self.assertEqual(
                    [c.value for c in lists["C"] if c.value][1:],
                    ["1r", "1v", "f. 2r", "Garde 3"],
                )
                self.assertGreater(len([c for c in notice["A"] if c.value]), 2)


class LinesTests(WorkbookCase):
    def test_a_row_is_written_with_the_cells_a_person_or_a_file_gave(self):
        run = self.run_with()
        self.make_row(
            run,
            0,
            code="X1",
            technique="xrf",
            folio="12v",
            date="2026-02-11",
            word=["Lettrine"],
            sample=True,
            point="P3",
            note="to check",
        )
        (line,) = workbook.lines(run)
        self.assertEqual(
            line,
            {
                "code": "X1",
                "file": "X1_f1r.mca",
                "technique": "",
                "folio": "f12v",
                "date": "2026-02-11",
                "word": "Lettrine",
                "sample": "yes",
                "point": "P3",
                "note": "to check",
            },
        )

    def test_an_assumed_or_deduced_cell_the_instrument_and_a_range_are_never_written(
        self,
    ):
        run = self.run_with()
        self.make_row(
            run,
            0,
            code="X1",
            technique=cell("xrf", "deduced"),
            date=cell({"start": "2026-02-10", "end": "2026-02-12"}),
            folio=cell("3r", "assumed"),
            instrument=cell({"name": "Handheld", "serial": "7"}),
            position=cell({"x": 1}),
            word=cell(["a", "b"]),
        )
        (line,) = workbook.lines(run)
        self.assertEqual(
            {k: v for k, v in line.items() if v}, {"code": "X1", "file": "X1_f1r.mca"}
        )

    def test_a_typed_value_is_written_even_when_its_row_has_other_degrees(self):
        run = self.run_with()
        self.make_row(run, 0, code="X1", technique=cell("raman", "typed"))
        self.assertEqual(workbook.lines(run)[0]["technique"], "")

    def test_an_imaging_row_and_a_row_without_a_file_are_never_written(self):
        run = self.run_with()
        self.make_row(run, 0, name="X1_f1r.mca", code="X1")
        self.make_row(run, 1, name="map_f1r.png", kind="imaging", code="I1")
        self.make_row(run, 2, name="", code="X3")
        self.assertEqual([l["code"] for l in workbook.lines(run)], ["X1"])

    def test_a_row_without_a_measurement_file_is_not_a_line_even_with_an_image(self):
        run = self.run_with()
        row = self.make_row(run, 0, name="", code="X1")
        MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="x.png",
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="image",
            state="prepared",
            row=row,
            touched_at=timezone.now(),
        )
        self.assertEqual(workbook.lines(run), [])

    def test_a_row_in_a_fixed_state_is_never_a_line(self):
        run = self.run_with()
        self.make_row(run, 0, name="a.mca", code="A")
        for position, state in enumerate(rows.FIXED_STATES, start=1):
            row = self.make_row(run, position, name=f"f{position}.mca", code="W")
            AnalysisRow.objects.filter(pk=row.pk).update(
                state=state, key=f"file:run1/f{position}|xrf@31v"
            )
        self.assertEqual([l["code"] for l in workbook.lines(run)], ["A"])

    def test_two_files_of_one_stem_in_two_folders_both_carry_their_folder(self):
        run = self.run_with(same_name="separate")
        for position, (folder, name) in enumerate(
            (("run1", "a.spx"), ("run2", "a.csv")), start=1
        ):
            row = self.make_row(run, position, name="", code=f"X{position}")
            self.measure(run, name, row=row, relative_dir=folder)
        self.assertEqual(
            sorted(l["file"] for l in workbook.lines(run)), ["run1/a.spx", "run2/a.csv"]
        )

    def test_lines_follow_the_order_of_the_rows(self):
        run = self.run_with()
        self.make_row(run, 5, name="b.mca", code="B")
        self.make_row(run, 2, name="a.mca", code="A")
        self.assertEqual([l["code"] for l in workbook.lines(run)], ["A", "B"])

    def test_the_word_of_a_row_with_several_zones_is_left_to_the_person(self):
        run = self.run_with()
        self.make_row(run, 0, code="X1", word=["a", "b"])
        self.assertEqual(workbook.lines(run)[0]["word"], "")

    def test_a_folio_names_the_label_of_its_page_when_the_document_has_one(self):
        run = self.run_with()
        self.make_row(run, 0, code="X1", folio="2r")
        with mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m", canvases(["Plat", "f. 2r"])),
        ):
            self.assertEqual(workbook.lines(run)[0]["folio"], "f. 2r")

    def test_the_path_is_written_only_for_a_name_found_in_two_folders(self):
        run = self.run_with()
        self.make_row(run, 0, name="", code="X1")
        for position, folder in enumerate(("a", "b")):
            row = self.make_row(run, position + 1, name="", code=f"X{position + 2}")
            self.measure(run, "same.mca", row=row, relative_dir=folder)
        self.measure(run, "alone.mca", row=AnalysisRow.objects.get(run=run, key="k0"))
        self.assertEqual(
            sorted(l["file"] for l in workbook.lines(run)),
            ["a/same.mca", "alone.mca", "b/same.mca"],
        )

    def test_the_sample_is_written_in_the_language_of_the_run(self):
        for language, yes, no in (("en", "yes", "no"), ("fr", "oui", "non")):
            run = self.run_with()
            run.language = language
            self.make_row(run, 0, name="a.mca", code="A", sample=True)
            self.make_row(run, 1, name="b.mca", code="B", sample=False)
            found = [l["sample"] for l in workbook.lines(run)]
            self.assertEqual(found, [yes, no])
            self.assertIn(yes, table.SAMPLE_TRUE)
            self.assertIn(no, table.SAMPLE_FALSE)


class BuildTests(WorkbookCase):
    def test_the_data_sheet_is_first_with_its_header_on_the_first_line_frozen(self):
        run = self.run_with()
        self.make_row(run, 0, code="X1")
        book, _ = self.sheets(run)
        first = book.worksheets[0]
        self.assertEqual(
            [c.value for c in first[1]], [h for _, h in workbook.HEADERS["en"]]
        )
        self.assertEqual(first.freeze_panes, "A2")
        self.assertEqual(len(book.worksheets), 3)

    def test_the_lists_are_on_the_second_sheet_and_the_notice_on_the_third(self):
        run = self.run_with()
        book, _ = self.sheets(run, LABELS)
        lists, notice = book.worksheets[1], book.worksheets[2]
        column = [c.value for c in lists["A"] if c.value]
        self.assertEqual(column[1:], MAIN_FIRST)
        self.assertGreater(len([c for c in notice["A"] if c.value]), 2)

    def test_a_value_that_opens_a_formula_stays_text(self):
        run = self.run_with()
        self.make_row(run, 0, name="=cmd.mca", code="=1+1", point="+33 1", note="@x")
        _, data = self.sheets(run)
        (line,) = self.lines_of(data)
        self.assertEqual(
            (line["code"], line["file"], line["point"], line["note"]),
            ("=1+1", "=cmd.mca", "+33 1", "@x"),
        )

    def test_control_characters_are_stripped(self):
        run = self.run_with()
        self.make_row(run, 0, code="X\x011", note="a\x1fb\x0bc")
        _, data = self.sheets(run)
        (line,) = self.lines_of(data)
        self.assertEqual((line["code"], line["note"]), ("X1", "abc"))

    def test_every_cell_of_the_data_sheet_is_text(self):
        run = self.run_with()
        self.make_row(run, 0, code="0012", folio="1r", date="2026-02-11", sample=True)
        book, _ = self.sheets(run)
        types = {c.data_type for row in book.worksheets[0].iter_rows() for c in row}
        self.assertLessEqual(types, {"s", "inlineStr"})

    def test_the_lists_validate_the_sample_and_warn_on_a_technique_or_a_folio(self):
        run = self.run_with()
        self.make_row(run, 0, code="X1")
        book, _ = self.sheets(run, LABELS)
        found = {
            str(v.sqref)[0]: v
            for v in book.worksheets[0].data_validations.dataValidation
        }
        by_header = {c.value: c.column_letter for c in book.worksheets[0][1] if c.value}
        technique = found[by_header["Technique"]]
        sample = found[by_header["Sample"]]
        folio = found[by_header["Folio"]]
        for validation in (technique, sample, folio):
            self.assertEqual(validation.type, "list")
            self.assertIn("!$", validation.formula1)
        self.assertEqual(folio.errorStyle, "warning")
        self.assertEqual(technique.errorStyle, "warning")
        self.assertEqual(
            [c.value for c in book.worksheets[1]["C"] if c.value][1:],
            ["1r", "1v", "f. 2r", "Garde 3"],
        )

    def test_the_canvases_of_the_document_are_read_once(self):
        run = self.run_with()
        self.make_row(run, 0, code="X1", folio="1r")
        with mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m", canvases(LABELS)),
        ) as read:
            workbook.build(run)
        self.assertEqual(read.call_count, 1)

    def test_a_document_without_a_manifest_has_no_folio_list(self):
        run = self.run_with()
        self.make_row(run, 0, code="X1")
        book, _ = self.sheets(run, ())
        validations = book.worksheets[0].data_validations.dataValidation
        columns = {str(v.sqref)[0] for v in validations}
        header = {c.value: c.column_letter for c in book.worksheets[0][1] if c.value}
        self.assertNotIn(header["Folio"], columns)
        self.assertEqual(len(validations), 2)

    def test_five_hundred_lines_are_written_and_read_back(self):
        run = self.run_with()
        found = []
        for n in range(500):
            row = AnalysisRow(
                run=run,
                position=n,
                key=f"k{n}",
                origin="sources",
                kind="point",
                cells={"code": cell(f"X{n}")},
                state="draft",
            )
            found.append(row)
        AnalysisRow.objects.bulk_create(found)
        MeasurementItem.objects.bulk_create(
            MeasurementItem(
                run=run,
                origin="upload",
                source_name=f"f{n}.mca",
                sha256=uuid.uuid4().hex * 2,
                size=1,
                nature="measure",
                state="prepared",
                row=row,
            )
            for n, row in enumerate(found)
        )
        _, data = self.sheets(run)
        self.assertEqual(len(self.lines_of(data)), 500)


class FolioChoiceTests(WorkbookCase):
    def test_a_choice_is_a_label_that_names_a_page_once(self):
        with mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m", canvases(LABELS)),
        ):
            choices = workbook.folio_choices(self.document.pk)
        self.assertEqual(choices, ["1r", "1v", "f. 2r", "Garde 3"])
        for choice in choices:
            self.assertIsNotNone(folio_key(choice))

    def test_a_document_without_a_manifest_has_none(self):
        with mock.patch.object(geometry, "document_canvases", return_value=("", [])):
            self.assertEqual(workbook.folio_choices(self.document.pk), [])
