"""Image Service Manager writes, limited to Resource Editor and Resource Reviewer.

Subclass of ``arches.app.views.manifest_manager.ManifestManagerView``
(Arches 8.2.0). ``post`` and
``delete`` pass ``group_required`` first, as Arches' ``TileData`` guards its
own writes; ``get`` and the bodies are the core view's. The page itself may
be open more widely (its ``view_plugin`` grants, deploy/ADMIN.md);
tests/test_manifest_manager_view.py pins the write groups.

``fetch``, which reads an image's ``info.json`` from Cantaloupe while a view
is created, is redefined only to bound the wait (the core call has no
timeout) and to refuse an error answer.

Remove this module, its entry in ``urls.py`` and the routing tests once the
installed Arches guards these writes itself: ``CoreGuardCanaryTests`` in the
test module fails at that release.
"""

import logging

import requests
from django.utils.decorators import method_decorator

from arches.app.utils.decorators import group_required
from arches.app.views.manifest_manager import (
    ManifestManagerView as CoreManifestManagerView,
)

logger = logging.getLogger(__name__)

INFO_TIMEOUT = (5, 30)
"""(connect, read) seconds for one ``info.json``: Cantaloupe opens the stored image
to answer, and a task that creates one view per call has 45 s."""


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

    def fetch(self, url):
        try:
            response = requests.get(url, timeout=INFO_TIMEOUT)
            response.raise_for_status()
            return response.json()
        except Exception:
            logger.warning("Manifest not created. Check if Cantaloupe running")
            raise
