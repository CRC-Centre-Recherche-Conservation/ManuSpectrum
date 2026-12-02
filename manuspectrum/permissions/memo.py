"""Request-scoped memo of the checks Arches' per-resource permission tests repeat.

``resource_permission_memo(user)`` opens a memo for one user; the project
permission framework (``default_allow.py``) reads it through ``current()``.
Inside the block, ``prefetch(resources)`` loads the object grants of many
resources with guardian's ``ObjectPermissionChecker.prefetch_perms`` (two
queries whatever the count), and the model-level answers and the user's group
names are computed once. The memo answers only for its own user: any other
user or a ``Group`` gets ``None`` from ``current()`` and so the parent
framework's answers. It lives in a ``ContextVar`` reset in ``finally``, so it
never outlives its ``with`` block nor crosses to another thread.
"""

import contextlib
import contextvars
from collections.abc import Iterable

from django.contrib.auth.models import User
from guardian.core import ObjectPermissionChecker

_memo = contextvars.ContextVar("resource_permission_memo", default=None)


class ResourcePermissionMemo:
    def __init__(self, user):
        self.user = user
        self.user_id = user.pk
        self._checker = None
        self.models = {}
        self.groups = None
        self.prefetched = set()

    @property
    def checker(self):
        if self._checker is None:
            self._checker = ObjectPermissionChecker(self.user)
        return self._checker


@contextlib.contextmanager
def resource_permission_memo(user):
    token = _memo.set(ResourcePermissionMemo(user))
    try:
        yield
    finally:
        _memo.reset(token)


def current(user_or_group):
    """The open memo, only for a saved ``User`` that is the memo's own user."""
    memo = _memo.get()
    if memo is None:
        return None
    if (
        isinstance(user_or_group, User)
        and user_or_group.pk is not None
        and user_or_group.pk == memo.user_id
    ):
        return memo
    return None


def prefetch(resources: Iterable) -> None:
    """Load the object grants of the resources not yet prefetched; no-op outside a memo."""
    memo = _memo.get()
    if memo is None:
        return
    rows = [r for r in resources if str(r.pk) not in memo.prefetched]
    if rows:
        memo.checker.prefetch_perms(rows)
        memo.prefetched.update(str(r.pk) for r in rows)
