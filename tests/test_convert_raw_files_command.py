import hashlib
import io
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from guardian.shortcuts import assign_perm

from arches.app.models.models import EditLog, File, TileModel

from manuspectrum.constants.xy_presets import DATA_FILE_NODEGROUP_ID
from manuspectrum.measurement_files import prepare
from manuspectrum.measurement_files.converters import check_csv, csv_name
from manuspectrum.models import MeasurementItem, MeasurementRun
from tests import test_measurement_writer as writer_base
from tests.measurement_fixtures import FIXTURES as SAMPLES, elio_mca
from tests.test_measurement_mzxml import (
    document as mzxml_document,
    peaks as mzxml_peaks,
)

FIXTURES = Path(__file__).parent / "fixtures" / "measurement_files"
OUTCOMES = ("csv", "raw-only", "unsupported")


def snapshot(root):
    return {
        str(p.relative_to(root)): (
            p.stat().st_size,
            hashlib.sha256(p.read_bytes()).hexdigest(),
        )
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def run(*args):
    out = io.StringIO()
    call_command("convert_raw_files", *args, stdout=out)
    return out.getvalue()


class ConvertRawFilesTests(SimpleTestCase):
    """`databases = set()`: SimpleTestCase fails any query, so a pass proves
    the command never touches the database."""

    databases = set()

    def test_reports_every_fixture(self):
        files = [p for p in sorted(FIXTURES.rglob("*")) if p.is_file()]
        with tempfile.TemporaryDirectory() as out_dir:
            report = run(str(FIXTURES), "--out", out_dir)
            lines = report.rstrip("\n").split("\n")
            self.assertEqual(len(lines), len(files))
            self.assertEqual(
                [line.split("\t")[0] for line in lines],
                [str(p.relative_to(FIXTURES)) for p in files],
            )
            for line in lines:
                fields = line.split("\t")
                self.assertEqual(len(fields), 7, line)
                outcome = fields[2]
                self.assertTrue(
                    outcome in OUTCOMES or outcome.startswith("unreadable:"), line
                )
            written = [p for p in Path(out_dir).rglob("*.csv")]
            self.assertTrue(written)
            for path in written:
                self.assertEqual(check_csv(path.read_bytes()), (), path)
                for lang in ("en", "fr"):
                    self.assertTrue(
                        path.with_name(f"{path.name}.description.{lang}.txt").is_file()
                    )
            csv_lines = [x for x in lines if x.split("\t")[2] == "csv"]
            self.assertEqual(len(csv_lines), len(written))
            first = csv_lines[0].split("\t")[0]
            rel = Path(first)
            self.assertTrue((Path(out_dir) / rel.parent / csv_name(rel.name)).is_file())

    def test_never_writes_next_to_inputs(self):
        before = snapshot(FIXTURES)
        with tempfile.TemporaryDirectory() as out_dir:
            run(str(FIXTURES), "--out", out_dir)
        self.assertEqual(snapshot(FIXTURES), before)

    def test_without_out_writes_nothing(self):
        before = snapshot(FIXTURES)
        self.assertTrue(run(str(FIXTURES)).strip())
        self.assertEqual(snapshot(FIXTURES), before)

    def test_refuses_out_inside_input_and_input_inside_out(self):
        with tempfile.TemporaryDirectory() as root:
            tree = Path(root) / "in"
            tree.mkdir()
            (tree / "a.txt").write_text("x")
            with self.assertRaises(CommandError):
                run(str(tree), "--out", str(tree / "out"))
            with self.assertRaises(CommandError):
                run(str(tree), "--out", str(tree))
            with self.assertRaises(CommandError):
                run(str(tree / "a.txt"), "--out", str(root))

    def test_skips_symlinks(self):
        with tempfile.TemporaryDirectory() as root:
            tree = Path(root) / "in"
            tree.mkdir()
            (tree / "a.txt").write_text("x")
            (tree / "link.txt").symlink_to(tree / "a.txt")
            lines = run(str(tree)).rstrip("\n").split("\n")
            self.assertEqual([x.split("\t")[0] for x in lines], ["a.txt"])

    def test_missing_input_is_an_error(self):
        with self.assertRaises(CommandError):
            run("/nonexistent-path-for-test")

    def test_without_path_or_document_there_is_nothing_to_do(self):
        with self.assertRaisesRegex(CommandError, "Give local paths or --document"):
            run()

    def test_a_single_file_is_reported_under_its_own_name(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "lone.mca"
            path.write_bytes(ELIO)
            fields = run(str(path)).rstrip("\n").split("\t")
        self.assertEqual(fields[:3], ["lone.mca", "elio_mca", "csv"])

    def test_an_unreadable_file_reports_its_format_and_never_aborts_the_run(self):
        from tests.test_measurement_spx import synthetic

        with tempfile.TemporaryDirectory() as root:
            tree = Path(root) / "in"
            tree.mkdir()
            (tree / "a.spx").write_bytes(synthetic(calib_lin="-0,5"))
            (tree / "b.spx").write_bytes(synthetic())
            with tempfile.TemporaryDirectory() as out_dir:
                lines = run(str(tree), "--out", out_dir).rstrip("\n").split("\n")
        first = lines[0].split("\t")
        self.assertEqual(first[:3], ["a.spx", "bruker_spx", "unreadable:malformed"])
        self.assertEqual(lines[1].split("\t")[:3], ["b.spx", "bruker_spx", "csv"])


ELIO = elio_mca([(i * 7) % 97 + 1 for i in range(60)])
MZXML_TWO_GRIDS = mzxml_document(
    mzxml_peaks([100.5, 101.25], [1.0, 2.5]), mzxml_peaks([100.5, 102.0], [1.0, 2.5])
)
OPUS = (SAMPLES / "indores_albi" / "IR1_parchment.0").read_bytes()


class StoredRawFilesTests(writer_base.WriterCase):
    def setUp(self):
        super().setUp()
        self.analysis = self.new_analysis("Stored")
        self.tile(
            self.analysis, "component_observed", self.refs(self.components["open"])
        )
        self.fresh_id = self.stored_file(self.analysis, "fresh.mca", ELIO)
        self.twin_id = self.stored_file(self.analysis, "twin.mca", ELIO + b"\0")
        self.stored_file(self.analysis, "twin.csv", b"energy,counts\n1,2\n")
        self.wrong = self.new_analysis("Wrong family", technique=writer_base.XRF_ITEM)
        self.tile(self.wrong, "component_observed", self.refs(self.components["open"]))
        self.wrong_id = self.stored_file(self.wrong, "other.0", OPUS)

    def command(self, *extra, user="explorer_editor"):
        return run("--document", str(self.documents["open"].pk), "--user", user, *extra)

    def counts(self):
        return {
            "runs": MeasurementRun.objects.count(),
            "items": MeasurementItem.objects.count(),
            "files": File.objects.count(),
            "tiles": TileModel.objects.count(),
            "edits": EditLog.objects.count(),
        }

    def media(self):
        return sorted(
            str(p.relative_to(self._media_root))
            for p in Path(self._media_root).rglob("*")
        )

    def test_the_dry_run_touches_nothing(self):
        before, media = self.counts(), self.media()
        report = self.command()
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.media(), media)
        self.assertNotIn("measurement-staging", " ".join(self.media()))
        lines = {l.split("\t")[0]: l.split("\t") for l in report.splitlines()}
        self.assertIn("fresh.mca", lines)
        self.assertEqual(lines["fresh.mca"][2], "csv")
        self.assertNotIn("twin.mca", lines)
        self.assertEqual(lines["other.0"][3], "format_vs_technique")

    def test_a_raw_whose_bytes_are_already_on_the_analysis_is_in_database(self):
        self.stored_file(self.analysis, "copy.mca", ELIO)
        lines = {l.split("\t")[0]: l.split("\t") for l in self.command().splitlines()}
        for name in ("fresh.mca", "copy.mca"):
            self.assertEqual(lines[name][2:4], ["aside", "in_database"])

    def test_apply_writes_one_csv_per_raw_without_twin(self):
        report = self.command("--apply")
        run_id = report.splitlines()[0].split("\t")[1]
        run_row = MeasurementRun.objects.get(pk=run_id)
        self.assertEqual(run_row.state, "written")
        names = sorted(
            e["name"]
            for tile in TileModel.objects.filter(
                resourceinstance=self.analysis, nodegroup_id=DATA_FILE_NODEGROUP_ID
            )
            for entries in tile.data.values()
            for e in entries
        )
        self.assertEqual(names, ["fresh.csv", "fresh.mca", "twin.csv", "twin.mca"])
        aside = MeasurementItem.objects.get(run=run_row, source_name="other.0")
        self.assertEqual(
            (aside.decision, aside.cause), ("aside", "format_vs_technique")
        )
        self.assertIn("format_vs_technique", report)
        written = MeasurementItem.objects.filter(run=run_row, state="written")
        self.assertEqual([i.source_name for i in written], ["fresh.mca"])
        self.assertFalse(
            EditLog.objects.filter(edittype="create")
            .filter(resourceinstanceid=str(self.analysis.pk), note="resource creation")
            .exists()
        )

    def test_a_user_who_cannot_edit_is_refused_before_anything_is_created(self):
        reader = User.objects.create_user("reader_only", password="pw")
        with self.captureOnCommitCallbacks(execute=True):
            for analysis in (
                self.analysis,
                self.wrong,
                self.target,
                *self.analyses.values(),
            ):
                assign_perm("no_access_to_resourceinstance", reader, analysis)
        before, media = self.counts(), self.media()
        with self.assertRaisesRegex(CommandError, "cannot edit"):
            self.command("--apply", user="reader_only")
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.media(), media)

    def test_an_unknown_user_is_refused(self):
        with self.assertRaisesRegex(CommandError, "Unknown user"):
            self.command(user="nobody")

    def test_a_document_run_needs_a_user(self):
        with self.assertRaisesRegex(CommandError, "--user is required"):
            run("--document", str(self.documents["open"].pk))

    def test_a_document_or_project_that_is_not_a_uuid_is_refused(self):
        with self.assertRaisesRegex(CommandError, "take a UUID"):
            run("--document", "not-a-uuid", "--user", "explorer_editor")
        with self.assertRaisesRegex(CommandError, "take a UUID"):
            self.command("--project", "not-a-uuid")

    def test_a_user_who_cannot_read_the_document_is_refused(self):
        outsider = User.objects.create_user("document_outsider", password="pw")
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm(
                "no_access_to_resourceinstance", outsider, self.documents["open"]
            )
        with self.assertRaisesRegex(CommandError, "cannot read the Document"):
            self.command(user="document_outsider")

    def preview(self, name, data, **settings_override):
        analysis = self.new_analysis(f"Preview {name}")
        self.stored_file(analysis, name, data)
        with override_settings(**settings_override):
            lines = {
                l.split("\t")[0]: l.split("\t") for l in self.command().splitlines()
            }
        return lines[name]

    def test_the_dry_run_names_a_raw_whose_bytes_are_gone_as_missing(self):
        analysis = self.new_analysis("Preview gone")
        file_id = self.stored_file(analysis, "gone.mca", ELIO)
        row = File.objects.get(pk=file_id)
        row.path.storage.delete(row.path.name)
        fields = {l.split("\t")[0]: l.split("\t") for l in self.command().splitlines()}[
            "gone.mca"
        ]
        self.assertEqual(fields[1:3], ["-", "missing"])

    def test_the_dry_run_names_an_unrecognised_raw_as_unsupported(self):
        fields = self.preview("odd.mca", b"nothing a converter knows")
        self.assertEqual(fields[2], "unsupported")
        self.assertTrue(fields[1].startswith("unsupported:"))

    def test_the_dry_run_names_a_damaged_raw_as_unreadable_with_its_format(self):
        fields = self.preview("short.mca", elio_mca([1]))
        self.assertEqual(fields[1:3], ["elio_mca", "unreadable:too_few_points"])

    def test_the_dry_run_names_a_raw_without_series_as_raw_only(self):
        fields = self.preview("map.mzxml", MZXML_TWO_GRIDS)
        self.assertEqual(fields[2], "raw-only")
        self.assertEqual(fields[3], "")

    def test_the_dry_run_names_a_csv_over_the_viewer_limit_as_too_large(self):
        fields = self.preview("big.mca", ELIO, SPECTRUM_PREVIEW_MAX_BYTES=10)
        self.assertEqual(fields[1:4], ["elio_mca", "raw-only", "too_large"])

    def test_apply_with_no_raw_left_without_twin_says_so_and_creates_nothing(self):
        for name in ("fresh.mca", "other.0"):
            for tile in TileModel.objects.filter(
                resourceinstance__in=(self.analysis, self.wrong),
                nodegroup_id=DATA_FILE_NODEGROUP_ID,
            ):
                for key, entries in tile.data.items():
                    tile.data[key] = [e for e in entries if e["name"] != name]
                tile.save()
        before = self.counts()
        self.assertEqual(
            self.command("--apply").strip(), "No raw file without CSV twin."
        )
        self.assertEqual(self.counts(), before)

    def test_apply_sets_aside_a_raw_whose_bytes_are_gone_and_writes_the_rest(self):
        row = File.objects.get(pk=self.wrong_id)
        row.path.storage.delete(row.path.name)
        report = self.command("--apply")
        self.assertIn("aside\tother.0\tmissing", report.splitlines())
        run_id = report.splitlines()[0].split("\t")[1]
        self.assertEqual(MeasurementRun.objects.get(pk=run_id).state, "written")
        self.assertTrue(
            MeasurementItem.objects.filter(
                run_id=run_id, source_name="fresh.mca", state="written"
            ).exists()
        )

    def test_paths_and_document_do_not_mix(self):
        with self.assertRaisesRegex(CommandError, "not both"):
            run("--document", str(self.documents["open"].pk), "x", "--user", "u")


class LoopTests(StoredRawFilesTests):
    def broken(self, target, name):
        """*target* raises at every call; a call past the tenth ends the test run instead of hanging it."""
        calls = []

        def step(run_row, **kwargs):
            calls.append(1)
            if len(calls) > 10:
                raise SystemExit("looped")
            raise RuntimeError("boom")

        return mock.patch.object(target, name, step), calls

    def test_a_step_that_keeps_failing_without_moving_an_item_is_stopped(self):
        patcher, calls = self.broken(prepare, "prepare_run")
        err = io.StringIO()
        with patcher, self.assertRaises(CommandError):
            call_command(
                "convert_raw_files",
                "--document",
                str(self.documents["open"].pk),
                "--user",
                "explorer_editor",
                "--apply",
                stdout=io.StringIO(),
                stderr=err,
            )
        self.assertEqual(len(calls), 2)
        self.assertIn("stopped, no progress", err.getvalue())

    def test_a_stopped_preparation_ends_the_command_with_an_error(self):
        patcher, _calls = self.broken(prepare, "prepare_run")
        with patcher:
            with self.assertRaises(CommandError):
                call_command(
                    "convert_raw_files",
                    "--document",
                    str(self.documents["open"].pk),
                    "--user",
                    "explorer_editor",
                    "--apply",
                    stdout=io.StringIO(),
                    stderr=io.StringIO(),
                )
        run = MeasurementRun.objects.latest("created_at")
        self.assertEqual(run.state, "preparing")

    def test_a_step_that_fails_once_then_moves_on_is_called_again(self):
        real = prepare.prepare_run
        failures = []

        def flaky(run_row, **kwargs):
            if not failures:
                failures.append(1)
                raise RuntimeError("once")
            return real(run_row, **kwargs)

        with mock.patch.object(prepare, "prepare_run", flaky):
            report = self.command("--apply")
        run_id = report.splitlines()[0].split("\t")[1]
        self.assertEqual(MeasurementRun.objects.get(pk=run_id).state, "written")

    def test_a_success_between_two_failures_resets_the_no_progress_check(self):
        real = prepare.prepare_run
        calls = []

        def scripted(run_row, **kwargs):
            calls.append(1)
            if len(calls) in (1, 3):
                raise RuntimeError("boom")
            if len(calls) == 2:
                return True
            return real(run_row, **kwargs)

        err = io.StringIO()
        with mock.patch.object(prepare, "prepare_run", scripted):
            call_command(
                "convert_raw_files",
                "--document",
                str(self.documents["open"].pk),
                "--user",
                "explorer_editor",
                "--apply",
                stdout=io.StringIO(),
                stderr=err,
            )
        self.assertNotIn("stopped, no progress", err.getvalue())
        run = MeasurementRun.objects.latest("created_at")
        self.assertEqual(run.state, "written")
