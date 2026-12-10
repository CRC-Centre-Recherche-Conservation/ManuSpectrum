"""Measurement files already prepared by the files pipeline, as partial records."""

import dataclasses
import re
from dataclasses import dataclass, field

from manuspectrum.analysis_batches.sources.base import (
    Claim,
    Partial,
    folder_of,
    folio_key,
    iso_day,
    plain_stem_of,
    stem_of,
)
from manuspectrum.measurement_files import matching
from manuspectrum.measurement_files.catalogue import fold

CONTENT_RULE = "family_of_content"
READABLE_OUTCOMES = ("csv", "raw_only")
_DATE = re.compile(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})(?:[ T]\d.*)?$")
_NOT_WORDS = ("code", "number", "folio")
OTHER_OBJECT_MIN_LETTERS = 2
SAME_NAME_CHOICES = ("join", "separate")


DAY_MONTH_READ = "day_month_read"
DAY_MONTH_UNKNOWN = "day_month_unknown"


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
        iso = iso_day(int(first), int(second), int(third))
        return (iso, "") if iso else None
    if len(third) != 4:
        return None
    year = int(third)
    day_first = iso_day(year, int(second), int(first))
    month_first = iso_day(year, int(first), int(second))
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
    folder: str = ""
    part: str = ""
    entries: list = field(default_factory=list)
    items: list = field(default_factory=list)


@dataclass(frozen=True)
class FilesRead:
    """What ``read_files`` makes of a batch.

    ``partials`` are the measurements read. ``others`` are the prepared
    measurements whose name reads another shelfmark than the document's and
    that no decision covers, in the order they were read. ``same_name`` lists,
    for each measurement gathering files of one name and extension from
    several folders with nothing else to tell them apart, those files as
    ``folder/name``; empty once the person decided (``same_name``).
    """

    partials: list
    others: list
    same_name: list = field(default_factory=list)


def _own(token, wanted):
    return (
        token.meaning == "shelfmark"
        and bool(wanted)
        and re.sub(r"[\W_]+", "", token.piece).casefold() == wanted
    )


def _words(group, shelfmark, codes):
    """The words of a stem besides code, number, page and the document's shelfmark.

    A glued trailing repeat mark is dropped.

    A leading group that is not the document's shelfmark (``S1``, ``Ms39``)
    is a word. Read from the stem alone, so an extension or a folder never
    counts. A repeat mark is one trailing letter or digit stuck to the last
    token (``X03b``): a separate letter (``X03_b``) is a word.
    """
    wanted = re.sub(r"[\W_]+", "", shelfmark or "").casefold()
    reading = matching.read_name(group.plain + ".txt", "", shelfmark, codes)
    named = [t for t in reading.tokens if t.source != "folder"]
    words = [t for t in named if t.meaning not in _NOT_WORDS and not _own(t, wanted)]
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
            buckets.setdefault(
                (group.folder, group.family, group.number, group.folio), []
            ).append(group)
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
            first.items.extend(other.items)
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


def _names_other(reading):
    """Whether a name reads another object.

    A leading group of at least two letters that is not the document's shelfmark.
    """
    return reading.other_shelfmark and any(
        t.meaning == "shelfmark"
        and sum(c.isalpha() for c in t.piece) >= OTHER_OBJECT_MIN_LETTERS
        for t in reading.tokens
    )


def _extension_of(item):
    return item.source_name.rpartition(".")[2].lower()


def _compatible(group, family, folio):
    """Whether a file reading *family* and *folio* may join *group*.

    Whatever both read is equal.
    """
    return (not group.family or not family or group.family == family) and (
        not group.folio or not folio or group.folio == folio
    )


def _part_name(group):
    return f"{group.family or '?'}@{group.folio or '?'}"


def _shared_names(group):
    """The files of *group* as ``folder/name`` when two of one extension differ by folder.

    Empty otherwise.
    """
    folders = {}
    for item in group.items:
        folders.setdefault(_extension_of(item), set()).add(
            folder_of(f"{item.relative_dir or ''}/")
        )
    if not any(len(found) > 1 for found in folders.values()):
        return []
    return [
        f"{item.relative_dir}/{item.source_name}".lstrip("/") for item in group.items
    ]


def _stem_duplicate_codes(groups):
    """Give the code claims of every group whose code another group of the same family also reads the stem of the group's first file, as written.

    Codes are compared folded. One spot measured by two techniques (``A12_XRF``,
    ``A12_Raman``) keeps its code. A group already coded by its stem keeps it.
    """
    held = {}
    for group in groups:
        for _rank, claims, _item in group.entries:
            for claim in claims:
                if claim.field == "code":
                    held.setdefault((fold(str(claim.value)), group.family), set()).add(
                        id(group)
                    )
    for group in groups:
        stem = group.plain or group.stems[0]
        group.entries = [
            (
                rank,
                [
                    (
                        dataclasses.replace(c, value=stem, raw=stem)
                        if c.field == "code"
                        and len(held[(fold(str(c.value)), group.family)]) > 1
                        else c
                    )
                    for c in claims
                ],
                item,
            )
            for rank, claims, item in group.entries
        ]


def read_files(
    items, shelfmark, codes, kept=(), set_aside=(), same_name=None, alert_kept=()
):
    """The ``FilesRead`` of the prepared measurements of *items*.

    Only items of nature ``measure``, state ``prepared`` and outcome in
    ``READABLE_OUTCOMES`` are read. A file whose name carries an alert word
    gives no partial unless its id is in *alert_kept* (the person put it
    back). A file whose name reads another object than the document
    (``_names_other``) is read as a row when its id is in *kept*, left out
    silently when in *set_aside*, else listed in ``others`` and given no
    partial; this only happens when some file of the batch names the
    document's shelfmark: in a batch whose names never carry it, a leading
    code is not another object.

    One partial per stem (``base.stem_of``) while the files agree: the files of
    one measurement, in any folder or format, are one partial, but files whose
    read families differ, or whose read pages differ, are different
    measurements and make one partial each (``Partial.part`` names the family
    and page); a file that reads neither joins the first part it is compatible
    with. Files whose stems differ are one partial only when they are repeats of
    one measurement (family, number and page all read, same other words).
    *same_name* ``"separate"`` also splits a stem by folder
    (``Partial.folder``); ``"join"`` keeps the folders together without
    announcing them; ``None`` keeps them together and lists them in
    ``FilesRead.same_name``. ``family``, ``number``, ``folio`` and ``code``
    are read from the names and kept as fields and claims; the code claim comes
    from the name alone and is the stem as written when the name holds no
    code. A file that says nothing else is a partial of its own.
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
        and item.decision != "aside"
    ]
    named = any(_names_document(reading) for _, _, reading in read)
    for rank, item, reading in read:
        if reading.alerts and str(item.id) not in alert_kept:
            continue
        if named and _names_other(reading):
            if str(item.id) in set_aside:
                continue
            if str(item.id) not in kept:
                others.append(item)
                continue
        content = (
            matching.family_of(item.content_preset) if item.content_preset else None
        )
        family = content or reading.family
        folio = folio_key(reading.folio)
        plain = plain_stem_of(item.source_name)
        stem = stem_of(item.source_name) or str(item.id)
        folder = (
            folder_of(f"{item.relative_dir or ''}/") if same_name == "separate" else ""
        )
        parts = groups.setdefault((folder, stem), [])
        group = next((g for g in parts if _compatible(g, family, folio)), None)
        if group is None:
            group = _Group([stem], rank=rank, plain=plain, folder=folder)
            parts.append(group)
        group.family = group.family or family
        group.number = group.number or reading.number
        group.folio = group.folio or folio
        if group.analysis is None and item.proposed_analysis_id:
            group.analysis = str(item.proposed_analysis_id)
        claims = _claims(item, reading, folio, family, bool(content), plain or stem)
        group.entries.append((rank, claims, str(item.id)))
        group.items.append(item)
    singles = []
    for parts in groups.values():
        if len(parts) > 1:
            taken = set()
            for group in parts:
                name, n = _part_name(group), 1
                while name in taken:
                    n += 1
                    name = f"{_part_name(group)}#{n}"
                taken.add(name)
                group.part = name
        singles.extend(parts)
    singles.sort(key=lambda g: g.rank)
    shared = []
    if same_name is None:
        shared = [names for g in singles if (names := _shared_names(g))]
    gathered = _repeats(singles, shelfmark, codes)
    _stem_duplicate_codes(gathered)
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
                part=group.part,
                folder=group.folder,
                anchors=tuple(f"item:{i}" for i in ids),
            )
        )
    return FilesRead(partials, others, shared)
