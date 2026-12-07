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

The view is not atomic: a failed ``info.json`` read leaves the ``File`` row and
the bytes it wrote. A failed call removes what it created; the ``File`` rows of
a killed call are not found here.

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

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.files import File as StagedFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.http import HttpRequest, QueryDict
from django.utils.datastructures import MultiValueDict

from arches.app.models.models import File, IIIFManifest, IIIFManifestValidationError

from manuspectrum.constants.analysis_batches import MANIFEST_SUFFIXES
from manuspectrum.measurement_files import staging
from manuspectrum.measurement_files.writer import Refused
from manuspectrum.models import AnalysisRow
from manuspectrum.views.manifest_manager import ManifestManagerView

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


def _stored_like(name):
    """The ``File`` rows a call for *name* may have created, as ``{id: path}``.

    The storage cleans the name and adds a suffix when it is taken.
    """
    stem, extension = os.path.splitext(default_storage.get_valid_name(name))
    prefix = f"{settings.UPLOADED_FILES_DIR}/{stem}"
    return {
        row.pk: row.path.name
        for row in File.objects.filter(path__startswith=prefix)
        if row.path.name.endswith(extension)
    }


def _forget(before, name):
    """Remove the ``File`` rows and bytes a failed call for *name* created."""
    for pk, stored in _stored_like(name).items():
        if pk in before:
            continue
        row = File.objects.get(pk=pk)
        storage = row.path.storage
        row.delete()
        storage.delete(stored)


def _call(run, item, post):
    """One call of the view with *item*'s bytes; returns the parsed answer."""
    name = item.source_name
    if os.path.splitext(name)[1].lower() not in ACCEPTED:
        raise Refused("image_format")
    before = set(_stored_like(name))
    with open(_staged_path(run, item), "rb") as handle:
        request = _request(run, post, StagedFile(handle, name=name))
        try:
            response = ManifestManagerView.as_view()(request)
        except PermissionDenied:
            raise Refused("not_permitted")
        except Exception:
            logger.exception("The Image Service Manager view failed")
            _forget(before, name)
            raise Refused("image_service")
    if response.status_code != 200:
        _forget(before, name)
        raise Refused("image_service")
    return json.loads(response.content)


def create(run, title, item) -> IIIFManifest:
    """A new manifest titled *title* with *item* as its first canvas."""
    answer = _call(
        run, item, {"operation": "create", "manifest_title": title or item.source_name}
    )
    return IIIFManifest.objects.get(globalid=answer["globalid"])


def add(run, manifest, item) -> IIIFManifest:
    """*item* as one more canvas of *manifest* (sequential: the view rewrites the whole JSON)."""
    count = canvas_count(manifest)
    _call(run, item, {"manifest": manifest.url})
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
    """Delete *manifest*, its ``File`` rows, then their bytes once committed.

    ``"in_use"`` and nothing removed when a canvas carries an annotation (the
    manifest's own rule, ``IIIFManifest.delete``).
    """
    files = files_of(manifest)
    stored = [(row.path.storage, row.path.name) for row in files]
    with transaction.atomic():
        try:
            manifest.delete()
        except IIIFManifestValidationError:
            return "in_use"
        File.objects.filter(pk__in=[row.pk for row in files]).delete()
        transaction.on_commit(
            lambda: [storage.delete(name) for storage, name in stored]
        )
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
