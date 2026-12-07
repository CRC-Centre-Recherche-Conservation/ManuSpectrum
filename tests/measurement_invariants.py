"""``assert_nothing_unasked``: what a ready file of a measurement run must not be left without asking.

For every ``ready`` prepared item:

- with no cause at all (nothing answered yet): no other
  live file (not set aside, not the raw side of a pair) on the same Analysis
  that is ``ready`` or ``pending`` with a soft cause either, when one of the two
  is an upload; ``prepare._already_provided`` is false for it and its partner;
- whatever its cause: it is not an unconverted file outside a pair and not a
  raw file kept because its CSV was too large (``too_large``) unless the
  reviewer chose to keep the raw file (``reason == "kept_raw"``);
- with the answered cause ``same_target``: its Analysis does not already hold
  its format.

What the journal cannot tell: whether a file whose cause is ``already_provided``
was also asked about a rival (the cause field holds one answer), whether a
display chosen by the reviewer was meant for the Analysis it now has, and, for
a ``ready`` file that keeps a display cause (``content_vs_display``,
``no_display``) once the display is answered, whether its conflicts were
answered before: those files are not checked.
"""

from collections import defaultdict

from manuspectrum.measurement_files import prepare
from manuspectrum.models import MeasurementItem


def _effective(item):
    return item.chosen_analysis_id or item.proposed_analysis_id


def _paired_raw(item):
    return bool(item.paired_item_id) and not prepare._is_csv_name(item.source_name)


def unasked(run):
    """The list of what a ready file was not asked, as short strings."""
    cards = {c.id: c for c in prepare.load_snapshot(run)[0]}
    items = list(MeasurementItem.objects.filter(run=run, state="prepared"))
    by_pk = {i.pk: i for i in items}
    groups = defaultdict(list)
    for item in items:
        target = _effective(item)
        if target and item.decision != "aside" and not _paired_raw(item):
            groups[str(target)].append(item)
    problems = []
    for item in items:
        if item.decision != "ready":
            continue
        name = item.source_name
        card = cards.get(str(_effective(item)))
        if item.outcome in prepare.UNCONVERTED and not item.paired_item_id:
            problems.append(f"{name}: unreadable raw is ready")
        if item.outcome == "raw_only" and item.reason == "too_large":
            problems.append(f"{name}: too large is ready")
        partner = by_pk.get(item.paired_item_id)
        provided = any(prepare._already_provided(m, card) for m in (item, partner) if m)
        if item.cause == "":
            if provided:
                problems.append(f"{name}: already provided is ready")
            if not _paired_raw(item):
                for other in groups.get(str(_effective(item)), ()):
                    soft = other.decision in ("ready", "pending") and (
                        other.cause in prepare.SOFT_CAUSES
                    )
                    uploads = item.origin == "upload" or other.origin == "upload"
                    if other.pk != item.pk and soft and uploads:
                        problems.append(
                            f"{name}: shares its analysis with {other.source_name}"
                        )
        elif item.cause == "same_target" and provided:
            problems.append(f"{name}: kept as a replica of a format the analysis holds")
    return problems


def assert_nothing_unasked(case, run):
    case.assertEqual(unasked(run), [], "a ready file was not asked")
