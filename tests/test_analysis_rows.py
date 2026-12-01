import uuid
from unittest import mock

from django.utils import timezone

from manuspectrum.analysis_batches import rows, settings_store
from manuspectrum.analysis_batches.merge import ToDecide
from manuspectrum.measurement_files import intake, prepare, staging
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from tests.explorer_fixtures import ExplorerCase
from tests import test_measurement_prepare as prepared
from tests.test_analysis_source_annotate_on import export_bytes, line

CAMPAIGN = {"date_start": "2026-02-10", "date_end": "2026-02-12"}


def table_bytes(lines, headers="Code;Folio;Zone"):
    return "\n".join([headers, *lines]).encode("utf-8")


class RowsCase(ExplorerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.document = cls.new_resource("document", "Rows manuscript")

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

    def measure(self, run, name):
        return MeasurementItem.objects.create(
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
    def full_batch(self):
        run = self.make_run()
        first = self.measure(run, "X3_f12v.mca")
        self.measure(run, "X4_f12v.mca")
        self.table(run, ["X3;12v;rouge", "X4;12v;bleu"])
        self.export(run, [line(Name="X3", Identifier="12v")])
        return run, first

    def test_a_batch_of_files_a_table_and_an_export_gives_its_rows(self):
        run, first = self.full_batch()
        rows.build_rows(run)
        found = self.rows_of(run)
        self.assertEqual([r.key for r in found], ["xrf:3@12v", "xrf:4@12v"])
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
        run, _ = self.full_batch()
        rows.build_rows(run)
        rows.set_cell(self.by_key(run)["xrf:3@12v"], "note", "checked by hand")
        rows.build_rows(run)
        cell = self.by_key(run)["xrf:3@12v"].cells["note"]
        self.assertEqual((cell["value"], cell["degree"]), ("checked by hand", "typed"))

    def test_a_typed_row_survives_a_rebuild(self):
        run, _ = self.full_batch()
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
        later = self.measure(run, "X3_f12v_b.mca")
        self.measure(run, "X5_f12v.mca")
        rows.build_rows(run)
        found = self.by_key(run)
        self.assertEqual(len(found), 3)
        later.refresh_from_db()
        self.assertEqual(later.row_id, found["xrf:3@12v"].id)
        self.assertEqual(run.items.filter(row=found["xrf:3@12v"]).count(), 2)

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
            self.by_key(run)["xrf:3@12v"].cells["word"]["value"], ["rouge"]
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

    def test_an_unknown_column_is_to_decide(self):
        run = self.make_run()
        self.measure(run, "X3_f12v.mca")
        self.table(run, ["X3;12v;rouge;7"], headers="Code;Folio;Zone;Mystery")
        rows.build_rows(run)
        found = [d for d in rows.to_decide(run) if d.kind == "unknown_column"]
        self.assertEqual(
            found, [ToDecide("unknown_column", "Mystery", (), {"table": "points.csv"})]
        )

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


class CellTests(RowsCase):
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
            state="preparing",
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

    def test_include_existing_brings_every_candidate(self):
        self.set_options(include_existing=True)
        rows.build_rows(self.run)
        found = self.keys()
        self.assertEqual(len(found), len(self.targets) + 0)
        self.assertEqual({r.origin for r in found.values()}, {"existing"})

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
