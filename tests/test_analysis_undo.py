"""« Remove this batch »: what an analyses campaign added is removed, what changed since is kept and listed.

Usage:
    python manage.py test tests.test_analysis_undo --settings=ms82_test_settings --noinput
"""

import copy
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import requests
from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth.models import Group, User
from django.core.cache import caches
from django.db import connection
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from guardian.models import UserObjectPermission

from arches.app.models.models import (
    EditLog,
    CardModel,
    File,
    IIIFManifest,
    Node,
    NodeGroup,
    ResourceInstance,
    ResourceXResource,
    TileModel,
    VwAnnotation,
)
from arches.app.models.resource import Resource

from arches.app.utils.permission_backend import assign_perm

from manuspectrum import tasks
from manuspectrum.accounts.embargo import NO_ACCESS
from manuspectrum.analysis_batches import manifests, rows, undo, writer
from manuspectrum.measurement_files import intake, staging
from manuspectrum.measurement_files import undo as files_undo
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.writer import digest
from manuspectrum.models import AnalysisRow, Embargo, MeasurementItem, MeasurementRun
from manuspectrum.utils.public_visibility import anonymous_user, draft_state_id_set
from tests.explorer_fixtures import ACTIVE
from tests.test_analysis_plan import checked_zones, export_zone, position
from tests.test_measurement_writer import publish_graph
from tests.test_analysis_writer import two_targets
from tests.test_analysis_api import ApiCase
from tests.test_analysis_write_run import ImagesPhaseCase, WriteRunCase


class UndoCase(WriteRunCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(Group.objects.get(name="Resource Reviewer"))
        self.deleted = mock.patch.object(Resource, "delete_index", autospec=True)
        self.deleted.start()
        self.addCleanup(self.deleted.stop)
        unindexing = mock.patch.object(
            files_writer, "unindex_resources", return_value=set()
        )
        self.unindexed = unindexing.start()
        self.addCleanup(unindexing.stop)
        notifying = mock.patch("arches.app.tasks.notify_completion")
        self.notify = notifying.start()
        self.addCleanup(notifying.stop)

    def campaign(self, **options):
        """Three created analyses (two Components' worth of rows, one Sample) written to the end."""
        run = self.writing(components=self.create_component(), **options)
        self.run = run
        self.rows = [
            self.new_row(run, code="X01", word="lettrine", sample=True, point="blue 1"),
            self.new_row(run, code="X02", word="lettrine", point="p2"),
            self.new_row(run, code="X03", point="p3"),
        ]
        self.drive()
        self.assertEqual(self.run.state, "written")
        return run

    def made(self, model, run=None):
        return [
            made["id"]
            for row in AnalysisRow.objects.filter(run=run or self.run).order_by(
                "position"
            )
            for made in (row.written or {}).get("resources", [])
            if made["model"] == model
        ]

    def undo(self, **options):
        """Call ``undo_run`` until it answers falsy; returns the number of truthy answers."""
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        self.notify.reset_mock()
        calls = 0
        with self.commit_at_once():
            while undo.undo_run(self.run, **options):
                calls += 1
                self.assertLess(calls, 60)
        self.run.refresh_from_db()
        return calls

    def grant_of(self, resource_id):
        return UserObjectPermission.objects.filter(
            object_pk=str(resource_id),
            user=anonymous_user(),
            permission__codename=NO_ACCESS,
        )

    def row_states(self):
        return [r.state for r in AnalysisRow.objects.order_by("position")]

    def exists(self, resource_id):
        return ResourceInstance.objects.filter(pk=resource_id).exists()

    def tile_of(self, resource, alias, slug="analysis"):
        return self.tiles_of(resource, alias, slug)[0]

    def edit(self, tile, alias, value, slug="analysis"):
        node = str(self.nodes[(slug, alias)].nodeid)
        data = copy.deepcopy(tile.data)
        data[node] = value
        TileModel.objects.filter(pk=tile.pk).update(data=data)

    def kept(self):
        return [
            (k["kind"], k["id"], k["reason"]) for k in undo.report(self.run)["kept"]
        ]

    def stored_analysis(self, name=None):
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        self.tile(stored, "analysis_start_date", "2025-11-03")
        TileModel.objects.filter(pk=self.tile_of(stored, "label_of_name").pk).update(
            data={
                str(self.nodes[("analysis", "label_of_name")].nodeid): name
                or self.string_value("X05 - f12v", "X05 - f12v")
            }
        )
        return stored

    def completion(self, stored, **options):
        run = self.writing(**options)
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            position=position(),
        )
        self.drive()
        self.assertEqual(self.run.state, "written")
        return row

    def snapshot(self, resource):
        """``{tile id: data}`` with Arches' internal ``resourceXresourceId`` left out: every ``Tile.save`` renews it."""

        def plain(value):
            if isinstance(value, dict):
                return {
                    k: plain(v) for k, v in value.items() if k != "resourceXresourceId"
                }
            if isinstance(value, list):
                return [plain(v) for v in value]
            return value

        return {
            str(t.pk): plain(copy.deepcopy(t.data))
            for t in TileModel.objects.filter(resourceinstance=resource)
        }


class StoppedCampaignTests(UndoCase):
    def stop_after(self, count):
        real = writer.write_row
        seen = []

        def stopping(run, row_id, ctx, touched):
            result = real(run, row_id, ctx, touched)
            seen.append(row_id)
            if len(seen) == count:
                MeasurementRun.objects.filter(pk=run.pk).update(stop_requested=True)
            return result

        with mock.patch.object(writer, "write_row", stopping):
            with self.commit_at_once():
                writer.write_run(self.run)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "review")

    def write_again(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.run.refresh_from_db()
        self.drive()

    def test_the_undo_removes_the_relations_of_an_analysis_with_two_targets(self):
        self.second = str(self.part.pk)
        run = self.writing()
        self.run = run
        self.new_row(run)
        with two_targets(self):
            self.drive()
        (analysis,) = self.made("analysis")
        links = ResourceXResource.objects.filter(from_resource_id=analysis)
        self.assertEqual(
            {str(x.to_resource_id) for x in links},
            {str(self.document.pk), str(self.part.pk)},
        )
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(self.exists(analysis))
        self.assertFalse(ResourceXResource.objects.filter(from_resource_id=analysis))

    def test_a_row_written_before_a_stop_cannot_be_deleted_and_the_undo_removes_it(
        self,
    ):
        self.started(2)
        self.stop_after(1)
        first = self.rows[0]
        analysis = self.row_now(first).written["analysis"]
        with self.assertRaisesMessage(ValueError, "busy"):
            rows.delete_row(first)
        self.assertTrue(AnalysisRow.objects.filter(pk=first.pk).exists())
        self.write_again()
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(self.exists(analysis))
        self.assertEqual(set(self.row_states()), {"undone"})

    def test_a_stopped_run_is_undone_from_review_and_its_other_rows_stay(self):
        self.started(5)
        self.stop_after(2)
        made = self.made("analysis")
        self.assertEqual(len(made), 2)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(ResourceInstance.objects.filter(pk__in=made).exists())
        self.assertEqual(self.row_states(), ["undone"] * 2 + ["ready"] * 3)

    def test_a_rebuild_after_a_stop_keeps_the_written_rows_and_the_undo_removes_all(
        self,
    ):
        self.started(3)
        self.stop_after(2)
        journals = {
            r.pk: AnalysisRow.objects.filter(pk=r.pk).values("key", "written").get()
            for r in self.rows[:2]
        }
        rows.build_rows(self.run)
        for pk, journal in journals.items():
            self.assertEqual(
                AnalysisRow.objects.filter(pk=pk).values("key", "written").get(),
                journal,
            )
        self.write_again()
        written = AnalysisRow.objects.filter(run=self.run, state="written")
        self.assertEqual(len(written), 2)
        self.assertTrue(all(r.written.get("analysis") for r in written))
        made = self.made("analysis")
        self.assertEqual(len(made), len(set(made)))
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(ResourceInstance.objects.filter(pk__in=made).exists())


class UntouchedCampaignTests(UndoCase):
    def test_a_sample_with_its_nested_date_tile_is_removed_whole(self):
        self.campaign()
        (sample,) = self.made("sample")
        nested = TileModel.objects.filter(
            resourceinstance_id=sample, parenttile__isnull=False
        )
        self.assertEqual(nested.count(), 1)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(self.exists(sample))
        self.assertFalse(TileModel.objects.filter(resourceinstance_id=sample).exists())
        self.assertEqual(self.kept(), [])

    def test_an_untouched_campaign_leaves_nothing(self):
        stored = self.stored_analysis()
        before = self.snapshot(stored)
        files = File.objects.count()
        self.campaign(embargo=True)
        completing = self.row(
            self.run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            position=position(),
        )
        self.drive_again()
        self.assertEqual(self.row_now(completing).state, "written")
        self.assertNotEqual(self.snapshot(stored), before)
        made = {m: self.made(m) for m in ("analysis", "sample", "component")}
        every = [i for ids in made.values() for i in ids]
        self.assertEqual((len(made["analysis"]), len(made["sample"])), (3, 1))
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(set(self.row_states()), {"undone"})
        self.assertFalse(ResourceInstance.objects.filter(pk__in=every).exists())
        self.assertFalse(TileModel.objects.filter(resourceinstance_id__in=every))
        self.assertEqual(File.objects.count(), files)
        self.assertFalse(
            UserObjectPermission.objects.filter(object_pk__in=every).exists()
        )
        self.assertFalse(Embargo.objects.filter(resourceinstance_id__in=every))
        self.assertEqual(self.snapshot(stored), before)
        self.assertEqual(undo.report(self.run)["kept"], [])

    def drive_again(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.run.refresh_from_db()
        self.drive()

    def test_the_deletes_are_logged_under_the_undo_transaction_with_their_author(self):
        self.campaign()
        analyses = self.made("analysis")
        self.undo()
        tx = files_undo.undo_transaction_id(self.run)
        self.assertNotEqual(tx, self.run.transaction_id)
        logged = EditLog.objects.filter(edittype="delete", transactionid=tx)
        self.assertEqual(
            {str(r.resourceinstanceid) for r in logged},
            set(analyses) | set(self.made("sample")) | set(self.made("component")),
        )
        self.assertEqual({str(r.userid) for r in logged}, {str(self.user.id)})

    def test_every_delete_goes_through_arches_under_the_undo_transaction(self):
        self.campaign()
        with mock.patch.object(
            Resource, "delete", autospec=True, side_effect=Resource.delete
        ) as delete:
            self.undo()
        self.assertEqual(delete.call_count, 3 + 1 + 1)
        for call in delete.call_args_list:
            self.assertNotIn("user", call.kwargs)
            self.assertIs(call.kwargs["index"], False)
            self.assertEqual(
                call.kwargs["transaction_id"], files_undo.undo_transaction_id(self.run)
            )

    def test_undo_twice_changes_nothing_more(self):
        self.campaign()
        self.undo()
        log = EditLog.objects.count()
        states = self.row_states()
        with mock.patch.object(Resource, "delete", autospec=True) as delete:
            self.assertFalse(undo.undo_run(self.run))
        delete.assert_not_called()
        self.assertEqual((EditLog.objects.count(), self.row_states()), (log, states))
        self.assertEqual(self.run.state, "undone")
        self.notify.assert_called_once()

    def test_a_run_set_back_to_undoing_settles_without_a_second_delete(self):
        self.campaign()
        self.undo()
        with mock.patch.object(Resource, "delete", autospec=True) as delete:
            self.undo()
        delete.assert_not_called()
        self.assertEqual(self.run.state, "undone")

    def test_the_end_step_notifies_once_and_removes_the_staging(self):
        self.campaign()
        self.deposit(self.rows[0])
        directory = staging.root() / str(self.run.id)
        self.assertTrue(directory.is_dir())
        self.undo()
        self.assertFalse(directory.exists())
        self.notify.assert_called_once()
        message = self.notify.call_args.args[0]
        self.assertEqual(message, "Analysis campaign deleted - removed: 5, kept: 0.")
        self.assertEqual(self.notify.call_args.args[1], self.user)

    def test_the_notice_is_in_the_language_of_the_run(self):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(language="fr")
        self.undo()
        self.assertEqual(
            self.notify.call_args.args[0],
            "Campagne d'analyses supprimée - retirés : 5, conservés : 0.",
        )

    def test_a_chunk_undoes_five_rows_at_most_last_written_first(self):
        self.started(7)
        self.drive()
        analyses = self.analyses_of()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        order = []
        original = undo._undo_row

        def spy(run, row_id, *args):
            order.append(row_id)
            return original(run, row_id, *args)

        with mock.patch.object(undo, "_undo_row", side_effect=spy):
            self.assertTrue(undo.undo_run(self.run))
        self.assertEqual(len(order), 5)
        positions = [AnalysisRow.objects.get(pk=i).position for i in order]
        self.assertEqual(positions, [7, 6, 5, 4, 3])
        self.assertEqual(self.states(), ["written"] * 2 + ["undone"] * 5)
        self.assertEqual(len(analyses), 7)

    def test_the_heartbeat_is_set_at_the_start_and_the_end_of_a_call(self):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        with mock.patch.object(undo.intake, "beat") as beat:
            with self.commit_at_once():
                undo.undo_run(self.run)
        self.assertEqual(beat.call_count, 2)

    def test_a_run_that_is_not_undoing_undoes_nothing(self):
        self.campaign()
        self.assertFalse(undo.undo_run(self.run))
        self.assertEqual(set(self.row_states()), {"written"})

    def test_the_grant_of_an_analysis_goes_back_when_the_user_may_not_delete_it(self):
        self.campaign(embargo=True)
        analysis = self.made("analysis")[0]
        assign_perm(NO_ACCESS, self.user, ResourceInstance.objects.get(pk=analysis))
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertTrue(self.grant_of(analysis).exists())
        self.assertTrue(Embargo.objects.filter(resourceinstance_id=analysis).exists())


class RestrictionTests(UndoCase):
    def test_no_grant_and_no_embargo_row_is_left(self):
        self.campaign(embargo=True)
        restricted = self.made("analysis") + self.made("sample")
        self.assertEqual(len(restricted), 4)
        for resource_id in restricted:
            self.assertTrue(self.grant_of(resource_id).exists())
        self.assertEqual(
            Embargo.objects.filter(resourceinstance_id__in=restricted).count(), 4
        )
        self.undo()
        self.assertFalse(
            UserObjectPermission.objects.filter(object_pk__in=restricted).exists()
        )
        self.assertFalse(Embargo.objects.filter(resourceinstance_id__in=restricted))
        self.assertFalse(ResourceInstance.objects.filter(pk__in=restricted).exists())

    def test_a_kept_analysis_keeps_its_restriction(self):
        self.campaign(embargo=True)
        analysis = self.made("analysis")[0]
        ResourceInstance.objects.filter(pk=analysis).update(
            resource_instance_lifecycle_state_id=ACTIVE
        )
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertTrue(self.grant_of(analysis).exists())
        self.assertTrue(Embargo.objects.filter(resourceinstance_id=analysis).exists())

    def test_a_resource_editor_who_is_not_a_reviewer_removes_their_campaign(self):
        self.campaign()
        self.user.groups.remove(Group.objects.get(name="Resource Reviewer"))
        made = self.made("analysis") + self.made("sample") + self.made("component")
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(ResourceInstance.objects.filter(pk__in=made).exists())
        self.assertEqual(undo.report(self.run)["kept"], [])
        tx = files_undo.undo_transaction_id(self.run)
        rows = EditLog.objects.filter(edittype="delete", transactionid=tx)
        self.assertEqual({str(r.resourceinstanceid) for r in rows}, set(made))
        self.assertEqual({str(r.userid) for r in rows}, {str(self.user.id)})
        self.assertEqual({r.user_username for r in rows}, {self.user.username})

    def test_an_analysis_the_user_may_no_longer_delete_is_kept_as_not_editable(self):
        self.campaign()
        analyses = self.made("analysis")
        assign_perm(NO_ACCESS, self.user, ResourceInstance.objects.get(pk=analyses[1]))
        self.undo()
        self.assertTrue(self.exists(analyses[1]))
        self.assertIn(("analysis", analyses[1], "not_editable"), self.kept())
        self.assertFalse(self.exists(analyses[0]))
        self.assertFalse(self.exists(analyses[2]))
        self.assertTrue(TileModel.objects.filter(resourceinstance_id=analyses[1]))
        self.assertEqual(self.row_now(self.rows[1]).state, "kept")


class KeptTests(UndoCase):
    def test_a_published_analysis_is_kept(self):
        self.campaign()
        analysis = self.made("analysis")[1]
        ResourceInstance.objects.filter(pk=analysis).update(
            resource_instance_lifecycle_state_id=ACTIVE
        )
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertIn(("analysis", analysis, "kept_published"), self.kept())
        gone = [a for a in self.made("analysis") if a != analysis]
        self.assertFalse(ResourceInstance.objects.filter(pk__in=gone).exists())
        self.assertEqual(self.row_now(self.rows[1]).state, "kept")
        self.assertEqual(self.row_now(self.rows[2]).state, "undone")

    def test_a_citation_whose_relation_row_is_missing_still_keeps_the_analysis(self):
        self.campaign()
        analysis = self.made("analysis")[0]
        interpretation = self.new_resource("characterization", "Azurite, blue ground")
        cited = self.tile(
            interpretation,
            "object_observed",
            self.refs(ResourceInstance.objects.get(pk=analysis)),
            slug="characterization",
        )
        self.assertFalse(ResourceXResource.objects.filter(tile=cited).exists())
        before = copy.deepcopy(TileModel.objects.get(pk=cited.pk).data)
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertIn(("analysis", analysis, "kept_linked"), self.kept())
        self.assertEqual(TileModel.objects.get(pk=cited.pk).data, before)

    def test_a_citation_in_a_resource_instance_list_node_keeps_the_analysis(self):
        self.campaign()
        analysis = self.made("analysis")[0]
        interpretation = self.new_resource("characterization", "Azurite, blue ground")
        node = self.nodes[("characterization", "object_observed")]
        Node.objects.filter(pk=node.pk).update(datatype="resource-instance-list")
        self.tile(
            interpretation,
            "object_observed",
            self.refs(ResourceInstance.objects.get(pk=analysis)),
            slug="characterization",
        )
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertIn(("analysis", analysis, "kept_linked"), self.kept())

    def test_a_tile_of_the_analysis_itself_naming_its_id_is_not_a_citation(self):
        self.campaign()
        analysis = self.made("analysis")[0]
        row = AnalysisRow.objects.get(run=self.run, position=self.rows[0].position)
        own = self.tile(
            ResourceInstance.objects.get(pk=analysis),
            "instrument",
            self.refs(ResourceInstance.objects.get(pk=analysis)),
        )
        journal = row.written
        journal["tiles"].append(
            {"id": str(own.pk), "resource": analysis, "role": "instrument"}
        )
        journal["digests"][str(own.pk)] = digest(TileModel.objects.get(pk=own.pk).data)
        row.written = journal
        row.save(update_fields=["written"])
        self.undo()
        self.assertFalse(self.exists(analysis))
        self.assertEqual(self.row_now(self.rows[0]).state, "undone")

    def test_an_analysis_cited_by_an_interpretation_is_kept(self):
        self.campaign()
        analysis = self.made("analysis")[0]
        interpretation = self.new_resource("characterization", "Azurite, blue ground")
        cited = self.tile(
            interpretation,
            "object_observed",
            self.refs(ResourceInstance.objects.get(pk=analysis)),
            slug="characterization",
        )
        ResourceXResource.objects.create(
            from_resource=interpretation,
            to_resource_id=analysis,
            node=self.nodes[("characterization", "object_observed")],
            tile=cited,
        )
        before = copy.deepcopy(TileModel.objects.get(pk=cited.pk).data)
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertIn(("analysis", analysis, "kept_linked"), self.kept())
        self.assertEqual(TileModel.objects.get(pk=cited.pk).data, before)
        self.assertTrue(ResourceXResource.objects.filter(tile=cited).exists())
        self.assertTrue(
            TileModel.objects.filter(
                resourceinstance_id=analysis,
                nodegroup_id=self.nodes[("analysis", "label_of_name")].nodegroup_id,
            ).exists()
        )

    def test_an_analysis_someone_edited_is_kept(self):
        self.campaign()
        analysis = self.made("analysis")[2]
        self.edit(
            self.tile_of(analysis, "label_of_name"),
            "label_of_name",
            self.string_value("Renamed by a curator"),
        )
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertIn(("analysis", analysis, "kept_modified"), self.kept())
        self.assertEqual(
            self.only_text(self.values_of(analysis, "label_of_name")[0]),
            "Renamed by a curator",
        )
        self.assertEqual(len([k for k in self.kept() if k[0] == "analysis"]), 1)

    def test_a_tile_someone_added_to_an_analysis_keeps_it(self):
        self.campaign()
        analysis = self.made("analysis")[2]
        self.tile(
            ResourceInstance.objects.get(pk=analysis),
            "analysis_by_project",
            self.refs(self.p1),
        )
        self.undo()
        self.assertTrue(self.exists(analysis))
        self.assertIn(("analysis", analysis, "kept_modified"), self.kept())

    def test_a_component_still_observed_by_a_kept_analysis_is_kept(self):
        self.campaign()
        (component,) = set(self.made("component"))
        kept = self.made("analysis")[0]
        ResourceInstance.objects.filter(pk=kept).update(
            resource_instance_lifecycle_state_id=ACTIVE
        )
        self.undo()
        self.assertTrue(self.exists(component))
        self.assertIn(("component", component, "kept_linked"), self.kept())
        sample = self.made("sample")[0]
        self.assertTrue(self.exists(sample))
        self.assertIn(("sample", sample, "kept_linked"), self.kept())
        self.assertEqual(self.run.state, "undone")

    def test_a_component_nobody_else_uses_goes_with_its_analyses(self):
        self.campaign()
        (component,) = set(self.made("component"))
        self.undo()
        self.assertFalse(self.exists(component))

    def test_the_zone_written_on_a_component_goes_with_it(self):
        zone = export_zone()
        self.campaign(component_zones=[zone], confirmed_zones=checked_zones(zone))
        (component,) = set(self.made("component"))
        (tile,) = self.tiles_of(component, "location_in_document", "component")
        self.undo()
        self.assertFalse(self.exists(component))
        self.assertFalse(TileModel.objects.filter(pk=tile.pk).exists())

    def test_a_component_whose_zone_was_moved_is_kept(self):
        zone = export_zone()
        self.campaign(component_zones=[zone], confirmed_zones=checked_zones(zone))
        (component,) = set(self.made("component"))
        tile = self.tile_of(component, "location_in_document", "component")
        self.edit(tile, "location_in_document", None, "component")
        self.undo()
        self.assertTrue(self.exists(component))
        self.assertIn(("component", component, "kept_modified"), self.kept())

    def test_a_component_cited_by_another_record_is_kept(self):
        self.campaign()
        (component,) = set(self.made("component"))
        ResourceXResource.objects.create(
            from_resource=self.stored, to_resource_id=component
        )
        self.undo()
        self.assertTrue(self.exists(component))
        self.assertIn(("component", component, "kept_linked"), self.kept())

    def test_the_report_lists_what_was_kept_and_why(self):
        self.campaign()
        analysis = self.made("analysis")[0]
        ResourceInstance.objects.filter(pk=analysis).update(
            resource_instance_lifecycle_state_id=ACTIVE
        )
        for resource_id, name in zip(self.made("analysis"), ("X01", "X02", "X03")):
            ResourceInstance.objects.filter(pk=resource_id).update(
                descriptors={"en": {"name": f"{name} - f12v"}}
            )
        self.edit(
            self.tile_of(self.made("analysis")[1], "label_of_name"),
            "label_of_name",
            self.string_value("Renamed"),
        )
        self.undo()
        report = undo.report(self.run)
        self.assertEqual(
            report["removed"],
            {
                "analyses": 1,
                "samples": 0,
                "components": 0,
                "tiles": 0,
                "fills": 0,
                "files": 0,
                "manifests": 0,
            },
        )
        entries = {e["id"]: e for e in report["kept"] if e["kind"] == "analysis"}
        self.assertEqual(set(entries), set(self.made("analysis")[:2]))
        self.assertEqual(entries[analysis]["reason"], "kept_published")
        self.assertEqual(entries[analysis]["label"], "Published since: kept.")
        self.assertEqual(entries[analysis]["name"], "X01 - f12v")
        self.assertEqual(entries[self.made("analysis")[1]]["name"], "X02 - f12v")
        self.assertEqual(
            entries[self.made("analysis")[1]]["label"], "Changed since: kept."
        )
        linked = {e["reason"]: e["label"] for e in report["kept"]}
        self.assertEqual(linked["kept_linked"], "Another record refers to it: kept.")
        self.assertEqual(report["failed"], 0)

    def test_the_labels_are_in_the_language_of_the_run(self):
        self.campaign()
        ResourceInstance.objects.filter(pk=self.made("analysis")[0]).update(
            resource_instance_lifecycle_state_id=ACTIVE
        )
        MeasurementRun.objects.filter(pk=self.run.pk).update(language="fr")
        self.undo()
        labels = {e["reason"]: e["label"] for e in undo.report(self.run)["kept"]}
        self.assertEqual(labels["kept_published"], "Publiée depuis : gardée.")
        self.assertEqual(labels["kept_linked"], "Une autre fiche y renvoie : gardée.")


class UserRightsTests(UndoCase):
    def leave_group(self):
        self.user.groups.remove(Group.objects.get(name="Resource Editor"))
        caches["user_permission"].clear()

    def join_group(self):
        self.user.groups.add(Group.objects.get(name="Resource Editor"))
        caches["user_permission"].clear()

    def assert_nothing_undone(self):
        self.assertEqual(self.run.state, "undoing")
        self.assertEqual(self.row_states(), ["written"] * 3)
        self.assertEqual(
            {r.error for r in AnalysisRow.objects.filter(run=self.run)},
            {undo.UNDO_FAILED},
        )
        for resource_id in self.made("analysis") + self.made("component"):
            self.assertTrue(self.exists(resource_id))
        self.assertEqual(
            [r.written.get("undone") for r in AnalysisRow.objects.filter(run=self.run)],
            [None] * 3,
        )

    def test_a_group_left_before_the_undo_removes_nothing_and_a_retry_finishes(self):
        self.campaign()
        self.leave_group()
        self.undo()
        self.assert_nothing_undone()
        self.assertEqual(undo.report(self.run)["failed"], 3)
        self.assertEqual(undo.report(self.run)["kept"], [])
        self.join_group()
        self.assertEqual(undo.reset_failed(self.run), 3)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(set(self.row_states()), {"undone"})
        self.assertFalse(self.exists(self.made("analysis")[0]))

    def test_a_disabled_account_removes_nothing(self):
        self.campaign()
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.run.user.refresh_from_db()
        self.undo()
        self.assert_nothing_undone()

    def test_a_group_left_after_the_rows_leaves_the_components_undecided(self):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        with self.commit_at_once():
            self.assertTrue(undo.undo_run(self.run))
        self.assertEqual(set(self.row_states()), {"undone"})
        pending = self.made("sample") + self.made("component")
        self.assertTrue(pending)
        self.leave_group()
        self.undo()
        self.assertEqual(self.run.state, "undoing")
        for resource_id in pending:
            self.assertTrue(self.exists(resource_id))
        self.assertEqual(self.kept(), [])
        self.join_group()
        self.assertGreater(undo.reset_failed(self.run), 0)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        for resource_id in pending:
            self.assertFalse(self.exists(resource_id))

    def test_the_rights_are_read_once_for_a_chunk(self):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        with (
            mock.patch.object(
                files_writer,
                "permission_group_required",
                wraps=files_writer.permission_group_required,
            ) as spy,
            self.commit_at_once(),
        ):
            self.assertTrue(undo.undo_run(self.run))
        self.assertEqual(self.row_states(), ["undone"] * 3)
        self.assertEqual(spy.call_count, 1)


class HiddenReportTests(UndoCase):
    def hide(self, resource_id):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm(
                "no_access_to_resourceinstance",
                self.user,
                ResourceInstance.objects.get(pk=resource_id),
            )
        caches["user_permission"].clear()

    def kept_campaign(self):
        self.campaign()
        analysis = self.made("analysis")[0]
        ResourceInstance.objects.filter(pk=analysis).update(
            resource_instance_lifecycle_state_id=ACTIVE
        )
        for resource_id in self.made("analysis"):
            ResourceInstance.objects.filter(pk=resource_id).update(
                descriptors={"en": {"name": "X01 - f12v"}}
            )
        self.undo()
        return analysis

    def names(self):
        return {
            e["id"]: e["name"]
            for e in undo.report(self.run)["kept"]
            if e["kind"] == "analysis"
        }

    def test_the_name_of_a_kept_analysis_is_blank_when_it_is_hidden_since(self):
        analysis = self.kept_campaign()
        self.assertEqual(self.names()[analysis], "X01 - f12v")
        self.hide(analysis)
        entry = next(e for e in undo.report(self.run)["kept"] if e["id"] == analysis)
        self.assertEqual(entry["name"], "")
        self.assertEqual(entry["reason"], "kept_published")
        self.assertEqual(entry["label"], "Published since: kept.")

    def test_every_name_is_blank_when_the_document_is_hidden_since(self):
        self.kept_campaign()
        self.hide(self.document.pk)
        self.assertEqual(set(self.names().values()), {""})
        self.assertTrue(self.names())

    def test_the_hidden_set_is_read_once_and_only_for_a_kept_entry(self):
        self.kept_campaign()
        with mock.patch.object(
            undo, "hidden_resource_ids", wraps=undo.hidden_resource_ids
        ) as spy:
            self.assertTrue(undo.report(self.run)["kept"])
        self.assertEqual(spy.call_count, 1)
        AnalysisRow.objects.filter(run=self.run).update(written={})
        with mock.patch.object(undo, "hidden_resource_ids") as spy:
            self.assertEqual(undo.report(self.run)["kept"], [])
        spy.assert_not_called()


class StoredResourceTests(UndoCase):
    def test_a_filled_zone_is_emptied_again(self):
        stored = self.stored_analysis()
        before = self.snapshot(stored)
        row = self.completion(stored)
        (fill,) = self.row_now(row).written["fills"]
        self.assertNotEqual(self.snapshot(stored), before)
        self.undo()
        self.assertEqual(self.snapshot(stored), before)
        self.assertEqual(self.row_now(row).state, "undone")
        tx = files_undo.undo_transaction_id(self.run)
        edit = EditLog.objects.get(tileinstanceid=fill["tile"], transactionid=tx)
        self.assertEqual(
            (edit.edittype, str(edit.userid)), ("tile edit", str(self.user.id))
        )
        self.assertEqual(undo.report(self.run)["removed"]["fills"], 1)

    def test_a_filled_name_someone_corrected_is_kept(self):
        stored = self.stored_analysis(self.string_value("Mine"))
        row = self.completion(stored)
        (name,) = self.values_of(stored, "label_of_name")
        self.assertEqual(name["fr"]["value"], "X05 - f12v")
        self.assertEqual(
            self.row_now(row).written["fills"][0]["resource"], str(stored.pk)
        )
        corrected = copy.deepcopy(name)
        corrected["fr"]["value"] = "Corrigé par un conservateur"
        self.edit(self.tile_of(stored, "label_of_name"), "label_of_name", corrected)
        self.undo()
        ResourceInstance.objects.filter(pk=stored.pk).update(
            descriptors={"fr": {"name": "X05 - f12v"}}
        )
        (after,) = self.values_of(stored, "label_of_name")
        self.assertEqual(
            after.get("fr", {}).get("value"), "Corrigé par un conservateur"
        )
        tile = self.tile_of(stored, "label_of_name")
        self.assertIn(("fill", str(tile.pk), "kept_modified"), self.kept())
        self.assertEqual(self.row_now(row).state, "kept")
        self.assertEqual(self.row_now(row).written["undone"]["outcome"], "kept")
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(undo.report(self.run)["kept"][0]["name"], "X05 - f12v")

    def test_a_month_filled_into_an_empty_date_tile_is_undone_whole(self):
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        date = self.tile_values(
            stored, "analysis", analysis_start_date=None, analysis_end_date=None
        )
        run = self.writing()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            date={"start": "2026-02-01", "end": "2026-02-28"},
        )
        self.drive()
        written = self.row_now(row).written
        self.assertEqual([f["tile"] for f in written["fills"]].count(str(date.pk)), 1)
        filled = TileModel.objects.get(pk=date.pk).data
        self.assertEqual(
            sorted(v for v in filled.values() if v), ["2026-02-01", "2026-02-28"]
        )
        self.undo()
        self.assertEqual(self.kept(), [])
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(self.row_now(row).state, "undone")
        self.assertEqual(
            {v for v in TileModel.objects.get(pk=date.pk).data.values()}, {None}
        )

    def test_a_tile_added_to_a_stored_analysis_is_deleted_while_unchanged(self):
        stored = self.stored_analysis()
        run = self.writing()
        run.project_id = self.p1.pk
        run.save()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            date="2025-11-03",
        )
        self.drive()
        (entry,) = self.row_now(row).written["tiles"]
        self.assertTrue(TileModel.objects.filter(pk=entry["id"]).exists())
        self.undo()
        self.assertFalse(TileModel.objects.filter(pk=entry["id"]).exists())
        tx = files_undo.undo_transaction_id(self.run)
        gone = EditLog.objects.get(
            tileinstanceid=entry["id"], edittype="tile delete", transactionid=tx
        )
        self.assertEqual(str(gone.userid), str(self.user.id))
        self.assertEqual(undo.report(self.run)["removed"]["tiles"], 1)

    def test_an_added_tile_someone_edited_is_kept(self):
        stored = self.stored_analysis()
        run = self.writing()
        run.project_id = self.p1.pk
        run.save()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            date="2025-11-03",
        )
        self.drive()
        (entry,) = self.row_now(row).written["tiles"]
        tile = TileModel.objects.get(pk=entry["id"])
        self.edit(tile, "analysis_by_project", self.refs(self.p1, self.stored))
        self.undo()
        self.assertTrue(TileModel.objects.filter(pk=entry["id"]).exists())
        self.assertIn(("tile", entry["id"], "kept_modified"), self.kept())
        self.assertEqual(self.row_now(row).state, "kept")

    def test_a_tile_that_is_gone_is_nothing_to_undo(self):
        stored = self.stored_analysis()
        run = self.writing()
        run.project_id = self.p1.pk
        run.save()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            date="2025-11-03",
        )
        self.drive()
        (entry,) = self.row_now(row).written["tiles"]
        TileModel.objects.filter(pk=entry["id"]).delete()
        self.undo()
        self.assertEqual(self.row_now(row).state, "undone")
        self.assertEqual(undo.report(self.run)["kept"], [])

    def test_a_stored_resource_the_user_may_no_longer_edit_keeps_its_tiles(self):
        stored = self.stored_analysis()
        before = self.snapshot(stored)
        self.completion(stored)
        after = self.snapshot(stored)
        with mock.patch.object(undo, "user_can_edit_resource", return_value=False):
            self.undo()
        self.assertEqual(self.snapshot(stored), after)
        self.assertNotEqual(after, before)
        self.assertEqual({r for _k, _i, r in self.kept()}, {"not_editable"})

    def test_a_stored_resource_is_indexed_once_after_its_fields_are_put_back(self):
        stored = self.stored_analysis()
        self.completion(stored)
        self.batch.reset_mock()
        self.undo()
        self.assertEqual(self.batched(), [str(stored.pk)])


class AddedParentTileTests(UndoCase):
    def written_under_a_blank_parent(self):
        group = NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="1")
        Node.objects.create(
            nodeid=uuid.uuid4(),
            graph=self.graphs["analysis"],
            nodegroup=group,
            name="wrapper",
            alias="wrapper",
            datatype="string",
            istopnode=False,
        )
        CardModel.objects.create(
            cardid=uuid.uuid4(),
            name="wrapper",
            graph=self.graphs["analysis"],
            nodegroup=group,
            active=True,
            visible=True,
        )
        NodeGroup.objects.filter(
            pk=self.nodes[("analysis", "analysis_start_date")].nodegroup_id
        ).update(parentnodegroup_id=group.pk)
        publish_graph(self.graphs["analysis"])
        stored = self.stored_analysis()
        TileModel.objects.filter(
            pk=self.tile_of(stored, "analysis_start_date").pk
        ).delete()
        run = self.writing()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            date="2026-02-12",
        )
        self.drive()
        self.assertEqual(self.run.state, "written")
        added = {t["role"]: t["id"] for t in self.row_now(row).written["tiles"]}
        self.assertEqual(sorted(added), ["date", "parent"])
        child = TileModel.objects.get(pk=added["date"])
        self.assertEqual(str(child.parenttile_id), added["parent"])
        return row, stored, added

    def test_a_child_changed_since_is_kept_with_the_parent_tile_it_hangs_under(self):
        row, stored, added = self.written_under_a_blank_parent()
        child = TileModel.objects.get(pk=added["date"])
        self.edit(child, "analysis_start_date", "2030-01-01")
        self.undo()
        self.assertTrue(TileModel.objects.filter(pk=added["date"]).exists())
        self.assertTrue(TileModel.objects.filter(pk=added["parent"]).exists())
        self.assertIn(("tile", added["date"], "kept_modified"), self.kept())
        self.assertIn(("tile", added["parent"], "kept_modified"), self.kept())
        self.assertEqual(self.row_now(row).state, "kept")

    def test_a_tile_someone_added_under_the_parent_tile_keeps_it_and_stays(self):
        row, stored, added = self.written_under_a_blank_parent()
        child = TileModel.objects.get(pk=added["date"])
        foreign = TileModel.objects.create(
            tileid=uuid.uuid4(),
            resourceinstance_id=stored.pk,
            nodegroup_id=child.nodegroup_id,
            parenttile_id=added["parent"],
            data=copy.deepcopy(child.data),
        )
        self.undo()
        self.assertFalse(TileModel.objects.filter(pk=added["date"]).exists())
        self.assertTrue(TileModel.objects.filter(pk=added["parent"]).exists())
        self.assertTrue(TileModel.objects.filter(pk=foreign.pk).exists())
        self.assertIn(("tile", added["parent"], "kept_modified"), self.kept())
        self.assertEqual(self.row_now(row).state, "kept")

    def test_an_untouched_child_and_its_parent_tile_are_removed(self):
        row, stored, added = self.written_under_a_blank_parent()
        self.undo()
        self.assertFalse(
            TileModel.objects.filter(pk__in=[added["date"], added["parent"]]).exists()
        )
        self.assertEqual(self.row_now(row).state, "undone")


class FilesTests(UndoCase):
    def test_the_files_are_undone_first_by_the_measurement_undo(self):
        self.campaign()
        files = File.objects.count()
        item = self.deposit(self.rows[0])
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.run.refresh_from_db()
        self.drive()
        analysis = self.row_now(self.rows[0]).written["analysis"]
        item.refresh_from_db()
        self.assertEqual(File.objects.count(), files + 1)
        self.assertEqual(item.state, "written")
        self.assertEqual(self.file_tiles(analysis).count(), 1)
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        with (
            self.commit_at_once(),
            mock.patch.object(
                files_undo, "undo_run", wraps=files_undo.undo_run
            ) as whole,
        ):
            self.assertTrue(undo.undo_run(self.run))
        whole.assert_not_called()
        item.refresh_from_db()
        self.assertEqual(item.state, "removed")
        self.assertEqual(self.file_tiles(analysis).count(), 0)
        self.assertEqual(set(self.row_states()), {"written"})
        self.assertEqual(self.run.state, "undoing")
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(self.exists(analysis))
        self.assertEqual(File.objects.count(), files)
        self.assertEqual(undo.report(self.run)["removed"]["files"], 1)

    def test_an_edited_file_tile_keeps_the_item_and_its_analysis(self):
        self.campaign()
        item = self.deposit(self.rows[0])
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.run.refresh_from_db()
        self.drive()
        analysis = self.row_now(self.rows[0]).written["analysis"]
        (tile,) = self.file_tiles(analysis)
        TileModel.objects.filter(pk=tile.pk).update(
            data={**tile.data, "someone": "touched"}
        )
        self.undo()
        item.refresh_from_db()
        self.assertEqual(item.state, "kept")
        self.assertTrue(self.exists(analysis))
        self.assertIn(("tile", str(tile.pk), "kept_modified"), self.kept())
        self.assertIn(("analysis", analysis, "kept_modified"), self.kept())
        self.assertEqual(self.run.state, "undone")

    def test_a_failed_file_undo_holds_the_rows_until_a_retry(self):
        self.campaign()
        self.deposit(self.rows[0])
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.run.refresh_from_db()
        self.drive()
        with mock.patch.object(files_undo, "undo_analysis", side_effect=ValueError):
            self.undo()
        self.assertEqual(self.run.state, "undoing")
        self.assertEqual(set(self.row_states()), {"written"})
        self.assertEqual(undo.report(self.run)["failed"], 1)
        self.assertEqual(undo.reset_failed(self.run), 1)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(set(self.row_states()), {"undone"})

    def test_a_files_run_is_undone_by_the_measurement_undo_only(self):
        run = self.writing()
        MeasurementRun.objects.filter(pk=run.pk).update(kind="files", state="undoing")
        run.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "wrong_kind"):
            undo.undo_run(run)
        self.assertEqual(intake.task_for(run), intake.UNDO_TASK)
        self.assertFalse(intake.work_remains(run))
        AnalysisRow.objects.create(
            run=run, position=1, key="k", origin="typed", state="written"
        )
        self.assertFalse(intake.work_remains(run))


class FailureTests(UndoCase):
    def test_a_row_whose_undo_fails_stays_written_and_is_retried(self):
        self.campaign()
        analyses = self.made("analysis")
        failing = analyses[1]
        real = Resource.delete

        def delete(resource, *args, **kwargs):
            if str(resource.pk) == failing:
                raise RuntimeError("boom")
            return real(resource, *args, **kwargs)

        with mock.patch.object(Resource, "delete", autospec=True, side_effect=delete):
            self.undo()
        self.assertEqual(self.run.state, "undoing")
        rows = {r.position: r for r in AnalysisRow.objects.filter(run=self.run)}
        failed = [r for r in rows.values() if r.error == "undo_failed"]
        self.assertEqual([r.written["analysis"] for r in failed], [failing])
        self.assertEqual(failed[0].state, "written")
        self.assertTrue(self.exists(failing))
        self.assertTrue(TileModel.objects.filter(resourceinstance_id=failing))
        self.assertFalse(self.exists(analyses[0]))
        self.assertFalse(self.exists(analyses[2]))
        self.assertTrue(self.exists(self.made("component")[0]))
        self.assertEqual(undo.report(self.run)["failed"], 1)
        self.assertFalse(intake.awaits_end_step(self.run))
        self.assertEqual(undo.reset_failed(self.run), 1)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(set(self.row_states()), {"undone"})
        self.assertFalse(self.exists(failing))

    def test_a_failure_after_the_delete_puts_the_resource_back_in_the_index(self):
        self.campaign()
        failing = self.made("analysis")[0]
        with mock.patch.object(
            undo.AnalysisRow, "save", side_effect=RuntimeError("boom")
        ):
            self.undo()
        self.assertTrue(self.exists(failing))
        self.assertIn(failing, self.batched())

    def test_the_time_limit_rolls_the_row_back_and_is_raised(self):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        with mock.patch.object(
            Resource, "delete", autospec=True, side_effect=SoftTimeLimitExceeded
        ):
            with self.commit_at_once(), self.assertRaises(SoftTimeLimitExceeded):
                undo.undo_run(self.run)
        self.assertEqual(set(self.row_states()), {"written"})
        self.assertEqual(
            AnalysisRow.objects.filter(run=self.run, error="undo_failed").count(), 0
        )
        self.assertEqual(self.undo(), 3)

    def test_a_row_that_cannot_be_decided_is_not_taken_again_in_the_same_run(self):
        self.campaign()
        with mock.patch.object(undo, "_verdict", side_effect=RuntimeError("boom")):
            calls = self.undo()
        self.assertLess(calls, 5)
        self.assertEqual(self.run.state, "undoing")


class LockOrderTests(UndoCase):
    def test_a_row_is_undone_under_the_lock_order_of_the_write(self):
        self.campaign()
        stored = self.stored_analysis()
        self.completion_in_run(stored)
        row = AnalysisRow.objects.filter(run=self.run, state="written").order_by(
            "-position"
        )[0]
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        facts, drafts = undo._facts(self.run), draft_state_id_set()
        with CaptureQueriesContext(connection) as queries:
            undo._undo_row(self.run, row.pk, facts, drafts, set())
        locks = [
            q["sql"]
            for q in queries.captured_queries
            if "FOR UPDATE" in q["sql"] or "FOR NO KEY UPDATE" in q["sql"]
        ]
        tables = [
            next(
                t
                for t in ("ms_measurement_run", "ms_analysis_row", "resource_instances")
                if f'FROM "{t}"' in sql
            )
            for sql in locks
            if any(
                f'FROM "{t}"' in sql
                for t in ("ms_measurement_run", "ms_analysis_row", "resource_instances")
            )
        ]
        self.assertEqual(
            tables[:3], ["ms_measurement_run", "ms_analysis_row", "resource_instances"]
        )
        resources = [s for s in locks if 'FROM "resource_instances"' in s][0]
        self.assertIn("NO KEY UPDATE", resources)
        self.assertIn("ORDER BY", resources)

    def completion_in_run(self, stored):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.run.refresh_from_db()
        self.row(
            self.run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            position=position(),
        )
        self.drive()


class DispatchTests(UndoCase):
    def test_the_task_of_an_analyses_run_in_undoing_is_the_analysis_one(self):
        run = self.writing()
        MeasurementRun.objects.filter(pk=run.pk).update(state="undoing")
        run.refresh_from_db()
        self.assertEqual(intake.task_for(run), intake.ANALYSIS_UNDO_TASK)
        self.assertEqual(intake.ANALYSIS_UNDO_TASK, "manuspectrum.analysis_undo")

    def test_a_written_row_is_work_for_an_undoing_run(self):
        run = self.writing()
        MeasurementRun.objects.filter(pk=run.pk).update(state="undoing")
        run.refresh_from_db()
        self.assertFalse(intake.work_remains(run))
        row = self.row(run)
        AnalysisRow.objects.filter(pk=row.pk).update(state="written")
        self.assertTrue(intake.work_remains(run))
        AnalysisRow.objects.filter(pk=row.pk).update(error="undo_failed")
        self.assertFalse(intake.work_remains(run))

    def test_a_row_that_failed_its_undo_waits_for_a_retry_not_a_worker(self):
        run = self.writing()
        MeasurementRun.objects.filter(pk=run.pk).update(state="undoing")
        run.refresh_from_db()
        self.assertTrue(intake.awaits_end_step(run))
        row = self.row(run)
        AnalysisRow.objects.filter(pk=row.pk).update(
            state="written", error="undo_failed"
        )
        self.assertFalse(intake.awaits_end_step(run))

    def test_the_task_runs_the_analysis_undo_and_keeps_its_chain(self):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        with mock.patch.object(intake, "send") as send, self.commit_at_once():
            tasks.analysis_undo_task.run(str(self.run.pk))
        send.assert_called_once_with(intake.ANALYSIS_UNDO_TASK, self.run.pk)
        self.assertEqual(self.row_states().count("undone"), 3)
        MeasurementItem.objects.filter(run=self.run).delete()


class ImagesUndoTests(ImagesPhaseCase, UndoCase):
    def imaged(self, *names, **cells):
        """An imaging row written to the end, with two layer tiles under its manifest tile."""
        self.with_layers()
        self.run = self.writing()
        row = self.imaging(
            self.run, *(names or ("X05-2 Ca K.tif",)), point="a", **cells
        )
        self.drive()
        self.assertEqual(self.row_now(row).error, "")
        return row

    def layers_of(self, row):
        return [
            t["id"] for t in self.row_now(row).written["tiles"] if t["role"] == "layer"
        ]

    def test_an_undo_removes_the_file_of_a_call_killed_in_the_view(self):
        class Killed(BaseException):
            pass

        self.run = self.writing()
        self.imaging(self.run, "X05-2 Ca K.tif", point="a")
        self.get.side_effect = Killed()
        with self.commit_at_once(), self.assertRaises(Killed):
            while writer.write_run(self.run):
                pass
        self.assertEqual(File.objects.count(), self.files_before + 1)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(File.objects.count(), self.files_before)
        self.assertEqual(self.uploaded(), [])

    def test_a_row_whose_images_failed_is_undone_and_the_run_ends_undone(self):
        self.with_layers()
        self.run = self.writing()
        row = self.imaging(self.run, "X05-2 Ca K.tif", point="a")
        self.get.side_effect = requests.ConnectionError("down")
        self.drive()
        self.assertEqual(self.row_now(row).error, "image_service")
        analysis = self.row_now(row).written["analysis"]
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(self.exists(analysis))
        self.assertEqual(self.row_states(), ["undone"])

    def test_a_created_analysis_goes_with_its_manifest_its_file_rows_and_bytes(self):
        row = self.imaged("X05-2 Ca K.tif", "X05-2 Fe K.tif")
        self.assertEqual(len(self.uploaded()), 2)
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertFalse(IIIFManifest.objects.exists())
        self.assertEqual(File.objects.count(), self.files_before)
        self.assertEqual(self.uploaded(), [])
        self.assertFalse(self.exists(self.row_now(row).written["analysis"]))
        self.assertEqual(undo.report(self.run)["removed"]["manifests"], 1)

    def test_an_edited_layer_keeps_the_analysis_and_its_manifest(self):
        row = self.imaged("X05-2 Ca K.tif")
        layer = TileModel.objects.get(pk=self.layers_of(row)[0])
        TileModel.objects.filter(pk=layer.pk).update(data={**layer.data, "x": 1})
        self.undo()
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(File.objects.count(), self.files_before + 1)
        self.assertEqual(len(self.uploaded()), 1)
        self.assertTrue(self.exists(self.row_now(row).written["analysis"]))
        self.assertEqual(self.row_states(), ["kept"])

    def test_a_canvas_that_carries_an_annotation_keeps_the_manifest_and_says_why(self):
        row = self.imaged("X05-2 Ca K.tif")
        service = self.canvases(self.manifest_of(row))[0]["images"][0]["resource"][
            "service"
        ]["@id"]
        with mock.patch.object(
            VwAnnotation.objects, "all", return_value=[mock.Mock(canvas=service)]
        ):
            self.undo()
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(len(self.uploaded()), 1)
        self.assertFalse(self.exists(self.row_now(row).written["analysis"]))
        (kept,) = undo.report(self.run)["kept"]
        self.assertEqual(kept["kind"], "manifest")
        self.assertEqual(kept["reason"], "manifest_annotated")
        self.assertEqual(self.row_states(), ["kept"])
        self.assertEqual(self.run.state, "undone")

    def test_a_stored_analysis_loses_its_layers_then_its_manifest_tile_then_the_manifest(
        self,
    ):
        self.with_layers()
        self.run = self.writing()
        row = self.imaging(self.run, "X05-2 Ca K.tif", analysis_id=self.stored.pk)
        self.drive()
        self.assertEqual(len(self.layers_of(row)), 2)
        self.undo()
        self.assertEqual(self.tiles_of(self.stored, "chemical_imaging_manifest"), [])
        self.assertFalse(TileModel.objects.filter(pk__in=self.layers_of(row)).exists())
        self.assertFalse(IIIFManifest.objects.exists())
        self.assertEqual(self.uploaded(), [])
        self.assertTrue(self.exists(self.stored.pk))
        self.assertEqual(self.row_states(), ["undone"])

    def test_a_stored_analysis_with_an_edited_layer_keeps_that_layer_the_manifest_tile_and_the_manifest(
        self,
    ):
        self.with_layers()
        self.run = self.writing()
        row = self.imaging(self.run, "X05-2 Ca K.tif", analysis_id=self.stored.pk)
        self.drive()
        first, second = self.layers_of(row)
        edited = TileModel.objects.get(pk=first)
        TileModel.objects.filter(pk=first).update(data={**edited.data, "x": 1})
        self.undo()
        self.assertTrue(TileModel.objects.filter(pk=first).exists())
        self.assertFalse(TileModel.objects.filter(pk=second).exists())
        self.assertEqual(
            len(self.tiles_of(self.stored, "chemical_imaging_manifest")), 1
        )
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(len(self.uploaded()), 1)
        self.assertEqual(self.row_states(), ["kept"])

    def test_a_manifest_the_row_changed_since_is_kept(self):
        row = self.imaged("X05-2 Ca K.tif")
        manifest = self.manifest_of(row)
        manifests.add(
            self.run,
            manifest,
            MeasurementItem.objects.get(row=self.imaging(self.run, "X06-1 Cu K.png")),
        )
        self.undo()
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(
            [(k["kind"], k["reason"]) for k in undo.report(self.run)["kept"]],
            [("manifest", "kept_modified")],
        )

    def test_a_manifest_another_record_names_is_kept(self):
        row = self.imaged("X05-2 Ca K.tif")
        manifest = self.manifest_of(row)
        self.tile(
            self.stored, "chemical_imaging_manifest", f"/manifest/{manifest.globalid}"
        )
        self.undo()
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.assertEqual(
            [(k["kind"], k["reason"]) for k in undo.report(self.run)["kept"]],
            [("manifest", "kept_linked")],
        )

    def test_a_manifest_made_before_its_tile_goes_with_the_row(self):
        self.run = self.writing()
        row = self.imaging(self.run, "X05-2 Ca K.tif", "X05-2 Fe K.tif", point="a")
        real = manifests.create

        def stopping(*args, **kwargs):
            found = real(*args, **kwargs)
            MeasurementRun.objects.filter(pk=self.run.pk).update(stop_requested=True)
            return found

        with mock.patch.object(manifests, "create", stopping):
            with self.commit_at_once():
                while writer.write_run(self.run):
                    pass
        self.assertFalse(self.row_now(row).written["manifest"]["done"])
        self.assertEqual(IIIFManifest.objects.count(), 1)
        self.undo()
        self.assertFalse(IIIFManifest.objects.exists())
        self.assertEqual(self.uploaded(), [])
        self.assertEqual(self.run.state, "undone")

    def test_the_document_manifest_the_run_started_goes_with_the_undo_unless_a_tile_names_it(
        self,
    ):
        self.run = self.writing()
        self.imaging(self.run, "X05-2 Ca K.tif", point="a")
        self.drive()
        loose = manifests.create(
            self.run,
            "loose",
            MeasurementItem.objects.get(row=self.imaging(self.run, "loose.tif")),
        )
        tx = uuid.uuid5(self.run.transaction_id, "document-manifest")

        def started(label):
            globalid = uuid.uuid4()
            return IIIFManifest.objects.create(
                label=label,
                globalid=globalid,
                url=f"/manifest/{globalid}",
                manifest={"sequences": [{"canvases": []}]},
                transactionid=tx,
            )

        unattached, attached = started("started"), started("attached")
        node = Node.objects.filter(datatype="manifest").first()
        TileModel.objects.create(
            resourceinstance=self.stored,
            nodegroup_id=node.nodegroup_id,
            data={str(node.nodeid): attached.url},
        )
        self.undo()
        self.assertFalse(IIIFManifest.objects.filter(pk=loose.pk).exists())
        self.assertFalse(IIIFManifest.objects.filter(pk=unattached.pk).exists())
        self.assertTrue(IIIFManifest.objects.filter(pk=attached.pk).exists())
        self.assertEqual(IIIFManifest.objects.count(), 1)

    def test_a_row_whose_manifest_removal_fails_is_rolled_back_and_retried(self):
        row = self.imaged("X05-2 Ca K.tif")
        with mock.patch.object(manifests, "remove", side_effect=RuntimeError("x")):
            self.undo()
        self.assertEqual(self.row_now(row).state, "written")
        self.assertTrue(self.exists(self.row_now(row).written["analysis"]))
        self.assertEqual(self.row_now(row).error, "undo_failed")
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        undo.reset_failed(self.run)
        self.undo()
        self.assertFalse(IIIFManifest.objects.exists())
        self.assertEqual(self.run.state, "undone")


class UndoAgainstWriteTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        UndoCase.setUpTestData()
        self.case = UndoCase("setUp")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_an_undo_and_a_write_on_one_analysis_both_finish_and_leave_it_whole(self):
        case = self.case
        stored = case.stored_analysis()
        before = case.snapshot(stored)
        run_a = case.writing()
        case.run = run_a
        row_a = case.row(
            run_a,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            position=position(),
        )
        case.drive()
        self.assertEqual(case.row_now(row_a).written["action"], "complete")
        MeasurementRun.objects.filter(pk=run_a.pk).update(state="undoing")
        run_a.refresh_from_db()
        run_b = case.writing()
        run_b.project_id = case.p1.pk
        run_b.save()
        row_b = case.row(
            run_b,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            date="2025-11-03",
        )
        for n in range(3):
            case.new_row(run_b, code=f"B{n}", point=f"b{n}")
        undoing = threading.Event()
        real_row = undo._row_undo
        real_execute = writer._execute

        def row_undo(*args, **kwargs):
            undoing.set()
            return real_row(*args, **kwargs)

        def execute(*args, **kwargs):
            undoing.wait(timeout=3)
            return real_execute(*args, **kwargs)

        def undo_all():
            try:
                calls = 0
                while undo.undo_run(run_a) and calls < 20:
                    calls += 1
            finally:
                connection.close()

        def write_all():
            try:
                calls = 0
                while writer.write_run(run_b) and calls < 20:
                    calls += 1
            finally:
                connection.close()

        with (
            mock.patch.object(undo, "_row_undo", row_undo),
            mock.patch.object(writer, "_execute", execute),
        ):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(undo_all), pool.submit(write_all)]
                for future in futures:
                    future.result(timeout=90)
        row_a = AnalysisRow.objects.get(pk=row_a.pk)
        self.assertEqual(row_a.error, "")
        self.assertIn(row_a.state, ("undone", "kept"))
        run_a.refresh_from_db()
        self.assertEqual(run_a.state, "undone")
        self.assertEqual(
            sorted(
                AnalysisRow.objects.filter(run=run_b).values_list("state", flat=True)
            ),
            ["written"] * 4,
        )
        self.assertEqual(len(case.tiles_of(stored, "analysis_by_project")), 1)
        after = case.snapshot(stored)
        project = [t.pk for t in case.tiles_of(stored, "analysis_by_project")]
        rest = {k: v for k, v in after.items() if k != str(project[0])}
        if row_a.state == "undone":
            self.assertEqual(rest, before)
        else:
            self.assertTrue(row_a.written["undone"]["kept"])


class ReportCountTests(ApiCase):
    def test_a_file_pair_is_one_file_in_the_report_as_in_the_plan_and_the_summary(self):
        run = self.make_batch(state="undone")
        for name, stored in (("a.mca", ["f1", "f2"]), ("b.mca", ["f3", "f4"])):
            item = self.measure(run, name)
            MeasurementItem.objects.filter(pk=item.pk).update(
                state="removed",
                written={"files": stored, "undone": {"outcome": "removed"}},
            )
        self.assertEqual(undo.report(run)["removed"]["files"], 2)
