"""Shapes shared by every source adapter of an analyses batch."""

import re
from dataclasses import dataclass

from manuspectrum.measurement_files.catalogue import fold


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
    normalises them; ``code`` is as the lab writes it. ``stem`` is the base name
    that identifies the measurement (``stem_of``): set by the files source and
    by a table line that names its file, ``None`` otherwise. ``stems`` lists
    every stem a partial gathers (the repeats of one measurement), ``stem``
    first. ``anchors`` name what the partial was read from (``item:<id>``,
    ``analysis:<id>``, ``line:<n>``): they depend only on the source, so they
    are the same at every rebuild.
    """

    code: str | None
    family: str | None
    number: str | None
    folio: str | None
    kind: str = "point"
    claims: tuple[Claim, ...] = ()
    item_ids: tuple[str, ...] = ()
    analysis_id: str | None = None
    stem: str | None = None
    stems: tuple[str, ...] = ()
    anchors: tuple[str, ...] = ()


def row_key(family, number, folio):
    """``"xrf:3@31v"``; a missing part is ``?``."""
    return f"{family or '?'}:{number or '?'}@{folio or '?'}"


_EXTENSION_MAX = 5
_SPECTRUM_WORD = re.compile(r"[\s_\-]+spectrum$", re.IGNORECASE)


def plain_stem_of(name: str) -> str:
    """*name* as written, without folder, extensions and a trailing ``spectrum`` word.

    An extension is up to five letters after a dot; several are dropped
    (``a.asd.txt`` is ``a``). A numbered extension stays (``scan.0`` and
    ``scan.1`` are two OPUS measurements saved under one name).
    """
    base = re.split(r"[\\/]+", name or "")[-1].strip()
    while True:
        stem, dot, extension = base.rpartition(".")
        if not (
            dot
            and stem.strip()
            and len(extension) <= _EXTENSION_MAX
            and extension.isalpha()
        ):
            break
        base = stem.strip()
    bare = _SPECTRUM_WORD.sub("", base)
    return bare.strip() or base


def stem_of(name: str) -> str:
    """The key of a measurement named by a file: ``plain_stem_of`` folded, whitespace collapsed.

    A raw file and its exported text, in any folder, share it.
    """
    return " ".join(fold(plain_stem_of(name)).split())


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
