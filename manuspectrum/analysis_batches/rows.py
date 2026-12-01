"""The rows of an analyses batch: built from every source, rebuilt, typed into.

``build_rows`` reads what the batch holds (measurements prepared by the
measurement pipeline, tables, annotation exports, images, the analyses already
stored), merges the partial records and replaces the run's ``AnalysisRow``s in
one transaction. What a person typed survives a rebuild: typed claims are
carried over by row key and typed rows are kept whole. What needs a decision
goes to ``run.options["to_decide"]``.
"""

import dataclasses
import json
import logging
import uuid
from collections import defaultdict

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from manuspectrum.analysis_batches import merge, settings_store
from manuspectrum.analysis_batches.merge import ToDecide
from manuspectrum.analysis_batches.sources import (
    annotate_on,
    existing,
    files,
    images,
    table,
)
from manuspectrum.analysis_batches.sources.base import Claim
from manuspectrum.constants.analysis_batches import FIELDS, ROW_KINDS
from manuspectrum.constants.measurement_files import COMMON_CODES
from manuspectrum.measurement_files import matching, prepare, staging
from manuspectrum.measurement_files.catalogue import fold
from manuspectrum.measurement_files.decisions import FAMILIES
from manuspectrum.models import (
    AnalysisRow,
    MeasurementItem,
    MeasurementNameCode,
    MeasurementRun,
)

logger = logging.getLogger(__name__)

TYPED = "typed"
FREE_TEXT_SOURCES = ("table", "annotations")
NAMING_EXAMPLES = 3
UNREADABLE = "unreadable_table"
_COMMON = {k.replace("-", "").casefold(): v for k, v in COMMON_CODES.items()}


def _set_options(run, **values):
    """Merge *values* into ``run.options`` under the run's row lock; other keys are kept."""
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        locked.options = {**locked.options, **values}
        locked.save(update_fields=["options"])
    run.options = locked.options


def _fail(item):
    MeasurementItem.objects.filter(pk=item.pk).update(
        state="failed", error=UNREADABLE, touched_at=timezone.now()
    )
    item.state, item.error = "failed", UNREADABLE


def _family_of_word(word, words):
    """The family a free-text technique word stands for, or ``None``.

    The person's ``word`` settings first, then the common codes, then a family
    name itself.
    """
    text = str(word).strip()
    key = fold(text)
    found = words.get(key)
    if isinstance(found, str) and found:
        return found
    found = _COMMON.get(key.replace("-", ""))
    if found:
        return found
    return key if key in FAMILIES else None


def _translate_techniques(partials, words, unknown):
    """The partials with each free-text technique claim turned into a family.

    A word nobody recognises keeps its raw text, loses its value and is added
    to *unknown* (``{folded word: word as written}``).
    """
    result = []
    for partial in partials:
        claims = []
        for claim in partial.claims:
            if claim.field == "technique" and claim.source in FREE_TEXT_SOURCES:
                word = claim.value if isinstance(claim.value, str) else claim.raw
                family = _family_of_word(word, words)
                if family is None:
                    unknown.setdefault(fold(str(word).strip()), str(word).strip())
                claim = dataclasses.replace(claim, value=family)
            claims.append(claim)
        result.append(dataclasses.replace(partial, claims=tuple(claims)))
    return result


def _carried_claims(old_rows):
    """``{row key: [Claim]}`` of the typed claims in the cells of rows not typed whole."""
    carried = defaultdict(list)
    for row in old_rows:
        if row.origin == TYPED:
            continue
        for field, cell in row.cells.items():
            for claim in cell.get("claims", ()):
                if claim.get("source") == TYPED:
                    carried[row.key].append(
                        Claim(field, claim["value"], claim["raw"], TYPED, TYPED)
                    )
    return carried


def _with_typed_claims(partials, carried):
    """*partials* with each carried claim added to a partial of the row it came from; a row that is gone drops them."""
    groups = merge.grouped(partials)
    result = list(partials)
    for key, claims in carried.items():
        members = groups.get(key)
        if not members:
            continue
        at = next(i for i, p in enumerate(result) if p is members[0])
        result[at] = dataclasses.replace(
            result[at], claims=result[at].claims + tuple(claims)
        )
    return result


def _without_unreferenced_existing(partials):
    """*partials* minus the groups made only of stored analyses.

    A group is dropped when every claim of every partial comes from the
    ``existing`` source and no partial holds a file.
    """
    dropped = set()
    for members in merge.grouped(partials).values():
        if all(
            not p.item_ids and all(c.source == existing.SOURCE for c in p.claims)
            for p in members
        ):
            dropped.update(id(p) for p in members)
    return [p for p in partials if id(p) not in dropped]


def _naming_rule(items, shelfmark, codes):
    measures = [i for i in items if i.nature == "measure"]
    examples = []
    for item in measures[:NAMING_EXAMPLES]:
        reading = matching.read_name(
            item.source_name, item.relative_dir, shelfmark, codes
        )
        examples.append(
            {
                "name": item.source_name,
                "tokens": [
                    {"piece": t.piece, "meaning": t.meaning} for t in reading.tokens
                ],
            }
        )
    return ToDecide("naming_rule", "files", (), {"examples": examples})


def _read_sources(run, items, shelfmark, codes, known_columns):
    """``(partials, to_decide, zones, ungrouped images)`` of every source; an unreadable file fails alone."""
    found = list(files.partials(items, shelfmark, codes))
    decide, zones = [], []
    for item in items:
        if item.state != "prepared" or item.nature not in ("table", "annotations"):
            continue
        try:
            data = staging.read(run.id, item.staged_name)
            if item.nature == "table":
                grid = table.read_table(data, item.source_name)
                mapping = table.map_columns(grid.headers, known_columns)
                partials, unknown = table.partials(grid, mapping, shelfmark, codes)
                decide.extend(
                    ToDecide("unknown_column", h, (), {"table": item.source_name})
                    for h in unknown
                )
            else:
                export = annotate_on.read_export(
                    data, item.source_name, shelfmark, codes
                )
                partials = list(export.partials)
                zones.extend(
                    {**z, "export": item.source_name} for z in export.component_zones
                )
                decide.extend(
                    ToDecide("unknown_word", g, (), {"field": "genre"})
                    for g in export.unknown_genres
                )
        except Exception:
            logger.warning(
                "analyses batch %s: source item %s unreadable",
                run.id,
                item.id,
                exc_info=True,
            )
            _fail(item)
            continue
        found.extend(partials)
    grouped, ungrouped = images.partials(items, shelfmark, codes)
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


def build_rows(run):
    """Read the run's sources, merge them and replace the run's rows.

    May run several times on one run (also after the person added files or
    typed in the table). Runs in the caller's transaction when there is one.
    The run's options keep every key this function does not own. A stored
    analysis becomes a row only when a deposit or a typed claim refers to it,
    or when ``options["include_existing"]`` is true.
    """
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        run.options = locked.options
        cards, shelfmark = prepare.load_snapshot(run)
        codes = {
            c.code: c.family for c in MeasurementNameCode.objects.filter(user=run.user)
        }
        known_columns = settings_store.load(run.user, "column")
        words = settings_store.load(run.user, "word")
        priority = settings_store.load(run.user, "priority")
        items = list(run.items.order_by("relative_dir", "source_name", "id"))

        partials, decide, zones, ungrouped = _read_sources(
            run, items, shelfmark, codes, known_columns
        )
        partials.extend(existing.partials(cards, shelfmark, codes))
        unknown = {}
        partials = _translate_techniques(partials, words, unknown)

        old_rows = list(AnalysisRow.objects.filter(run=run).order_by("position"))
        partials = _with_typed_claims(partials, _carried_claims(old_rows))
        if not run.options.get("include_existing"):
            partials = _without_unreferenced_existing(partials)
        drafts, merged = merge.merge(partials, run.options, priority)

        pending = []
        if not run.options.get("naming_rule_confirmed") and any(
            i.nature == "measure" for i in items
        ):
            pending.append(_naming_rule(items, shelfmark, codes))
        pending.extend(decide)
        pending.extend(_unknown_words_to_decide(unknown, drafts))
        pending.extend(merged)

        AnalysisRow.objects.filter(run=run).delete()
        created = [
            AnalysisRow(
                run=run,
                position=position,
                kind=draft.kind,
                key=draft.key,
                origin=draft.origin,
                analysis_id=draft.analysis_id,
                cells=draft.cells,
                state=_row_state(draft.cells, draft.analysis_id),
            )
            for position, draft in enumerate(drafts)
        ]
        created.extend(
            AnalysisRow(
                run=run,
                position=len(drafts) + n,
                kind=old.kind,
                key=old.key,
                origin=TYPED,
                analysis_id=old.analysis_id,
                cells=old.cells,
                state=_row_state(old.cells, old.analysis_id),
            )
            for n, old in enumerate(o for o in old_rows if o.origin == TYPED)
        )
        AnalysisRow.objects.bulk_create(created)

        named = set()
        for draft, row in zip(drafts, created):
            ids = [i for i in draft.item_ids if i]
            named.update(ids)
            if ids:
                MeasurementItem.objects.filter(run=run, pk__in=ids).update(row=row)
        MeasurementItem.objects.filter(run=run).exclude(pk__in=named).update(row=None)

        _set_options(
            run,
            to_decide=[
                {"kind": d.kind, "key": d.key, "rows": list(d.rows), "detail": d.detail}
                for d in pending
            ],
            component_zones=zones,
            ungrouped_images=ungrouped,
        )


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


def set_cell(row, field, value):
    """Type *value* into one cell: a ``typed`` claim, which wins over the sources.

    The cell is computed as ``merge`` computes it, and ``row.state`` follows
    (a ``draft`` or ``ready`` row only). ``None`` removes the typed claim.
    ``ValueError("unknown_field")`` for a field outside ``FIELDS``.
    """
    if field not in FIELDS:
        raise ValueError("unknown_field")
    with transaction.atomic():
        run = (
            MeasurementRun.objects.select_for_update()
            .select_related("user")
            .get(pk=row.run_id)
        )
        current = AnalysisRow.objects.select_for_update().get(pk=row.pk)
        kept = [
            Claim(field, c["value"], c["raw"], c["source"], c["locator"], c["rule"])
            for c in (current.cells.get(field) or {}).get("claims", ())
            if c["source"] not in (TYPED, merge.CAMPAIGN_SOURCE)
        ]
        if value is not None:
            kept.append(Claim(field, value, _raw(value), TYPED, TYPED))
        cells = dict(current.cells)
        cell = merge.cell_of(
            field, kept, run.options, settings_store.load(run.user, "priority")
        )
        if cell["claims"]:
            cells[field] = cell
        else:
            cells.pop(field, None)
        current.cells = cells
        if current.state in ("draft", "ready"):
            current.state = _row_state(cells, current.analysis_id)
        current.save(update_fields=["cells", "state", "updated_at"])
    row.cells, row.state = current.cells, current.state


def add_row(run, kind="point"):
    """A new row typed by the person, after the last one.

    Empty but for the campaign dates, which every row takes while no date is
    stated.
    """
    if kind not in ROW_KINDS:
        raise ValueError("unknown_kind")
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        cells = {}
        date = merge.cell_of("date", [], locked.options)
        if date["claims"]:
            cells["date"] = date
        last = AnalysisRow.objects.filter(run=run).aggregate(m=Max("position"))["m"]
        return AnalysisRow.objects.create(
            run=run,
            position=0 if last is None else last + 1,
            kind=kind,
            key=f"typed:{uuid.uuid4()}",
            origin=TYPED,
            cells=cells,
            state="draft",
        )
