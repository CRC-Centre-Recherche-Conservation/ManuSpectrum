"""Shared records carry no per-record permission (``permissions.shared_records``).

Usage:
    python manage.py test tests.test_shared_records --settings="tests.test_settings"
"""

import io
import json
from unittest import mock

import guardian.shortcuts
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.core.management import call_command
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import resolve, reverse
from guardian.models import GroupObjectPermission, UserObjectPermission

from arches.app.models.models import GraphModel, ResourceInstance
from arches.app.models.resource import Resource
from arches.app.utils import permission_backend as apb

from manuspectrum.checks import check_shared_record_grants
from manuspectrum.permissions.middleware import SharedRecordPermissionMiddleware
from manuspectrum.permissions.shared_records import (
    SharedRecordPermission,
    grantable,
    is_shared,
    is_shared_pk,
    shared_records_with_grants,
)
from tests.explorer_fixtures import ACTIVE

LIFECYCLE = "7e3cce56-fbfb-4a4b-8e83-59b9f9e7cb75"
NO_ACCESS = "no_access_to_resourceinstance"
CODENAMES = (
    NO_ACCESS,
    "view_resourceinstance",
    "change_resourceinstance",
    "delete_resourceinstance",
)
GUARDED = ("document",)


class SharedRecordCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.graphs = {
            slug: GraphModel.objects.create(
                name=slug,
                slug=slug,
                isresource=True,
                is_active=True,
                resource_instance_lifecycle_id=LIFECYCLE,
            )
            for slug in ("document", "analysis")
        }
        cls.group = Group.objects.create(name="Shared records group")
        cls.user = User.objects.create_user("shared_user", password="pw")
        cls.content_type = ContentType.objects.get(
            app_label="models", model="resourceinstance"
        )

    def new(self, slug):
        return ResourceInstance.objects.create(
            graph=self.graphs[slug], resource_instance_lifecycle_state_id=ACTIVE
        )

    def old_grant(self, resource, codename=NO_ACCESS, identity=None):
        """A grant written without any signal, as one that predates the guard."""
        identity = identity or self.group
        model = (
            GroupObjectPermission
            if isinstance(identity, Group)
            else UserObjectPermission
        )
        field = "group" if isinstance(identity, Group) else "user"
        model.objects.bulk_create(
            [
                model(
                    **{field: identity},
                    permission=Permission.objects.get(
                        codename=codename, content_type=self.content_type
                    ),
                    content_type=self.content_type,
                    object_pk=str(resource.pk),
                )
            ]
        )

    def grant_count(self, resource):
        pk = str(resource.pk)
        return (
            GroupObjectPermission.objects.filter(object_pk=pk).count()
            + UserObjectPermission.objects.filter(object_pk=pk).count()
        )


@override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
class AssignPermTests(SharedRecordCase):
    def test_each_codename_is_refused_on_a_shared_record_for_user_and_group(self):
        shared = self.new("document")
        for codename in CODENAMES:
            for identity in (self.user, self.group):
                with self.subTest(codename=codename, identity=type(identity).__name__):
                    with self.assertRaises(SharedRecordPermission):
                        apb.assign_perm(codename, identity, shared)
        self.assertEqual(self.grant_count(shared), 0)

    def test_a_grant_on_another_model_succeeds(self):
        analysis = self.new("analysis")
        for codename in CODENAMES:
            apb.assign_perm(codename, self.user, analysis)
            apb.assign_perm(codename, self.group, analysis)
        self.assertEqual(self.grant_count(analysis), 8)

    def test_a_queryset_keeps_only_the_non_shared_records(self):
        shared, other = self.new("document"), self.new("analysis")
        apb.assign_perm(
            NO_ACCESS,
            self.group,
            ResourceInstance.objects.filter(pk__in=[shared.pk, other.pk]),
        )
        self.assertEqual(self.grant_count(shared), 0)
        self.assertEqual(self.grant_count(other), 1)

    def test_a_list_keeps_only_the_non_shared_records(self):
        shared, other = self.new("document"), self.new("analysis")
        apb.assign_perm(NO_ACCESS, self.group, [shared, other])
        self.assertEqual(self.grant_count(shared), 0)
        self.assertEqual(self.grant_count(other), 1)

    def test_an_empty_queryset_and_an_empty_list_do_nothing(self):
        shared = self.new("document")
        apb.assign_perm(NO_ACCESS, self.user, ResourceInstance.objects.none())
        self.assertEqual(self.grant_count(shared), 0)
        apb.assign_perm(
            NO_ACCESS,
            self.user,
            ResourceInstance.objects.filter(graph__slug="document"),
        )
        self.assertEqual(self.grant_count(shared), 0)
        apb.assign_perm(NO_ACCESS, self.user, [])
        self.assertEqual(self.grant_count(shared), 0)

    def test_a_resource_subclass_is_refused_too(self):
        shared = self.new("document")
        with self.assertRaises(SharedRecordPermission):
            apb.assign_perm(NO_ACCESS, self.user, Resource.objects.get(pk=shared.pk))

    def test_anything_else_is_returned_untouched(self):
        for value in (None, self.group, "text"):
            self.assertIs(grantable(value), value)

    def test_remove_perm_still_removes_a_grant_that_predates_the_guard(self):
        shared = self.new("document")
        self.old_grant(shared)
        apb.remove_perm(NO_ACCESS, self.group, shared)
        self.assertEqual(self.grant_count(shared), 0)

    def test_the_new_user_path_grants_no_access_on_non_shared_records_only(self):
        shared, other = self.new("document"), self.new("analysis")
        self.old_grant(shared)
        self.old_grant(other)
        with mock.patch.object(Resource, "index"):
            newcomer = User.objects.create_user("newcomer", password="pw")
        granted = set(
            UserObjectPermission.objects.filter(user=newcomer).values_list(
                "object_pk", "permission__codename"
            )
        )
        self.assertEqual(granted, {(str(other.pk), NO_ACCESS)})


@override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
class DirectWriteTests(SharedRecordCase):
    def test_guardian_assign_perm_is_refused_on_a_shared_record(self):
        shared = self.new("document")
        for identity in (self.user, self.group):
            with self.assertRaises(SharedRecordPermission):
                guardian.shortcuts.assign_perm(NO_ACCESS, identity, shared)
        self.assertEqual(self.grant_count(shared), 0)

    def test_objects_create_is_refused_on_a_shared_record(self):
        shared = self.new("document")
        permission = Permission.objects.get(
            codename=NO_ACCESS, content_type=self.content_type
        )
        with self.assertRaises(SharedRecordPermission):
            UserObjectPermission.objects.create(
                user=self.user,
                permission=permission,
                content_type=self.content_type,
                object_pk=str(shared.pk),
            )
        with self.assertRaises(SharedRecordPermission):
            GroupObjectPermission.objects.create(
                group=self.group,
                permission=permission,
                content_type=self.content_type,
                object_pk=str(shared.pk),
            )

    def test_a_direct_grant_on_another_model_is_written(self):
        analysis = self.new("analysis")
        guardian.shortcuts.assign_perm(NO_ACCESS, self.user, analysis)
        self.assertEqual(self.grant_count(analysis), 1)

    def test_a_pk_that_is_not_a_uuid_or_names_nothing_is_not_shared(self):
        for pk in (
            "not-a-uuid",
            "",
            "7a1c3f80-5d21-4e63-9b0a-2c4f8e1d6a01",
            None,
            1.5,
            [1],
            {"a": 1},
            -1,
            10**40,
        ):
            self.assertFalse(is_shared_pk(pk), pk)

    def test_saving_an_existing_grant_is_not_refused(self):
        shared = self.new("document")
        self.old_grant(shared, identity=self.user)
        row = UserObjectPermission.objects.get(object_pk=str(shared.pk))
        row.save()

    def test_bulk_create_is_not_stopped_and_the_check_reports_it(self):
        shared = self.new("document")
        self.old_grant(shared)
        self.assertEqual(shared_records_with_grants(), [str(shared.pk)])


@override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
class PermissionTabTests(SharedRecordCase):
    def setUp(self):
        self.editor = User.objects.create_superuser("tab_admin", password="pw")
        self.editor.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(self.editor)
        self.url = reverse("resource_permission_data")

    def body(self, resource):
        return json.dumps(
            {
                "selectedIdentities": [
                    {
                        "type": "group",
                        "id": self.group.pk,
                        "selectedPermissions": [{"codename": NO_ACCESS}],
                    }
                ],
                "selectedInstances": [{"resourceinstanceid": str(resource.pk)}],
                "instanceid": str(resource.pk),
            }
        )

    def test_a_superuser_is_refused_on_a_shared_record_with_a_readable_body(self):
        shared = self.new("document")
        response = self.client.post(
            self.url, self.body(shared), content_type="application/json"
        )
        self.assertEqual(response.status_code, 403)
        payload = response.json()
        self.assertEqual(payload["title"], "Permissions not saved")
        self.assertIn("shared", payload["message"])
        self.assertFalse(payload["success"])
        self.assertEqual(self.grant_count(shared), 0)

    def post(self, payload, client=None):
        return (client or self.client).post(
            self.url, json.dumps(payload), content_type="application/json"
        )

    def payload(self, instances, identities):
        return {
            "selectedIdentities": identities,
            "selectedInstances": [{"resourceinstanceid": str(r.pk)} for r in instances],
        }

    def identity(self, identity, *codenames):
        return {
            "type": "group" if isinstance(identity, Group) else "user",
            "id": identity.pk,
            "selectedPermissions": [{"codename": c} for c in codenames],
        }

    def test_a_refused_apply_removes_none_of_the_older_grants_and_does_not_index(self):
        shared = self.new("document")
        self.old_grant(shared, identity=self.user)
        self.old_grant(shared)
        payload = self.payload(
            [shared],
            [self.identity(self.user), self.identity(self.group, NO_ACCESS)],
        )
        with mock.patch.object(Resource, "index") as index:
            response = self.post(payload)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.grant_count(shared), 2)
        index.assert_not_called()

    def test_a_non_editor_and_an_anonymous_caller_get_the_view_answer_only(self):
        shared = self.new("document")
        self.old_grant(shared)
        with mock.patch.object(Resource, "index"):
            outsider = User.objects.create_user("tab_outsider", password="pw")
        payload = self.payload([shared], [self.identity(self.group, NO_ACCESS)])
        signed_in = self.client_class()
        signed_in.force_login(outsider)
        for client in (signed_in, self.client_class()):
            response = self.post(payload, client)
            self.assertNotEqual(response.get("Content-Type"), "application/json")
            self.assertEqual(self.grant_count(shared), 1)

    def test_a_malformed_or_unexpected_body_is_left_to_the_view(self):
        shared = self.new("document")
        middleware = SharedRecordPermissionMiddleware(lambda request: HttpResponse())
        bodies = [
            b"not json",
            b"[]",
            b"null",
            b"{}",
            json.dumps({"selectedInstances": 1, "selectedIdentities": 2}).encode(),
            json.dumps(
                {"selectedInstances": ["x"], "selectedIdentities": ["y"]}
            ).encode(),
            json.dumps(
                {
                    "selectedInstances": [{"resourceinstanceid": str(shared.pk)}],
                    "selectedIdentities": [{"id": 1}],
                }
            ).encode(),
        ]
        for instances in ([{"x": 1}], "abc", [None]):
            bodies.append(
                json.dumps(
                    {
                        "selectedInstances": instances,
                        "selectedIdentities": [self.identity(self.group, NO_ACCESS)],
                    }
                ).encode()
            )
        for body in bodies:
            request = RequestFactory().post(
                self.url, body, content_type="application/json"
            )
            request.user = self.editor
            request.resolver_match = resolve(self.url)
            with self.subTest(body=body):
                self.assertIsNone(middleware.process_view(request, None, (), {}))
        control = RequestFactory().post(
            self.url,
            json.dumps(self.payload([shared], [self.identity(self.group, NO_ACCESS)])),
            content_type="application/json",
        )
        control.user = self.editor
        control.resolver_match = resolve(self.url)
        self.assertEqual(
            middleware.process_view(control, None, (), {}).status_code, 403
        )

    def test_an_integer_instance_id_is_read_as_the_core_view_reads_it(self):
        shared = self.new("document")
        self.old_grant(shared, identity=self.user)
        self.old_grant(shared)
        payload = self.payload(
            [shared], [self.identity(self.user), self.identity(self.group, NO_ACCESS)]
        )
        payload["selectedInstances"] = [{"resourceinstanceid": shared.pk.int}]
        with mock.patch.object(Resource, "index") as index:
            response = self.post(payload)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.grant_count(shared), 2)
        index.assert_not_called()

    def test_one_shared_instance_among_several_refuses_the_whole_apply(self):
        first, last = self.new("analysis"), self.new("document")
        payload = self.payload([first, last], [self.identity(self.group, NO_ACCESS)])
        with mock.patch.object(Resource, "index") as index:
            response = self.post(payload)
        self.assertEqual(response.status_code, 403)
        index.assert_not_called()
        self.assertEqual(self.grant_count(first), 0)
        self.assertEqual(self.grant_count(last), 0)

    def test_the_same_post_succeeds_on_another_model(self):
        analysis = self.new("analysis")
        with mock.patch.object(Resource, "index"):
            response = self.client.post(
                self.url, self.body(analysis), content_type="application/json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            GroupObjectPermission.objects.filter(
                object_pk=str(analysis.pk), permission__codename=NO_ACCESS
            ).exists()
        )

    def test_applying_with_every_box_unticked_removes_a_grant_that_predates_the_guard(
        self,
    ):
        shared = self.new("document")
        self.old_grant(shared)
        body = json.loads(self.body(shared))
        body["selectedIdentities"][0]["selectedPermissions"] = []
        with mock.patch.object(Resource, "index"):
            response = self.client.post(
                self.url, json.dumps(body), content_type="application/json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.grant_count(shared), 0)

    def test_the_delete_endpoint_removes_a_grant_that_predates_the_guard(self):
        shared = self.new("document")
        self.old_grant(shared)
        with mock.patch.object(Resource, "index"):
            response = self.client.delete(
                self.url, self.body(shared), content_type="application/json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.grant_count(shared), 0)


class MiddlewareTests(TestCase):
    def middleware(self):
        return SharedRecordPermissionMiddleware(lambda request: HttpResponse())

    def test_another_permission_denied_is_left_alone(self):
        request = RequestFactory().get("/")
        self.assertIsNone(
            self.middleware().process_exception(request, PermissionDenied("no"))
        )
        self.assertIsNone(self.middleware().process_exception(request, ValueError()))

    def test_a_shared_record_refusal_becomes_a_json_403(self):
        request = RequestFactory().get("/")
        response = self.middleware().process_exception(
            request, SharedRecordPermission()
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)["title"], "Permissions not saved")

    def test_the_middleware_is_registered(self):
        from django.conf import settings

        self.assertIn(
            "manuspectrum.permissions.middleware.SharedRecordPermissionMiddleware",
            settings.MIDDLEWARE,
        )


class CheckTests(SharedRecordCase):
    def run_check(self):
        return check_shared_record_grants(None, ["default"])

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
    def test_silent_when_the_read_fails(self):
        with mock.patch(
            "manuspectrum.permissions.shared_records.shared_records_with_grants",
            side_effect=DatabaseError,
        ):
            self.assertEqual(self.run_check(), [])

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
    def test_one_warning_with_the_count_when_an_older_grant_exists(self):
        shared = self.new("document")
        self.old_grant(shared)
        self.old_grant(shared, identity=self.user)
        self.old_grant(self.new("analysis"))
        messages = self.run_check()
        self.assertEqual([m.id for m in messages], ["manuspectrum.W006"])
        self.assertIn("1 shared record(s)", messages[0].msg)
        self.assertIn(str(shared.pk), messages[0].msg)

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
    def test_silent_without_a_grant_on_a_shared_record(self):
        self.old_grant(self.new("analysis"))
        self.new("document")
        self.assertEqual(self.run_check(), [])

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=())
    def test_silent_with_the_setting_empty(self):
        self.old_grant(self.new("document"))
        self.assertEqual(self.run_check(), [])

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
    def test_at_most_five_ids_are_named(self):
        records = [self.new("document") for _ in range(7)]
        for record in records:
            self.old_grant(record)
        message = self.run_check()[0].msg
        self.assertIn("7 shared record(s)", message)
        self.assertEqual(sum(str(r.pk) in message for r in records), 5)

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
    def test_the_check_runs_with_migrate_style_checks(self):
        self.old_grant(self.new("document"))
        err = io.StringIO()
        call_command(
            "check", database=["default"], tags=["database"], stderr=err, stdout=err
        )
        self.assertIn("manuspectrum.W006", err.getvalue())


@override_settings(SHARED_RECORD_GRAPH_SLUGS=GUARDED)
class GrantListingTests(SharedRecordCase):
    def test_a_resource_instance_with_no_graph_is_not_shared(self):
        self.assertFalse(is_shared(ResourceInstance()))

    def test_a_grant_row_with_a_pk_that_is_not_a_uuid_is_skipped(self):
        shared = self.new("document")
        self.old_grant(shared)
        permission = Permission.objects.get(
            codename=NO_ACCESS, content_type=self.content_type
        )
        GroupObjectPermission.objects.bulk_create(
            [
                GroupObjectPermission(
                    group=self.group,
                    permission=permission,
                    content_type=self.content_type,
                    object_pk="not-a-uuid",
                )
            ]
        )
        self.assertEqual(shared_records_with_grants(), [str(shared.pk)])

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=())
    def test_nothing_is_listed_with_the_setting_empty(self):
        self.old_grant(self.new("document"))
        self.assertEqual(shared_records_with_grants(), [])


class SettingTests(SharedRecordCase):
    def test_the_production_default_names_the_five_models(self):
        import manuspectrum.settings as base
        from manuspectrum.observability.metrics import RESOURCE_MODELS

        self.assertEqual(
            base.SHARED_RECORD_GRAPH_SLUGS,
            ("document", "component", "group", "person", "place"),
        )
        for slug in base.SHARED_RECORD_GRAPH_SLUGS:
            self.assertIn(slug, RESOURCE_MODELS)

    @override_settings(SHARED_RECORD_GRAPH_SLUGS=())
    def test_with_the_setting_empty_the_guard_does_nothing(self):
        shared = self.new("document")
        apb.assign_perm(NO_ACCESS, self.group, shared)
        guardian.shortcuts.assign_perm(NO_ACCESS, self.user, shared)
        apb.assign_perm(NO_ACCESS, self.user, [shared])
        self.assertEqual(self.grant_count(shared), 2)
