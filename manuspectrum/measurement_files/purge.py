"""The daily purge of measurement-files staging.

``purge`` removes what a run no longer needs once it is older than
``MEASUREMENT_STAGING_DAYS`` (measured from ``updated_at``, which every state change and every
worker heartbeat refreshes):

- a run that is not ``written`` or ``undone`` loses its staging directory and
  its rows, unless an item of it is ``written`` or a row of it is ``written``
  or ``kept`` or failed its undo (its rows hold what an undo needs: only its
  staging goes);
- a run in ``preparing``, ``writing`` or ``undoing`` whose heartbeat is
  younger than that age is left alone;
- a ``written`` or ``undone`` run loses its staging directory only. Its rows
  stay: the undo of a written run reads them;
- a run whose rows stay keeps its staging while an item is still ``prepared``
  (a write could use it once decided) or ``failed`` with an error a retry puts
  back, until twice that age after its last change; then it is purged like any
  other run (the writer answers ``bytes_missing``);
- a purged analyses run also loses the manifest it started for its Document
  that no tile names;
- a name under ``uploadedfiles/`` that starts with the id of an item of a known
  run, that no ``File`` row references and that is older than ``ORPHAN_GRACE``,
  is a leftover of a write that rolled back and is removed.

``apply=False`` only reports. An applied pass takes the ``single_pass`` lock
(a pass that finds it held does nothing) and sets the timestamp gauge once it
has completed.
"""

import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from arches.app.models.models import File

from manuspectrum.accounts.embargo import single_pass
from manuspectrum.analysis_batches import manifests
from manuspectrum.constants.analysis_batches import RUN_KIND, UNDO_FAILED
from manuspectrum.measurement_files import staging, writer
from manuspectrum.models import MeasurementItem, MeasurementRun
from manuspectrum.observability import metrics

logger = logging.getLogger(__name__)

LOCK_KEY = "measurement-staging-purge-lock"
STORED_DIR = "uploadedfiles"
KEEP_ROWS = ("written", "undone")
ACTIVE = ("preparing", "writing", "undoing")
ORPHAN_GRACE = timedelta(days=1)
ID_LENGTH = len(str(uuid.uuid4()))


@dataclass
class PurgeReport:
    """What a pass did, or with ``apply=False`` would do."""

    applied: bool = False
    locked: bool = False
    staging_removed: list = field(default_factory=list)
    runs_deleted: list = field(default_factory=list)
    orphans: list = field(default_factory=list)
    failed: list = field(default_factory=list)


def _staged(run_id):
    return (staging.root() / str(run_id)).is_dir()


def _old_runs(cutoff):
    return MeasurementRun.objects.filter(updated_at__lt=cutoff).order_by("updated_at")


def _holds_written(run):
    """Whether *run* keeps what an undo needs: written or kept items or rows, or an undo that failed."""
    return (
        run.state == "undoing"
        or run.items.filter(
            Q(state="written") | Q(state="failed", error="undo_failed")
        ).exists()
        or run.rows.filter(
            Q(state__in=("written", "kept")) | Q(error=UNDO_FAILED)
        ).exists()
    )


def _needs_staging(run, limit):
    """Whether a write or a retry of *run* would still read its staging.

    True while the run changed since *limit* (twice the staging age ago) and
    an item is ``prepared``, whatever its decision, or ``failed`` with an
    error a retry puts back.
    """
    return (
        run.updated_at >= limit
        and run.items.filter(
            Q(state="prepared") | Q(state="failed", error__in=writer.WRITE_ERRORS)
        ).exists()
    )


def _in_use(run, cutoff):
    """Whether a worker was on *run* since *cutoff* (only the active states count)."""
    alive = run.heartbeat_at or run.updated_at
    return run.state in ACTIVE and alive >= cutoff


def _unplan(report, run):
    for planned in (report.runs_deleted, report.staging_removed):
        if str(run.id) in planned:
            planned.remove(str(run.id))


def _purge_run(run, cutoff, limit, report, apply):
    """Plan, and with *apply* do, the purge of one old run."""
    if _in_use(run, cutoff):
        return
    has_staging = _staged(run.id)
    drop_rows = run.state not in KEEP_ROWS and not _holds_written(run)
    if has_staging and (drop_rows or not _needs_staging(run, limit)):
        report.staging_removed.append(str(run.id))
    if drop_rows:
        report.runs_deleted.append(str(run.id))
    if not apply:
        return
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().filter(pk=run.pk).first()
        if locked is None or _in_use(locked, cutoff):
            _unplan(report, run)
            return
        if drop_rows and (locked.state in KEEP_ROWS or _holds_written(locked)):
            drop_rows = False
            report.runs_deleted.remove(str(run.id))
        if drop_rows:
            if locked.kind == RUN_KIND:
                manifests.remove_unattached(locked)
            locked.delete()
            metrics.measurement_run("purged")
        elif _needs_staging(locked, limit):
            if str(run.id) in report.staging_removed:
                report.staging_removed.remove(str(run.id))
            return
    staging.remove_run(run.id)


def _is_item_name(name, item_ids):
    return (
        len(name) > ID_LENGTH
        and name[ID_LENGTH] == "-"
        and name[:ID_LENGTH] in item_ids
    )


def _orphans(item_ids, now):
    """The stored names of known items that no ``File`` row references."""
    directory = Path(settings.MEDIA_ROOT) / STORED_DIR
    if not directory.is_dir():
        return []
    limit = (now - ORPHAN_GRACE).timestamp()
    names = [
        entry.name
        for entry in os.scandir(directory)
        if entry.is_file()
        and _is_item_name(entry.name, item_ids)
        and entry.stat().st_mtime < limit
    ]
    if not names:
        return []
    held = set(
        File.objects.filter(
            path__in=[f"{STORED_DIR}/{name}" for name in names]
        ).values_list("path", flat=True)
    )
    return sorted(name for name in names if f"{STORED_DIR}/{name}" not in held)


def _run(now, report, apply):
    cutoff = now - timedelta(days=settings.MEASUREMENT_STAGING_DAYS)
    limit = now - 2 * timedelta(days=settings.MEASUREMENT_STAGING_DAYS)
    item_ids = {str(pk) for pk in MeasurementItem.objects.values_list("pk", flat=True)}
    for run in _old_runs(cutoff):
        try:
            _purge_run(run, cutoff, limit, report, apply)
        except Exception:
            logger.exception("measurement staging purge failed")
            report.failed.append(str(run.id))
    report.orphans = _orphans(item_ids, now)
    if apply:
        directory = Path(settings.MEDIA_ROOT) / STORED_DIR
        for name in report.orphans:
            try:
                (directory / name).unlink()
            except OSError:
                logger.exception("measurement orphan not removed")
                report.failed.append(name)


def purge(now=None, *, apply=True):
    """Run the purge and return its ``PurgeReport``.

    ``apply=False`` writes nothing, takes no lock and sets no gauge.
    """
    now = now or timezone.now()
    report = PurgeReport(applied=apply)
    if not apply:
        _run(now, report, apply=False)
        return report
    with single_pass(LOCK_KEY) as held:
        if not held:
            report.locked = True
            return report
        _run(now, report, apply=True)
        metrics.MEASUREMENT_PURGE_TIMESTAMP.set(timezone.now().timestamp())
    return report
