"""Image Service Manager writes, limited to Resource Editor and Resource Reviewer.

Subclass of ``arches.app.views.manifest_manager.ManifestManagerView``
(Arches 8.2.0). ``post`` and
``delete`` pass ``group_required`` first, as Arches' ``TileData`` guards its
own writes; ``get`` and the bodies are the core view's. The page itself may
be open more widely (its ``view_plugin`` grants, deploy/ADMIN.md);
tests/test_manifest_manager_view.py pins the write groups.

``fetch``, which reads an image's ``info.json`` from Cantaloupe while a view
is created, is redefined to bound the wait (the core call has no timeout), to
refuse an error answer and to record the stored name of each image the call
saved (``<name>`` of ``<cantaloupe>/2/<name>/info.json``, Arches 8.2.0
``create_image``: the ``File`` row and the bytes are written before the read).
``post`` removes exactly those files when the call fails (an exception or an
error answer: the core view saves the manifest last, so nothing names them) and
answers a failure of the image server as a JSON error with ``reason``
``image_service`` and status 502, where the core view answers a bare 500. A
request the view cannot read (an unknown manifest, a selection that is not
JSON, a ``create`` with no file it accepts) is a 400 with ``reason``
``unknown_manifest`` or ``bad_request``; any other failure is not turned into
an answer. ``on_stored``, set through ``as_view(on_stored=...)``, is called
with each stored name before the read.

A file the core view would store (``ACCEPTED_EXTENSIONS``) whose first bytes
are not a JPEG, PNG or TIFF signature (an empty file included) is a 400 with
``reason`` ``not_an_image`` before anything is stored.

A JPEG is handed to the core view without its metadata (EXIF, GPS, XMP,
comments; ``utils.jpeg_metadata``): the stored file, which Cantaloupe serves
whole at ``full/max``, carries none. The pixels and the colour profile are
untouched.

Remove this module, its entry in ``urls.py`` and the routing tests once the
installed Arches guards these writes itself: ``CoreGuardCanaryTests`` in the
test module fails at that release.
"""

import logging

import requests
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import transaction
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _

from arches.app.models.models import File
from arches.app.utils.decorators import group_required
from arches.app.utils.response import JSONErrorResponse
from arches.app.views.manifest_manager import (
    ManifestManagerView as CoreManifestManagerView,
)

from manuspectrum.utils import jpeg_metadata
from manuspectrum.utils.search_thumbnail_fetchers import _sniff_image_type

logger = logging.getLogger(__name__)

INFO_TIMEOUT = (5, 30)
"""(connect, read) seconds for one ``info.json``: Cantaloupe opens the stored image
to answer, and a task that creates one view per call has 45 s."""


ACCEPTED_EXTENSIONS = (".jpg", ".jpeg", ".tif", ".tiff", ".png")
"""The extensions Arches' ``create`` stores; any other file it skips."""
ACCEPTED_SIGNATURES = {"image/jpeg", "image/png", "image/tiff"}
BIGTIFF = (b"II+\x00", b"MM\x00+")


def readable_image(upload):
    """Whether *upload* starts like a JPEG, PNG or TIFF (BigTIFF included); its position is restored."""
    position = upload.tell()
    try:
        head = upload.read(12)
    finally:
        upload.seek(position)
    return _sniff_image_type(head) in ACCEPTED_SIGNATURES or head.startswith(BIGTIFF)


def forget_stored(names):
    """Remove the ``File`` rows stored under exactly *names* that no tile holds, and their bytes.

    Arches' ``post_delete`` receiver removes the bytes with each row, whatever
    the storage.
    """
    paths = [f"{settings.UPLOADED_FILES_DIR}/{name}" for name in names]
    rows = list(File.objects.filter(path__in=paths, tile__isnull=True))
    if rows:
        with transaction.atomic():
            File.objects.filter(pk__in=[row.pk for row in rows]).delete()


@method_decorator(
    group_required("Resource Editor", "Resource Reviewer", raise_exception=True),
    name="post",
)
@method_decorator(
    group_required("Resource Editor", "Resource Reviewer", raise_exception=True),
    name="delete",
)
class ManifestManagerView(CoreManifestManagerView):
    """``ManifestManagerView`` whose writes require Resource Editor or Resource Reviewer."""

    on_stored = None
    BAD_REQUEST = (
        KeyError,
        IndexError,
        ValueError,
        TypeError,
        ValidationError,
    )

    def post(self, request):
        self.stored = []
        self.image_server_failed = False
        sent = request.FILES.getlist("files")
        converted = []
        if any(
            f.name.lower().endswith(ACCEPTED_EXTENSIONS) and not readable_image(f)
            for f in sent
        ):
            return JSONErrorResponse(
                _("Image"),
                _("This file is not a readable image. Nothing was added."),
                content={"reason": "not_an_image"},
                status=400,
            )
        try:
            converted = [jpeg_metadata.stripped(upload) for upload in sent]
        except ValueError:
            return JSONErrorResponse(
                _("Image"),
                _("The image could not be read. Nothing was added."),
                content={"reason": "bad_request"},
                status=400,
            )
        if sent:
            request.FILES.setlist("files", converted)
        try:
            response = super().post(request)
        except (PermissionDenied, SoftTimeLimitExceeded):
            forget_stored(self.stored)
            raise
        except Exception as failure:
            forget_stored(self.stored)
            return self._failed(failure)
        finally:
            for upload, kept in zip(sent, converted):
                if kept is not upload:
                    kept.close()
        if response.status_code >= 400:
            forget_stored(self.stored)
        return response

    def _failed(self, failure):
        """The JSON answer for *failure*, or a re-raise when it is neither the image server's nor the request's."""
        if self.image_server_failed:
            logger.exception("The Image Service Manager call failed")
            return JSONErrorResponse(
                _("Image server"),
                _("The image server did not answer. Nothing was added."),
                content={"reason": "image_service"},
                status=502,
            )
        if isinstance(failure, ObjectDoesNotExist):
            return JSONErrorResponse(
                _("Manifest"),
                _("This manifest does not exist. Nothing was added."),
                content={"reason": "unknown_manifest"},
                status=400,
            )
        if isinstance(failure, self.BAD_REQUEST):
            return JSONErrorResponse(
                _("Request"),
                _("The request cannot be read. Nothing was added."),
                content={"reason": "bad_request"},
                status=400,
            )
        raise failure

    def fetch(self, url):
        name = url.rsplit("/", 2)[-2]
        self.stored.append(name)
        if self.on_stored is not None:
            self.on_stored(name)
        try:
            response = requests.get(url, timeout=INFO_TIMEOUT)
            response.raise_for_status()
            return response.json()
        except Exception:
            self.image_server_failed = True
            logger.warning("Manifest not created. Check if Cantaloupe running")
            raise
