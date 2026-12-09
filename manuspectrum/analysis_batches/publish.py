"""« Publish »: move the resources a campaign created out of Draft, for a reviewer.

A resource the run created keeps the initial lifecycle state Arches gave it
(``drafts`` lists those still in it); only this module changes it, through
``Resource.update_resource_instance_lifecycle_state`` (permission, edit-log row
and index are Arches'). Only the resources the journals of the run's rows
(state ``written`` or ``kept``) say the run created are considered: a
recognised analysis the run completed is never named there.

``publish`` goes Components first, then Samples, then Analyses, one
transaction per resource under its row lock. The target is the one next state
of the resource's current state; none or several leaves the resource, which is
counted in ``left`` with every created resource that is no longer a draft or
whose change failed (logged, the others go on).
"""

import logging

from django.core.exceptions import PermissionDenied
from django.db import transaction

from arches.app.models.models import ResourceInstance
from arches.app.models.resource import Resource
from arches.app.utils.permission_backend import user_is_resource_reviewer

from manuspectrum.analysis_batches import plan
from manuspectrum.models import AnalysisRow
from manuspectrum.utils.public_visibility import draft_state_id_set

logger = logging.getLogger(__name__)

ORDER = ("component", "sample", "analysis")


def _created(run):
    """``[(resource id, model)]`` the run's journals name, Components first, then Samples, then Analyses (one query)."""
    found = []
    rows = AnalysisRow.objects.filter(run=run, state__in=plan.JOURNALED_STATES)
    for journal in rows.order_by("position", "id").values_list("written", flat=True):
        found.extend(
            (made["id"], made["model"]) for made in (journal or {}).get("resources", [])
        )
    return sorted(found, key=lambda pair: ORDER.index(pair[1]))


def _draft_pairs(run, initial):
    """``(drafts as [(id, model)], number of created resources that exist)`` for the draft states *initial*; two queries."""
    created = _created(run)
    states = dict(
        ResourceInstance.objects.filter(pk__in=[i for i, _m in created]).values_list(
            "pk", "resource_instance_lifecycle_state_id"
        )
    )
    states = {str(pk): str(state) for pk, state in states.items()}
    pairs = [(i, m) for i, m in created if states.get(i) in initial]
    return pairs, len(states)


def drafts(run):
    """The ids of the resources the run created that exist and are still in their model's initial state, in publishing order."""
    return [i for i, _model in _draft_pairs(run, draft_state_id_set())[0]]


def _publish_one(user, resource_id, initial):
    """Publish one resource in its own transaction; returns whether it moved.

    The resource is locked and its state read again, so a state changed since
    ``drafts`` was read, or by a second call, leaves it alone.
    """
    with transaction.atomic():
        resource = (
            Resource.objects.select_for_update(of=("self",), no_key=True)
            .select_related("resource_instance_lifecycle_state")
            .filter(pk=resource_id)
            .first()
        )
        if resource is None:
            return False
        current = resource.resource_instance_lifecycle_state
        if str(current.pk) not in initial:
            return False
        following = list(current.next_resource_instance_lifecycle_states.all())
        if len(following) != 1:
            return False
        resource.update_resource_instance_lifecycle_state(user, following[0])
    return True


def publish(run, user):
    """Publish what the run created and *user* may; returns ``{"published": n, "left": n}``.

    Raises ``PermissionDenied`` before any change unless *user* is a reviewer.
    """
    if not user_is_resource_reviewer(user):
        raise PermissionDenied
    initial = draft_state_id_set()
    pairs, existing = _draft_pairs(run, initial)
    published = 0
    for resource_id, _model in pairs:
        try:
            published += _publish_one(user, resource_id, initial)
        except Exception:
            logger.exception("analysis publish: a resource failed")
    return {"published": published, "left": existing - published}
