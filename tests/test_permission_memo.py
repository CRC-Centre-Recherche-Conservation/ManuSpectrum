"""The request memo of the project permission framework.

Usage:
    python manage.py test tests.test_permission_memo --settings="tests.test_settings"
"""

import threading
from concurrent.futures import ThreadPoolExecutor

from django.contrib.auth.models import Group, User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from arches.app.models.models import Node, NodeGroup, ResourceInstance
from arches.app.permissions.arches_default_allow import (
    ArchesDefaultAllowPermissionFramework,
)
from arches.app.utils.permission_backend import assign_perm

from manuspectrum.permissions.default_allow import (
    ManuSpectrumDefaultAllowPermissionFramework,
)
from manuspectrum.permissions.memo import (
    current,
    prefetch,
    resource_permission_memo,
)
from tests.explorer_fixtures import ACTIVE, ExplorerCase
from tests.test_measurement_catalogue import RETIRED


def answers(framework, user, rows):
    found = {}
    for row in rows:
        found[(row.pk, "read")] = bool(
            framework.user_can_read_resource(user, resource=row)
        )
        found[(row.pk, "edit")] = bool(
            framework.user_can_edit_resource(user, resource=row)
        )
    return found


class MemoEquivalenceTests(ExplorerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.analyses_rows = [
            cls.new_resource("analysis", name, state=state)
            for name, state in (
                ("A", ACTIVE),
                ("B", ACTIVE),
                ("C", ACTIVE),
                ("D", RETIRED),
                ("E", ACTIVE),
            )
        ]
        a, b, c = cls.analyses_rows[:3]
        editors = Group.objects.get(name="Resource Editor")
        cls.admin = User.objects.create_superuser("memo_admin", password="pw")
        cls.denied = User.objects.create_user("memo_denied", password="pw")
        cls.denied.groups.add(editors)
        cls.group_denied = User.objects.create_user("memo_group_denied", password="pw")
        cls.group_denied.groups.add(editors)
        cls.holding = Group.objects.create(name="memo holding")
        cls.group_denied.groups.add(cls.holding)
        cls.granted = User.objects.create_user("memo_granted", password="pw")
        cls.nodegroup_denied = User.objects.create_user("memo_ng", password="pw")
        cls.nodegroup_denied.groups.add(editors)
        with cls.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", cls.denied, a)
            assign_perm("no_access_to_resourceinstance", cls.holding, b)
            assign_perm("view_resourceinstance", cls.granted, c)
            assign_perm("change_resourceinstance", cls.granted, c)
            for group in NodeGroup.objects.filter(
                pk__in=Node.objects.filter(graph=cls.graphs["analysis"]).values(
                    "nodegroup_id"
                )
            ):
                assign_perm("no_access_to_nodegroup", cls.nodegroup_denied, group)

    @staticmethod
    def loaded(rows):
        return list(
            ResourceInstance.objects.filter(pk__in=[r.pk for r in rows])
            .select_related("resource_instance_lifecycle_state")
            .order_by("pk")
        )

    def users(self):
        return [
            self.admin,
            self.editor,
            self.denied,
            self.group_denied,
            self.granted,
            self.nodegroup_denied,
            User.objects.get(username="anonymous"),
        ]

    def test_every_answer_equals_the_core_framework(self):
        rows = self.analyses_rows
        for user in self.users():
            core = answers(ArchesDefaultAllowPermissionFramework(), user, rows)
            with resource_permission_memo(user):
                prefetch(rows)
                memo = answers(
                    ManuSpectrumDefaultAllowPermissionFramework(), user, rows
                )
            self.assertEqual(memo, core, user.username)

    def test_the_cost_does_not_grow_with_the_analyses(self):
        framework = ManuSpectrumDefaultAllowPermissionFramework()
        extra = [self.new_resource("analysis", f"X{i}") for i in range(9)]
        extra = self.loaded(extra)
        rows_all = self.loaded(self.analyses_rows)
        for user in (self.editor, self.denied):
            with resource_permission_memo(user):
                prefetch(rows_all)
                answers(framework, user, rows_all)
            counts = []
            for rows in (rows_all[:1] + extra[:3], rows_all[:1] + extra):
                with resource_permission_memo(user):
                    with CaptureQueriesContext(connection) as queries:
                        prefetch(rows)
                        answers(framework, user, rows)
                counts.append(len(queries))
            self.assertEqual(counts[0], counts[1], user.username)

    def test_another_user_inside_the_memo_gets_the_core_answers(self):
        rows = self.analyses_rows
        core = answers(ArchesDefaultAllowPermissionFramework(), self.denied, rows)
        with resource_permission_memo(self.editor):
            prefetch(rows)
            self.assertIsNone(current(self.denied))
            self.assertIsNone(current(self.holding))
            found = answers(
                ManuSpectrumDefaultAllowPermissionFramework(), self.denied, rows
            )
        self.assertEqual(found, core)

    def test_prefetch_outside_a_memo_runs_no_query(self):
        with self.assertNumQueries(0):
            prefetch(self.analyses_rows)

    def test_the_memo_closes_on_exit_and_on_error(self):
        with resource_permission_memo(self.editor):
            self.assertIsNotNone(current(self.editor))
        self.assertIsNone(current(self.editor))
        with self.assertRaises(RuntimeError):
            with resource_permission_memo(self.editor):
                raise RuntimeError("view failed")
        self.assertIsNone(current(self.editor))


class MemoContextTests(TestCase):
    def test_opening_a_memo_runs_no_query(self):
        with self.assertNumQueries(0):
            with resource_permission_memo(User(pk=1)):
                pass

    def test_each_thread_sees_only_its_own_memo(self):
        barrier = threading.Barrier(8)

        def work(i):
            with resource_permission_memo(User(pk=i + 1)):
                barrier.wait()
                own = current(User(pk=i + 1)).user_id
                other = current(User(pk=(i + 1) % 8 + 1))
            return own, other, current(User(pk=i + 1))

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(work, range(8)))
        for i, (own, other, after) in enumerate(results):
            self.assertEqual(own, i + 1)
            self.assertIsNone(other)
            self.assertIsNone(after)
