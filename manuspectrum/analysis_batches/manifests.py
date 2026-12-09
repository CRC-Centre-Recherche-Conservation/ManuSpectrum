"""Arches' Image Service Manager view, called from a task for one staged image.

The campaign never copies the view's rule (canvas ids, labels, the ``info.json``
read, the manifest body): ``create`` and ``add`` build the request the view reads
and call the project's ``ManifestManagerView`` (``views/manifest_manager.py``, its
group guard included) with one image per call.

The request is a bare ``HttpRequest``: its host is the one of
``PUBLIC_SERVER_ADDRESS`` and its scheme that address's, whatever the worker's
environment and ``SECURE_PROXY_SSL_HEADER`` hold, so the canvas ids and the
manifest ``@id`` are the public ones. ``request.user`` is the run's user,
``transaction_id`` the run's, and the staged file is passed under its source
name (the canvas label is its stem, which the imaging-layers rule reads).

The view is not atomic: it writes the ``File`` row and the bytes before the
``info.json`` read. A failed call is cleaned by the view itself, by the exact
stored name it recorded. A killed call leaves them: the caller journals the
name (*on_stored*) and ``forget_inflight`` removes it later.

Refusals are ``measurement_files.writer.Refused`` with ``not_permitted`` (the
user left the groups), ``image_service`` (Cantaloupe did not answer or the view
failed) or ``image_format`` (an extension the view skips).
"""

import json
import logging
import os
import re
import uuid
from urllib.parse import urlsplit

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files import File as StagedFile
from django.db import transaction
from django.db.models import Q, TextField
from django.db.models.functions import Cast
from django.http import HttpRequest, QueryDict
from django.utils.datastructures import MultiValueDict

from arches.app.models.models import (
    File,
    IIIFManifest,
    IIIFManifestValidationError,
    Node,
    TileModel,
)

from manuspectrum.constants.analysis_batches import MANIFEST_SUFFIXES
from manuspectrum.measurement_files import staging
from manuspectrum.measurement_files.writer import Refused
from manuspectrum.models import AnalysisRow
from manuspectrum.observability import metrics
from manuspectrum.views.manifest_manager import ManifestManagerView, forget_stored

logger = logging.getLogger(__name__)

ACCEPTED = MANIFEST_SUFFIXES
"""Extensions the core view turns into a canvas (it skips the others silently)."""

_CANVAS_FILE = re.compile(r"/canvas/(?P<id>[0-9a-fA-F-]{36})\.json$")


class _PublicRequest(HttpRequest):
    """A request that says it came in through the public address."""

    def __init__(self, scheme):
        super().__init__()
        self._public_scheme = scheme

    def _get_scheme(self):
        return self._public_scheme


def _request(run, post, path):
    public = urlsplit(settings.PUBLIC_SERVER_ADDRESS)
    request = _PublicRequest(public.scheme)
    request.method = "POST"
    request.META["HTTP_HOST"] = public.netloc
    request.META["SERVER_NAME"] = public.hostname
    request.user = run.user
    request.POST = QueryDict(mutable=True)
    request.POST.update({"transaction_id": str(run.transaction_id), **post})
    request.POST._mutable = False
    request.FILES = MultiValueDict({"files": [path]})
    return request


def _staged_path(run, item):
    directory = staging.run_dir(run.id)
    name = item.staged_name
    if not name or os.path.basename(name) != name:
        raise Refused("image_service")
    return directory / name


def _call(run, item, post, on_stored=None):
    """One call of the view with *item*'s bytes; returns the parsed answer.

    *on_stored* receives the stored name of the image before the view reads its
    ``info.json``. The view removes the files of a failed call itself; a call
    cut by the soft time limit is re-raised once they are removed.
    """
    name = item.source_name
    if os.path.splitext(name)[1].lower() not in ACCEPTED:
        raise Refused("image_format")
    with open(_staged_path(run, item), "rb") as handle:
        request = _request(run, post, StagedFile(handle, name=name))
        try:
            response = ManifestManagerView.as_view(on_stored=on_stored)(request)
        except PermissionDenied:
            raise Refused("not_permitted")
        except SoftTimeLimitExceeded:
            raise
        except Exception:
            logger.exception("The Image Service Manager view failed")
            raise Refused("image_service")
    if response.status_code != 200:
        raise Refused("image_service")
    return json.loads(response.content)


def create(run, title, item, on_stored=None) -> IIIFManifest:
    """A new manifest titled *title* with *item* as its first canvas."""
    answer = _call(
        run,
        item,
        {"operation": "create", "manifest_title": title or item.source_name},
        on_stored,
    )
    return IIIFManifest.objects.get(globalid=answer["globalid"])


def add(run, manifest, item, on_stored=None) -> IIIFManifest:
    """*item* as one more canvas of *manifest* (sequential: the view rewrites the whole JSON)."""
    count = canvas_count(manifest)
    _call(run, item, {"manifest": manifest.url}, on_stored)
    manifest.refresh_from_db()
    if canvas_count(manifest) <= count:
        raise Refused("image_service")
    return manifest


def canvas_count(manifest) -> int:
    """How many canvases *manifest* holds."""
    return len(
        ((manifest.manifest or {}).get("sequences") or [{}])[0].get("canvases", [])
    )


def files_of(manifest) -> list[File]:
    """The ``File`` rows of the canvases of *manifest*, named by their canvas ids."""
    ids = []
    for canvas in ((manifest.manifest or {}).get("sequences") or [{}])[0].get(
        "canvases", []
    ):
        found = _CANVAS_FILE.search(canvas.get("@id", ""))
        if found:
            ids.append(uuid.UUID(found["id"]))
    return list(File.objects.filter(pk__in=ids, tile__isnull=True))


def remove(manifest) -> str:
    """Delete *manifest* and its ``File`` rows (Arches' ``post_delete`` receiver removes their bytes).

    ``"in_use"`` and nothing removed when a canvas carries an annotation (the
    manifest's own rule, ``IIIFManifest.delete``).
    """
    files = files_of(manifest)
    with transaction.atomic():
        try:
            manifest.delete()
        except IIIFManifestValidationError:
            return "in_use"
        File.objects.filter(pk__in=[row.pk for row in files]).delete()
        transaction.on_commit(lambda: metrics.analysis_image("removed"))
    return "removed"


def leftovers(run, known=()) -> list[IIIFManifest]:
    """Manifests carrying the run's transaction id that no row's journal names.

    *known* lists other global ids to leave out (a manifest the run keeps).
    """
    named = {str(value) for value in known}
    for written in AnalysisRow.objects.filter(run=run).values_list(
        "written", flat=True
    ):
        globalid = ((written or {}).get("manifest") or {}).get("globalid")
        if globalid:
            named.add(str(globalid))
    return [
        manifest
        for manifest in IIIFManifest.objects.filter(
            transactionid=run.transaction_id
        ).order_by("pk")
        if str(manifest.globalid) not in named
    ]


def named_elsewhere(globalid) -> bool:
    """Whether a tile of a manifest node names the manifest *globalid*, in its data or in a pending provisional edit."""
    nodegroups = Node.objects.filter(datatype="manifest").values("nodegroup_id")
    needle = str(globalid)
    return (
        TileModel.objects.filter(nodegroup_id__in=nodegroups)
        .annotate(
            text=Cast("data", TextField()),
            pending=Cast("provisionaledits", TextField()),
        )
        .filter(Q(text__contains=needle) | Q(pending__contains=needle))
        .exists()
    )


def forget_inflight(run, rows=None) -> None:
    """Remove the file a call the rows' journals show interrupted had stored, and clear the journals' ``manifest.inflight``.

    A journal's ``manifest.inflight`` is the stored name of the image the view
    was reading when the call stopped. The file stays when a canvas of a
    manifest of the run names it (the call had finished). A name is acted on
    once: the key is removed from every journal handled, so a later upload under
    the same name is never taken for the interrupted one.
    """
    rows = list(AnalysisRow.objects.filter(run=run) if rows is None else rows)
    handled = [
        row
        for row in rows
        if ((row.written or {}).get("manifest") or {}).get("inflight")
    ]
    if not handled:
        return
    names = [row.written["manifest"]["inflight"] for row in handled]
    live = {
        row.path.name
        for manifest in IIIFManifest.objects.filter(transactionid=run.transaction_id)
        for row in files_of(manifest)
    }
    forget_stored(
        [n for n in names if f"{settings.UPLOADED_FILES_DIR}/{n}" not in live]
    )
    for row in handled:
        row.written["manifest"].pop("inflight")
        row.save(update_fields=["written", "updated_at"])


def document_transaction(run) -> uuid.UUID:
    """The transaction id the manifest of the run's Document is created under.

    Distinct from the run's own ``transaction_id``, which names what the write
    publishes: the Document's manifest is created outside the run and an undo
    of the write never takes an attached one away.
    """
    return uuid.uuid5(run.transaction_id, "document-manifest")


def remove_unattached(run) -> None:
    """Remove the manifests created under the run's Document transaction that no tile names."""
    for manifest in IIIFManifest.objects.filter(
        transactionid=document_transaction(run)
    ).order_by("pk"):
        if not named_elsewhere(manifest.globalid):
            remove(manifest)
