"""Where a campaign row stands on the page image.

A row's ``position`` cell holds a position (``{"image", "width", "height",
"shape": "point"|"rect", ...}``), for a row with several positions a list of
points and rectangles, on one page or several, in the order the person numbers
them (``{"frames": [position, ...]}``), ``{"shape": "none"}`` (a person
decided the measurement has no position) or nothing. ``frames_of`` is the one
reader of the two shapes; ``state_of`` names what the row shows; the dry run
and the writer read the same cell through ``is_none``.
"""

from collections.abc import Mapping

from arches.app.models.models import TileModel

from manuspectrum.iiif.frames import frame_of
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES

NONE_SHAPE = "none"
FRAMES_KEY = "frames"
CHECK_RULE = "to_check"
CONFIRMED_RULE = "confirmed"
"""The ``rule`` of a typed position claim that carries positions of an annotation export nobody confirmed: the row stays « to check » until a person types its position."""
PLACEMENTS = ("to_place", "placed", "to_check", "none", "stored")


def is_none(value):
    """Whether *value* is the decision « no position »."""
    return isinstance(value, Mapping) and value.get("shape") == NONE_SHAPE


def is_frames(value):
    """Whether *value* is a list of frames (the positions of a row holding several), whatever it holds."""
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
    if cell.get("source") == "annotations" or any(
        claim.get("source") == "typed" and claim.get("rule") == CHECK_RULE
        for claim in cell.get("claims") or ()
    ):
        return "to_check"
    return "placed"


def holds_zone(value):
    """Whether *value*, the stored value of a zone node, holds a zone feature: the one rule of « this Analysis has a zone »."""
    return isinstance(value, Mapping) and bool(value.get("features"))


def _corners(geometry):
    """The ``[lng, lat]`` corners of a GeoJSON point or polygon, ``[]`` for anything else."""
    kind = (geometry or {}).get("type")
    coordinates = (geometry or {}).get("coordinates")
    try:
        if kind == "Point":
            return [list(coordinates)]
        if kind == "Polygon":
            return [list(corner) for corner in coordinates[0]]
    except (TypeError, IndexError):
        return []
    return []


def centre_of(value):
    """The centre of the first stamped feature of the zone *value*, as the position ``{"image", "width", "height", "shape": "point", "x", "y"}`` in pixels of the frame the stamp names; ``None`` when no feature carries a valid stamp (``frames.frame_of``).

    Stored units are ``frame.unit`` pixels of a ``frame.width`` x
    ``frame.height`` image, ``y`` growing downwards.
    """
    for feature in (value or {}).get("features") or ():
        frame = frame_of(feature)
        image = ((feature or {}).get("properties") or {}).get("canvas")
        corners = _corners((feature or {}).get("geometry"))
        if (
            frame is None
            or not corners
            or not isinstance(image, str)
            or not all(
                isinstance(n, (int, float)) and not isinstance(n, bool)
                for corner in corners
                for n in corner[:2]
            )
        ):
            continue
        lngs = [corner[0] for corner in corners]
        lats = [corner[1] for corner in corners]
        return {
            "image": image,
            "width": frame.width,
            "height": frame.height,
            "shape": "point",
            "x": (min(lngs) + max(lngs)) / 2 * frame.unit,
            "y": 0 - (min(lats) + max(lats)) / 2 * frame.unit,
        }
    return None


def stored_zones(analysis_ids):
    """``{id (text): centre or None}`` of those *analysis_ids* whose observed-component tile holds a zone feature, one query; ``centre`` is ``centre_of`` the zone."""
    ids = {str(i) for i in analysis_ids if i}
    if not ids:
        return {}
    node = role_node(*ROLES["zone"])
    if node is None or not node.nodegroup_id:
        return {}
    tiles = TileModel.objects.filter(
        resourceinstance_id__in=ids, nodegroup_id=node.nodegroup_id
    ).values_list("resourceinstance_id", "data")
    found = {}
    for resource, data in tiles:
        value = (data or {}).get(str(node.nodeid))
        if holds_zone(value):
            found[str(resource)] = found.get(str(resource)) or centre_of(value)
    return found
