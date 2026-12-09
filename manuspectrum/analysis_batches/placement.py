"""Where a campaign row stands on the page image.

A row's ``position`` cell holds a position (``{"image", "width", "height",
"shape": "point"|"rect", ...}``), for an imaging row a list of rectangles, one
per page (``{"frames": [position, ...]}``), ``{"shape": "none"}`` (a person
decided the measurement has no position) or nothing. ``frames_of`` is the one
reader of the two shapes; ``state_of`` names what the row shows; the dry run
and the writer read the same cell through ``is_none``.
"""

from collections.abc import Mapping

from arches.app.models.models import TileModel

from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES

NONE_SHAPE = "none"
FRAMES_KEY = "frames"
PLACEMENTS = ("to_place", "placed", "to_check", "none", "stored")


def is_none(value):
    """Whether *value* is the decision « no position »."""
    return isinstance(value, Mapping) and value.get("shape") == NONE_SHAPE


def is_frames(value):
    """Whether *value* is a list of frames (the position of an imaging row), whatever it holds."""
    return isinstance(value, Mapping) and FRAMES_KEY in value


def frames_of(value):
    """The positions *value* holds, as a list: ``[value]`` for a point or a rectangle, its frames for a list of frames, ``[]`` for the decision « no position », nothing or what is no mapping."""
    if not isinstance(value, Mapping):
        return []
    if FRAMES_KEY in value:
        held = value[FRAMES_KEY]
        if not isinstance(held, (list, tuple)):
            return []
        return [frame for frame in held if is_single(frame) and not is_frames(frame)]
    return [value] if is_single(value) else []


def is_single(value):
    """Whether *value* is one position: a mapping that is not the decision « no position »."""
    return isinstance(value, Mapping) and not is_none(value)


def is_position(value):
    """Whether *value* holds at least one position (a point, a rectangle or frames), not the decision « no position »."""
    return bool(frames_of(value))


def state_of(cells, analysis_id, stored):
    """The placement of a row: ``stored``, ``none``, ``to_check``, ``placed`` or ``to_place``.

    ``stored`` is the set of analysis ids (text) that already hold a zone: a
    row completing one is never placed again. ``to_check`` is a position whose
    winning claim is an annotation export nobody confirmed.
    """
    if analysis_id and str(analysis_id) in stored:
        return "stored"
    cell = cells.get("position") or {}
    value = cell.get("value")
    if is_none(value):
        return "none"
    if not is_position(value):
        return "to_place"
    return "to_check" if cell.get("source") == "annotations" else "placed"


def stored_zones(analysis_ids):
    """The ids (text) of those *analysis_ids* whose observed-component tile holds a zone feature: one query."""
    ids = {str(i) for i in analysis_ids if i}
    if not ids:
        return frozenset()
    node = role_node(*ROLES["zone"])
    if node is None or not node.nodegroup_id:
        return frozenset()
    tiles = TileModel.objects.filter(
        resourceinstance_id__in=ids, nodegroup_id=node.nodegroup_id
    ).values_list("resourceinstance_id", "data")
    return frozenset(
        str(resource)
        for resource, data in tiles
        if isinstance(value := (data or {}).get(str(node.nodeid)), Mapping)
        and value.get("features")
    )
