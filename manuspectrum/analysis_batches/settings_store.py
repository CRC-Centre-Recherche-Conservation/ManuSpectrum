"""Per-person choices of the analyses batch (column meanings, words, priorities).

An answer to a question of a campaign applies to that campaign: it is kept in
``options["answers"]`` of the run (``{kind: {folded key: value}}``) and is
stored in the person's settings, for the next campaigns, only when the person
asks (``answer(..., remember=True)``). A build reads both through ``for_run``.
"""

from django.utils import timezone

from manuspectrum.constants.analysis_batches import SETTING_KINDS
from manuspectrum.measurement_files.catalogue import fold
from manuspectrum.models import AnalysisSetting


def _key(key):
    return fold(str(key).strip())


def _kind(kind):
    if kind not in SETTING_KINDS:
        raise ValueError(f"unknown setting kind: {kind}")
    return kind


def load(user, kind):
    """``{folded key: value}`` of one kind, for *user* only."""
    rows = AnalysisSetting.objects.filter(user=user, kind=_kind(kind))
    return {row.key: row.value for row in rows}


ANSWERS = "answers"


def for_run(run, kind):
    """``{folded key: value}`` of one kind as *run* reads it: the person's settings, then the run's own answers, which win."""
    held = (run.options or {}).get(ANSWERS)
    held = held.get(_kind(kind)) if isinstance(held, dict) else None
    return {**load(run.user, kind), **(held if isinstance(held, dict) else {})}


def answered(options, kind, key, value):
    """The ``options`` keys to merge so *options* hold *value* as the run's answer for *key* of *kind*."""
    held = options.get(ANSWERS)
    held = held if isinstance(held, dict) else {}
    return {
        ANSWERS: {
            **held,
            _kind(kind): {**(held.get(kind) or {}), _key(key): value},
        }
    }


def remember(user, kind, key, value):
    """Store *value* under the folded *key* and stamp its use."""
    AnalysisSetting.objects.update_or_create(
        user=user,
        kind=_kind(kind),
        key=_key(key),
        defaults={"value": value, "last_used_at": timezone.now()},
    )


def forget(user, kind, key):
    AnalysisSetting.objects.filter(user=user, kind=_kind(kind), key=_key(key)).delete()
