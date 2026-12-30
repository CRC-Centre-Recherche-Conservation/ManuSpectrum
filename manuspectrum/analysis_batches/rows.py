"""The rows of an analyses batch: built from every source, rebuilt, typed into.

``build_rows`` reads what the batch holds (measurements prepared by the
measurement pipeline, tables, annotation exports, images, the analyses already
stored, the rows typed by hand), merges the partial records and writes the
run's ``AnalysisRow``s in one transaction. A row is found again at a rebuild by
its anchors (what it was read from), never by its key: it keeps its id, and
what a person typed travels with it. What needs a decision goes to
``run.options["to_decide"]``.
"""

import dataclasses
import json
import logging
import math
import uuid
from collections import Counter
from collections.abc import Mapping
from functools import partial
from types import SimpleNamespace

from celery.exceptions import SoftTimeLimitExceeded
from django.db import transaction
from django.db.models import CharField, Max, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from manuspectrum.analysis_batches import (
    closeups,
    geometry,
    merge,
    placement,
    settings_store,
    targets,
)
from manuspectrum.analysis_batches.merge import ToDecide
from manuspectrum.analysis_batches.sources import (
    annotate_on,
    existing,
    files,
    images,
    table,
)
from manuspectrum.analysis_batches.sources.base import (
    Claim,
    Partial,
    folio_key,
    stem_of,
)
from manuspectrum.constants.analysis_batches import (
    FIELDS,
    MAX_BULK_ROWS,
    MAX_TYPED_ROWS,
    ROW_KINDS,
    ROW_TYPES,
    TABLE_SCAN_ROWS,
    TYPED_ONLY_FIELDS,
)
from manuspectrum.measurement_files import matching, prepare, staging
from manuspectrum.measurement_files.catalogue import fold
from manuspectrum.measurement_files.decisions import FAMILIES
from manuspectrum.models import (
    AnalysisRow,
    MeasurementItem,
    MeasurementRun,
)
from manuspectrum.utils.dates import valid_day
from manuspectrum.utils.uuids import as_uuid

logger = logging.getLogger(__name__)

TYPED = "typed"
EDITABLE_STATES = ("collecting", "review")
SOURCE_NATURES = ("table", "annotations")
"""The natures of the deposited files that are read as sources of claims; one in ``options["removed_sources"]`` is not read."""
FIXED_STATES = ("written", "kept", "undone")
"""Row states that hold a journal: such a row is never edited, deleted, re-keyed or rebuilt."""
FREE_TEXT_SOURCES = ("table", "annotations")
NAMING_EXAMPLES = 3
NAMING_SCAN = 200
OTHER_OBJECT_EXAMPLES = 50
SAME_NAME_EXAMPLES = 3
SAME_NAME_FILES = 10
OTHER_OBJECT_CHOICES = ("keep", "set_aside")
SAME_NAME_CHOICES = files.SAME_NAME_CHOICES
UNREADABLE = "unreadable_table"
TABLE_REASONS = ("table_too_long", "table_too_wide")
GENRE_PREFIX = "genre:"
TEXT_MAX = 200
WORD_MAX = 100
WORDS_MAX = 20


def set_options(run, update=None, **values):
    """Merge into ``run.options`` under the run's row lock; other keys are kept.

    *update* is a callable taking the locked options and returning the keys to
    merge; *values* are merged after it. Refreshes ``run.updated_at``.
    """
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        merged = {**locked.options, **(update(locked.options) if update else {})}
        locked.options = {**merged, **values}
        locked.save(update_fields=["options", "updated_at"])
    run.options = locked.options


def touch(run):
    """Record that a person worked on *run* (the purge counts from ``updated_at``)."""
    MeasurementRun.objects.filter(pk=run.pk).update(updated_at=timezone.now())


def _fail(item, reason=UNREADABLE):
    MeasurementItem.objects.filter(pk=item.pk).update(
        state="failed", error=reason, touched_at=timezone.now()
    )
    item.state, item.error = "failed", reason


def _family_of_word(word, words, common):
    """The family a free-text technique word stands for, or ``None``.

    The person's ``word`` settings first, then the common codes (*common*,
    ``matching.common_codes()``), then a family name itself.
    """
    text = str(word).strip()
    key = fold(text)
    found = words.get(key)
    if isinstance(found, str) and found:
        return found
    found = common.get(key.replace("-", ""))
    if found:
        return found
    return key if key in FAMILIES else None


def _translate_techniques(partials, words, excluded, unknown, labels=None):
    """The partials with each free-text technique claim turned into a family or an item.

    A word the person mapped comes first, then a label of a technique item
    (*labels*, ``targets.technique_labels``): the claim takes that item's id,
    which says more than its family. Then the common codes and the family
    names. A word nobody recognises keeps its raw text, loses its value and is
    added to *unknown* (``{folded word: word as written}``), unless the person
    excluded it (*excluded*, folded words): it then keeps an empty value only.
    """
    labels = labels or {}
    common = matching.common_codes()
    result = []
    for partial in partials:
        claims = []
        for claim in partial.claims:
            if claim.field == "technique" and claim.source in FREE_TEXT_SOURCES:
                word = claim.value if isinstance(claim.value, str) else claim.raw
                key = fold(str(word).strip())
                family = None
                if not (isinstance(words.get(key), str) and words.get(key)):
                    family = labels.get(targets.label_key(word))
                family = family or _family_of_word(word, words, common)
                if family is None and key not in excluded:
                    unknown.setdefault(key, str(word).strip())
                claim = dataclasses.replace(claim, value=family)
            claims.append(claim)
        result.append(dataclasses.replace(partial, claims=tuple(claims)))
    return result


def _typed_claims(row):
    """``{field: [Claim]}``: every typed claim in the cells of *row*.

    A claim keeps a ``typed:<row id>`` locator it already carries, else takes
    the one of *row*.
    """
    found = {}
    for field, cell in row.cells.items():
        for claim in cell.get("claims", ()):
            if claim.get("source") == TYPED:
                locator = claim.get("locator") or ""
                if not locator.startswith(merge.TYPED_ANCHOR):
                    locator = f"{merge.TYPED_ANCHOR}{row.id}"
                found.setdefault(field, []).append(
                    Claim(
                        field,
                        claim["value"],
                        claim.get("raw", ""),
                        TYPED,
                        locator,
                        claim.get("rule") or "",
                    )
                )
    return found


def _typed_partial(row, claims, codes, shelfmark):
    """A row typed by hand as a source: no claim yet, the family, number and page its typed code and folio name.

    A code that reads as a family and a number keeps both, whatever the page:
    the merge then joins the only row having them. A typed file name is its
    stem: the row joins the file of that name.
    """
    code = next((c.value for c in claims.get("code", ()) if c.value), None)
    folio = next((c.value for c in claims.get("folio", ()) if c.value), None)
    named = next((c.value for c in claims.get("file", ()) if c.value), None)
    family = number = None
    if isinstance(code, str):
        reading = matching.read_name(code, "", shelfmark, codes)
        family, number = reading.family, reading.number
    if not (family and number):
        family = number = None
    return Partial(
        code=code if isinstance(code, str) else None,
        family=family,
        number=number,
        folio=folio_key(folio) if isinstance(folio, str) else None,
        kind=row.kind,
        stem=(stem_of(named) or None) if isinstance(named, str) else None,
        anchors=(f"{merge.TYPED_ANCHOR}{row.id}",),
    )


def _successors(rows, anchors_of_row, groups):
    """``{row id: group key}``: the group sharing most anchors with each row.

    Ties go to the group read first; a group may follow several rows.
    """
    group_of = {}
    for key, members in groups.items():
        for anchor in merge.anchors_of(members):
            group_of.setdefault(anchor, key)
    rank = {key: n for n, key in enumerate(groups)}
    found = {}
    for row in rows:
        counts = Counter(group_of[a] for a in anchors_of_row[row.id] if a in group_of)
        if counts:
            found[row.id] = min(counts, key=lambda k: (-counts[k], rank[k]))
    return found


HAND_IDENTITY_FIELDS = ("code", "folio")
"""The fields a hand group takes from its head row alone."""


def hand_part(row, skip=()):
    """The part of a hand group that *row* stands for: ``{"row", "anchors", "claims"}``, its typed claims as ``{"field", "value", "raw"}`` but those whose locator names a row in *skip*.

    A position the row holds from an annotation export is a claim of its own,
    marked ``rule: "to_check"``, so that a separation gives it back to check.
    """
    skipped = {f"{merge.TYPED_ANCHOR}{r}" for r in skip}
    claims = [
        c
        for held in _typed_claims(row).values()
        for c in held
        if c.locator not in skipped
    ]
    exported = _exported_position(row)
    if exported and not any(c.field == "position" for c in claims):
        claims.append(exported)
    return {
        "row": str(row.id),
        "anchors": list(row.anchors or ()),
        "claims": [
            {
                "field": c.field,
                "value": c.value,
                "raw": c.raw,
                **({"rule": c.rule} if c.rule == placement.CHECK_RULE else {}),
            }
            for c in claims
        ],
    }


def _part_claims(part):
    """``{field: [Claim]}``: the typed claims a hand group's *part* held, located at its row."""
    found = {}
    for held in part.get("claims", ()):
        found.setdefault(held["field"], []).append(
            Claim(
                held["field"],
                held["value"],
                held.get("raw", ""),
                TYPED,
                f"{merge.TYPED_ANCHOR}{part['row']}",
                held.get("rule") or "",
            )
        )
    return found


def _group_of(groups):
    """``{anchor: group key}`` of *groups*, the first group naming an anchor."""
    found = {}
    for key, members in groups.items():
        for anchor in merge.anchors_of(members):
            found.setdefault(anchor, key)
    return found


def _gathered(claims):
    """The typed position claim that holds the positions of *claims* (the head's first, no duplicate, at most ``MAX_FRAMES``): the first claim when it already holds them all, else one at its locator.

    The claim is to check (``placement.CHECK_RULE``) when any of *claims* is.
    """
    frames = []
    for claim in claims:
        for frame in frames_of(claim.value):
            if frame not in frames:
                frames.append(frame)
    first = claims[0]
    rule = (
        placement.CHECK_RULE
        if any(c.rule == placement.CHECK_RULE for c in claims)
        else first.rule
    )
    if not frames or frames == frames_of(first.value):
        return dataclasses.replace(first, rule=rule)
    frames = frames[:MAX_FRAMES]
    value = frames[0] if len(frames) == 1 else {placement.FRAMES_KEY: frames}
    return dataclasses.replace(first, value=value, raw=_raw(value), rule=rule)


def _exported_position(row):
    """The position claim, to check, standing for the position *row* holds from an annotation export (its cell's value), else ``None``."""
    cell = row.cells.get("position") or {}
    if cell.get("source") != "annotations" or not placement.is_position(
        cell.get("value")
    ):
        return None
    return Claim(
        "position",
        cell["value"],
        _raw(cell["value"]),
        TYPED,
        f"{merge.TYPED_ANCHOR}{row.id}",
        placement.CHECK_RULE,
    )


def _without_positions(claims, parts):
    """*claims* (typed position claims) without the positions the *parts* of an undone grouping held; a claim left with none is dropped."""
    gone = [
        frame
        for part in parts
        for held in part.get("claims", ())
        if held["field"] == "position"
        for frame in frames_of(held["value"])
    ]
    kept = []
    for claim in claims:
        frames = frames_of(claim.value)
        left = [f for f in frames if f not in gone]
        if len(left) == len(frames):
            kept.append(claim)
        elif left:
            value = left[0] if len(left) == 1 else {placement.FRAMES_KEY: left}
            kept.append(dataclasses.replace(claim, value=value, raw=_raw(value)))
    return kept


def _with_typed_rows(partials, old_rows, codes, shelfmark, options=None):
    """``(partials, successors, followers)``: the typed rows fed in, the typed claims carried, and the ids of the rows that follow the head of a hand group (never the head itself).

    A row of origin ``typed`` is a partial of its own. Every typed claim of an
    old row is added to the first partial of the group that follows it, a value
    already carried for a field once. A row holding typed claims whose sources
    are gone becomes a typed row. ``successors`` maps a row id to the key of its
    group (``merge.grouped`` keys), the rows holding a hand group's head first:
    the first row to follow a group is the one whose id the group's row keeps.
    The groups are those ``merge`` makes, the
    person's groupings in *options* included. In a group the person joined, the
    head row's values come first, a field a row typed is not typed again by
    the next, and the identity fields (``HAND_IDENTITY_FIELDS``) are the head's
    alone, but the positions of every row are gathered, those of an annotation
    export included: the head's first, then each row's in order, without
    duplicates (``_gathered``). The gathered claim is to check when an export
    position went in. It is written only when a part brought a position the
    head lacks; otherwise the head keeps its own claims, and an export position
    of its own stays an export claim, so a corrected export reaches it.

    A grouping the person has just undone (``options["unjoined"]``, entries
    with their ``head`` anchors and the ``parts`` they absorbed) gives the row
    that held it only its head's anchors and the typed claims of its own, and
    gives each part's typed claims back to the group holding the part's anchors;
    the positions a part held are taken out of the typed position of the row
    that held it. A part's position is given back as it was at the join, to
    check when it came from an export. A position is taken out when it equals
    one the part held: a frame of the part moved after the join stays on the
    head.
    """
    unjoined = targets.anchor_sets((options or {}).get("unjoined"), 2)
    typed_of = {row.id: _typed_claims(row) for row in old_rows}
    anchors = {}
    result = list(partials)
    for row in old_rows:
        if row.origin == TYPED:
            anchors[row.id] = {f"{merge.TYPED_ANCHOR}{row.id}"}
            result.append(_typed_partial(row, typed_of[row.id], codes, shelfmark))
        else:
            anchors[row.id] = set(row.anchors or ())
    sources = {a for p in result for a in p.anchors}
    for entry in unjoined:
        head = set(entry.get("head") or ())
        locators = {f"{merge.TYPED_ANCHOR}{p['row']}" for p in entry.get("parts", ())}
        for row in old_rows:
            if row.origin != TYPED and anchors[row.id] & set(entry["anchors"]):
                if head and anchors[row.id] & head:
                    anchors[row.id] &= head
                typed_of[row.id] = {
                    field: kept
                    for field, claims in typed_of[row.id].items()
                    if (kept := [c for c in claims if c.locator not in locators])
                }
                if "position" in typed_of[row.id]:
                    typed_of[row.id]["position"] = _without_positions(
                        typed_of[row.id]["position"], entry.get("parts", ())
                    )
                    if not typed_of[row.id]["position"]:
                        del typed_of[row.id]["position"]
        for part in entry.get("parts", ()):
            if part["claims"] and not sources & set(part["anchors"]):
                partial = _typed_partial(
                    SimpleNamespace(id=part["row"], kind="point"),
                    _part_claims(part),
                    codes,
                    shelfmark,
                )
                result.append(partial)
                sources.update(partial.anchors)
    for row in old_rows:
        if row.origin != TYPED and typed_of[row.id] and not anchors[row.id] & sources:
            anchors[row.id] = {f"{merge.TYPED_ANCHOR}{row.id}"}
            result.append(_typed_partial(row, typed_of[row.id], codes, shelfmark))
    groups, by_hand = merge.grouped(result, options)
    successors = _successors(old_rows, anchors, groups)

    def is_head(row):
        return bool(anchors[row.id] & by_hand.get(successors.get(row.id), set()))

    by_id = {row.id: row for row in old_rows}
    successors = {
        rid: successors[rid]
        for rid in sorted(successors, key=lambda rid: not is_head(by_id[rid]))
    }
    followers = {
        rid
        for rid, key in successors.items()
        if key in by_hand and not is_head(by_id[rid])
    }

    added = {}
    gathered = {}
    for row in sorted(old_rows, key=lambda r: not is_head(r)):
        key = successors.get(row.id)
        if key is None:
            continue
        slot = added.setdefault(key, {})
        if key in by_hand and (exported := _exported_position(row)):
            gathered.setdefault(key, []).append((is_head(row), exported, False))
        for field, claims in typed_of[row.id].items():
            if key in by_hand and field == "position":
                gathered.setdefault(key, []).extend(
                    (is_head(row), c, True) for c in claims
                )
                continue
            if key in by_hand and (
                field in slot or (field in HAND_IDENTITY_FIELDS and not is_head(row))
            ):
                continue
            by_value = slot.setdefault(field, {})
            for claim in claims:
                by_value.setdefault(merge.normal(claim.value), claim)
    for key, entries in gathered.items():
        head_frames = [
            f for head, c, _typed_claim in entries if head for f in frames_of(c.value)
        ]
        brought = any(
            f not in head_frames
            for head, c, _typed_claim in entries
            if not head
            for f in frames_of(c.value)
        )
        if brought:
            claim = _gathered([c for _, c, _typed_claim in entries])
            added[key].setdefault("position", {})[merge.normal(claim.value)] = claim
            continue
        for head, claim, typed_claim in entries:
            if head and typed_claim:
                added[key].setdefault("position", {}).setdefault(
                    merge.normal(claim.value), claim
                )
    where = _group_of(groups)
    for entry in unjoined:
        for part in entry.get("parts", ()):
            locator = f"{merge.TYPED_ANCHOR}{part['row']}"
            key = next(
                (where[a] for a in (*part["anchors"], locator) if a in where), None
            )
            if key is None:
                continue
            slot = added.setdefault(key, {})
            for claims in _part_claims(part).values():
                for claim in claims:
                    slot.setdefault(claim.field, {}).setdefault(
                        merge.normal(claim.value), claim
                    )
    at = {id(p): i for i, p in enumerate(result)}
    for key, fields in added.items():
        head = groups[key][0]
        carried = tuple(c for by_value in fields.values() for c in by_value.values())
        result[at[id(head)]] = dataclasses.replace(head, claims=head.claims + carried)
    return result, successors, followers


def _unplace_moved(drafts, old_rows, successors, followers, options, priority):
    """*drafts* with the position a person typed or placed dropped from a row whose page changed: it was of the other page.

    A row that follows the head of a hand group (*followers*) never moves: it
    joined the head's page by the person's choice and keeps its positions.
    """
    by_key = {d.key: d for d in drafts}
    moved = set()
    for row in old_rows:
        key = successors.get(row.id)
        draft = by_key.get(merge.stored_key(key)) if key is not None else None
        before = _value_of(row, "folio")
        if (
            draft is not None
            and row.id not in followers
            and row.state not in FIXED_STATES
            and before is not None
            and before != _value_of(draft, "folio")
        ):
            moved.add(draft.key)
    result = []
    for draft in drafts:
        if draft.key in moved:
            cells, _state = _unplaced(
                SimpleNamespace(cells=draft.cells, state="draft", analysis_id=None),
                options,
                priority,
            )
            draft = dataclasses.replace(draft, cells=cells)
        result.append(draft)
    return result


def _naming_rule(items, shelfmark, codes):
    """The naming-rule question, with up to three files read as measurements as examples.

    Files that gave no reading (a note, a log) are never an example. In name
    order, the first file of each distinct name shape (the sequence of token
    meanings) is taken; the places left go to the first other files. At most
    ``NAMING_SCAN`` files are read. The tokens are those of the file name: a
    folder word is never one.
    """
    read = sorted(
        (
            i
            for i in items
            if i.nature == "measure" and i.outcome in files.READABLE_OUTCOMES
        ),
        key=lambda i: (i.source_name, i.relative_dir, str(i.id)),
    )[:NAMING_SCAN]
    chosen, spare, shapes = [], [], set()
    for item in read:
        reading = matching.read_name(
            item.source_name, item.relative_dir, shelfmark, codes
        )
        tokens = [t for t in reading.tokens if t.source != "folder"]
        shape = tuple(t.meaning for t in tokens)
        if shape in shapes:
            spare.append((item, tokens))
            continue
        shapes.add(shape)
        chosen.append((item, tokens))
        if len(chosen) == NAMING_EXAMPLES:
            break
    order = {id(item): n for n, item in enumerate(read)}
    chosen = chosen + spare[: NAMING_EXAMPLES - len(chosen)]
    chosen.sort(key=lambda pair: order[id(pair[0])])
    examples = [
        {
            "name": item.source_name,
            "tokens": [{"piece": t.piece, "meaning": t.meaning} for t in tokens],
        }
        for item, tokens in chosen
    ]
    return ToDecide("naming_rule", "files", (), {"examples": examples})


def other_object_choice(options):
    """``(kept ids, set-aside ids)``: the files naming another object, as decided."""
    choice = options.get("other_object")
    choice = choice if isinstance(choice, dict) else {}
    return (
        frozenset(str(i) for i in choice.get("keep", ())),
        frozenset(str(i) for i in choice.get("set_aside", ())),
    )


def failure_of(error):
    """The ``TABLE_REASONS`` code of a table that could not be read, else ``UNREADABLE``."""
    text = str(error) if isinstance(error, ValueError) else ""
    return text if text in TABLE_REASONS else UNREADABLE


def _anchored(item, partials):
    """*partials* with each ``line:<n>`` anchor prefixed by its item: ``item:<id>#line:<n>``."""
    return [
        dataclasses.replace(p, anchors=tuple(f"item:{item.id}#{a}" for a in p.anchors))
        for p in partials
    ]


def _genre_settings(words):
    """``{folded genre: {"kind", "family"}}`` from the person's ``genre:<genre>`` word settings."""
    return {
        key[len(GENRE_PREFIX) :]: value
        for key, value in words.items()
        if key.startswith(GENRE_PREFIX) and isinstance(value, dict)
    }


def table_header(options, item):
    """The sheet line chosen as the header of the table *item*, or ``None``.

    ``options["table_headers"]`` is keyed by item id; an entry keyed by the
    file name (the earlier shape) is read when no entry names the id.
    """
    headers = options.get("table_headers") or {}
    return headers.get(str(item.pk), headers.get(item.source_name))


def _read_sources(run, items, shelfmark, codes, known_columns, genres, excluded):
    """``(partials, to_decide, zones, ungrouped images)`` of every source; an unreadable file fails alone.

    A staged file that is gone fails its item (``staged_missing``). A soft
    time limit and any other ``OSError`` (staging unreachable) are not the
    file's fault: they propagate and the item stays as it was.
    """
    kept, aside = other_object_choice(run.options)
    same_name = run.options.get("same_name")
    read = files.read_files(
        items,
        shelfmark,
        codes,
        kept,
        aside,
        same_name if same_name in SAME_NAME_CHOICES else None,
        frozenset(str(i) for i in run.options.get("kept_files") or ()),
    )
    found = list(read.partials)
    decide, zones = [], []
    if read.others:
        decide.append(
            ToDecide(
                "other_object",
                "files",
                (),
                {
                    "count": len(read.others),
                    "examples": [i.source_name for i in read.others][
                        :OTHER_OBJECT_EXAMPLES
                    ],
                    "items": [str(i.id) for i in read.others],
                },
            )
        )
    if read.same_name:
        decide.append(
            ToDecide(
                "same_name",
                "files",
                (),
                {
                    "count": len(read.same_name),
                    "examples": [
                        names[:SAME_NAME_FILES]
                        for names in read.same_name[:SAME_NAME_EXAMPLES]
                    ],
                },
            )
        )
    removed = {str(i) for i in run.options.get("removed_sources") or ()}
    for item in items:
        if (
            item.state != "prepared"
            or item.nature not in SOURCE_NATURES
            or str(item.id) in removed
        ):
            continue
        try:
            data = staging.read(run.id, item.staged_name)
            if item.nature == "table":
                grid, mapping = table.read(
                    data,
                    item.source_name,
                    known_columns,
                    table_header(run.options, item),
                )
                partials, unknown = table.partials(grid, mapping, shelfmark, codes)
                decide.extend(
                    ToDecide("unknown_column", h, (), {"table": item.source_name})
                    for h in unknown
                )
                if grid.rows and not partials:
                    decide.append(
                        ToDecide(
                            "table_unplaced",
                            item.source_name,
                            (),
                            {
                                "table": item.source_name,
                                "needs": list(table.IDENTIFYING),
                            },
                        )
                    )
                if grid.truncated:
                    decide.append(
                        ToDecide(
                            "table_truncated",
                            item.source_name,
                            (),
                            {"table": item.source_name, "lines": TABLE_SCAN_ROWS},
                        )
                    )
            else:
                export = annotate_on.read_export(
                    data, item.source_name, shelfmark, codes, genres
                )
                partials = list(export.partials)
                zones.extend(
                    {**z, "export": item.source_name} for z in export.component_zones
                )
                decide.extend(
                    ToDecide("unknown_word", g, (), {"field": "genre"})
                    for g in export.unknown_genres
                    if fold(g.strip()) not in excluded
                )
        except FileNotFoundError:
            logger.warning(
                "analyses batch %s: staged file of item %s is gone", run.id, item.id
            )
            _fail(item, "staged_missing")
            continue
        except (SoftTimeLimitExceeded, OSError):
            raise
        except Exception as error:
            logger.warning(
                "analyses batch %s: source item %s unreadable",
                run.id,
                item.id,
                exc_info=True,
            )
            _fail(item, failure_of(error))
            continue
        found.extend(_anchored(item, partials))
    grouped, ungrouped = images.partials(
        items, shelfmark, codes, run.options.get("splits") or ()
    )
    found.extend(grouped)
    return found, decide, zones, ungrouped


def _row_state(cells, analysis_id):
    return "ready" if merge.is_ready(cells, existing=bool(analysis_id)) else "draft"


def _unknown_words_to_decide(unknown, drafts):
    result = []
    for key, word in unknown.items():
        carrying = tuple(
            d.key
            for d in drafts
            if any(
                c["source"] in FREE_TEXT_SOURCES
                and c["value"] is None
                and fold(str(c["raw"]).strip()) == key
                for c in (d.cells.get("technique") or {}).get("claims", ())
            )
        )
        result.append(ToDecide("unknown_word", word, carrying, {"field": "technique"}))
    return result


def _distinct(decide):
    result = []
    for d in decide:
        if d not in result:
            result.append(d)
    return result


def _write_rows(run, drafts, old_rows, successors):
    """Save *drafts*: each into the first row that followed it (in the order of *successors*), else as a new row.

    A row in ``FIXED_STATES`` is the only record of what the writer did: it is
    never deleted, re-keyed or edited, whatever the rebuild reads. A draft
    that would take its key or its ``analysis_id``, or that it followed, is
    that row (nothing is created beside it) and no other row takes either.
    The other rows nothing follows, and the later rows of a merge, are
    deleted first. Rows whose key changes are first moved to ``tmp:<id>`` in
    one ``UPDATE`` so the unique ``(run, key)`` constraint cannot trip while
    keys move between rows. Returns ``{draft key: row id}``.
    """
    by_key = {d.key: d for d in drafts}
    followers = {}
    by_id = {r.id: r for r in old_rows}
    for row_id, key in successors.items():
        key = merge.stored_key(key)
        if key in by_key and row_id in by_id:
            followers.setdefault(key, []).append(by_id[row_id])
    fixed = [r for r in old_rows if r.state in FIXED_STATES]
    fixed_by_key = {r.key: r for r in fixed}
    fixed_by_analysis = {str(r.analysis_id): r for r in fixed if r.analysis_id}
    kept, absorbed = {}, set()
    for draft in drafts:
        holder = (
            fixed_by_key.get(draft.key)
            or next((r for r in followers.get(draft.key, ()) if r in fixed), None)
            or fixed_by_analysis.get(str(draft.analysis_id))
        )
        if holder is not None:
            kept[draft.key] = holder
            absorbed.add(draft.key)
        elif draft.key in followers:
            kept[draft.key] = followers[draft.key][0]
    doomed = {r.id for r in old_rows if r.state not in FIXED_STATES} - {
        r.id for r in kept.values()
    }
    if doomed:
        AnalysisRow.objects.filter(pk__in=doomed).delete()
    now = timezone.now()
    updated, created, moving, ids = [], [], [], {}
    for position, draft in enumerate(drafts):
        old = kept.get(draft.key)
        if draft.key in absorbed:
            ids[draft.key] = old.id
            continue
        state = _row_state(draft.cells, draft.analysis_id)
        if old is None:
            row = AnalysisRow(
                run=run,
                position=position,
                kind=draft.kind,
                key=draft.key,
                origin=draft.origin,
                analysis_id=draft.analysis_id,
                anchors=list(draft.anchors),
                cells=draft.cells,
                state=state,
            )
            created.append(row)
            ids[draft.key] = row.id
            continue
        ids[draft.key] = old.id
        if old.state not in ("draft", "ready"):
            state = old.state
        before = (
            old.position,
            old.kind,
            old.key,
            old.origin,
            str(old.analysis_id) if old.analysis_id else None,
            old.anchors,
            old.cells,
            old.state,
        )
        after = (
            position,
            draft.kind,
            draft.key,
            draft.origin,
            str(draft.analysis_id) if draft.analysis_id else None,
            list(draft.anchors),
            draft.cells,
            state,
        )
        if before == after:
            continue
        if old.key != draft.key:
            moving.append(old.id)
        old.position, old.kind, old.key, old.origin = (
            position,
            draft.kind,
            draft.key,
            draft.origin,
        )
        old.analysis_id = as_uuid(draft.analysis_id)
        old.anchors, old.cells, old.state = list(draft.anchors), draft.cells, state
        old.updated_at = now
        updated.append(old)
    if moving:
        AnalysisRow.objects.filter(pk__in=moving).update(
            key=Concat(Value("tmp:"), Cast("id", CharField()))
        )
    if updated:
        AnalysisRow.objects.bulk_update(
            updated,
            [
                "position",
                "kind",
                "key",
                "origin",
                "analysis_id",
                "anchors",
                "cells",
                "state",
                "updated_at",
            ],
        )
    AnalysisRow.objects.bulk_create(created)
    return ids


def _link_items(items, drafts, row_ids):
    """Point every item at its row (or none) with one ``UPDATE``."""
    row_of = {}
    for draft in drafts:
        for item_id in draft.item_ids:
            row_of[item_id] = row_ids[draft.key]
    changed = []
    for item in items:
        wanted = row_of.get(str(item.id))
        if item.row_id != wanted:
            item.row_id = wanted
            changed.append(item)
    if changed:
        MeasurementItem.objects.bulk_update(changed, ["row"])


def _set_aside_refused(items, refused):
    """Set aside, with their reason as the cause, the isolated photos the micro-imaging card refuses (*refused*, ``{item id: reason}``); drop that cause from a photo the card takes now. Another cause stays."""
    reasons = {closeups.REASON_FORMAT, closeups.REASON_SIZE}
    changed = []
    for item in items:
        reason = refused.get(str(item.id), "")
        if item.cause not in ("", *reasons) or (
            item.cause == reason and (item.decision == "aside" or not reason)
        ):
            continue
        item.cause = reason
        if reason:
            item.decision = "aside"
        changed.append(item)
    if changed:
        MeasurementItem.objects.bulk_update(changed, ["decision", "cause"])


def build_rows(run, cards=None):
    """Read the run's sources, merge them and write the run's rows.

    May run several times on one run (also after the person added files or
    typed in the table). Runs in the caller's transaction when there is one.
    The run's options keep every key this function does not own. A stored
    analysis becomes a row only when a deposit or a typed claim refers to it,
    or when ``options["include_existing"]`` is true. *cards* are the stored
    analyses the caller already holds (else read from the run's snapshot).
    Rows are matched to the earlier ones by anchor: a row keeps its id and its
    typed claims whatever its key becomes; a row with typed claims whose
    sources are gone stays as a typed row; the others go. Sets
    ``options["build_failed"]`` to ``""``.
    """
    with transaction.atomic(), matching.one_version():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        run.options = locked.options
        snapshot, shelfmark = prepare.load_snapshot(run)
        cards = snapshot if cards is None else cards
        codes = matching.user_codes(run.user)
        known_columns = settings_store.for_run(run, "column")
        words = settings_store.for_run(run, "word")
        priority = settings_store.for_run(run, "priority")
        excluded = {fold(w.strip()) for w in run.options.get("excluded_words", ())}
        items = list(run.items.order_by("relative_dir", "source_name", "id"))

        partials, decide, zones, ungrouped = _read_sources(
            run,
            items,
            shelfmark,
            codes,
            known_columns,
            _genre_settings(words),
            excluded,
        )
        partials.extend(existing.partials(cards, shelfmark, codes))
        isolated = set(ungrouped)
        partials, image_targets, refused = images.place_isolated(
            partials,
            [i for i in items if str(i.id) in isolated],
            run.options.get("image_choices") or {},
            closeups.limits(),
            shelfmark,
            codes,
        )
        unknown = {}
        partials = _translate_techniques(
            partials, words, excluded, unknown, targets.technique_labels()
        )

        old_rows = list(AnalysisRow.objects.filter(run=run).order_by("position"))
        partials, successors, followers = _with_typed_rows(
            partials, old_rows, codes, shelfmark, run.options
        )
        drafts, merged = merge.merge(
            partials,
            run.options,
            priority,
            keep_unreferenced=bool(run.options.get("include_existing")),
        )
        drafts = _unplace_moved(
            drafts, old_rows, successors, followers, run.options, priority
        )

        cleaned = targets.validate(
            run, pending_pairs=[d.key for d in merged if d.kind == "ambiguous_pair"]
        )
        held = {a for p in partials for a in p.anchors}
        for field, least in (("groups", 2), ("splits", 1)):
            if field in cleaned:
                cleaned[field] = targets.held_anchor_sets(cleaned[field], least, held)
        pending = []
        if not run.options.get("naming_rule_confirmed") and any(
            i.nature == "measure" for i in items
        ):
            pending.append(_naming_rule(items, shelfmark, codes))
        pending.extend(_distinct(decide))
        pending.extend(_unknown_words_to_decide(unknown, drafts))
        answered = set(cleaned.get("pairs") or {})
        pending.extend(
            d for d in merged if not (d.kind == "ambiguous_pair" and d.key in answered)
        )
        created = [d for d in drafts if not d.analysis_id]
        pending.extend(
            targets.to_decide(
                [d.cells for d in created],
                {**cleaned, "component_zones": zones},
                run.user,
                keys=[d.key for d in created],
                document_id=run.document_id,
                language=run.language,
            )
        )

        ids = _write_rows(run, drafts, old_rows, successors)
        _link_items(items, drafts, ids)
        grouped = {str(ids[d.key]): d.grouped for d in drafts if d.grouped}
        _set_aside_refused(items, refused)

        set_options(
            run,
            to_decide=[
                {"kind": d.kind, "key": d.key, "rows": list(d.rows), "detail": d.detail}
                for d in pending
            ],
            component_zones=zones,
            ungrouped_images=ungrouped,
            image_targets=image_targets,
            grouped=grouped,
            **({"unjoined": []} if run.options.get("unjoined") else {}),
            build_failed="",
            **{
                k: cleaned[k]
                for k in targets.VALIDATED
                if k in cleaned and cleaned[k] != run.options.get(k)
            },
        )


NOTICE_FIELDS = ("technique", "folio", "word", "position")
"""The fields a typed edit may change the ``technique`` and ``component`` notices through: the family, the group key and the position a Component zone may hold."""


def refresh_notices(run):
    """Rebuild the ``technique`` and ``component`` notices of *run* from its rows as they stand, the other notices untouched.

    Reads the rows to create (no stored Analysis, none written, undone or
    kept) and applies the rule ``build_rows`` applies to them, to the options
    ``targets.validate`` leaves usable; reads no source.
    """
    found = list(
        AnalysisRow.objects.filter(run=run, analysis_id__isnull=True)
        .exclude(state__in=FIXED_STATES)
        .order_by("position", "id")
    )
    fresh = targets.to_decide(
        [r.cells for r in found],
        targets.validate(run),
        run.user,
        keys=[r.key for r in found],
        document_id=run.document_id,
        language=run.language,
    )
    kept = [
        d
        for d in run.options.get("to_decide", ())
        if d["kind"] not in ("technique", "component")
    ]
    set_options(
        run,
        to_decide=[
            *kept,
            *(
                {"kind": d.kind, "key": d.key, "rows": list(d.rows), "detail": d.detail}
                for d in fresh
            ),
        ],
    )


def component_groups(run):
    """``{group key: {"rows": [row keys], "fixed": bool}}`` of the rows to create that name a Component; *fixed* when a row of the group is written, undone or kept."""
    groups = {}
    query = AnalysisRow.objects.filter(run=run, analysis_id__isnull=True)
    for row in query.order_by("position", "id"):
        key = targets.group_of(row.cells)
        if key is None:
            continue
        group = groups.setdefault(key, {"rows": [], "fixed": False})
        group["rows"].append(row.key)
        group["fixed"] = group["fixed"] or row.state in FIXED_STATES
    return groups


def to_decide(run):
    """What ``build_rows`` left to decide, as ``ToDecide`` objects."""
    run.refresh_from_db(fields=["options"])
    return [
        ToDecide(d["kind"], d["key"], tuple(d["rows"]), d["detail"])
        for d in run.options.get("to_decide", ())
    ]


def _raw(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _text(value, limit=TEXT_MAX):
    return isinstance(value, str) and len(value) <= limit


def _number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _clean_date(value):
    if valid_day(value):
        return value
    if isinstance(value, dict) and set(value) == {"start", "end"}:
        if (
            valid_day(value["start"])
            and valid_day(value["end"])
            and value["start"] <= value["end"]
        ):
            return value
    raise ValueError("bad_value")


MAX_FRAMES = 500
frames_of = placement.frames_of


def _clean_shape(value, shapes):
    if not isinstance(value, dict):
        raise ValueError("bad_value")
    shape = value.get("shape")
    keys = {"image", "width", "height", "shape", "x", "y"}
    if shape == "rect":
        keys |= {"w", "h"}
    if (
        shape not in shapes
        or set(value) != keys
        or not _text(value["image"], 2000)
        or not all(_number(value[k]) for k in keys - {"image", "shape"})
    ):
        raise ValueError("bad_value")
    return value


def _clean_position(value):
    """A point, a rectangle, ``{"shape": "none"}`` or ``{"frames": [point | rect, ...]}``, whatever the row's kind.

    A list holds 1 to ``MAX_FRAMES`` items, kept in order, several per canvas
    and any mix of points and rectangles; an exact duplicate is dropped, and
    a list left with one item is that item, plain.
    """
    if not isinstance(value, dict):
        raise ValueError("bad_value")
    if value.get("shape") == placement.NONE_SHAPE:
        if set(value) != {"shape"}:
            raise ValueError("bad_value")
        return value
    if placement.FRAMES_KEY in value:
        held = value[placement.FRAMES_KEY]
        if (
            set(value) != {placement.FRAMES_KEY}
            or not isinstance(held, list)
            or not 0 < len(held) <= MAX_FRAMES
        ):
            raise ValueError("bad_value")
        kept = []
        for frame in held:
            if _clean_shape(frame, ("point", "rect")) not in kept:
                kept.append(frame)
        return kept[0] if len(kept) == 1 else {placement.FRAMES_KEY: kept}
    return _clean_shape(value, ("point", "rect"))


def _clean_instrument(value):
    if (
        isinstance(value, dict)
        and set(value) == {"name", "serial"}
        and all(v is None or _text(v) for v in value.values())
    ):
        return value
    raise ValueError("bad_value")


def _clean_word(value):
    if _text(value, WORD_MAX):
        return value
    if (
        isinstance(value, list)
        and len(value) <= WORDS_MAX
        and all(_text(v, WORD_MAX) for v in value)
    ):
        return value
    raise ValueError("bad_value")


def _page_labels(run_id):
    """The labels of the pages of the run's Document manifest (read only when asked)."""
    document_id = (
        MeasurementRun.objects.filter(pk=run_id).values_list("document_id", flat=True)
    ).first()
    _url, canvases = geometry.document_canvases(document_id)
    return [canvas["label"] for canvas in canvases]


def _page_label(value, labels):
    """The label of the manifest page *value* names (same folded words), else ``ValueError("bad_value")``."""

    def words(text):
        return " ".join(fold(text).split())

    wanted = words(value) if _text(value) else ""
    for label in labels() if wanted and labels else ():
        if words(label) == wanted:
            return label
    raise ValueError("bad_value")


def clean_value(field, value, labels=None):
    """*value* as the cell *field* stores it, or ``ValueError("bad_value")``.

    ``folio`` is stored as the page key ``folio_key`` reads; a text without a
    digit is stored as the label of the Document's manifest page it names
    (*labels* gives the page labels); ``date`` is an ISO
    day or ``{"start", "end"}`` of ISO days in order; ``sample`` a bool or ``{"resource": id}`` (a stored Sample);
    ``technique`` a family or an item of the technique list; ``code``, ``file``, ``note`` and ``point`` short texts;
    ``word`` a short text or a short list of them; ``instrument`` and
    ``position`` the shapes the sources write; ``type`` one of ``ROW_TYPES``.
    """
    if field == "folio":
        key = folio_key(value) if _text(value) else None
        return key if key is not None else _page_label(value, labels)
    if field == "date":
        return _clean_date(value)
    if field == "sample":
        if isinstance(value, bool):
            return value
        if (
            isinstance(value, dict)
            and set(value) == {"resource"}
            and isinstance(value["resource"], str)
            and as_uuid(value["resource"]) is not None
        ):
            return {"resource": str(as_uuid(value["resource"]))}
    elif field == "technique":
        if isinstance(value, str) and (
            value in FAMILIES or value in targets.items_of("technique")
        ):
            return value
    elif field in ("code", "note", "point", "file"):
        if _text(value):
            return value
    elif field == "type":
        if value in ROW_TYPES:
            return value
    elif field == "word":
        return _clean_word(value)
    elif field == "instrument":
        return _clean_instrument(value)
    elif field == "position":
        return _clean_position(value)
    raise ValueError("bad_value")


def editable_run(run_id):
    """The run, locked; ``ValueError("busy")`` unless a person may edit it now."""
    run = (
        MeasurementRun.objects.select_for_update().select_related("user").get(pk=run_id)
    )
    if run.state not in EDITABLE_STATES:
        raise ValueError("busy")
    return run


def _typed(current, field, value, options, priority, rule=""):
    """The cells of *current* with *value* typed into *field* (``None`` removes the typed claim), and the row state that follows.

    *rule* marks the typed claim (``placement.CHECK_RULE``: still to check).
    """
    kept = [
        Claim(field, c["value"], c["raw"], c["source"], c["locator"], c["rule"])
        for c in (current.cells.get(field) or {}).get("claims", ())
        if c["source"] not in (TYPED, merge.CAMPAIGN_SOURCE)
    ]
    if value is not None:
        kept.append(Claim(field, value, _raw(value), TYPED, TYPED, rule))
    cells = dict(current.cells)
    cell = merge.cell_of(field, kept, options, priority)
    if cell["claims"]:
        cells[field] = cell
    else:
        cells.pop(field, None)
    state = current.state
    if state in ("draft", "ready"):
        state = _row_state(cells, current.analysis_id)
    return cells, state


def _checked(field, value, run_id):
    if field not in (*FIELDS, *TYPED_ONLY_FIELDS):
        raise ValueError("unknown_field")
    if value is None:
        return value
    return clean_value(field, value, partial(_page_labels, run_id))


def set_cell(row, field, value):
    """Type *value* into one cell: a ``typed`` claim.

    The one-row case of ``set_cells``: same checks, same errors. A typed value
    wins over every source except a value already stored for a recognised
    analysis (``existing`` ranks first). ``AnalysisRow.DoesNotExist`` when the
    row is gone.
    """
    (done,) = _set_cells(row.run_id, [row.pk], field, value)
    row.cells, row.state = done.cells, done.state


def set_cells(run, row_ids, field, value):
    """Type *value* into the *field* cell of every row of *row_ids* (at most ``MAX_BULK_ROWS``): a ``typed`` claim each.

    Each cell is computed as ``merge`` computes it, and ``row.state`` follows (a
    ``draft`` or ``ready`` row only). ``None`` removes the typed claim. All or
    nothing, in one transaction under the run's lock: one read, one
    ``bulk_update``. Returns the rows, by position. A row whose folio changes
    loses the position a person typed or placed (it is « to place » again).
    ``ValueError("unknown_field")`` for a field outside ``FIELDS`` and ``TYPED_ONLY_FIELDS``,
    ``ValueError("bad_value")`` for a value the field does not take,
    ``ValueError("bad_request")`` for no id, too many, or an id that is not a
    UUID, ``ValueError("busy")`` while the run is not ``collecting`` or
    ``review`` or a row holds a journal (``FIXED_STATES``),
    ``ValueError("type_stored")`` for a ``type`` on a row of a stored analysis;
    ``AnalysisRow.DoesNotExist`` when a row is gone or belongs to another run.
    """
    return _set_cells(run.pk, row_ids, field, value)


def _set_cells(run_id, row_ids, field, value):
    if (
        not isinstance(row_ids, (list, tuple))
        or not 0 < len(row_ids) <= MAX_BULK_ROWS
        or None in (ids := [as_uuid(i) for i in row_ids])
    ):
        raise ValueError("bad_request")
    ids = list(dict.fromkeys(ids))
    value = _checked(field, value, run_id)
    with transaction.atomic():
        locked = editable_run(run_id)
        found = list(
            AnalysisRow.objects.select_for_update()
            .filter(run_id=locked.pk, pk__in=ids)
            .order_by("position", "id")
        )
        if len(found) != len(ids):
            raise AnalysisRow.DoesNotExist
        if any(r.state in FIXED_STATES for r in found):
            raise ValueError("busy")
        if field == "type" and any(r.analysis_id for r in found):
            raise ValueError("type_stored")
        priority = settings_store.for_run(locked, "priority")
        now = timezone.now()
        for row in found:
            before = _value_of(row, "folio")
            row.cells, row.state = _typed(row, field, value, locked.options, priority)
            if field == "type" and value is not None:
                row.kind = "point" if value == "point" else "imaging"
            if field == "folio" and before != _value_of(row, "folio"):
                row.cells, row.state = _unplaced(row, locked.options, priority)
            row.updated_at = now
        AnalysisRow.objects.bulk_update(found, ["kind", "cells", "state", "updated_at"])
        touch(locked)
    return found


def _value_of(row, field):
    return (row.cells.get(field) or {}).get("value")


def _unplaced(row, options, priority):
    """The cells and state of *row* without the position a person typed or placed.

    A position of an export or a stored Analysis, and the decision « no
    position », stay.
    """
    cell = row.cells.get("position") or {}
    if cell.get("source") == TYPED and placement.is_position(cell.get("value")):
        return _typed(row, "position", None, options, priority)
    return row.cells, row.state


PLACE_KEYS = {"row", "position", "point", "folio", "confirm"}


def _place_entries(items, run_id, floor=1):
    """``[(row id, {field: value or None}, confirm)]`` of the *items* of ``place`` (at least *floor*), each value checked; ``ValueError("bad_request")`` for a malformed call, ``ValueError("bad_value")`` for a value a field does not take."""
    if (
        not isinstance(items, (list, tuple))
        or not floor <= len(items) <= MAX_BULK_ROWS
        or not all(isinstance(i, dict) and set(i) <= PLACE_KEYS for i in items)
    ):
        raise ValueError("bad_request")
    entries = []
    for item in items:
        row_id = as_uuid(item.get("row"))
        confirm = item.get("confirm", False)
        fields = {f: item[f] for f in ("position", "point", "folio") if f in item}
        if (
            row_id is None
            or not isinstance(confirm, bool)
            or (confirm and "position" in fields)
            or not (fields or confirm)
        ):
            raise ValueError("bad_request")
        entries.append(
            (row_id, {f: _checked(f, v, run_id) for f, v in fields.items()}, confirm)
        )
    if len({e[0] for e in entries}) != len(entries):
        raise ValueError("bad_request")
    return entries


def _zone_choices(run, zones):
    """``{key: bool}`` of *zones* (``None`` for none), each key one of the Component zones of the run's export; ``ValueError("bad_request")`` otherwise."""
    if zones is None:
        return {}
    known = {
        targets.zone_key(z)
        for z in run.options.get("component_zones") or ()
        if isinstance(z.get("position"), Mapping)
    }
    if (
        not isinstance(zones, dict)
        or len(zones) > MAX_BULK_ROWS
        or not all(
            isinstance(k, str) and k in known and isinstance(v, bool)
            for k, v in zones.items()
        )
    ):
        raise ValueError("bad_request")
    return zones


def _zone_positions(run):
    """``{key: position}`` of the Component zones of the run's export that have a position, the first zone of a key winning (the one ``targets.named_zone`` picks)."""
    positions = {}
    for zone in run.options.get("component_zones") or ():
        if isinstance(zone.get("position"), Mapping):
            positions.setdefault(targets.zone_key(zone), zone["position"])
    return positions


def _confirm_zones(run, choices):
    """Record that the Component zones of *choices* (``{key: bool}``) were checked on the image (``True``) or not (``False``): ``options["confirmed_zones"]``, ``{key: position}``, the position the export holds for the key."""
    if not choices:
        return
    positions = _zone_positions(run)

    def update(options):
        held = {
            k: v
            for k, v in (options.get("confirmed_zones") or {}).items()
            if choices.get(k) is not False
        }
        held.update({k: positions[k] for k, on in choices.items() if on})
        return {"confirmed_zones": held}

    set_options(run, update)


def place(run, items, zones=None):
    """Write the position, point and folio of several rows, one value per row: a ``typed`` claim each.

    *items* (at most ``MAX_BULK_ROWS``) are ``{"row", "position"?, "point"?,
    "folio"?, "confirm"?}``. A ``position`` is a position or a list of
    positions (``{"frames": [...]}``, the row's whole new value), ``{"shape":
    "none"}`` (decided: no position) or ``None`` (the typed value is taken
    away: an export position comes back to be checked; the value a row
    holds to check, sent back, stays to check). ``confirm: true``
    copies the row's own position (an export one) into a typed claim and
    takes no ``position``. A position's ``image`` must be an image service or
    a canvas of the Document's manifest, a confirmed one included, and so
    must the image of a Component zone checked. *zones*
    (``{key: bool}``, the ``key`` of ``component_zones``) records that
    Component zones of the export were checked on the image (``True``) or not
    any more (``False``); *items* may then be empty. All or nothing, in one
    transaction under the run's lock: one read, one ``bulk_update``. Returns
    the rows, by position.
    ``ValueError("bad_request")`` for a malformed call, ``ValueError("bad_value")``
    for a value a field does not take or a ``confirm`` on a row without
    position, ``ValueError("zone_not_in_document")`` or
    ``ValueError("zone_without_service")`` for a position off the manifest,
    ``ValueError("busy")`` while the run is not ``collecting`` or ``review``
    or a row holds a journal (``FIXED_STATES``);
    ``AnalysisRow.DoesNotExist`` when a row is gone or of another run.
    """
    entries = _place_entries(items, run.pk, floor=0 if zones else 1)
    ids = [e[0] for e in entries]
    with transaction.atomic():
        locked = editable_run(run.pk)
        choices = _zone_choices(locked, zones)
        found = list(
            AnalysisRow.objects.select_for_update()
            .filter(run_id=locked.pk, pk__in=ids)
            .order_by("position", "id")
        )
        if len(found) != len(ids):
            raise AnalysisRow.DoesNotExist
        if any(r.state in FIXED_STATES for r in found):
            raise ValueError("busy")
        by_id = {r.pk: r for r in found}
        resolved = []
        for row_id, fields, confirm in entries:
            if confirm:
                held = (by_id[row_id].cells.get("position") or {}).get("value")
                if not placement.is_position(held):
                    raise ValueError("bad_value")
                fields = {**fields, "position": held}
            resolved.append((row_id, fields))
        positions = _zone_positions(locked)
        _on_document(
            locked,
            [f["position"] for _, f in resolved if "position" in f]
            + [positions[key] for key, on in choices.items() if on],
        )
        priority = settings_store.for_run(locked, "priority")
        now = timezone.now()
        confirmed = {e[0] for e in entries if e[2]}
        for row_id, fields in resolved:
            row = by_id[row_id]
            for field, value in fields.items():
                row.cells, row.state = _typed(
                    row,
                    field,
                    value,
                    locked.options,
                    priority,
                    (
                        _position_rule(row, value, row_id in confirmed)
                        if field == "position"
                        else ""
                    ),
                )
            row.updated_at = now
        AnalysisRow.objects.bulk_update(found, ["cells", "state", "updated_at"])
        _confirm_zones(locked, choices)
        _positions_checked(
            locked,
            [by_id[row_id] for row_id, fields in resolved if "position" in fields],
        )
        touch(locked)
    return found


def _positions_checked(run, placed):
    """Clear ``positions_gathered`` on the group entries of the *placed* rows: the person changed the positions a join gathered."""
    anchors = {a for r in placed for a in r.anchors or ()}
    if not anchors:
        return

    def cleared(options):
        entries = targets.anchor_sets(options.get("groups"), 2)
        if not any(
            e.get("positions_gathered") and anchors & set(e["anchors"]) for e in entries
        ):
            return {}
        return {
            "groups": [
                (
                    {k: v for k, v in e.items() if k != "positions_gathered"}
                    if anchors & set(e["anchors"])
                    else e
                )
                for e in entries
            ]
        }

    set_options(run, cleared)


def _position_rule(row, value, confirming):
    """The rule of the typed position claim *value* of *row*: ``placement.CONFIRMED_RULE`` when a typed position still to check is confirmed, ``placement.CHECK_RULE`` when *value* is the one the row holds to check, or the one a confirmation of it just took, sent back (an undo), else none."""
    cell = row.cells.get("position") or {}
    typed = [
        c
        for c in cell.get("claims") or ()
        if c["source"] == TYPED and c["value"] == cell.get("value")
    ]
    to_check = placement.state_of(row.cells, None, frozenset()) == "to_check"
    if confirming:
        held = to_check and any(c["rule"] == placement.CHECK_RULE for c in typed)
        return placement.CONFIRMED_RULE if held else ""
    if cell.get("value") != value:
        return ""
    if to_check or any(c["rule"] == placement.CONFIRMED_RULE for c in typed):
        return placement.CHECK_RULE
    return ""


def _on_document(run, positions):
    """``ValueError`` with the code of ``geometry.Unplaced`` unless every real position of *positions* names an image of the Document's manifest."""
    real = [frame for p in positions for frame in frames_of(p)]
    if not real:
        return
    _, canvases = geometry.document_canvases(run.document_id)
    for position in real:
        try:
            geometry.canvas_for(position, canvases)
        except geometry.Unplaced as refused:
            raise ValueError(refused.code) from None


def add_row(run, kind="point"):
    """A new row typed by the person, after the last one.

    Empty but for the campaign dates, which every row takes while no date is
    stated. Runs under the run's lock (``ValueError("busy")`` unless the run is
    ``collecting`` or ``review``, ``ValueError("too_many")`` once the run holds
    ``MAX_TYPED_ROWS`` typed rows).
    """
    if kind not in ROW_KINDS:
        raise ValueError("unknown_kind")
    with transaction.atomic():
        locked = editable_run(run.pk)
        typed = AnalysisRow.objects.filter(run=run, origin=TYPED).count()
        if typed >= MAX_TYPED_ROWS:
            raise ValueError("too_many")
        cells = {}
        date = merge.cell_of("date", [], locked.options)
        if date["claims"]:
            cells["date"] = date
        last = AnalysisRow.objects.filter(run=run).aggregate(m=Max("position"))["m"]
        row_id = uuid.uuid4()
        created = AnalysisRow.objects.create(
            id=row_id,
            run=run,
            position=0 if last is None else last + 1,
            kind=kind,
            key=f"{merge.TYPED_ANCHOR}{row_id}",
            origin=TYPED,
            anchors=[f"{merge.TYPED_ANCHOR}{row_id}"],
            cells=cells,
            state="draft",
        )
        touch(locked)
        return created


def delete_row(row):
    """Delete a row typed by hand, under the run's lock.

    ``ValueError("not_typed")`` for any other row, ``ValueError("busy")``
    while the run is not ``collecting`` or ``review`` or when the row holds a
    journal (``FIXED_STATES``);
    ``AnalysisRow.DoesNotExist`` when the row is gone.
    """
    with transaction.atomic():
        run = editable_run(row.run_id)
        current = AnalysisRow.objects.select_for_update().get(pk=row.pk, run_id=run.pk)
        if current.state in FIXED_STATES:
            raise ValueError("busy")
        if current.origin != TYPED:
            raise ValueError("not_typed")
        current.delete()
        touch(run)
