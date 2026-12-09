"""The macro/micro views of an analysis: what the Analysis' micro-imaging card accepts, and whether an image fits.

The limits are the card's own, read from the database (never typed here): the
suffixes (``acceptedFiles``) and the size (``maxFilesize``, in MB) of the file
widget, the count (``maxFiles``) and an optional byte size (``maxFileSize``) of
the file node, the same ones ``FileListDataType.validate`` enforces when the
tile is saved. A limit the card does not state is not applied, except the size,
which falls back to ``MEASUREMENT_DEFAULT_MAX_FILE_MB``.
"""

import os
from dataclasses import dataclass

from django.conf import settings

from arches.app.models.models import CardXNodeXWidget, Node

from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES

VIEW_ROLE = "micro"
DEFAULT_SUFFIXES = (".jpg", ".jpeg", ".png", ".bmp")
"""The suffixes taken when the widget lists none."""

REASON_FORMAT = "closeup_format"
REASON_SIZE = "closeup_too_large"
REASON_COUNT = "closeup_too_many"


@dataclass(frozen=True)
class Limits:
    """``suffixes`` (lower case, with the dot), ``max_bytes`` and ``max_files`` (``None``: no limit)."""

    suffixes: tuple
    max_bytes: int | None
    max_files: int | None


def _positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 and number == number else None


def limits() -> Limits:
    """The ``Limits`` of the micro-imaging card, read from the database at each call."""
    node = role_node(*ROLES[VIEW_ROLE])
    config, widget = {}, {}
    if node is not None:
        config = (
            Node.objects.filter(pk=node.nodeid).values_list("config", flat=True).first()
        )
        config = getattr(config, "raw_value", config)
        config = config if isinstance(config, dict) else {}
        found = (
            CardXNodeXWidget.objects.filter(node_id=node.nodeid)
            .values_list("config", flat=True)
            .first()
        )
        found = getattr(found, "raw_value", found)
        widget = found if isinstance(found, dict) else {}
    accepted = [
        entry.strip().lower()
        for entry in str(widget.get("acceptedFiles") or "").split(",")
        if entry.strip()
    ]
    suffixes = tuple(e if e.startswith(".") else f".{e}" for e in accepted)
    megabytes = _positive(widget.get("maxFilesize"))
    if megabytes is None:
        megabytes = settings.MEASUREMENT_DEFAULT_MAX_FILE_MB
    sizes = [int(megabytes * 1024 * 1024)]
    exact = _positive(config.get("maxFileSize"))
    if exact is not None:
        sizes.append(int(exact))
    count = _positive(config.get("maxFiles"))
    return Limits(
        suffixes=suffixes or DEFAULT_SUFFIXES,
        max_bytes=min(sizes),
        max_files=int(count) if count is not None else None,
    )


def refusal(found: Limits, item, held=0):
    """The reason code when *item* cannot be a view, else ``None``.

    *held* is how many views the analysis already carries or is given before it.
    """
    if os.path.splitext(item.source_name)[1].lower() not in found.suffixes:
        return REASON_FORMAT
    if found.max_bytes is not None and item.size > found.max_bytes:
        return REASON_SIZE
    if found.max_files is not None and held >= found.max_files:
        return REASON_COUNT
    return None
