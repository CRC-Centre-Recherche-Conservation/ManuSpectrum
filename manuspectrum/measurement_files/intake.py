"""Intake of a measurement-files run: uploads, ZIP expansion, stored files.

Every function acts on a run in the ``collecting`` state and never touches an
existing tile. Uploaded bytes go to the run's staging directory
(``staging.store``) with their SHA-256 computed while they are copied; a file
over ``max_file_bytes()`` is refused without being stored. A ZIP is checked
from its central directory (entries, total size, ratio) before anything is
extracted, then again while each member streams; it is never kept, and the
folders of its members become ``relative_dir``. A run of kind ``analyses``
(``analysis_batches.intake``) uses the same functions and also takes files in
``review``.
"""

import hashlib
import io
import logging
import lzma
import re
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from datetime import timedelta

import filetype
from celery import current_app
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from manuspectrum.constants.analysis_batches import (
    IMAGES_WAITING,
    RUN_KIND,
    UNDO_WAITING,
)
from manuspectrum.measurement_files import catalogue, staging
from manuspectrum.measurement_files.converters.registry import HEAD_SIZE
from manuspectrum.models import MeasurementItem, MeasurementRun
from manuspectrum.utils.card_limits import card_limits
from manuspectrum.utils.spectrum_preview import is_opus_numbered

logger = logging.getLogger(__name__)

CHUNK = 1 << 20
RELATIVE_DIR_MAX = 400
PREPARE_TASK = "manuspectrum.measurement_prepare"
WRITE_TASK = "manuspectrum.measurement_write"
UNDO_TASK = "manuspectrum.measurement_undo"
ANALYSIS_WRITE_TASK = "manuspectrum.analysis_write"
ANALYSIS_UNDO_TASK = "manuspectrum.analysis_undo"
CLAIM_STALE = timedelta(minutes=10)
STALL = timedelta(minutes=10)
RESUME_THROTTLE = 120
ZIP_MAX_RATIO = 100
IGNORED_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}


@dataclass(frozen=True)
class Rejection:
    name: str
    reason: str


class NotCollecting(Exception):
    """The run left ``collecting`` before the change could be applied."""


class ZipRefused(Exception):
    """The whole ZIP is refused; ``reason`` is the code returned to the client."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def transition(run_id, from_states, to_state, **extra) -> int:
    """Move a run from one of *from_states* to *to_state*; returns the rows moved (0 or 1).

    Every state change of a run goes through here: ``updated_at`` is set (a
    queryset ``update`` never refreshes ``auto_now``), and the caller acts on
    the end of a phase only when the answer is 1.
    """
    if isinstance(from_states, str):
        from_states = (from_states,)
    now = timezone.now()
    return MeasurementRun.objects.filter(pk=run_id, state__in=from_states).update(
        state=to_state, updated_at=now, **extra
    )


def beat(run_id) -> None:
    """Record that a worker is on the run (start and end of every task chunk)."""
    now = timezone.now()
    MeasurementRun.objects.filter(pk=run_id).update(updated_at=now, heartbeat_at=now)


def max_file_bytes() -> int:
    """Per-file limit of the Analysis measurement-file card (``utils/card_limits``): ``maxFilesize`` (MB) of its widget and ``maxFileSize`` of its node, the smaller one.

    Read from the database at each call. A missing, non-numeric or non-positive
    widget value falls back to ``MEASUREMENT_DEFAULT_MAX_FILE_MB``.
    """
    return card_limits("files").max_bytes


def clean_relative_dir(raw) -> str:
    """Folder of a file: NFC, control characters removed, no empty, ``.`` or ``..`` segment."""
    text = unicodedata.normalize("NFC", str(raw or ""))
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf"))
    parts = [p.strip() for p in text.replace("\\", "/").split("/")]
    parts = [p for p in parts if p not in ("", ".", "..")]
    return "/".join(parts)[:RELATIVE_DIR_MAX]


def is_not_measure(name, relative_dir) -> bool:
    """Whether a file name or its folder marks a system file, never a measurement."""
    segments = [s.lower() for s in relative_dir.split("/")]
    return (
        name.lower() in IGNORED_NAMES or name.startswith("._") or "__macosx" in segments
    )


def _run_usage(run):
    totals = run.items.aggregate(count=Count("pk"), size=Sum("size"))
    return totals["count"], totals["size"] or 0


def run_caps(run):
    """``(files, bytes)`` *run* may hold: a campaign has its own byte cap."""
    size = (
        settings.ANALYSIS_BATCH_MAX_RUN_BYTES
        if run.kind == RUN_KIND
        else settings.MEASUREMENT_MAX_RUN_BYTES
    )
    return settings.MEASUREMENT_MAX_RUN_FILES, size


def run_limits(run):
    """The caps of *run* (``run_files``, ``run_bytes``) and what it holds (``used_files``, ``used_bytes``)."""
    max_files, max_bytes = run_caps(run)
    used_files, used_bytes = _run_usage(run)
    return {
        "run_files": max_files,
        "run_bytes": max_bytes,
        "used_files": used_files,
        "used_bytes": used_bytes,
    }


def _over_cap(run, count, used, size):
    """The refusal of a file of *size* bytes on a *run* holding *count* files and *used* bytes, or ``None``."""
    max_files, max_bytes = run_caps(run)
    if count >= max_files:
        return "run_full_files"
    if used + size > max_bytes:
        return "run_full_bytes"
    return None


def _suffix(name):
    return re.sub(r"\.{2,}", ".", staging.bounded_name(name))


def type_allowed(name) -> bool:
    """Whether the site accepts the extension of *name*.

    The text after the last dot, lower-cased, is one of ``settings.FILE_TYPES``
    (instrument PCs write ``X.SPA`` and ``X.CSV``; only case variants of listed
    types pass). ``0`` there stands for every OPUS numbered file (``.0``,
    ``.12``...), the rule of ``spectrum_preview.is_opus_numbered``.
    """
    allowed = settings.FILE_TYPES
    return name.split(".")[-1].lower() in allowed or (
        "0" in allowed and is_opus_numbered(name)
    )


def _archive_allowed(data, name) -> bool:
    """Whether every member of a ZIP archive has an allowed name; nothing is decompressed.

    An Office workbook is a ZIP of XML parts, judged by its own extension.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [i.filename for i in archive.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        return False
    if name.lower().endswith(".xlsx") and "[Content_Types].xml" in members:
        return True
    return all(type_allowed(member.rsplit("/", 1)[-1]) for member in members)


def content_allowed(data, name) -> bool:
    """Whether the bytes *data* of a file called *name* are of a type the site accepts.

    The rule of Arches' ``FileValidator`` (``FILE_TYPE_CHECKING``): a known
    signature must be of a type of ``settings.FILE_TYPES`` whatever the name
    says; bytes without one (instrument exports, text) are judged by the
    extension alone. The validator itself is not called: it decompresses every
    member of an archive, without a bound.
    """
    if not settings.FILE_TYPE_CHECKING:
        return True
    kind = filetype.guess(data)
    if kind is None:
        return True
    if kind.extension not in settings.FILE_TYPES:
        return False
    return kind.extension != "zip" or _archive_allowed(data, name)


def accepts_files(run):
    """Whether *run* takes new files: ``collecting``, or ``review`` for an ``analyses`` run."""
    return run.state == "collecting" or (run.kind == RUN_KIND and run.state == "review")


def _insert(run, item):
    """Insert *item* under the run's row lock; returns ``None`` or the reason it was refused.

    The lock serialises the ``collecting`` check and the caps of concurrent
    requests; reading and staging the bytes stay outside it.
    """
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        if not accepts_files(locked):
            return "run_not_collecting"
        count, used = _run_usage(locked)
        if full := _over_cap(locked, count, used, item.size):
            return full
        MeasurementRun.objects.filter(pk=locked.pk).update(updated_at=timezone.now())
        try:
            with transaction.atomic():
                item.save(force_insert=True)
        except IntegrityError:
            return "duplicate"
    return None


def stage_upload(
    run, name, relative_dir, stream, *, limit=None, declared_size=None, admit=None
):
    """Stage one uploaded file of *run*; returns an unsaved item or a ``Rejection``.

    Reasons: ``not_measure``, ``type_not_allowed`` (extension outside
    ``settings.FILE_TYPES``), ``too_large``, ``content_not_allowed`` (bytes of
    a type outside it). *limit* is the per-file limit,
    read once by the caller; ``declared_size`` (a ZIP member's
    central-directory size) refuses an oversized file before any byte is read.
    The bytes are hashed while they are read, then written with
    ``staging.store``: the item is returned with its bytes on disk and no row.
    A process killed before ``insert_staged`` leaves a file in the run's
    directory, which the purge removes with the run's staging. One file is
    held in memory at a time.

    *admit*, when given, replaces the measurement rule (``not_measure``,
    ``type_not_allowed`` and *limit*): ``admit(name, relative_dir, head, size)``
    gets the first ``HEAD_SIZE`` bytes (read once, kept as the file's first
    bytes) and the declared size, and returns ``(nature, byte limit)`` or a
    ``Rejection``. A nature other than ``measure`` makes an item that is
    ``prepared``, ``not_measure`` and ``aside``: the measurement pipeline never
    claims it.
    """
    relative_dir = clean_relative_dir(relative_dir)
    name = staging.safe_name(name)
    digest = hashlib.sha256()
    chunks = []
    size = 0
    nature = "measure"
    if admit is None:
        if is_not_measure(name, relative_dir):
            return Rejection(name, "not_measure")
        if not type_allowed(name):
            return Rejection(name, "type_not_allowed")
    else:
        head = stream.read(HEAD_SIZE)
        verdict = admit(name, relative_dir, head, declared_size)
        if isinstance(verdict, Rejection):
            return verdict
        nature, limit = verdict
        size = len(head)
        if head:
            digest.update(head)
            chunks.append(head)
    if declared_size is not None and declared_size > limit:
        return Rejection(name, "too_large")
    if size > limit:
        return Rejection(name, "too_large")
    while True:
        chunk = stream.read(CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            return Rejection(name, "too_large")
        digest.update(chunk)
        chunks.append(chunk)
    data = b"".join(chunks)
    if not content_allowed(data, name):
        return Rejection(name, "content_not_allowed")
    item = MeasurementItem(
        run=run,
        origin="upload",
        source_name=name,
        relative_dir=relative_dir,
        sha256=digest.hexdigest(),
        size=size,
        touched_at=timezone.now(),
    )
    if nature != "measure":
        item.nature = nature
        item.state, item.outcome, item.decision = "prepared", "not_measure", "aside"
    suffix = _suffix(name)
    item.staged_name = f"{item.id}-{suffix}"
    staging.store(run.id, item.id, data, suffix)
    return item


def insert_staged(run, items):
    """Insert staged *items* under one lock of the run; returns one result per item, in order.

    Each result is the item or a ``Rejection``: ``run_not_collecting`` for
    every item when the run no longer takes files (``accepts_files``), else ``duplicate`` (the run
    already holds the bytes, or an earlier item of the list does), ``run_full_files``
    or ``run_full_bytes`` (file or byte cap, counted with the items kept before it). The kept items
    go in with one ``bulk_create``. The staged bytes of the refused items are
    removed once the transaction is over; a failure there is logged, never
    raised, so a caller's cleanup only ever sees items that were not inserted.
    """
    if not items:
        return []
    results = []
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        if not accepts_files(locked):
            results = [Rejection(i.source_name, "run_not_collecting") for i in items]
        else:
            count, used = _run_usage(locked)
            held = set(
                locked.items.filter(
                    origin="upload", sha256__in=[i.sha256 for i in items]
                ).values_list("sha256", flat=True)
            )
            kept = []
            for item in items:
                if item.sha256 in held:
                    results.append(Rejection(item.source_name, "duplicate"))
                elif full := _over_cap(locked, count, used, item.size):
                    results.append(Rejection(item.source_name, full))
                else:
                    kept.append(item)
                    held.add(item.sha256)
                    count += 1
                    used += item.size
                    results.append(item)
            if kept:
                MeasurementItem.objects.bulk_create(kept)
                MeasurementRun.objects.filter(pk=locked.pk).update(
                    updated_at=timezone.now()
                )
    for item, result in zip(items, results):
        if isinstance(result, Rejection):
            try:
                staging.remove_item(run.id, item.id)
            except OSError:
                logger.exception("measurement staging: refused bytes not removed")
    return results


def discard_staged(run, items) -> None:
    """Remove the staged bytes of items that will not be inserted."""
    for item in items:
        staging.remove_item(run.id, item.id)


def accept_upload(
    run, name, relative_dir, stream, *, declared_size=None, limit=None, admit=None
):
    """Store one uploaded file of *run*; returns the item or a ``Rejection``.

    ``stage_upload`` then ``insert_staged`` for one file; the reasons are
    those of both. *limit* is the per-file limit when the caller read it once;
    *admit* is ``stage_upload``'s, which then decides the limit.
    """
    if limit is None and admit is None:
        limit = max_file_bytes()
    staged = stage_upload(
        run,
        name,
        relative_dir,
        stream,
        limit=limit,
        declared_size=declared_size,
        admit=admit,
    )
    if isinstance(staged, Rejection):
        return staged
    return insert_staged(run, [staged])[0]


class _Member:
    """A ZIP member's stream that refuses to yield more than its declared size or the shared budget."""

    def __init__(self, handle, declared, budget):
        self.handle, self.declared, self.budget, self.read_bytes = (
            handle,
            declared,
            budget,
            0,
        )

    def read(self, size=-1):
        try:
            data = self.handle.read(size)
        except OSError as error:
            raise zipfile.BadZipFile("unreadable member") from error
        self.read_bytes += len(data)
        self.budget["left"] -= len(data)
        if self.read_bytes > self.declared or self.budget["left"] < 0:
            raise ZipRefused("size_mismatch")
        return data


def check_zip(archive, run):
    """Check a ZIP's central directory against *run*'s caps; returns its file entries or raises ``ZipRefused``."""
    entries = [i for i in archive.infolist() if not i.is_dir()]
    max_files, max_bytes = run_caps(run)
    if len(entries) > max_files:
        raise ZipRefused("too_many_entries")
    total = sum(i.file_size for i in entries)
    if total > max_bytes:
        raise ZipRefused("too_large_uncompressed")
    packed = sum(i.compress_size for i in entries)
    if total > ZIP_MAX_RATIO * max(packed, 1):
        raise ZipRefused("ratio")
    for info in entries:
        if info.compress_size and (info.file_size > ZIP_MAX_RATIO * info.compress_size):
            raise ZipRefused("ratio")
    return entries


def expand_zip(run, stream, *, limit=None, admit=None):
    """Accept the members of a ZIP uploaded as one part; returns items and rejections.

    Raises ``ZipRefused`` when the archive is unreadable or exceeds an entry,
    size or ratio cap. Members' paths count only as ``relative_dir``;
    encrypted members and members whose data cannot be decoded (``unreadable``)
    are rejected one by one, the others are kept. A failure to stage a member
    is not a decoding failure and surfaces. Members are staged one by one and
    inserted in batches of at most ``MEASUREMENT_MAX_REQUEST_FILES`` items or
    ``MEASUREMENT_MAX_REQUEST_BYTES`` bytes; a member past the run's file cap
    is refused as ``run_full_files`` before it is read. The staged bytes of a batch
    not yet inserted are removed when the expansion stops on an error. *admit*
    is handed to ``stage_upload`` for every member.
    """
    try:
        archive = zipfile.ZipFile(stream)
    except (zipfile.BadZipFile, OSError, ValueError):
        raise ZipRefused("bad_zip")
    results = []
    pending, slots, pending_bytes = [], [], 0
    held = 0

    def flush():
        nonlocal pending, slots, pending_bytes, held
        for slot, result in zip(slots, insert_staged(run, pending)):
            results[slot] = result
            held += isinstance(result, MeasurementItem)
        pending, slots, pending_bytes = [], [], 0

    with archive:
        entries = check_zip(archive, run)
        max_files, max_bytes = run_caps(run)
        budget = {"left": max_bytes}
        limit = max_file_bytes() if limit is None else limit
        held = _run_usage(run)[0]
        try:
            for info in entries:
                directory, _, base = info.filename.replace("\\", "/").rpartition("/")
                if info.flag_bits & 0x1:
                    results.append(Rejection(staging.safe_name(base), "encrypted"))
                    continue
                if held + len(pending) >= max_files:
                    results.append(Rejection(staging.safe_name(base), "run_full_files"))
                    continue
                try:
                    with archive.open(info) as handle:
                        staged = stage_upload(
                            run,
                            base,
                            directory,
                            _Member(handle, info.file_size, budget),
                            limit=limit,
                            declared_size=info.file_size,
                            admit=admit,
                        )
                except (
                    zipfile.BadZipFile,
                    RuntimeError,
                    NotImplementedError,
                    EOFError,
                    zlib.error,
                    lzma.LZMAError,
                ):
                    results.append(Rejection(staging.safe_name(base), "unreadable"))
                    continue
                results.append(staged)
                if isinstance(staged, Rejection):
                    continue
                pending.append(staged)
                slots.append(len(results) - 1)
                pending_bytes += staged.size
                if (
                    len(pending) >= settings.MEASUREMENT_MAX_REQUEST_FILES
                    or pending_bytes >= settings.MEASUREMENT_MAX_REQUEST_BYTES
                ):
                    flush()
            flush()
        except BaseException:
            discard_staged(run, pending)
            raise
    return results


def stored_candidates(run, user):
    """Raw files of the run's Analyses without a CSV twin: ``[(card, StoredFile)]``.

    One ``document_analyses`` call: call it once per request.
    """
    cards = catalogue.document_analyses(run.document_id, user, run.project_id)
    return [
        (card, stored)
        for card in cards
        for stored in card.files
        if stored.is_raw and not stored.has_csv_twin
    ]


def select_stored(run, user, file_ids):
    """Add stored raw files to *run*; returns ``(items, rejections)``.

    Reasons: ``not_in_document`` (not a raw file without twin of an Analysis
    of the run's Document), ``not_editable``, ``duplicate``, ``missing`` (the
    bytes cannot be read), ``too_large`` (over ``max_file_bytes()``, judged
    from the stored size before any byte is read), ``run_full_files``,
    ``run_full_bytes``,
    ``run_not_collecting``. The caps and the ``collecting`` state are checked
    under the run's row lock when each item is inserted.
    """
    candidates = {
        stored.file_id: (card, stored) for card, stored in stored_candidates(run, user)
    }
    limit = max_file_bytes()
    taken = {
        str(f)
        for f in run.items.filter(origin="stored").values_list(
            "source_file_id", flat=True
        )
    }
    accepted, rejected = [], []
    for file_id in file_ids:
        file_id = str(file_id)
        found = candidates.get(file_id)
        if found is None:
            rejected.append(Rejection(file_id, "not_in_document"))
            continue
        card, stored = found
        if not card.editable:
            rejected.append(Rejection(stored.name, "not_editable"))
        elif file_id in taken:
            rejected.append(Rejection(stored.name, "duplicate"))
        else:
            row = catalogue.stored_file(file_id, card.id)
            try:
                size = row.path.size if row is not None and row.path else None
            except OSError:
                size = None
            if size is None:
                rejected.append(Rejection(stored.name, "missing"))
            elif size > limit:
                rejected.append(Rejection(stored.name, "too_large"))
            else:
                item = _stored_item(run, card, stored, file_id, size)
                if isinstance(item, Rejection):
                    rejected.append(item)
                else:
                    accepted.append(item)
                    taken.add(file_id)
    return accepted, rejected


def _stored_item(run, card, stored, file_id, size):
    """The item of one stored file, or the ``Rejection`` (``missing`` when the bytes cannot be hashed).

    The caps are looked at before the file is hashed and decided under the
    run's lock when the item is inserted.
    """
    name = staging.safe_name(stored.name)
    count, used = _run_usage(run)
    if full := _over_cap(run, count, used, size):
        return Rejection(name, full)
    sha = catalogue.stored_sha256(file_id, card.id)
    if sha is None:
        return Rejection(name, "missing")
    item = MeasurementItem(
        run=run,
        origin="stored",
        source_name=name,
        sha256=sha,
        size=size,
        source_file_id=file_id,
        source_analysis_id=card.id,
        touched_at=timezone.now(),
    )
    refused = _insert(run, item)
    return Rejection(name, refused) if refused else item


def remove_items(run, item_ids=(), file_ids=()) -> int:
    """Remove items from a collecting run; returns how many rows were deleted.

    *item_ids* name items of the run, *file_ids* its stored items by source
    file. Unknown ids count for nothing. The run's row lock serialises the
    ``collecting`` check with ``start_preparation``; the staged bytes of the
    removed uploads are deleted once the transaction commits (a failure there
    is logged, never raised: the daily purge removes what is left). Raises
    ``NotCollecting`` unless the run is ``collecting``.
    """
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        if locked.state != "collecting":
            raise NotCollecting
        rows = list(
            locked.items.filter(
                Q(pk__in=list(item_ids))
                | Q(origin="stored", source_file_id__in=list(file_ids))
            )
        )
        if not rows:
            return 0
        locked.items.filter(pk__in=[r.pk for r in rows]).delete()
        MeasurementRun.objects.filter(pk=locked.pk).update(updated_at=timezone.now())
        uploads = [r.id for r in rows if r.origin == "upload"]
        transaction.on_commit(
            lambda: [staging.remove_item(run.id, i) for i in uploads], robust=True
        )
    return len(rows)


def start_preparation(run):
    """Move a collecting run to ``preparing`` and enqueue its task after commit.

    A run of kind ``analyses`` may also come back from ``review``, to prepare
    the files added since.

    Returns ``"started"``, ``"already"`` (already preparing) or ``"refused"``
    (another state). The conditional update waits for the inserts in flight
    (they hold the run's row lock).
    """
    with transaction.atomic():
        changed = transition(
            run.pk,
            ("collecting", "review") if run.kind == RUN_KIND else "collecting",
            "preparing",
            heartbeat_at=timezone.now(),
        )
        if changed:
            transaction.on_commit(
                lambda: current_app.send_task(PREPARE_TASK, args=[str(run.id)])
            )
            return "started"
    run.refresh_from_db(fields=["state"])
    return "already" if run.state == "preparing" else "refused"


PHASES = {
    "preparing": (PREPARE_TASK, Q(state="queued")),
    "writing": (WRITE_TASK, Q(state="prepared", decision="ready")),
    "undoing": (
        UNDO_TASK,
        Q(state="written")
        & (Q(written__has_key="tiles") | Q(written__has_key="skipped")),
    ),
}
RETRY_COUNTDOWN = 5
WAIT = "wait"


def send(task, run_id, countdown=None):
    """Send the task *task* for a run through the Celery app."""
    options = {} if countdown is None else {"countdown": countdown}
    current_app.send_task(task, args=[str(run_id)], **options)


def task_for(run):
    """The task of the run's current phase, or ``None``: the analysis ones for an analyses run in ``writing`` or ``undoing``."""
    if run.kind == RUN_KIND and run.state == "writing":
        return ANALYSIS_WRITE_TASK
    if run.kind == RUN_KIND and run.state == "undoing":
        return ANALYSIS_UNDO_TASK
    phase = PHASES.get(run.state)
    return phase[0] if phase else None


def work_remains(run):
    """Whether the run's current phase still has items for a worker (free, or claimed).

    An analyses run in ``writing`` also has work while a row is ``ready`` or
    waits for its images (``IMAGES_WAITING``), one
    in ``undoing`` while a row is ``written`` and has not failed its undo (``UNDO_WAITING``).
    """
    phase = PHASES.get(run.state)
    if phase is None:
        return False
    if run.kind == RUN_KIND and run.state == "writing":
        if run.rows.filter(state="ready").exists():
            return True
        if run.rows.filter(IMAGES_WAITING).exists():
            return True
    if run.kind == RUN_KIND and run.state == "undoing":
        if run.rows.filter(UNDO_WAITING).exists():
            return True
    return run.items.filter(phase[1] | Q(state="claimed")).exists()


def awaits_end_step(run):
    """Whether the run has nothing left for a worker but has not taken its end step.

    An ``undoing`` run holding failed undos (files, or rows of an analyses run)
    waits for a retry, not for a worker.
    """
    if run.state == "undoing":
        if run.kind == RUN_KIND and run.rows.filter(error="undo_failed").exists():
            return False
        return not run.items.filter(state="failed", error="undo_failed").exists()
    return True


def resume_if_stalled(run):
    """Re-send the task of a ``preparing``, ``writing`` or ``undoing`` run whose worker is gone.

    The run is stalled when items wait for a worker (free for its phase, or
    ``claimed``) or its end step is still to run (nothing left, run still in
    its phase; the end steps are idempotent), and its heartbeat (``heartbeat_at``, set when a task is sent
    and at the start and end of every chunk; ``updated_at`` for a run that
    never had one) is older than ``STALL``. At most one re-send per
    ``RESUME_THROTTLE`` seconds, whoever polls. Returns whether the task was
    sent.
    """
    phase = PHASES.get(run.state)
    if phase is None:
        return False
    alive = run.heartbeat_at or run.updated_at
    if alive and alive >= timezone.now() - STALL:
        return False
    if not work_remains(run) and not awaits_end_step(run):
        return False
    if not cache.add(f"ms-measurement-resume-{run.id}", 1, RESUME_THROTTLE):
        return False
    send(task_for(run), run.id)
    beat(run.id)
    return True
