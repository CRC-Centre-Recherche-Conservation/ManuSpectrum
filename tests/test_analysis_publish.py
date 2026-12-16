"""« Publish »: a reviewer moves what an analyses campaign created out of Draft.

Usage:
    python manage.py test tests.test_analysis_publish --settings=ms82_test_settings --noinput
"""

from unittest import mock

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext

from arches.app.models.models import (
    EditLog,
    ResourceInstance,
    ResourceInstanceLifecycleState,
    ResourceInstanceLifecycleStateToXRef,
)
from arches.app.models.resource import Resource

from manuspectrum.analysis_batches import publish, undo
from manuspectrum.models import AnalysisRow, MeasurementRun
from manuspectrum.utils.public_visibility import anonymous_user, visible_set
from tests.explorer_fixtures import ACTIVE, DRAFT
from tests.test_analysis_plan import position
from tests.test_analysis_undo import UndoCase

ORIGINAL = Resource.update_resource_instance_lifecycle_state


class PublishCase(UndoCase):
    def unpublished(self):
        cache.clear()
        return set(visible_set(anonymous_user()).unpublished)

    def state_of(self, resource_id):
        return str(
            ResourceInstance.objects.get(
                pk=resource_id
            ).resource_instance_lifecycle_state_id
        )

    def everything(self):
        return [i for m in ("component", "sample", "analysis") for i in self.made(m)]

    def publish(self, user=None):
        return publish.publish(self.run, user or self.user)

    def stop_reviewing(self):
        self.user.groups.remove(Group.objects.get(name="Resource Reviewer"))

    def a_stored_draft_completed(self):
        stored = self.stored_analysis()
        ResourceInstance.objects.filter(pk=stored.pk).update(
            resource_instance_lifecycle_state_id=DRAFT
        )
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
        self.assertEqual(self.run.state, "written")
        return stored


class PublishTests(PublishCase):
    def test_a_reviewer_publishes_what_the_campaign_created(self):
        self.campaign()
        created = self.everything()
        self.assertEqual(len(created), 5)
        self.assertEqual(self.unpublished() & set(created), set(created))
        self.assertEqual(set(publish.drafts(self.run)), set(created))
        self.index.reset_mock()
        self.assertEqual(self.publish(), {"published": 5, "left": 0})
        self.assertEqual(self.unpublished() & set(created), set())
        self.assertEqual({self.state_of(i) for i in created}, {ACTIVE})
        self.assertEqual(publish.drafts(self.run), [])

    def test_components_go_first_then_samples_then_analyses(self):
        self.campaign()
        order = []

        def record(resource, user, state):
            order.append(str(resource.pk))
            return ORIGINAL(resource, user, state)

        with mock.patch.object(
            Resource,
            "update_resource_instance_lifecycle_state",
            autospec=True,
            side_effect=record,
        ):
            self.publish()
        self.assertEqual(
            order,
            self.made("component") + self.made("sample") + self.made("analysis"),
        )

    def test_each_published_resource_is_indexed_once_by_arches(self):
        self.campaign()
        self.index.reset_mock()
        self.publish()
        indexed = sorted(str(call.args[0].pk) for call in self.index.call_args_list)
        self.assertEqual(indexed, sorted(self.everything()))

    def test_arches_logs_the_change_under_the_reviewer(self):
        self.campaign()
        self.publish()
        logged = EditLog.objects.filter(
            edittype="update_resource_instance_lifecycle_state"
        )
        self.assertEqual(
            {str(r.resourceinstanceid) for r in logged}, set(self.everything())
        )
        self.assertEqual({str(r.userid) for r in logged}, {str(self.user.id)})

    def test_a_user_who_is_not_a_reviewer_publishes_nothing(self):
        self.campaign()
        self.stop_reviewing()
        with self.assertRaises(PermissionDenied):
            self.publish()
        self.assertEqual({self.state_of(i) for i in self.everything()}, {DRAFT})
        self.assertFalse(
            EditLog.objects.filter(
                edittype="update_resource_instance_lifecycle_state"
            ).exists()
        )

    def test_a_recognised_analysis_the_run_completed_is_not_published(self):
        self.campaign()
        stored = self.a_stored_draft_completed()
        self.assertNotIn(str(stored.pk), self.everything())
        self.assertEqual(self.publish(), {"published": 5, "left": 0})
        self.assertEqual(self.state_of(stored.pk), DRAFT)

    def test_a_second_call_publishes_nothing_more(self):
        self.campaign()
        self.publish()
        self.index.reset_mock()
        self.assertEqual(self.publish(), {"published": 0, "left": 5})
        self.index.assert_not_called()
        self.assertEqual(
            EditLog.objects.filter(
                edittype="update_resource_instance_lifecycle_state"
            ).count(),
            5,
        )

    def test_an_embargoed_analysis_is_published_and_stays_hidden(self):
        self.campaign(embargo=True)
        analyses = set(self.made("analysis"))
        visible = visible_set(anonymous_user())
        self.assertFalse(analyses & set(visible.analyses))
        self.publish()
        self.assertEqual({self.state_of(i) for i in analyses}, {ACTIVE})
        cache.clear()
        self.assertFalse(analyses & set(visible_set(anonymous_user()).analyses))
        self.assertTrue(all(self.grant_of(i).exists() for i in analyses))

    def test_a_resource_someone_already_moved_is_left(self):
        self.campaign()
        moved = self.made("analysis")[0]
        ResourceInstance.objects.filter(pk=moved).update(
            resource_instance_lifecycle_state_id=ACTIVE
        )
        self.assertNotIn(moved, publish.drafts(self.run))
        self.assertEqual(self.publish(), {"published": 4, "left": 1})

    def test_a_state_with_no_next_state_leaves_the_resource(self):
        self.campaign()
        ResourceInstanceLifecycleStateToXRef.objects.filter(
            resource_instance_lifecycle_state_from_id=DRAFT
        ).delete()
        self.assertEqual(self.publish(), {"published": 0, "left": 5})
        self.assertEqual({self.state_of(i) for i in self.everything()}, {DRAFT})

    def test_a_state_with_two_next_states_leaves_the_resource(self):
        self.campaign()
        draft = ResourceInstanceLifecycleState.objects.get(pk=DRAFT)
        other = (
            ResourceInstanceLifecycleState.objects.filter(
                resource_instance_lifecycle=draft.resource_instance_lifecycle
            )
            .exclude(pk__in=[DRAFT, ACTIVE])
            .first()
        )
        self.assertIsNotNone(other)
        ResourceInstanceLifecycleStateToXRef.objects.create(
            resource_instance_lifecycle_state_from=draft,
            resource_instance_lifecycle_state_to=other,
        )
        self.assertEqual(self.publish(), {"published": 0, "left": 5})
        self.assertEqual({self.state_of(i) for i in self.everything()}, {DRAFT})

    def test_a_failure_on_one_resource_leaves_it_and_goes_on(self):
        self.campaign()
        failing = self.made("sample")[0]

        def fails_for_one(resource, user, state):
            if str(resource.pk) == failing:
                raise RuntimeError("secret client text")
            return ORIGINAL(resource, user, state)

        with mock.patch.object(
            Resource,
            "update_resource_instance_lifecycle_state",
            autospec=True,
            side_effect=fails_for_one,
        ):
            with self.assertLogs("manuspectrum.analysis_batches.publish") as logs:
                counts = self.publish()
        self.assertEqual(counts, {"published": 4, "left": 1})
        self.assertEqual(self.state_of(failing), DRAFT)
        (record,) = logs.records
        self.assertEqual(record.getMessage(), "analysis publish: a resource failed")

    def test_the_queries_of_a_publish_do_not_grow_faster_than_the_resources(self):
        self.campaign()
        with CaptureQueriesContext(connection) as five:
            self.publish()
        self.assertLessEqual(len(five), 5 * 16 + 4, len(five))

    def test_a_published_resource_is_kept_when_the_campaign_is_removed(self):
        self.campaign()
        self.publish()
        self.undo()
        for resource_id in self.everything():
            self.assertTrue(self.exists(resource_id))
        reasons = {reason for _kind, _id, reason in self.kept()}
        self.assertEqual(reasons, {"kept_published"})
        self.assertEqual(self.row_states(), ["kept"] * 3)
        self.assertEqual({r.state for r in AnalysisRow.objects.all()}, {"kept"})
