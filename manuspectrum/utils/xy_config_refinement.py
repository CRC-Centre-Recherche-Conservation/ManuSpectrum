"""Refine the configuration of a measurement file from what the file holds.

A technique resolves to one configuration. FORS, for instance, expects a white
reference column and divides by it; a provider may deposit the reflectance it
already computed, in two columns. ``refine_entries`` reads such a file once,
after deposit, and moves its entry to the ``ALREADY_COMPUTED_TWIN`` of its
configuration when the file shows it:

* the entry is ``auto`` (a ``manual`` entry is the curator's and is never read),
  holds the configuration of a preset that has a twin, and names a readable
  text format within ``SPECTRUM_PREVIEW_MAX_BYTES``;
* the first data row does not reach the configuration's reference column
  (``xy_transforms.processing`` answers ``mismatch``);
* the file has at least two points and every finite y of its first
  ``MAX_DATA_ROWS`` data rows lies in [``Y_MIN``, ``Y_MAX``], the range of a
  reflectance fraction (counts and percentages fall outside it).

Only ``rendererConfig`` changes; the source stays ``auto``. Anything else is
left as it is, and a file that cannot be read leaves its entry untouched. The
stored path of a file is its ``File`` row, never a path written in tile data.
"""

import itertools
import logging
import math
import os
import uuid

from django.conf import settings

from arches.app.models.models import File

from manuspectrum.constants.xy_presets import (
    ALREADY_COMPUTED_TWIN,
    CONFIG_SOURCE_AUTO,
    CONFIG_SOURCE_KEY,
    XY_PRESETS,
)
from manuspectrum.models import RendererConfig
from manuspectrum.utils.spectrum_preview import open_text, is_readable, parse_rows
from manuspectrum.utils.xy_transforms import is_data_row, processing, resolve_columns

logger = logging.getLogger(__name__)

MAX_DATA_ROWS = 200
Y_MIN = -0.1
Y_MAX = 2.0

_CONFIG_ID_OF_PRESET = {key: preset["config_id"] for key, preset in XY_PRESETS.items()}
_TWIN_CONFIG_ID = {
    _CONFIG_ID_OF_PRESET[key]: _CONFIG_ID_OF_PRESET[twin]
    for key, twin in ALREADY_COMPUTED_TWIN.items()
}


def stored_paths(entries, tile_id):
    """``{file id: stored path}`` of the files the *entries* name, in one query.

    Only the files whose ``File`` row hangs from the tile *tile_id*: an entry
    naming the file of another tile is not located.
    """
    ids = {}
    for item in entries:
        file_id = _canonical(item.get("file_id")) if isinstance(item, dict) else None
        if file_id:
            ids[file_id] = None
    if not ids:
        return {}
    rows = File.objects.filter(pk__in=list(ids), tile_id=tile_id).defer(
        "thumbnail_data"
    )
    return {str(row.pk): row.path.path for row in rows.iterator() if row.path.name}


def refine_entries(entries, tile_id, paths=stored_paths):
    """``(entries, switched)``: the entries of tile *tile_id* refined, and the file ids that switched.

    *paths* maps the entries and the tile to ``{file id: stored path}``. The entries given
    are not modified; a switched entry is a copy.
    """
    candidates = [item for item in entries if _is_candidate(item)]
    if not candidates:
        return entries, []
    located = paths(candidates, tile_id)
    candidate_ids = {id(item) for item in candidates}
    configs = {}
    refined, switched = [], []
    for item in entries:
        twin = _twin_for(item, located, configs) if id(item) in candidate_ids else None
        if twin is None:
            refined.append(item)
            continue
        refined.append({**item, "rendererConfig": twin})
        switched.append(str(item["file_id"]))
    return refined, switched


def mismatched_entries(entries, tile_id, paths=stored_paths, configs=None):
    """The entries of tile *tile_id*, ``auto`` or ``manual``, whose configuration names a reference column their file lacks.

    Each is ``(entry, configuration name)``. Only files that can be read are
    judged, and only under a configuration that names a reference column
    (``processing`` is never ``supplied`` for it): any other is not opened.
    """
    configs = {} if configs is None else configs
    located = paths(entries, tile_id)
    found = []
    for item in entries:
        if not isinstance(item, dict) or not item.get("rendererConfig"):
            continue
        stored = _stored_config(item["rendererConfig"], configs)
        if stored is None or not _readable(item, located):
            continue
        name, config = stored
        if processing(config, None) == "supplied":
            continue
        if processing(config, _head(item, located, config)[0]) == "mismatch":
            found.append((item, name))
    return found


def _canonical(value):
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        return None


def _is_candidate(item):
    return (
        isinstance(item, dict)
        and item.get(CONFIG_SOURCE_KEY) == CONFIG_SOURCE_AUTO
        and _canonical(item.get("rendererConfig")) in _TWIN_CONFIG_ID
    )


def _stored_config(config_id, configs):
    """``(name, config)`` of a stored configuration, memoised in *configs*; ``None`` when unknown."""
    key = _canonical(config_id)
    if key is None:
        return None
    if key not in configs:
        row = (
            RendererConfig.objects.filter(configid=key).values("name", "config").first()
        )
        configs[key] = (row["name"], row["config"] or {}) if row else None
    return configs[key]


def _located_path(item, located):
    file_id = _canonical(item.get("file_id"))
    return located.get(file_id) or located.get(str(item.get("file_id")))


def _readable(item, located):
    path = _located_path(item, located)
    if not path or not is_readable(path, item.get("name")):
        return False
    try:
        return os.path.getsize(path) <= settings.SPECTRUM_PREVIEW_MAX_BYTES
    except OSError:
        logger.warning(
            "XY refinement: stored file of %s is missing", item.get("file_id")
        )
        return False


def _twin_for(item, located, configs):
    """The twin's config id when the file of *item* holds a computed reflectance, else ``None``."""
    stored = _stored_config(item["rendererConfig"], configs)
    if stored is None or not _readable(item, located):
        return None
    config = stored[1]
    width, ys = _head(item, located, config)
    if width is None or processing(config, width) != "mismatch":
        return None
    if len(ys) < 2 or not all(Y_MIN <= y <= Y_MAX for y in ys):
        return None
    return _TWIN_CONFIG_ID[_canonical(item["rendererConfig"])]


def _head(item, located, config):
    """``(width, finite ys)`` of the first data rows of the file of *item*, ``(None, [])`` when unreadable."""
    path = _located_path(item, located)
    columns = resolve_columns(config)
    try:
        rows = _head_rows(path, columns["x"])
    except OSError:
        logger.warning(
            "XY refinement: stored file of %s cannot be read", item.get("file_id")
        )
        return None, []
    if not rows:
        return None, []
    ys = [
        row[columns["y"]]
        for row in rows
        if len(row) > columns["y"] and math.isfinite(row[columns["y"]])
    ]
    return len(rows[0]), ys


def _head_rows(path, x_index):
    """The first ``MAX_DATA_ROWS`` data rows of a stored text file."""
    with open_text(path) as handle:
        data_rows = (row for row in parse_rows(handle) if is_data_row(row, x_index))
        return list(itertools.islice(data_rows, MAX_DATA_ROWS))
