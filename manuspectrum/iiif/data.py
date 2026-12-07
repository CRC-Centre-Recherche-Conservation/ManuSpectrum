"""The files behind the IIIF spectrum bodies: the read guard, the true media type and the clean CSV rule.

A file is read only through its ``File`` row, the tile that row hangs from
and that tile's resource: never from a path or an id written in tile data.
``file_allowed`` is the one guard of a file, shared with the spectrum
preview: the resource is one ``visible_set(reader).holds_files`` accepts
and the tile's nodegroup is one ``readable_nodegroups`` lets through.
``readable_file`` returns None for an unknown file and raises ``Refused``
when the file exists and the reader may not read it.

A file has a clean CSV when ``read_series`` reads its format
(``is_readable``: a text format of ``XY_TEXT_FILE_FORMATS``; an instrument
format is served as its raw file only), it is no larger than ``SPECTRUM_PREVIEW_MAX_BYTES`` and its licence
allows derivatives; it has a series (``series_available``) when it also holds
at least two points under its configuration (``stored_shape``, which reads the first
``SHAPE_MAX_CHARS`` characters of the file). The clean CSV is never decimated, whatever its size:
mirador-xyviewer refuses a body over 5 MB, so such a file plots in the
Explorer and not there.
"""

import mimetypes
import os
import re
from dataclasses import dataclass, field, replace

from django.conf import settings

from arches.app.models.models import File

from manuspectrum.constants.licenses import effective_license
from manuspectrum.iiif.constants import MEDIA_TYPE_BY_EXTENSION, OCTET_STREAM
from manuspectrum.observability import metrics
from manuspectrum.utils.public_visibility import visible_set
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.utils.spectrum_preview import (
    file_shape,
    is_raw_instrument,
    is_readable,
)
from manuspectrum.views.summary_service import readable_nodegroups

_MEDIA_TYPE = re.compile(r"^[a-z]+/[a-z0-9.+-]+$")


class Refused(Exception):
    """The file exists; the reader may not read it. ``kind`` is ``measurement`` or ``micro-imaging``."""

    def __init__(self, file_id, kind="measurement"):
        super().__init__(file_id)
        self.kind = kind

    @property
    def type(self):
        """The IIIF type of the file's representation: ``Image`` or ``Dataset``."""
        return resource_type(self.kind)


def resource_type(kind):
    """The IIIF type a file of *kind* is described as."""
    return "Image" if kind == "micro-imaging" else "Dataset"


def kind_of(nodegroup_id):
    """``micro-imaging`` for a file of the micro-imaging nodegroup, else ``measurement``."""
    node = role_node(*ROLES["micro"])
    if node is not None and node.nodegroup_id == str(nodegroup_id):
        return "micro-imaging"
    return "measurement"


@dataclass(frozen=True)
class FileRecord:
    """One stored file as its ``File`` row and tile give it.

    ``name`` is the name its tile's file-list entry gives it, else the stored
    file's base name; ``entry`` is that entry (licence, attribution,
    renderer configuration), ``{}`` when the tile lists it nowhere. ``shape``
    is ``(width, drawable)`` of the stored file (``stored_shape``), None until
    ``with_shape`` reads it.
    """

    id: str
    path: str
    name: str
    size: int | None
    resource_id: str
    nodegroup_id: str
    config_id: str | None
    entry: dict = field(default_factory=dict)
    shape: tuple | None = None

    @property
    def media_type(self):
        return media_type(self.name, self.entry.get("type"))


def media_type(name, stored):
    """True media type of a file: by extension, else its stored type when it is a plain ``type/subtype``, else octet-stream.

    Raw instrument formats (``is_raw_instrument``) are octet-stream;
    a ``text/x-*`` type is never trusted. An image the stored type does not
    name gets the type of its extension.
    """
    extension = os.path.splitext(name or "")[1].lower()
    if extension in MEDIA_TYPE_BY_EXTENSION:
        return MEDIA_TYPE_BY_EXTENSION[extension]
    if is_raw_instrument(name or ""):
        return OCTET_STREAM
    stored = str(stored or "").strip().lower()
    if _MEDIA_TYPE.match(stored) and not stored.startswith("text/x-"):
        return stored
    guessed = mimetypes.guess_type(f"x{extension}")[0]
    return guessed if guessed and guessed.startswith("image/") else OCTET_STREAM


def file_allowed(resource_id, nodegroup_id, reader, version=None):
    """Whether *reader* may read a file of *resource_id* held in a tile of *nodegroup_id*.

    The resource must be a visible Document, Component, Analysis, Project,
    Sample or Characterization (``VisibleSet.holds_files``): a file on a Place,
    Modification or Alteration is refused though the Explorer shows them.
    *version* is the ``data_version()`` the request read, else read here.
    """
    return files_readable(
        visible_set(reader, version),
        lambda: readable_nodegroups(reader),
        resource_id,
        nodegroup_id,
    )


def files_readable(visible, nodegroups, resource_id, nodegroup_id):
    """The rule of ``file_allowed`` on a reader's ``VisibleSet`` and readable nodegroups.

    *nodegroups* is the reader's readable nodegroups (None: all), or a function
    returning them, called only once the resource is known to hold files.
    """
    if not visible.holds_files(str(resource_id)):
        return False
    if callable(nodegroups):
        nodegroups = nodegroups()
    return nodegroups is None or str(nodegroup_id) in nodegroups


def file_entry(data, file_id):
    """The file-list entry of *file_id* in a tile's data, ``{}`` when none lists it."""
    wanted = str(file_id).lower()
    for values in (data or {}).values():
        for entry in values if isinstance(values, list) else []:
            if (
                isinstance(entry, dict)
                and str(entry.get("file_id", "")).lower() == wanted
            ):
                return entry
    return {}


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def readable_file(file_id, reader, version=None):
    """The ``FileRecord`` of *file_id* for *reader*; None when unknown, ``Refused`` raised when not readable."""
    row = (
        File.objects.filter(pk=file_id)
        .defer("thumbnail_data")
        .select_related("tile")
        .first()
    )
    if row is None or not row.path.name or row.tile is None:
        return None
    resource_id = str(row.tile.resourceinstance_id)
    nodegroup_id = str(row.tile.nodegroup_id)
    if not file_allowed(resource_id, nodegroup_id, reader, version):
        metrics.READ_REFUSALS.labels(surface="iiif_file").inc()
        raise Refused(file_id, kind_of(nodegroup_id))
    entry = file_entry(row.tile.data, file_id)
    path = row.path.path
    return FileRecord(
        id=str(row.fileid),
        path=path,
        name=str(entry.get("name") or os.path.basename(row.path.name)),
        size=file_size(path),
        resource_id=resource_id,
        nodegroup_id=nodegroup_id,
        config_id=entry.get("rendererConfig") or None,
        entry=entry,
    )


def no_derivatives(entry):
    """Whether the licence of a file entry forbids derivatives."""
    return effective_license(entry, settings.LANGUAGE_CODE)["noDerivatives"]


def clean_series_available(file):
    """Whether *file* (a ``FileRecord`` or ``facts.FileFact``) has a clean CSV."""
    return (
        is_readable(file.name)
        and file.size is not None
        and file.size <= settings.SPECTRUM_PREVIEW_MAX_BYTES
        and not no_derivatives(file.entry)
    )


def stored_shape(name, path, config):
    """``(width, drawable)`` of a stored text measurement file under *config*, else None.

    None for a file that is not a readable text format, has no stored path or
    cannot be opened. The read is bounded in characters (``file_shape``), whatever
    the size of the file: the size ceiling belongs to ``clean_series_available``.
    """
    if not path or not is_readable(name):
        return None
    try:
        return file_shape(path, config)
    except OSError:
        return None


def with_shape(record, config):
    """*record* with the shape of its stored file read under *config*."""
    return replace(record, shape=stored_shape(record.name, record.path, config))


def series_available(file):
    """Whether *file* (a ``FileRecord`` or ``facts.FileFact`` carrying its shape) has a clean CSV to serve."""
    return clean_series_available(file) and bool(file.shape and file.shape[1])
