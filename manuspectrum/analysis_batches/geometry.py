"""From a position in image pixels to an annotation zone stamped with its frame.

A position is the cell ``{"image", "width", "height", "shape", "x", "y"[, "w",
"h"]}``: pixels of the annotated image (``width`` x ``height``), origin top
left. ``feature`` converts it to the Leaflet units of the IIIF image the
Document's canvas serves (``unit`` pixels per unit, ``Frame``) and writes the
four stamp keys of that frame, so the zone is saved by ``Tile.save`` already
placed. Nothing here writes a tile: a zone written in bulk carries no stamp.
"""

import re
import uuid
from collections.abc import Mapping
from typing import NamedTuple

from arches.app.models.models import TileModel

from manuspectrum.analysis_batches import placement
from manuspectrum.analysis_batches.sources.base import folio_key
from manuspectrum.iiif import ids
from manuspectrum.iiif.frame_writes import frame_for_service
from manuspectrum.iiif.frames import leaflet_round
from manuspectrum.iiif.sources import canvas_index, canvases_of
from manuspectrum.iiif.units import unit_of_frame
from manuspectrum.utils.iiif_tools import CanvasIIIF
from manuspectrum.utils.manifest_registry import find_registered
from manuspectrum.utils.manifest_values import first_manifest_url
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.views.explorer.values import rewrite_legacy_url

PROPORTION_TOLERANCE = 0.01

# The properties Arches' annotation card gives a drawn feature
# (``iiif-annotation.js`` ``styleProperties``).
STYLE = {
    "color": "#3388ff",
    "fillColor": "#3388ff",
    "weight": 3,
    "radius": 10,
    "opacity": 1,
    "fillOpacity": 0.2,
}

_REGION_REQUEST = re.compile(
    r"/(?:full|square|pct:[\d.,]+|\d+,\d+,\d+,\d+)"
    r"/(?:full|max|\^?!?[\d.]*,[\d.]*|\^?pct:[\d.]+)"
    r"/!?\d+(?:\.\d+)?"
    r"/(?:default|color|gray|bitonal|native)\.[A-Za-z0-9]+$"
)


class Unplaced(Exception):
    """A position that cannot become a zone; ``code`` is one of ``zone_not_in_document``, ``zone_without_service``, ``zone_proportions``."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def service_of(address):
    """The IIIF image service of *address*: no ``/info.json``, no ``/{region}/{size}/{rotation}/{quality}.{format}``, legacy host rewritten, no trailing slash."""
    service = rewrite_legacy_url((address or "").strip()).rstrip("/")
    if service.endswith("/info.json"):
        service = service[: -len("/info.json")]
    else:
        service = _REGION_REQUEST.sub("", service)
    return service.rstrip("/")


def _stored_manifest(document_id):
    """``(manifest URL, manifest)`` of the Document's manifest as stored (role ``doc_manifest``) and its registered row's body; ``("", None)`` when it has none, ``(URL, None)`` when the URL is not registered.

    Reads the database only: a manifest that is not registered is not fetched.
    """
    node = role_node(*ROLES["doc_manifest"])
    if node is None or not node.nodegroup_id:
        return "", None
    tiles = TileModel.objects.filter(
        resourceinstance_id=document_id, nodegroup_id=node.nodegroup_id
    ).order_by("sortorder", "tileid")
    values = []
    for data in tiles.values_list("data", flat=True):
        raw = (data or {}).get(str(node.nodeid))
        values.extend(raw if isinstance(raw, list) else [raw])
    url = first_manifest_url(values)
    if not url:
        return "", None
    row, _outcome = find_registered(url)
    return url, getattr(row, "manifest", None)


def document_canvases(document_id):
    """``(manifest URL, canvases)`` of the Document's stored manifest and ``canvases_of`` its registered row; ``("", [])`` when it has none."""
    url, manifest = _stored_manifest(document_id)
    return url, canvases_of(manifest)


def pages_of(canvases):
    """The ``pages`` entries of *canvases* (``canvases_of`` output): ``{canvas, label, folio, service, width, height, placeable, reason}``."""
    pages = []
    for canvas in canvases:
        image = canvas["image"]
        placeable = bool(image["service"])
        pages.append(
            {
                "canvas": canvas["id"],
                "label": canvas["label"],
                "folio": folio_key(canvas["label"]),
                "service": image["service"],
                "width": image["width"],
                "height": image["height"],
                "placeable": placeable,
                "reason": None if placeable else "no_service",
            }
        )
    return pages


def document_pages(document_id):
    """``{"manifest", "viewer_manifest", "pages"}`` of the Document: what the step « Positions » lists.

    ``pages`` has one entry per canvas (``pages_of``; ``folio`` the page key
    of the label, ``reason`` ``"no_service"`` for a canvas without image
    service). ``viewer_manifest`` is the stored URL when it is a Presentation 2
    manifest (the one the Arches viewer reads), else the project's own
    Presentation 2 route of the Document. A Document without a registered
    manifest has ``manifest`` and ``viewer_manifest`` ``None`` and no page.
    """
    url, manifest = _stored_manifest(document_id)
    if manifest is None:
        return {"manifest": None, "viewer_manifest": None, "pages": []}
    viewer = (
        url
        if CanvasIIIF.detect_version(manifest) == 2
        else ids.manifest(document_id, 2)
    )
    return {
        "manifest": url,
        "viewer_manifest": viewer,
        "pages": pages_of(canvases_of(manifest)),
    }


class PageIndex(NamedTuple):
    """What ``page_of`` reads: ``by_image`` and ``by_folio`` map to a canvas, ``labels`` maps a canvas to its label."""

    by_image: dict
    by_folio: dict
    labels: dict


def page_index(pages):
    """The lookup ``page_of`` reads: the canvas of each image (service or canvas id, as ``sources.CanvasIndex`` names them: the last page of a repeated image wins) and of each folio of *pages* (the first page wins), and the label of each canvas."""
    by_image = {
        name: entry[0]
        for name, entry in canvas_index(
            {
                "id": p["canvas"],
                "image": {"service": p["service"], "width": 0, "height": 0},
            }
            for p in pages
        ).items()
    }
    by_folio = {}
    for page in pages:
        if page["folio"]:
            by_folio.setdefault(str(page["folio"]).strip().lower(), page["canvas"])
    return PageIndex(by_image, by_folio, {p["canvas"]: p.get("label") for p in pages})


def page_of(position, folio, index):
    """``(canvas, by)``: the page a position of a row sits on, ``by`` ``"image"`` or ``"folio"``; ``(None, None)`` when it sits on none.

    The one rule that lays rows and zones under the pages of the step « On
    the image »: a point or rectangle sits on the page whose image service or
    canvas it names, else on the page whose folio is the row's *folio*. A
    position holding frames (``{"frames": [...]}``, an imaging row) sits on
    the page of its first frame that names one.
    """
    by_image, by_folio = index.by_image, index.by_folio
    for frame in placement.frames_of(position):
        if frame.get("shape") in ("point", "rect"):
            canvas = by_image.get(service_of(frame.get("image")))
            if canvas:
                return canvas, "image"
    if isinstance(folio, (str, int)) and not isinstance(folio, bool):
        canvas = by_folio.get(str(folio).strip().lower())
        if canvas:
            return canvas, "folio"
    return None, None


def export_counts(entries, pages):
    """``{"zones", "matched"}``: how many of *entries* are zones, and how many of those sit on a page of *pages* (``pages_of`` entries).

    An entry is ``(position, folio)``, a row's position cell value and its
    folio cell value; ``page_of`` decides where it sits.
    """
    index = page_index(pages)
    zones = [
        (frame, folio)
        for position, folio in entries
        for frame in placement.frames_of(position)
    ]
    matched = [1 for position, folio in zones if page_of(position, folio, index)[0]]
    return {"zones": len(zones), "matched": len(matched)}


def _span(position):
    """``(left, top, right, bottom)`` of *position* as fractions of its image, ``None`` when its size or a coordinate is unusable."""
    try:
        width, height = position["width"], position["height"]
        x, y = position["x"], position["y"]
        w = position["w"] if position["shape"] == "rect" else 0
        h = position["h"] if position["shape"] == "rect" else 0
    except (KeyError, TypeError):
        return None
    if not (width > 0 and height > 0):
        return None
    return x / width, y / height, (x + w) / width, (y + h) / height


def inside(zone, position):
    """Whether *position* (a point, or a rectangle by its centre) lies within the rectangle *zone*, both on the same image service.

    Sizes are compared as fractions of each position's own image, edges
    included. A point or a missing size holds nothing.
    """
    if not (isinstance(zone, Mapping) and isinstance(position, Mapping)):
        return False
    if zone.get("shape") != "rect" or service_of(zone.get("image")) != service_of(
        position.get("image")
    ):
        return False
    box, there = _span(zone), _span(position)
    if box is None or there is None:
        return False
    x, y = (there[0] + there[2]) / 2, (there[1] + there[3]) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def zone_area(zone):
    """The area of the rectangle *zone* (``{"position": …}``) as a fraction of its image."""
    left, top, right, bottom = _span(zone["position"])
    return (right - left) * (bottom - top)


def containing_zone(position, zones):
    """The zone of *zones* (``{"label", "folio", "position", ...}``) that holds *position* on its page, the smallest when several do; ``None`` when none."""
    held = [z for z in zones if inside(z.get("position"), position)]
    return min(held, key=zone_area, default=None)


def export_zones(zones, pages):
    """``[{"label", "folio", "canvas", "by", "position"}]``: the component *zones* of an export that have a position, each with the canvas of the page it sits on and what says so (``page_of``; both ``None`` when none)."""
    index = page_index(pages)
    found = []
    for zone in zones:
        position = zone.get("position")
        if not isinstance(position, Mapping):
            continue
        canvas, by = page_of(position, zone.get("folio"), index)
        found.append(
            {
                "label": zone.get("label"),
                "folio": zone.get("folio"),
                "canvas": canvas,
                "by": by,
                "position": position,
            }
        )
    return found


def canvas_for(position, canvases):
    """The canvas of *canvases* whose image service or id is the image of *position*; the last match wins, as in ``sources.CanvasIndex``.

    Raises ``Unplaced("zone_not_in_document")`` when none is, and
    ``Unplaced("zone_without_service")`` for a canvas without image service.
    """
    entry = canvas_index(canvases).get(service_of(position["image"]))
    if entry is None:
        raise Unplaced("zone_not_in_document")
    canvas = next(c for c in reversed(canvases) if c["id"] == entry[0])
    if not (canvas.get("image") or {}).get("service"):
        raise Unplaced("zone_without_service")
    return canvas


def services_of(rows, canvases, extra=()):
    """The distinct image services the *rows*' positions and the positions *extra* name, in that order; a position no canvas matches names none."""
    found = {}
    positions = [
        position
        for row in rows
        for position in placement.frames_of(
            (row.cells.get("position") or {}).get("value")
        )
    ]
    for position in [*positions, *extra]:
        if not isinstance(position, Mapping):
            continue
        try:
            found[canvas_for(position, canvases)["image"]["service"]] = 1
        except (Unplaced, KeyError, TypeError):
            continue
    return list(found)


def frames_for(services, manifest_url):
    """``{service: Frame | None}``, one ``frame_for_service`` per distinct service.

    Reads the image description over the network: never call it inside a
    transaction.
    """
    return {
        service: frame_for_service(service, manifest_url, service)
        for service in dict.fromkeys(services)
    }


def _clamped(value, high):
    return min(max(value, 0), high)


def feature(position, canvas, frame, manifest_url, node_id):
    """The GeoJSON feature of *position* on *canvas*, stamped with *frame*.

    ``lng = round6(x * W / sw / U)`` and ``lat = round6(-y * H / sh / U)``
    (``W``, ``H``, ``U``: the frame's width, height, unit; ``sw``, ``sh``: the
    annotated image's), coordinates clamped to the image first. A point is a
    ``Point``, a rectangle a closed ``Polygon`` (top left, top right, bottom
    right, bottom left, top left). Raises ``Unplaced("zone_proportions")`` when
    the annotated image and the served one differ in proportions by more than
    ``PROPORTION_TOLERANCE``, or when the position has no size: a zone is
    never stretched.
    """
    sw, sh = position["width"], position["height"]
    if not (sw > 0 and sh > 0):
        raise Unplaced("zone_proportions")
    served = frame.width / frame.height
    if abs(sw / sh - served) / served > PROPORTION_TOLERANCE:
        raise Unplaced("zone_proportions")

    unit = unit_of_frame(frame, sw, sh)

    def at(x, y):
        return [
            leaflet_round(_clamped(x, sw) / unit.x),
            leaflet_round(-_clamped(y, sh) / unit.y),
        ]

    x, y = position["x"], position["y"]
    if position["shape"] == "rect":
        right, bottom = x + position["w"], y + position["h"]
        ring = [at(x, y), at(right, y), at(right, bottom), at(x, bottom), at(x, y)]
        geometry = {"type": "Polygon", "coordinates": [ring]}
    else:
        geometry = {"type": "Point", "coordinates": at(x, y)}
    return {
        "id": str(uuid.uuid4()),
        "type": "Feature",
        "properties": {
            "nodeId": node_id,
            "canvas": canvas["image"]["service"],
            "manifest": manifest_url,
            **STYLE,
            **frame.stamp(),
        },
        "geometry": geometry,
    }
