"""Per-person choices of the analyses batch (column meanings, words, priorities).

An answer to a question of a campaign applies to that campaign: it is kept in
``options["answers"]`` of the run (``{kind: {folded key: value}}``) and can be
removed from it. An answer the person asks to remember is stored in the
person's settings only (``remember``), never in the run: the setting then
applies to every campaign, this one included, and its removal reaches this
campaign too. A build reads both through ``for_run``.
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


def dropped(options, kind, *keys):
    """The ``options`` keys to merge so *options* hold no run answer for any of *keys* of *kind*."""
    held = options.get(ANSWERS)
    held = held if isinstance(held, dict) else {}
    gone = {_key(k) for k in keys}
    return {
        ANSWERS: {
            **held,
            _kind(kind): {
                k: v for k, v in (held.get(kind) or {}).items() if k not in gone
            },
        }
    }


def origin(run, kind, key):
    """``(value, "campaign" | "settings")`` of the answer *run* reads for *key* of *kind*, ``(None, None)`` without one."""
    held = (run.options or {}).get(ANSWERS)
    held = (held.get(_kind(kind)) if isinstance(held, dict) else None) or {}
    folded = _key(key)
    if folded in held:
        return held[folded], "campaign"
    stored = load(run.user, kind)
    if folded in stored:
        return stored[folded], "settings"
    return None, None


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
