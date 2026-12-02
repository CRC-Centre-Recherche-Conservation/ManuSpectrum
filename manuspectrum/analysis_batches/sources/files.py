"""Measurement files already prepared by the files pipeline, as partial records."""

import re
from dataclasses import dataclass
from datetime import date

from manuspectrum.analysis_batches.sources.base import (
    Claim,
    Partial,
    folio_key,
    plain_stem_of,
    stem_of,
)
from manuspectrum.measurement_files import matching
from manuspectrum.measurement_files.catalogue import fold

CONTENT_RULE = "family of the file content"
READABLE_OUTCOMES = ("csv", "raw_only")
_DATE = re.compile(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})(?:[ T]\d.*)?$")
_NOT_WORDS = ("code", "number", "folio", "shelfmark")


DAY_MONTH_READ = "day and month order read from the values"
DAY_MONTH_UNKNOWN = "day and month order unknown"


def _valid(year, month, day):
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _read_date(text):
    """``(value, rule)`` of an acquisition stamp, or ``None``.

    Year-first dates are ISO. A day/month/year date whose two orders differ
    and are both valid gives both candidates, day-first first.
    """
    found = _DATE.match((text or "").strip())
    if not found:
        return None
    first, second, third = found.groups()
    if len(first) == 4:
        iso = _valid(int(first), int(second), int(third))
        return (iso, "") if iso else None
    if len(third) != 4:
        return None
    year = int(third)
    day_first = _valid(year, int(second), int(first))
    month_first = _valid(year, int(first), int(second))
    if day_first and month_first and day_first != month_first:
        return {"candidates": [day_first, month_first]}, DAY_MONTH_UNKNOWN
    if day_first and month_first:
        return day_first, ""
    if day_first or month_first:
        return day_first or month_first, DAY_MONTH_READ
    return None


def _facts(item):
    return {f["key"]: f for f in item.facts}


def _claims(item, reading, folio, family, from_content, plain):
    name = item.source_name
    claims = []
    code = "".join(
        t.piece for t in reading.tokens if t.meaning == "code" and t.source != "folder"
    )
    code = code or plain
    claims.append(Claim("code", code, code, "name", name))
    if folio:
        raw = next((t.piece for t in reading.tokens if t.meaning == "folio"), "")
        claims.append(Claim("folio", folio, raw or folio, "name", name))
    if family:
        if from_content:
            claims.append(
                Claim(
                    "technique",
                    family,
                    item.content_preset,
                    "header",
                    name,
                    CONTENT_RULE,
                )
            )
        else:
            raw = next((t.piece for t in reading.tokens if t.meaning == "code"), family)
            claims.append(Claim("technique", family, raw, "name", name))
    facts = _facts(item)
    stamp = facts.get("acquired_at")
    if stamp:
        read = _read_date(stamp["value"])
        if read:
            value, rule = read
            claims.append(Claim("date", value, stamp["value"], "header", name, rule))
    instrument, serial = facts.get("instrument"), facts.get("serial_number")
    if instrument or serial:
        value = {
            "name": instrument["value"] if instrument else None,
            "serial": serial["value"] if serial else None,
        }
        raw = " ".join(f["value"] for f in (instrument, serial) if f)
        claims.append(Claim("instrument", value, raw, "header", name))
    return claims


@dataclass
class _Group:
    stems: list
    family: str | None = None
    number: str | None = None
    folio: str | None = None
    analysis: str | None = None
    rank: int = 0
    plain: str = ""
    entries: list = None

    def __post_init__(self):
        self.entries = []


@dataclass(frozen=True)
class FilesRead:
    """What ``read_files`` makes of a batch: its partials and the files it set aside.

    ``others`` are the prepared measurements whose name reads another
    shelfmark than the document's, in the order they were read.
    """

    partials: list
    others: list


def _words(group, shelfmark, codes):
    """The words of a stem besides code, number, page and shelfmark, a glued trailing mark dropped.

    Read from the stem alone, so an extension or a folder never counts. A
    repeat mark is one trailing letter or digit stuck to the last token
    (``X03b``): a separate letter (``X03_b``) is a word.
    """
    reading = matching.read_name(group.plain + ".txt", "", shelfmark, codes)
    named = [t for t in reading.tokens if t.source != "folder"]
    words = [t for t in named if t.meaning not in _NOT_WORDS]
    if (
        words
        and words[-1] is named[-1]
        and len(words[-1].piece) == 1
        and re.search(
            r"[0-9A-Za-z]" + re.escape(words[-1].piece) + "$", group.plain, re.I
        )
    ):
        words.pop()
    return tuple(fold(t.piece) for t in words)


def _same_words(first, second):
    """Equal word lists, or equal but for one extra trailing character on the last word."""
    if first == second:
        return True
    for short, long in ((first, second), (second, first)):
        if (
            short
            and len(short) == len(long)
            and short[:-1] == long[:-1]
            and len(long[-1]) == len(short[-1]) + 1
            and long[-1].startswith(short[-1])
        ):
            return True
    return False


def _repeats(groups, shelfmark, codes):
    """``groups`` with the repeats of one measurement gathered, in first-read order.

    Stems that differ are repeats when family, number and page are all read
    and the other words of their names are the same.
    """
    buckets = {}
    for group in groups:
        if group.family and group.number and group.folio:
            buckets.setdefault((group.family, group.number, group.folio), []).append(
                group
            )
    parent = {id(g): g for g in groups}

    def root(group):
        while parent[id(group)] is not group:
            group = parent[id(group)]
        return group

    for bucket in buckets.values():
        if len(bucket) < 2:
            continue
        words = {id(g): _words(g, shelfmark, codes) for g in bucket}
        for i, first in enumerate(bucket):
            for second in bucket[i + 1 :]:
                if _same_words(words[id(first)], words[id(second)]):
                    a, b = root(first), root(second)
                    if a is not b:
                        keep, drop = sorted((a, b), key=lambda g: g.rank)
                        parent[id(drop)] = keep
    merged = {}
    for group in groups:
        merged.setdefault(id(root(group)), []).append(group)
    result = []
    for members in merged.values():
        first = members[0]
        for other in members[1:]:
            first.stems.extend(other.stems)
            first.entries.extend(other.entries)
            first.family = first.family or other.family
            first.number = first.number or other.number
            first.folio = first.folio or other.folio
            first.analysis = first.analysis or other.analysis
        first.entries.sort(key=lambda e: e[0])
        first.stems = sorted(first.stems)
        result.append(first)
    return result


def _names_document(reading):
    """Whether a name reading found the document's own shelfmark."""
    return not reading.other_shelfmark and any(
        t.meaning == "shelfmark" for t in reading.tokens
    )


def read_files(items, shelfmark, codes, keep_other=False):
    """The ``FilesRead`` of the prepared measurements of *items*.

    Only items of nature ``measure``, state ``prepared`` and outcome ``csv`` or
    ``raw_only`` are read. A file whose name carries an alert word gives no
    partial. A file whose name reads another shelfmark than the document's is
    listed in ``others`` and gives no partial, unless *keep_other* — and only
    when some file of the batch names the document's shelfmark: in a batch
    whose names never carry it, a leading code is not another object.

    One partial per stem (``base.stem_of``): the files of one measurement, in
    any folder or format, are one partial. Files whose stems differ are one
    partial only when they are repeats of one measurement (family, number and
    page all read, same other words). ``family``, ``number``, ``folio`` and
    ``code`` are read from the names and kept as fields and claims; the code
    claim comes from the name alone and is the stem as written when the name
    holds no code. A file that says nothing else is a partial of its own.
    """
    groups = {}
    others = []
    ordered = sorted(items, key=lambda i: (i.relative_dir, i.source_name, str(i.id)))
    read = [
        (
            rank,
            item,
            matching.read_name(item.source_name, item.relative_dir, shelfmark, codes),
        )
        for rank, item in enumerate(ordered)
        if item.nature == "measure"
        and item.state == "prepared"
        and item.outcome in READABLE_OUTCOMES
    ]
    named = any(_names_document(reading) for _, _, reading in read)
    for rank, item, reading in read:
        if reading.alerts:
            continue
        if reading.other_shelfmark and named and not keep_other:
            others.append(item)
            continue
        content = (
            matching.family_of(item.content_preset) if item.content_preset else None
        )
        family = content or reading.family
        folio = folio_key(reading.folio)
        plain = plain_stem_of(item.source_name)
        stem = stem_of(item.source_name) or str(item.id)
        group = groups.get(stem)
        if group is None:
            group = groups[stem] = _Group([stem], rank=rank, plain=plain)
        group.family = group.family or family
        group.number = group.number or reading.number
        group.folio = group.folio or folio
        if group.analysis is None and item.proposed_analysis_id:
            group.analysis = str(item.proposed_analysis_id)
        claims = _claims(item, reading, folio, family, bool(content), plain or stem)
        group.entries.append((rank, claims, str(item.id)))
    gathered = _repeats(list(groups.values()), shelfmark, codes)
    partials = []
    for group in gathered:
        claims = [c for _, cl, _i in group.entries for c in cl]
        ids = [i for _, _c, i in group.entries]
        partials.append(
            Partial(
                code=next((c.value for c in claims if c.field == "code"), None),
                family=group.family,
                number=group.number,
                folio=group.folio,
                claims=tuple(claims),
                item_ids=tuple(ids),
                analysis_id=group.analysis,
                stem=group.stems[0],
                stems=tuple(group.stems),
                anchors=tuple(f"item:{i}" for i in ids),
            )
        )
    return FilesRead(partials, others)


def partials(items, shelfmark, codes, keep_other=False):
    """The partials of ``read_files``."""
    return read_files(items, shelfmark, codes, keep_other).partials
