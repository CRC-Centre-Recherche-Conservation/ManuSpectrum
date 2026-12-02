"""The already-computed refinement: the pure rule, ``post_save`` and the backfill."""

import io
import os
import shutil
import tempfile
import uuid
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings

from arches.app.models.models import File, TileModel

from manuspectrum.constants.xy_presets import (
    CONFIG_SOURCE_AUTO,
    CONFIG_SOURCE_KEY,
    CONFIG_SOURCE_MANUAL,
    DATA_FILE_NODE_ID,
    DATA_FILE_NODEGROUP_ID,
    XY_PRESETS,
)
from manuspectrum.models import RendererConfig
from manuspectrum.functions.xy_technique_config import XYTechniqueConfig
from manuspectrum.utils import xy_config_refinement
from manuspectrum.utils.xy_config_refinement import (
    MAX_DATA_ROWS,
    mismatched_entries,
    refine_entries,
)
from manuspectrum.views.spectrum_preview import file_record_key
from tests.test_xy_config_trigger import XYTriggerTestCase
from tests.test_xy_technique_config import FORS

FORS_CONFIG = XY_PRESETS["fors"]["config_id"]
TWIN_CONFIG = XY_PRESETS["fors_reflectance"]["config_id"]
RAMAN_CONFIG = XY_PRESETS["raman"]["config_id"]

TWO_COLUMNS = "".join(f"{350 + i};{0.1 + i / 100}\n" for i in range(8))
PERCENTAGES = "".join(f"{350 + i};{10 + i * 10}\n" for i in range(8))
COUNTS = "".join(f"{350 + i};{1000 + i * 500}\n" for i in range(8))
THREE_COLUMNS = "".join(f"{350 + i};{0.2};{0.4}\n" for i in range(8))
ONE_ROW = "350;0.1\n"
TILE_ID = "00000000-0000-4000-8000-000000000001"


def entry(file_id, **extra):
    return {
        "file_id": file_id,
        "name": "spectrum.csv",
        "rendererConfig": FORS_CONFIG,
        CONFIG_SOURCE_KEY: CONFIG_SOURCE_AUTO,
        **extra,
    }


class StoredFiles:
    """Text files in a temporary directory, keyed by the file id the entries name."""

    def setUp(self):
        super().setUp()
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.paths = {}

    def stored(self, file_id, text):
        path = os.path.join(self.directory, f"{file_id}.csv")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        self.paths[file_id] = path
        return file_id

    def lookup(self, entries, tile_id):
        return dict(self.paths)


class RefinementRuleTests(StoredFiles, TestCase):
    def refine(self, entries):
        return refine_entries(entries, TILE_ID, paths=self.lookup)

    def test_a_two_column_file_in_range_takes_the_twin(self):
        file_id = self.stored("a", TWO_COLUMNS)

        (refined,), switched = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], TWIN_CONFIG)
        self.assertEqual(refined[CONFIG_SOURCE_KEY], CONFIG_SOURCE_AUTO)
        self.assertEqual(switched, [file_id])
        self.assertEqual(
            {k: v for k, v in refined.items() if k != "rendererConfig"},
            {k: v for k, v in entry(file_id).items() if k != "rendererConfig"},
        )

    def test_the_input_is_not_mutated(self):
        file_id = self.stored("a", TWO_COLUMNS)
        original = [entry(file_id)]

        self.refine(original)

        self.assertEqual(original[0]["rendererConfig"], FORS_CONFIG)

    def test_a_manual_entry_is_never_read(self):
        file_id = self.stored("a", TWO_COLUMNS)
        manual = entry(file_id, **{CONFIG_SOURCE_KEY: CONFIG_SOURCE_MANUAL})

        with mock.patch.object(xy_config_refinement, "_head_rows") as read:
            refined, switched = refine_entries([manual], TILE_ID, paths=self.lookup)

        read.assert_not_called()
        self.assertEqual(refined, [manual])
        self.assertEqual(switched, [])

    def test_an_entry_with_no_source_is_never_read(self):
        file_id = self.stored("a", TWO_COLUMNS)
        bare = {"file_id": file_id, "name": "s.csv", "rendererConfig": FORS_CONFIG}

        with mock.patch.object(xy_config_refinement, "_head_rows") as read:
            refined, _ = refine_entries([bare], TILE_ID, paths=self.lookup)

        read.assert_not_called()
        self.assertEqual(refined, [bare])

    def test_a_configuration_without_a_twin_is_never_read(self):
        file_id = self.stored("a", TWO_COLUMNS)
        raman = entry(file_id, rendererConfig=RAMAN_CONFIG)

        with mock.patch.object(xy_config_refinement, "_head_rows") as read:
            refined, _ = refine_entries([raman], TILE_ID, paths=self.lookup)

        read.assert_not_called()
        self.assertEqual(refined, [raman])

    def test_a_file_that_holds_the_reference_column_is_left_alone(self):
        file_id = self.stored("a", THREE_COLUMNS)

        (refined,), switched = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], FORS_CONFIG)
        self.assertEqual(switched, [])

    def test_counts_are_left_alone(self):
        file_id = self.stored("a", COUNTS)

        (refined,), _ = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], FORS_CONFIG)

    def test_percentages_are_left_alone(self):
        file_id = self.stored("a", PERCENTAGES)

        (refined,), _ = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], FORS_CONFIG)

    def test_one_data_row_is_not_enough(self):
        file_id = self.stored("a", ONE_ROW)

        (refined,), _ = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], FORS_CONFIG)

    def test_a_value_past_the_row_limit_is_not_looked_at(self):
        rows = "".join(f"{350 + i};0.3\n" for i in range(MAX_DATA_ROWS))
        file_id = self.stored("a", rows + "9999;5000\n")

        (refined,), _ = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], TWIN_CONFIG)

    def test_a_value_within_the_row_limit_stops_the_switch(self):
        rows = "".join(f"{350 + i};0.3\n" for i in range(MAX_DATA_ROWS - 1))
        file_id = self.stored("a", rows + "9999;5000\n")

        (refined,), _ = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], FORS_CONFIG)

    def test_a_header_line_does_not_count_as_a_data_row(self):
        file_id = self.stored("a", "wavelength;reflectance\n" + TWO_COLUMNS)

        (refined,), _ = self.refine([entry(file_id)])

        self.assertEqual(refined["rendererConfig"], TWIN_CONFIG)

    def test_a_missing_file_leaves_the_entry_and_logs_once(self):
        missing = entry("gone")
        os_path = os.path.join(self.directory, "gone.csv")

        with self.assertLogs(xy_config_refinement.logger, "WARNING") as logged:
            refined, switched = refine_entries(
                [missing], TILE_ID, paths=lambda entries, tile_id: {"gone": os_path}
            )

        self.assertEqual(refined, [missing])
        self.assertEqual(switched, [])
        self.assertEqual(len(logged.records), 1)

    def test_an_entry_with_no_stored_file_is_left_alone(self):
        bare = entry("unknown")

        refined, switched = self.refine([bare])

        self.assertEqual(refined, [bare])
        self.assertEqual(switched, [])

    def test_a_file_that_is_not_a_text_format_is_never_read(self):
        file_id = self.stored("a", TWO_COLUMNS)
        binary = entry(file_id, name="spectrum.asd")

        with mock.patch.object(xy_config_refinement, "_head_rows") as read:
            refined, _ = refine_entries([binary], TILE_ID, paths=self.lookup)

        read.assert_not_called()
        self.assertEqual(refined, [binary])

    def test_a_file_over_the_preview_limit_is_never_read(self):
        file_id = self.stored("a", TWO_COLUMNS)

        with override_settings(SPECTRUM_PREVIEW_MAX_BYTES=5):
            with mock.patch.object(xy_config_refinement, "_head_rows") as read:
                refined, _ = refine_entries(
                    [entry(file_id)], TILE_ID, paths=self.lookup
                )

        read.assert_not_called()
        self.assertEqual(refined[0]["rendererConfig"], FORS_CONFIG)

    def test_junk_entries_pass_through(self):
        junk = ["text", None, {"name": "x.csv"}]

        refined, switched = self.refine(list(junk))

        self.assertEqual(refined, junk)
        self.assertEqual(switched, [])

    def test_each_entry_is_judged_on_its_own_file(self):
        good = self.stored("good", TWO_COLUMNS)
        wide = self.stored("wide", THREE_COLUMNS)

        refined, switched = self.refine([entry(good), entry(wide)])

        self.assertEqual(
            [e["rendererConfig"] for e in refined], [TWIN_CONFIG, FORS_CONFIG]
        )
        self.assertEqual(switched, [good])


class StoredTileFiles(StoredFiles, XYTriggerTestCase):
    def upload(self, tile, name, text):
        """A File row of *tile* holding *text*, as the upload leaves it."""
        with override_settings(MEDIA_ROOT=self.directory):
            row = File.objects.create(
                tile=tile, path=SimpleUploadedFile(name, text.encode())
            )
        self.addCleanup(lambda: File.objects.filter(pk=row.pk).delete())
        return str(row.pk)


class TileOwnershipTests(StoredTileFiles):
    def two_tiles(self):
        """``(tile of the entries, file id of ANOTHER tile's two-column file)``."""
        own = self.write_files(self.analysis(FORS), {"name": "own.csv"})
        other = self.write_files(self.analysis(FORS), {"name": "other.csv"})
        return own, self.upload(other, "other.csv", TWO_COLUMNS)

    def test_a_file_of_another_tile_is_neither_located_nor_opened(self):
        own, foreign = self.two_tiles()
        entries = [entry(foreign)]

        with override_settings(MEDIA_ROOT=self.directory):
            with mock.patch.object(xy_config_refinement, "_head_rows") as read:
                refined, switched = refine_entries(entries, own.pk)

        read.assert_not_called()
        self.assertEqual(refined, entries)
        self.assertEqual(switched, [])

    def test_the_file_of_the_tile_itself_is_located(self):
        own = self.write_files(self.analysis(FORS), {"name": "own.csv"})
        file_id = self.upload(own, "own.csv", TWO_COLUMNS)

        with override_settings(MEDIA_ROOT=self.directory):
            (refined,), switched = refine_entries([entry(file_id)], own.pk)

        self.assertEqual(refined["rendererConfig"], TWIN_CONFIG)
        self.assertEqual(switched, [file_id])


class MismatchReadTests(StoredFiles, TestCase):
    def test_an_entry_under_a_plain_configuration_is_never_opened(self):
        plain = str(uuid.uuid4())
        RendererConfig.objects.create(
            configid=plain,
            rendererid=uuid.uuid4(),
            name="Plain",
            config={"presetKey": "plain"},
        )
        file_id = self.stored("a", TWO_COLUMNS)

        with mock.patch.object(xy_config_refinement, "_head_rows") as read:
            found = mismatched_entries(
                [entry(file_id, rendererConfig=plain)], TILE_ID, paths=self.lookup
            )

        read.assert_not_called()
        self.assertEqual(found, [])


class MismatchRuleTests(StoredFiles, TestCase):
    def found(self, entries):
        return mismatched_entries(entries, TILE_ID, paths=self.lookup)

    def test_an_entry_that_is_not_a_dict_or_has_no_configuration_is_ignored(self):
        file_id = self.stored("a", COUNTS)
        bare = {"file_id": file_id, "name": "spectrum.csv"}

        self.assertEqual(self.found(["text", None, bare]), [])

    def test_a_configuration_id_that_is_not_a_uuid_is_neither_switched_nor_listed(
        self,
    ):
        file_id = self.stored("a", TWO_COLUMNS)
        broken = entry(file_id, rendererConfig="not-a-uuid")

        refined, switched = refine_entries([broken], TILE_ID, paths=self.lookup)

        self.assertEqual(self.found([broken]), [])
        self.assertEqual(refined, [broken])
        self.assertEqual(switched, [])

    def test_a_stored_file_that_cannot_be_read_is_left_untouched_and_logged_once(
        self,
    ):
        path = os.path.join(self.directory, "folder.csv")
        os.mkdir(path)
        item = entry("folder")
        lookup = lambda entries, tile_id: {"folder": path}

        with self.assertLogs(xy_config_refinement.logger, "WARNING") as logged:
            refined, switched = refine_entries([item], TILE_ID, paths=lookup)

        self.assertEqual(refined, [item])
        self.assertEqual(switched, [])
        self.assertEqual(len(logged.records), 1)
        self.assertIn("cannot be read", logged.output[0])

    def test_a_file_without_a_data_row_is_neither_switched_nor_listed(self):
        file_id = self.stored("a", "wavelength;reflectance\n# note\n")
        item = entry(file_id)

        refined, switched = refine_entries([item], TILE_ID, paths=self.lookup)

        self.assertEqual(refined, [item])
        self.assertEqual(switched, [])
        self.assertEqual(self.found([item]), [])


class PostSaveRefinementTests(StoredTileFiles):
    def saved_tile(self, text, name="spectrum.csv"):
        resource = self.analysis(FORS)
        tile = self.write_files(resource, {"name": name})
        file_id = self.upload(tile, name, text)
        TileModel.objects.filter(pk=tile.pk).update(
            data={DATA_FILE_NODE_ID: [{"name": name, "file_id": file_id}]}
        )
        return tile, file_id

    def post_save(self, tile):
        stale = TileModel(tileid=tile.pk, nodegroup_id=DATA_FILE_NODEGROUP_ID, data={})
        with override_settings(MEDIA_ROOT=self.directory):
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                XYTechniqueConfig().post_save(stale, request=None)
        return stale, callbacks

    def test_a_two_column_file_ends_on_the_twin_and_the_tile_matches_the_row(self):
        tile, file_id = self.saved_tile(TWO_COLUMNS)

        stale, _ = self.post_save(tile)

        (stored,) = self.stored_entries(tile)
        self.assertEqual(stored["rendererConfig"], TWIN_CONFIG)
        self.assertEqual(stored[CONFIG_SOURCE_KEY], CONFIG_SOURCE_AUTO)
        self.assertEqual(stale.data, TileModel.objects.get(pk=tile.pk).data)

    def test_a_three_column_file_keeps_fors(self):
        tile, _ = self.saved_tile(THREE_COLUMNS)

        self.post_save(tile)

        (stored,) = self.stored_entries(tile)
        self.assertEqual(stored["rendererConfig"], FORS_CONFIG)

    def test_the_preview_memo_of_a_switched_file_is_dropped_after_commit(self):
        tile, file_id = self.saved_tile(TWO_COLUMNS)
        key = file_record_key(file_id)
        cache.set(key, ("stale",), 300)
        self.addCleanup(cache.delete, key)

        self.post_save(tile)

        self.assertIsNone(cache.get(key))

    def test_the_memo_of_a_file_left_alone_is_kept(self):
        tile, file_id = self.saved_tile(THREE_COLUMNS)
        key = file_record_key(file_id)
        cache.set(key, ("kept",), 300)
        self.addCleanup(cache.delete, key)

        self.post_save(tile)

        self.assertEqual(cache.get(key), ("kept",))

    def test_a_row_deleted_before_the_function_runs_leaves_the_tile_data_alone(self):
        tile, _ = self.saved_tile(TWO_COLUMNS)
        TileModel.objects.filter(pk=tile.pk).delete()
        stale = TileModel(
            tileid=tile.pk, nodegroup_id=DATA_FILE_NODEGROUP_ID, data={"kept": 1}
        )

        XYTechniqueConfig().post_save(stale, request=None)

        self.assertEqual(stale.data, {"kept": 1})

    def test_a_tile_whose_file_node_holds_no_list_is_left_as_it_is(self):
        tile, _ = self.saved_tile(TWO_COLUMNS)
        TileModel.objects.filter(pk=tile.pk).update(data={DATA_FILE_NODE_ID: None})

        stale, _ = self.post_save(tile)

        self.assertEqual(stale.data, {DATA_FILE_NODE_ID: None})
        self.assertEqual(
            TileModel.objects.get(pk=tile.pk).data, {DATA_FILE_NODE_ID: None}
        )

    def test_a_failing_refinement_never_fails_the_save(self):
        tile, _ = self.saved_tile(TWO_COLUMNS)

        with mock.patch(
            "manuspectrum.functions.xy_technique_config.refine_entries",
            side_effect=RuntimeError("boom"),
        ):
            with self.assertLogs("manuspectrum.functions.xy_technique_config", "ERROR"):
                stale, _ = self.post_save(tile)

        (stored,) = self.stored_entries(tile)
        self.assertEqual(stored["rendererConfig"], FORS_CONFIG)
        self.assertEqual(stale.data, TileModel.objects.get(pk=tile.pk).data)


class BackfillRefinementTests(StoredTileFiles):
    def run_command(self, *args):
        out = io.StringIO()
        with override_settings(MEDIA_ROOT=self.directory):
            call_command("backfill_xy_technique_config", *args, stdout=out)
        return out.getvalue()

    def stock(self, text, name="spectrum.csv", **extra):
        resource = self.analysis(FORS)
        tile = self.write_files(resource, {"name": name})
        file_id = self.upload(tile, name, text)
        TileModel.objects.filter(pk=tile.pk).update(
            data={DATA_FILE_NODE_ID: [entry(file_id, name=name, **extra)]}
        )
        return tile

    def test_a_dry_run_reports_the_switch_and_writes_nothing(self):
        tile = self.stock(TWO_COLUMNS)

        report = self.run_command()

        self.assertIn("1 file(s) would switch to the already-computed", report)
        (stored,) = self.stored_entries(tile)
        self.assertEqual(stored["rendererConfig"], FORS_CONFIG)

    def test_the_report_names_the_resource_and_the_file_of_each_switch(self):
        tile = self.stock(TWO_COLUMNS, name="reflectance.csv")

        for args in ((), ("--apply",)):
            with self.subTest(args=args):
                report = self.run_command(*args)

                self.assertIn(
                    f"  {tile.resourceinstance_id}  reflectance.csv",
                    report.splitlines(),
                )
            TileModel.objects.filter(pk=tile.pk).update(
                data={
                    DATA_FILE_NODE_ID: [
                        dict(self.stored_entries(tile)[0], rendererConfig=FORS_CONFIG)
                    ]
                }
            )

    def test_apply_switches(self):
        tile = self.stock(TWO_COLUMNS)

        report = self.run_command("--apply")

        self.assertIn("1 file(s) switched to the already-computed", report)
        (stored,) = self.stored_entries(tile)
        self.assertEqual(stored["rendererConfig"], TWIN_CONFIG)

    def test_the_mismatch_list_names_a_counts_file_and_a_manual_entry(self):
        counts = self.stock(COUNTS, name="counts.csv")
        manual = self.stock(
            TWO_COLUMNS, name="mine.csv", **{CONFIG_SOURCE_KEY: CONFIG_SOURCE_MANUAL}
        )
        three = self.stock(THREE_COLUMNS, name="three.csv")

        report = self.run_command()

        self.assertIn("counts.csv", report)
        self.assertIn(str(counts.resourceinstance_id), report)
        self.assertIn("mine.csv", report)
        self.assertIn(CONFIG_SOURCE_MANUAL, report)
        self.assertIn(XY_PRESETS["fors"]["name"], report)
        self.assertNotIn("three.csv", report)
        self.assertIn(str(manual.resourceinstance_id), report)
        self.assertNotIn(str(three.resourceinstance_id), report)

    def test_a_tile_whose_file_node_holds_no_list_is_skipped_and_the_report_completes(
        self,
    ):
        empty = self.write_files(self.analysis(FORS))
        TileModel.objects.filter(pk=empty.pk).update(data={DATA_FILE_NODE_ID: None})
        good = self.stock(TWO_COLUMNS)

        report = self.run_command("--apply")

        self.assertIn("1 file(s) switched to the already-computed", report)
        self.assertEqual(self.stored_entries(good)[0]["rendererConfig"], TWIN_CONFIG)
        self.assertIsNone(TileModel.objects.get(pk=empty.pk).data[DATA_FILE_NODE_ID])

    def test_the_resource_option_narrows_the_refinement(self):
        first = self.stock(TWO_COLUMNS)
        second = self.stock(TWO_COLUMNS)

        self.run_command("--apply", "--resource", str(first.resourceinstance_id))

        self.assertEqual(self.stored_entries(first)[0]["rendererConfig"], TWIN_CONFIG)
        self.assertEqual(self.stored_entries(second)[0]["rendererConfig"], FORS_CONFIG)
