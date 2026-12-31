"""The write phase of an analyses campaign: row chunks, then the files, one run.

Usage:
    python manage.py test tests.test_analysis_write_run --settings=ms82_test_settings --noinput
"""

import hashlib
import os
import shutil
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from unittest import mock

import requests
from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth.models import Group, User
from django.core.cache import caches
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.test import TransactionTestCase, override_settings

from arches.app.models.models import (
    CardModel,
    File,
    IIIFManifest,
    Node,
    NodeGroup,
    ResourceInstance,
    TileModel,
    Widget,
)
from arches.app.models.resource import Resource
from arches.app.models.tile import Tile

from manuspectrum import tasks
from manuspectrum.analysis_batches import geometry, manifests, plan, writer
from manuspectrum.measurement_files import intake, staging
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.writer import digest
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from manuspectrum.views import manifest_manager
from tests.test_analysis_manifests import HOST, INFO, PNG, PUBLIC, answer
from tests.test_analysis_plan import (
    FRAME,
    MANIFEST,
    SERVICE,
    export_zone,
    position,
)
from tests.test_analysis_targets import XRF_ITEMS
from tests.test_analysis_writer import WriteCase
from tests.test_measurement_writer import publish_graph

CSV = b"energy,counts\n1,2\n2,3\n"


class WriteRunCase(WriteCase):
    def setUp(self):
        super().setUp()
        self.reads = []
        self.base = len(connection.savepoint_ids)

        def frames_for(services, manifest_url):
            self.reads.append(
                (
                    list(services),
                    manifest_url,
                    len(connection.savepoint_ids) - self.base,
                )
            )
            return {service: FRAME for service in services}

        for patcher in (
            mock.patch.object(geometry, "frames_for", side_effect=frames_for),
            mock.patch.object(Resource, "index", autospec=True),
            mock.patch.object(files_writer, "index_resources_using_singleprocessing"),
        ):
            started = patcher.start()
            self.addCleanup(patcher.stop)
            if patcher.attribute == "index":
                self.index = started
            elif patcher.attribute == "index_resources_using_singleprocessing":
                self.batch = started

    def batched(self):
        """The ids of the resources the bulk indexer was given, call after call."""
        return [
            str(resource.pk)
            for call in self.batch.call_args_list
            for resource in call.args[0]
        ]

    def commit_at_once(self):
        return mock.patch(
            "django.db.transaction.on_commit",
            side_effect=lambda func, using=None, robust=False: func(),
        )

    def started(self, count=12, **cells):
        run = self.writing()
        self.run = run
        self.rows = [
            self.new_row(run, code=f"X{n:02d}", point=f"p{n}", **cells)
            for n in range(1, count + 1)
        ]
        return run

    def drive(self, run=None, **options):
        """Call ``write_run`` until it answers falsy; returns the number of truthy answers."""
        run = run or self.run
        calls = 0
        with self.commit_at_once():
            while writer.write_run(run, **options):
                calls += 1
        run.refresh_from_db()
        return calls

    def states(self, run=None):
        return list(
            AnalysisRow.objects.filter(run=run or self.run)
            .order_by("position")
            .values_list("state", flat=True)
        )

    def failing(self, row):
        """A block in which writing *row* raises, so the writer fails it (``write_failed``)."""
        real = writer._execute

        def execute(run, ctx, found, fresh):
            if found.pk == row.pk:
                raise RuntimeError("boom")
            return real(run, ctx, found, fresh)

        stack = ExitStack()
        stack.enter_context(mock.patch.object(writer, "_execute", execute))
        stack.enter_context(
            self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR")
        )
        return stack

    def analyses_of(self, run=None):
        return [
            row.written["analysis"]
            for row in AnalysisRow.objects.filter(run=run or self.run).order_by(
                "position"
            )
            if row.written.get("analysis")
        ]

    def deposit(
        self, row, name="spectrum.csv", outcome="csv", decision="pending", cause=""
    ):
        raw = CSV + name.encode()
        item = MeasurementItem(
            run=row.run,
            origin="upload",
            source_name=name,
            sha256=hashlib.sha256(raw).hexdigest(),
            size=len(raw),
            outcome=outcome,
            nature="measure",
            state="prepared",
            decision=decision,
            cause=cause,
            display_source="none",
            row=row,
        )
        item.staged_name = f"{item.id}-{staging.bounded_name(name)}"
        item.save()
        staging.store(row.run.id, item.id, raw, staging.bounded_name(name))
        return item

    def file_tiles(self, analysis):
        node = self.nodes[("analysis", "measurement_point_data")]
        return TileModel.objects.filter(
            resourceinstance_id=analysis, nodegroup_id=node.nodegroup_id
        )


class ChunkTests(WriteRunCase):
    def test_twelve_rows_take_three_chunks_then_the_files(self):
        run = self.started()
        item = self.deposit(self.rows[0])
        calls = self.drive()
        self.assertEqual(calls, 3)
        self.assertEqual(self.states(), ["written"] * 12)
        self.assertEqual(run.state, "written")
        analysis = self.row_now(self.rows[0]).written["analysis"]
        self.assertEqual(self.file_tiles(analysis).count(), 1)
        item.refresh_from_db()
        self.assertEqual(
            (item.state, str(item.chosen_analysis_id)), ("written", analysis)
        )

    def test_a_chunk_is_five_rows_by_position(self):
        self.started()
        with self.commit_at_once():
            self.assertTrue(writer.write_run(self.run))
        self.assertEqual(self.states(), ["written"] * 5 + ["ready"] * 7)
        with self.commit_at_once():
            self.assertTrue(writer.write_run(self.run, chunk=2))
        self.assertEqual(self.states(), ["written"] * 7 + ["ready"] * 5)

    def test_the_heartbeat_is_set_at_the_start_and_the_end_of_a_call(self):
        self.started(2)
        with mock.patch.object(writer.intake, "beat") as beat:
            with self.commit_at_once():
                writer.write_run(self.run)
        self.assertEqual(beat.call_count, 2)

    def test_a_run_that_is_not_writing_writes_nothing(self):
        self.started(2)
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="review")
        self.assertFalse(writer.write_run(self.run))
        self.assertEqual(self.states(), ["ready", "ready"])

    def test_a_files_run_never_enters_the_analyses_writer(self):
        run = self.writing()
        MeasurementRun.objects.filter(pk=run.pk).update(kind="files")
        run.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "wrong_kind"):
            writer.write_run(run)

    def test_the_frames_are_read_before_any_transaction_once_per_service(self):
        run = self.writing()
        self.run = run
        self.new_row(run, code="X01", position=position(10, 20))
        self.new_row(run, code="X02", position=position(30, 40))
        self.new_row(
            run, code="X03", position=position(50, 60, image="https://h.example/other")
        )
        self.drive()
        self.assertEqual(self.reads, [([SERVICE], MANIFEST, 0)])
        tiles = TileModel.objects.filter(
            resourceinstance_id=self.analyses_of()[0],
            nodegroup_id=self.nodes[
                ("analysis", "literal_location_of_analysis")
            ].nodegroup_id,
        )
        self.assertEqual(tiles.count(), 1)

    def test_the_image_of_a_component_zone_is_read_with_those_of_the_rows(self):
        run = self.writing(
            components=self.create_component(), component_zones=[export_zone()]
        )
        self.run = run
        self.new_row(run, code="X01", word="lettrine")
        self.drive()
        self.assertEqual(self.reads, [([SERVICE], MANIFEST, 0)])

    def test_no_frame_is_read_for_a_chunk_without_position(self):
        self.started(2)
        self.drive()
        self.assertEqual(self.reads, [])


class BlockedRowTests(WriteRunCase):
    def blocked_run(self):
        run = self.started(2)
        self.blocked = self.new_row(run, code="X90", point="p90", word="lettrine")
        self.deposit(self.blocked, "b.csv")
        return run

    def test_a_row_the_plan_blocks_is_not_attempted_nor_failed(self):
        run = self.blocked_run()
        self.drive()
        self.assertEqual(self.states(), ["written", "written", "ready"])
        self.assertEqual(run.state, "written")
        self.assertEqual(self.row_now(self.blocked).error, "")

    def test_the_files_of_a_blocked_row_stay_out(self):
        self.blocked_run()
        self.drive()
        item = MeasurementItem.objects.get(row=self.blocked)
        self.assertEqual((item.state, item.decision), ("prepared", "pending"))

    def test_a_row_that_stops_being_blocked_is_written_by_the_next_write(self):
        run = self.blocked_run()
        self.drive()
        MeasurementRun.objects.filter(pk=run.pk).update(
            state="writing",
            options={
                **{k: v for k, v in run.options.items() if k != "write_skipped"},
                "components": self.create_component(),
            },
        )
        run.refresh_from_db()
        self.drive(run)
        self.assertEqual(self.states(), ["written"] * 3)


class UserRightsTests(WriteRunCase):
    def leave_group(self):
        self.user.groups.remove(Group.objects.get(name="Resource Editor"))
        caches["user_permission"].clear()

    def assert_all_refused(self, count):
        self.assertEqual(self.states(), ["failed"] * count)
        self.assertEqual(
            set(
                AnalysisRow.objects.filter(run=self.run).values_list("error", flat=True)
            ),
            {"not_editable"},
        )
        self.assertEqual(self.run.state, "written")

    def test_a_group_left_before_the_chunk_writes_no_row(self):
        self.started(7)
        before = ResourceInstance.objects.count()
        self.leave_group()
        self.drive()
        self.assertEqual(ResourceInstance.objects.count(), before)
        self.assert_all_refused(7)

    def test_a_disabled_account_writes_no_row(self):
        self.started(3)
        before = ResourceInstance.objects.count()
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.run.user.refresh_from_db()
        self.drive()
        self.assertEqual(ResourceInstance.objects.count(), before)
        self.assert_all_refused(3)

    def test_the_rows_of_the_first_chunk_stay_when_the_group_is_left_after_it(self):
        self.started(7)
        with self.commit_at_once():
            self.assertTrue(writer.write_run(self.run))
        self.leave_group()
        self.drive()
        self.assertEqual(self.states(), ["written"] * 5 + ["failed"] * 2)
        self.assertEqual(self.run.state, "written")

    def test_the_files_of_the_refused_rows_are_not_written(self):
        self.started(2)
        item = self.deposit(self.rows[0])
        files = File.objects.count()
        self.leave_group()
        self.drive()
        item.refresh_from_db()
        self.assertEqual(item.state, "prepared")
        self.assertEqual(File.objects.count(), files)
        self.assert_all_refused(2)

    def test_the_rights_are_read_once_for_a_chunk(self):
        self.started(5)
        with mock.patch.object(
            files_writer,
            "permission_group_required",
            wraps=files_writer.permission_group_required,
        ) as spy:
            with self.commit_at_once():
                writer.write_run(self.run)
        self.assertEqual(spy.call_count, 1)


class IndexTests(WriteRunCase):
    def test_every_touched_resource_is_indexed_once_at_the_end_of_the_chunk(self):
        self.started(3)
        self.drive()
        indexed = self.batched()
        created = {
            made["id"]
            for row in AnalysisRow.objects.filter(run=self.run)
            for made in row.written["resources"]
        }
        self.assertEqual(sorted(indexed), sorted(created))
        self.assertEqual(len(indexed), len(set(indexed)))
        self.assertEqual(self.index.call_count, 0)

    def test_a_written_row_is_marked_indexed_once_its_resources_are(self):
        self.started(2)
        self.drive()
        self.assertTrue(
            all(
                row.written["indexed"] is True
                for row in AnalysisRow.objects.filter(run=self.run)
            )
        )

    def test_the_records_of_a_chunk_killed_before_its_index_pass_are_indexed_next(self):
        self.started(2)
        with mock.patch.object(
            writer, "index_resources", side_effect=RuntimeError("killed")
        ):
            with self.commit_at_once():
                with self.assertRaises(RuntimeError):
                    writer.write_run(self.run)
        found = AnalysisRow.objects.filter(run=self.run)
        self.assertEqual(self.states(), ["written"] * 2)
        self.assertEqual(self.batch.call_count, 0)
        self.assertFalse(any("indexed" in row.written for row in found))
        self.drive()
        created = {made["id"] for row in found for made in row.written["resources"]}
        self.assertEqual(sorted(self.batched()), sorted(created))
        self.assertTrue(
            all(
                row.written["indexed"] is True
                for row in AnalysisRow.objects.filter(run=self.run)
            )
        )

    def test_a_failed_index_leaves_the_row_unmarked_for_the_next_call(self):
        self.started(1)
        self.batch.side_effect = RuntimeError("elasticsearch is down")
        with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
            with self.commit_at_once():
                writer.write_run(self.run)
        row = AnalysisRow.objects.get(run=self.run)
        self.assertNotIn("indexed", row.written)

    def test_an_index_failure_does_not_fail_the_chunk(self):
        self.started(2)
        self.batch.side_effect = RuntimeError("elasticsearch is down")
        with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
            self.drive()
        self.assertEqual(self.states(), ["written", "written"])
        self.assertEqual(self.run.state, "written")

    def test_a_resource_deleted_before_the_index_pass_is_skipped(self):
        self.started(2)
        real = writer.write_row

        def deleting(run, row_id, ctx, touched):
            result = real(run, row_id, ctx, touched)
            if touched and not hasattr(deleting, "done"):
                deleting.done = True
                ResourceInstance.objects.filter(pk__in=list(touched)[:1]).delete()
            return result

        with mock.patch.object(writer, "write_row", deleting):
            self.drive()
        self.assertEqual(self.states(), ["written", "written"])


class StopAndTimeLimitTests(WriteRunCase):
    def test_a_stop_between_rows_returns_to_review_and_keeps_what_is_written(self):
        self.started(6)
        real = writer.write_row
        seen = []

        def stopping(run, row_id, ctx, touched):
            result = real(run, row_id, ctx, touched)
            seen.append(row_id)
            if len(seen) == 2:
                MeasurementRun.objects.filter(pk=run.pk).update(stop_requested=True)
            return result

        with mock.patch.object(writer, "write_row", stopping):
            with self.commit_at_once():
                answer = writer.write_run(self.run)
        self.run.refresh_from_db()
        self.assertFalse(answer)
        self.assertEqual(self.states(), ["written"] * 2 + ["ready"] * 4)
        self.assertEqual((self.run.state, self.run.stop_requested), ("review", False))
        self.assertEqual(len(self.analyses_of()), 2)

    def test_a_stop_asked_before_the_call_writes_nothing(self):
        self.started(3)
        MeasurementRun.objects.filter(pk=self.run.pk).update(stop_requested=True)
        self.assertFalse(writer.write_run(self.run))
        self.run.refresh_from_db()
        self.assertEqual((self.run.state, self.run.stop_requested), ("review", False))
        self.assertEqual(self.states(), ["ready"] * 3)

    def test_a_stop_asked_after_the_last_row_pauses_and_a_new_write_ends_the_run(self):
        self.started(2)
        item = self.deposit(self.rows[0])
        real = writer.write_row
        seen = []

        def stopping(run, row_id, ctx, touched):
            result = real(run, row_id, ctx, touched)
            seen.append(row_id)
            if len(seen) == 2:
                MeasurementRun.objects.filter(pk=run.pk).update(stop_requested=True)
            return result

        with mock.patch.object(writer, "write_row", stopping):
            with self.commit_at_once():
                writer.write_run(self.run)
        with self.commit_at_once():
            self.assertFalse(writer.write_run(self.run))
        self.run.refresh_from_db()
        self.assertEqual(self.states(), ["written"] * 2)
        self.assertEqual((self.run.state, self.run.stop_requested), ("review", False))
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.drive()
        item.refresh_from_db()
        self.assertEqual(self.states(), ["written"] * 2)
        self.assertEqual(
            (self.run.state, self.run.stop_requested, item.state),
            ("written", False, "written"),
        )

    def test_a_stop_asked_in_the_files_phase_pauses_before_any_file_is_written(self):
        self.started(2)
        item = self.deposit(self.rows[0])
        with self.commit_at_once():
            writer.write_run(self.run)
        self.assertEqual(self.states(), ["written"] * 2)
        MeasurementRun.objects.filter(pk=self.run.pk).update(stop_requested=True)
        with self.commit_at_once():
            self.assertFalse(writer.write_run(self.run))
        self.run.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual((self.run.state, self.run.stop_requested), ("review", False))
        self.assertNotEqual(item.state, "written")

    def test_a_run_stopped_in_the_files_phase_is_finished_by_a_new_write(self):
        self.started(2)
        item = self.deposit(self.rows[0])
        with self.commit_at_once():
            writer.write_run(self.run)
        self.assertEqual(self.states(), ["written"] * 2)
        with mock.patch.object(files_writer, "stop_requested", return_value=True):
            with self.commit_at_once():
                writer.write_run(self.run)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "review")
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.drive()
        item.refresh_from_db()
        self.assertEqual((self.run.state, item.state), ("written", "written"))

    def test_a_row_rolled_back_by_the_time_limit_is_written_by_the_next_chunk(self):
        self.started(5)
        real = writer._execute
        calls = []

        def limited(run, ctx, row, fresh):
            journal = real(run, ctx, row, fresh)
            calls.append(row.pk)
            if len(calls) == 3:
                raise SoftTimeLimitExceeded()
            return journal

        before = ResourceInstance.objects.count()
        with mock.patch.object(writer, "_execute", limited):
            with self.commit_at_once(), self.assertRaises(SoftTimeLimitExceeded):
                writer.write_run(self.run)
        self.assertEqual(
            self.states(), ["written", "written", "ready", "ready", "ready"]
        )
        self.assertEqual(ResourceInstance.objects.count(), before + 2)
        third = self.rows[2]
        self.assertEqual(self.row_now(third).written, {})
        self.assertEqual(len(self.batched()), 2, "the index pass still ran")
        self.drive()
        self.assertEqual(self.states(), ["written"] * 5)
        self.assertEqual(len(set(self.analyses_of())), 5)
        self.assertEqual(ResourceInstance.objects.count(), before + 5)


class FilesPhaseTests(WriteRunCase):
    def test_the_files_of_a_failed_row_are_not_written(self):
        run = self.started(2)
        gone = self.new_row(run, code="X91", point="p91")
        lost = self.deposit(gone, "lost.csv", decision="ready")
        kept = self.deposit(self.rows[0], "kept.csv")
        orphan = MeasurementItem.objects.get(
            pk=self.deposit(self.rows[1], "orphan.csv", decision="ready").pk
        )
        MeasurementItem.objects.filter(pk=orphan.pk).update(row=None)
        stored_before = File.objects.count()
        with self.failing(gone):
            self.drive()
        self.assertEqual(self.row_now(gone).state, "failed")
        lost.refresh_from_db()
        orphan.refresh_from_db()
        kept.refresh_from_db()
        self.assertEqual((lost.state, lost.decision), ("prepared", "pending"))
        self.assertEqual((orphan.state, orphan.decision), ("prepared", "pending"))
        self.assertEqual(kept.state, "written")
        self.assertEqual(File.objects.count() - stored_before, 1)
        self.assertEqual(run.state, "written")

    def test_a_file_of_a_row_that_was_never_ready_stays_out(self):
        run = self.started(1)
        draft = self.row(run, technique="xrf", code="X99")
        AnalysisRow.objects.filter(pk=draft.pk).update(state="draft")
        item = self.deposit(draft, "draft.csv", decision="ready")
        self.drive()
        item.refresh_from_db()
        self.assertEqual((item.state, item.decision), ("prepared", "pending"))

    def test_a_file_set_aside_is_not_handed_to_the_files_phase(self):
        self.started(1)
        aside = self.deposit(self.rows[0], "aside.csv", decision="aside")
        taken = self.deposit(self.rows[0], "taken.csv")
        self.drive()
        aside.refresh_from_db()
        taken.refresh_from_db()
        self.assertEqual((aside.state, aside.decision), ("prepared", "aside"))
        self.assertIsNone(aside.chosen_analysis_id)
        self.assertEqual(taken.state, "written")
        analysis = self.analyses_of()[0]
        names = [
            entry["name"]
            for tile in self.file_tiles(analysis)
            for entry in next(v for v in tile.data.values() if v)
        ]
        self.assertEqual(names, ["taken.csv"])

    def completed(self, **item_fields):
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        self.tile(stored, "analysis_start_date", "2025-11-03")
        run = self.writing()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
        )
        item = self.deposit(row, "held.csv", cause="already_provided")
        MeasurementItem.objects.filter(pk=item.pk).update(
            proposed_analysis_id=stored.pk, **item_fields
        )
        return stored, item

    def test_a_file_the_analysis_already_holds_is_not_written_until_added(self):
        stored, item = self.completed()
        before = self.file_tiles(stored.pk).count()
        self.drive()
        item.refresh_from_db()
        self.assertEqual(
            (item.state, item.decision, item.chosen_analysis_id),
            ("prepared", "pending", None),
        )
        self.assertEqual(self.file_tiles(stored.pk).count(), before)
        self.assertEqual(self.run.state, "written")

    def test_a_file_the_person_decided_to_add_is_written(self):
        stored, item = self.completed(decision="ready")
        before = self.file_tiles(stored.pk).count()
        self.drive()
        item.refresh_from_db()
        self.assertEqual((item.state, item.decision), ("written", "ready"))
        self.assertEqual(self.file_tiles(stored.pk).count(), before + 1)

    def test_the_answer_add_survives_a_row_that_fails_once_and_is_retried(self):
        stored, item = self.completed(decision="ready")
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            options={**self.run.options, "added_files": [str(item.pk)]}
        )
        before = self.file_tiles(stored.pk).count()
        real = writer._write_locked
        calls = []

        def once(*args):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("first write fails")
            return real(*args)

        with mock.patch.object(writer, "_write_locked", once):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.drive()
            self.assertEqual(self.states(), ["failed"])
            item.refresh_from_db()
            self.assertEqual((item.state, item.decision), ("prepared", "pending"))
            AnalysisRow.objects.filter(run=self.run).update(state="ready", error="")
            MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
            self.drive()
        item.refresh_from_db()
        self.assertEqual((item.state, item.decision), ("written", "ready"))
        self.assertEqual(self.file_tiles(stored.pk).count(), before + 1)

    def test_a_file_the_person_did_not_answer_stays_held_after_a_retry(self):
        stored, item = self.completed()
        self.drive()
        self.assertEqual(self.states(), ["written"])
        item.refresh_from_db()
        self.assertEqual((item.state, item.decision), ("prepared", "pending"))

    def test_only_the_readable_outcomes_are_handed_over(self):
        self.started(1)
        raw = self.deposit(self.rows[0], "raw.mca", outcome="raw_only")
        unreadable = self.deposit(self.rows[0], "bad.bin", outcome="unreadable")
        self.drive()
        raw.refresh_from_db()
        unreadable.refresh_from_db()
        self.assertEqual(raw.state, "written")
        self.assertEqual(
            (unreadable.state, unreadable.chosen_analysis_id), ("prepared", None)
        )

    def test_the_hand_over_is_idempotent(self):
        self.started(1)
        item = self.deposit(self.rows[0])
        self.drive()
        before = list(
            MeasurementItem.objects.values_list(
                "pk", "state", "decision", "chosen_analysis_id"
            )
        )
        writer._hand_files(self.run)
        writer._hand_files(self.run)
        self.assertEqual(
            list(
                MeasurementItem.objects.values_list(
                    "pk", "state", "decision", "chosen_analysis_id"
                )
            ),
            before,
        )
        item.refresh_from_db()
        self.assertEqual(item.state, "written")

    def test_a_file_of_a_completed_analysis_goes_to_that_analysis(self):
        run = self.writing()
        self.run = run
        row = self.row(
            run, analysis_id=self.stored.pk, technique="xrf", code="X05", folio="12v"
        )
        item = self.deposit(row)
        self.drive()
        item.refresh_from_db()
        self.assertEqual(item.state, "written")
        self.assertEqual(self.file_tiles(self.stored.pk).count(), 1)

    def test_a_project_run_passes_the_files_writer_checks(self):
        run = self.writing()
        run.project_id = self.p1.pk
        run.save()
        self.run = run
        row = self.new_row(run, code="X01")
        item = self.deposit(row)
        self.drive()
        item.refresh_from_db()
        self.assertEqual((item.state, item.error), ("written", ""))


class NoticeTests(WriteRunCase):
    broken = None

    def message_after(self, language="en"):
        MeasurementRun.objects.filter(pk=self.run.pk).update(language=language)
        self.run.refresh_from_db()
        with mock.patch("arches.app.tasks.notify_completion") as notify:
            with self.failing(self.broken) if self.broken else nullcontext():
                self.drive()
        notify.assert_called_once()
        return notify.call_args.args[0]

    def campaign(self):
        run = self.started(2)
        done = self.row(
            run, analysis_id=self.stored.pk, technique="xrf", code="X05", folio="12v"
        )
        self.broken = self.new_row(run, code="X92", point="p92")
        self.deposit(self.rows[0])
        self.deposit(done, "second.csv")
        self.deposit(self.broken, "lost.csv", decision="ready")
        return run

    def test_the_notice_counts_created_completed_files_and_failed(self):
        self.campaign()
        self.assertEqual(
            self.message_after(),
            "Analysis campaign - created: 2, completed: 1, files: 2, failed: 1.",
        )

    def test_the_notice_is_in_the_language_of_the_run(self):
        self.campaign()
        self.assertEqual(
            self.message_after("fr"),
            "Campagne d'analyses - créées : 2, complétées : 1, fichiers : 2, en échec : 1.",
        )

    def test_a_file_held_back_changes_neither_the_sentence_nor_its_numbers(self):
        self.started(1)
        self.deposit(self.rows[0], "held.csv", cause="already_provided")
        self.assertEqual(
            self.message_after(),
            "Analysis campaign - created: 1, completed: 0, files: 0, failed: 0.",
        )
        self.assertEqual(plan.journal_counts(self.run)["held"], 1)

    def test_a_failed_file_counts_as_failed(self):
        run = self.started(1)
        item = self.deposit(self.rows[0], "big.csv")
        with mock.patch.object(
            files_writer, "_plan", side_effect=files_writer.Refused("too_large")
        ):
            message = self.message_after()
        self.assertEqual(
            message,
            "Analysis campaign - created: 1, completed: 0, files: 0, failed: 1.",
        )
        item.refresh_from_db()
        self.assertEqual(item.state, "failed")


class DispatchTests(WriteRunCase):
    def test_the_task_of_an_analyses_run_in_writing_is_the_analysis_one(self):
        run = self.writing()
        self.assertEqual(intake.task_for(run), intake.ANALYSIS_WRITE_TASK)
        self.assertEqual(intake.ANALYSIS_WRITE_TASK, "manuspectrum.analysis_write")

    def test_the_other_phases_and_kinds_keep_their_task(self):
        run = self.writing()
        MeasurementRun.objects.filter(pk=run.pk).update(state="preparing")
        run.refresh_from_db()
        self.assertEqual(intake.task_for(run), intake.PREPARE_TASK)
        MeasurementRun.objects.filter(pk=run.pk).update(state="undoing")
        run.refresh_from_db()
        self.assertEqual(intake.task_for(run), intake.ANALYSIS_UNDO_TASK)
        MeasurementRun.objects.filter(pk=run.pk).update(state="review")
        run.refresh_from_db()
        self.assertIsNone(intake.task_for(run))
        files = self.writing()
        MeasurementRun.objects.filter(pk=files.pk).update(kind="files")
        files.refresh_from_db()
        self.assertEqual(intake.task_for(files), intake.WRITE_TASK)
        MeasurementRun.objects.filter(pk=files.pk).update(state="undoing")
        files.refresh_from_db()
        self.assertEqual(intake.task_for(files), intake.UNDO_TASK)

    def test_a_ready_row_is_work_for_a_writing_run(self):
        self.started(1)
        self.assertTrue(intake.work_remains(self.run))
        self.drive()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.run.refresh_from_db()
        self.assertFalse(intake.work_remains(self.run))

    def test_a_ready_row_is_not_work_for_a_files_run(self):
        self.started(1)
        MeasurementRun.objects.filter(pk=self.run.pk).update(kind="files")
        self.run.refresh_from_db()
        self.assertFalse(intake.work_remains(self.run))

    def test_a_stalled_analyses_run_is_resent_to_the_analysis_task(self):
        self.started(1)
        stale = intake.timezone.now() - intake.STALL * 2
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            heartbeat_at=stale, updated_at=stale
        )
        self.run.refresh_from_db()
        with mock.patch.object(intake, "send") as send:
            self.assertTrue(intake.resume_if_stalled(self.run))
        send.assert_called_once_with(intake.ANALYSIS_WRITE_TASK, self.run.id)

    def test_the_task_runs_the_analysis_writer_and_chains(self):
        self.started(7)
        with self.commit_at_once(), mock.patch.object(intake, "send") as send:
            tasks.analysis_write_task(str(self.run.id))
        send.assert_called_once_with(intake.ANALYSIS_WRITE_TASK, self.run.id)
        self.assertEqual(self.states(), ["written"] * 5 + ["ready"] * 2)
        self.assertEqual(tasks.analysis_write_task.name, "manuspectrum.analysis_write")
        write = tasks.measurement_write_task
        for attribute in (
            "acks_late",
            "reject_on_worker_lost",
            "soft_time_limit",
            "time_limit",
        ):
            self.assertEqual(
                getattr(tasks.analysis_write_task, attribute), getattr(write, attribute)
            )


class TwoWorkersTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        WriteRunCase.setUpTestData()
        self.case = WriteRunCase("setUp")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_a_row_is_written_once_when_the_chunk_runs_twice(self):
        case = self.case
        run = case.started(12)
        analyses = ResourceInstance.objects.filter(graph=case.graphs["analysis"])
        before = analyses.count()
        meeting = threading.Barrier(2)
        real = writer.write_row

        def together(run, row_id, ctx, touched):
            try:
                result = real(run, row_id, ctx, touched)
            finally:
                try:
                    meeting.wait(timeout=0.5)
                except threading.BrokenBarrierError:
                    pass
            return result

        def go(index):
            try:
                while writer.write_run(run):
                    pass
            finally:
                connection.close()

        with mock.patch.object(writer, "write_row", together):
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(go, range(2)))
        self.assertEqual(analyses.count() - before, 12)
        self.assertEqual(case.states(), ["written"] * 12)
        journals = [r.written for r in AnalysisRow.objects.filter(run=run)]
        self.assertEqual(len({j["analysis"] for j in journals}), 12)
        identifiers = [j["spot"]["identifier"] for j in journals]
        self.assertEqual(len(set(identifiers)), 12, identifiers)
        run.refresh_from_db()
        self.assertEqual(run.state, "written")


class OneDocumentTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        WriteRunCase.setUpTestData()
        self.case = WriteRunCase("setUp")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_two_campaigns_on_one_document_write_one_chunk_at_a_time(self):
        case = self.case
        first = case.started(1)
        second = case.writing()
        case.new_row(second, code="Y01", point="q9")
        inside, release = threading.Event(), threading.Event()
        real = writer.write_row

        def holding(run, row_id, ctx, touched):
            if run.pk == first.pk:
                inside.set()
                release.wait(10)
            return real(run, row_id, ctx, touched)

        def go_first():
            try:
                while writer.write_run(first):
                    pass
            finally:
                connection.close()

        with mock.patch.object(writer, "write_row", holding):
            with ThreadPoolExecutor(max_workers=1) as pool:
                running = pool.submit(go_first)
                self.assertTrue(inside.wait(10))
                self.assertEqual(writer.write_run(second), intake.WAIT)
                release.set()
                running.result()
            while writer.write_run(second):
                pass
        identifiers = [
            row.written["spot"]["identifier"]
            for row in AnalysisRow.objects.filter(run__in=[first, second])
        ]
        self.assertEqual(len(identifiers), 2)
        self.assertEqual(len(set(identifiers)), 2, identifiers)
        self.assertEqual(
            {r.state for r in AnalysisRow.objects.filter(run__in=[first, second])},
            {"written"},
        )


class ImagesPhaseCase(WriteRunCase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(
            MEDIA_ROOT=self.media,
            PUBLIC_SERVER_ADDRESS=PUBLIC,
            ALLOWED_HOSTS=[HOST],
            SECURE_PROXY_SSL_HEADER=None,
        )
        override.enable()
        self.addCleanup(override.disable)
        patcher = mock.patch.object(
            manifest_manager.requests, "get", return_value=answer(INFO)
        )
        self.get = patcher.start()
        self.addCleanup(patcher.stop)
        self.files_before = File.objects.count()
        Widget.objects.get_or_create(
            name="manifest-widget",
            defaults={
                "component": "views/components/widgets/manifest-widget",
                "datatype": "manifest",
                "defaultconfig": {},
            },
        )

    def imaging(self, run, *names, **cells):
        """A ready imaging row holding one staged image per name."""
        row = self.new_row(run, **cells)
        AnalysisRow.objects.filter(pk=row.pk).update(kind="imaging")
        row.refresh_from_db()
        for name in names:
            item_id = uuid.uuid4()
            MeasurementItem.objects.create(
                id=item_id,
                run=run,
                origin="upload",
                source_name=name,
                sha256=item_id.hex * 2,
                size=len(PNG),
                staged_name=staging.store(run.id, item_id, PNG, name),
                nature="image",
                state="prepared",
                outcome="not_measure",
                decision="aside",
                row=row,
            )
        return row

    def manifest_of(self, row):
        journal = self.row_now(row).written["manifest"]
        return IIIFManifest.objects.get(globalid=journal["globalid"])

    def canvases(self, manifest):
        return manifest.manifest["sequences"][0]["canvases"]

    def uploaded(self):
        folder = os.path.join(self.media, "uploadedfiles")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def with_layers(self, count=2):
        """Make ``Tile.save`` of a manifest tile leave *count* layer tiles under it, as the imaging-layers function does."""
        real = writer.save_tile
        group = str(self.nodes[("analysis", "chemical_imaging_manifest")].nodegroup_id)
        layer = self.nodes[("analysis", "imaging_layer_canvas")]

        def saving(tile, tx, user, edit_type, trusted=False):
            found = real(tile, tx, user, edit_type, trusted=trusted)
            if str(tile.nodegroup_id) == group and edit_type == "tile create":
                for n in range(count):
                    TileModel.objects.create(
                        resourceinstance_id=tile.resourceinstance_id,
                        nodegroup_id=layer.nodegroup_id,
                        parenttile_id=tile.tileid,
                        data={str(layer.nodeid): f"canvas-{n}"},
                    )
            return found

        patcher = mock.patch.object(writer, "save_tile", saving)
        patcher.start()
        self.addCleanup(patcher.stop)


class ImagesWriteTests(ImagesPhaseCase):
    def test_each_imaging_analysis_gets_one_manifest_of_its_images_and_the_tile_that_names_it(
        self,
    ):
        run = self.writing()
        first = self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        second = self.imaging(run, "X06-1 Cu K.png", point="b")
        self.drive(run)
        self.assertEqual(IIIFManifest.objects.count(), 2)
        self.assertEqual(self.states(run), ["written", "written"])
        for row, labels in (
            (first, ["X05-2 Ca K", "X05-2 Fe K"]),
            (second, ["X06-1 Cu K"]),
        ):
            found = self.row_now(row)
            manifest = self.manifest_of(row)
            self.assertEqual(manifest.transactionid, run.transaction_id)
            self.assertEqual([c["label"] for c in self.canvases(manifest)], labels)
            self.assertEqual(found.error, "")
            (tile,) = self.tiles_of(
                found.written["analysis"], "chemical_imaging_manifest"
            )
            node = self.nodes[("analysis", "chemical_imaging_manifest")]
            self.assertEqual(
                tile.data[str(node.nodeid)], f"/manifest/{manifest.globalid}"
            )
            journal = found.written["manifest"]
            self.assertTrue(journal["done"])
            self.assertEqual(len(journal["files"]), len(labels))
            self.assertEqual(len(journal["items"]), len(labels))
            self.assertEqual(journal["todo"], [])
            self.assertIn(
                {
                    "id": str(tile.tileid),
                    "resource": found.written["analysis"],
                    "role": "imaging",
                },
                found.written["tiles"],
            )
            self.assertEqual(
                found.written["digests"][str(tile.tileid)],
                files_writer.digest(tile.data),
            )

    def test_the_images_come_after_every_row_and_before_the_files(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        self.new_row(run, code="X09", point="z")
        self.deposit(row)
        seen = []
        real = files_writer.write_run

        def files(found, chunk=None):
            seen.append((self.states(run), IIIFManifest.objects.count()))
            return real(found, chunk=chunk)

        with mock.patch.object(files_writer, "write_run", files):
            self.drive(run)
        self.assertEqual(seen[0], (["written", "written"], 1))

    def test_the_layer_tiles_are_journalled_with_their_digests_and_not_doubled(self):
        self.with_layers(2)
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        self.drive(run)
        found = self.row_now(row)
        layers = [t for t in found.written["tiles"] if t["role"] == "layer"]
        self.assertEqual(len(layers), 2)
        ids = [t["id"] for t in found.written["tiles"]]
        self.assertEqual(len(ids), len(set(ids)))
        for tile in layers:
            data = TileModel.objects.get(pk=tile["id"]).data
            self.assertEqual(
                found.written["digests"][tile["id"]], files_writer.digest(data)
            )
            self.assertEqual(tile["resource"], found.written["analysis"])

    def test_a_row_without_image_and_a_point_row_make_no_manifest(self):
        run = self.writing()
        self.imaging(run, point="a")
        point = self.new_row(run, code="X09", point="z")
        MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="close-up.jpg",
            sha256="c" * 64,
            size=1,
            nature="image",
            state="prepared",
            row=point,
        )
        self.drive(run)
        self.assertFalse(IIIFManifest.objects.exists())
        self.assertEqual(self.get.call_count, 0)

    def test_an_analysis_that_already_holds_a_manifest_gets_no_second_one(self):
        held = IIIFManifest.objects.create(
            label="held", url=f"/manifest/{uuid.uuid4()}", manifest={}
        )
        self.tile(
            self.stored, "chemical_imaging_manifest", f"/manifest/{held.globalid}"
        )
        run = self.writing()
        self.imaging(run, "X05-2 Ca K.tif", analysis_id=self.stored.pk)
        self.drive(run)
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(self.get.call_count, 0)

    def test_the_imaged_analysis_is_indexed_again_after_its_tile(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        self.drive(run)
        analysis = self.row_now(row).written["analysis"]
        self.assertIn("indexed", self.row_now(row).written)
        self.assertIn(analysis, self.batched()[1:])

    def test_the_run_is_work_while_an_image_is_waiting(self):
        run = self.writing()
        self.imaging(run, "X05-2 Ca K.tif", point="a")
        with self.commit_at_once():
            self.assertTrue(writer.write_run(run))
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        run.refresh_from_db()
        self.assertEqual(self.states(run), ["written"])
        self.assertTrue(intake.work_remains(run))
        self.drive(run)
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        run.refresh_from_db()
        self.assertFalse(intake.work_remains(run))


class ImagesInterruptedTests(ImagesPhaseCase):
    def test_a_chunk_killed_after_the_view_call_and_replayed_makes_no_second_manifest_and_removes_the_leftover(
        self,
    ):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        real = manifests.create
        killed = []

        def killing(*args, **kwargs):
            found = real(*args, **kwargs)
            if not killed:
                killed.append(found.globalid)
                raise SoftTimeLimitExceeded()
            return found

        with mock.patch.object(manifests, "create", killing):
            with self.commit_at_once(), self.assertRaises(SoftTimeLimitExceeded):
                while writer.write_run(run):
                    pass
            self.assertEqual(IIIFManifest.objects.count(), 1)
            self.drive(run)
        self.assertEqual(IIIFManifest.objects.count(), 1)
        manifest = self.manifest_of(row)
        self.assertNotEqual(manifest.globalid, killed[0])
        self.assertEqual(len(self.canvases(manifest)), 1)
        self.assertEqual(File.objects.count(), self.files_before + 1)
        self.assertEqual(len(self.uploaded()), 1)

    def test_a_chunk_killed_after_an_added_image_rebuilds_the_row_without_orphan(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        real = manifests.add
        killed = []

        def killing(*args, **kwargs):
            found = real(*args, **kwargs)
            if not killed:
                killed.append(1)
                raise SoftTimeLimitExceeded()
            return found

        with mock.patch.object(manifests, "add", killing):
            with self.commit_at_once(), self.assertRaises(SoftTimeLimitExceeded):
                while writer.write_run(run):
                    pass
            self.drive(run)
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(File.objects.count(), self.files_before + 2)
        self.assertEqual(len(self.canvases(self.manifest_of(row))), 2)
        self.assertTrue(self.row_now(row).written["manifest"]["done"])

    def test_the_soft_time_limit_inside_the_view_call_is_a_pause_not_a_failure(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        self.get.side_effect = SoftTimeLimitExceeded()
        with self.commit_at_once(), self.assertRaises(SoftTimeLimitExceeded):
            while writer.write_run(run):
                pass
        found = self.row_now(row)
        self.assertEqual((found.state, found.error), ("written", ""))
        self.assertEqual(len(found.written["manifest"]["todo"]), 2)
        self.assertNotIn("inflight", found.written["manifest"])
        self.assertEqual(File.objects.count(), self.files_before)
        self.assertEqual(self.uploaded(), [])
        self.get.side_effect = None
        self.get.return_value = answer(INFO)
        self.drive(run)
        self.assertEqual(self.row_now(row).error, "")
        self.assertEqual(len(self.canvases(self.manifest_of(row))), 2)

    def test_a_call_killed_in_the_view_leaves_a_file_the_next_chunk_removes(self):
        class Killed(BaseException):
            pass

        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        self.get.side_effect = Killed()
        with self.commit_at_once(), self.assertRaises(Killed):
            while writer.write_run(run):
                pass
        orphan = File.objects.get(tile__isnull=True, path__endswith="X05-2_Ca_K.tif")
        self.assertEqual(
            self.row_now(row).written["manifest"]["inflight"], "X05-2_Ca_K.tif"
        )
        self.get.side_effect = None
        self.get.return_value = answer(INFO)
        self.drive(run)
        self.assertFalse(File.objects.filter(pk=orphan.pk).exists())
        self.assertEqual(File.objects.count(), self.files_before + 1)
        self.assertEqual(self.uploaded(), ["X05-2_Ca_K.tif"])
        self.assertNotIn("inflight", self.row_now(row).written["manifest"])

    def test_a_reset_removes_the_file_a_killed_call_left_and_forgets_its_name(self):
        class Killed(BaseException):
            pass

        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        self.get.side_effect = Killed()
        with self.commit_at_once(), self.assertRaises(Killed):
            while writer.write_run(run):
                pass
        orphan = File.objects.get(tile__isnull=True, path__endswith="X05-2_Ca_K.tif")
        self.assertEqual(self.uploaded(), ["X05-2_Ca_K.tif"])

        with self.commit_at_once():
            writer._reset_manifest(run, self.row_now(row))

        self.assertFalse(File.objects.filter(pk=orphan.pk).exists())
        self.assertEqual(self.uploaded(), [])
        self.assertNotIn("inflight", self.row_now(row).written["manifest"])

    def test_a_stop_between_two_images_resumes_with_the_same_manifest(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        real = manifests.create
        made = []

        def stopping(*args, **kwargs):
            found = real(*args, **kwargs)
            made.append(found.globalid)
            MeasurementRun.objects.filter(pk=run.pk).update(stop_requested=True)
            return found

        with mock.patch.object(manifests, "create", stopping):
            with self.commit_at_once():
                while writer.write_run(run):
                    pass
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(
            self.row_now(row).written["manifest"]["globalid"], str(made[0])
        )
        self.assertFalse(self.row_now(row).written["manifest"]["done"])
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        self.drive(run)
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(str(self.manifest_of(row).globalid), str(made[0]))
        self.assertEqual(len(self.canvases(self.manifest_of(row))), 2)
        self.assertTrue(self.row_now(row).written["manifest"]["done"])


class ImagesFailureTests(ImagesPhaseCase):
    def test_a_failed_image_removes_the_partial_manifest_and_keeps_the_analysis(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        self.get.side_effect = [answer(INFO), requests.ConnectionError("down")]
        self.drive(run)
        found = self.row_now(row)
        self.assertEqual((found.state, found.error), ("written", "image_service"))
        self.assertTrue(
            ResourceInstance.objects.filter(pk=found.written["analysis"]).exists()
        )
        self.assertFalse(IIIFManifest.objects.exists())
        self.assertEqual(File.objects.count(), self.files_before)
        self.assertEqual(self.uploaded(), [])
        self.assertEqual(
            self.tiles_of(found.written["analysis"], "chemical_imaging_manifest"), []
        )
        self.assertEqual(run.state, "written")
        self.assertEqual(plan.journal_counts(run)["failed"], 1)

    def test_a_retry_puts_the_row_back_and_publishes_the_images(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        self.get.side_effect = requests.ConnectionError("down")
        self.drive(run)
        self.assertEqual(self.row_now(row).error, "image_service")
        self.get.side_effect = None
        self.get.return_value = answer(INFO)
        self.assertEqual(writer.reset_image_failures(run), 1)
        self.assertEqual(writer.reset_image_failures(run), 0)
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        self.drive(run)
        found = self.row_now(row)
        self.assertEqual(found.error, "")
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertTrue(found.written["manifest"]["done"])
        self.assertEqual(
            len(self.tiles_of(found.written["analysis"], "chemical_imaging_manifest")),
            1,
        )

    def test_a_user_who_left_the_groups_between_rows_and_images_publishes_nothing(self):
        run = self.writing()
        row = self.imaging(run, "X05-2 Ca K.tif", point="a")
        real = manifests.create

        def leaving(*args, **kwargs):
            self.user.groups.clear()
            return real(*args, **kwargs)

        with mock.patch.object(manifests, "create", leaving):
            self.drive(run)
        found = self.row_now(row)
        self.assertEqual(found.error, "not_permitted")
        self.assertFalse(IIIFManifest.objects.exists())
        self.assertEqual(File.objects.count(), self.files_before)


class ImagesScaleTests(ImagesPhaseCase):
    def steps(self, rows):
        """The SQL count of each call of ``write_run`` after the rows, for *rows* imaging rows of three images."""
        run = self.writing()
        for n in range(rows):
            self.imaging(
                run, f"a{n} Ca K.tif", f"a{n} Fe K.tif", f"a{n} Cu K.tif", point=f"p{n}"
            )
        with self.commit_at_once():
            while self.states(run).count("ready"):
                writer.write_run(run)
            counts = []
            while True:
                with CaptureQueriesContext(connection) as captured:
                    more = writer.write_run(run)
                counts.append(len(captured))
                if not more:
                    return counts

    def test_the_sql_of_an_image_does_not_grow_with_the_rows_of_the_run(self):
        self.steps(1)
        small, large = self.steps(2), self.steps(8)
        self.assertEqual(small[:3], large[:3])
        self.assertEqual(large[3:6], small[3:6])
        self.assertEqual(large[-4:-1], small[-4:-1])


class DataResourceWriteCase(WriteRunCase):
    """The files of a campaign row hang under a ``Data resource`` parent that holds a Filename and a Format."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        group = NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="1")
        Node.objects.create(
            nodeid=group.pk,
            graph=cls.graphs["analysis"],
            nodegroup=group,
            name="data_resource",
            alias="data_resource",
            datatype="semantic",
            istopnode=False,
        )
        Node.objects.filter(pk=cls.nodes[("analysis", "filename")].pk).update(
            nodegroup_id=group.pk
        )
        cls.data_nodes = {
            "filename": cls.nodes[("analysis", "filename")],
            "format_mime_type_": Node.objects.create(
                nodeid=uuid.uuid4(),
                graph=cls.graphs["analysis"],
                nodegroup=group,
                name="Format",
                alias="format_mime_type_",
                datatype="non-localized-string",
                istopnode=False,
            ),
        }
        CardModel.objects.create(
            cardid=uuid.uuid4(),
            name="data_resource",
            graph=cls.graphs["analysis"],
            nodegroup=group,
            active=True,
            visible=True,
        )
        NodeGroup.objects.filter(
            pk=cls.nodes[("analysis", "measurement_point_data")].nodegroup_id
        ).update(parentnodegroup_id=group.pk)
        publish_graph(cls.graphs["analysis"])
        cls.parent_group = group

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)


class DataResourceNamesTests(DataResourceWriteCase):
    def test_the_originals_of_a_row_name_the_data_resource_of_its_analysis(self):
        self.started(1)
        self.deposit(self.rows[0], "first.csv")
        self.deposit(self.rows[0], "second.mca", outcome="raw_only")
        self.drive()
        analysis = self.analyses_of()[0]
        (parent,) = TileModel.objects.filter(
            resourceinstance_id=analysis, nodegroup_id=self.parent_group.pk
        )
        self.assertEqual(
            parent.data[str(self.data_nodes["filename"].pk)],
            "first.csv; second.mca",
        )
        self.assertEqual(
            parent.data[str(self.data_nodes["format_mime_type_"].pk)],
            "text/csv; application/octet-stream",
        )


class MicroViewWriteCase(WriteRunCase):
    """The macro/micro views of a point row: its attached images stored in the micro-imaging card, two cards deep."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        group = NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="1")
        cls.wrapper = Node.objects.create(
            nodeid=uuid.uuid4(),
            graph=cls.graphs["analysis"],
            nodegroup=group,
            name="imagery",
            alias="imagery",
            datatype="string",
            istopnode=False,
        )
        CardModel.objects.create(
            cardid=uuid.uuid4(),
            name="imagery",
            graph=cls.graphs["analysis"],
            nodegroup=group,
            active=True,
            visible=True,
        )
        NodeGroup.objects.filter(
            pk=cls.nodes[("analysis", "micro_macro_imaging")].nodegroup_id
        ).update(parentnodegroup_id=group.pk)
        publish_graph(cls.graphs["analysis"])

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media)
        override.enable()
        self.addCleanup(override.disable)
        self.files_before = File.objects.count()

    def view(self, row, name, data):
        item_id = uuid.uuid4()
        return MeasurementItem.objects.create(
            id=item_id,
            run=row.run,
            origin="upload",
            source_name=name,
            sha256=item_id.hex * 2,
            size=len(data),
            staged_name=staging.store(row.run.id, item_id, data, name),
            nature="image",
            state="prepared",
            outcome="not_measure",
            decision="aside",
            row=row,
        )

    def uploaded(self):
        folder = os.path.join(self.media, "uploadedfiles")
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def micro_tiles(self, analysis):
        return list(self.tiles_of(analysis, "micro_macro_imaging"))

    def written(self, row):
        return self.row_now(row).written


class MicroViewTests(MicroViewWriteCase):
    JPEG = b"\xff\xd8\xff\xe0jpeg-bytes"
    PNGBYTES = PNG

    def write_two_views(self, bulk):
        run = self.writing()
        self.run = run
        row = self.new_row(run)
        first = self.view(row, "S1_f12v_X03_loupe.jpg", self.JPEG)
        second = self.view(row, "S1_f12v_X03_wide.png", self.PNGBYTES)
        with override_settings(ANALYSIS_BATCH_BULK_WRITE=bulk):
            self.drive(run)
        self.assertEqual(self.states(run), ["written"])
        return row, first, second

    def check_views(self, row, first, second):
        written = self.written(row)
        (tile,) = self.micro_tiles(written["analysis"])
        node = str(self.nodes[("analysis", "micro_macro_imaging")].nodeid)
        entries = tile.data[node]
        self.assertEqual(
            [e["name"] for e in entries], [first.source_name, second.source_name]
        )
        stored = [File.objects.get(pk=e["file_id"]) for e in entries]
        self.assertEqual([f.path.read() for f in stored], [self.JPEG, self.PNGBYTES])
        self.assertEqual(
            [e["url"] for e in entries], [f"/files/{e['file_id']}" for e in entries]
        )
        self.assertEqual(entries[0]["type"], "image/jpeg")
        self.assertEqual(sorted(written["files"]), sorted(str(f.pk) for f in stored))
        self.assertEqual(
            [t for t in written["tiles"] if t["id"] == str(tile.pk)],
            [
                {
                    "id": str(tile.pk),
                    "resource": written["analysis"],
                    "role": "micro",
                }
            ],
        )
        self.assertEqual(written["digests"][str(tile.pk)], digest(tile.data))
        (wrapper,) = TileModel.objects.filter(
            resourceinstance_id=written["analysis"],
            nodegroup_id=self.wrapper.nodegroup_id,
        )
        self.assertEqual(str(tile.parenttile_id), str(wrapper.pk))

    def test_the_views_of_a_new_analysis_are_one_micro_tile_with_tile_save(self):
        self.check_views(*self.write_two_views(bulk=False))

    def test_the_views_of_a_new_analysis_are_one_micro_tile_with_the_bulk_switch_on(
        self,
    ):
        self.check_views(*self.write_two_views(bulk=True))

    def test_a_file_tile_never_goes_in_bulk(self):
        saved = []
        real = Tile.save

        def save(tile, **kwargs):
            saved.append(str(tile.nodegroup_id))
            return real(tile, **kwargs)

        with mock.patch.object(Tile, "save", autospec=True, side_effect=save):
            self.write_two_views(bulk=True)
        self.assertIn(
            str(self.nodes[("analysis", "micro_macro_imaging")].nodegroup_id), saved
        )

    def test_an_isolated_photo_of_its_own_is_a_micro_view_and_no_manifest(self):
        run = self.writing(techniques={"macro_micro": XRF_ITEMS[0]})
        self.run = run
        row = self.new_row(run, technique="macro_micro", code="loupe")
        AnalysisRow.objects.filter(pk=row.pk).update(kind="imaging")
        row.refresh_from_db()
        self.view(row, "Loupe_f3r.jpg", self.JPEG)
        self.drive(run)
        self.assertEqual(self.states(run), ["written"])
        written = self.written(row)
        self.assertNotIn("manifest", written)
        (tile,) = self.micro_tiles(written["analysis"])
        self.assertEqual(
            len(tile.data[str(self.nodes[("analysis", "micro_macro_imaging")].nodeid)]),
            1,
        )
        self.assertEqual(
            self.tiles_of(written["analysis"], "chemical_imaging_manifest"), []
        )
        self.assertFalse(IIIFManifest.objects.exists())

    def test_the_views_are_added_to_a_stored_analysis(self):
        stored = self.new_resource("analysis", "X07 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        run = self.writing()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X07",
            folio="12v",
            date="2026-02-12",
        )
        self.view(row, "S1_f12v_X07_loupe.jpg", self.JPEG)
        self.drive(run)
        self.assertEqual(self.states(run), ["written"])
        (tile,) = self.micro_tiles(str(stored.pk))
        self.assertEqual(len(self.written(row)["files"]), 1)
        self.assertEqual(self.written(row)["action"], "complete")

    def test_a_row_without_view_stores_no_file(self):
        run = self.writing()
        self.run = run
        row = self.new_row(run)
        self.drive(run)
        self.assertNotIn("files", self.written(row))
        self.assertEqual(File.objects.count(), self.files_before)

    def test_a_failed_write_leaves_no_file_and_no_bytes(self):
        run = self.writing()
        self.run = run
        row = self.new_row(run)
        self.view(row, "S1_f12v_X03_loupe.jpg", self.JPEG)
        self.view(row, "S1_f12v_X03_wide.png", self.PNGBYTES)
        micro = str(self.nodes[("analysis", "micro_macro_imaging")].nodegroup_id)
        real = writer._persist

        def persist(run, tile, edit_type):
            if str(tile.nodegroup_id) == micro:
                raise RuntimeError("boom")
            return real(run, tile, edit_type)

        with (
            mock.patch.object(writer, "_persist", persist),
            self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"),
        ):
            self.drive(run)
        found = AnalysisRow.objects.get(pk=row.pk)
        self.assertEqual((found.state, found.error), ("failed", "write_failed"))
        self.assertEqual(File.objects.count(), self.files_before)
        self.assertEqual(self.uploaded(), [])

    def test_a_staged_image_that_is_gone_fails_the_row_and_leaves_nothing(self):
        run = self.writing()
        self.run = run
        row = self.new_row(run)
        self.view(row, "S1_f12v_X03_loupe.jpg", self.JPEG)
        gone = self.view(row, "S1_f12v_X03_wide.png", self.PNGBYTES)
        staging.remove_item(run.id, gone.id)
        self.drive(run)
        found = AnalysisRow.objects.get(pk=row.pk)
        self.assertEqual((found.state, found.error), ("failed", "write_failed"))
        self.assertEqual(File.objects.count(), self.files_before)
        self.assertEqual(self.uploaded(), [])
