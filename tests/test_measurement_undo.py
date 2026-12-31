import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import caches
from django.utils import timezone

from arches.app.models.models import (
    EditLog,
    File,
    NodeGroup,
    ResourceInstance,
    TileModel,
)
from arches.app.utils.permission_backend import assign_perm

from manuspectrum.constants.xy_presets import DATA_FILE_NODE_ID, DATA_FILE_NODEGROUP_ID
from manuspectrum import tasks
from manuspectrum.measurement_files import intake, staging, undo, writer
from manuspectrum.models import MeasurementDecision, MeasurementItem, MeasurementRun
from manuspectrum.tasks import measurement_undo_task
from tests.test_measurement_writer import WriterCase


class UndoCase(WriterCase):
    def written(self, *items_args, **kwargs):
        """Write the items made so far, then put the run in ``undoing``."""
        self.write()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()

    def undo(self, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            while undo.undo_run(self.run, **kwargs):
                pass
        self.run.refresh_from_db()

    def snapshot(self, **labels):
        """The run's catalogue snapshot names the analyses *labels* (``{pk: name}``)."""
        cards = [SimpleNamespace(id=str(pk), name=name) for pk, name in labels.items()]
        patcher = mock.patch.object(
            undo.prepare, "load_snapshot", return_value=(cards, "")
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def file_rows(self):
        return set(File.objects.values_list("pk", flat=True))

    def edit_csv(self, analysis):
        tile = next(
            t
            for t in self.tiles(analysis)
            if t.data[DATA_FILE_NODE_ID][0]["name"].endswith(".csv")
        )
        data = dict(tile.data)
        data[DATA_FILE_NODE_ID] = [dict(data[DATA_FILE_NODE_ID][0], title="edited")]
        TileModel.objects.filter(pk=tile.pk).update(data=data)
        return tile


class RemovesOnlyAdditionsTests(UndoCase):
    def test_the_additions_go_and_what_existed_stays(self):
        keep = self.stored_file(self.target, "old.mca", b"old raw")
        before_tiles = set(
            TileModel.objects.filter(resourceinstance=self.target).values_list(
                "pk", flat=True
            )
        )
        before_files = self.file_rows()
        item = self.make_item(self.target)
        self.written()
        self.assertEqual(len(self.tiles(self.target, self.parent_group.pk)), 1)
        self.assertEqual(len(self.uploaded_names()), 3)
        self.undo()
        self.assertEqual(
            set(
                TileModel.objects.filter(resourceinstance=self.target).values_list(
                    "pk", flat=True
                )
            ),
            before_tiles,
        )
        self.assertEqual(self.file_rows(), before_files)
        self.assertEqual(File.objects.get(pk=keep).path.read(), b"old raw")
        self.assertEqual(len(self.uploaded_names()), 1)
        self.assertEqual(self.fresh(item).state, "removed")
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(
            staging.run_dir(self.run.id).exists()
            and any(staging.run_dir(self.run.id).iterdir())
        )

    def test_a_tile_edited_since_is_kept_with_its_files_and_reported(self):
        self.snapshot(**{str(self.target.pk): "Target"})
        item = self.make_item(self.target)
        self.written()
        self.edit_csv(self.target)
        files = self.file_rows()
        self.undo()
        self.assertEqual(len(self.tiles(self.target)), 2)
        self.assertEqual(self.file_rows(), files)
        self.assertEqual(len(self.uploaded_names()), 2)
        self.assertEqual(self.fresh(item).state, "kept")
        report = undo.report(self.run)
        self.assertEqual(report["removed"], 0)
        self.assertEqual(
            report["kept_modified"],
            [
                {
                    "item": str(item.id),
                    "name": item.source_name,
                    "analysis": str(self.target.pk),
                    "label": "Target",
                }
            ],
        )

    def test_the_kept_item_does_not_stop_the_others(self):
        kept = self.make_item(self.target, "A.mca")
        gone = self.make_item(self.new_analysis("Other"), "B.mca")
        self.written()
        self.edit_csv(self.target)
        self.undo()
        self.assertEqual(
            (self.fresh(kept).state, self.fresh(gone).state), ("kept", "removed")
        )

    def test_a_tile_removed_since_is_already_gone(self):
        item = self.make_item(self.target)
        self.written()
        TileModel.objects.filter(
            resourceinstance=self.target, nodegroup_id=DATA_FILE_NODEGROUP_ID
        ).delete()
        self.undo()
        self.assertEqual(self.fresh(item).state, "removed")
        report = undo.report(self.run)
        self.assertEqual((report["removed"], report["already_gone"]), (0, 1))

    def test_a_created_parent_stays_while_a_child_is_left(self):
        self.make_item(self.target, "A.mca")
        self.written()
        parent = self.tiles(self.target, self.parent_group.pk)[0]
        TileModel.objects.create(
            resourceinstance=self.target,
            nodegroup_id=DATA_FILE_NODEGROUP_ID,
            parenttile=parent,
            data={DATA_FILE_NODE_ID: []},
        )
        self.undo()
        self.assertEqual(self.tiles(self.target, self.parent_group.pk), [parent])
        self.assertEqual(len(self.tiles(self.target)), 1)

    def test_a_created_parent_goes_once_its_last_item_does(self):
        self.make_item(self.target, "A.mca")
        self.make_item(self.target, "B.mca")
        self.written()
        self.undo(chunk=1)
        self.assertEqual(self.tiles(self.target, self.parent_group.pk), [])
        self.assertEqual(self.tiles(self.target), [])

    def test_an_existing_parent_is_never_deleted(self):
        parent = TileModel.objects.create(
            resourceinstance=self.target,
            nodegroup=self.parent_group,
            data={str(self.parent_group.pk): None},
        )
        self.make_item(self.target)
        self.written()
        self.undo()
        self.assertEqual(self.tiles(self.target, self.parent_group.pk), [parent])
        self.assertEqual(self.tiles(self.target), [])

    def test_an_item_that_wrote_nothing_is_removed_without_touching_anything(self):
        self.stored_file(self.target, "have.mca", b"present")
        item = self.make_item(
            self.target, "x.mca", raw=b"present", outcome="raw_only", reason="kept_raw"
        )
        self.written()
        before = self.file_rows()
        self.undo()
        self.assertEqual(self.fresh(item).state, "removed")
        self.assertEqual(self.file_rows(), before)
        self.assertEqual(len(self.tiles(self.target)), 1)

    def test_the_lab_csv_of_a_pair_follows_its_raw_item(self):
        raw = self.make_item(
            self.target, "A.mca", outcome="unreadable", csv=None, lone=True
        )
        lab = self.make_item(
            self.target, "A.csv", outcome="csv", lone=True, raw=b"x,y\n1,2\n"
        )
        MeasurementItem.objects.filter(pk=raw.pk).update(paired_item=lab)
        MeasurementItem.objects.filter(pk=lab.pk).update(paired_item=raw)
        self.written()
        self.undo()
        self.assertEqual(
            (self.fresh(raw).state, self.fresh(lab).state), ("removed", "removed")
        )
        self.assertEqual(self.tiles(self.target), [])


class DataResourceUndoTests(UndoCase):
    def node(self, alias):
        return str(self.data_nodes[alias].pk)

    def parent_values(self, parent):
        data = TileModel.objects.get(pk=parent.pk).data
        return {a: data.get(self.node(a)) for a in self.data_nodes}

    def test_a_created_parent_that_holds_the_names_goes_with_its_files(self):
        self.make_item(self.target, "A.mca")
        self.written()
        (parent,) = self.tiles(self.target, self.parent_group.pk)
        self.assertEqual(self.parent_values(parent)["filename"], "A.mca")
        self.undo()
        self.assertEqual(self.tiles(self.target, self.parent_group.pk), [])
        self.assertEqual(self.tiles(self.target), [])

    def test_an_existing_parent_filled_by_the_write_is_emptied_again(self):
        parent = TileModel.objects.create(
            resourceinstance=self.target,
            nodegroup=self.parent_group,
            data={self.node("filename"): "chosen.xyz"},
        )
        self.make_item(self.target, "A.mca")
        self.written()
        self.assertEqual(
            self.parent_values(parent),
            {"filename": "chosen.xyz", "format_mime_type_": "application/octet-stream"},
        )
        self.undo()
        self.assertEqual(
            self.parent_values(parent),
            {"filename": "chosen.xyz", "format_mime_type_": None},
        )
        self.assertEqual(self.tiles(self.target), [])

    def test_a_filled_parent_edited_since_keeps_what_it_holds(self):
        parent = TileModel.objects.create(
            resourceinstance=self.target, nodegroup=self.parent_group, data={}
        )
        self.make_item(self.target, "A.mca")
        self.written()
        data = dict(TileModel.objects.get(pk=parent.pk).data)
        data[self.node("filename")] = "edited"
        TileModel.objects.filter(pk=parent.pk).update(data=data)
        self.undo()
        self.assertEqual(self.parent_values(parent)["filename"], "edited")
        self.assertEqual(
            self.parent_values(parent)["format_mime_type_"],
            "application/octet-stream",
        )

    def test_a_filled_parent_stays_filled_while_a_file_of_the_run_is_left(self):
        parent = TileModel.objects.create(
            resourceinstance=self.target, nodegroup=self.parent_group, data={}
        )
        self.make_item(self.target, "A.mca")
        self.written()
        child = self.tiles(self.target)[0]
        TileModel.objects.filter(pk=child.pk).update(data={DATA_FILE_NODE_ID: ["x"]})
        self.undo()
        self.assertEqual(self.parent_values(parent)["filename"], "A.mca")


class EditLogTests(UndoCase):
    def test_deletes_are_logged_under_the_undo_transaction_with_the_author(self):
        self.make_item(self.target)
        self.written()
        self.undo()
        tx = undo.undo_transaction_id(self.run)
        self.assertNotEqual(tx, self.run.transaction_id)
        rows = EditLog.objects.filter(transactionid=tx)
        self.assertEqual(rows.count(), 3)
        for row in rows:
            self.assertEqual(row.edittype, "tile delete")
            self.assertEqual(row.userid, str(self.editor.pk))

    def test_nothing_of_ours_is_under_the_workflow_id(self):
        self.make_item(self.target)
        self.written()
        self.undo()
        self.assertFalse(EditLog.objects.filter(transactionid=self.run.id).exists())
        self.assertFalse(
            EditLog.objects.filter(
                resourceinstanceid=str(self.target.pk), edittype="create"
            ).exists()
        )


class UndoTransactionTests(UndoCase):
    def test_the_undo_transaction_is_a_stored_random_uuid_made_once(self):
        first = undo.undo_transaction_id(self.run)
        self.assertEqual(first.version, 4)
        self.assertNotEqual(first, self.run.transaction_id)
        self.assertEqual(undo.undo_transaction_id(self.run), first)
        fresh = MeasurementRun.objects.get(pk=self.run.pk)
        self.assertEqual(fresh.undo_transaction_id, first)
        self.assertEqual(undo.undo_transaction_id(fresh), first)

    def test_a_stale_copy_of_the_run_reads_the_stored_id_instead_of_making_one(self):
        stale = MeasurementRun.objects.get(pk=self.run.pk)
        first = undo.undo_transaction_id(self.run)
        self.assertEqual(undo.undo_transaction_id(stale), first)

    def test_no_run_shares_the_undo_transaction_of_another(self):
        other = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.documents["open"].pk,
            language="en",
        )
        self.assertNotEqual(
            undo.undo_transaction_id(self.run), undo.undo_transaction_id(other)
        )

    def test_a_retried_undo_logs_under_the_same_transaction(self):
        self.make_item(self.target)
        self.written()
        first = undo.undo_transaction_id(self.run)
        self.undo()
        self.assertEqual(undo.undo_transaction_id(self.run), first)
        self.assertEqual(EditLog.objects.filter(transactionid=first).count(), 3)


class NodegroupPermissionTests(UndoCase):
    def restrict(self, group):
        assign_perm("write_nodegroup", self.editor, NodeGroup.objects.get(pk=group.pk))
        caches["user_permission"].clear()

    def kept(self):
        item = self.make_item(self.target)
        self.written()
        return item

    def assert_kept(self, item):
        self.assertEqual(self.fresh(item).state, "kept")
        self.assertEqual(self.fresh(item).written["undone"]["outcome"], "not_editable")
        self.assertEqual(len(self.tiles(self.target)), 2)
        self.assertEqual(len(self.tiles(self.target, self.parent_group.pk)), 1)
        self.assertEqual(len(self.uploaded_names()), 2)
        self.assertEqual(len(undo.report(self.run)["not_editable"]), 1)

    def test_a_file_list_nodegroup_the_user_cannot_delete_keeps_the_item(self):
        item = self.kept()
        self.restrict(NodeGroup.objects.get(pk=DATA_FILE_NODEGROUP_ID))
        self.undo()
        self.assert_kept(item)

    def test_a_parent_nodegroup_the_user_cannot_delete_keeps_the_item(self):
        item = self.kept()
        self.restrict(self.parent_group)
        self.undo()
        self.assert_kept(item)

    def test_the_permissions_are_read_once_per_chunk(self):
        self.make_item(self.target, "A.mca")
        self.make_item(self.new_analysis("Other"), "B.mca")
        self.written()
        with mock.patch.object(
            writer, "get_nodegroups_by_perm", wraps=writer.get_nodegroups_by_perm
        ) as spy:
            self.undo()
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(self.run.state, "undone")

    def test_the_report_names_no_analysis_hidden_since_the_snapshot(self):
        item = self.make_item(self.target)
        self.written()
        self.assertTrue(undo._labels(self.run)[str(self.target.pk)])
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.target)
        self.undo()
        self.assertEqual(self.fresh(item).state, "kept")
        kept = undo.report(self.run)["not_editable"]
        self.assertEqual([k["label"] for k in kept], [""])
        self.assertNotIn(str(self.target.pk), undo._labels(self.run))

    def test_the_report_keeps_the_recorded_label_without_reading_a_snapshot(self):
        self.kept()
        self.restrict(NodeGroup.objects.get(pk=DATA_FILE_NODEGROUP_ID))
        self.undo()
        with mock.patch.object(undo.prepare, "load_snapshot") as read:
            kept = undo.report(self.run)["not_editable"]
        read.assert_not_called()
        self.assertEqual([k["label"] for k in kept], ["Target"])

    def test_the_report_blanks_the_label_of_a_hidden_analysis(self):
        self.kept()
        self.restrict(NodeGroup.objects.get(pk=DATA_FILE_NODEGROUP_ID))
        self.undo()
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.target)
        self.assertEqual(
            [k["label"] for k in undo.report(self.run)["not_editable"]], [""]
        )

    def test_the_report_blanks_every_label_when_the_document_is_hidden(self):
        self.kept()
        self.restrict(NodeGroup.objects.get(pk=DATA_FILE_NODEGROUP_ID))
        self.undo()
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm(
                "no_access_to_resourceinstance", self.editor, self.documents["open"]
            )
        self.assertEqual(
            [k["label"] for k in undo.report(self.run)["not_editable"]], [""]
        )

    def test_a_group_left_between_two_chunks_fails_the_second_one_for_a_retry(self):
        other = self.new_analysis("Other")
        first = self.make_item(self.target, "A.mca")
        second = self.make_item(other, "B.mca")
        self.written()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(undo.undo_run(self.run, chunk=1))
        self.editor.groups.remove(Group.objects.get(name="Resource Editor"))
        caches["user_permission"].clear()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(undo.undo_run(self.run, chunk=1))
        states = {self.fresh(first).state, self.fresh(second).state}
        self.assertEqual(states, {"removed", "failed"})
        failed = [i for i in (first, second) if self.fresh(i).state == "failed"]
        self.assertEqual(self.fresh(failed[0]).error, undo.UNDO_FAILED)
        self.assertEqual(self.fresh(failed[0]).written.get("undone"), None)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "undoing")
        self.assertEqual(undo.report(self.run)["failed"], 1)
        self.assertEqual(undo.report(self.run)["not_editable"], [])

    def test_a_disabled_account_fails_the_items_and_the_run_stays_undoing(self):
        item = self.kept()
        User.objects.filter(pk=self.editor.pk).update(is_active=False)
        self.undo()
        item = self.fresh(item)
        self.assertEqual((item.state, item.error), ("failed", undo.UNDO_FAILED))
        self.assertEqual(self.run.state, "undoing")
        self.assertEqual(len(self.tiles(self.target)), 2)
        self.assertEqual(len(self.uploaded_names()), 2)

    def test_a_superuser_outside_the_group_undoes_as_in_the_views(self):
        item = self.make_item(self.target)
        self.written()
        boss = User.objects.create_superuser("boss", "boss@manuspectrum.test", "pw")
        MeasurementRun.objects.filter(pk=self.run.pk).update(user=boss)
        self.run.refresh_from_db()
        self.undo()
        self.assertEqual(self.fresh(item).state, "removed")

    def test_the_groups_are_read_once_per_chunk(self):
        self.make_item(self.target, "A.mca")
        self.make_item(self.new_analysis("Other"), "B.mca")
        self.written()
        with mock.patch.object(
            writer, "permission_group_required", wraps=writer.permission_group_required
        ) as spy:
            self.undo()
        self.assertEqual(spy.call_count, 1)


class RollbackTests(UndoCase):
    def test_a_failure_after_the_tile_delete_keeps_tiles_rows_and_bytes(self):
        item = self.make_item(self.target)
        self.written()
        files = self.file_rows()
        tiles = len(self.tiles(self.target))
        with mock.patch.object(undo, "attribute", side_effect=RuntimeError("boom")):
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertRaises(RuntimeError):
                    undo.undo_analysis(self.run, self.target.pk, [item])
        self.assertEqual(len(self.tiles(self.target)), tiles)
        self.assertEqual(self.file_rows(), files)
        self.assertEqual(len(self.uploaded_names()), 2)
        for row in File.objects.all():
            self.assertTrue(row.tile_id)
            self.assertTrue(row.path.read())
        self.assertEqual(self.fresh(item).state, "written")

    def test_a_failing_analysis_goes_to_failed_and_the_run_stays_undoing(self):
        item = self.make_item(self.target)
        self.written()
        with mock.patch.object(undo, "attribute", side_effect=RuntimeError("boom")):
            self.undo()
        self.assertEqual(self.run.state, "undoing")
        self.assertEqual(
            (self.fresh(item).state, self.fresh(item).error), ("failed", "undo_failed")
        )
        self.assertEqual(undo.report(self.run)["failed"], 1)
        self.assertEqual(len(self.tiles(self.target)), 2)

    def test_the_failed_undo_is_retried_through_the_route(self):
        item = self.make_item(self.target)
        self.written()
        with mock.patch.object(undo, "attribute", side_effect=RuntimeError("boom")):
            self.undo()
        self.client.force_login(self.editor)
        with mock.patch.object(intake, "send") as send:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(
                    f"/api/measurement-files/runs/{self.run.id}/undo"
                )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"state": "undoing", "retried": 1})
        send.assert_called_once_with(intake.UNDO_TASK, self.run.id)
        self.assertEqual(self.fresh(item).state, "written")
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(self.tiles(self.target), [])

    def test_a_call_with_nothing_failed_while_undoing_sends_nothing(self):
        self.make_item(self.target)
        self.written()
        self.client.force_login(self.editor)
        with mock.patch.object(intake, "send") as send:
            response = self.client.post(
                f"/api/measurement-files/runs/{self.run.id}/undo"
            )
        self.assertEqual(response.json(), {"state": "undoing"})
        send.assert_not_called()

    def test_a_retry_while_other_items_are_still_being_undone_sends_no_second_chain(
        self,
    ):
        failing = self.make_item(self.target, "A.mca")
        waiting = self.make_item(self.new_analysis("Other"), "B.mca")
        self.written()
        MeasurementItem.objects.filter(pk=failing.pk).update(
            state="failed", error=undo.UNDO_FAILED
        )
        self.client.force_login(self.editor)
        with mock.patch.object(intake, "send") as send:
            response = self.client.post(
                f"/api/measurement-files/runs/{self.run.id}/undo"
            )
        self.assertEqual(response.json()["retried"], 1)
        send.assert_not_called()
        self.assertEqual(self.fresh(waiting).state, "written")

    def test_the_report_is_served_while_the_run_stays_undoing(self):
        self.make_item(self.target)
        self.written()
        with mock.patch.object(undo, "attribute", side_effect=RuntimeError("boom")):
            self.undo()
        self.client.force_login(self.editor)
        body = self.client.get(f"/api/measurement-files/runs/{self.run.id}").json()
        self.assertEqual(body["state"], "undoing")
        self.assertEqual(body["report"]["failed"], 1)
        self.assertEqual(body["summary"]["undo"]["failed"], 1)

    def test_the_recorded_tiles_are_locked_before_their_digests_are_compared(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        item = self.make_item(self.target)
        self.written()
        with CaptureQueriesContext(connection) as captured:
            with self.captureOnCommitCallbacks(execute=True):
                undo.undo_analysis(self.run, self.target.pk, [item])
        locking = [
            q["sql"]
            for q in captured
            if 'FROM "tiles"' in q["sql"] and "FOR UPDATE" in q["sql"]
        ]
        self.assertTrue(locking, "no tile row was locked")

    def test_the_bytes_go_only_on_commit(self):
        item = self.make_item(self.target)
        self.written()
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            undo.undo_analysis(self.run, self.target.pk, [item])
        self.assertEqual(len(self.uploaded_names()), 2)
        for callback in callbacks:
            callback()
        self.assertEqual(self.uploaded_names(), [])


class RunTests(UndoCase):
    def test_a_run_not_undoing_does_nothing(self):
        self.make_item(self.target)
        self.write()
        self.assertFalse(undo.undo_run(self.run))
        self.assertEqual(len(self.tiles(self.target)), 2)

    def test_a_chunk_reports_whether_work_remains(self):
        self.make_item(self.target, "A.mca")
        self.make_item(self.new_analysis("Other"), "B.mca")
        self.written()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(undo.undo_run(self.run, chunk=1))
            self.assertFalse(undo.undo_run(self.run, chunk=1))
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "undone")
        self.assertIsNotNone(self.run.finished_at)

    def test_the_analysis_is_indexed_once_after_the_undo(self):
        self.make_item(self.target, "A.mca")
        self.written()
        with mock.patch.object(writer, "_index_resource") as index:
            with self.captureOnCommitCallbacks(execute=True):
                undo.undo_analysis(self.run, self.target.pk, list(self.run.items.all()))
        index.assert_called_once_with(str(self.target.pk))

    def test_a_chunk_indexes_its_analyses_once_at_its_end(self):
        other = self.new_analysis("Other")
        self.make_item(self.target, "A.mca")
        self.make_item(other, "B.mca")
        self.written()
        with (
            mock.patch.object(writer, "index_resources_using_singleprocessing") as bulk,
            mock.patch("arches.app.models.resource.Resource.index") as single,
            self.commit_at_once(),
        ):
            while undo.undo_run(self.run):
                pass
        bulk.assert_called_once()
        queryset = bulk.call_args.args[0]
        self.assertEqual(
            sorted(str(pk) for pk in queryset.values_list("pk", flat=True)),
            sorted([str(self.target.pk), str(other.pk)]),
        )
        self.assertEqual(bulk.call_args.kwargs, {"batch_size": 2, "quiet": True})
        single.assert_not_called()

    def test_a_soft_time_limit_still_indexes_what_was_undone(self):
        from celery.exceptions import SoftTimeLimitExceeded

        other = self.new_analysis("Other")
        self.make_item(self.target, "A.mca")
        self.make_item(other, "B.mca")
        self.written()
        real = undo.undo_analysis
        calls = []

        def undo_analysis(run, analysis_id, items, touched=None):
            calls.append(analysis_id)
            if len(calls) > 1:
                raise SoftTimeLimitExceeded()
            return real(run, analysis_id, items, touched)

        with (
            mock.patch.object(writer, "index_resources_using_singleprocessing") as bulk,
            mock.patch.object(undo, "undo_analysis", side_effect=undo_analysis),
            mock.patch.object(intake, "send"),
            self.commit_at_once(),
        ):
            with self.assertRaises(SoftTimeLimitExceeded):
                measurement_undo_task(str(self.run.id))
        bulk.assert_called_once()
        self.assertEqual(bulk.call_args.kwargs["batch_size"], 1)

    def test_an_analysis_the_user_can_no_longer_edit_keeps_its_items(self):
        item = self.make_item(self.target)
        self.written()
        with mock.patch.object(undo, "user_can_edit_resource", return_value=False):
            self.undo()
        self.assertEqual(self.fresh(item).state, "kept")
        self.assertEqual(len(self.tiles(self.target)), 2)
        self.assertEqual(len(undo.report(self.run)["not_editable"]), 1)

    def test_the_task_sends_itself_again_while_work_remains(self):
        self.make_item(self.target)
        self.written()
        with (
            mock.patch.object(intake, "send") as send,
            mock.patch.object(undo, "undo_run", return_value=True),
        ):
            measurement_undo_task(str(self.run.id))
        send.assert_called_once_with(intake.UNDO_TASK, self.run.id)
        with mock.patch.object(intake, "send") as send:
            measurement_undo_task(str(self.run.id))
        send.assert_not_called()
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "undone")

    def test_a_chunk_that_moves_no_item_waits_before_the_next(self):
        self.make_item(self.target)
        self.written()
        with (
            mock.patch.object(intake, "send") as send,
            mock.patch.object(undo, "undo_analysis"),
        ):
            measurement_undo_task(str(self.run.id))
        send.assert_called_once_with(intake.UNDO_TASK, self.run.id, countdown=5)

    def test_the_run_is_ended_only_after_the_chunk_is_indexed(self):
        self.make_item(self.target)
        self.written()
        order = []
        with (
            mock.patch.object(
                undo, "index_touched", side_effect=lambda ids: order.append("index")
            ),
            mock.patch.object(
                undo, "_finish", side_effect=lambda run: order.append("finish")
            ),
        ):
            undo.undo_run(self.run)
        self.assertEqual(order, ["index", "finish"])

    def test_a_soft_time_limit_sends_the_undo_chain_again_and_raises(self):
        from celery.exceptions import SoftTimeLimitExceeded

        self.make_item(self.target)
        self.written()
        with mock.patch.object(intake, "send") as send:
            with mock.patch.object(
                undo, "undo_analysis", side_effect=SoftTimeLimitExceeded()
            ):
                with self.assertRaises(SoftTimeLimitExceeded):
                    measurement_undo_task(str(self.run.id))
        send.assert_called_once_with(intake.UNDO_TASK, self.run.id, countdown=5)

    def test_a_soft_time_limit_in_the_last_index_pass_sends_the_chain_again(self):
        from celery.exceptions import SoftTimeLimitExceeded

        self.make_item(self.target)
        self.written()
        with mock.patch.object(intake, "send") as send:
            with mock.patch.object(
                undo, "index_touched", side_effect=SoftTimeLimitExceeded()
            ):
                with self.assertRaises(SoftTimeLimitExceeded):
                    measurement_undo_task(str(self.run.id))
        send.assert_called_once_with(intake.UNDO_TASK, self.run.id, countdown=5)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "undoing")
        with mock.patch.object(intake, "send") as send:
            measurement_undo_task(str(self.run.id))
        send.assert_not_called()
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "undone")

    def test_a_stalled_undoing_run_is_resumed_once(self):
        self.make_item(self.target)
        self.written()
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            heartbeat_at=timezone.now() - timedelta(minutes=11)
        )
        self.run.refresh_from_db()
        with mock.patch.object(intake, "send") as send:
            self.assertTrue(intake.resume_if_stalled(self.run))
            self.run.refresh_from_db()
            self.assertFalse(intake.resume_if_stalled(self.run))
        send.assert_called_once_with(intake.UNDO_TASK, self.run.id)


class UndoRouteTests(UndoCase):
    def post(self, user=None):
        self.client.force_login(user or self.editor)
        return self.client.post(f"/api/measurement-files/runs/{self.run.id}/undo")

    def get(self):
        self.client.force_login(self.editor)
        return self.client.get(f"/api/measurement-files/runs/{self.run.id}")

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(intake, "send")
        self.send = patcher.start()
        self.addCleanup(patcher.stop)

    def test_before_any_write_it_only_removes_staging_items_and_decisions(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="review")
        self.make_item(self.target)
        MeasurementDecision.objects.create(run=self.run, action="x")
        files = self.file_rows()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "undone")
        self.assertFalse(self.run.items.exists())
        self.assertFalse(self.run.decisions.exists())
        self.assertFalse(any(staging.run_dir(self.run.id).iterdir()))
        self.assertEqual(self.file_rows(), files)
        self.send.assert_not_called()

    def test_after_a_write_it_starts_the_undo_task(self):
        self.make_item(self.target)
        self.write()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post()
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"state": "undoing"})
        self.send.assert_called_once_with(intake.UNDO_TASK, self.run.id)

    def test_a_user_who_lost_their_rights_leaves_no_chain_and_a_later_post_finishes(
        self,
    ):
        item = self.make_item(self.target)
        self.write()
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            state="undoing", heartbeat_at=timezone.now() - timedelta(days=1)
        )
        self.editor.groups.remove(Group.objects.get(name="Resource Editor"))
        caches["user_permission"].clear()
        with self.captureOnCommitCallbacks(execute=True):
            tasks._measurement_chunk(self.run.id, intake.UNDO_TASK, undo.undo_run)
        self.send.assert_not_called()
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "undoing")
        self.assertEqual(self.fresh(item).error, undo.UNDO_FAILED)
        self.assertFalse(intake.resume_if_stalled(self.run))
        self.send.assert_not_called()
        self.editor.groups.add(Group.objects.get(name="Resource Editor"))
        caches["user_permission"].clear()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post()
        self.assertEqual(response.status_code, 202)
        self.send.assert_called_once_with(intake.UNDO_TASK, self.run.id)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(self.fresh(item).state, "removed")

    def test_a_repeated_call_is_a_no_op(self):
        self.make_item(self.target)
        self.write()
        self.post()
        self.send.reset_mock()
        self.assertEqual(self.post().json(), {"state": "undoing"})
        self.send.assert_not_called()

    def test_the_report_is_served_once_undone(self):
        self.snapshot(**{str(self.target.pk): "Target"})
        item = self.make_item(self.target)
        self.written()
        self.edit_csv(self.target)
        self.make_item(self.new_analysis("Other"), "B.mca")
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.write()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        running = self.get().json()
        self.assertEqual(running["state"], "undoing")
        self.assertEqual(running["report"]["removed"], 0)
        self.undo()
        body = self.get().json()
        self.assertEqual(body["state"], "undone")
        self.assertEqual(body["report"]["removed"], 1)
        self.assertEqual(body["report"]["kept_modified"][0]["label"], "Target")
        self.assertEqual(body["report"]["kept_modified"][0]["item"], str(item.id))

    def test_undo_is_refused_while_the_run_is_preparing(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="preparing")
        item = self.make_item(self.target)
        response = self.post()
        self.assertEqual(
            (response.status_code, response.json()),
            (409, {"error": "preparing", "message": mock.ANY}),
        )
        self.assertTrue(MeasurementItem.objects.filter(pk=item.pk).exists())
        self.send.assert_not_called()

    def test_the_undo_moves_the_run_through_the_helper(self):
        self.make_item(self.target)
        self.write()
        self.assertIsNotNone(self.run.finished_at)
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            updated_at=timezone.now() - timedelta(days=3)
        )
        before = timezone.now()
        with self.captureOnCommitCallbacks(execute=True):
            self.post()
        self.run.refresh_from_db()
        self.assertGreaterEqual(self.run.updated_at, before)
        self.assertGreaterEqual(self.run.heartbeat_at, before)
        self.assertIsNone(self.run.finished_at)

    def test_another_user_gets_a_bodyless_404(self):
        other = User.objects.create_user("other_editor", password="pw")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        response = self.post(other)
        self.assertEqual((response.status_code, response.content), (404, b""))

    def test_an_unknown_run_is_a_bodyless_404(self):
        self.client.force_login(self.editor)
        response = self.client.post(f"/api/measurement-files/runs/{uuid.uuid4()}/undo")
        self.assertEqual((response.status_code, response.content), (404, b""))


class RaceTests(UndoCase):
    def test_undo_is_refused_while_the_run_is_writing(self):
        self.make_item(self.target)
        patcher = mock.patch.object(intake, "send")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_login(self.editor)
        response = self.client.post(f"/api/measurement-files/runs/{self.run.id}/undo")
        self.assertEqual(
            (response.status_code, response.json()),
            (409, {"error": "writing", "message": mock.ANY}),
        )
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "writing")
        self.assertTrue(self.run.items.exists())

    def test_a_write_chunk_after_the_run_moved_to_undoing_writes_nothing(self):
        from manuspectrum.measurement_files import writer

        item = self.make_item(self.target)
        MeasurementItem.objects.filter(pk=item.pk).update(state="claimed")
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        item.refresh_from_db()
        self.assertEqual(writer.write_analysis(self.run, self.target.pk, [item]), [])
        self.assertEqual(self.tiles(self.target), [])
        self.assertEqual(self.uploaded_names(), [])
        self.assertEqual(self.fresh(item).state, "prepared")

    def test_an_item_deleted_meanwhile_does_not_raise(self):
        from manuspectrum.measurement_files import writer

        item = self.make_item(self.target)
        MeasurementItem.objects.filter(pk=item.pk).update(state="claimed")
        item.refresh_from_db()
        item.delete()
        self.assertEqual(writer.write_analysis(self.run, self.target.pk, [item]), [])


class UndoEdgeTests(UndoCase):
    def test_an_unreadable_catalogue_snapshot_leaves_the_labels_empty_and_the_undo_goes_on(
        self,
    ):
        item = self.make_item(self.target)
        self.written()
        with mock.patch.object(
            undo.prepare, "load_snapshot", side_effect=RuntimeError("catalogue")
        ):
            with self.assertLogs(undo.logger, "ERROR"):
                self.undo()
        item = self.fresh(item)
        self.assertEqual(item.state, "removed")
        self.assertEqual(item.written["undone"]["label"], "")
        self.assertEqual(self.tiles(self.target), [])

    def test_a_parent_edited_since_stays_when_its_files_go(self):
        self.make_item(self.target)
        self.written()
        parent = self.tiles(self.target, self.parent_group.pk)[0]
        TileModel.objects.filter(pk=parent.pk).update(
            data={str(self.parent_group.pk): "edited"}
        )
        self.undo()
        self.assertEqual(self.tiles(self.target), [])
        self.assertEqual(self.tiles(self.target, self.parent_group.pk), [parent])

    def test_the_lab_csv_of_a_pair_is_not_undone_on_its_own(self):
        raw = self.make_item(
            self.target, "A.mca", outcome="unreadable", csv=None, lone=True
        )
        lab = self.make_item(
            self.target, "A.csv", outcome="csv", lone=True, raw=b"x,y\n1,2\n"
        )
        MeasurementItem.objects.filter(pk=raw.pk).update(paired_item=lab)
        MeasurementItem.objects.filter(pk=lab.pk).update(paired_item=raw)
        self.written()
        self.assertEqual(
            undo.undo_analysis(self.run, self.target.pk, [self.fresh(lab)]), []
        )
        self.assertEqual(self.fresh(lab).state, "written")
        self.assertEqual(len(self.tiles(self.target)), 2)

    def test_an_analysis_deleted_since_leaves_its_items_already_gone(self):
        item = self.make_item(self.target)
        self.written()
        ResourceInstance.objects.filter(pk=self.target.pk).delete()
        self.undo()
        self.assertEqual(self.fresh(item).state, "removed")
        self.assertEqual(self.run.state, "undone")
        report = undo.report(self.run)
        self.assertEqual((report["removed"], report["already_gone"]), (0, 1))

    def test_an_item_that_lost_its_analysis_is_found_through_its_tile(self):
        item = self.make_item(self.target)
        self.written()
        MeasurementItem.objects.filter(pk=item.pk).update(
            proposed_analysis_id=None, chosen_analysis_id=None
        )
        self.undo()
        self.assertEqual(self.fresh(item).state, "removed")
        self.assertEqual(self.tiles(self.target), [])

    def test_an_item_with_no_analysis_and_no_tile_fails_its_undo(self):
        item = self.make_item(self.target)
        self.written()
        MeasurementItem.objects.filter(pk=item.pk).update(
            proposed_analysis_id=None, chosen_analysis_id=None
        )
        TileModel.objects.filter(
            resourceinstance=self.target, nodegroup_id=DATA_FILE_NODEGROUP_ID
        ).delete()
        with self.assertLogs(undo.logger, "ERROR"):
            self.undo()
        item = self.fresh(item)
        self.assertEqual((item.state, item.error), ("failed", undo.UNDO_FAILED))
        self.assertEqual(self.run.state, "undoing")


class PartnerSettlingTests(UndoCase):
    def partner(self, root_id):
        return MeasurementItem.objects.create(
            run=self.run,
            origin="upload",
            source_name="partner.csv",
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            state="written",
            written={"with": str(root_id)},
        )

    def root(self, state, **extra):
        return MeasurementItem.objects.create(
            run=self.run,
            origin="upload",
            source_name="root.mca",
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            state=state,
            **extra,
        )

    def undoing(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        self.undo()

    def test_a_partner_whose_root_is_gone_is_removed(self):
        partner = self.partner(uuid.uuid4())
        self.undoing()
        self.assertEqual(self.fresh(partner).state, "removed")
        self.assertEqual(self.run.state, "undone")

    def test_a_partner_follows_the_state_its_root_ended_in(self):
        root = self.root("kept")
        partner = self.partner(root.pk)
        self.undoing()
        self.assertEqual(self.fresh(partner).state, "kept")

    def test_a_partner_waits_while_its_root_failed_and_the_run_stays_undoing(self):
        root = self.root("failed", error=undo.UNDO_FAILED)
        partner = self.partner(root.pk)
        self.undoing()
        self.assertEqual(self.fresh(partner).state, "written")
        self.assertEqual(self.run.state, "undoing")


class FinishRaceTests(UndoCase):
    def test_a_retry_landing_before_the_finish_keeps_the_run_undoing(self):
        item = self.make_item(self.target)
        self.written()
        MeasurementItem.objects.filter(pk=item.pk).update(
            state="failed", error=undo.UNDO_FAILED
        )
        real = undo.failed_items

        def retried_after_the_first_look(run):
            found = real(run)
            if not getattr(retried_after_the_first_look, "done", False):
                retried_after_the_first_look.done = True
                MeasurementItem.objects.filter(pk=item.pk).update(
                    state="written", error=""
                )
            return found

        with mock.patch.object(undo, "failed_items", retried_after_the_first_look):
            self.assertFalse(undo._finish(self.run))
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "undoing")

    def test_a_soft_time_limit_reading_the_labels_propagates(self):
        from celery.exceptions import SoftTimeLimitExceeded

        with mock.patch.object(
            undo.prepare, "load_snapshot", side_effect=SoftTimeLimitExceeded()
        ):
            with self.assertRaises(SoftTimeLimitExceeded):
                undo._labels(self.run)
