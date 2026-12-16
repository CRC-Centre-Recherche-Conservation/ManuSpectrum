"""The reviewer's actions on a measurement-files run, and how they are taken back.

``apply_action`` changes the prepared items of a run in state ``review`` and
writes exactly one ``MeasurementDecision``. Its ``before`` holds, per changed
item, the value of every field an action may touch (``items``), the
dictionary entries for ``validate_codes`` (``codes``, ``codes_written``), and
what it takes to run the decision again: ``params`` (as validated) and
``selected`` (the item ids it was applied to, none for ``validate_codes``).
No file changes outside a journaled decision. Only ``technique`` writes to the
database of resources (below).

Undoing puts ``before`` back exactly: ``undo_decisions`` the newest one or all
of those after the newest ``technique`` decision (each item goes back to its ``before`` in its earliest decision, the
state right after the read); ``remove_decision`` one decision, by undoing from
the newest down to it and running the later ones again, oldest first, on the
restored state, through the same code as ``apply_action``. A later decision
that then changes nothing, or is refused, is deleted. Journal ids and dates
are kept. A decision written before ``params`` and ``selected`` were recorded
cannot be run again: removing a decision that comes before it is refused (the
old one itself, the newest one, and all of them can always be removed).

A replayed answer (``validate``, ``add_anyway``, ``keep_replicas``,
``raw_only``, ``apply_display``) only goes to the files whose cause and
Analysis are the ones the decision answered; the others are asked again.

The Analysis an item goes to is ``chosen_analysis_id`` when set, else
``proposed_analysis_id``. An item the matcher or the run settled for good
(``TERMINAL_CAUSES``: already in the database, not a measurement, a lab CSV, a
CSV that breaks the contract) and an item that did not reach ``prepared`` are
skipped by every action, except that a file no converter recognises can be
kept: ``assign`` with an Analysis turns it into a raw file written as it is
(``raw_only``, no CSV). A document or an image cannot, whatever its name says.
A partner of a CSV/raw pair follows the item acted on (analysis, cause,
decision). An action that changes nothing writes no row.

``technique`` is the one action that writes to the database of resources: it
changes the technique of an Analysis (``technique.change``) and asks again,
for every prepared file whose Analysis it is, what the new technique changes
(the format against the technique, the display). Its ``before`` also holds
``technique``, the account of the write. It is never undone: the newest
``technique`` decision and every decision before it stay (``technique_kept``),
so an undo, a removal or « all » never crosses a technique change. The
catalogue snapshot is read again after the write.
"""

import contextlib
import os
import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from manuspectrum.constants.measurement_files import (
    LAB_SHORT_FORMS,
    document_extensions,
)
from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS, XY_PRESETS
from manuspectrum.iiif import language as lang
from manuspectrum.measurement_files import matching, prepare
from manuspectrum.models import (
    MeasurementDecision,
    MeasurementItem,
    MeasurementNameCode,
    MeasurementRun,
    RendererConfig,
)
from manuspectrum.utils.uuids import as_uuid

ACTIONS = (
    "assign",
    "validate",
    "set_aside",
    "restore_proposal",
    "apply_display",
    "add_anyway",
    "keep_replicas",
    "raw_only",
    "validate_codes",
    "technique",
)
FIELDS = (
    "chosen_analysis_id",
    "proposed_analysis_id",
    "cause",
    "decision",
    "display_config_id",
    "display_source",
    "outcome",
    "reason",
    "tokens",
)
TERMINAL_CAUSES = frozenset(
    {"in_database", "not_measure", "lab_csv_set_aside", "csv_contract"}
)
"""Causes every action skips, but ``assign`` with an Analysis on a ``keepable`` file."""
VALIDATE_CAUSES = frozenset(
    {"near_name", "to_confirm", "content_vs_display", "no_display"}
)
REPLICA_CAUSES = frozenset({"same_target", "name_alert"})
RAW_CLEARED_CAUSES = frozenset(
    {
        "format_vs_technique",
        "unreadable_raw",
        "too_large",
        "content_vs_display",
        "no_display",
    }
)
DISPLAY_CAUSES = frozenset({"no_display", "content_vs_display"})
REREAD_CAUSES = frozenset(
    {"unknown_codes", "no_analysis", "near_name", "to_confirm", "format_vs_technique"}
)
KEPT_RAW = "kept_raw"
RAW_QUESTIONS = frozenset({"unreadable_raw", "too_large"})
MACRO_MICRO = "macro_micro"
"""The family of a macro or micro photograph taken as an analysis of its own (the analyses campaign); no file name or preset reads as it."""
FAMILIES = frozenset(
    {matching.family_of(key) for key in XY_PRESETS}
    | set(LAB_SHORT_FORMS.values())
    | {matching.family_of(preset) for preset in TECHNIQUE_PRESETS.values()}
    | {MACRO_MICRO}
)
FAMILY_LABELS = {
    "fors": gettext_noop("FORS"),
    "ftir": gettext_noop("FTIR"),
    "xrf": gettext_noop("XRF"),
    "raman": gettext_noop("Raman"),
    "mass_spec": gettext_noop("Mass spectrometry"),
    "xrd": gettext_noop("X-ray diffraction"),
    "uv_vis": gettext_noop("UV-visible spectroscopy"),
    "libs": gettext_noop("Laser-induced breakdown spectroscopy"),
    "luminescence": gettext_noop("Luminescence spectroscopy"),
    "colorimetry": gettext_noop("Colorimetry"),
    MACRO_MICRO: gettext_noop("Macro and micro photography"),
}
"""The words of each family of ``FAMILIES`` (msgids); a family without an entry shows its key."""


def family_words():
    """``{family: {language: word}}`` of every family of ``FAMILIES``, in every site language (``FAMILY_LABELS``); the key itself for a family with no entry."""
    return {
        family: {
            code: texts[0]
            for code, texts in lang.gettext_map(
                FAMILY_LABELS.get(family, family)
            ).items()
        }
        for family in sorted(FAMILIES)
    }


MAX_CODES = 500
CODE_MAX_LENGTH = 32

CAUSE_ACTIONS = {
    "already_provided": ("add_anyway", "set_aside"),
    "same_target": ("keep_replicas", "assign", "set_aside"),
    "unknown_codes": ("validate_codes", "set_aside"),
    "name_alert": ("set_aside", "keep_replicas"),
    "near_name": ("validate", "assign"),
    "to_confirm": ("validate", "assign", "set_aside"),
    "format_vs_technique": ("assign", "apply_display", "raw_only"),
    "no_display": ("apply_display",),
    "content_vs_display": ("apply_display", "validate"),
    "other_shelfmark": ("assign", "set_aside"),
    "no_analysis": ("assign", "set_aside"),
    "unreadable_raw": ("raw_only", "set_aside"),
    "too_large": ("raw_only", "set_aside"),
}
"""Actions the screen offers for each cause; terminal causes offer none."""


class ActionError(Exception):
    """A refused request: *reason* is the code the API answers with."""

    def __init__(self, reason, status=400):
        super().__init__(reason)
        self.reason, self.status = reason, status


class Skip(Exception):
    """An item an action does not apply to; *reason* goes in the answer."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def effective_analysis(item):
    return item.chosen_analysis_id or item.proposed_analysis_id


def ready_to_write(run):
    """True when no prepared item of *run* still waits for a decision."""
    return not run.items.filter(state="prepared", decision="pending").exists()


def _snapshot(item):
    out = {}
    for field in FIELDS:
        value = getattr(item, field)
        out[field] = str(value) if hasattr(value, "hex") else value
    return out


def _settle(item):
    """Give an item that is not set aside its ``ready``/``pending`` decision."""
    if item.decision != "aside":
        prepare.settle(item)


def _ask_about_raw(item, answered=False):
    """Give a file that cannot be written as it stands the cause that asks what to do with it.

    An unconverted file that is not part of a pair is ``unreadable_raw``; a file
    whose CSV is too large to store is ``too_large``. Nothing changes when the
    item is set aside, paired, or already carries a cause. With *answered*, a
    file that carries the cause of an answer (``already_provided``,
    ``same_target``) is asked about the raw file too: an unreadable one whether
    it is ``ready`` or not, a too large one only when ``ready``, which sends it
    back to ``pending``.
    """
    if item.decision == "aside" or item.paired_item_id:
        return
    if item.cause and not answered:
        return
    if item.outcome in prepare.UNCONVERTED:
        item.cause = "unreadable_raw"
        item.decision = "pending"
    elif item.outcome == "raw_only" and item.reason == "too_large":
        if answered and item.decision != "ready":
            return
        item.cause = "too_large"
        item.decision = "pending"


def _decide(item, resolves):
    """Record the outcome of an action that settles the causes in *resolves*.

    The cause stays on the item (it says why a decision was needed). When the
    item carries no cause or one of *resolves*, it becomes ``ready`` if it has
    an Analysis and something to write, else ``pending``; another cause leaves
    it as it was (a set-aside item comes back as ``pending``).
    """
    _reopen(item)
    if not item.cause or item.cause in resolves:
        ok = effective_analysis(item) and prepare.has_something_to_write(item)
        item.decision = "ready" if ok else "pending"


def _reopen(item):
    if item.decision == "aside":
        item.decision = "pending"


def _is_raw_of_pair(item):
    return bool(item.paired_item_id) and not prepare._is_csv_name(item.source_name)


def _run_wide_causes(ctx, item):
    """``already_provided`` and ``same_target`` for a file that just got an Analysis.

    A pair is judged through its CSV: ``already_provided`` is asked when the
    Analysis holds the format of either member, and a live pair counts as a
    rival like any file (the groups of ``prepare.finish_run``: not set aside,
    the raw side of a pair left out, stored files included). The uploads of
    the group that are not decided yet are flagged ``same_target`` with it.
    """
    partner = ctx.by_pk.get(str(item.paired_item_id)) if item.paired_item_id else None
    if partner is not None and _is_raw_of_pair(item):
        _sync_partner(ctx, item)
        item, partner = partner, item
    target = effective_analysis(item)
    if not target or item.cause not in prepare.SOFT_CAUSES:
        return
    card = ctx.cards.get(str(target))
    if any(prepare._already_provided(m, card) for m in (item, partner) if m):
        item.cause = "already_provided"
    else:
        rivals = [
            other
            for other in ctx.items()
            if other.pk != item.pk
            and other.decision != "aside"
            and not _is_raw_of_pair(other)
            and str(effective_analysis(other)) == str(target)
        ]
        if rivals and item.origin == "upload":
            item.cause = "same_target"
        for rival in rivals:
            uploads = item.origin == "upload" or rival.origin == "upload"
            if (
                uploads
                and rival.origin == "upload"
                and rival.cause in prepare.SOFT_CAUSES
            ):
                ctx.mark(rival)
                rival.cause = "same_target"
                prepare.settle(rival)
                if rival.paired_item_id:
                    _sync_partner(ctx, rival)
    if partner is not None:
        _sync_partner(ctx, item)


def _ask_unasked(ctx):
    """The gate of every action: a ``ready`` file with no answer on record is asked what was not asked.

    For each item the action marked (and the ones this marks in turn), until
    nothing changes, except a file that was already live on the same Analysis with
    a soft cause before the action (it has been through these questions): a ``ready`` file with a soft cause goes through
    ``_run_wide_causes`` and the raw question again, and goes back to ``pending``
    when one of them asks. What it
    changes is marked in the same context, so it belongs to the decision's
    ``before`` and an undo puts it back.
    """
    changed = True
    while changed:
        changed = False
        for pk in list(ctx.originals):
            item = ctx.by_pk.get(pk)
            if (
                item is None
                or item.decision != "ready"
                or item.cause not in prepare.SOFT_CAUSES
            ):
                continue
            was = ctx.originals[pk]
            if (
                was["decision"] != "aside"
                and was["cause"] in prepare.SOFT_CAUSES
                and (was["chosen_analysis_id"] or was["proposed_analysis_id"])
                and str(was["chosen_analysis_id"] or was["proposed_analysis_id"])
                == str(effective_analysis(item))
            ):
                continue
            snapshot = _snapshot(item)
            _run_wide_causes(ctx, item)
            _ask_about_raw(item)
            if item.cause not in prepare.SOFT_CAUSES:
                item.decision = "pending"
            if item.paired_item_id:
                _sync_partner(ctx, item)
            if _snapshot(item) != snapshot:
                changed = True


class Context:
    """Snapshot, dictionary and prepared items of a run for one action.

    ``mark`` records an item's values the first time the action touches it;
    those are the ``before`` of the decision.
    """

    def __init__(self, run, acted=()):
        self.run = run
        cards, self.shelfmark = prepare.load_snapshot(run)
        self.cards = {c.id: c for c in cards}
        self.card_list = cards
        self.by_pk = {str(i.pk): i for i in run.items.filter(state="prepared")}
        for item in acted:
            if item.state == "prepared":
                self.by_pk[str(item.pk)] = item
        self.originals = {}
        self.handled = set()
        self.hashes = {}
        self._codes = self._keyed = None

    def items(self):
        return list(self.by_pk.values())

    def mark(self, item):
        self.originals.setdefault(str(item.pk), _snapshot(item))

    def card(self, item):
        return self.cards.get(str(effective_analysis(item)))

    def codes(self):
        """The user's dictionary, read once per action (``reset_codes`` after it changed)."""
        if self._codes is None:
            self._codes = matching.user_codes(self.run.user)
        return self._codes

    def keyed(self):
        """``matching.keyed_cards`` of the snapshot with the current dictionary, once per action."""
        if self._keyed is None:
            self._keyed = matching.keyed_cards(
                self.card_list, self.codes(), self.shelfmark
            )
        return self._keyed

    def reset_codes(self):
        self._codes = self._keyed = None

    def changed(self):
        return [
            (pk, self.by_pk[pk])
            for pk, old in self.originals.items()
            if _snapshot(self.by_pk[pk]) != old
        ]


def keepable(item) -> bool:
    """Whether *item*, which no converter recognises, may be kept as a raw file."""
    extension = os.path.splitext(item.source_name)[1].lower()
    return (
        item.cause == "not_measure"
        and item.reason != "document_content"
        and extension not in document_extensions()
    )


def assignable(item) -> bool:
    """Whether ``assign`` with an Analysis applies to *item*."""
    return item.cause not in TERMINAL_CAUSES or keepable(item)


def _assign(ctx, item, params):
    """Give a file, or a pair through its CSV, the Analysis of *params*."""
    partner = ctx.by_pk.get(str(item.paired_item_id)) if item.paired_item_id else None
    if partner is not None and _is_raw_of_pair(item):
        item, partner = partner, item
    if partner is not None:
        ctx.mark(item)
        ctx.mark(partner)
        ctx.handled.update({str(item.pk), str(partner.pk)})
    _assign_one(ctx, item, params)
    if partner is not None:
        _sync_partner(ctx, item)


def _assign_one(ctx, item, params):
    if item.origin == "stored":
        raise Skip("fixed_analysis")
    if "analysis_id" not in params:
        raise ActionError("bad_request")
    wanted = params["analysis_id"]
    if wanted is None:
        item.decision, item.cause = "aside", "no_analysis"
        return
    card = ctx.cards.get(str(wanted))
    if card is None or not card.editable:
        raise ActionError("unknown_analysis")
    kept = item.cause == "not_measure"
    if kept:
        item.outcome, item.reason = "raw_only", KEPT_RAW
    item.chosen_analysis_id = card.id
    _reopen(item)
    item.cause = ""
    prepare.apply_target(item, card)
    if kept and prepare.in_database(
        item.sha256, item.source_file_id, ctx.card_list, card, ctx.hashes
    ):
        prepare._set_aside(item, "in_database")
        item.chosen_analysis_id = None
        return
    _run_wide_causes(ctx, item)
    _ask_about_raw(item)
    _settle(item)


def _confirm(ctx, item):
    """Validate a ``to_confirm`` file, or a pair through its CSV whichever member comes first.

    The cause is cleared on the file and its partner, which the loop then leaves
    alone (``ctx.handled``); the questions that depend on the other files are
    asked by the gate at the end of the action.
    """
    partner = ctx.by_pk.get(str(item.paired_item_id)) if item.paired_item_id else None
    if partner is not None and _is_raw_of_pair(item):
        item, partner = partner, item
    ctx.mark(item)
    ctx.handled.add(str(item.pk))
    if partner is not None:
        ctx.mark(partner)
        ctx.handled.add(str(partner.pk))
    item.cause = ""
    _reopen(item)
    _run_wide_causes(ctx, item)
    _ask_about_raw(item)
    _settle(item)
    _display_followup(ctx, item)
    if partner is not None:
        _sync_partner(ctx, item)


def _validate(ctx, item, params):
    if not effective_analysis(item):
        raise Skip("no_analysis")
    if item.cause and item.cause not in VALIDATE_CAUSES:
        raise Skip("not_validatable")
    if item.cause == "to_confirm":
        _confirm(ctx, item)
        return
    _decide(item, VALIDATE_CAUSES)


def _set_aside(ctx, item, params):
    item.decision = "aside"


def _restore_proposal(ctx, item, params):
    if item.paired_item_id:
        raise Skip("paired")
    if item.reason == KEPT_RAW:
        raise Skip("raw_only_kept")
    _reread(ctx, item)


def _apply_display(ctx, item, params):
    if item.outcome != "csv":
        raise Skip("no_csv")
    card = ctx.card(item)
    if "technique" in params:
        config_id, source, cause = prepare.display_for(card, None)
    elif "config_id" in params:
        config_id, source, cause = params["config_id"], "chosen", None
    else:
        config_id, source, cause = None, "none", None
    item.display_config_id, item.display_source = config_id, source
    _decide(item, set() if cause else DISPLAY_CAUSES | {"format_vs_technique"})


def _display_followup(ctx, item):
    """After a decision that made *item* ready: the display question the cause hid comes back.

    A display cause (``content_vs_display``, ``no_display``) keeps the item
    ``pending`` with that cause; a display the reviewer chose stays.
    """
    if item.decision != "ready" or item.outcome != "csv":
        return
    if item.display_source == "chosen":
        return
    config_id, source, cause = prepare.display_for(ctx.card(item), item.content_preset)
    if cause:
        item.display_config_id, item.display_source = config_id, source
        item.cause, item.decision = cause, "pending"


def _answered_display(ctx, item):
    """The display question after an answer; for the raw side of a pair it is asked on the CSV."""
    partner = ctx.by_pk.get(str(item.paired_item_id)) if item.paired_item_id else None
    if partner is not None and _is_raw_of_pair(item):
        _sync_partner(ctx, item)
        _display_followup(ctx, partner)
        _sync_partner(ctx, partner)
        return
    _display_followup(ctx, item)


def _add_anyway(ctx, item, params):
    if item.cause != "already_provided":
        raise Skip("not_already_provided")
    _decide(item, {"already_provided"})
    _answered_display(ctx, item)
    _ask_about_raw(item, answered=True)


def _keep_replicas(ctx, item, params):
    if item.cause not in REPLICA_CAUSES:
        raise Skip("not_replicas")
    if not effective_analysis(item):
        raise Skip("no_analysis")
    _decide(item, REPLICA_CAUSES)
    _answered_display(ctx, item)
    _ask_about_raw(item, answered=True)


def _raw_only(ctx, item, params):
    if item.paired_item_id:
        raise Skip("paired")
    if item.origin == "stored":
        raise Skip("nothing_to_write")
    was = item.cause
    item.outcome, item.reason = "raw_only", KEPT_RAW
    item.display_config_id, item.display_source = None, "none"
    if was in ("too_large", "unreadable_raw"):
        item.cause = ""
        _run_wide_causes(ctx, item)
        item.cause = item.cause or was
    _decide(item, RAW_CLEARED_CAUSES)


HANDLERS = {
    "assign": _assign,
    "validate": _validate,
    "set_aside": _set_aside,
    "restore_proposal": _restore_proposal,
    "apply_display": _apply_display,
    "add_anyway": _add_anyway,
    "keep_replicas": _keep_replicas,
    "raw_only": _raw_only,
}


def _reread(ctx, item):
    """Read the name again and propose from scratch (what ``prepare`` did), with no conversion."""
    item.chosen_analysis_id = None
    item.decision, item.cause = "pending", ""
    item.display_config_id, item.display_source = None, "none"
    prepare.propose_item(
        item,
        ctx.card_list,
        ctx.codes(),
        ctx.shelfmark,
        item.content_preset or None,
        ctx.hashes,
        ctx.keyed(),
    )
    if item.decision != "aside":
        _run_wide_causes(ctx, item)
        _ask_about_raw(item)
        _settle(item)


def _sync_partner(ctx, item):
    partner = ctx.by_pk.get(str(item.paired_item_id))
    if partner is None:
        return
    ctx.mark(partner)
    retargeted = effective_analysis(partner) != effective_analysis(item)
    partner.chosen_analysis_id = item.chosen_analysis_id
    partner.proposed_analysis_id = item.proposed_analysis_id
    partner.cause, partner.decision = item.cause, item.decision
    if partner.outcome == "csv":
        if retargeted:
            prepare.apply_target(partner, ctx.card(partner))
        if partner.cause != item.cause:
            item.cause = partner.cause
            prepare.settle(item)
            prepare.settle(partner)


@contextlib.contextmanager
def _technique_guard(held):
    """Forget the catalogue snapshot when the call fails after it wrote a technique.

    *held* gets the locked run; the rollback undoes the write but not the
    snapshot file read after it.
    """
    try:
        yield
    except BaseException:
        from manuspectrum.measurement_files import technique

        if held and technique.touched(held[0]):
            technique.drop_snapshot(held[0])
        raise


def _lock(run_id):
    run = MeasurementRun.objects.select_for_update().get(pk=run_id)
    if run.state != "review":
        raise ActionError("run_not_in_review", 409)
    MeasurementRun.objects.filter(pk=run.pk).update(updated_at=timezone.now())
    return run


def clean_code(code):
    return (
        isinstance(code, str)
        and "\x00" not in code
        and 0 < len(code.strip()) <= CODE_MAX_LENGTH
        and not any(c.isspace() for c in code.strip())
    )


def clean_family(family):
    return family == matching.IGNORE or family in FAMILIES


def write_codes(user, mapping):
    """Upsert the user's dictionary entries; returns ``{code: previous family or None}`` for those that changed.

    Codes are unique per user whatever their case; the case first written is kept.
    A concurrent first write of the same code turns into an update.
    """
    before, now = {}, timezone.now()
    for code, family in mapping.items():
        row = MeasurementNameCode.objects.filter(user=user, code__iexact=code).first()
        if row is None:
            if MeasurementNameCode.objects.filter(user=user).count() >= MAX_CODES:
                raise ActionError("too_many_codes", 409)
            try:
                with transaction.atomic():
                    MeasurementNameCode.objects.create(
                        user=user, code=code, family=family, last_used_at=now
                    )
                before[code] = None
                continue
            except IntegrityError:
                row = MeasurementNameCode.objects.filter(
                    user=user, code__iexact=code
                ).first()
        if row.family != family:
            before[row.code] = row.family
        row.family, row.last_used_at = family, now
        row.save(update_fields=["family", "last_used_at"])
    return before


def _validate_codes(ctx, params, skip=frozenset()):
    """Write the codes of *params* and read the waiting files again.

    Returns ``(before, written, mapping)``: every code of *mapping* (those of
    *params* but the *skip* ones) with its family before and the family it
    ended on, changed or not, and *mapping* itself.
    """
    if not isinstance(params, dict) or not params:
        raise ActionError("bad_request")
    mapping = {}
    for code, family in params.items():
        if not clean_code(code):
            raise ActionError("bad_code")
        if not clean_family(family):
            raise ActionError("bad_family")
        if code.strip().casefold() not in skip:
            mapping[code.strip()] = family
    if not mapping:
        raise ActionError("nothing_changed", 422)
    existing = {
        row.code.casefold(): row
        for row in MeasurementNameCode.objects.filter(user=ctx.run.user)
    }
    before, written = {}, {}
    for code, family in mapping.items():
        row = existing.get(code.casefold())
        key = row.code if row is not None else code
        before[key] = row.family if row is not None else None
        written[key] = family
    write_codes(ctx.run.user, mapping)
    ctx.reset_codes()
    for item in ctx.items():
        if (
            item.decision == "pending"
            and item.cause in REREAD_CAUSES
            and not item.chosen_analysis_id
            and not item.paired_item_id
            and item.reason != KEPT_RAW
        ):
            ctx.mark(item)
            _reread(ctx, item)
    return before, written, mapping


def _display_params(params):
    keys = [k for k in ("config_id", "technique", "none") if k in params]
    if len(keys) != 1:
        raise ActionError("bad_request")
    if keys[0] != "config_id":
        return {keys[0]: True}
    try:
        config_id = uuid.UUID(str(params["config_id"]))
    except ValueError:
        raise ActionError("bad_request")
    if not RendererConfig.objects.filter(pk=config_id).exists():
        raise ActionError("unknown_display")
    return {"config_id": config_id}


NO_SELECTION = frozenset({"validate_codes", "technique"})
"""Actions that take no selection of items."""
ANSWERS = frozenset(
    {"validate", "add_anyway", "keep_replicas", "raw_only", "apply_display"}
)
"""Actions that answer a question the file was asked: a replay keeps them to the files still asked the same one."""
PARAM_TEXT_MAX = 64


def _text(value):
    if not isinstance(value, str) or len(value) > PARAM_TEXT_MAX or "\x00" in value:
        raise ActionError("bad_request")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ActionError("bad_request")
    return value


def _clean_params(action, params):
    """The parameters *action* uses, bounded and JSON-safe; other keys are dropped."""
    if not isinstance(params, dict):
        raise ActionError("bad_request")
    if action == "assign":
        if "analysis_id" not in params:
            return {}
        wanted = params["analysis_id"]
        return {"analysis_id": None if wanted is None else _text(wanted)}
    if action == "apply_display":
        found = {}
        for key in ("config_id", "technique", "none"):
            if key in params:
                found[key] = _text(params[key]) if key == "config_id" else True
        return found
    if action == "validate_codes":
        if len(params) > MAX_CODES:
            raise ActionError("bad_request")
        return {_text(code): _text(family) for code, family in params.items()}
    if action == "technique":
        try:
            return {
                key: str(uuid.UUID(str(params.get(key))))
                for key in ("analysis_id", "technique")
            }
        except ValueError:
            raise ActionError("bad_request")
    return {}


def _same_question(action, item, held):
    """Whether *item* is still in the state the decision answered (*held*, the ``before`` of its item)."""
    target = effective_analysis(item)
    wanted = held.get("chosen_analysis_id") or held.get("proposed_analysis_id")
    if held.get("cause") != item.cause or (str(target) if target else None) != (
        str(wanted) if wanted else None
    ):
        return False
    return action != "raw_only" or held.get("outcome") == item.outcome


def _reevaluate(ctx, item, card, old_card):
    """Ask *item* again what a new technique of its Analysis (*card*, was *old_card*) changes.

    The format against the technique: a ``format_vs_technique`` that no longer
    holds is cleared, one that still holds and was answered is asked again, a
    new one is asked whatever the file was answered before (a raw-file question
    excepted). The display that comes from the technique is computed again
    unless the reviewer chose one; a display cause appears on a file waiting
    with no question or already ready, and goes with it.
    """
    family = item.content_preset or None
    mismatch = prepare.format_vs_technique(card, family)
    cause = item.cause
    if item.cause == "format_vs_technique":
        if not mismatch:
            item.cause = ""
        elif item.decision == "ready":
            item.decision = "pending"
    elif (
        mismatch
        and not prepare.format_vs_technique(old_card, family)
        and item.cause not in RAW_QUESTIONS
    ):
        item.cause = "format_vs_technique"
    if item.outcome == "csv" and item.display_source != "chosen":
        config_id, source, display_cause = prepare.display_for(
            card, item.content_preset
        )
        config_id = str(config_id) if config_id else None
        held = str(item.display_config_id) if item.display_config_id else None
        if (config_id, source) != (held, item.display_source):
            item.display_config_id, item.display_source = config_id, source
            if display_cause and (
                item.cause in prepare.SOFT_CAUSES or item.decision == "ready"
            ):
                item.cause = display_cause
            elif not display_cause and item.cause in DISPLAY_CAUSES:
                item.cause = ""
    if item.cause != cause:
        _settle(item)
        if cause == "format_vs_technique" and not item.cause:
            _display_followup(ctx, item)


def _retechnique(ctx, old_card, analysis_id):
    """Re-evaluate every prepared file of the Analysis after its technique changed (a pair through its CSV)."""
    card = ctx.cards.get(analysis_id)
    if card is None:
        return
    for item in sorted(ctx.items(), key=lambda i: str(i.pk)):
        if (
            str(effective_analysis(item)) != analysis_id
            or item.decision == "aside"
            or item.cause in TERMINAL_CAUSES
            or str(item.pk) in ctx.handled
        ):
            continue
        partner = (
            ctx.by_pk.get(str(item.paired_item_id)) if item.paired_item_id else None
        )
        if partner is not None and _is_raw_of_pair(item):
            item, partner = partner, item
        ctx.mark(item)
        ctx.handled.add(str(item.pk))
        if partner is not None:
            ctx.mark(partner)
            ctx.handled.add(str(partner.pk))
        _reevaluate(ctx, item, card, old_card)
        if partner is not None:
            _sync_partner(ctx, item)


def _change_technique(run, params):
    """Change the technique of the Analysis of *params*; returns ``(ctx, record)``.

    *ctx* holds the files marked for the re-evaluation, read against the
    catalogue snapshot built again after the write.
    """
    from manuspectrum.measurement_files import technique

    analysis_id = params["analysis_id"]
    old_card = Context(run).cards.get(analysis_id)
    if old_card is None:
        raise ActionError("unknown_analysis", 409)
    record = technique.change(run, analysis_id, params["technique"])
    technique.drop_snapshot(run)
    ctx = Context(run)
    _retechnique(ctx, old_card, analysis_id)
    return ctx, record


def _run_action(
    run, action, item_ids, params, skip_codes=frozenset(), old=None, asked=None
):
    """Run *action* on *item_ids* of *run*, whose row the caller holds locked; save what changed.

    Returns ``(entry, changed, skipped)``: *entry* is the ``before`` of the
    decision (``items``, ``codes``, ``codes_written``, ``params``,
    ``selected``), *changed* the number of items changed, *skipped* the items
    an action did not apply to. Raises ``ActionError``, saving nothing, for a
    refused request or ``nothing_changed``. ``validate_codes`` leaves the codes
    of *skip_codes* (lower case) out and records the ones it wrote.

    *old* is given for a replay, the ``items`` of the decision's earlier
    ``before``: a file already written is skipped, and an answer
    (``ANSWERS``) only goes to a file that the decision had changed and whose
    cause and Analysis are the ones it answered; the ids skipped although the
    decision had changed them are added to *asked*.
    """
    skipped = []
    before_codes, written_codes = {}, {}
    codes_changed = False
    selected = record = None
    params = _clean_params(action, params)
    if action == "validate_codes":
        ctx = Context(run)
        before_codes, written_codes, params = _validate_codes(ctx, params, skip_codes)
        codes_changed = any(before_codes[c] != written_codes[c] for c in before_codes)
    elif action == "technique":
        ctx, record = _change_technique(run, params)
    else:
        if not isinstance(item_ids, list) or not item_ids:
            raise ActionError("bad_request")
        if not all(as_uuid(i) is not None for i in item_ids):
            raise ActionError("bad_request")
        wanted = {str(uuid.UUID(str(i))) for i in item_ids}
        selected = sorted(wanted)
        found = list(
            MeasurementItem.objects.select_for_update().filter(run=run, pk__in=wanted)
        )
        if {str(i.pk) for i in found} != wanted:
            raise ActionError("unknown_item", 404)
        if old is None:
            if any(i.state == "written" for i in found):
                raise ActionError("written", 409)
        else:
            for item in found:
                if item.state == "written":
                    skipped.append({"id": str(item.pk), "reason": "written"})
            found = [i for i in found if i.state != "written"]
        recorded = params
        if action == "apply_display":
            params = _display_params(params)
        ctx = Context(run, found)
        for item in sorted(found, key=lambda i: str(i.pk)):
            item_id = str(item.pk)
            if item_id in ctx.handled:
                continue
            if item.state != "prepared":
                skipped.append({"id": item_id, "reason": "not_prepared"})
                continue
            if old is not None and action in ANSWERS:
                held = old.get(item_id)
                if held is None or not _same_question(action, item, held):
                    skipped.append({"id": item_id, "reason": "asked_again"})
                    if held is not None and asked is not None:
                        asked.append(item_id)
                    continue
            if item.cause in TERMINAL_CAUSES and not (
                keepable(item) and action == "assign" and params.get("analysis_id")
            ):
                skipped.append({"id": item_id, "reason": "settled"})
                continue
            target = effective_analysis(item)
            if (
                target
                and action not in ("assign", "set_aside", "restore_proposal")
                and str(target) not in ctx.cards
            ):
                skipped.append({"id": item_id, "reason": "no_analysis"})
                continue
            ctx.mark(item)
            try:
                HANDLERS[action](ctx, item, params)
            except Skip as skip:
                skipped.append({"id": item_id, "reason": skip.reason})
                continue
            if _snapshot(item) == ctx.originals[item_id]:
                skipped.append({"id": item_id, "reason": "unchanged"})
            elif item.paired_item_id:
                _sync_partner(ctx, item)
        params = recorded
    _ask_unasked(ctx)
    changed = ctx.changed()
    if not changed and not codes_changed and record is None:
        raise ActionError("nothing_changed", 422)
    for _, item in changed:
        item.save(update_fields=list(FIELDS))
    entry = {"items": {pk: ctx.originals[pk] for pk, _ in changed}, "params": params}
    if selected is not None:
        entry["selected"] = selected
    if before_codes:
        entry["codes"] = before_codes
        entry["codes_written"] = written_codes
    if record is not None:
        entry["technique"] = record
    return entry, len(changed), skipped


def apply_action(run_id, action, item_ids, params, *, cause=None, all_pending=False):
    """Run *action* on a selection of a run in ``review``; returns ``{"changed", "skipped", "decision"}``.

    The selection is *item_ids*, or, chosen under the run lock so a decision
    taken elsewhere meanwhile is not redone, the ``prepared`` + ``pending``
    items of *cause* (*action* must be one the cause offers), or every one of
    them with *all_pending* (``set_aside`` only); the ids chosen are recorded
    in the decision (``selected``). An empty selection is ``nothing_changed``.
    Raises ``ActionError`` for a refused request. The call is one transaction.
    ``validate_codes`` takes no selection (it re-reads every pending item the
    dictionary can unblock) and takes ``{code: family|ignore}`` as *params*;
    the other actions take their parameters from *params*.
    """
    if action not in ACTIONS:
        raise ActionError("bad_action")
    if not isinstance(params, dict):
        raise ActionError("bad_request")
    if cause is not None:
        if item_ids is not None or all_pending or not isinstance(cause, str):
            raise ActionError("bad_request")
        if cause not in CAUSE_ACTIONS or action not in CAUSE_ACTIONS[cause]:
            raise ActionError("bad_action")
    elif all_pending:
        if item_ids is not None:
            raise ActionError("bad_request")
        if action != "set_aside":
            raise ActionError("bad_action")
    if action in NO_SELECTION and (cause is not None or all_pending or item_ids):
        raise ActionError("bad_request")
    held = []
    with _technique_guard(held), transaction.atomic():
        run = _lock(run_id)
        held.append(run)
        if cause is not None or all_pending:
            pending = run.items.filter(state="prepared", decision="pending")
            if cause is not None:
                pending = pending.filter(cause=cause)
            item_ids = [str(pk) for pk in pending.values_list("pk", flat=True)]
            if not item_ids:
                raise ActionError("nothing_changed", 422)
        entry, changed, skipped = _run_action(run, action, item_ids, params)
        decision = MeasurementDecision.objects.create(
            run=run, action=action, before=entry
        )
    return {"changed": changed, "skipped": skipped, "decision": decision}


def _restore_code(run, code, family, wrote):
    """Put a dictionary entry back; returns True when it was left alone because it changed elsewhere.

    The entry is restored only while it holds the family the decision ended it
    on; a missing entry or another family means someone else changed it.
    """
    rows = MeasurementNameCode.objects.filter(user=run.user, code__iexact=code)
    if wrote is not None and code in wrote:
        if not rows.exists() or rows.exclude(family=wrote[code]).exists():
            return True
    if family is None:
        rows.delete()
    else:
        rows.update(family=family)
    return False


def _undo_span(run, span):
    """Put back what the decisions of *span* (newest first) changed, as of before the oldest one.

    Each item goes back to its ``before`` in the earliest decision that holds
    it; the dictionary is restored newest first. Returns the codes (lower case)
    that were left alone because they changed elsewhere. A code is judged once,
    on the newest decision of the span that holds it: left alone there, the older
    decisions do not touch it; restored there, an older mismatch changes nothing.
    """
    values = {}
    for decision in reversed(span):
        for item_id, held in decision.before.get("items", {}).items():
            values.setdefault(item_id, held)
    items = list(MeasurementItem.objects.filter(run=run, pk__in=values))
    for item in items:
        for field, value in values[str(item.pk)].items():
            setattr(item, field, value)
    MeasurementItem.objects.bulk_update(items, list(FIELDS))
    elsewhere, judged = set(), {}
    for decision in span:
        wrote = decision.before.get("codes_written")
        for code, family in decision.before.get("codes", {}).items():
            key = code.casefold()
            if judged.get(key):
                continue
            if _restore_code(run, code, family, wrote):
                if key not in judged:
                    elsewhere.add(key)
                judged[key] = True
            else:
                judged.setdefault(key, False)
    return elsewhere


def _journal(run, last):
    """The run's decisions, newest first; refuses an empty log or a newest one other than *last*."""
    rows = list(run.decisions.all())
    if not rows:
        raise ActionError("nothing_to_undo", 409)
    if last is not None and last != rows[0].pk:
        raise ActionError("journal_changed", 409)
    return rows


def _kept(rows):
    """How many of *rows* (newest first) may be undone: those after the newest ``technique`` decision."""
    return next((i for i, d in enumerate(rows) if d.action == "technique"), len(rows))


def _refuse_written(run, span):
    ids = {i for d in span for i in d.before.get("items", {})}
    if MeasurementItem.objects.filter(run=run, pk__in=ids, state="written").exists():
        raise ActionError("written", 409)


def undo_decisions(run_id, everything=False, last=None):
    """Put back what the newest decision, or with *everything* all of them, changed; returns ``(action, count)``.

    One transaction under the run lock. *action* is the one of the last
    decision undone (the oldest, for all). *last* is the id of the newest
    decision the caller saw: another one makes it ``journal_changed`` (409)
    with nothing undone. An item already written makes it ``written`` (409).
    """
    held = []
    with _technique_guard(held), transaction.atomic():
        run = _lock(run_id)
        held.append(run)
        rows = _journal(run, last)
        chosen = rows[: _kept(rows)] if everything else rows[: min(1, _kept(rows))]
        if not chosen:
            raise ActionError("technique_kept", 409)
        _refuse_written(run, chosen)
        _undo_span(run, chosen)
        MeasurementDecision.objects.filter(pk__in=[d.pk for d in chosen]).delete()
    return chosen[-1].action, len(chosen)


def _replayable(decision):
    before = decision.before
    return "params" in before and (
        decision.action in NO_SELECTION or "selected" in before
    )


def remove_decision(run_id, decision_id, last=None):
    """Remove one decision; returns ``(action, count, dropped, asked_again)``.

    One transaction under the run lock. Every decision from the newest down to
    the one removed is undone (``before`` put back exactly), then the later
    ones are run again, oldest first, on the restored state, through
    ``_run_action`` with the ``params`` and ``selected`` they recorded. A later
    decision keeps its journal id and date and gets a new ``before``; one that
    changes nothing or is refused (``ActionError``) is deleted and counted in
    *dropped*. A dictionary entry changed elsewhere since is left alone by the
    undo and the replay. *count* is the number of rows deleted, the removed one
    included, *asked_again* the number of files a replayed answer no longer
    applies to. Refusals as for ``undo_decisions``, plus ``unknown_decision`` (404)
    ``old_decision`` (409: a later decision recorded nothing to run it again) and
    ``cannot_replay`` (409: a later decision is refused when run again).
    """
    held = []
    with _technique_guard(held), transaction.atomic():
        run = _lock(run_id)
        held.append(run)
        rows = _journal(run, last)
        ids = [d.pk for d in rows]
        if decision_id not in ids:
            raise ActionError("unknown_decision", 404)
        index = ids.index(decision_id)
        if index >= _kept(rows):
            raise ActionError("technique_kept", 409)
        target, later = rows[index], rows[:index]
        if not all(_replayable(d) for d in later):
            raise ActionError("old_decision", 409)
        _refuse_written(run, rows[: index + 1])
        elsewhere = _undo_span(run, rows[: index + 1])
        target.delete()
        dropped, asked = [], []
        for decision in reversed(later):
            try:
                with transaction.atomic():
                    entry, _, _ = _run_action(
                        run,
                        decision.action,
                        decision.before.get("selected"),
                        decision.before["params"],
                        elsewhere,
                        decision.before.get("items", {}),
                        asked,
                    )
            except ActionError as refused:
                if refused.reason != "nothing_changed":
                    raise ActionError("cannot_replay", 409)
                dropped.append(decision.pk)
                continue
            decision.before = entry
            decision.save(update_fields=["before"])
        MeasurementDecision.objects.filter(pk__in=dropped).delete()
    pending = MeasurementItem.objects.filter(
        run_id=run_id, pk__in=set(asked), decision="pending"
    ).count()
    return target.action, 1 + len(dropped), len(dropped), pending


LIST_LIMIT = 100
LIST_NAMES = 3


def _technique_line(record, cards, language):
    """``{analysis, before, after}`` of a ``technique`` decision, the labels in *language* (else any)."""

    def label(texts):
        return texts.get(language) or next(iter(texts.values()), "")

    return {
        "analysis": cards.get(record["analysis_id"], ""),
        "before": label(record["labels"]["before"]),
        "after": label(record["labels"]["after"]),
    }


def list_decisions(run):
    """``{"decisions", "total"}``: the newest ``LIST_LIMIT`` decisions of *run*, newest first.

    Each is ``{id, action, items, codes, names, analysis, created_at,
    removable}``, and ``technique`` for a ``technique`` decision only.
    ``removable`` is false for the newest ``technique`` decision and every one
    before it (``_kept``):
    ``names`` the first ``LIST_NAMES`` source names of its items (name order),
    ``analysis`` the label of the Analysis an ``assign`` led to when it is the
    same for every item it touched and the items were not set aside, else
    ``None``; ``technique`` is ``{analysis, before, after}``.

    The journal keeps only the ``before`` of each item, so the state
    after a decision is found walking from the newest one: start from the
    items as they are, then take each decision's ``before``. Labels come from
    the run's catalogue snapshot. The number of queries does not depend on the
    number of decisions.
    """
    rows = list(run.decisions.all()[:LIST_LIMIT])
    total = len(rows) if len(rows) < LIST_LIMIT else run.decisions.count()
    ids = {i for d in rows for i in d.before.get("items", {})}
    items = {
        str(pk): (name, chosen, decision)
        for pk, name, chosen, decision in MeasurementItem.objects.filter(
            run=run, pk__in=ids
        ).values_list("pk", "source_name", "chosen_analysis_id", "decision")
    }
    cards = {}
    if any(d.action in ("assign", "technique") for d in rows):
        cards = {c.id: c.name for c in prepare.load_snapshot(run)[0]}
    state = {pk: (chosen, decision) for pk, (_, chosen, decision) in items.items()}
    out = []
    kept = _kept(rows)
    for index, decision in enumerate(rows):
        before = decision.before.get("items", {})
        known = [pk for pk in before if pk in items]
        analysis = None
        if decision.action == "assign":
            targets = {
                str(state[pk][0]) if state[pk][0] and state[pk][1] != "aside" else None
                for pk in known
            }
            if len(targets) == 1:
                analysis = cards.get(next(iter(targets)))
        for pk in known:
            old = before[pk]
            state[pk] = (old.get("chosen_analysis_id"), old.get("decision"))
        names = sorted(((items[pk][0], pk) for pk in known))[:LIST_NAMES]
        row = {
            "id": decision.pk,
            "action": decision.action,
            "items": len(before),
            "codes": len(decision.before.get("codes", {})),
            "names": [name for name, _ in names],
            "analysis": analysis,
            "created_at": decision.created_at.isoformat(),
            "removable": index < kept,
        }
        if "technique" in decision.before:
            row["technique"] = _technique_line(
                decision.before["technique"], cards, run.language
            )
        out.append(row)
    return {"decisions": out, "total": total}
