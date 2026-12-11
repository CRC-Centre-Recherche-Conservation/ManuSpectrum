"""What a file card of the Analysis model accepts, read from the database.

The limits are the card's own, found by role (``utils/roles.py``), never typed
here: the suffixes (``acceptedFiles``) and the size (``maxFilesize``, in MB) of
its file widget, the count (``maxFiles``) and an optional byte size
(``maxFileSize``) of its file node, the same ones
``FileListDataType.validate`` enforces when the tile is saved. A limit the card
does not state is not applied, except the size, which falls back to
``MEASUREMENT_DEFAULT_MAX_FILE_MB``.
"""

from dataclasses import dataclass

from django.conf import settings

from arches.app.models.models import CardXNodeXWidget, Node

from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES


@dataclass(frozen=True)
class Limits:
    """``suffixes`` (lower case, with the dot; empty when the card lists none), ``max_bytes`` and ``max_files`` (``None``: no limit)."""

    suffixes: tuple
    max_bytes: int | None
    max_files: int | None


def _positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 and number == number else None


def _config(value):
    value = getattr(value, "raw_value", value)
    return value if isinstance(value, dict) else {}


def card_limits(role) -> Limits:
    """The ``Limits`` of the file card of *role*, read from the database at each call."""
    node = role_node(*ROLES[role])
    config, widget = {}, {}
    if node is not None:
        config = _config(
            Node.objects.filter(pk=node.nodeid).values_list("config", flat=True).first()
        )
        widget = _config(
            CardXNodeXWidget.objects.filter(node_id=node.nodeid)
            .values_list("config", flat=True)
            .first()
        )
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
        suffixes=suffixes,
        max_bytes=min(sizes),
        max_files=int(count) if count is not None else None,
    )
