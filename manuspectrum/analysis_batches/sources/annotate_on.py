"""The CSV export of Annotate-On as partial records.

One line is one zone drawn on a page image. Columns are found by header name
and occurrence (the export repeats some headers), never by position.
"""

import csv
import io
import math
import re
from dataclasses import dataclass

from manuspectrum.analysis_batches.sources.base import Claim, Partial, folio_key
from manuspectrum.constants.analysis_batches import TABLE_MAX_ROWS
from manuspectrum.measurement_files import matching
from manuspectrum.measurement_files.catalogue import fold

SOURCE = "annotations"
GENRE_RULE = "genre of the zone"
SAMPLE_RANGE = 0.02

GENRES = {
    "FORS": ("point", "fors"),
    "XRF": ("point", "xrf"),
    "FTIR": ("point", "ftir"),
    "MSr": ("point", None),
    "P": ("sample", None),
    "sXRF": ("imaging", "xrf"),
    "sHS": ("imaging", None),
    "mVis": ("imaging", None),
    "mUV": ("imaging", None),
    "mIR": ("imaging", None),
    "Ponctuelle": ("point", None),
    "Imagerie_Chimique": ("imaging", None),
    "Photographie": ("imaging", None),
    "Composant": ("component", None),
    "Echantillon": ("sample", None),
}
_GENRES_FOLDED = {k.casefold(): v for k, v in GENRES.items()}
_SHAPES = {"marker": "point", "rectangle": "rect"}
_DIMENSIONS = re.compile(r"^\s*(\d+)\s*[x×]\s*(\d+)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Export:
    """What one export gives: partials, component zones, genres not in ``GENRES``."""

    partials: tuple[Partial, ...] = ()
    component_zones: tuple[dict, ...] = ()
    unknown_genres: tuple[str, ...] = ()


def _decode(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def _number(text):
    try:
        value = float((text or "").strip().replace(",", "."))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


class _Row:
    def __init__(self, columns, cells):
        self._columns = columns
        self._cells = cells

    def get(self, header, nth=1):
        at = self._columns.get(header, ())
        if len(at) < nth or at[nth - 1] >= len(self._cells):
            return ""
        return self._cells[at[nth - 1]].strip()


def _position(row):
    """``(value, note)``: the zone in pixels of its image, as written."""
    shape = _SHAPES.get(row.get("Type").casefold())
    if shape is None:
        return None, None
    size = _DIMENSIONS.match(row.get("Dimensions"))
    if not size:
        return None, "image dimensions unreadable"
    x, y = _number(row.get("X")), _number(row.get("Y"))
    value = {
        "image": row.get("Reference", 2),
        "width": int(size.group(1)),
        "height": int(size.group(2)),
        "shape": shape,
        "x": x,
        "y": y,
    }
    if shape == "rect":
        value["w"], value["h"] = _number(row.get("W")), _number(row.get("H"))
    needed = ("x", "y", "w", "h") if shape == "rect" else ("x", "y")
    if any(value[k] is None for k in needed):
        return None, "zone coordinates unreadable"
    return value, None


def _centre(position):
    if position["shape"] == "rect":
        return (
            position["x"] + position["w"] / 2,
            position["y"] + position["h"] / 2,
        )
    return position["x"], position["y"]


def _nearest(sample, measures):
    """The measure of the sample's page and image closest within 2 % of the width."""
    position = sample["position"]
    if position is None:
        return None
    sx, sy = _centre(position)
    limit = SAMPLE_RANGE * position["width"]
    best, best_distance = None, None
    for measure in measures:
        there = measure["position"]
        if (
            there is None
            or measure["folio"] != sample["folio"]
            or there["image"] != position["image"]
        ):
            continue
        mx, my = _centre(there)
        distance = math.hypot(sx - mx, sy - my)
        if distance <= limit and (best is None or distance < best_distance):
            best, best_distance = measure, distance
    return best


def _genre_of(text, genres):
    """``(kind, family)`` of a genre as written, or ``None`` when no table knows it.

    The built-in genres come first, then *genres* (``{folded genre: {"kind",
    "family"}}``, the person's own).
    """
    found = GENRES.get(text) or _GENRES_FOLDED.get(text.casefold())
    if found or not genres:
        return found
    mapped = genres.get(fold(text.strip()))
    if isinstance(mapped, dict) and mapped.get("kind") in ("point", "imaging"):
        return mapped["kind"], mapped.get("family")
    return None


def _record(row, shelfmark, codes, locator, genres=None):
    genre_text = row.get("Character")
    genre = _genre_of(genre_text, genres)
    kind, genre_family = genre or ("point", None)
    code = row.get("Name")
    reading = matching.read_name(code, "", shelfmark, codes)
    folio = folio_key(row.get("Identifier"))
    folio_raw = row.get("Identifier")
    if not folio:
        folio = folio_key(reading.folio)
        folio_raw = next(
            (t.piece for t in reading.tokens if t.meaning == "folio"), folio or ""
        )
    position, note = _position(row)
    claims = []

    def claim(field, value, raw, rule=""):
        claims.append(Claim(field, value, raw, SOURCE, locator, rule))

    if code:
        claim("code", code, code)
    if folio:
        claim("folio", folio, folio_raw)
    family = reading.family
    if kind != "sample" and kind != "component":
        if family:
            raw = next((t.piece for t in reading.tokens if t.meaning == "code"), family)
            claim("technique", family, raw)
        elif genre_family:
            family = genre_family
            claim("technique", family, genre_text, GENRE_RULE)
    folded = genre_text.casefold()
    tags = [t.strip() for t in row.get("Tags").split(",")]
    tags = [t for t in tags if t and t.casefold() != folded]
    for tag in tags:
        claim("word", tag, tag)
    if position:
        claim("position", position, row.get("X"))
    if note:
        claim("note", note, row.get("Dimensions"))
    return {
        "kind": kind,
        "unknown": genre_text if genre is None and genre_text else None,
        "code": code or None,
        "family": family,
        "number": reading.number,
        "folio": folio,
        "claims": claims,
        "position": position,
        "tags": tags,
        "locator": locator,
        "sample_raw": code,
    }


def _partial(record, kind):
    return Partial(
        code=record["code"],
        family=record["family"],
        number=record["number"],
        folio=record["folio"],
        kind=kind,
        claims=tuple(record["claims"]),
        anchors=tuple(record["anchors"]),
    )


def read_export(data, name, shelfmark, codes, genres=None):
    """Read an Annotate-On export into partials, component zones and unknown genres.

    Zones of genre component are not partials: they come back as
    ``component_zones``. A sample zone ticks ``sample`` on the nearest measure
    of its page within 2 % of the image width, else is a partial of its own.
    ``ValueError("not_an_export")`` when the file has no ``Name`` column,
    ``ValueError("table_too_long")`` past ``TABLE_MAX_ROWS`` data lines. A
    partial is anchored by its line (``line:<n>``, the file's own numbering);
    a sample that ticks a measure adds its line to that measure's anchors.
    *genres* maps a folded genre to ``{"kind": "point" | "imaging", "family":
    family or None}``: a genre found there is read as that kind and family and
    is not reported unknown.
    """
    rows = list(csv.reader(io.StringIO(_decode(data)), delimiter=";"))
    if not rows or "Name" not in [h.strip() for h in rows[0]]:
        raise ValueError("not_an_export")
    columns = {}
    for i, header in enumerate(rows[0]):
        columns.setdefault(header.strip(), []).append(i)
    measures, samples, zones, unknown = [], [], [], []
    kept = 0
    for number, cells in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in cells):
            continue
        kept += 1
        if kept > TABLE_MAX_ROWS:
            raise ValueError("table_too_long")
        row = _Row(columns, cells)
        record = _record(row, shelfmark, codes, f"{name} line {number}", genres)
        record["anchors"] = [f"line:{number}"]
        if record["unknown"] and record["unknown"] not in unknown:
            unknown.append(record["unknown"])
        if record["kind"] == "component":
            zones.append(
                {
                    "label": record["code"],
                    "folio": record["folio"],
                    "position": record["position"],
                    "tags": record["tags"],
                }
            )
        elif record["kind"] == "sample":
            samples.append(record)
        else:
            measures.append(record)
    lone = []
    for sample in samples:
        target = _nearest(sample, measures)
        tick = Claim(
            "sample", True, sample["sample_raw"] or "", SOURCE, sample["locator"]
        )
        if target is not None:
            target["claims"].append(tick)
            target["anchors"].extend(sample["anchors"])
        else:
            sample["claims"].append(tick)
            lone.append(sample)
    partials = [_partial(m, m["kind"]) for m in measures]
    partials += [_partial(s, "point") for s in lone]
    return Export(tuple(partials), tuple(zones), tuple(unknown))
