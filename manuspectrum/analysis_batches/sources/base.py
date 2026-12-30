"""Shapes shared by every source adapter of an analyses batch."""

import re
from dataclasses import dataclass
from datetime import date

from django.conf import settings

from manuspectrum.constants.analysis_batches import DOCUMENT_SUFFIXES, image_suffixes
from manuspectrum.measurement_files.catalogue import fold


def iso_day(year, month, day):
    """The ISO text of a calendar day, or ``None`` when it does not exist."""
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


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
    first. ``part`` and ``folder`` complete the row key of a file partial when
    its stem alone does not tell measurements apart (``files.read_files``): the
    family and page that split the stem, the folder that separates same-named
    files; both empty otherwise. ``anchors`` name what the partial was read
    from (``item:<id>``, ``analysis:<id>``, ``line:<n>``): they depend only on
    the source, so they are the same at every rebuild. ``grouping`` is
    ``"folder"`` for images the folder rule gathered (``sources.images``), else
    empty.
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
    part: str = ""
    folder: str = ""
    anchors: tuple[str, ...] = ()
    grouping: str = ""


def row_key(family, number, folio):
    """``"xrf:3@31v"``; a missing part is ``?``."""
    return f"{family or '?'}:{number or '?'}@{folio or '?'}"


_SPECTRUM_WORD = re.compile(r"[\s_\-]+spectrum$", re.IGNORECASE)


def known_extensions():
    """The file extensions the project declares, lower-case without the dot.

    The accepted types of the deposit (``settings.FILE_TYPES``), the text and
    raw measurement formats, and the image, document and text suffixes of the
    analyses intake. A number (an OPUS ``.0``) is no extension here.
    """
    from manuspectrum.analysis_batches.nature import TEXT_SUFFIXES

    declared = (
        *settings.FILE_TYPES,
        *settings.XY_TEXT_FILE_FORMATS,
        *settings.RAW_INSTRUMENT_EXTENSIONS,
        *image_suffixes(),
        *DOCUMENT_SUFFIXES,
        *TEXT_SUFFIXES,
    )
    names = (entry.lower().lstrip(".") for entry in declared)
    return frozenset(name for name in names if name and not name.isdigit())


def plain_stem_of(name: str) -> str:
    """*name* as written, without folder, extensions and a trailing ``spectrum`` word.

    A suffix is dropped only when it is a known extension (``known_extensions``);
    several are dropped (``a.asd.txt`` is ``a``). A numbered suffix and any
    other word stay: ``scan.0`` and ``scan.1`` are two OPUS measurements saved
    under one name, ``x.front.spx`` is ``x.front``.
    """
    base = re.split(r"[\\/]+", name or "")[-1].strip()
    known = known_extensions()
    while True:
        stem, dot, extension = base.rpartition(".")
        if not (dot and stem.strip() and extension.lower() in known):
            break
        base = stem.strip()
    bare = _SPECTRUM_WORD.sub("", base)
    return bare.strip() or base


def folder_of(name: str) -> str:
    """The folders written in *name*, folded and joined by ``/`` (``Run1\\Sub/a.spx`` gives ``run1/sub``); empty for a bare name."""
    folders = re.split(r"[\\/]+", name or "")[:-1]
    return "/".join(p for p in (fold(f).strip() for f in folders) if p)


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
