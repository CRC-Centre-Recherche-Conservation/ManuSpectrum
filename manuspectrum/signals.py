"""Signal receivers of the project, connected by ``ManuspectrumConfig.ready()``.

Every model receiver drops a cache entry once the writing transaction
commits: a reader landing between the write and the commit would otherwise
memoise the old rows again. The logout receiver revokes the IIIF tokens of
the session at once. The manifest receiver registers the remote manifests
that annotations name once the save commits; it drops no cache.
"""

import logging

from django.contrib.auth.models import Group, User
from django.contrib.auth.signals import user_logged_out
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save
from django.dispatch import receiver
from guardian.models import GroupObjectPermission, UserObjectPermission

from arches.app.models.models import (
    File,
    FunctionXGraph,
    GraphXPublishedGraph,
    Node,
    TileModel,
)
from arches.app.models.tile import Tile

from manuspectrum.accounts.embargo import record_grant
from manuspectrum.accounts.lockout import current_request
from manuspectrum.functions.resource_summary import SUMMARY_FUNCTION_ID, forget_config
from manuspectrum.accounts.retention import send_deactivation_notice
from manuspectrum.iiif import frame_writes
from manuspectrum.iiif.tokens import revoke
from manuspectrum.models import SiteNotice
from manuspectrum.permissions.shared_records import (
    SharedRecordPermission,
    is_shared_pk,
)
from manuspectrum.utils import manifest_registry
from manuspectrum.utils.budget import upstream_budget
from manuspectrum.utils.public_visibility import ANONYMOUS_USERNAME, forget_visibility
from manuspectrum.views import site_notice
from manuspectrum.views.spectrum_preview import file_record_key
from manuspectrum.views.summary_service import SLUG_CACHE_KEY, graph_index_key

logger = logging.getLogger("manuspectrum.manifests")

MANIFEST_REGISTRATION_BUDGET = 30


@receiver([post_save, post_delete], sender=GraphXPublishedGraph)
def drop_summary_graph_slugs(sender, instance, **kwargs):
    """Drop the memoised slug map and the graph's index when a publication is written or removed."""
    keys = [SLUG_CACHE_KEY, graph_index_key(instance.graph_id)]
    transaction.on_commit(lambda: cache.delete_many(keys))


@receiver([post_save, post_delete], sender=SiteNotice)
def refresh_site_notice(sender, instance, **kwargs):
    """Store the fresh announcement payload and rewrite its snapshot once the write commits."""
    transaction.on_commit(site_notice.refresh)


@receiver(pre_save, sender=UserObjectPermission)
@receiver(pre_save, sender=GroupObjectPermission)
def refuse_grant_on_shared_record(sender, instance, raw=False, **kwargs):
    """Refuse a new object grant on a shared record (``permissions.shared_records``).

    Covers a single-object, single-identity write: ``guardian.shortcuts.assign_perm``
    with one record and one identity, ``objects.create`` and ``save()``.
    Guardian's list and QuerySet forms, ``bulk_create`` and raw SQL send no
    signal, and a ``raw`` save (fixtures) is skipped; the system check reports
    what they leave.
    """
    if raw or not instance._state.adding or not instance.content_type_id:
        return
    content_type = ContentType.objects.get_for_id(instance.content_type_id)
    if content_type.model == "resourceinstance" and is_shared_pk(instance.object_pk):
        raise SharedRecordPermission()


@receiver([post_save, post_delete], sender=UserObjectPermission)
@receiver([post_save, post_delete], sender=GroupObjectPermission)
def drop_summary_restriction_counts(sender, **kwargs):
    """Drop the restriction counts and the visibility memos when an object grant changes."""
    transaction.on_commit(forget_visibility)


@receiver(post_save, sender=UserObjectPermission)
@receiver(post_save, sender=GroupObjectPermission)
def record_restriction_on_grant(sender, instance, created, **kwargs):
    """Record who restricted a resource, once the grant's transaction commits.

    Only a grant to the visitor or to one of its groups on a resource instance
    can restrict it. The request user is the one who set it; the daily pass
    records restrictions written outside a request with no setter.
    """
    if not created or not instance.content_type_id:
        return
    if ContentType.objects.get_for_id(instance.content_type_id).model != (
        "resourceinstance"
    ):
        return
    grantee = getattr(instance, "user", None) or getattr(instance, "group", None)
    transaction.on_commit(
        lambda: record_grant(instance.object_pk, grantee, current_request())
    )


@receiver(pre_save, sender=User)
def remember_user_was_active(sender, instance, update_fields=None, **kwargs):
    """Capture whether the account was active before this save."""
    instance._was_active = None
    if instance.pk is None or (update_fields and "is_active" not in update_fields):
        return
    instance._was_active = (
        User.objects.filter(pk=instance.pk).values_list("is_active", flat=True).first()
    )


@receiver(post_save, sender=User)
def notify_user_deactivated(sender, instance, created, **kwargs):
    """Mail the user once their account goes from active to inactive.

    The retention pass marks its own save (`skip_deactivation_notice`) and
    sends nothing here; `anonymous` and accounts without an address are
    skipped by the mail itself. `QuerySet.update()` sends no signal.
    """
    was_active, instance._was_active = getattr(instance, "_was_active", None), None
    if (
        created
        or not was_active
        or instance.is_active
        or getattr(instance, "skip_deactivation_notice", False)
        or instance.username == ANONYMOUS_USERNAME
    ):
        return
    transaction.on_commit(lambda: send_deactivation_notice(instance))


@receiver(m2m_changed, sender=User.groups.through)
@receiver(m2m_changed, sender=User.user_permissions.through)
@receiver(m2m_changed, sender=Group.permissions.through)
def drop_visibility_on_membership(sender, action, **kwargs):
    """Drop the visibility memos when a reader's groups or model permissions change.

    A group carries the model permissions behind ``read_nodegroup`` and the
    object grants its members inherit.
    """
    if action in ("post_add", "post_remove", "post_clear"):
        transaction.on_commit(forget_visibility)


@receiver(post_delete, sender=FunctionXGraph)
def drop_detached_summary_config(sender, instance, **kwargs):
    """Drop the configuration and the stamp once a summary attachment is gone.

    Attachment rows are deleted by the ``summary-config`` DELETE, the
    function manager's delete, the deletion of a graph (a draft included)
    or of a function, and the restoration of a graph from a serialized
    state (designer publish, model-history restore, graph or package
    import), which deletes each attachment and writes it again
    (arches/app/models/graph.py:571-592, 674-675). ``Graph.save()`` on a
    graph loaded from the database leaves the rows in place.
    """
    if str(instance.function_id) == str(SUMMARY_FUNCTION_ID):
        graph_id = instance.graph_id
        transaction.on_commit(lambda: forget_config(graph_id))


@receiver(post_delete, sender=File)
def drop_deleted_file_record(sender, instance, **kwargs):
    """Stop serving the preview of a file once its row is gone.

    Covers a file removed from a file-list, and a tile or a resource deleted
    with its files: the ORM cascade sends ``post_delete`` for each row.
    """
    key = file_record_key(instance.pk)
    transaction.on_commit(lambda: cache.delete(key))


@receiver(user_logged_out)
def revoke_iiif_tokens(sender, request=None, **kwargs):
    """End the IIIF tokens and access cookie of the session signing out of Arches."""
    session = getattr(request, "session", None)
    revoke(getattr(session, "session_key", None))


def register_annotation_manifests(tile_id, user_id, manifests):
    """Register each ``{URL: [canvas ids]}`` of ``manifests`` in ``iiif_manifests``.

    Runs after the annotation's transaction committed, under one write budget.
    A refused registration is logged as a warning and never raised; an
    unexpected error is logged and swallowed, since the annotation is already
    saved. One line per URL on ``manuspectrum.manifests``; no account name or
    address is logged.
    """
    with upstream_budget(MANIFEST_REGISTRATION_BUDGET, kind="write"):
        for url, canvases in manifests.items():
            extra = {"tile": tile_id, "user_id": user_id, "url": url}
            try:
                _row, outcome = manifest_registry.register_remote_manifest(
                    url, expected_service=canvases[0] if canvases else None
                )
            except manifest_registry.ManifestRegistrationError as exc:
                logger.warning(
                    "manifest not registered (%s): %s",
                    exc.reason,
                    url,
                    extra={**extra, "outcome": exc.reason},
                )
            except Exception:
                logger.exception(
                    "manifest registration failed: %s",
                    url,
                    extra={**extra, "outcome": "error"},
                )
            else:
                level = (
                    logging.INFO
                    if outcome == manifest_registry.REGISTERED
                    else logging.DEBUG
                )
                logger.log(
                    level,
                    "manifest %s: %s",
                    outcome,
                    url,
                    extra={**extra, "outcome": outcome},
                )


@receiver(pre_save, sender=Tile)
@receiver(pre_save, sender=TileModel)
def stamp_annotation_frames(sender, instance, raw=False, update_fields=None, **kwargs):
    """Stamp the image frame on the annotation zones a tile is about to store.

    Looks at ``data`` and at the value of every provisional edit; a tile
    holding no FeatureCollection costs no query. The rule is
    ``frames.stamp_collection``; the zones of an image not known yet are
    stamped once the save commits (``frame_writes.resolve_pending``). A value
    of an unexpected shape is left as it came.
    """
    instance.__dict__.pop("_ms_annotation_nodes", None)
    instance.__dict__.pop("_ms_pending_frames", None)
    if raw:
        return
    if update_fields is not None and not {"data", "provisionaledits"} & set(
        update_fields
    ):
        return
    holders = frame_writes.holders(instance)
    if not holders:
        return
    pending = frame_writes.stamp_instance(instance, holders)
    if not pending:
        return
    if not transaction.get_connection().in_atomic_block:
        logger.debug(
            "zones of tile %s left for the command: no transaction", instance.pk
        )
        return
    if isinstance(instance, Tile):
        instance._ms_pending_frames = pending
        return
    schedule_frame_resolution(instance.pk, pending)


def schedule_frame_resolution(tile_id, pending):
    """Resolve the frames of *pending* once the transaction commits."""
    tile_id = str(tile_id)
    transaction.on_commit(
        lambda: frame_writes.resolve_pending(tile_id, pending), robust=True
    )


@receiver(post_save, sender=Tile)
def register_manifests_of_annotations(sender, instance, raw=False, **kwargs):
    """Register, once the save commits, the remote manifests that annotations of the tile reference.

    Reads the approved ``instance.data`` only (a provisional edit is not in
    it) and the FeatureCollections held by ``annotation`` nodes. The Arches
    viewer lists registered manifests by label; ``properties.manifest`` is
    never rewritten.
    """
    if raw:
        return
    candidates = manifest_registry.annotation_manifests(instance.data)
    if not candidates:
        return
    annotation_nodes = getattr(instance, "_ms_annotation_nodes", None)
    if annotation_nodes is None:
        annotation_nodes = {
            str(nodeid)
            for nodeid in Node.objects.filter(
                nodeid__in=list(candidates), datatype="annotation"
            ).values_list("nodeid", flat=True)
        }
    manifests = {}
    for nodeid, urls in candidates.items():
        if nodeid in annotation_nodes:
            for url, canvases in urls.items():
                known = manifests.setdefault(url, [])
                known.extend(c for c in canvases if c not in known)
    if not manifests:
        return
    request = current_request()
    user = getattr(request, "user", None)
    user_id = (
        getattr(user, "pk", None) if getattr(user, "is_authenticated", False) else None
    )
    tile_id = str(instance.tileid)
    transaction.on_commit(
        lambda: register_annotation_manifests(tile_id, user_id, manifests),
        robust=True,
    )


@receiver(post_save, sender=Tile)
def resolve_frames_of_annotations(sender, instance, raw=False, **kwargs):
    """Schedule the frame resolution ``stamp_annotation_frames`` left for this tile.

    Connected after ``register_manifests_of_annotations``, so on commit the
    manifests are registered before a refused image host is estimated from
    its registered canvas size.
    """
    pending = instance.__dict__.pop("_ms_pending_frames", None)
    if pending and not raw:
        schedule_frame_resolution(instance.pk, pending)
