"""The campaign row counter ``manuspectrum_analysis_rows``: incremented after commit, at each state change.

Usage:
    python manage.py test tests.test_analysis_metrics --settings=ms82_test_settings --noinput
"""

import uuid
from unittest import mock

import requests

from django.contrib.auth.models import Group
from django.core.cache import caches
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.test import SimpleTestCase
from prometheus_client import REGISTRY

from arches.app.models.models import TileModel, VwAnnotation

from manuspectrum.analysis_batches import undo, writer
from manuspectrum.models import AnalysisRow, MeasurementRun
from manuspectrum.observability import metrics
from tests.observability_helpers import delta, sample
from tests.test_analysis_plan import position
from tests.test_analysis_undo import UndoCase
from tests.test_analysis_write_run import ImagesPhaseCase, WriteRunCase

NAME = "manuspectrum_analysis_rows_total"


IMAGES = "manuspectrum_analysis_images_total"


def moved(outcome):
    return delta(NAME, outcome=outcome)


def moved_image(outcome):
    return delta(IMAGES, outcome=outcome)


class HelperTests(SimpleTestCase):
    def test_an_unknown_outcome_is_folded(self):
        with moved("other") as other:
            metrics.analysis_row("exploded")
        self.assertEqual(other.value, 1)

    def test_a_failing_counter_never_raises(self):
        with mock.patch.object(
            metrics.ANALYSIS_ROWS, "labels", side_effect=RuntimeError
        ):
            with self.assertLogs("manuspectrum.observability.metrics", "WARNING"):
                metrics.analysis_row("created")

    def test_an_unknown_image_outcome_is_folded(self):
        with moved_image("other") as other:
            metrics.analysis_image("exploded")
        self.assertEqual(other.value, 1)

    def test_a_failing_image_counter_never_raises(self):
        with mock.patch.object(
            metrics.ANALYSIS_IMAGES, "labels", side_effect=RuntimeError
        ):
            with self.assertLogs("manuspectrum.observability.metrics", "WARNING"):
                metrics.analysis_image("published")

    def test_the_two_tasks_are_in_the_task_failure_vocabulary(self):
        from manuspectrum import tasks  # noqa: F401  (registers the tasks)
        from manuspectrum.celery import app

        metrics.prime_label_sets(tasks=tuple(app.tasks))
        for name in ("manuspectrum.analysis_write", "manuspectrum.analysis_undo"):
            with self.subTest(task=name):
                self.assertIsNotNone(
                    REGISTRY.get_sample_value(
                        "manuspectrum_celery_tasks_total",
                        {"task": name, "outcome": "failure"},
                    )
                )


class WriteCountTests(WriteRunCase):
    def stored_analysis(self, **tiles):
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        for alias, value in tiles.items():
            self.tile(stored, alias, value)
        name = self.nodes[("analysis", "label_of_name")]
        TileModel.objects.filter(
            pk=self.tiles_of(stored, "label_of_name")[0].pk
        ).update(data={str(name.nodeid): self.string_value("X05 - f12v", "X05 - f12v")})
        return stored

    def completing(self, run, stored, **cells):
        cells.setdefault("technique", "xrf")
        cells.setdefault("code", "X05")
        cells.setdefault("folio", "12v")
        return self.row(run, analysis_id=stored.pk, **cells)

    def test_a_created_row_counts_created_after_the_commit(self):
        run = self.writing()
        row = self.new_row(run)
        before = sample(NAME, outcome="created")
        completed = sample(NAME, outcome="completed")
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            writer.write_row(run, row.pk, self.ctx(run), set())
        self.assertEqual(self.row_now(row).state, "written")
        self.assertEqual(sample(NAME, outcome="created"), before)
        for callback in callbacks:
            callback()
        self.assertEqual(sample(NAME, outcome="created"), before + 1)
        self.assertEqual(sample(NAME, outcome="completed"), completed)

    def test_a_completed_row_counts_completed(self):
        run = self.writing()
        stored = self.stored_analysis()
        row = self.completing(run, stored, position=position())
        with moved("created") as created, moved("completed") as completed:
            self.write(run, row)
        self.assertEqual(self.row_now(row).written["action"], "complete")
        self.assertEqual((created.value, completed.value), (0, 1))

    def test_a_row_that_changes_nothing_counts_nothing(self):
        run = self.writing()
        stored = self.stored_analysis(analysis_start_date="2025-11-03")
        row = self.completing(run, stored, date="2026-02-12")
        with (
            moved("created") as created,
            moved("completed") as completed,
            moved("failed") as failed,
        ):
            self.write(run, row)
        self.assertEqual(self.row_now(row).written["action"], "nothing")
        self.assertEqual((created.value, completed.value, failed.value), (0, 0, 0))

    def test_a_failed_row_counts_failed_only(self):
        run = self.writing()
        row = self.row(run, analysis_id=uuid.uuid4(), technique="xrf")
        with (
            moved("created") as created,
            moved("completed") as completed,
            moved("failed") as failed,
        ):
            self.write(run, row)
        self.assertEqual(self.row_now(row).state, "failed")
        self.assertEqual((created.value, completed.value, failed.value), (0, 0, 1))

    def test_a_row_written_in_a_transaction_that_rolls_back_counts_nothing(self):
        run = self.writing()
        row = self.new_row(run)
        with moved("created") as created:
            with self.captureOnCommitCallbacks(execute=True):
                try:
                    with transaction.atomic():
                        writer.write_row(run, row.pk, self.ctx(run), set())
                        raise RuntimeError("rolled back")
                except RuntimeError:
                    pass
        self.assertEqual(self.row_now(row).state, "ready")
        self.assertEqual(created.value, 0)

    def test_a_counter_that_fails_does_not_fail_the_row(self):
        run = self.writing()
        row = self.new_row(run)
        with mock.patch.object(
            metrics.ANALYSIS_ROWS, "labels", side_effect=RuntimeError
        ):
            with self.assertLogs("manuspectrum.observability.metrics", "WARNING"):
                result = self.write(run, row)
        self.assertEqual(result.state, "written")


class BulkFailureCountTests(WriteRunCase):
    def test_rows_failed_for_lost_rights_count_failed_once_each(self):
        self.started(3)
        self.user.groups.remove(Group.objects.get(name="Resource Editor"))
        caches["user_permission"].clear()
        with moved("failed") as failed, moved("created") as created:
            self.drive()
        self.assertEqual(self.states(), ["failed"] * 3)
        self.assertEqual((failed.value, created.value), (3, 0))

    def test_rows_failed_for_an_unreadable_document_count_failed(self):
        self.started(2)
        with (
            mock.patch.object(writer.plan, "context", side_effect=PermissionDenied),
            moved("failed") as failed,
        ):
            self.drive()
        self.assertEqual(self.states(), ["failed"] * 2)
        self.assertEqual(failed.value, 2)


class UndoCountTests(UndoCase):
    def test_a_row_the_undo_removed_counts_removed(self):
        self.campaign()
        with moved("removed") as removed, moved("kept") as kept:
            self.undo()
        self.assertEqual(set(self.row_states()), {"undone"})
        self.assertEqual((removed.value, kept.value), (3, 0))

    def test_a_row_the_undo_kept_counts_kept(self):
        self.campaign()
        analysis = self.made("analysis")[0]
        tile = self.tile_of(analysis, "label_of_name")
        self.edit(tile, "label_of_name", self.string_value("Edited", "Edited"))
        with moved("removed") as removed, moved("kept") as kept:
            self.undo()
        self.assertEqual(self.row_states().count("kept"), 1)
        self.assertEqual((removed.value, kept.value), (2, 1))

    def test_a_row_whose_undo_fails_counts_nothing(self):
        self.campaign()
        with (
            moved("removed") as removed,
            moved("kept") as kept,
            mock.patch.object(undo, "_delete_resource", side_effect=RuntimeError),
        ):
            MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
            self.run.refresh_from_db()
            with self.commit_at_once():
                undo.undo_run(self.run, chunk=3)
        self.assertEqual(AnalysisRow.objects.filter(error="undo_failed").count(), 3)
        self.assertEqual((removed.value, kept.value), (0, 0))


class ImagesCountTests(ImagesPhaseCase):
    def test_each_published_image_counts_published(self):
        run = self.writing()
        self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        with (
            moved_image("published") as published,
            moved_image("failed") as failed,
            moved_image("removed") as removed,
        ):
            self.drive(run)
        self.assertEqual((published.value, failed.value, removed.value), (2, 0, 0))

    def test_a_failed_images_phase_counts_failed_once_and_the_partial_manifest_removed(
        self,
    ):
        run = self.writing()
        self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        self.get.side_effect = [
            self.get.return_value,
            requests.ConnectionError("down"),
        ]
        with (
            moved_image("published") as published,
            moved_image("failed") as failed,
            moved_image("removed") as removed,
        ):
            self.drive(run)
        self.assertEqual((published.value, failed.value, removed.value), (1, 1, 1))

    def test_a_counter_that_fails_does_not_fail_the_images(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        with mock.patch.object(
            metrics.ANALYSIS_IMAGES, "labels", side_effect=RuntimeError
        ):
            with self.assertLogs("manuspectrum.observability.metrics", "WARNING"):
                self.drive(run)
        self.assertEqual(self.row_now(row).error, "")
        self.assertTrue(self.row_now(row).written["manifest"]["done"])


class ImagesUndoCountTests(ImagesPhaseCase, UndoCase):
    def imaged(self):
        self.with_layers()
        self.run = self.writing()
        row = self.imaging(self.run, "X05-2 Ca K.tif", point="a")
        self.drive()
        self.assertEqual(self.row_now(row).error, "")
        return row

    def test_an_undo_counts_the_manifest_it_removed(self):
        self.imaged()
        with moved_image("removed") as removed, moved_image("kept") as kept:
            self.undo()
        self.assertEqual((removed.value, kept.value), (1, 0))

    def test_an_undo_counts_the_manifest_it_kept(self):
        row = self.imaged()
        service = self.canvases(self.manifest_of(row))[0]["images"][0]["resource"][
            "service"
        ]["@id"]
        with (
            mock.patch.object(
                VwAnnotation.objects, "all", return_value=[mock.Mock(canvas=service)]
            ),
            moved_image("removed") as removed,
            moved_image("kept") as kept,
        ):
            self.undo()
        self.assertEqual((removed.value, kept.value), (0, 1))
