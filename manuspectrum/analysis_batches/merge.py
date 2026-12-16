"""Merge the partial records of every source into rows, keeping every claim."""

import dataclasses
import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping, Sequence

from manuspectrum.analysis_batches.sources.base import Claim, Partial, row_key
from manuspectrum.analysis_batches.sources.images import ISOLATED_RULE
from manuspectrum.constants.analysis_batches import (
    DEFAULT_PRIORITY,
    FIELD_PRIORITY,
    FIELDS,
    REQUIRED_FIELDS,
    ROW_TYPES,
)
from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS
from manuspectrum.measurement_files import matching
from manuspectrum.measurement_files.catalogue import fold
from manuspectrum.measurement_files.decisions import MACRO_MICRO
from manuspectrum.utils.dates import valid_day
from manuspectrum.utils.values import present

MULTI_VALUED = ("word",)
NEVER_CONFLICTING = ("code", "position", "instrument", "file", "type")
CAMPAIGN_SOURCE = "campaign"
CAMPAIGN_LOCATOR = "campaign"
TYPED_ANCHOR = "typed:"
KEY_MAX = 96
FILE_PREFIX = "file:"


@dataclass(frozen=True)
class RowDraft:
    key: str
    kind: str
    origin: str
    analysis_id: str | None
    cells: dict
    item_ids: tuple
    anchors: tuple = ()
    grouped: str = ""


@dataclass(frozen=True)
class ToDecide:
    kind: str
    key: str
    rows: tuple
    detail: dict


def degree_of(claim):
    """``typed``, ``assumed`` (campaign), ``deduced`` (a rule) or ``read``."""
    if claim.source == "typed":
        return "typed"
    if claim.source == CAMPAIGN_SOURCE:
        return "assumed"
    if claim.rule:
        return "deduced"
    return "read"


def _span(value):
    """``(start, end)`` ISO days of a day or a range, else ``None``."""
    if valid_day(value):
        return value, value
    if isinstance(value, Mapping) and "start" in value:
        start = value.get("start")
        end = value.get("end") or start
        if valid_day(start) and valid_day(end):
            return start, end
    return None


def _campaign_span(campaign):
    start = (campaign or {}).get("date_start")
    if not valid_day(start):
        return None
    end = campaign.get("date_end")
    return start, (end if valid_day(end) else start)


def _resolved_date(claim, campaign):
    """``((start, end), deduced)`` of a date claim, or ``None`` when unresolved.

    A ``candidates`` value counts as a day when exactly one candidate falls
    inside the campaign interval.
    """
    value = claim.value
    if isinstance(value, Mapping) and "candidates" in value:
        interval = _campaign_span(campaign)
        if interval is None:
            return None
        candidates = value["candidates"]
        inside = [
            c
            for c in (candidates if isinstance(candidates, (list, tuple)) else ())
            if valid_day(c) and interval[0] <= c <= interval[1]
        ]
        return ((inside[0], inside[0]), True) if len(inside) == 1 else None
    span = _span(value)
    return (span, False) if span else None


def normal(value):
    """*value* as it is compared: text folded, numbers as floats, containers by content."""
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, (int, float)):
        return ("num", float(value))
    if isinstance(value, str):
        return ("text", fold(value.strip()))
    if isinstance(value, Mapping):
        return ("map", tuple(sorted((str(k), normal(v)) for k, v in value.items())))
    if isinstance(value, (list, tuple)):
        return ("list", tuple(normal(v) for v in value))
    return ("other", repr(value))


def _claim_dict(claim):
    return {
        "value": claim.value,
        "raw": claim.raw,
        "source": claim.source,
        "locator": claim.locator,
        "rule": claim.rule,
    }


def _ordered(claims, field, priority):
    order = (priority or {}).get(field) or FIELD_PRIORITY.get(field, DEFAULT_PRIORITY)
    rank = {source: i for i, source in enumerate(order)}
    last = len(rank)
    return sorted(claims, key=lambda c: rank.get(c.source, last))


def _rivals(others, winner, field, priority):
    """The ``(claim, resolved)`` pairs of *others* that can still contradict *winner*.

    A field whose source order the person decided (*priority* names it) is
    settled: the first claim of the first source that has one wins, and no
    other claim contradicts it, whatever its source.
    """
    return [] if (priority or {}).get(field) else others


def _unanswered(rivals, winner):
    """The *rivals* that can still contradict *winner*: a typed winner is the person's answer to every other source, and only another typed claim contradicts it."""
    if winner.source != "typed":
        return rivals
    return [pair for pair in rivals if pair[0].source == "typed"]


def _cell(winner_claim, value, degree, conflict, claims):
    return {
        "value": value,
        "degree": degree,
        "source": winner_claim.source if winner_claim else None,
        "conflict": conflict,
        "claims": [_claim_dict(c) for c in claims],
    }


def _date_cell(claims, campaign, priority):
    ordered = _ordered(claims, "date", priority)
    resolved = [(c, _resolved_date(c, campaign)) for c in ordered]
    usable = [(c, r) for c, r in resolved if r is not None]
    if not usable:
        return _cell(None, None, None, False, ordered)
    winner, (span, deduced) = usable[0]
    value = span[0] if deduced else winner.value
    rivals = _rivals(usable[1:], winner, field="date", priority=priority)
    rivals = _unanswered(rivals, winner)
    conflict = any(
        other[0] > span[1] or other[1] < span[0] for _, (other, _d) in rivals
    )
    degree = "deduced" if deduced else degree_of(winner)
    return _cell(winner, value, degree, conflict, ordered)


def _word_cell(claims, priority):
    ordered = _ordered(claims, "word", priority)
    seen, values = set(), []
    for c in ordered:
        if present(c.value) and normal(c.value) not in seen:
            seen.add(normal(c.value))
            values.append(c.value)
    first = next((c for c in ordered if present(c.value)), None)
    if first is None:
        return _cell(None, None, None, False, ordered)
    return _cell(first, values, degree_of(first), False, ordered)


def _family(value):
    """The family of a technique *value*: its own when it is an item with an XY preset, else the value."""
    preset = TECHNIQUE_PRESETS.get(value) if isinstance(value, str) else None
    return matching.family_of(preset) if preset else value


def _differ(field, first, second):
    """Whether two claim values of *field* contradict each other.

    A technique that names an item and one that names a family agree when the
    item belongs to that family; two items agree only when they are the same.
    """
    if field == "technique" and isinstance(first, str) and isinstance(second, str):
        if first in TECHNIQUE_PRESETS and second in TECHNIQUE_PRESETS:
            return first != second
        return normal(_family(first)) != normal(_family(second))
    return normal(first) != normal(second)


def _plain_cell(field, claims, priority):
    ordered = _ordered(claims, field, priority)
    valued = [c for c in ordered if present(c.value)]
    if not valued:
        return _cell(None, None, None, False, ordered)
    winner = valued[0]
    rivals = _rivals([(c, None) for c in valued[1:]], winner, field, priority)
    rivals = _unanswered(rivals, winner)
    conflict = field not in NEVER_CONFLICTING and any(
        _differ(field, c.value, winner.value) for c, _ in rivals
    )
    return _cell(winner, winner.value, degree_of(winner), conflict, ordered)


def _campaign_claim(campaign):
    interval = _campaign_span(campaign)
    if interval is None:
        return None
    start, end = interval
    if start == end:
        return Claim("date", start, start, CAMPAIGN_SOURCE, CAMPAIGN_LOCATOR)
    return Claim(
        "date",
        {"start": start, "end": end},
        f"{start} - {end}",
        CAMPAIGN_SOURCE,
        CAMPAIGN_LOCATOR,
    )


def cell_of(field, claims, campaign, priority=None):
    """The cell of *field* from its *claims*, as ``merge`` computes it.

    A date field none of whose claims resolves takes the campaign dates as a
    claim of source ``campaign``.
    """
    claims = list(claims)
    if field == "date":
        if not any(_resolved_date(c, campaign) for c in claims):
            extra = _campaign_claim(campaign)
            if extra:
                claims.append(extra)
        return _date_cell(claims, campaign, priority)
    if field in MULTI_VALUED:
        return _word_cell(claims, priority)
    return _plain_cell(field, claims, priority)


def _cells(partials, campaign, priority):
    by_field = defaultdict(list)
    for p in partials:
        for c in p.claims:
            by_field[c.field].append(c)
    if "date" not in by_field and _campaign_claim(campaign):
        by_field["date"] = []
    cells = {}
    for field in [f for f in FIELDS if f in by_field] + [
        f for f in by_field if f not in FIELDS
    ]:
        cells[field] = cell_of(field, by_field[field], campaign, priority)
    return cells


def is_ready(cells, existing=False):
    """No cell in conflict and, for a new row, every required field valued."""
    if any(cell.get("conflict") for cell in cells.values()):
        return False
    if existing:
        return True
    return all(present((cells.get(f) or {}).get("value")) for f in REQUIRED_FIELDS)


def stored_key(key):
    """*key*, or a short digest of it when it would not fit ``AnalysisRow.key``."""
    if len(key) <= KEY_MAX:
        return key
    return "long:" + hashlib.sha1(key.encode("utf-8")).hexdigest()


def _is_typed(partial):
    return bool(partial.anchors) and all(
        a.startswith(TYPED_ANCHOR) for a in partial.anchors
    )


def _stored_only(partial):
    return (
        bool(partial.analysis_id)
        and not partial.item_ids
        and all(c.source == "existing" for c in partial.claims)
    )


def _keyless(partial, groups, running):
    """``(key, running)`` of a partial lacking family or number: its first anchor, else a counter."""
    folio = partial.folio or "?"
    if partial.anchors:
        anchor = partial.anchors[0]
        base = anchor if anchor.startswith(TYPED_ANCHOR) else f"?:{anchor}@{folio}"
        key, n = base, 1
        while key in groups:
            n += 1
            key = f"{base}#{n}"
        return key, running
    running += 1
    key = f"?:{running}@{folio}"
    while key in groups:
        running += 1
        key = f"?:{running}@{folio}"
    return key, running


def _identity(members):
    """``(family, number, page)``: the first value each of *members* gives."""
    return tuple(
        next((v for v in (getattr(m, f) for m in members) if v), None)
        for f in ("family", "number", "folio")
    )


def _file_rows(p, identities):
    """The keys of the file rows *p* could be a line of.

    Same family and number, same page or one of the two unread.
    """
    return [
        key
        for key, (family, number, folio) in identities.items()
        if family == p.family
        and number == p.number
        and (not p.folio or not folio or folio == p.folio)
    ]


def _exact_rows(p, identities):
    """The keys of the file rows whose family, number and page, all read, are *p*'s."""
    return [
        key
        for key, (family, number, folio) in identities.items()
        if p.folio and (family, number, folio) == (p.family, p.number, p.folio)
    ]


def _agrees(p, identity):
    """Whether *p* and *identity* agree on family and page wherever both read one."""
    family, _number, folio = identity
    return (not p.family or not family or p.family == family) and (
        not p.folio or not folio or p.folio == folio
    )


def _file_key(p, alias):
    """``file:[<folder>/]<stem>[|<part>]``: the row of a file partial."""
    folder = f"{p.folder}/" if p.folder else ""
    part = f"|{p.part}" if p.part else ""
    return f"{FILE_PREFIX}{folder}{alias.get(p.stem, p.stem)}{part}"


def _in_folder(keys, groups, folder):
    """The file rows of *keys* whose folder is *folder* or ends with it (``sub`` names ``run2/sub``)."""
    return [
        k
        for k in keys
        if groups[k][0].folder == folder or groups[k][0].folder.endswith(f"/{folder}")
    ]


def _note_ambiguity(ambiguous, found, own, detail=None):
    names = tuple(found + [own] if own else found)
    if len(names) > 1 and names not in [a[0] for a in ambiguous]:
        ambiguous.append((names, detail or {}))


def _group(partials):
    """``(groups, ambiguous)``: ``{key: [partials]}`` in first-seen order.

    ``ambiguous`` is a list of ``(names, detail)``. A file partial (a stem and
    items) is the row ``file:[<folder>/]<stem>[|<part>]`` (a repeat's other
    stems name the same row). A partial with a stem and no item (a table line,
    a typed row) joins the file row of its stem; when the stem is split in
    several rows, the one whose folder it names (a table line carries the folders
    written in its ``file`` cell), else the only one its family and page agree with; else, like a
    partial without stem, the only file row sharing its family, number and
    page, else it stays alone as ``file:<stem>``.

    A partial without stem that carries an analysis id joins the only row
    already carrying it; with several such rows it joins none and one ambiguity
    names them. Otherwise a stored analysis joins a file row only when family,
    number and page are read on both sides and equal. Any other partial without
    stem, with a family and a number, joins the only file row having them and
    its page (compared only when both have one), else the stem-less row of its
    key; with several candidates it is its own row and an ambiguity names them.
    """
    groups = {}
    ambiguous = []
    running = 0
    alias = {s: p.stem for p in partials if p.stem and p.item_ids for s in p.stems}
    by_stem = {}
    lines, rest = [], []
    for p in partials:
        if p.stem and p.item_ids:
            key = _file_key(p, alias)
            groups.setdefault(key, []).append(p)
            keys = by_stem.setdefault(alias.get(p.stem, p.stem), [])
            if key not in keys:
                keys.append(key)
        elif p.stem:
            lines.append(p)
        else:
            rest.append(p)
    file_keys = set(groups)

    def identities():
        found = {
            key: _identity(members)
            for key, members in groups.items()
            if key.startswith(FILE_PREFIX)
        }
        return {k: v for k, v in found.items() if v[0] and v[1]}

    file_identity = {k: _identity(groups[k]) for k in file_keys}
    file_rows = identities()
    for p in lines:
        stem = alias.get(p.stem, p.stem)
        carried = by_stem.get(stem, [])
        if len(carried) > 1 and p.folder:
            carried = _in_folder(carried, groups, p.folder) or carried
        if len(carried) == 1:
            groups[carried[0]].append(p)
            continue
        agreeing = [k for k in carried if _agrees(p, file_identity[k])]
        if len(agreeing) == 1:
            groups[agreeing[0]].append(p)
            continue
        found = _file_rows(p, file_rows)
        if len(found) == 1:
            groups[found[0]].append(p)
            continue
        own = f"{FILE_PREFIX}{stem}"
        if own in file_keys:
            own += "|line"
        groups.setdefault(own, []).append(p)
        _note_ambiguity(ambiguous, found, own)
    late = []
    for p in rest:
        if p.analysis_id:
            carrying = [
                k
                for k, members in groups.items()
                if any(m.analysis_id == p.analysis_id for m in members)
            ]
            if len(carrying) == 1:
                groups[carrying[0]].append(p)
                continue
            if carrying:
                _note_ambiguity(
                    ambiguous, carrying, None, {"analysis": str(p.analysis_id)}
                )
                continue
        if not p.family or not p.number:
            key, running = _keyless(p, groups, running)
            groups[key] = [p]
        else:
            late.append(p)
    known = identities()
    for p in late:
        if not p.folio:
            continue
        if _stored_only(p):
            found = _exact_rows(p, known)
        else:
            found = _file_rows(p, known)
        if len(found) == 1:
            groups[found[0]].append(p)
            continue
        own = row_key(p.family, p.number, p.folio)
        groups.setdefault(own, []).append(p)
        _note_ambiguity(ambiguous, found, own)
    for p in late:
        if p.folio:
            continue
        prefix = f"{p.family}:{p.number}@"
        files_found = [] if _stored_only(p) else _file_rows(p, known)
        found = files_found + [
            k for k in groups if k.startswith(prefix) and k != prefix + "?"
        ]
        if len(found) == 1:
            groups[found[0]].append(p)
            continue
        own = row_key(p.family, p.number, None)
        groups.setdefault(own, []).append(p)
        _note_ambiguity(ambiguous, found, own)
    return groups, ambiguous


_FOLIO_SORT = re.compile(r"^(\d+)(.*)$")


def _text(value):
    return value if isinstance(value, str) else None


def _natural(text):
    text = _text(text)
    found = _FOLIO_SORT.match(text or "")
    if found:
        return (0, int(found.group(1)), found.group(2), "")
    return (1, 0, "", text or "")


def _sort_key(folio, family, number):
    folio = _text(folio)
    return (folio is None, _natural(folio), _text(family) or "", _natural(number))


def _hand_sets(campaign):
    """``[(anchors, head)]`` of the well-formed ``campaign["groups"]``: the anchors of each entry, duplicates dropped, and the anchors of its head row (the first anchors when the entry names none)."""
    entries = (campaign or {}).get("groups")
    if not isinstance(entries, (list, tuple)):
        return []
    found = []
    for entry in entries:
        if not (isinstance(entry, Mapping) and isinstance(entry.get("anchors"), list)):
            continue
        anchors = list(dict.fromkeys(a for a in entry["anchors"] if isinstance(a, str)))
        head = entry.get("head")
        head = [a for a in head if a in anchors] if isinstance(head, list) else []
        found.append((anchors, head))
    return found


def _joined_by_hand(groups, campaign):
    """Join in *groups* the rows the person grouped (``campaign["groups"]``, a list of ``{"anchors": [...], "head": [...]}``); returns ``({key of a joined group: anchors of its head row}, {absorbed key: key that took it})``.

    The groups whose anchors meet one set become one, held by the group of the
    head's first anchor that still exists (its key, its first member), else of
    the set's first. A set keeps only the anchors some group still holds; under
    two it is ignored.
    """
    owner = {}
    for key, members in groups.items():
        for anchor in anchors_of(members):
            owner.setdefault(anchor, key)
    joined, absorbed = {}, {}
    for anchors, head_anchors in _hand_sets(campaign):
        known = [a for a in anchors if a in owner]
        held = list(dict.fromkeys(owner[a] for a in known))
        if len(known) < 2 or len(held) < 2:
            continue
        first = next((owner[a] for a in head_anchors if a in owner), held[0])
        held = [first, *(k for k in held if k != first)]
        head = held[0]
        own = set(anchors_of(groups[head]))
        for key in held[1:]:
            moved_members = groups.pop(key)
            groups[head].extend(moved_members)
            joined.pop(key, None)
            absorbed[key] = head
            for anchor in anchors_of(moved_members):
                owner[anchor] = head
        joined[head] = own | joined.get(head, set())
    return joined, absorbed


def grouped(partials: Sequence[Partial], campaign: Mapping | None = None) -> tuple:
    """``({row key: [partials]}, {key: head anchors})`` as ``merge`` groups them (before ``stored_key``), with the person's groupings of *campaign* applied; the second is ``_joined_by_hand``'s answer."""
    groups = _group(partials)[0]
    return groups, _joined_by_hand(groups, campaign)[0]


def anchors_of(members) -> tuple:
    """The anchors of *members* in order, without duplicates."""
    return tuple(dict.fromkeys(a for m in members for a in m.anchors))


def _choices(sources):
    """``[{"source", "value", "rows"}]``: per source, its most frequent value and the number of rows it speaks for.

    A row counts the first value its source gives it, the one it takes when
    the source is chosen.

    *sources* is ``{source: ({normal value: [count, value]}, {row keys})}`` in
    claim order; a tie keeps the value met first.
    """
    return [
        {
            "source": source,
            "value": max(values.values(), key=lambda counted: counted[0])[1],
            "rows": len(rows),
        }
        for source, (values, rows) in sources.items()
    ]


def _typed_type(members):
    """``(members, kind)``: the *members* adjusted to the analysis type a person typed, and the row kind.

    With no typed ``type`` claim the kind is ``imaging`` when a member is, else
    ``point`` and the members are returned as they are. ``point`` gives a
    ``point`` row and ``chemical_imaging`` an ``imaging`` row; both drop the
    technique claim the isolated-photo rule made (``ISOLATED_RULE``).
    ``macro_micro`` gives an ``imaging`` row and, when the row has no technique
    claim at all, adds the technique claim of the macro/micro family.
    """
    claims = [c for m in members for c in m.claims]
    typed = next(
        (
            c.value
            for c in claims
            if c.field == "type" and c.source == "typed" and c.value in ROW_TYPES
        ),
        None,
    )
    if typed is None:
        return members, (
            "imaging" if any(m.kind == "imaging" for m in members) else "point"
        )
    if typed in ("point", "chemical_imaging"):
        return [
            dataclasses.replace(
                m,
                claims=tuple(
                    c
                    for c in m.claims
                    if not (c.field == "technique" and c.rule == ISOLATED_RULE)
                ),
            )
            for m in members
        ], ("point" if typed == "point" else "imaging")
    if not any(c.field == "technique" for c in claims):
        members = [
            dataclasses.replace(
                members[0],
                claims=(
                    *members[0].claims,
                    Claim(
                        "technique",
                        MACRO_MICRO,
                        MACRO_MICRO,
                        "images",
                        "type",
                        ISOLATED_RULE,
                    ),
                ),
            ),
            *members[1:],
        ]
    return members, "imaging"


def _joined(groups, names, decision):
    """Gather the groups *names* into one when the person's *decision* is ``join``: into the one it names, else the first that exists. Returns ``{absorbed key: key that took it}``."""
    absorbed = {}
    if not isinstance(decision, Mapping) or decision.get("action") != "join":
        return absorbed
    held = [n for n in names if n in groups]
    target = decision.get("value")
    target = target if target in held else (held[0] if held else None)
    for name in held:
        if name != target:
            groups[target].extend(groups.pop(name))
            absorbed[name] = target
    return absorbed


def _holder(key, absorbed):
    """The key that holds what *key* held, following *absorbed* to its end."""
    while key in absorbed:
        key = absorbed[key]
    return key


def _after_hand_joins(names, detail, absorbed):
    """The *names* of an ambiguity once the person's grouping *absorbed* some rows, or ``()`` when it no longer asks anything.

    The candidate the ambiguity is about (its last name, unless the detail names an analysis) is
    gone when absorbed: nothing is left to decide. The others are replaced by
    the rows now holding them, once each.
    """
    own = None if "analysis" in (detail or {}) else names[-1]
    if own in absorbed:
        return ()
    held = tuple(dict.fromkeys(_holder(n, absorbed) for n in names))
    return held if len(held) > 1 else ()


def merge(
    partials: Sequence[Partial],
    campaign: Mapping,
    priority: Mapping[str, Sequence[str]] | None = None,
    *,
    keep_unreferenced: bool = False,
):
    """``(rows, to_decide)`` from the partials of every source.

    Partials are grouped once (``_group``): a file partial is the row
    ``file:<stem>`` (with its folder and part when the stem is split), a table
    line joins the file row of its stem or the only file row sharing its family,
    number and page, a stored analysis joins the row already carrying its id or
    a file row of the same family, number and page (all read), and another
    stem-less partial with family and number joins the only file row having
    them and its page (compared only when both have one), else the row of its
    ``row_key``, which other stem-less partials with that key share. With
    several candidates a partial stays its own row and an ``ambiguous_pair``
    names them, its key bounded by ``stored_key`` and the full names in
    ``detail["names"]``; when ``campaign["pairs"]`` holds ``join`` for that key
    the candidates are one row. A partial lacking family or number is always its own
    row, keyed by its first anchor (``typed:<id>`` for a typed row), else by a
    running counter. A row made only of stored analyses nothing else refers
    to is dropped unless *keep_unreferenced* or an ``ambiguous_pair`` names it.
    A row none of whose date claims resolves (none, or only unsettled
    candidates) takes the campaign dates as a claim of source ``campaign``;
    the unsettled claims stay listed. The winning claim of a field is the
    first with a value in the field's priority; ``word`` keeps every distinct
    value; a date claim of candidates counts only when the campaign interval
    holds exactly one of them. Keys longer than ``AnalysisRow.key`` are
    replaced by ``stored_key``.
    """
    campaign = campaign or {}
    groups, ambiguous = _group(partials)
    by_hand, absorbed = _joined_by_hand(groups, campaign)
    pairs = campaign.get("pairs") if isinstance(campaign.get("pairs"), Mapping) else {}
    to_decide = []
    named = set()
    pair_moves = {}
    for names, detail in ambiguous:
        names = _after_hand_joins(names, detail, absorbed) if absorbed else names
        if len(names) < 2:
            continue
        named.update(names)
        pair_moves.update(
            _joined(groups, names, (pairs or {}).get(stored_key(" | ".join(names))))
        )
        detail = detail or {
            "candidates": [stored_key(n) for n in names[:-1]],
            "names": list(names),
        }
        to_decide.append(
            ToDecide(
                "ambiguous_pair",
                stored_key(" | ".join(names)),
                tuple(stored_key(n) for n in names),
                detail,
            )
        )
    for key in [k for k in by_hand if k in pair_moves]:
        heads = by_hand.pop(key)
        by_hand[_holder(key, pair_moves)] = heads | by_hand.get(
            _holder(key, pair_moves), set()
        )
    sortable = []
    for key, members in groups.items():
        ids = {m.analysis_id for m in members if m.analysis_id}
        analysis_id = next((m.analysis_id for m in members if m.analysis_id), None)
        if len(ids) > 1:
            named.add(key)
            to_decide.append(
                ToDecide(
                    "ambiguous_pair", key, (stored_key(key),), {"analyses": sorted(ids)}
                )
            )
        if (
            not keep_unreferenced
            and key not in named
            and all(_stored_only(m) for m in members)
        ):
            continue
        item_ids = tuple(dict.fromkeys(i for m in members for i in m.item_ids))
        members, kind = _typed_type(members)
        cells = _cells(members, campaign, priority)
        folio = next((m.folio for m in members if m.folio), None)
        if folio is None:
            folio = (cells.get("folio") or {}).get("value")
        if analysis_id:
            origin = "existing"
        elif all(_is_typed(m) for m in members):
            origin = "typed"
        else:
            origin = "sources"
        draft = RowDraft(
            key=stored_key(key),
            kind=kind,
            origin=origin,
            analysis_id=analysis_id,
            cells=cells,
            item_ids=item_ids,
            anchors=anchors_of(members),
            grouped=(
                "hand"
                if key in by_hand
                else "folder" if any(m.grouping == "folder" for m in members) else ""
            ),
        )
        head = members[0]
        sortable.append((_sort_key(folio, head.family, head.number), draft))
    sortable.sort(key=lambda pair: pair[0])
    rows = [d for _, d in sortable]
    for field in FIELDS:
        involved = [r for r in rows if (r.cells.get(field) or {}).get("conflict")]
        if not involved:
            continue
        pairs = []
        sources = {}
        for r in involved:
            cell = r.cells[field]
            first = set()
            for c in cell["claims"]:
                if not present(c["value"]):
                    continue
                held = sources.setdefault(c["source"], ({}, set()))
                held[1].add(r.key)
                if c["source"] not in first:
                    first.add(c["source"])
                    counted = held[0].setdefault(normal(c["value"]), [0, c["value"]])
                    counted[0] += 1
                if c["source"] != cell["source"] or normal(c["value"]) != normal(
                    cell["value"]
                ):
                    pair = [cell["value"], c["value"]]
                    if pair not in pairs:
                        pairs.append(pair)
        to_decide.append(
            ToDecide(
                "conflict",
                field,
                tuple(r.key for r in involved),
                {"values": pairs, "choices": _choices(sources)},
            )
        )
    return rows, to_decide
