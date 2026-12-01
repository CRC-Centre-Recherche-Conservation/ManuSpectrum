"""Shapes shared by every source adapter of an analyses batch."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Claim:
    """One value a source states for a field, with where it was read.

    ``rule`` is non-empty when the value was derived, not copied.
    """

    field: str
    value: object
    raw: str
    source: str
    locator: str
    rule: str = ""


@dataclass(frozen=True)
class Partial:
    """What one source knows of one measurement, before sources are merged.

    ``family``, ``number`` and ``folio`` are as ``measurement_files.matching``
    normalises them; ``code`` is as the lab writes it. ``anchors`` name what the
    partial was read from (``item:<id>``, ``analysis:<id>``, ``line:<n>``):
    they depend only on the source, so they are the same at every rebuild.
    """

    code: str | None
    family: str | None
    number: str | None
    folio: str | None
    kind: str = "point"
    claims: tuple[Claim, ...] = ()
    item_ids: tuple[str, ...] = ()
    analysis_id: str | None = None
    anchors: tuple[str, ...] = ()


def row_key(family, number, folio):
    """``"xrf:3@31v"``; a missing part is ``?``."""
    return f"{family or '?'}:{number or '?'}@{folio or '?'}"


_FOLIO = re.compile(r"(\d+)\s*(recto|verso|r|v)?(?![a-z])", re.IGNORECASE)


def folio_key(text):
    """A page as digits and an optional side, lower-case: ``"F. 012 R"`` is ``"12r"``.

    ``None`` when *text* holds no digit.
    """
    found = _FOLIO.search(text or "")
    if not found:
        return None
    side = (found.group(2) or "")[:1].lower()
    return f"{int(found.group(1))}{side}"
