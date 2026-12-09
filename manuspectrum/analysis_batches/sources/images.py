"""Deposited images grouped into imaging acquisitions, as partial records."""

import re
from collections import defaultdict
from os.path import splitext

from manuspectrum.analysis_batches.sources.base import Claim, Partial, folio_key
from manuspectrum.measurement_files import matching

MIN_MAPS = 3
_LAST_SEGMENT = re.compile(r"[-_][^-_]*$")
_BAND = re.compile(r"\d{3,4}\s?nm|UV[AFR]?|VIS|N?IR|SWIR|IRR|RGB", re.IGNORECASE)


def _key(name):
    """The file stem up to its last ``-`` or ``_`` segment."""
    stem = splitext(name)[0]
    return _LAST_SEGMENT.sub("", stem) or stem


def _segment(name):
    """The last ``-`` or ``_`` segment of the file stem."""
    stem = splitext(name)[0]
    found = _LAST_SEGMENT.search(stem)
    return found.group(0)[1:] if found else stem


def _kind(segment, shelfmark, codes):
    """``"band"``, ``"number"``, ``"label"`` or ``"code"``: what the last segment of a name is.

    A band label (a wavelength such as ``365nm``, ``UV``, ``VIS``, ``NIR``)
    is read before anything else. A purely numeric segment is a ``number``. A
    segment read as a measurement code (a family or a number) is a ``code``;
    any other is a ``label`` (an element, a map name).
    """
    if not segment:
        return "code"
    if _BAND.fullmatch(segment):
        return "band"
    if segment.isdigit():
        return "number"
    reading = matching.read_name(segment, "", shelfmark, codes)
    return "code" if reading.family or reading.number else "label"


def _counter(members, kinds):
    """Whether *members* are all plain numbers and consecutive integers (photos numbered one after another).

    Wavelengths such as 365, 450, 940 are not consecutive.
    """
    if not all(kinds[m.id] == "number" for m in members):
        return False
    numbers = sorted(int(_segment(m.source_name)) for m in members)
    return numbers == list(range(numbers[0], numbers[0] + len(numbers)))


def partials(items, shelfmark, codes):
    """``(partials, ungrouped_ids)`` of the items of nature ``image``.

    Images sharing a folder and an acquisition key, three or more, are one
    ``imaging`` partial whose ``code`` is the key and whose ``item_ids`` are in
    file-name order; the others are returned as ids, in file-name order. The
    technique is claimed only when the key holds a known code. A group forms
    only from names whose last segment is a band label (``365nm``, ``UV``), a
    label (an element) or plain numbers that are not consecutive; a zero-padded
    number, consecutive numbers and a segment read as a measurement code stay
    apart (``IMG_0001.jpg``, ``P_1.jpg``, ``S1_f1v_X01.jpg``).
    """
    ordered = sorted(
        (i for i in items if i.nature == "image"),
        key=lambda i: (i.relative_dir, i.source_name, str(i.id)),
    )
    kinds = {i.id: _kind(_segment(i.source_name), shelfmark, codes) for i in ordered}
    candidates = defaultdict(list)
    grouped, ungrouped = [], []
    for item in ordered:
        if kinds[item.id] == "code" or (
            kinds[item.id] == "number" and _segment(item.source_name).startswith("0")
        ):
            ungrouped.append(item)
        else:
            candidates[(item.relative_dir, _key(item.source_name))].append(item)
    groups = {}
    for group, members in candidates.items():
        if _counter(members, kinds):
            ungrouped.extend(members)
        else:
            groups[group] = members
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
                anchors=tuple(f"item:{m.id}" for m in members),
            )
        )
    ungrouped.sort(key=lambda i: (i.relative_dir, i.source_name, str(i.id)))
    return grouped, [str(i.id) for i in ungrouped]
