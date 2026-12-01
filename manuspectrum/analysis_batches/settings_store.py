"""Per-person choices of the analyses batch (column meanings, words, priorities)."""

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
