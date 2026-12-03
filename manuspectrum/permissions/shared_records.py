"""Shared records: resources that carry no per-record permission.

The graph slugs in ``settings.SHARED_RECORD_GRAPH_SLUGS`` name the resource
models whose records everyone sees; who may edit them follows the model-level
group rights. An object grant on such a record, of any codename and to any
user or group, is refused, a superuser included. Removing a grant is never
refused.

This module is the only place that knows the rule. The permission framework
(``default_allow.assign_perm``) filters what it hands to guardian, and a
``pre_save`` receiver (``signals``) refuses a direct write of a new grant row.
``bulk_create`` and raw SQL reach neither, so ``checks`` reports the shared
records that still carry a grant.
"""

import uuid

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import QuerySet
from django.utils.translation import gettext as _
from guardian.models import GroupObjectPermission, UserObjectPermission

from arches.app.models.models import GraphModel, ResourceInstance


class SharedRecordPermission(PermissionDenied):
    """An object permission was asked for a shared record.

    ``title`` and ``message`` are translated when the exception is raised.
    """

    def __init__(self):
        self.title = _("Permissions not saved")
        self.message = _(
            "Records of this model are shared: everyone sees them, and "
            "permissions cannot be set on a single record."
        )
        super().__init__(self.message)


def shared_slugs():
    return tuple(getattr(settings, "SHARED_RECORD_GRAPH_SLUGS", ()))


def is_shared(resource):
    """Whether the resource instance belongs to a shared model."""
    slugs = shared_slugs()
    if not slugs or resource.graph_id is None:
        return False
    return GraphModel.objects.filter(pk=resource.graph_id, slug__in=slugs).exists()


def is_shared_pk(object_pk):
    """Whether ``object_pk`` names a shared record, read as the core view's ``get(pk=…)`` reads it.

    A value that is not a uuid, ``None`` or one naming no resource is not shared.
    """
    slugs = shared_slugs()
    if not slugs:
        return False
    try:
        pk = ResourceInstance._meta.pk.to_python(object_pk)
    except ValidationError:
        return False
    if pk is None:
        return False
    return ResourceInstance.objects.filter(pk=pk, graph__slug__in=slugs).exists()


def grantable(obj):
    """What ``assign_perm`` may be called with.

    A single shared resource instance raises ``SharedRecordPermission``. A
    QuerySet or list of resource instances comes back without its shared
    records. Anything else is returned untouched.
    """
    slugs = shared_slugs()
    if not slugs:
        return obj
    if isinstance(obj, ResourceInstance):
        if is_shared(obj):
            raise SharedRecordPermission()
        return obj
    if isinstance(obj, QuerySet) and issubclass(obj.model, ResourceInstance):
        return obj.exclude(graph__slug__in=slugs)
    if (
        isinstance(obj, list)
        and obj
        and all(isinstance(item, ResourceInstance) for item in obj)
    ):
        shared = set(
            GraphModel.objects.filter(slug__in=slugs).values_list("pk", flat=True)
        )
        return [item for item in obj if item.graph_id not in shared]
    return obj


def shared_records_with_grants():
    """Ids (strings, sorted) of the shared records that carry an object grant."""
    slugs = shared_slugs()
    if not slugs:
        return []
    content_type = ContentType.objects.get(app_label="models", model="resourceinstance")
    granted = set()
    for model in (UserObjectPermission, GroupObjectPermission):
        granted.update(
            model.objects.filter(content_type=content_type)
            .values_list("object_pk", flat=True)
            .distinct()
        )
    pks = []
    for value in granted:
        try:
            pks.append(uuid.UUID(value))
        except ValueError:
            continue
    return sorted(
        str(pk)
        for pk in ResourceInstance.objects.filter(
            pk__in=pks, graph__slug__in=slugs
        ).values_list("pk", flat=True)
    )
