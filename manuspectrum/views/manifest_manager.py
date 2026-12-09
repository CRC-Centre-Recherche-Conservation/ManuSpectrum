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
``image_service`` and status 502, where the core view answers a bare 500.
``on_stored``, set through ``as_view(on_stored=...)``, is called with each
stored name before the read.

Remove this module, its entry in ``urls.py`` and the routing tests once the
installed Arches guards these writes itself: ``CoreGuardCanaryTests`` in the
test module fails at that release.
"""

import logging

import requests
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _

from arches.app.models.models import File
from arches.app.utils.decorators import group_required
from arches.app.utils.response import JSONErrorResponse
from arches.app.views.manifest_manager import (
    ManifestManagerView as CoreManifestManagerView,
)

logger = logging.getLogger(__name__)

INFO_TIMEOUT = (5, 30)
"""(connect, read) seconds for one ``info.json``: Cantaloupe opens the stored image
to answer, and a task that creates one view per call has 45 s."""


def forget_stored(names):
    """Remove the ``File`` rows stored under exactly *names* that no tile holds, and their bytes.

    Arches' ``post_delete`` receiver removes the bytes with each row; the
    storage call after the commit covers a storage that keeps them.
    """
    paths = [f"{settings.UPLOADED_FILES_DIR}/{name}" for name in names]
    rows = list(File.objects.filter(path__in=paths, tile__isnull=True))
    if not rows:
        return
    stored = [(row.path.storage, row.path.name) for row in rows]
    with transaction.atomic():
        File.objects.filter(pk__in=[row.pk for row in rows]).delete()
        transaction.on_commit(
            lambda: [storage.delete(name) for storage, name in stored]
        )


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

    def post(self, request):
        self.stored = []
        try:
            response = super().post(request)
        except (PermissionDenied, SoftTimeLimitExceeded):
            forget_stored(self.stored)
            raise
        except Exception:
            logger.exception("The Image Service Manager call failed")
            forget_stored(self.stored)
            return JSONErrorResponse(
                _("Image server"),
                _("The image server did not answer. Nothing was added."),
                content={"reason": "image_service"},
                status=502,
            )
        if response.status_code >= 400:
            forget_stored(self.stored)
        return response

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
            logger.warning("Manifest not created. Check if Cantaloupe running")
            raise
