import uuid
from io import BytesIO
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from celery.exceptions import SoftTimeLimitExceeded
from django.db import DatabaseError, connection, transaction
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from openpyxl import Workbook

from manuspectrum.analysis_batches import geometry, placement, rows, settings_store
from manuspectrum.analysis_batches.merge import RowDraft, ToDecide
from manuspectrum.analysis_batches.sources import existing
from manuspectrum.analysis_batches.sources.base import Partial
from manuspectrum.constants.analysis_batches import TABLE_SCAN_ROWS
from manuspectrum.measurement_files import decisions, intake, prepare, staging
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from tests.explorer_fixtures import ExplorerCase
from tests import test_measurement_prepare as prepared
from tests.test_analysis_source_annotate_on import IMAGE, export_bytes, line
from tests import matching_fixtures
from tests.test_analysis_targets import OTHER_ITEM, XRF_ITEMS, make_lists, offer

CAMPAIGN = {"date_start": "2026-02-10", "date_end": "2026-02-12"}


def table_bytes(lines, headers="Code;Folio;Zone"):
    return "\n".join([headers, *lines]).encode("utf-8")


class RowsCase(ExplorerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.document = cls.new_resource("document", "Rows manuscript")

    def setUp(self):
        super().setUp()
        patched = matching_fixtures.patches()
        self.addCleanup(matching_fixtures.stop, patched)

    def make_run(self, kind="analyses", state="preparing", **options):
        return MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.document.pk,
            language="en",
            kind=kind,
            state=state,
            options={**CAMPAIGN, **options},
        )

    def measure(self, run, name, **extra):
        return MeasurementItem.objects.create(
            **extra,
            run=run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="measure",
            state="prepared",
            outcome="csv",
            decision="ready",
            touched_at=timezone.now(),
        )

    def staged(self, run, name, data, nature):
        item = MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex * 2,
            size=len(data),
            nature=nature,
            state="prepared",
            outcome="not_measure",
            decision="aside",
            touched_at=timezone.now(),
        )
        suffix = name.rsplit(".", 1)[-1]
        item.staged_name = staging.store(run.id, item.id, data, suffix)
        item.save()
        return item

    def table(self, run, lines, name="points.csv", headers="Code;Folio;Zone"):
        return self.staged(run, name, table_bytes(lines, headers), "table")

    def export(self, run, lines, name="export.csv"):
        return self.staged(run, name, export_bytes(lines), "annotations")

    def rows_of(self, run):
        return list(AnalysisRow.objects.filter(run=run).order_by("position"))

    def by_key(self, run):
        return {r.key: r for r in self.rows_of(run)}


class BuildTests(RowsCase):
    def full_batch(self, state="preparing"):
        run = self.make_run(state=state)
        first = self.measure(run, "X3_f12v.mca")
        self.measure(run, "X4_f12v.mca")
        self.table(run, ["X3;12v;rouge", "X4;12v;bleu"])
        self.export(run, [line(Name="X3", Identifier="12v")])
        return run, first

    def test_a_batch_of_files_a_table_and_an_export_gives_its_rows(self):
        run, first = self.full_batch()
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual([r.key for r in found], ["file:x3_f12v", "file:x4_f12v"])
        self.assertEqual(found[0].origin, "sources")
        self.assertEqual(found[0].cells["word"]["value"], ["rouge"])
        self.assertEqual(found[1].cells["word"]["value"], ["bleu"])
        self.assertEqual(found[0].cells["position"]["source"], "annotations")
        self.assertNotIn("position", found[1].cells)
        first.refresh_from_db()
        self.assertEqual(first.row_id, found[0].id)
        self.assertEqual(found[0].state, "ready")

    def test_building_twice_gives_the_same_rows(self):
        run, _ = self.full_batch()
        rows.build_rows(run)
        before = [(r.key, r.position, r.cells, r.state) for r in self.rows_of(run)]
        rows.build_rows(run)
        after = [(r.key, r.position, r.cells, r.state) for r in self.rows_of(run)]
        self.assertEqual(before, after)

    def test_a_typed_cell_survives_a_rebuild(self):
        run, _ = self.full_batch("review")
        rows.build_rows(run)
        rows.set_cell(self.by_key(run)["file:x3_f12v"], "note", "checked by hand")
        rows.build_rows(run)
        cell = self.by_key(run)["file:x3_f12v"].cells["note"]
        self.assertEqual((cell["value"], cell["degree"]), ("checked by hand", "typed"))

    def test_a_typed_row_survives_a_rebuild(self):
        run, _ = self.full_batch("review")
        rows.build_rows(run)
        added = rows.add_row(run)
        rows.set_cell(added, "code", "Z9")
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual(found[-1].key, added.key)
        self.assertEqual(found[-1].origin, "typed")
        self.assertEqual(found[-1].cells["code"]["value"], "Z9")
        self.assertEqual(len(found), 3)

    def test_files_added_later_join_their_row(self):
        run, _ = self.full_batch()
        rows.build_rows(run)
        later = self.measure(run, "X3_f12v.txt")
        self.measure(run, "X5_f12v.mca")
        rows.build_rows(run)
        found = self.by_key(run)
        self.assertEqual(len(found), 3)
        later.refresh_from_db()
        self.assertEqual(later.row_id, found["file:x3_f12v"].id)
        self.assertEqual(run.items.filter(row=found["file:x3_f12v"]).count(), 2)

    def test_an_unreadable_table_fails_alone(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        bad = self.staged(run, "broken.xlsx", b"PK not a workbook", "table")
        good = self.table(run, ["X3;12v;rouge"])
        with self.assertLogs(rows.logger, "WARNING") as logged:
            rows.build_rows(run)
        self.assertIn(str(bad.id), logged.output[0])
        self.assertNotIn("broken", logged.output[0])
        bad.refresh_from_db()
        good.refresh_from_db()
        self.assertEqual((bad.state, bad.error), ("failed", "unreadable_table"))
        self.assertEqual(good.state, "prepared")
        self.assertEqual(
            self.by_key(run)["file:x3_f12v"].cells["word"]["value"], ["rouge"]
        )

    def test_a_sheet_read_only_up_to_the_scan_is_told_to_the_person(self):
        book = Workbook()
        book.active.append(["Code", "Folio", "Zone"])
        book.active.append(["X3", "12v", "rouge"])
        book.active["A25000"] = " "
        out = BytesIO()
        book.save(out)
        run = self.make_run()
        self.staged(run, "stray.xlsx", out.getvalue(), "table")
        rows.build_rows(run)
        self.assertEqual([r.key for r in self.rows_of(run)], ["xrf:3@12v"])
        decide = rows.to_decide(run)
        self.assertEqual([d for d in decide if d.kind == "unknown_column"], [])
        self.assertEqual(
            [d for d in decide if d.kind == "table_truncated"],
            [
                ToDecide(
                    "table_truncated",
                    "stray.xlsx",
                    (),
                    {"table": "stray.xlsx", "lines": TABLE_SCAN_ROWS},
                )
            ],
        )

    def test_an_export_that_is_not_one_fails_alone(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        bad = self.staged(run, "no.csv", b"a;b\n1;2", "annotations")
        rows.build_rows(run)
        bad.refresh_from_db()
        self.assertEqual((bad.state, bad.error), ("failed", "unreadable_table"))
        self.assertEqual(len(self.rows_of(run)), 1)

    def test_the_naming_rule_is_to_decide_until_confirmed(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        found = [d for d in rows.to_decide(run) if d.kind == "naming_rule"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].key, "files")
        example = found[0].detail["examples"][0]
        self.assertEqual(example["name"], "X3_f12v.mca")
        self.assertIn({"piece": "X3", "meaning": "code"}, example["tokens"])
        run.options = {**run.options, "naming_rule_confirmed": True}
        run.save()
        rows.build_rows(run)
        self.assertEqual(
            [d for d in rows.to_decide(run) if d.kind == "naming_rule"], []
        )

    def test_a_folder_word_is_never_a_token_of_the_naming_rule(self):
        run = self.make_run()
        self.measure(run, "FORS_f10v_01.txt", relative_dir="drop1")
        rows.build_rows(run)
        (found,) = [d for d in rows.to_decide(run) if d.kind == "naming_rule"]
        pieces = [t["piece"] for t in found.detail["examples"][0]["tokens"]]
        self.assertEqual(pieces, ["FORS", "f10v", "01"])

    def test_an_unknown_column_is_to_decide(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        self.table(run, ["X3;12v;rouge;7"], headers="Code;Folio;Zone;Mystery")
        rows.build_rows(run)
        found = [d for d in rows.to_decide(run) if d.kind == "unknown_column"]
        self.assertEqual(
            found, [ToDecide("unknown_column", "Mystery", (), {"table": "points.csv"})]
        )

    def test_the_same_unknown_column_of_two_identical_tables_is_asked_once(self):
        run = self.make_run()
        for folder in ("a", "b"):
            item = self.table(
                run, ["X3;12v;rouge;7"], headers="Code;Folio;Zone;Mystery"
            )
            item.relative_dir = folder
            item.save()
        rows.build_rows(run)
        found = [d for d in rows.to_decide(run) if d.kind == "unknown_column"]
        self.assertEqual(len(found), 1)

    def test_a_technique_word_of_the_table_is_translated_by_a_setting(self):
        settings_store.remember(self.editor, "word", "spectro X", "xrf")
        run = self.make_run()
        self.table(run, ["S1;Spectro X"], headers="Code;Technique")
        rows.build_rows(run)
        cell = self.rows_of(run)[0].cells["technique"]
        self.assertEqual((cell["value"], cell["source"]), ("xrf", "table"))
        self.assertEqual(
            [d for d in rows.to_decide(run) if d.kind == "unknown_word"], []
        )

    def test_a_common_code_and_a_family_are_recognised(self):
        run = self.make_run()
        self.table(run, ["S1;IRTF", "S2;fors"], headers="Code;Technique")
        rows.build_rows(run)
        values = sorted(r.cells["technique"]["value"] for r in self.rows_of(run))
        self.assertEqual(values, ["fors", "ftir"])

    def test_an_unknown_technique_word_is_to_decide_and_gives_no_value(self):
        run = self.make_run()
        self.table(run, ["S1;Quantum"], headers="Code;Technique")
        rows.build_rows(run)
        row = self.rows_of(run)[0]
        self.assertIsNone(row.cells["technique"]["value"])
        self.assertEqual(row.cells["technique"]["claims"][0]["raw"], "Quantum")
        found = [d for d in rows.to_decide(run) if d.kind == "unknown_word"]
        self.assertEqual(
            found,
            [ToDecide("unknown_word", "Quantum", (row.key,), {"field": "technique"})],
        )

    def test_an_unknown_genre_is_to_decide(self):
        run = self.make_run()
        self.export(run, [line(Name="X3_f12v", Character="Mystery", Identifier="12v")])
        rows.build_rows(run)
        found = [d for d in rows.to_decide(run) if d.kind == "unknown_word"]
        self.assertEqual(
            found, [ToDecide("unknown_word", "Mystery", (), {"field": "genre"})]
        )

    def test_component_zones_of_an_export_are_kept_in_the_options(self):
        run = self.make_run()
        self.export(
            run,
            [line(Name="Initial", Character="Composant", Identifier="12v")],
            name="zones.csv",
        )
        rows.build_rows(run)
        run.refresh_from_db()
        zones = run.options["component_zones"]
        self.assertEqual(len(zones), 1)
        self.assertEqual(zones[0]["export"], "zones.csv")

    def test_options_written_by_others_survive_a_build(self):
        run = self.make_run(set_aside=["report.pdf"])
        self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        run.refresh_from_db()
        self.assertEqual(run.options["set_aside"], ["report.pdf"])
        self.assertEqual(run.options["date_start"], "2026-02-10")
        self.assertIn("to_decide", run.options)

    def test_images_that_do_not_group_are_listed(self):
        run = self.make_run()
        self.staged(run, "S1_f12v_map-Fe.png", b"\x89PNG", "image")
        rows.build_rows(run)
        run.refresh_from_db()
        self.assertEqual(len(run.options["ungrouped_images"]), 1)


class IsolatedImageBuildTests(RowsCase):
    def build(self, **options):
        run = self.make_run(**options)
        measure = self.measure(run, "X3_f12v.mca")
        near = self.staged(run, "X3_f12v_loupe.jpg", b"jpg", "image")
        far = self.staged(run, "X9_f12v_loupe.jpg", b"jpg", "image")
        rows.build_rows(run)
        return run, measure, near, far

    def moved(self, *items):
        for item in items:
            item.refresh_from_db()

    def test_an_image_named_after_a_measurement_is_its_view_by_default(self):
        run, measure, near, _ = self.build()
        self.moved(measure, near)
        self.assertIsNotNone(near.row_id)
        self.assertEqual(near.row_id, measure.row_id)
        self.assertEqual(near.row.kind, "point")

    def test_an_image_named_after_no_measurement_is_an_analysis_of_its_own(self):
        run, measure, near, far = self.build()
        self.moved(measure, far)
        self.assertNotIn(far.row_id, (None, measure.row_id))
        self.assertEqual(far.row.kind, "imaging")
        self.assertEqual(far.row.cells["technique"]["value"], decisions.MACRO_MICRO)
        self.assertEqual(far.row.cells["technique"]["degree"], "deduced")
        self.assertEqual(far.row.cells["folio"]["value"], "12v")

    def test_the_run_lists_the_isolated_images_and_what_their_name_codes(self):
        run, _, near, far = self.build()
        run.refresh_from_db()
        self.assertEqual(
            sorted(run.options["ungrouped_images"]), sorted([str(near.id), str(far.id)])
        )
        self.assertEqual(
            run.options["image_targets"],
            {str(near.id): "X3", str(far.id): None},
        )

    def test_the_choice_own_is_kept_at_every_rebuild(self):
        run = self.make_run()
        measure = self.measure(run, "X3_f12v.mca")
        near = self.staged(run, "X3_f12v_loupe.jpg", b"jpg", "image")
        rows.set_options(run, image_choices={str(near.id): "own"})
        for _ in range(2):
            rows.build_rows(run)
            self.moved(measure, near)
            self.assertNotEqual(near.row_id, measure.row_id)
            self.assertEqual(near.row.kind, "imaging")

    def test_the_choice_attach_is_kept_at_every_rebuild(self):
        run = self.make_run()
        measure = self.measure(run, "X3_f12v.mca")
        near = self.staged(run, "X3_f12v_loupe.jpg", b"jpg", "image")
        rows.set_options(run, image_choices={str(near.id): "own"})
        rows.build_rows(run)
        rows.set_options(run, image_choices={str(near.id): "attach"})
        for _ in range(2):
            rows.build_rows(run)
            self.moved(measure, near)
            self.assertEqual(near.row_id, measure.row_id)

    def test_the_own_row_keeps_its_id_when_rebuilt(self):
        run, _, _, far = self.build()
        self.moved(far)
        first = far.row_id
        rows.build_rows(run)
        self.moved(far)
        self.assertEqual(far.row_id, first)

    def test_an_image_in_a_group_is_not_isolated(self):
        run = self.make_run()
        items = [
            self.staged(run, f"S1_f1v_map2-{e}.png", b"png", "image")
            for e in ("As", "Ca", "Cu")
        ]
        rows.build_rows(run)
        run.refresh_from_db()
        self.assertEqual(run.options["ungrouped_images"], [])
        for item in items:
            item.refresh_from_db()
        self.assertEqual(len({i.row_id for i in items}), 1)


class GroupingBuildTests(RowsCase):
    def photo(self, run, name, relative_dir=""):
        item = self.staged(run, name, b"jpg", "image")
        item.relative_dir = relative_dir
        item.save()
        return item

    def anchors_of(self, *rows_):
        return [a for r in rows_ for a in r.anchors]

    def join(self, run, *found):
        rows.set_options(run, groups=[{"anchors": self.anchors_of(*found)}])
        rows.build_rows(run)

    def test_spectra_rows_joined_are_one_row_holding_every_item(self):
        run = self.make_run(state="review")
        first = self.measure(run, "X3_f12v.mca")
        second = self.measure(run, "X4_f12v.mca")
        rows.build_rows(run)
        self.join(run, *self.rows_of(run))
        (row,) = self.rows_of(run)
        for item in (first, second):
            item.refresh_from_db()
            self.assertEqual(item.row_id, row.id)
        run.refresh_from_db()
        self.assertEqual(run.options["grouped"], {str(row.id): "hand"})

    def test_the_join_survives_a_rebuild_that_adds_a_file(self):
        run = self.make_run(state="review")
        first = self.measure(run, "X3_f12v.mca")
        self.measure(run, "X4_f12v.mca")
        rows.build_rows(run)
        self.join(run, *self.rows_of(run))
        (joined,) = self.rows_of(run)
        self.measure(run, "X5_f12v.mca")
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual(len(found), 2)
        first.refresh_from_db()
        self.assertEqual(first.row_id, joined.id)
        self.assertEqual(MeasurementItem.objects.filter(row=joined).count(), 2)

    def test_joined_imaging_rows_are_one_row(self):
        run = self.make_run(state="review")
        items = [self.photo(run, "alpha.jpg"), self.photo(run, "beta.jpg")]
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual({r.kind for r in found}, {"imaging"})
        self.join(run, *found)
        (row,) = self.rows_of(run)
        for item in items:
            item.refresh_from_db()
            self.assertEqual(item.row_id, row.id)

    def exported(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        self.measure(run, "X4_f13r.mca")
        self.export(
            run,
            [
                line(Name="X3", Identifier="12v", X="100.0"),
                line(Name="X4", Identifier="13r", X="200.0"),
            ],
        )
        rows.build_rows(run)
        return run

    def state_of(self, row):
        return placement.state_of(row.cells, row.analysis_id, frozenset())

    def test_joined_rows_of_different_folios_keep_their_typed_positions(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        self.measure(run, "X4_f13r.mca")
        rows.build_rows(run)
        head, other = self.rows_of(run)
        first, second = {**FRAME_A}, {**FRAME_A, "x": 50}
        with mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m", [CANVAS, CANVAS_B]),
        ):
            rows.place(run, [{"row": head.id, "position": first}])
            rows.place(run, [{"row": other.id, "position": second}])
        self.join(run, *self.rows_of(run))
        (row,) = self.rows_of(run)
        self.assertEqual(
            placement.frames_of(row.cells["position"]["value"]), [first, second]
        )

    def test_a_join_gathers_export_positions_and_leaves_them_to_check(self):
        run = self.exported()
        head, other = self.rows_of(run)
        self.join(run, head, other)
        (row,) = self.rows_of(run)
        self.assertEqual(len(placement.frames_of(row.cells["position"]["value"])), 2)
        self.assertEqual(self.state_of(row), "to_check")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(len(placement.frames_of(row.cells["position"]["value"])), 2)
        self.assertEqual(self.state_of(row), "to_check")

    def canvases(self):
        return mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m", [CANVAS, CANVAS_B]),
        )

    def test_a_changed_position_after_the_gathering_is_no_longer_to_check(self):
        run = self.exported()
        self.join(run, *self.rows_of(run))
        (row,) = self.rows_of(run)
        frames = placement.frames_of(row.cells["position"]["value"])
        moved = {"frames": [{**frames[0], "x": frames[0]["x"] + 1}, frames[1]]}
        with self.canvases():
            rows.place(run, [{"row": row.id, "position": moved}])
        (row,) = self.rows_of(run)
        self.assertEqual(self.state_of(row), "placed")

    def test_undo_of_a_confirm_on_a_gathered_row_gives_it_back_to_check(self):
        run = self.exported()
        self.join(run, *self.rows_of(run))
        (row,) = self.rows_of(run)
        held = row.cells["position"]["value"]
        with self.canvases():
            rows.place(run, [{"row": row.id, "confirm": True}])
            (row,) = self.rows_of(run)
            self.assertEqual(self.state_of(row), "placed")
            rows.place(run, [{"row": row.id, "position": held}])
        (row,) = self.rows_of(run)
        self.assertEqual(self.state_of(row), "to_check")

    def test_a_confirm_of_a_row_to_check_is_placed(self):
        run = self.exported()
        head, _ = self.rows_of(run)
        with self.canvases():
            rows.place(run, [{"row": head.id, "confirm": True}])
        head = [r for r in self.rows_of(run) if r.id == head.id][0]
        self.assertEqual(self.state_of(head), "placed")

    def test_a_hand_join_leaves_the_head_export_position_to_a_corrected_export(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        self.measure(run, "X4_f12v.mca")
        item = self.export(run, [line(Name="X3", Identifier="12v", X="100.0")])
        rows.build_rows(run)
        self.join(run, *self.rows_of(run))
        (row,) = self.rows_of(run)
        self.assertEqual(row.cells["position"]["value"]["x"], 100.0)
        item.delete()
        self.export(
            run, [line(Name="X3", Identifier="12v", X="300.0")], name="export2.csv"
        )
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.cells["position"]["value"]["x"], 300.0)
        self.assertEqual(self.state_of(row), "to_check")

    def test_separate_gives_an_export_position_back_to_its_part_to_check(self):
        run = self.exported()
        head, other = self.rows_of(run)
        first = placement.frames_of(head.cells["position"]["value"])
        second = placement.frames_of(other.cells["position"]["value"])
        part = rows.hand_part(other)
        rows.set_options(
            run,
            groups=[
                {
                    "anchors": self.anchors_of(head, other),
                    "head": list(head.anchors),
                    "parts": [part],
                }
            ],
        )
        rows.build_rows(run)
        (joined,) = self.rows_of(run)
        entry = run.options["groups"][0]
        rows.set_options(run, groups=[], unjoined=[entry])
        rows.build_rows(run)
        again = {r.key: r for r in self.rows_of(run)}
        self.assertEqual(len(again), 2)
        for row, wanted in zip(self.rows_of(run), (first, second)):
            self.assertEqual(
                placement.frames_of(row.cells["position"]["value"]), wanted
            )
            self.assertEqual(self.state_of(row), "to_check")
        self.assertEqual(joined.id, head.id)

    def test_the_head_keeps_its_typed_values(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        self.measure(run, "X4_f12v.mca")
        rows.build_rows(run)
        head, other = self.rows_of(run)
        rows.set_cell(head, "note", "head")
        rows.set_cell(other, "note", "other")
        self.join(run, head, other)
        (row,) = self.rows_of(run)
        self.assertEqual(row.id, head.id)
        self.assertEqual(row.cells["note"]["value"], "head")
        self.assertFalse(row.cells["note"]["conflict"])

    def test_the_images_of_a_subfolder_are_one_folder_group_until_separated(self):
        run = self.make_run(state="review")
        items = [
            self.photo(run, name, "MAXRF/f1") for name in ("Fe.png", "Cu.png", "Pb.png")
        ]
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.cells["code"]["value"], "f1")
        run.refresh_from_db()
        self.assertEqual(run.options["grouped"], {str(row.id): "folder"})
        rows.set_options(run, splits=[{"anchors": [f"item:{items[0].id}"]}])
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual(len(found), 3)
        run.refresh_from_db()
        self.assertEqual(run.options["grouped"], {})

    def test_a_typed_type_survives_a_rebuild_and_sets_the_kind(self):
        run = self.make_run(state="review")
        item = self.photo(run, "alpha.jpg")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.cells["technique"]["value"], decisions.MACRO_MICRO)
        rows.set_cell(row, "type", "chemical_imaging")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.kind, "imaging")
        self.assertNotIn("technique", row.cells)
        self.assertEqual(row.cells["type"]["degree"], "typed")
        rows.set_cell(row, "type", "point")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.kind, "point")
        item.refresh_from_db()
        self.assertEqual(item.row_id, row.id)

    def test_type_is_typed_only_and_checked(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        with self.assertRaises(ValueError) as caught:
            rows.set_cell(row, "type", "other")
        self.assertEqual(str(caught.exception), "bad_value")
        rows.set_cell(row, "type", "macro_micro")
        row.refresh_from_db()
        self.assertEqual(
            (row.kind, row.cells["type"]["value"]), ("imaging", "macro_micro")
        )


class TargetBuildTests(RowsCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)

    def typed(self, run, **cells):
        row = rows.add_row(run)
        for field, value in cells.items():
            rows.set_cell(row, field, value)
        return row

    def of_kind(self, run, kind):
        return [d for d in rows.to_decide(run) if d.kind == kind]

    def test_a_built_row_asks_its_technique_and_its_component(self):
        run = self.make_run(state="review")
        self.typed(run, code="X3", technique="xrf", folio="12v", word="Lettrine")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        (technique,) = self.of_kind(run, "technique")
        (component,) = self.of_kind(run, "component")
        self.assertEqual(technique.key, "xrf")
        self.assertEqual((component.key, component.rows), ("12v|lettrine", (row.key,)))

    def test_a_choice_of_the_options_is_not_asked_again(self):
        run = self.make_run(
            state="review",
            techniques={"xrf": XRF_ITEMS[0]},
            components={"12v|lettrine": {"action": "document"}},
        )
        self.typed(run, code="X3", technique="xrf", folio="12v", word="Lettrine")
        rows.build_rows(run)
        self.assertEqual(self.of_kind(run, "technique"), [])
        self.assertEqual(self.of_kind(run, "component"), [])

    def lab_table(self, run, *words):
        self.table(
            run,
            [f"X{n};12v;rouge;{word}" for n, word in enumerate(words, 3)],
            headers="Code;Folio;Zone;Technique",
        )

    def test_a_label_of_the_technique_list_is_read_as_that_item(self):
        run = self.make_run(state="review")
        self.lab_table(run, "Fluorescence X portable")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        cell = row.cells["technique"]
        self.assertEqual((cell["value"], cell["degree"]), (XRF_ITEMS[1], "read"))
        self.assertEqual(self.of_kind(run, "unknown_word"), [])
        self.assertEqual(self.of_kind(run, "technique"), [])
        run.refresh_from_db()
        self.assertNotIn("techniques", run.options)

    def test_a_label_of_an_item_without_a_preset_is_read_as_that_item(self):
        run = self.make_run(state="review")
        self.lab_table(run, "Other technique", "autre TECHNIQUE")
        rows.build_rows(run)
        self.assertEqual(self.of_kind(run, "unknown_word"), [])
        self.assertEqual(
            [r.cells["technique"]["value"] for r in self.rows_of(run)],
            [OTHER_ITEM, OTHER_ITEM],
        )

    def test_the_label_is_matched_whatever_the_case_accents_and_spaces(self):
        run = self.make_run(state="review")
        self.lab_table(run, "  PORTABLE   xrf ", "fluorescence x de POCHE")
        rows.build_rows(run)
        self.assertEqual(self.of_kind(run, "unknown_word"), [])
        self.assertEqual(
            sorted(r.cells["technique"]["value"] for r in self.rows_of(run)),
            sorted(XRF_ITEMS[:2]),
        )

    def test_two_items_of_one_family_stay_two_items(self):
        run = self.make_run(state="review")
        self.lab_table(run, "Portable XRF", "Handheld XRF")
        rows.build_rows(run)
        self.assertEqual(self.of_kind(run, "unknown_word"), [])
        self.assertEqual(self.of_kind(run, "technique"), [])
        self.assertEqual(
            [r.cells["technique"]["value"] for r in self.rows_of(run)],
            [XRF_ITEMS[1], XRF_ITEMS[0]],
        )
        run.refresh_from_db()
        self.assertNotIn("techniques", run.options)

    def test_a_choice_of_the_person_wins_over_the_label(self):
        run = self.make_run(state="review", techniques={"xrf": XRF_ITEMS[0]})
        self.lab_table(run, "Portable XRF")
        rows.build_rows(run)
        run.refresh_from_db()
        self.assertEqual(run.options["techniques"], {"xrf": XRF_ITEMS[0]})

    def test_a_word_that_is_no_label_is_still_asked(self):
        run = self.make_run(state="review")
        self.lab_table(run, "Zorglub")
        rows.build_rows(run)
        (word,) = self.of_kind(run, "unknown_word")
        self.assertEqual(word.key, "Zorglub")

    def test_a_family_word_keeps_its_behaviour(self):
        run = self.make_run(state="review")
        self.lab_table(run, "xrf")
        rows.build_rows(run)
        self.assertEqual(self.of_kind(run, "unknown_word"), [])
        (technique,) = self.of_kind(run, "technique")
        self.assertEqual(technique.key, "xrf")

    def test_a_setting_alone_never_answers(self):
        settings_store.remember(self.editor, "technique", "xrf", XRF_ITEMS[0])
        run = self.make_run(state="review")
        self.typed(run, code="X3", technique="xrf")
        rows.build_rows(run)
        (technique,) = self.of_kind(run, "technique")
        self.assertEqual(technique.detail["remembered"], XRF_ITEMS[0])
        run.refresh_from_db()
        self.assertNotIn("techniques", run.options)

    def test_a_build_drops_the_options_that_name_nothing_usable(self):
        gone = str(uuid.uuid4())
        offer(self, ("analysis", "performed_by_actor"), "person", "group")
        offer(self, ("analysis", "analysis_took_place_at_place"), "place")
        offer(self, ("analysis", "instrument"), "instrument")
        run = self.make_run(
            state="review",
            operators=[str(self.operator.pk), gone],
            place=gone,
            instruments={"xrf": gone},
            techniques={"xrf": gone},
            components={"k": {"action": "existing", "component": gone}},
            pairs={"nothing": {"action": "join", "value": None}},
        )
        rows.build_rows(run)
        run.refresh_from_db()
        self.assertEqual(run.options["operators"], [str(self.operator.pk)])
        self.assertIsNone(run.options["place"])
        for key in ("instruments", "techniques", "components", "pairs"):
            self.assertEqual(run.options[key], {}, key)


class FieldTrialTests(RowsCase):
    def make_run(self, **kw):
        return super().make_run(**{"state": "review", **kw})

    def shelfmark(self, value):
        return mock.patch.object(
            rows.prepare, "load_snapshot", return_value=([], value)
        )

    def decide_of(self, run, kind):
        return [d for d in rows.to_decide(run) if d.kind == kind]

    def test_a_table_naming_its_files_joins_each_exactly(self):
        run = self.make_run()
        blue = self.measure(run, "blue_1_spectrum.spx")
        green = self.measure(run, "green_1_spectrum.spx")
        self.table(
            run,
            ["B;blue_1.txt;rouge", "G;green_1.txt;bleu"],
            headers="Code;File;Zone",
        )
        rows.build_rows(run)
        found = self.by_key(run)
        self.assertEqual(sorted(found), ["file:blue_1", "file:green_1"])
        self.assertEqual(found["file:blue_1"].cells["word"]["value"], ["rouge"])
        self.assertEqual(found["file:green_1"].cells["word"]["value"], ["bleu"])
        blue.refresh_from_db()
        green.refresh_from_db()
        self.assertEqual(blue.row_id, found["file:blue_1"].id)
        self.assertEqual(green.row_id, found["file:green_1"].id)

    def test_a_line_waits_for_its_file_and_keeps_its_row_when_it_comes(self):
        run = self.make_run()
        self.table(run, ["B;blue_1.txt;rouge"], headers="Code;File;Zone")
        rows.build_rows(run)
        (before,) = self.rows_of(run)
        self.assertEqual(before.key, "file:blue_1")
        rows.set_cell(before, "note", "by hand")
        item = self.measure(run, "blue_1_spectrum.spx")
        rows.build_rows(run)
        (after,) = self.rows_of(run)
        self.assertEqual((after.id, after.key), (before.id, "file:blue_1"))
        self.assertEqual(after.cells["note"]["value"], "by hand")
        item.refresh_from_db()
        self.assertEqual(item.row_id, after.id)

    def test_the_files_of_another_object_are_announced_and_not_read(self):
        run = self.make_run()
        self.measure(run, "AB12_f12v_X03.mca")
        others = [
            self.measure(run, name)
            for name in ("Shelf4417_f10r_X04.mca", "Shelf4417_f11r_X05.mca")
        ]
        with self.shelfmark("AB 12"):
            rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 1)
        (notice,) = self.decide_of(run, "other_object")
        self.assertEqual(
            (notice.key, notice.rows, notice.detail),
            (
                "files",
                (),
                {
                    "count": 2,
                    "examples": [
                        "Shelf4417_f10r_X04.mca",
                        "Shelf4417_f11r_X05.mca",
                    ],
                    "items": [str(i.id) for i in others],
                },
            ),
        )

    def test_the_names_of_another_object_are_fifty_at_most_and_every_item_is_listed(
        self,
    ):
        run = self.make_run()
        self.measure(run, "AB12_f12v_X03.mca")
        for n in range(60):
            self.measure(run, f"Shelf4417_f{n + 1}r_X{n:02d}.mca")
        with self.shelfmark("AB 12"):
            rows.build_rows(run)
        (notice,) = self.decide_of(run, "other_object")
        self.assertEqual(notice.detail["count"], 60)
        self.assertEqual(len(notice.detail["examples"]), 50)
        self.assertEqual(len(notice.detail["items"]), 60)

    def decided(self, run, **lists):
        rows.set_options(
            run,
            other_object={
                "keep": [str(i.id) for i in lists.get("keep", ())],
                "set_aside": [str(i.id) for i in lists.get("set_aside", ())],
            },
        )

    def test_keeping_the_files_of_another_object_reads_them_as_rows(self):
        run = self.make_run()
        self.measure(run, "AB12_f12v_X03.mca")
        other = self.measure(run, "Shelf4417_f10r_X04.mca")
        self.decided(run, keep=[other])
        with self.shelfmark("AB 12"):
            rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 2)
        self.assertEqual(self.decide_of(run, "other_object"), [])

    def test_setting_the_files_of_another_object_aside_keeps_them_out_quietly(self):
        run = self.make_run()
        self.measure(run, "AB12_f12v_X03.mca")
        other = self.measure(run, "Shelf4417_f10r_X04.mca")
        self.decided(run, set_aside=[other])
        with self.shelfmark("AB 12"):
            rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 1)
        self.assertEqual(self.decide_of(run, "other_object"), [])

    def test_a_later_deposit_of_another_object_is_announced_alone(self):
        run = self.make_run()
        self.measure(run, "AB12_f12v_X03.mca")
        first = self.measure(run, "Shelf4417_f10r_X04.mca")
        self.decided(run, set_aside=[first])
        later = self.measure(run, "Shelf4417_f11r_X05.mca")
        with self.shelfmark("AB 12"):
            rows.build_rows(run)
        (notice,) = self.decide_of(run, "other_object")
        self.assertEqual(notice.detail["items"], [str(later.id)])
        self.assertEqual(notice.detail["examples"], ["Shelf4417_f11r_X05.mca"])
        self.assertEqual(len(self.rows_of(run)), 1)

    def test_files_kept_earlier_stay_rows_when_later_ones_are_announced(self):
        run = self.make_run()
        self.measure(run, "AB12_f12v_X03.mca")
        first = self.measure(run, "Shelf4417_f10r_X04.mca")
        self.decided(run, keep=[first])
        self.measure(run, "Shelf4417_f11r_X05.mca")
        with self.shelfmark("AB 12"):
            rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 2)
        (notice,) = self.decide_of(run, "other_object")
        self.assertEqual(notice.detail["count"], 1)

    def test_files_named_by_a_short_group_are_rows_not_another_object(self):
        run = self.make_run()
        for name in ("AB12_f12v_X03.mca", "P1_f12v_X04.mca", "S1_f13r_X05.mca"):
            self.measure(run, name)
        with self.shelfmark("AB 12"):
            rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 3)
        self.assertEqual(self.decide_of(run, "other_object"), [])

    def test_a_batch_without_a_shelfmark_never_names_another_object(self):
        run = self.make_run()
        self.measure(run, "Shelf4417_f10r_X04.mca")
        with self.shelfmark(""):
            rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 1)
        self.assertEqual(self.decide_of(run, "other_object"), [])

    def test_the_naming_examples_are_read_measurements_of_distinct_shapes(self):
        run = self.make_run()
        readme = self.measure(run, "README notes.txt")
        MeasurementItem.objects.filter(pk=readme.pk).update(outcome="not_measure")
        for name in ("S_f1v_X1.mca", "T_f2v_X2.mca", "blue_1.spx", "U_f3v_X3.mca"):
            self.measure(run, name)
        rows.build_rows(run)
        (rule,) = self.decide_of(run, "naming_rule")
        self.assertEqual(
            [e["name"] for e in rule.detail["examples"]],
            ["S_f1v_X1.mca", "T_f2v_X2.mca", "blue_1.spx"],
        )

    def test_no_example_is_given_when_no_file_was_read_as_a_measurement(self):
        run = self.make_run()
        readme = self.measure(run, "README notes.txt")
        MeasurementItem.objects.filter(pk=readme.pk).update(outcome="not_measure")
        rows.build_rows(run)
        (rule,) = self.decide_of(run, "naming_rule")
        self.assertEqual(rule.detail["examples"], [])


class RowIdentityTests(RowsCase):
    def make_run(self, **kw):
        return super().make_run(**{"state": "review", **kw})

    def decide_of(self, run, kind):
        return [d for d in rows.to_decide(run) if d.kind == kind]

    def build(self, run):
        with mock.patch.object(rows.prepare, "load_snapshot", return_value=([], "")):
            rows.build_rows(run)

    def test_one_name_in_two_page_folders_is_two_rows_and_no_conflict(self):
        run = self.make_run()
        self.measure(run, "blue_1.spx", relative_dir="f12v")
        self.measure(run, "blue_1.spx", relative_dir="f13r")
        self.build(run)
        self.assertEqual(
            sorted(self.by_key(run)), ["file:blue_1|?@12v", "file:blue_1|?@13r"]
        )
        self.assertEqual(self.decide_of(run, "conflict"), [])

    def test_one_number_in_two_technique_folders_is_two_rows(self):
        run = self.make_run()
        self.measure(run, "1.spx", relative_dir="XRF")
        self.measure(run, "1.txt", relative_dir="FORS")
        self.build(run)
        self.assertEqual(len(self.rows_of(run)), 2)
        self.assertEqual(self.decide_of(run, "conflict"), [])

    def test_a_raw_file_and_its_export_are_one_row_and_no_notice(self):
        run = self.make_run()
        self.measure(run, "blue_1.asd", relative_dir="asd")
        self.measure(run, "blue_1.asd.txt", relative_dir="txt/R")
        self.build(run)
        self.assertEqual(sorted(self.by_key(run)), ["file:blue_1"])
        self.assertEqual(self.decide_of(run, "same_name"), [])

    def twins(self, **options):
        run = self.make_run(**options)
        for folder in ("sample_1", "sample_2"):
            self.measure(run, "x.spx", relative_dir=folder)
        return run

    def test_files_of_one_name_in_two_folders_are_one_row_and_announced_once(self):
        run = self.twins()
        self.build(run)
        self.assertEqual(sorted(self.by_key(run)), ["file:x"])
        (notice,) = self.decide_of(run, "same_name")
        self.assertEqual(
            (notice.key, notice.rows, notice.detail),
            (
                "files",
                (),
                {"count": 1, "examples": [["sample_1/x.spx", "sample_2/x.spx"]]},
            ),
        )

    def test_separating_the_same_name_gives_a_row_per_folder_and_no_notice(self):
        run = self.twins(same_name="separate")
        self.build(run)
        self.assertEqual(
            sorted(self.by_key(run)), ["file:sample_1/x", "file:sample_2/x"]
        )
        self.assertEqual(self.decide_of(run, "same_name"), [])

    def test_joining_the_same_name_gives_one_row_and_no_notice(self):
        run = self.twins(same_name="join")
        self.build(run)
        self.assertEqual(sorted(self.by_key(run)), ["file:x"])
        self.assertEqual(self.decide_of(run, "same_name"), [])

    def test_the_examples_of_the_same_name_are_three_at_most(self):
        run = self.make_run()
        for n in range(5):
            for folder in ("a", "b"):
                self.measure(run, f"x{n}.spx", relative_dir=folder)
        self.build(run)
        (notice,) = self.decide_of(run, "same_name")
        self.assertEqual(notice.detail["count"], 5)
        self.assertEqual(len(notice.detail["examples"]), 3)

    def test_a_row_keeps_its_id_when_its_stem_is_split_by_a_later_deposit(self):
        run = self.make_run()
        self.measure(run, "blue_1.spx", relative_dir="f12v")
        self.build(run)
        (before,) = self.rows_of(run)
        self.measure(run, "blue_1.spx", relative_dir="f13r")
        self.build(run)
        self.assertIn(before.id, {r.id for r in self.rows_of(run)})
        self.assertEqual(len(self.rows_of(run)), 2)

    def test_a_hand_row_typed_with_a_file_name_joins_that_file(self):
        run = self.make_run()
        added = rows.add_row(run)
        rows.set_cell(added, "file", "blue_1.spx")
        rows.set_cell(added, "note", "by hand")
        item = self.measure(run, "blue_1_spectrum.spx")
        self.build(run)
        (found,) = self.rows_of(run)
        self.assertEqual((found.id, found.key), (added.id, "file:blue_1"))
        self.assertEqual(found.cells["note"]["value"], "by hand")
        item.refresh_from_db()
        self.assertEqual(item.row_id, added.id)

    def test_a_repeat_whose_names_differ_only_by_folder_words_is_one_row(self):
        run = self.make_run()
        self.measure(run, "S1_f12v_X03.mca", relative_dir="asd")
        self.measure(run, "S1_f12v_X03b.mca", relative_dir="txt")
        self.build(run)
        self.assertEqual(len(self.rows_of(run)), 1)

    def test_a_spectrum_column_of_numbers_does_not_split_a_line_from_its_file(self):
        run = self.make_run()
        self.measure(run, "XRF3_f12v.spx")
        self.measure(run, "XRF4_f12v.spx")
        self.table(
            run,
            ["XRF3 f12v;1;2026-02-12", "XRF4 f12v;2;2026-02-12"],
            headers="Code;Spectrum;Date",
        )
        self.build(run)
        self.assertEqual(sorted(self.by_key(run)), ["file:xrf3_f12v", "file:xrf4_f12v"])

    def test_a_file_cell_that_matches_no_file_follows_the_code(self):
        run = self.make_run()
        self.measure(run, "XRF3_f12v.spx")
        self.table(run, ["XRF3 f12v;xrf3_f12v_bis"], headers="Code;File")
        self.build(run)
        self.assertEqual(sorted(self.by_key(run)), ["file:xrf3_f12v"])

    def test_a_table_without_an_identifying_column_is_to_decide(self):
        run = self.make_run()
        self.table(
            run, ["2026-02-12;x;1", "2026-02-13;y;2"], headers="Date;Instrument;Note"
        )
        self.build(run)
        (notice,) = self.decide_of(run, "table_unplaced")
        self.assertEqual(notice.key, "points.csv")
        self.assertEqual(
            notice.detail,
            {"table": "points.csv", "needs": ["code", "file", "folio", "point"]},
        )

    def test_a_table_with_no_data_line_is_not_announced_as_unplaced(self):
        run = self.make_run()
        self.table(run, [], headers="Date;Instrument;Note")
        self.build(run)
        self.assertEqual(self.decide_of(run, "table_unplaced"), [])

    def test_a_placed_table_is_not_announced_as_unplaced(self):
        run = self.make_run()
        self.table(run, ["X3;12v;rouge"])
        self.build(run)
        self.assertEqual(self.decide_of(run, "table_unplaced"), [])

    def test_the_naming_question_reads_at_most_the_scan_cap(self):
        run = self.make_run()
        for name in ("a_f1v_X1.mca", "b_f2v_X2.mca", "c_f3v_X3.mca"):
            self.measure(run, name)
        with mock.patch.object(rows, "NAMING_SCAN", 2):
            self.build(run)
        (rule,) = self.decide_of(run, "naming_rule")
        self.assertEqual(
            [e["name"] for e in rule.detail["examples"]],
            ["a_f1v_X1.mca", "b_f2v_X2.mca"],
        )


class AnchorTests(RowsCase):
    def make_run(self, **kw):
        return super().make_run(**{"state": "review", **kw})

    def test_a_row_keeps_its_id_across_a_rebuild(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        self.table(run, ["X3;12v;rouge"])
        rows.build_rows(run)
        before = {r.key: r.id for r in self.rows_of(run)}
        self.table(run, ["X3;12v;rouge", "X5;12v;bleu"], name="more.csv")
        rows.build_rows(run)
        after = {r.key: r.id for r in self.rows_of(run)}
        self.assertEqual(after["file:x3_f12v"], before["file:x3_f12v"])
        self.assertEqual(len(after), 2)

    def test_typed_cells_follow_a_table_line_that_gains_its_file(self):
        run = self.make_run()
        self.table(run, ["X03;;rouge"])
        rows.build_rows(run)
        row = self.by_key(run)["xrf:3@?"]
        rows.set_cell(row, "technique", "xrf")
        rows.set_cell(row, "date", "2026-02-11")
        self.measure(run, "S1_f12v_X03.mca")
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual([r.key for r in found], ["file:s1_f12v_x03"])
        self.assertEqual(found[0].id, row.id)
        self.assertEqual(found[0].cells["date"]["value"], "2026-02-11")
        self.assertEqual(found[0].cells["date"]["degree"], "typed")
        self.assertEqual(found[0].cells["technique"]["degree"], "typed")
        self.assertEqual(found[0].cells["word"]["value"], ["rouge"])

    def test_typed_cells_do_not_move_when_a_table_is_added(self):
        run = self.make_run()
        self.export(
            run,
            [
                line(Name="1", Identifier="1v", Character="Ponctuelle"),
                line(Name="2", Identifier="1v", Character="Ponctuelle"),
            ],
            name="b-export.csv",
        )
        rows.build_rows(run)
        self.assertTrue(
            all(r.key.startswith("?:item:") for r in self.rows_of(run)),
            "the export lines must be keyless for this test to mean anything",
        )
        for found in self.rows_of(run):
            rows.set_cell(found, "note", f"note of {found.cells['code']['value']}")
        self.table(run, ["9;1v;rouge"], name="a-table.csv")
        rows.build_rows(run)
        notes = {
            r.cells["code"]["value"]: r.cells["note"]["value"]
            for r in self.rows_of(run)
            if "note" in r.cells
        }
        self.assertEqual(notes, {"1": "note of 1", "2": "note of 2"})

    def test_a_typed_cell_survives_its_source_leaving(self):
        run = self.make_run()
        item = self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        row = self.by_key(run)["file:x3_f12v"]
        rows.set_cell(row, "note", "kept by hand")
        item.delete()
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].id, row.id)
        self.assertEqual(found[0].origin, "typed")
        self.assertEqual(found[0].key, f"typed:{row.id}")
        self.assertEqual(found[0].cells["note"]["value"], "kept by hand")

    def test_a_row_without_a_typed_cell_goes_with_its_source(self):
        run = self.make_run()
        item = self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        item.delete()
        rows.build_rows(run)
        self.assertEqual(self.rows_of(run), [])

    def test_a_typed_row_joins_the_file_that_arrives_later(self):
        run = self.make_run()
        added = rows.add_row(run)
        rows.set_cell(added, "code", "X03")
        rows.set_cell(added, "folio", "12v")
        rows.set_cell(added, "note", "by hand")
        item = self.measure(run, "S1_f12v_X03.mca")
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].key, "file:s1_f12v_x03")
        self.assertEqual(found[0].id, added.id)
        self.assertEqual(found[0].cells["note"]["value"], "by hand")
        item.refresh_from_db()
        self.assertEqual(item.row_id, added.id)

    def test_two_rows_merged_into_one_keep_the_first_id_and_both_claims(self):
        run = self.make_run()
        self.measure(run, "X3_f1v.mca")
        leaving = self.measure(run, "X3_f2r.mca")
        self.table(run, ["X3;;rouge"])
        rows.build_rows(run)
        found = self.by_key(run)
        self.assertEqual(len(found), 3)
        rows.set_cell(found["file:x3_f1v"], "note", "on the page")
        rows.set_cell(found["xrf:3@?"], "note", "on the line")
        rows.set_cell(found["xrf:3@?"], "point", "spot 4")
        leaving.delete()
        rows.build_rows(run)
        after = self.rows_of(run)
        self.assertEqual([r.key for r in after], ["file:x3_f1v"])
        self.assertEqual(after[0].id, found["file:x3_f1v"].id)
        note = after[0].cells["note"]
        self.assertEqual(note["value"], "on the page")
        self.assertTrue(note["conflict"])
        self.assertEqual(
            sorted(c["value"] for c in note["claims"] if c["source"] == "typed"),
            ["on the line", "on the page"],
        )
        self.assertEqual(after[0].cells["point"]["value"], "spot 4")

    def two_hand_rows(self, run):
        for code, folio, note, date in (
            ("X03", "12v", "first note", "2026-02-12"),
            ("X03", "12v", "second note", "2026-02-20"),
        ):
            added = rows.add_row(run)
            for field, value in (
                ("code", code),
                ("folio", folio),
                ("note", note),
                ("date", date),
            ):
                rows.set_cell(added, field, value)

    def test_two_hand_rows_with_the_same_code_and_page_keep_both_notes(self):
        run = self.make_run()
        self.two_hand_rows(run)
        rows.build_rows(run)
        (merged,) = self.rows_of(run)
        for field, values in (
            ("note", {"first note", "second note"}),
            ("date", {"2026-02-12", "2026-02-20"}),
        ):
            cell = merged.cells[field]
            self.assertTrue(cell["conflict"], field)
            self.assertEqual(
                {c["value"] for c in cell["claims"] if c["source"] == "typed"}, values
            )
        rows.build_rows(run)
        self.assertEqual([r.id for r in self.rows_of(run)], [merged.id])
        decided = {d.key: d.rows for d in rows.to_decide(run) if d.kind == "conflict"}
        self.assertEqual(decided, {"note": (merged.key,), "date": (merged.key,)})

    def test_typing_again_settles_a_typed_conflict(self):
        run = self.make_run()
        self.two_hand_rows(run)
        rows.build_rows(run)
        (merged,) = self.rows_of(run)
        rows.set_cell(merged, "note", "settled")
        rows.build_rows(run)
        cell = self.rows_of(run)[0].cells["note"]
        self.assertEqual(cell["value"], "settled")
        self.assertFalse(cell["conflict"])
        self.assertEqual(len(cell["claims"]), 1)

    def test_a_hand_row_with_a_code_and_no_page_joins_its_file(self):
        run = self.make_run()
        added = rows.add_row(run)
        rows.set_cell(added, "code", "X03")
        rows.set_cell(added, "note", "by hand")
        item = self.measure(run, "S1_f12v_X03.mca")
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual([r.key for r in found], ["file:s1_f12v_x03"])
        self.assertEqual(found[0].id, added.id)
        self.assertEqual(found[0].cells["note"]["value"], "by hand")
        item.refresh_from_db()
        self.assertEqual(item.row_id, added.id)

    def test_a_hand_row_with_a_code_and_no_page_meeting_two_pages_is_ambiguous(self):
        run = self.make_run()
        added = rows.add_row(run)
        rows.set_cell(added, "code", "X03")
        self.measure(run, "S1_f12v_X03.mca")
        self.measure(run, "S1_f13r_X03.mca")
        rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 3)
        self.assertEqual(
            [d.kind for d in rows.to_decide(run) if d.kind == "ambiguous_pair"],
            ["ambiguous_pair"],
        )

    def test_files_that_differ_by_a_colour_are_not_merged_on_a_number(self):
        run = self.make_run()
        for name in ("blue_1_spectrum.spx", "green_1_spectrum.spx"):
            self.measure(run, name)
        rows.build_rows(run)
        self.assertEqual(
            [r.key for r in self.rows_of(run)], ["file:blue_1", "file:green_1"]
        )
        self.assertEqual(
            [d for d in rows.to_decide(run) if d.kind == "ambiguous_pair"], []
        )

    def test_a_repeat_keeps_its_row_id_when_its_first_file_arrives_later(self):
        run = self.make_run()
        self.measure(run, "f12v_X3b.mca")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        rows.set_cell(row, "note", "by hand")
        self.measure(run, "f12v_X3.mca")
        rows.build_rows(run)
        (after,) = self.rows_of(run)
        self.assertEqual((after.id, after.key), (row.id, "file:f12v_x3"))
        self.assertEqual(after.cells["note"]["value"], "by hand")
        self.assertEqual(run.items.filter(row=after).count(), 2)

    def test_every_item_is_linked_with_one_statement(self):
        run = self.make_run()
        for n in range(1, 8):
            self.measure(run, f"X{n}_f12v.mca")
        with CaptureQueriesContext(connection) as captured:
            rows.build_rows(run)
        updates = [
            q["sql"]
            for q in captured.captured_queries
            if q["sql"].startswith('UPDATE "ms_measurement_item"')
        ]
        self.assertEqual(len(updates), 1)
        self.assertEqual(
            MeasurementItem.objects.filter(run=run, row__isnull=False).count(), 7
        )


class SuccessorTests(SimpleTestCase):
    def test_matching_ten_thousand_rows_stays_fast(self):
        count = 2000
        old = [SimpleNamespace(id=n) for n in range(count)]
        anchors = {n: {f"line:{n}", f"item:{n}"} for n in range(count)}
        groups = {
            f"key{n}": [Partial(None, None, None, None, anchors=(f"line:{n}",))]
            for n in reversed(range(count))
        }
        self.assertEqual(
            rows._successors(old, anchors, groups),
            {n: f"key{n}" for n in range(count)},
        )

    def test_a_tie_goes_to_the_group_read_first(self):
        groups = {
            "first": [Partial(None, None, None, None, anchors=("a",))],
            "second": [Partial(None, None, None, None, anchors=("b",))],
        }
        found = rows._successors([SimpleNamespace(id=1)], {1: {"a", "b"}}, groups)
        self.assertEqual(found, {1: "first"})


class CellTests(RowsCase):
    def make_run(self, **kw):
        return super().make_run(**{"state": "review", **kw})

    def test_a_typed_value_replaces_the_earlier_one_and_none_removes_it(self):
        run = self.make_run()
        row = rows.add_row(run)
        rows.set_cell(row, "note", "one")
        rows.set_cell(row, "note", "two")
        row.refresh_from_db()
        self.assertEqual(row.cells["note"]["value"], "two")
        self.assertEqual(len(row.cells["note"]["claims"]), 1)
        rows.set_cell(row, "note", None)
        row.refresh_from_db()
        self.assertNotIn("note", row.cells)

    def test_an_unknown_field_is_refused(self):
        row = rows.add_row(self.make_run())
        with self.assertRaisesMessage(ValueError, "unknown_field"):
            rows.set_cell(row, "colour", "red")

    def test_a_row_becomes_ready_when_its_required_cells_are_valued(self):
        row = rows.add_row(self.make_run())
        self.assertEqual((row.origin, row.state), ("typed", "draft"))
        self.assertEqual(list(row.cells), ["date"])
        self.assertTrue(row.key.startswith("typed:"))
        rows.set_cell(row, "code", "Z9")
        rows.set_cell(row, "technique", "xrf")
        row.refresh_from_db()
        self.assertEqual(row.state, "ready")
        self.assertEqual(row.cells["date"]["degree"], "assumed")

    def test_a_typed_date_replaces_the_campaign_one_without_conflict(self):
        row = rows.add_row(self.make_run())
        rows.set_cell(row, "date", "2026-03-01")
        row.refresh_from_db()
        self.assertEqual(row.cells["date"]["value"], "2026-03-01")
        self.assertFalse(row.cells["date"]["conflict"])

    def test_a_new_row_goes_after_the_last_one(self):
        run = self.make_run()
        first, second = rows.add_row(run), rows.add_row(run, kind="imaging")
        self.assertEqual((first.position, second.position), (0, 1))
        self.assertEqual(second.kind, "imaging")


class ValidationTests(RowsCase):
    REFUSED = {
        "folio": [12, "none", "", "x" * 201],
        "date": [
            "12/02/2026",
            "2026-02-30",
            5,
            {"start": "2026-02-02", "end": "2026-02-01"},
            {"start": "2026-02-01", "end": 5},
            {"start": "2026-02-01"},
        ],
        "sample": [
            "yes",
            1,
            {"resource": "not a uuid"},
            {"resource": 4},
            {"resource": str(uuid.uuid4()), "extra": 1},
            {},
        ],
        "technique": ["quantum", 3],
        "code": ["x" * 201, 5],
        "file": ["x" * 201, 5],
        "note": ["x" * 201, ["a"]],
        "point": ["x" * 201, {}],
        "word": [["w"] * 21, ["x" * 101], "x" * 101, 4, [1]],
        "instrument": [{"name": 1, "serial": None}, {"name": "a"}, "Elio"],
        "position": [
            {"x": 1},
            {"image": "i", "width": 1, "height": 1, "shape": "blob", "x": 1, "y": 1},
            {"image": "i", "width": 1, "height": 1, "shape": "point", "x": 1, "y": "2"},
            {
                "image": "i",
                "width": 1,
                "height": 1,
                "shape": "point",
                "x": float("inf"),
                "y": 1,
            },
            {"image": "i", "width": 1, "height": 1, "shape": "rect", "x": 1, "y": 1},
            "here",
        ],
    }

    def setUp(self):
        super().setUp()
        self.row = rows.add_row(self.make_run(state="review"))

    def test_a_value_the_field_does_not_take_is_refused(self):
        for field, values in self.REFUSED.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    with self.assertRaisesMessage(ValueError, "bad_value"):
                        rows.set_cell(self.row, field, value)
        self.row.refresh_from_db()
        self.assertEqual(list(self.row.cells), ["date"])

    def test_values_the_sources_write_are_accepted(self):
        position = {
            "image": "i",
            "width": 10,
            "height": 20,
            "shape": "rect",
            "x": 1,
            "y": 2.5,
            "w": 3,
            "h": 4,
        }
        good = {
            "folio": "F. 012 R",
            "date": {"start": "2026-02-01", "end": "2026-02-28"},
            "sample": True,
            "technique": "xrf",
            "code": "X3",
            "note": "n",
            "point": "p",
            "word": ["a", "b"],
            "instrument": {"name": "Elio", "serial": None},
            "position": position,
        }
        for field, value in good.items():
            rows.set_cell(self.row, field, value)
        self.row.refresh_from_db()
        self.assertEqual(self.row.cells["folio"]["value"], "12r")
        self.assertEqual(self.row.cells["position"]["value"], position)

    def test_a_sample_cell_may_name_a_stored_sample(self):
        sample = str(self.samples["s1"].pk).upper()
        rows.set_cell(self.row, "sample", {"resource": sample})
        self.row.refresh_from_db()
        self.assertEqual(
            self.row.cells["sample"]["value"], {"resource": sample.lower()}
        )

    def test_a_numeric_folio_in_stored_cells_does_not_break_a_rebuild(self):
        run = self.make_run(state="review")
        self.table(run, ["X03;;rouge"])
        rows.build_rows(run)
        stored = self.rows_of(run)[0]

        def typed(value):
            claim = {
                "value": value,
                "raw": str(value),
                "source": "typed",
                "locator": "typed",
                "rule": "",
            }
            return {
                "value": value,
                "degree": "typed",
                "source": "typed",
                "conflict": False,
                "claims": [claim],
            }

        stored.cells["folio"] = typed(12)
        stored.cells["date"]["claims"].append(typed({"start": "2026-02-01", "end": 5}))
        stored.save()
        rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 1)


class BulkCellTests(RowsCase):
    def make_run(self, **kw):
        return super().make_run(**{"state": "review", **kw})

    def typed_rows(self, run, count):
        return [rows.add_row(run) for _ in range(count)]

    def ids(self, found):
        return [str(r.pk) for r in found]

    def test_one_value_is_typed_into_every_row_of_the_request(self):
        run = self.make_run()
        found = self.typed_rows(run, 3)
        done = rows.set_cells(run, self.ids(found), "technique", "xrf")
        self.assertEqual({r.pk for r in done}, {r.pk for r in found})
        for row in self.rows_of(run):
            self.assertEqual(row.cells["technique"]["value"], "xrf")
            self.assertEqual(row.cells["technique"]["degree"], "typed")

    def test_none_removes_the_typed_value_of_every_row(self):
        run = self.make_run()
        found = self.typed_rows(run, 2)
        rows.set_cells(run, self.ids(found), "note", "x")
        rows.set_cells(run, self.ids(found), "note", None)
        for row in self.rows_of(run):
            self.assertNotIn("note", row.cells)

    def test_a_row_becomes_ready_as_set_cell_makes_it(self):
        run = self.make_run()
        (row,) = self.typed_rows(run, 1)
        rows.set_cells(run, [str(row.pk)], "code", "Z9")
        rows.set_cells(run, [str(row.pk)], "technique", "xrf")
        row.refresh_from_db()
        self.assertEqual(row.state, "ready")

    def test_a_fixed_row_refuses_the_whole_request(self):
        run = self.make_run()
        found = self.typed_rows(run, 3)
        AnalysisRow.objects.filter(pk=found[2].pk).update(state="written")
        with self.assertRaisesMessage(ValueError, "busy"):
            rows.set_cells(run, self.ids(found), "note", "x")
        for row in self.rows_of(run):
            self.assertNotIn("note", row.cells)

    def test_a_row_of_another_run_or_gone_refuses_the_whole_request(self):
        run = self.make_run()
        found = self.typed_rows(run, 2)
        other = self.typed_rows(self.make_run(), 1)
        for stray in (other[0].pk, uuid.uuid4()):
            with self.assertRaises(AnalysisRow.DoesNotExist):
                rows.set_cells(run, [*self.ids(found), str(stray)], "note", "x")
        for row in self.rows_of(run):
            self.assertNotIn("note", row.cells)

    def test_a_run_that_is_not_editable_is_busy(self):
        run = self.make_run()
        found = self.typed_rows(run, 1)
        MeasurementRun.objects.filter(pk=run.pk).update(state="preparing")
        with self.assertRaisesMessage(ValueError, "busy"):
            rows.set_cells(run, self.ids(found), "note", "x")

    def test_the_value_is_checked_once_as_set_cell_checks_it(self):
        run = self.make_run()
        found = self.typed_rows(run, 2)
        with self.assertRaisesMessage(ValueError, "unknown_field"):
            rows.set_cells(run, self.ids(found), "colour", "red")
        with self.assertRaisesMessage(ValueError, "bad_value"):
            rows.set_cells(run, self.ids(found), "technique", "not-a-family")

    def test_the_ids_are_bounded_and_deduplicated(self):
        run = self.make_run()
        found = self.typed_rows(run, 1)
        row_id = str(found[0].pk)
        for bad in ([], "x", [row_id, 5], [row_id, "not-a-uuid"]):
            with self.assertRaisesMessage(ValueError, "bad_request"):
                rows.set_cells(run, bad, "note", "x")
        with self.assertRaisesMessage(ValueError, "bad_request"):
            rows.set_cells(run, [str(uuid.uuid4()) for _ in range(501)], "note", "x")
        done = rows.set_cells(run, [row_id, row_id.upper()], "note", "x")
        self.assertEqual(len(done), 1)

    def test_the_queries_do_not_grow_with_the_rows(self):
        counts = {}
        for size in (5, 50):
            run = self.make_run()
            found = self.typed_rows(run, size)
            with CaptureQueriesContext(connection) as captured:
                rows.set_cells(run, self.ids(found), "note", "x")
            counts[size] = len(captured)
        self.assertEqual(counts[5], counts[50])

    def test_set_cell_is_the_one_row_case(self):
        run = self.make_run()
        (row,) = self.typed_rows(run, 1)
        rows.set_cell(row, "note", "one")
        row.refresh_from_db()
        self.assertEqual(row.cells["note"]["value"], "one")


class LockTests(RowsCase):
    def test_a_write_while_the_run_is_not_editable_is_busy(self):
        run = self.make_run(state="review")
        row = rows.add_row(run)
        MeasurementRun.objects.filter(pk=run.pk).update(state="preparing")
        for call in (
            lambda: rows.set_cell(row, "note", "x"),
            lambda: rows.add_row(run),
            lambda: rows.delete_row(row),
        ):
            with self.assertRaisesMessage(ValueError, "busy"):
                call()

    def test_a_row_that_is_gone_raises_does_not_exist(self):
        run = self.make_run(state="review")
        row = rows.add_row(run)
        AnalysisRow.objects.filter(pk=row.pk).delete()
        with self.assertRaises(AnalysisRow.DoesNotExist):
            rows.set_cell(row, "note", "x")
        with self.assertRaises(AnalysisRow.DoesNotExist):
            rows.delete_row(row)

    def test_only_a_typed_row_is_deleted(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        with self.assertRaisesMessage(ValueError, "not_typed"):
            rows.delete_row(self.rows_of(run)[0])
        typed = rows.add_row(run)
        rows.delete_row(typed)
        self.assertFalse(AnalysisRow.objects.filter(pk=typed.pk).exists())

    def journalled(self, run, state="written", **extra):
        row = rows.add_row(run)
        AnalysisRow.objects.filter(pk=row.pk).update(
            state=state,
            written={"action": "create", "analysis": str(uuid.uuid4())},
            **extra,
        )
        return AnalysisRow.objects.get(pk=row.pk)

    def test_a_row_that_holds_a_journal_is_neither_edited_nor_deleted(self):
        run = self.make_run(state="review")
        for state in ("written", "kept", "undone"):
            row = self.journalled(run, state)
            for call in (
                lambda: rows.set_cell(row, "note", "x"),
                lambda: rows.delete_row(row),
            ):
                with self.assertRaisesMessage(ValueError, "busy"):
                    call()
            self.assertEqual(AnalysisRow.objects.get(pk=row.pk).state, state)

    def test_a_rebuild_leaves_a_journalled_row_and_gives_its_key_to_no_other(self):
        run = self.make_run(state="review")
        first = self.journalled(run, key="file:x3_f12v", position=0)
        other = rows.add_row(run)
        before = AnalysisRow.objects.filter(pk=first.pk).values().get()
        draft = RowDraft(
            key="file:x3_f12v",
            kind="point",
            origin="sources",
            analysis_id=None,
            cells={"note": {"value": "new", "claims": []}},
            item_ids=(),
            anchors=(f"typed:{other.id}",),
        )
        with transaction.atomic():
            ids = rows._write_rows(
                run,
                [draft],
                list(AnalysisRow.objects.filter(run=run).order_by("position")),
                {other.id: "file:x3_f12v"},
            )
        self.assertEqual(ids, {"file:x3_f12v": first.id})
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)
        after = AnalysisRow.objects.filter(pk=first.pk).values().get()
        self.assertEqual(after, before)

    def test_a_journalled_row_is_never_doomed_by_a_rebuild_that_forgets_it(self):
        run = self.make_run(state="review")
        first = self.journalled(run, key="file:x3_f12v", position=0)
        before = AnalysisRow.objects.filter(pk=first.pk).values().get()
        with transaction.atomic():
            ids = rows._write_rows(run, [], [first], {})
        self.assertEqual(ids, {})
        self.assertTrue(AnalysisRow.objects.filter(pk=first.pk).exists())
        self.assertEqual(AnalysisRow.objects.filter(pk=first.pk).values().get(), before)

    def test_typing_refreshes_the_batch_date(self):
        run = self.make_run(state="review")
        old = timezone.now() - timedelta(days=40)
        for call in (
            lambda r: rows.add_row(run),
            lambda r: rows.set_cell(r, "note", "x"),
            lambda r: rows.set_options(run, place=None),
            lambda r: rows.set_options(run, lambda o: {"place": "p"}),
            lambda r: rows.delete_row(r),
        ):
            row = AnalysisRow.objects.filter(run=run).first() or rows.add_row(run)
            MeasurementRun.objects.filter(pk=run.pk).update(updated_at=old)
            call(row)
            run.refresh_from_db()
            self.assertGreater(run.updated_at, old + timedelta(days=39))

    def test_set_options_takes_a_callable_of_the_locked_options(self):
        run = self.make_run(state="review", pairs={"a": 1})
        rows.set_options(run, lambda o: {"pairs": {**o["pairs"], "b": 2}}, place="p")
        run.refresh_from_db()
        self.assertEqual(run.options["pairs"], {"a": 1, "b": 2})
        self.assertEqual(run.options["place"], "p")
        self.assertEqual(run.options["date_start"], "2026-02-10")


class FailureTests(RowsCase):
    def test_a_soft_time_limit_is_not_a_broken_table(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        item = self.table(run, ["X3;12v;rouge"])
        with mock.patch.object(
            rows.table, "read_table", side_effect=SoftTimeLimitExceeded
        ):
            with self.assertRaises(SoftTimeLimitExceeded):
                rows.build_rows(run)
        item.refresh_from_db()
        self.assertEqual(item.state, "prepared")

    def test_an_unreachable_staging_is_not_a_broken_table(self):
        run = self.make_run()
        item = self.table(run, ["X3;12v;rouge"])
        with mock.patch.object(rows.staging, "read", side_effect=OSError("gone")):
            with self.assertRaises(OSError):
                rows.build_rows(run)
        item.refresh_from_db()
        self.assertEqual(item.state, "prepared")

    def test_a_table_too_long_or_too_wide_has_its_own_reason(self):
        for reason in ("table_too_long", "table_too_wide"):
            with self.subTest(reason=reason):
                run = self.make_run()
                item = self.table(run, ["X3;12v;rouge"])
                with mock.patch.object(
                    rows.table, "read_table", side_effect=ValueError(reason)
                ):
                    rows.build_rows(run)
                item.refresh_from_db()
                self.assertEqual((item.state, item.error), ("failed", reason))

    def reviewed_run_with_a_new_file(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        before = [(r.id, r.key, r.cells) for r in self.rows_of(run)]
        intake.transition(run.pk, "review", "preparing")
        self.measure(run, "X4_f12v.mca")
        return run, before

    def test_a_build_that_raises_leaves_the_run_in_review_with_its_old_rows(self):
        run, before = self.reviewed_run_with_a_new_file()
        with mock.patch.object(
            rows, "_link_items", side_effect=DatabaseError("boom")
        ) as linking:
            with self.assertLogs(prepare.logger, "ERROR") as logged:
                prepare.finish_run(run, cards=[])
        linking.assert_called_once()
        self.assertIn("rows not built", logged.output[0])
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(run.options["build_failed"], "unexpected")
        self.assertEqual([(r.id, r.key, r.cells) for r in self.rows_of(run)], before)
        intake.transition(run.pk, "review", "preparing")
        prepare.finish_run(run, cards=[])
        run.refresh_from_db()
        self.assertEqual(run.options["build_failed"], "")
        self.assertEqual(len(self.rows_of(run)), 2)

    def test_a_build_past_the_time_limit_leaves_the_run_in_review(self):
        run, before = self.reviewed_run_with_a_new_file()
        with mock.patch.object(
            rows, "_read_sources", side_effect=SoftTimeLimitExceeded
        ):
            with self.assertLogs(prepare.logger, "ERROR"):
                prepare.finish_run(run, cards=[])
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(run.options["build_failed"], "time_limit")
        self.assertEqual([(r.id, r.key, r.cells) for r in self.rows_of(run)], before)

    def test_a_soft_time_limit_in_a_read_ends_the_preparation_and_fails_no_item(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        item = self.table(run, ["X3;12v;rouge"])
        with mock.patch.object(
            rows.table, "read_table", side_effect=SoftTimeLimitExceeded
        ):
            with self.assertLogs(prepare.logger, "ERROR"):
                prepare.finish_run(run, cards=[])
        run.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(run.options["build_failed"], "time_limit")
        self.assertEqual(item.state, "prepared")

    def test_a_staged_file_that_is_gone_fails_alone(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        gone = self.table(run, ["X3;12v;rouge"])
        with mock.patch.object(
            rows.staging, "read", side_effect=FileNotFoundError("gone")
        ):
            rows.build_rows(run)
        gone.refresh_from_db()
        self.assertEqual((gone.state, gone.error), ("failed", "staged_missing"))
        self.assertEqual([r.key for r in self.rows_of(run)], ["file:x3_f12v"])

    def test_a_key_longer_than_the_column_is_replaced_by_a_digest(self):
        run = self.make_run()
        self.table(run, [f"X{'7' * 120};12v;rouge"])
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertTrue(row.key.startswith("long:"))
        self.assertLessEqual(len(row.key), 96)
        rows.build_rows(run)
        self.assertEqual(self.rows_of(run)[0].id, row.id)


class HookTests(RowsCase):
    def test_finishing_an_analyses_run_builds_its_rows(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        prepare.finish_run(run, cards=[])
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)

    def test_a_run_of_kind_files_builds_no_row(self):
        run = self.make_run(kind="files")
        self.measure(run, "X3_f12v.mca")
        with mock.patch.object(rows, "build_rows") as build:
            prepare.finish_run(run, cards=[])
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        build.assert_not_called()
        self.assertEqual(AnalysisRow.objects.count(), 0)

    def test_an_analyses_run_in_review_is_prepared_again(self):
        run = self.make_run(state="review")
        with mock.patch.object(intake, "current_app"):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(intake.start_preparation(run), "started")
        run.refresh_from_db()
        self.assertEqual(run.state, "preparing")

    def test_a_run_of_kind_files_in_review_is_not_prepared_again(self):
        run = self.make_run(kind="files", state="review")
        self.assertEqual(intake.start_preparation(run), "refused")
        run.refresh_from_db()
        self.assertEqual(run.state, "review")

    def test_an_analyses_run_reaches_review_again_with_nothing_queued(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        intake.transition(run.pk, "review", "preparing")
        self.assertFalse(prepare.prepare_run(run))
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)


class SnapshotTests(ExplorerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.document = cls.new_resource("document", "Snapshot manuscript")
        cls.project_a = cls.new_resource("project", "Project A")
        cls.project_b = cls.new_resource("project", "Project B")
        for name, project in (
            ("X3 a", cls.project_a),
            ("X3 b", cls.project_b),
            ("X3 none", None),
        ):
            analysis = cls.new_resource("analysis", name)
            cls.tile(analysis, "component_observed", cls.refs(cls.document))
            if project is not None:
                cls.tile(analysis, "analysis_by_project", cls.refs(project))

    def snapshot_names(self, kind):
        run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.document.pk,
            project_id=self.project_a.pk,
            language="en",
            kind=kind,
        )
        cards, _ = prepare.load_snapshot(run)
        return sorted(c.name for c in cards)

    def test_an_analyses_run_matches_files_against_its_candidates(self):
        self.assertEqual(self.snapshot_names("analyses"), ["X3 a", "X3 none"])

    def test_a_files_run_keeps_the_catalogue_of_the_document(self):
        self.assertEqual(self.snapshot_names("files"), ["X3 a"])


class CandidateQueryTests(ExplorerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.documents = {}
        for count in (5, 20):
            document = cls.new_resource("document", f"Manuscript of {count}")
            for n in range(count):
                analysis = cls.new_resource("analysis", f"X{n + 1} a")
                cls.tile(analysis, "component_observed", cls.refs(document))
            cls.documents[count] = document

    def guardian_queries(self, count):
        run = MeasurementRun(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.documents[count].pk,
            language="en",
            kind="analyses",
        )
        with CaptureQueriesContext(connection) as captured:
            found = existing.candidates(run, self.editor)
        self.assertEqual(len(found), count)
        return len([q for q in captured.captured_queries if "guardian_" in q["sql"]])

    def test_the_guardian_queries_do_not_grow_with_the_analyses(self):
        self.guardian_queries(5)
        few, many = self.guardian_queries(5), self.guardian_queries(20)
        self.assertEqual(few, many)
        self.assertLessEqual(many, 4)


class ExistingAnalysesTests(prepared.PrepareCase):
    """The document of ``PrepareCase`` holds nine analyses on ``f. 1r``."""

    def setUp(self):
        super().setUp()
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.document.pk,
            language="en",
            kind="analyses",
            state="review",
            options=dict(CAMPAIGN),
        )
        MeasurementItem.objects.create(
            run=self.run,
            origin="upload",
            source_name="X7_f1r.mca",
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="measure",
            state="prepared",
            outcome="csv",
            decision="ready",
            touched_at=timezone.now(),
        )

    def keys(self):
        return {r.key: r for r in AnalysisRow.objects.filter(run=self.run)}

    def set_options(self, **values):
        self.run.options = {**self.run.options, **values}
        self.run.save()

    def test_an_analysis_nothing_refers_to_is_not_a_row(self):
        rows.build_rows(self.run)
        found = list(self.keys().values())
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].origin, "existing")
        self.assertEqual(str(found[0].analysis_id), self.target("xrf7"))

    def test_a_file_matched_to_a_stored_analysis_gives_a_ready_row(self):
        self.tile(
            self.targets["xrf7"],
            "value_of_identifier",
            self.string_value("X07"),
            slug="analysis",
        )
        rows.build_rows(self.run)
        (row,) = self.keys().values()
        self.assertIs(row.cells["code"]["conflict"], False)
        self.assertEqual(row.state, "ready")

    def test_include_existing_brings_every_candidate(self):
        self.set_options(include_existing=True)
        rows.build_rows(self.run)
        found = self.keys()
        self.assertEqual(len(found), len(self.targets) + 0)
        self.assertEqual({r.origin for r in found.values()}, {"existing"})

    def test_a_written_row_of_a_recognised_analysis_survives_include_existing_off(self):
        self.set_options(include_existing=True)
        rows.build_rows(self.run)
        row = next(
            r for r in self.keys().values() if str(r.analysis_id) == self.target("xrf8")
        )
        AnalysisRow.objects.filter(pk=row.pk).update(
            state="written",
            written={"action": "complete", "analysis": str(row.analysis_id)},
        )
        before = AnalysisRow.objects.filter(pk=row.pk).values().get()
        self.set_options(include_existing=False)
        rows.build_rows(self.run)
        self.assertTrue(AnalysisRow.objects.filter(pk=row.pk).exists())
        self.assertEqual(AnalysisRow.objects.filter(pk=row.pk).values().get(), before)

    def test_a_typed_cell_keeps_an_existing_row_after_a_rebuild(self):
        self.set_options(include_existing=True)
        rows.build_rows(self.run)
        other = next(
            r for r in self.keys().values() if str(r.analysis_id) == self.target("xrf8")
        )
        rows.set_cell(other, "note", "kept")
        self.set_options(include_existing=False)
        rows.build_rows(self.run)
        found = self.keys()
        self.assertEqual(len(found), 2)
        self.assertEqual(found[other.key].cells["note"]["value"], "kept")


CANVAS = {
    "id": "https://h/canvas/31v",
    "label": "f31v",
    "image": {"service": IMAGE, "url": None, "width": 4429, "height": 6074},
}
CANVAS_B = {
    "id": "https://h/canvas/32r",
    "label": "f32r",
    "image": {"service": IMAGE + "-b", "url": None, "width": 3000, "height": 4000},
}
BARE = {
    "id": "https://h/canvas/bare",
    "label": "f9r",
    "image": {"service": None, "url": None, "width": 100, "height": 100},
}
FRAME_A = {
    "image": IMAGE,
    "width": 729,
    "height": 1000,
    "shape": "rect",
    "x": 10,
    "y": 20,
    "w": 30,
    "h": 40,
}
FRAME_B = {**FRAME_A, "image": IMAGE + "-b", "x": 1}
POINT = {
    "image": IMAGE,
    "width": 729,
    "height": 1000,
    "shape": "point",
    "x": 10,
    "y": 20,
}


class PlaceTests(RowsCase):
    def setUp(self):
        super().setUp()
        canvases = mock.patch.object(
            geometry,
            "document_canvases",
            return_value=("https://h/m", [CANVAS, CANVAS_B, BARE]),
        )
        canvases.start()
        self.addCleanup(canvases.stop)
        self.run = self.make_run()
        self.measure(self.run, "X3_f12v.mca")
        self.measure(self.run, "X4_f12v.mca")
        self.export(self.run, [line(Name="X3", Identifier="12v")])
        rows.build_rows(self.run)
        self.run.state = "review"
        self.run.save()
        self.first, self.second = self.rows_of(self.run)

    def cell(self, row, field="position"):
        return AnalysisRow.objects.get(pk=row.pk).cells.get(field)

    def state(self, row):
        row = AnalysisRow.objects.get(pk=row.pk)
        return placement.state_of(row.cells, row.analysis_id, frozenset())

    def test_a_row_that_got_its_position_from_the_export_is_to_check(self):
        self.assertEqual(self.cell(self.first)["source"], "annotations")
        self.assertEqual(self.state(self.first), "to_check")
        self.assertEqual(self.state(self.second), "to_place")

    def test_a_typed_point_is_placed_and_survives_a_rebuild(self):
        rows.place(self.run, [{"row": str(self.second.id), "position": POINT}])
        self.assertEqual(self.state(self.second), "placed")
        rows.build_rows(self.run)
        self.assertEqual(self.cell(self.second)["value"], POINT)
        self.assertEqual(self.cell(self.second)["source"], "typed")

    def test_a_new_folio_sends_a_placed_row_back_to_be_placed(self):
        rows.place(self.run, [{"row": str(self.second.id), "position": POINT}])
        rows.set_cell(self.second, "folio", "3r")
        self.assertEqual(self.cell(self.second, "folio")["value"], "3r")
        self.assertEqual(self.state(self.second), "to_place")
        rows.build_rows(self.run)
        self.assertEqual(self.state(self.second), "to_place")

    def test_the_same_folio_typed_again_keeps_the_position(self):
        rows.place(self.run, [{"row": str(self.second.id), "position": POINT}])
        rows.set_cell(self.second, "folio", "12v")
        self.assertEqual(self.state(self.second), "placed")

    def test_a_new_folio_keeps_an_export_position_to_check_and_the_decision_none(self):
        rows.set_cell(self.first, "folio", "3r")
        self.assertEqual(self.state(self.first), "to_check")
        rows.place(
            self.run, [{"row": str(self.second.id), "position": {"shape": "none"}}]
        )
        rows.set_cell(self.second, "folio", "3r")
        self.assertEqual(self.state(self.second), "none")

    def test_a_bulk_folio_change_sends_every_changed_row_back(self):
        rows.place(self.run, [{"row": str(self.second.id), "position": POINT}])
        rows.set_cells(self.run, [self.first.id, self.second.id], "folio", "3r")
        self.assertEqual(self.state(self.second), "to_place")
        self.assertEqual(self.state(self.first), "to_check")

    def test_confirming_copies_the_export_value_into_a_typed_claim(self):
        exported = self.cell(self.first)["value"]
        rows.place(self.run, [{"row": str(self.first.id), "confirm": True}])
        self.assertEqual(self.state(self.first), "placed")
        self.assertEqual(self.cell(self.first)["source"], "typed")
        self.assertEqual(self.cell(self.first)["value"], exported)
        rows.build_rows(self.run)
        self.assertEqual(self.cell(self.first)["source"], "typed")
        self.assertEqual(self.cell(self.first)["value"], exported)

    def test_no_position_is_a_decision_that_survives_a_rebuild(self):
        rows.place(
            self.run, [{"row": str(self.first.id), "position": {"shape": "none"}}]
        )
        self.assertEqual(self.state(self.first), "none")
        rows.build_rows(self.run)
        self.assertEqual(self.state(self.first), "none")
        self.assertEqual(self.cell(self.first)["value"], {"shape": "none"})

    def test_null_takes_the_typed_value_away_and_the_export_comes_back_to_check(self):
        rows.place(
            self.run, [{"row": str(self.first.id), "position": {"shape": "none"}}]
        )
        rows.place(self.run, [{"row": str(self.first.id), "position": None}])
        self.assertEqual(self.state(self.first), "to_check")
        rows.place(self.run, [{"row": str(self.second.id), "position": POINT}])
        rows.place(self.run, [{"row": str(self.second.id), "position": None}])
        self.assertEqual(self.state(self.second), "to_place")

    def test_an_image_that_is_not_in_the_document_is_refused_and_nothing_is_written(
        self,
    ):
        items = [
            {"row": str(self.second.id), "position": POINT},
            {
                "row": str(self.first.id),
                "position": {**POINT, "image": "https://h/iiif/3/other"},
            },
        ]
        with self.assertRaisesMessage(ValueError, "zone_not_in_document"):
            rows.place(self.run, items)
        self.assertEqual(self.state(self.second), "to_place")

    def test_a_canvas_without_image_service_is_refused(self):
        with self.assertRaisesMessage(ValueError, "zone_without_service"):
            rows.place(
                self.run,
                [
                    {
                        "row": str(self.second.id),
                        "position": {**POINT, "image": BARE["id"]},
                    }
                ],
            )

    def test_a_written_row_or_a_run_not_in_review_is_busy(self):
        AnalysisRow.objects.filter(pk=self.second.pk).update(state="written")
        with self.assertRaisesMessage(ValueError, "busy"):
            rows.place(self.run, [{"row": str(self.second.id), "position": POINT}])
        AnalysisRow.objects.filter(pk=self.second.pk).update(state="ready")
        self.run.state = "written"
        self.run.save()
        with self.assertRaisesMessage(ValueError, "busy"):
            rows.place(self.run, [{"row": str(self.second.id), "position": POINT}])

    def test_a_gone_row_is_not_found_and_nothing_is_written(self):
        items = [
            {"row": str(self.second.id), "position": POINT},
            {"row": str(uuid.uuid4()), "position": POINT},
        ]
        with self.assertRaises(AnalysisRow.DoesNotExist):
            rows.place(self.run, items)
        self.assertEqual(self.state(self.second), "to_place")

    def test_the_same_place_is_one_call_that_writes_the_point_on_both_rows(self):
        items = [
            {"row": str(r.id), "position": POINT, "point": "P1"}
            for r in (self.first, self.second)
        ]
        rows.place(self.run, items)
        for row in (self.first, self.second):
            self.assertEqual(self.cell(row, "point")["value"], "P1")
            self.assertEqual(self.cell(row)["value"], POINT)

    def test_a_folio_is_typed_with_the_placement(self):
        rows.place(
            self.run,
            [{"row": str(self.second.id), "position": POINT, "folio": "F. 031 V"}],
        )
        self.assertEqual(self.cell(self.second, "folio")["value"], "31v")

    def imaging(self):
        return rows.add_row(self.run, kind="imaging")

    def test_an_imaging_row_takes_one_frame_per_page(self):
        row = self.imaging()
        rows.place(
            self.run, [{"row": str(row.id), "position": {"frames": [FRAME_A, FRAME_B]}}]
        )
        self.assertEqual(self.state(row), "placed")
        self.assertEqual(self.cell(row)["value"], {"frames": [FRAME_A, FRAME_B]})

    def test_several_positions_on_one_page_are_kept_in_order(self):
        row = self.imaging()
        later = {**FRAME_A, "x": 99}
        rows.place(
            self.run,
            [{"row": str(row.id), "position": {"frames": [FRAME_A, FRAME_B, later]}}],
        )
        self.assertEqual(self.cell(row)["value"], {"frames": [FRAME_A, FRAME_B, later]})

    def test_a_point_row_takes_points_and_rectangles_mixed(self):
        value = {"frames": [POINT, FRAME_A, {**POINT, "x": 50}, FRAME_B]}
        rows.place(self.run, [{"row": str(self.second.id), "position": value}])
        self.assertEqual(self.state(self.second), "placed")
        self.assertEqual(self.cell(self.second)["value"], value)
        rows.set_cell(self.second, "position", value)

    def test_the_positions_survive_a_rebuild_and_a_type_change(self):
        value = {"frames": [POINT, FRAME_A]}
        rows.place(self.run, [{"row": str(self.second.id), "position": value}])
        rows.build_rows(self.run)
        self.assertEqual(self.cell(self.second)["value"], value)
        rows.set_cell(self.second, "type", "chemical_imaging")
        self.assertEqual(self.cell(self.second)["value"], value)
        rows.set_cell(self.second, "type", "point")
        rows.build_rows(self.run)
        self.assertEqual(self.cell(self.second)["value"], value)

    def test_an_exact_duplicate_is_dropped_and_one_left_stays_plain(self):
        rows.place(
            self.run,
            [
                {
                    "row": str(self.second.id),
                    "position": {"frames": [POINT, dict(POINT)]},
                }
            ],
        )
        self.assertEqual(self.cell(self.second)["value"], POINT)
        rows.place(
            self.run,
            [
                {
                    "row": str(self.second.id),
                    "position": {"frames": [POINT, FRAME_A, dict(POINT)]},
                }
            ],
        )
        self.assertEqual(self.cell(self.second)["value"], {"frames": [POINT, FRAME_A]})

    def test_a_list_holds_at_most_max_frames(self):
        many = [{**POINT, "x": n} for n in range(rows.MAX_FRAMES)]
        rows.set_cell(self.second, "position", {"frames": many})
        self.assertEqual(len(rows.frames_of(self.cell(self.second)["value"])), 500)
        with self.assertRaisesMessage(ValueError, "bad_value"):
            rows.set_cell(
                self.second, "position", {"frames": many + [{**POINT, "x": -1}]}
            )

    def test_the_gestures_are_full_values_add_remove_move_keep(self):
        row = str(self.second.id)
        third = {**POINT, "x": 77}
        added = {"frames": [POINT, FRAME_A, third]}
        rows.place(self.run, [{"row": row, "position": added}])
        removed = {"frames": [POINT, third]}
        rows.place(self.run, [{"row": row, "position": removed}])
        self.assertEqual(self.cell(self.second)["value"], removed)
        moved = {"frames": [POINT, {**third, "x": 5}]}
        rows.place(self.run, [{"row": row, "position": moved}])
        self.assertEqual(self.cell(self.second)["value"], moved)
        rows.place(self.run, [{"row": row, "position": POINT}])
        self.assertEqual(self.cell(self.second)["value"], POINT)
        rows.place(self.run, [{"row": row, "position": None}])
        self.assertEqual(self.state(self.second), "to_place")

    def test_every_frame_names_an_image_of_the_document(self):
        row = self.imaging()
        other = {**FRAME_B, "image": "https://h/iiif/3/other"}
        with self.assertRaisesMessage(ValueError, "zone_not_in_document"):
            rows.place(
                self.run,
                [{"row": str(row.id), "position": {"frames": [FRAME_A, other]}}],
            )
        with self.assertRaisesMessage(ValueError, "zone_not_in_document"):
            rows.place(
                self.run,
                [{"row": str(self.second.id), "position": {"frames": [POINT, other]}}],
            )

    def test_a_malformed_list_of_frames_is_refused(self):
        for frames in ([], "x", [{**FRAME_A, "z": 1}], [{"frames": [FRAME_A]}]):
            with self.subTest(frames=frames):
                with self.assertRaisesMessage(ValueError, "bad_value"):
                    rows.set_cell(self.imaging(), "position", {"frames": frames})
        with self.assertRaisesMessage(ValueError, "bad_value"):
            rows.set_cell(
                self.imaging(), "position", {"frames": [FRAME_A], "shape": "rect"}
            )

    def test_frames_of_gives_the_frames_of_either_shape(self):
        self.assertEqual(rows.frames_of(POINT), [POINT])
        self.assertEqual(
            rows.frames_of({"frames": [FRAME_A, FRAME_B]}), [FRAME_A, FRAME_B]
        )
        for none in (None, {"shape": "none"}, {"frames": []}, "here", []):
            self.assertEqual(rows.frames_of(none), [])

    def test_confirming_a_row_without_position_is_refused(self):
        with self.assertRaisesMessage(ValueError, "bad_value"):
            rows.place(self.run, [{"row": str(self.second.id), "confirm": True}])

    def test_a_malformed_call_is_refused(self):
        row = str(self.second.id)
        for items in (
            [],
            "x",
            [{"row": "nope", "position": POINT}],
            [{"row": row, "position": POINT, "other": 1}],
            [{"row": row, "position": POINT, "confirm": True}],
            [{"row": row, "confirm": 1}],
            [{"row": row, "position": POINT}, {"row": row, "position": POINT}],
            [{"row": row}],
        ):
            with self.subTest(items=items):
                with self.assertRaisesMessage(ValueError, "bad_request"):
                    rows.place(self.run, items)

    def test_a_position_the_field_does_not_take_is_refused(self):
        for value in ({"shape": "none", "x": 1}, {"shape": "circle"}, "none"):
            with self.subTest(value=value):
                with self.assertRaisesMessage(ValueError, "bad_value"):
                    rows.place(
                        self.run, [{"row": str(self.second.id), "position": value}]
                    )

    def test_the_sql_count_does_not_grow_with_the_items(self):
        base = self.first.position + 10
        made = [
            AnalysisRow.objects.create(
                run=self.run,
                position=base + n,
                key=f"extra-{n}",
                origin="sources",
                cells={},
                state="draft",
            )
            for n in range(50)
        ]
        counts = []
        for count in (5, 50):
            items = [{"row": str(r.id), "position": POINT} for r in made[:count]]
            with CaptureQueriesContext(connection) as queries:
                rows.place(self.run, items)
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])
