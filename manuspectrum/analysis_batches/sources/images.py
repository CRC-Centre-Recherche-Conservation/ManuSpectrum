"""Deposited images grouped into imaging acquisitions, as partial records."""

import re
from collections import defaultdict
from os.path import splitext

from manuspectrum.analysis_batches.sources.base import Claim, Partial, folio_key
from manuspectrum.measurement_files import matching

MIN_MAPS = 3
_LAST_SEGMENT = re.compile(r"[-_][^-_]*$")


def _key(name):
    """The file stem up to its last ``-`` or ``_`` segment."""
    stem = splitext(name)[0]
    return _LAST_SEGMENT.sub("", stem) or stem


def partials(items, shelfmark, codes):
    """``(partials, ungrouped_ids)`` of the items of nature ``image``.

    Images sharing a folder and an acquisition key, three or more, are one
    ``imaging`` partial whose ``code`` is the key and whose ``item_ids`` are in
    file-name order; the others are returned as ids, in file-name order. The
    technique is claimed only when the key holds a known code.
    """
    ordered = sorted(
        (i for i in items if i.nature == "image"),
        key=lambda i: (i.relative_dir, i.source_name, str(i.id)),
    )
    groups = defaultdict(list)
    for item in ordered:
        groups[(item.relative_dir, _key(item.source_name))].append(item)
    grouped, ungrouped = [], []
    for (folder, key), members in groups.items():
        if len(members) < MIN_MAPS:
            ungrouped.extend(members)
            continue
        locator = folder or members[0].source_name
        reading = matching.read_name(key, folder, shelfmark, codes)
        folio = folio_key(reading.folio)
        claims = [Claim("code", key, key, "images", locator)]
        if folio:
            raw = next((t.piece for t in reading.tokens if t.meaning == "folio"), folio)
            claims.append(Claim("folio", folio, raw, "images", locator))
        if reading.family:
            raw = next(
                (t.piece for t in reading.tokens if t.meaning == "code"), reading.family
            )
            claims.append(Claim("technique", reading.family, raw, "images", locator))
        grouped.append(
            Partial(
                code=key,
                family=reading.family,
                number=reading.number,
                folio=folio,
                kind="imaging",
                claims=tuple(claims),
                item_ids=tuple(str(m.id) for m in members),
            )
        )
    ungrouped.sort(key=lambda i: (i.relative_dir, i.source_name, str(i.id)))
    return grouped, [str(i.id) for i in ungrouped]
