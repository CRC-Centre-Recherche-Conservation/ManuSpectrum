"""Celery tasks for ManuSpectrum.

Thin async wrappers around Arches indexing operations. Tasks are registered
under explicit names so that callers can verify registration before dispatching
(see ``apps.py``'s startup assertion).

All tasks are idempotent: running them twice for the same resource/transaction
is safe and simply re-applies the same ES document.
"""

import logging
import time
import uuid

from celery import shared_task

from manuspectrum.observability import metrics

logger = logging.getLogger(__name__)


@shared_task(name="manuspectrum.index_resources")
def index_resources_async(transaction_id=None, resource_ids=None):
    """Idempotent ES re-index task. Called after DB commit.

    Two modes (mutually exclusive; ``transaction_id`` takes precedence):

    - **transaction_id**: resolves ALL resources that share this transaction via
      ``SELECT DISTINCT resourceinstanceid FROM edit_log WHERE transactionid=%s``
      and re-indexes them in one Elasticsearch batch. This is the canonical path
      for batch creates (``BiblissimaCreateAllView``) where many resources share a
      single ``batch_tx``.

    - **resource_ids**: re-indexes each id individually. Used by the unitary
      ``_create_resource`` path when there is no shared transaction id to batch on.

    ``recalculate_descriptors=True`` ensures that display names / descriptors
    (which may depend on related resources) are refreshed, not just the tile data.
    Matches what the synchronous fallback path does.
    """
    if transaction_id:
        from arches.app.utils.index_database import index_resources_by_transaction

        try:
            uuid.UUID(str(transaction_id))
        except ValueError:
            logger.error("index_resources_async: transaction id is not a uuid")
            metrics.INDEX_RESOURCES.labels(mode="transaction", outcome="failed").inc()
            return
        try:
            index_resources_by_transaction(transaction_id, recalculate_descriptors=True)
        except Exception:
            metrics.INDEX_RESOURCES.labels(mode="transaction", outcome="failed").inc()
            raise
        metrics.INDEX_RESOURCES.labels(mode="transaction", outcome="indexed").inc()
    elif resource_ids:
        from arches.app.models.resource import Resource

        for resource_id in resource_ids:
            try:
                resource = Resource.objects.get(pk=resource_id)
                resource.index()
                outcome = "indexed"
            except Resource.DoesNotExist:
                outcome = "not_found"
                logger.warning(
                    "index_resources_async: resource %s not found, skipping",
                    resource_id,
                )
            except Exception:
                outcome = "failed"
                logger.exception(
                    "index_resources_async: failed to index resource %s", resource_id
                )
            metrics.INDEX_RESOURCES.labels(mode="resource", outcome=outcome).inc()


@shared_task(name="manuspectrum.prune_data_changes")
def prune_data_changes_task():
    """Delete the data-version ledger rows older than ``PRUNE_AFTER_DAYS``.

    Records the ledger size and the prune time (``manuspectrum_data_change_*``).
    """
    from django.db import connection

    from manuspectrum.utils.data_version import prune_data_changes

    deleted = prune_data_changes()
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM ms_data_change")
        metrics.DATA_CHANGE_ROWS.set(cursor.fetchone()[0])
    metrics.DATA_CHANGE_PRUNED.set(time.time())
    return deleted


ACTIVE_ACCOUNT_DAYS = 30


def count_active_accounts():
    """Active accounts whose last login is within ``ACTIVE_ACCOUNT_DAYS`` days.

    Every active account counts, staff and superusers included; the Arches
    ``anonymous`` visitor never does. Only the number leaves this function.
    """
    from datetime import timedelta

    from django.contrib.auth import get_user_model
    from django.utils import timezone

    since = timezone.now() - timedelta(days=ACTIVE_ACCOUNT_DAYS)
    return (
        get_user_model()
        .objects.filter(is_active=True, last_login__gte=since)
        .exclude(username="anonymous")
        .count()
    )


def publish_active_accounts():
    """Count the active accounts and export the count with its time."""
    total = count_active_accounts()
    metrics.ACTIVE_ACCOUNTS.set(total)
    metrics.ACTIVE_ACCOUNTS_MEASURED.set(time.time())
    return total


@shared_task(name="manuspectrum.record_active_accounts")
def record_active_accounts_task():
    """Refresh ``manuspectrum_active_accounts`` (a single aggregated count)."""
    return publish_active_accounts()


@shared_task(name="manuspectrum.prune_login_records")
def prune_login_records_task():
    """Delete the login records past their retention and stamp the success time."""
    from manuspectrum.accounts.lockout import prune_login_records

    deleted = prune_login_records()
    metrics.LOGIN_RECORDS_PRUNED.set(time.time())
    return deleted


@shared_task(name="manuspectrum.embargo_pass")
def embargo_pass_task():
    """Run the daily embargo pass (accounts/embargo.py); returns the counts."""
    from manuspectrum.accounts.embargo import run_pass

    report = run_pass()
    return {
        "locked": report.locked,
        "detected": len(report.detected),
        "released": len(report.released),
        "redated": len(report.redated),
        "noticed": len(report.noticed),
        "undelivered": len(report.undelivered),
        "lifted": len(report.lifted),
        "incomplete": len(report.incomplete),
        "skipped_extended": len(report.skipped_extended),
        "failed": len(report.failed),
    }


@shared_task(name="manuspectrum.workflow_cleanup_pass")
def workflow_cleanup_pass_task():
    """Run the daily abandoned-workflow pass (accounts/workflows.py); returns the counts."""
    from manuspectrum.accounts.workflows import run_pass

    report = run_pass()
    return {
        "locked": report.locked,
        "noticed": len(report.noticed),
        "undelivered": len(report.undelivered),
        "cleaned": len(report.cleaned),
        "kept_resources": len(report.kept_resources),
        "failed": len(report.failed),
        "deleted": report.deleted,
        "kept": report.kept,
    }


@shared_task(name="manuspectrum.account_retention_pass")
def account_retention_pass_task():
    """Run the daily inactive-account pass (accounts/retention.py); returns the counts."""
    from manuspectrum.accounts.retention import run_pass

    report = run_pass()
    return {
        "locked": report.locked,
        "noticed": len(report.noticed),
        "undelivered": len(report.undelivered),
        "reset": len(report.reset),
        "anonymised": len(report.anonymised),
        "superusers_due": len(report.superusers_due),
        "failed": len(report.failed),
    }


@shared_task(name="manuspectrum.record_activity")
def record_activity_task():
    """Refresh the activity gauges (resources, last 24 hours, open workflows)."""
    from manuspectrum.observability import activity

    activity.publish_gauges()


def _measurement_chunk(run_id, task, step):
    """Run one chunk of a measurement phase and keep its chain going.

    A chunk that moved items and left some re-sends *task* at once: the queue is
    FIFO, so the tasks of other runs interleave. A chunk that moved none while
    items remain (only fresh claims of another worker, or of a lost one, are
    left: ``intake.WAIT``) re-sends it ``RETRY_COUNTDOWN`` seconds later. A soft
    time limit and any exception re-send it ``RETRY_COUNTDOWN`` seconds later
    when the phase still has work or its end step is still to run (the
    exception is raised again). A task whose worker is lost is redelivered
    (``acks_late``, ``reject_on_worker_lost``).
    """
    from django.core.exceptions import ValidationError

    from manuspectrum.measurement_files import intake
    from manuspectrum.models import MeasurementRun

    try:
        run = MeasurementRun.objects.get(pk=str(run_id))
    except (MeasurementRun.DoesNotExist, ValidationError):
        return
    try:
        more = step(run)
    except Exception:
        run.refresh_from_db()
        if intake.work_remains(run) or (
            run.state in intake.PHASES and intake.awaits_end_step(run)
        ):
            intake.send(task, run.id, countdown=intake.RETRY_COUNTDOWN)
        raise
    if more == intake.WAIT:
        intake.send(task, run.id, countdown=intake.RETRY_COUNTDOWN)
    elif more:
        intake.send(task, run.id)


@shared_task(
    name="manuspectrum.measurement_prepare",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=45,
    time_limit=55,
)
def measurement_prepare_task(run_id):
    """Prepare one chunk of a measurement-files run, then send itself again while items remain."""
    from manuspectrum.measurement_files import intake, prepare

    _measurement_chunk(run_id, intake.PREPARE_TASK, prepare.prepare_run)


@shared_task(
    name="manuspectrum.measurement_write",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=45,
    time_limit=55,
)
def measurement_write_task(run_id):
    """Write one chunk of a measurement-files run, then send itself again while items remain."""
    from manuspectrum.measurement_files import intake, writer

    _measurement_chunk(run_id, intake.WRITE_TASK, writer.write_run)


@shared_task(
    name="manuspectrum.analysis_write",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=45,
    time_limit=55,
)
def analysis_write_task(run_id):
    """Write one chunk of an analyses campaign, then send itself again while work remains."""
    from manuspectrum.analysis_batches import writer
    from manuspectrum.measurement_files import intake

    _measurement_chunk(run_id, intake.ANALYSIS_WRITE_TASK, writer.write_run)


@shared_task(
    name="manuspectrum.analysis_undo",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=45,
    time_limit=55,
)
def analysis_undo_task(run_id):
    """Undo one chunk of an analyses campaign, then send itself again while work remains."""
    from manuspectrum.analysis_batches import undo
    from manuspectrum.measurement_files import intake

    _measurement_chunk(run_id, intake.ANALYSIS_UNDO_TASK, undo.undo_run)


@shared_task(
    name="manuspectrum.measurement_undo",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=45,
    time_limit=55,
)
def measurement_undo_task(run_id):
    """Undo one chunk of a measurement-files run, then send itself again while work remains."""
    from manuspectrum.measurement_files import intake, undo

    _measurement_chunk(run_id, intake.UNDO_TASK, undo.undo_run)


@shared_task(name="manuspectrum.measurement_staging_purge")
def measurement_staging_purge_task():
    """Run the daily measurement staging purge (measurement_files/purge.py); returns the counts."""
    from manuspectrum.measurement_files.purge import purge

    report = purge()
    return {
        "locked": report.locked,
        "staging_removed": len(report.staging_removed),
        "runs_deleted": len(report.runs_deleted),
        "orphans": len(report.orphans),
        "failed": len(report.failed),
    }
