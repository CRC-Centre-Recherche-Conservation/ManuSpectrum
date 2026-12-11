"""Background preparation of a measurement-files run.

``prepare_run`` takes one chunk of ``queued`` items, converts and reads each
(``prepare_item``), and returns whether items remain; the Celery task
``manuspectrum.measurement_prepare`` and the management command both call it.
The Analyses of the Document are read once, when the first chunk runs, into
``catalogue.json`` of the run's staging directory and reused by every chunk
(the writer re-checks rights later). When no item is left, ``finish_run``
pairs the CSV files the lab dropped next to the raws (decision 21), computes
the causes that need the whole run (``already_provided``, ``same_target``),
settles every decision and moves the run to ``review``. A run of kind
``analyses`` also builds its rows (``analysis_batches.rows``) before moving, and
matches its files against ``existing.candidates`` instead of the document's
Analyses.

An item is ``ready`` only with a proposed Analysis, no cause and something to
write; otherwise it is ``pending`` (a cause or a missing choice) or ``aside``
(already in the database, not a measurement, a lab CSV, a CSV that breaks the
contract). A chunk that raises releases the items it had not reached, and the
item that raised becomes ``failed`` (error ``prepare``), so a poison file is
never retried.
"""

import dataclasses
import json
import logging
import os
import tempfile
from collections import defaultdict

import filetype
from celery.exceptions import SoftTimeLimitExceeded
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F, Q
from django.db.models.functions import Greatest
from django.utils import timezone


from manuspectrum.constants.analysis_batches import RUN_KIND
from manuspectrum.constants.measurement_files import document_extensions
from manuspectrum.constants.xy_presets import XY_PRESETS
from manuspectrum.iiif.data import files_readable
from manuspectrum.measurement_files import catalogue, matching, staging
from manuspectrum.measurement_files.converters import (
    UnreadableFile,
    UnsupportedFormat,
    check_csv,
    convert,
    csv_name,
    fits_viewer,
    write_csv,
)
from manuspectrum.measurement_files.converters.metadata import describe
from manuspectrum.measurement_files import intake
from manuspectrum.measurement_files.intake import CLAIM_STALE
from manuspectrum.models import MeasurementItem, MeasurementRun
from manuspectrum.observability import metrics
from manuspectrum.utils.public_visibility import (
    hidden_resource_ids,
    readable_nodegroup_ids,
    visible_set,
)
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.views.explorer.service import Values, shelfmark as explorer_shelfmark
from manuspectrum.views.summary_service import readable_nodegroups

logger = logging.getLogger(__name__)

CATALOGUE_FILE = "catalogue.json"
CONVERTED_SUFFIX = "converted.csv"
DESCRIPTION_SUFFIX = "description.json"
UNCONVERTED = ("unreadable", "unsupported")
COUNTED_OUTCOMES = ("csv", "raw_only", "unreadable", "unsupported")
CONVERTED = ("csv", "raw_only")
SOFT_CAUSES = ("", "content_vs_display", "no_display")
PREPARE_CHUNK = 25
MAX_ATTEMPTS = 3
TIMEOUT_ERRORS = {"queued": "prepare_timeout", "prepared": "write_timeout"}


def claim(run, states, limit, **filters):
    """Take up to *limit* items of *run* for this worker; returns them as ``claimed``.

    An item is free when its ``state`` is in *states* or when it is
    ``claimed`` for more than ``CLAIM_STALE``; rows another transaction holds
    are skipped. *filters* narrow the query further. Each claim counts one
    attempt (``attempts``); an item that has used ``MAX_ATTEMPTS`` without
    finishing is ``failed`` (``prepare_timeout`` or ``write_timeout``) and
    never claimed again.
    """
    now = timezone.now()
    timeout = TIMEOUT_ERRORS[states[0]]
    free = Q(state__in=states) | Q(state="claimed", claimed_at__lt=now - CLAIM_STALE)
    with transaction.atomic():
        candidates = (
            MeasurementItem.objects.select_for_update(skip_locked=True)
            .filter(run=run, **filters)
            .filter(free)
        )
        MeasurementItem.objects.filter(
            pk__in=[i.pk for i in candidates.filter(attempts__gte=MAX_ATTEMPTS)]
        ).update(state="failed", error=timeout, claimed_at=None, touched_at=now)
        items = list(
            candidates.filter(attempts__lt=MAX_ATTEMPTS).order_by(
                "relative_dir", "source_name", "id"
            )[:limit]
        )
        MeasurementItem.objects.filter(pk__in=[i.pk for i in items]).update(
            state="claimed",
            claimed_at=now,
            touched_at=now,
            attempts=F("attempts") + 1,
        )
    for item in items:
        item.state, item.claimed_at, item.touched_at = "claimed", now, now
        item.attempts += 1
    return items


def document_shelfmark(document_id, user, language):
    """The Document's shelfmark: the identifier typed as one, else its first non-link identifier; ``""`` without any."""
    document_id = str(document_id)
    values = Values([document_id], ["doc_identifier", "doc_identifier_type"], user)
    node = values.node("doc_identifier")
    if node is None:
        return ""
    found = explorer_shelfmark(
        values.tiles(document_id, "doc_identifier"),
        node,
        values.node("doc_identifier_type"),
        language,
    )
    return found["value"] if found else ""


def _cards_to_json(cards):
    return [dataclasses.asdict(card) for card in cards]


def _cards_from_json(rows):
    return [
        catalogue.AnalysisCard(
            **{
                **row,
                "technique_ids": tuple(row["technique_ids"]),
                "folio_sources": tuple(row["folio_sources"]),
                "projects": tuple(row["projects"]),
                "identifiers": tuple(row.get("identifiers", ())),
                "files": tuple(catalogue.StoredFile(**f) for f in row["files"]),
            }
        )
        for row in rows
    ]


def _snapshot_path(run, *, create=True):
    if create:
        return staging.run_dir(run.id) / CATALOGUE_FILE
    return staging.root() / str(run.id) / CATALOGUE_FILE


_LOCATION_ROLES = ("an_location_note", "an_location_label", "an_filename")


def _closed_roles(user):
    """The roles of ``catalogue.document_analyses`` whose nodegroup *user* cannot read now."""
    readable = readable_nodegroup_ids(user)
    closed = set()
    for key in ("files", "technique", *_LOCATION_ROLES):
        node = role_node(*ROLES[key])
        if node is None:
            continue
        group = node.nodegroup_id
        if group not in readable and str(group) not in readable:
            closed.add(key)
    return closed


def _blanked(cards, user):
    """*cards* without what comes from a nodegroup *user* cannot read now.

    ``files`` and ``parent_tile_id`` with the file-list group, the technique
    fields with the technique group, and every ``folio_sources`` entry when
    one of the location groups is closed (the card does not tell the texts
    read there from the names).
    """
    closed = _closed_roles(user)
    if not closed:
        return cards
    changes = {}
    if "files" in closed:
        changes.update(files=(), parent_tile_id=None)
    if "technique" in closed:
        changes.update(technique_ids=(), technique_label={}, technique_preset=None)
    if closed & set(_LOCATION_ROLES):
        changes.update(folio_sources=())
    return [dataclasses.replace(card, **changes) for card in cards]


def load_snapshot(run):
    """``(cards, shelfmark)`` of the run, read from ``catalogue.json`` or computed and stored once.

    A Document the user can no longer read gives no cards (every item then
    waits for a choice, and the writer refuses it anyway); that empty answer is
    never stored. An ``undone`` run has no staging: it reads what is left and
    never recreates the directory or the snapshot.

    The answer is filtered by what the user may read now, and the stored file is
    never rewritten (a restriction may be lifted): the cards of Analyses in
    ``hidden_resource_ids`` are left out, and every card when the Document
    itself is in it; the fields read from a nodegroup the user cannot read are
    blank (``_blanked``). Nothing is queried once ``hidden_resource_ids`` and
    ``readable_nodegroup_ids`` are memoised.
    """
    cards, shelfmark = _stored_snapshot(run)
    hidden = hidden_resource_ids(run.user)
    if str(run.document_id) in hidden:
        return [], ""
    cards = [c for c in cards if str(c.id) not in hidden] if hidden else cards
    return _blanked(cards, run.user), shelfmark


def _stored_snapshot(run):
    undone = run.state == "undone"
    path = _snapshot_path(run, create=not undone)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        if undone:
            return [], ""
        try:
            if run.kind == RUN_KIND:
                from manuspectrum.analysis_batches.sources import existing

                cards = existing.candidates(run, run.user)
            else:
                cards = catalogue.document_analyses(
                    run.document_id, run.user, run.project_id
                )
            shelfmark = document_shelfmark(run.document_id, run.user, run.language)
        except PermissionDenied:
            return [], ""
        data = {"shelfmark": shelfmark, "cards": _cards_to_json(cards)}
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    return _cards_from_json(data["cards"]), data["shelfmark"]


def stored_guard(run):
    """A function ``analysis id -> bool``: whether the user may read a stored file of that Analysis.

    The rule of ``iiif.data.file_allowed`` (the Analysis holds files in the
    reader's visible set, and the file-list nodegroup is readable), and no file
    at all when the run's Document is in ``hidden_resource_ids`` or the
    file-list role is unresolved. The visible set and the readable nodegroups
    are read once, at the first call.
    """
    if str(run.document_id) in hidden_resource_ids(run.user):
        return lambda analysis_id: False
    state = {}

    def may_read(analysis_id):
        if not state:
            node = role_node(*ROLES["files"])
            state["group"] = str(node.nodegroup_id) if node is not None else None
            if node is not None:
                state["visible"] = visible_set(run.user)
                state["groups"] = readable_nodegroups(run.user)
        if state["group"] is None:
            return False
        return files_readable(
            state["visible"], state["groups"], analysis_id, state["group"]
        )

    return may_read


def drop_hidden_target(item):
    """Take from *item* an Analysis the user can no longer see.

    An upload waits for a new choice (``pending``, ``no_analysis``); a stored
    file is set aside.
    """
    if item.origin == "stored":
        item.decision, item.cause = "aside", "no_analysis"
        item.proposed_analysis_id = None
    else:
        item.chosen_analysis_id = item.proposed_analysis_id = None
        item.decision, item.cause = "pending", "no_analysis"


def _load_bytes(item):
    if item.origin == "upload":
        return staging.read(item.run_id, item.staged_name)
    row = catalogue.stored_file(item.source_file_id, item.source_analysis_id)
    if row is None or not row.path:
        raise FileNotFoundError(str(item.source_file_id))
    limit = intake.max_file_bytes()
    with row.path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise OverflowError(str(item.source_file_id))
    return data


def _is_csv_name(name):
    return name.lower().endswith(".csv")


def _format_key(name):
    extension = os.path.splitext(name)[1].lstrip(".").lower()
    return "opus" if extension.isdigit() else extension


def _is_document(data):
    """Whether the bytes carry the signature of an image or a document type, whatever the file is called."""
    kind = filetype.guess(data)
    return kind is not None and f".{kind.extension}" in document_extensions()


def _convert(item, data):
    """Fill the conversion fields of *item* from its bytes; returns the content family or None."""
    try:
        reading = convert(data)
    except UnsupportedFormat as error:
        if error.format is None:
            item.outcome, item.reason = "not_measure", (
                "empty"
                if not data.strip()
                else "document_content" if _is_document(data) else "no_reader"
            )
        else:
            item.outcome, item.reason = "unsupported", "no_reader"
            item.detected_format = error.format
        return None
    except UnreadableFile as error:
        item.outcome, item.reason = "unreadable", error.code
        item.detected_format = error.format or ""
        return None
    item.detected_format = reading.format
    item.content_preset = reading.content_preset or ""
    item.facts = [
        {"key": f.key, "value": f.value, "unit": f.unit} for f in reading.facts
    ]
    item.warnings = list(reading.warnings)
    if reading.series is None:
        item.outcome, item.reason = "raw_only", "no_series"
        return reading.content_preset
    csv_bytes = write_csv(reading.series)
    if not fits_viewer(csv_bytes):
        item.outcome, item.reason = "raw_only", "too_large"
        return reading.content_preset
    item.outcome, item.reason = "csv", ""
    staging.store(item.run_id, item.id, csv_bytes, CONVERTED_SUFFIX)
    description = describe(reading, source_name=item.source_name, sha256=item.sha256)
    staging.store(
        item.run_id,
        item.id,
        json.dumps(description, ensure_ascii=False).encode("utf-8"),
        DESCRIPTION_SUFFIX,
    )
    return reading.content_preset


def _check_lone_csv(item, data):
    item.detected_format = "csv"
    codes = check_csv(data)
    if codes:
        item.outcome, item.reason = "unreadable", codes[0]
        item.decision, item.cause = "aside", "csv_contract"
    else:
        item.outcome, item.reason = "csv", ""


def in_database(sha256, source_file_id, cards, target, hashes):
    """Whether a file of an Analysis already holds these bytes.

    Every card is checked by the source hash its converted CSV recorded
    (``msSourceSha256``, no bytes read); the target card's own files are
    hashed, once each per chunk (*hashes* memoises).
    """
    for card in cards:
        if any(f.sha256 == sha256 for f in card.files):
            return True
    if target is None:
        return False
    for stored in target.files:
        if str(stored.file_id) == str(source_file_id):
            continue
        if stored.file_id not in hashes:
            hashes[stored.file_id] = catalogue.stored_sha256(stored.file_id, target.id)
        if hashes[stored.file_id] == sha256:
            return True
    return False


def display_for(card, content_preset):
    """``(config id, source, cause)`` of the display proposed for *card*.

    The technique's display by default; the converter's channel display for a
    file without calibration on an XRF (or unconfigured) Analysis; the cause
    ``content_vs_display`` when the file says another quantity of the same
    family, ``no_display`` when the technique gives no single display.
    """
    technique = card.technique_preset if card else None
    if content_preset == "xrf_channel" and (
        technique is None or matching.family_of(technique) == "xrf"
    ):
        return XY_PRESETS["xrf_channel"]["config_id"], "converter", None
    if technique is None:
        return None, "none", "no_display" if card else None
    cause = None
    if (
        content_preset
        and content_preset != technique
        and matching.family_of(content_preset) == matching.family_of(technique)
    ):
        cause = "content_vs_display"
    return XY_PRESETS[technique]["config_id"], "technique", cause


def apply_target(item, card):
    """Set the display (and its cause) of a ``csv`` item for the Analysis *card*."""
    if item.outcome != "csv":
        item.display_config_id, item.display_source = None, "none"
        return
    config_id, source, cause = display_for(card, item.content_preset)
    item.display_config_id, item.display_source = config_id, source
    if cause and not item.cause:
        item.cause = cause


def has_something_to_write(item):
    """A CSV, a raw file kept alone (upload) or an unreadable raw file paired with its CSV."""
    return bool(
        item.outcome == "csv"
        or (item.outcome == "raw_only" and item.origin == "upload")
        or (item.outcome in UNCONVERTED and item.paired_item_id)
    )


def settle(item):
    """Set ``decision`` of an item not set aside: ``ready`` with a target (the chosen Analysis, else the proposed one), no cause and something to write."""
    if item.decision == "aside":
        return
    target = item.chosen_analysis_id or item.proposed_analysis_id
    ok = target and not item.cause and has_something_to_write(item)
    item.decision = "ready" if ok else "pending"


def _set_aside(item, cause):
    item.decision, item.cause = "aside", cause
    item.proposed_analysis_id = None


def format_vs_technique(card, content_family):
    """Whether the family of the file's content differs from the family of *card*'s technique."""
    card_family = matching.family_of(card.technique_preset) if card else None
    family = matching.family_of(content_family)
    return bool(card_family and family and card_family != family)


def propose_item(item, cards, codes, shelfmark, content_family, hashes, keyed=None):
    """Read the name of *item* and propose its Analysis, cause and display.

    Works on the facts already on the item (no conversion): ``prepare_item``
    calls it after converting, and ``decisions.validate_codes`` calls it again
    once the dictionary changed. A stored item keeps its Analysis
    (``source_analysis_id``); an uploaded one is matched by
    ``matching.propose``.
    """
    by_id = {c.id: c for c in cards}
    reading = matching.read_name(item.source_name, item.relative_dir, shelfmark, codes)
    item.tokens = [
        {"piece": t.piece, "meaning": t.meaning, "source": t.source}
        for t in reading.tokens
    ]
    if item.origin == "stored":
        item.proposed_analysis_id = item.source_analysis_id
        card = by_id.get(str(item.source_analysis_id))
        if card is None:
            drop_hidden_target(item)
            return
        if format_vs_technique(card, content_family):
            item.cause = "format_vs_technique"
    else:
        proposal = matching.propose(
            reading, content_family, cards, codes, shelfmark, keyed
        )
        item.proposed_analysis_id = proposal.analysis_id
        item.cause = proposal.cause or ""
    card = by_id.get(str(item.proposed_analysis_id))
    if item.outcome == "raw_only" and item.reason == "too_large":
        item.cause = item.cause or "too_large"
    if in_database(item.sha256, item.source_file_id, cards, card, hashes):
        _set_aside(item, "in_database")
    else:
        apply_target(item, card)
        if item.outcome == "raw_only" and item.origin == "stored":
            item.decision = "aside"


def prepare_item(
    item, cards, codes, shelfmark="", hashes=None, keyed=None, may_read=None
):
    """Convert, read and match one item, then save it as ``prepared``.

    Stores ``<item id>-converted.csv`` and ``<item id>-description.json`` in
    the run's staging directory for a converted file. A ``.csv`` is checked
    against the CSV contract (decision 21 pairing comes later, in
    ``finish_run``). A stored item keeps its Analysis (``source_analysis_id``);
    an uploaded one is matched by ``matching.propose``. Bytes that cannot be
    read leave the item ``failed`` with error ``missing``. A stored item the
    *may_read* guard (``stored_guard``) refuses is never read: it is ``failed``
    with ``missing`` too.
    """
    hashes = {} if hashes is None else hashes
    if item.origin == "stored" and may_read and not may_read(item.source_analysis_id):
        item.state, item.error = "failed", "missing"
        item.touched_at = timezone.now()
        item.save()
        return
    try:
        data = _load_bytes(item)
    except (OSError, ValueError):
        item.state, item.error = "failed", "missing"
        item.touched_at = timezone.now()
        item.save()
        return
    except OverflowError:
        item.state, item.error = "failed", "stored_too_large"
        item.touched_at = timezone.now()
        item.save()
        return
    content_family = None
    if _is_csv_name(item.source_name):
        _check_lone_csv(item, data)
    else:
        content_family = _convert(item, data)
    if item.outcome == "not_measure":
        _set_aside(item, "not_measure")
    elif item.decision != "aside":
        propose_item(item, cards, codes, shelfmark, content_family, hashes, keyed)
    settle(item)
    item.state = "prepared"
    item.attempts, item.touched_at = 0, timezone.now()
    item.save()
    if item.outcome in COUNTED_OUTCOMES:
        metrics.measurement_file(item.detected_format, item.outcome)


def _release(items, *, refund=True):
    """Put claimed *items* back to ``queued``; *refund* gives back the attempt of items that never ran."""
    MeasurementItem.objects.filter(
        pk__in=[i.pk for i in items], state="claimed"
    ).update(
        state="queued",
        claimed_at=None,
        touched_at=timezone.now(),
        **({"attempts": Greatest(F("attempts") - 1, 0)} if refund else {}),
    )


def _remaining(run):
    return run.items.filter(state__in=("queued", "claimed")).exists()


def prepare_run(run, *, chunk=None):
    """Prepare one chunk of *run* synchronously; returns whether items remain.

    ``intake.WAIT`` (truthy) when items remain but the chunk claimed none
    (the rest are fresh claims); ``False`` when the run is not ``preparing``, or once nothing is left and
    the run has moved to ``review`` (also when the item that raised was the
    last one). A raising item becomes ``failed``, the
    unreached items of the chunk go back to ``queued`` with their attempt
    refunded, and the exception is raised again (a soft time limit releases
    the item that was running too, its attempt counted). The run's heartbeat
    is set at the start and the end of the chunk.
    """
    run.refresh_from_db()
    if run.state != "preparing":
        return False
    intake.beat(run.pk)
    try:
        return _prepare_chunk(run, chunk)
    finally:
        intake.beat(run.pk)


def _prepare_chunk(run, chunk):
    with matching.one_version():
        return _prepare_chunk_read(run, chunk)


def _prepare_chunk_read(run, chunk):
    cards, shelfmark = load_snapshot(run)
    may_read = stored_guard(run)
    codes = matching.user_codes(run.user)
    keyed = matching.keyed_cards(cards, codes, shelfmark)
    items = claim(run, ("queued",), chunk or PREPARE_CHUNK)
    hashes = {}
    for index, item in enumerate(items):
        try:
            prepare_item(item, cards, codes, shelfmark, hashes, keyed, may_read)
        except SoftTimeLimitExceeded:
            _release(items[index : index + 1], refund=False)
            _release(items[index + 1 :])
            raise
        except Exception:
            logger.exception("measurement item preparation failed")
            MeasurementItem.objects.filter(pk=item.pk).update(
                state="failed", error="prepare", touched_at=timezone.now()
            )
            _release(items[index + 1 :])
            if not _remaining(run):
                finish_run(run, cards)
            raise
    if _remaining(run):
        return True if items else intake.WAIT
    finish_run(run, cards)
    return False


def _twin_names(raw_name):
    base = os.path.splitext(raw_name)[0]
    return {csv_name(raw_name).casefold(), f"{base}.csv".casefold()}


def _pair_csv_files(items, by_id):
    raws = defaultdict(list)
    for item in items:
        if not _is_csv_name(item.source_name) and item.state == "prepared":
            raws[item.relative_dir].append(item)
    for csv in (
        i for i in items if _is_csv_name(i.source_name) and i.state == "prepared"
    ):
        twins = [
            r
            for r in raws[csv.relative_dir]
            if csv.source_name.casefold() in _twin_names(r.source_name)
        ]
        converted = next((r for r in twins if r.outcome in CONVERTED), None)
        unread = next((r for r in twins if r.outcome in UNCONVERTED), None)
        if converted is not None:
            _set_aside(csv, "lab_csv_set_aside")
            csv.paired_item = converted
        elif unread is not None and csv.outcome == "csv" and csv.decision != "aside":
            target = unread.proposed_analysis_id or csv.proposed_analysis_id
            csv.paired_item, unread.paired_item = unread, csv
            csv.proposed_analysis_id = unread.proposed_analysis_id = target
            if target:
                confirm = "to_confirm" in (csv.cause, unread.cause)
                csv.cause = "to_confirm" if confirm else ""
            else:
                csv.cause = unread.cause or csv.cause
            apply_target(csv, by_id.get(str(target)))
            unread.cause = csv.cause


def _already_provided(item, card):
    """Whether *card* already holds a file of the format of an uploaded *item* (same kind: raw or CSV)."""
    if item.origin == "stored" or card is None:
        return False
    key = _format_key(item.source_name)
    raw = not _is_csv_name(item.source_name)
    return any(f.is_raw == raw and _format_key(f.name) == key for f in card.files)


def finish_run(run, cards=None):
    """Pair lab CSV files, compute run-wide causes, settle decisions, move *run* to ``review``.

    Idempotent and guarded: only a run still ``preparing`` is touched, under a
    row lock.
    """
    if cards is None:
        cards, _ = load_snapshot(run)
    if run.kind == RUN_KIND and not _remaining(run):
        from manuspectrum.analysis_batches import previews

        previews.build_all(run)
    by_id = {c.id: c for c in cards}
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        if locked.state != "preparing" or _remaining(run):
            return
        items = list(
            run.items.filter(state="prepared").order_by(
                "relative_dir", "source_name", "id"
            )
        )
        for item in items:
            target = item.chosen_analysis_id or item.proposed_analysis_id
            if target and item.decision != "aside" and str(target) not in by_id:
                drop_hidden_target(item)
        _pair_csv_files(items, by_id)
        live = [i for i in items if i.decision != "aside"]
        by_pk = {i.pk: i for i in items}
        for item in live:
            if item.proposed_analysis_id and item.cause in SOFT_CAUSES:
                card = by_id.get(str(item.proposed_analysis_id))
                partner = by_pk.get(item.paired_item_id)
                if _already_provided(item, card) or (
                    partner is not None and _already_provided(partner, card)
                ):
                    item.cause = "already_provided"
        groups = defaultdict(list)
        for item in live:
            paired_raw = item.paired_item_id and not _is_csv_name(item.source_name)
            if item.proposed_analysis_id and not paired_raw:
                groups[str(item.proposed_analysis_id)].append(item)
        for members in groups.values():
            if len(members) > 1 and any(m.origin == "upload" for m in members):
                for member in members:
                    if member.origin == "upload" and member.cause in SOFT_CAUSES:
                        member.cause = "same_target"
        for item in items:
            if (
                item.outcome in UNCONVERTED
                and not item.paired_item_id
                and item.decision == "pending"
                and not item.cause
            ):
                item.cause = "unreadable_raw"
            settle(item)
            item.save()
        if run.kind == RUN_KIND:
            from manuspectrum.analysis_batches import rows

            try:
                with transaction.atomic():
                    rows.build_rows(run, cards)
            except SoftTimeLimitExceeded:
                logger.exception("analyses batch %s: rows not built in time", run.id)
                rows.set_options(run, build_failed="time_limit")
            except Exception:
                logger.exception("analyses batch %s: rows not built", run.id)
                rows.set_options(run, build_failed="unexpected")
        intake.transition(run.pk, "preparing", "review")
    run.refresh_from_db()
