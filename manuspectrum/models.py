import re
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from arches.app.models.models import ResourceInstance
from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import JSONField
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from manuspectrum.constants.analysis_batches import (
    NATURES,
    ROW_KINDS,
    ROW_ORIGINS,
    ROW_STATES,
    SETTING_KINDS,
)
from manuspectrum.constants.measurement_files import (
    ITEM_DECISIONS,
    ITEM_DISPLAY_SOURCES,
    ITEM_ORIGINS,
    ITEM_OUTCOMES,
    ITEM_STATES,
    RUN_KINDS,
    RUN_STATES,
)


class RendererConfig(models.Model):
    """
    Arches for Science
    GPL-3.0 license
    https://github.com/archesproject/arches-for-science
    """

    configid = models.UUIDField(primary_key=True, unique=True)
    rendererid = models.UUIDField()
    name = models.TextField(blank=False, null=False)
    description = models.TextField(blank=True, null=True)
    config = JSONField(default=dict)

    class Meta:
        managed = True
        db_table = "renderer_config"

    def __init__(self, *args, **kwargs):
        super(RendererConfig, self).__init__(*args, **kwargs)
        if not self.configid:
            self.configid = uuid.uuid4()


class Embargo(models.Model):
    """The end date of one restricted resource (PP-4).

    The restriction itself stays Arches': this row never decides who reads a
    resource, ``user_can_read_resource`` does. It carries what Arches has no
    place for, the end date and the audit of its changes, and is edited by
    administrators in the Django admin.

    A restriction detected by the daily pass is dated ``EMBARGO_MAX_MONTHS``
    after its detection day. ``ends_on`` empty means the restriction has no end
    and is never lifted automatically: an exception only a superuser records.
    The end may not be later than ``EMBARGO_MAX_MONTHS`` after the day the
    record was created, unless a superuser sets it, nor closer than the final
    notice stage (``min(EMBARGO_NOTICE_DAYS)`` days) from today, for anyone.
    The daily pass moves an end that would come without its final notice to
    that many days from today (``accounts.embargo.redate_unwarned``), even past
    ``EMBARGO_MAX_MONTHS``.
    """

    ACTIVE = "active"
    LIFTED = "lifted"
    RELEASED = "released"
    STATES = (
        (ACTIVE, _("Active")),
        (LIFTED, _("Lifted")),
        (RELEASED, _("Released by hand")),
    )

    resourceinstance = models.OneToOneField(
        ResourceInstance,
        on_delete=models.CASCADE,
        related_name="embargo",
        verbose_name=_("Resource"),
    )
    ends_on = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Ends on"),
        help_text=_(
            "Last day of the restriction. Empty: the restriction has no end "
            "and is never lifted automatically."
        ),
    )
    state = models.CharField(
        max_length=16, choices=STATES, default=ACTIVE, verbose_name=_("State")
    )
    set_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Restriction set by"),
    )
    created = models.DateTimeField(auto_now_add=True, verbose_name=_("Recorded on"))
    notices_sent = models.JSONField(
        default=list, blank=True, verbose_name=_("Notices sent")
    )

    class Meta:
        db_table = "ms_embargo"
        verbose_name = _("restriction")
        verbose_name_plural = _("restrictions")

    def __str__(self):
        return str(self.resourceinstance_id)

    @property
    def start(self):
        """The day the embargo began: its record's creation day in Paris.

        The same local day as the detection date the pass adds the maximum
        duration to, whatever the server's time zone.
        """
        from manuspectrum.accounts.embargo import aware, local_today

        return local_today(aware(self.created)) if self.created else date.today()

    def latest_allowed_end(self):
        return self.start + relativedelta(months=settings.EMBARGO_MAX_MONTHS)

    def validate_end(self, ends_on, *, superuser=False, today=None):
        """Raise ``ValidationError`` unless *ends_on* is an acceptable end date.

        Empty is accepted (no end; the admin form leaves that to a superuser). A
        date must be at least the final notice stage (``min(EMBARGO_NOTICE_DAYS)``
        days) after *today*, for everyone: every lift follows its final notice
        by that much. Beyond the maximum duration only a superuser may set it.
        """
        if ends_on is None:
            return
        today = today or date.today()
        lead = min(settings.EMBARGO_NOTICE_DAYS, default=1)
        if ends_on < today + timedelta(days=lead):
            raise ValidationError(
                _(
                    "The end date must be at least %(days)d days after today: the "
                    "final notice is sent that many days before the restriction is "
                    "lifted."
                ),
                params={"days": lead},
            )
        latest = self.latest_allowed_end()
        if not superuser and ends_on > latest:
            raise ValidationError(
                _(
                    "The end date is more than %(months)d months after the start "
                    "of the restriction (latest allowed: %(latest)s). Only a "
                    "superuser can set a later date."
                ),
                params={
                    "months": settings.EMBARGO_MAX_MONTHS,
                    "latest": latest.isoformat(),
                },
            )

    def change_end(self, ends_on, by):
        """Set the end date, record who changed it, and restart the notices.

        Saves the row and writes the ``EmbargoEvent`` in one transaction, under
        a row lock so a lift cannot run in between; does nothing when the date
        is unchanged. Raises ``ValidationError`` unless the embargo is active.
        """
        with transaction.atomic():
            locked = Embargo.objects.select_for_update().get(pk=self.pk)
            if locked.state != self.ACTIVE:
                raise ValidationError(
                    _("Only an active restriction can change its end date.")
                )
            old = locked.ends_on
            if ends_on == old:
                return None
            if old is None:
                kind = EmbargoEvent.DATED
            elif ends_on is None:
                kind = EmbargoEvent.UNDATED
            elif ends_on > old:
                kind = EmbargoEvent.EXTENDED
            else:
                kind = EmbargoEvent.SHORTENED
            self.state = locked.state
            self.ends_on = ends_on
            self.notices_sent = []
            self.save(update_fields=["ends_on", "notices_sent"])
            return EmbargoEvent.objects.create(
                embargo=self, kind=kind, by=by, from_date=old, to_date=ends_on
            )


class EmbargoEvent(models.Model):
    """What happened to an embargo: who, when, and the dates before and after."""

    DETECTED = "detected"
    DATED = "dated"
    EXTENDED = "extended"
    SHORTENED = "shortened"
    UNDATED = "undated"
    NOTICED = "noticed"
    LIFTED = "lifted"
    RELEASED = "released"
    LIFT_INCOMPLETE = "lift_incomplete"
    KINDS = (
        (DETECTED, _("Restriction detected")),
        (DATED, _("End date set")),
        (EXTENDED, _("Extended")),
        (SHORTENED, _("Shortened")),
        (UNDATED, _("End date removed")),
        (NOTICED, _("Notice sent")),
        (LIFTED, _("Lifted")),
        (RELEASED, _("Released by hand")),
        (LIFT_INCOMPLETE, _("Lift incomplete")),
    )

    embargo = models.ForeignKey(
        Embargo, on_delete=models.CASCADE, related_name="events"
    )
    kind = models.CharField(max_length=16, choices=KINDS, verbose_name=_("Event"))
    by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("By"),
    )
    at = models.DateTimeField(auto_now_add=True, verbose_name=_("When"))
    from_date = models.DateField(null=True, blank=True, verbose_name=_("Old end"))
    to_date = models.DateField(null=True, blank=True, verbose_name=_("New end"))

    class Meta:
        db_table = "ms_embargo_event"
        ordering = ("at", "pk")
        verbose_name = _("restriction event")
        verbose_name_plural = _("restriction events")


class WorkflowCleanup(models.Model):
    """Ledger of one abandoned workflow run: noticed, then cleaned.

    ``workflowid`` has no foreign key: Arches deletes the history row when the
    run is cleaned. No user is stored; recipients are read at notice time.
    """

    workflowid = models.UUIDField(unique=True, verbose_name=_("Workflow run"))
    workflowname = models.CharField(max_length=255, verbose_name=_("Workflow"))
    last_activity = models.DateTimeField(verbose_name=_("Last activity"))
    notices_sent = models.JSONField(
        default=list, blank=True, verbose_name=_("Notices sent")
    )
    cleaned_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_("Cleaned on")
    )
    cleanup_transaction_id = models.UUIDField(
        null=True, blank=True, default=None, verbose_name=_("Cleanup transaction")
    )
    deleted_count = models.PositiveIntegerField(
        default=0, verbose_name=_("Resources deleted")
    )
    kept_count = models.PositiveIntegerField(
        default=0, verbose_name=_("Resources kept")
    )

    class Meta:
        db_table = "ms_workflow_cleanup"
        ordering = ("-last_activity",)
        verbose_name = _("workflow cleanup")
        verbose_name_plural = _("workflow cleanups")

    def __str__(self):
        return f"{self.workflowname} {self.workflowid}"


class TermsAcceptance(models.Model):
    """One user's acceptance of one version of the terms of use.

    ``version`` is ``accounts.terms.TERMS_VERSION`` at the time of acceptance.
    Rows are written by the activation page and the re-acceptance page, and
    only read in the admin.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="terms_acceptances",
    )
    version = models.CharField(max_length=32)
    accepted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "version"], name="termsacceptance_user_version_uniq"
            )
        ]
        ordering = ["-accepted_at"]
        verbose_name = _("terms acceptance")
        verbose_name_plural = _("terms acceptances")

    def __str__(self):
        return f"{self.user_id} {self.version}"


class AccountRetention(models.Model):
    """Ledger of one account's retention: noticed, then anonymised.

    ``user_id`` has no foreign key and nothing personal is stored: the row
    outlives the anonymisation and says only that it happened, and on which day.
    ``noticed_for`` is the day of the account's last activity when the notice
    went; a later activity makes the notice void. ``listed_on`` marks a
    superuser already reported to the administrators for a human decision.
    """

    user_id = models.IntegerField(unique=True, verbose_name=_("User"))
    noticed_on = models.DateField(null=True, blank=True, verbose_name=_("Notice sent"))
    noticed_for = models.DateField(
        null=True, blank=True, verbose_name=_("Last activity at the notice")
    )
    listed_on = models.DateField(
        null=True, blank=True, verbose_name=_("Reported to the administrators")
    )
    anonymised_on = models.DateField(
        null=True, blank=True, verbose_name=_("Anonymised on")
    )

    class Meta:
        db_table = "ms_account_retention"
        ordering = ("-pk",)
        verbose_name = _("account retention")
        verbose_name_plural = _("account retentions")

    def __str__(self):
        return f"{self.user_id}"


REMINDER_TOKEN = re.compile(r"^(\d+)([dhm])$")
REMINDER_UNITS = {"d": 86400, "h": 3600, "m": 60}
REMINDER_MAX_SECONDS = 90 * 86400


def parse_reminders(text):
    """Seconds of a reminder list (``"7d 1d 1h 10m"``), largest first, no duplicate.

    Tokens are separated by spaces or commas. Raises ``ValueError`` on a token
    that is not a positive count of days, hours or minutes.
    """
    seconds = set()
    for token in re.split(r"[\s,]+", (text or "").strip().lower()):
        if not token:
            continue
        match = REMINDER_TOKEN.match(token)
        if not match or int(match[1]) == 0:
            raise ValueError(token)
        seconds.add(int(match[1]) * REMINDER_UNITS[match[2]])
    return sorted(seconds, reverse=True)


def format_reminders(seconds):
    """The canonical text of a reminder list: the largest unit that divides evenly."""
    parts = []
    for value in seconds:
        for unit in ("d", "h", "m"):
            if value % REMINDER_UNITS[unit] == 0:
                parts.append(f"{value // REMINDER_UNITS[unit]}{unit}")
                break
    return " ".join(parts)


def site_now():
    """Now as a naive datetime in site time, as the announcement columns store it."""
    return datetime.now(ZoneInfo(settings.SITE_NOTICE_TIME_ZONE)).replace(tzinfo=None)


class SiteNotice(models.Model):
    """An announcement shown as a banner on every page of the site.

    ``starts_at`` and ``ends_at`` are typed as Paris time
    (``settings.SITE_NOTICE_TIME_ZONE``): the project runs with ``USE_TZ``
    off, so they are stored naive. ``display`` says what they mean: for an
    ``event`` they are the event itself, ``reminders`` are durations before
    the start (the first is when the banner first appears) and the banner is
    marked in progress during the event; for ``once`` they bound the period
    the banner is shown, reminders are ignored and a visitor who closes it
    does not see it again. Either way a close lasts until the announcement is
    edited or ends.
    """

    INFO, MAINTENANCE, IMPORTANT = "info", "maintenance", "important"
    KINDS = [
        (INFO, _("Information")),
        (MAINTENANCE, _("Maintenance")),
        (IMPORTANT, _("Important")),
    ]

    EVENT, ONCE = "event", "once"
    DISPLAYS = [
        (EVENT, _("Event with reminders")),
        (ONCE, _("Shown once until a date")),
    ]

    kind = models.CharField(
        max_length=12, choices=KINDS, default=MAINTENANCE, verbose_name=_("Kind")
    )
    display = models.CharField(
        max_length=8,
        choices=DISPLAYS,
        default=EVENT,
        verbose_name=_("Display"),
        help_text=_(
            "Event with reminders: the dates are those of an event; the banner "
            "appears at each reminder before the start and is marked in "
            "progress during the event. Shown once: the banner is shown from "
            "the start date until the end date, and a visitor who closes it "
            "does not see it again."
        ),
    )
    text_en = models.CharField(max_length=300, verbose_name=_("Text (English)"))
    text_fr = models.CharField(max_length=300, verbose_name=_("Text (French)"))
    link_url = models.URLField(
        blank=True,
        verbose_name=_("Details link"),
        help_text=_("Optional page with more details."),
    )
    link_label_en = models.CharField(
        max_length=80, blank=True, verbose_name=_("Link label (English)")
    )
    link_label_fr = models.CharField(
        max_length=80, blank=True, verbose_name=_("Link label (French)")
    )
    starts_at = models.DateTimeField(
        verbose_name=_("Start"),
        help_text=_(
            "Paris time. Event: when the event starts. Shown once: when the "
            "banner starts to show."
        ),
    )
    ends_at = models.DateTimeField(
        verbose_name=_("End"),
        help_text=_(
            "Paris time. Event: when the event ends. Shown once: when the "
            "banner disappears. The announcement is gone at this time; to "
            "withdraw it earlier, move this date or delete the announcement."
        ),
    )
    reminders = models.CharField(
        max_length=120,
        blank=True,
        default="7d 1d 1h 10m",
        verbose_name=_("Reminders"),
        help_text=_(
            "Event only. Durations before the start, largest first: the first "
            "one is when the banner first appears; each following one shows it "
            "again after a visitor dismissed it. Units: d, h, m. Saving the "
            "announcement shows it again to everyone who dismissed it."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ms_site_notice"
        ordering = ("starts_at",)
        verbose_name = _("site announcement")
        verbose_name_plural = _("site announcements")

    def __str__(self):
        return self.text_en[:60]

    def reminder_seconds(self):
        if self.display == self.ONCE:
            return []
        try:
            return parse_reminders(self.reminders)
        except ValueError:
            return []

    @property
    def version(self):
        """Seconds since the epoch of the last save: a new save is a new version."""
        stamp = self.updated_at or self.created_at or timezone.now()
        return int(stamp.replace(tzinfo=timezone.get_default_timezone()).timestamp())

    def clean(self):
        errors = {}
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            errors["ends_at"] = _("The end must be after the start.")
        if self.display == self.EVENT:
            try:
                seconds = parse_reminders(self.reminders)
            except ValueError as error:
                errors["reminders"] = _(
                    "%(token)s is not a duration: write a number followed by d, h or m."
                ) % {"token": error}
            else:
                if not seconds:
                    errors["reminders"] = _("Give at least one reminder.")
                elif seconds[0] > REMINDER_MAX_SECONDS:
                    errors["reminders"] = _("A reminder cannot exceed 90 days.")
                else:
                    self.reminders = format_reminders(seconds)
        if self.link_url:
            for field in ("link_label_en", "link_label_fr"):
                if not getattr(self, field):
                    errors[field] = _("Give the link label in both languages.")
        if errors:
            raise ValidationError(errors)


def _choices(values):
    return [(value, value) for value in values]


class MeasurementRun(models.Model):
    """One batch of a Document (the workflow id): measurement files or new analyses.

    ``kind`` names the workflow; ``options`` holds the settings of a kind that
    needs them (empty for ``files``).
    """

    id = models.UUIDField(primary_key=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="measurement_runs",
    )
    document_id = models.UUIDField()
    project_id = models.UUIDField(null=True, blank=True)
    language = models.CharField(max_length=8)
    kind = models.CharField(max_length=16, choices=_choices(RUN_KINDS), default="files")
    options = models.JSONField(default=dict, blank=True)
    transaction_id = models.UUIDField(default=uuid.uuid4, unique=True)
    undo_transaction_id = models.UUIDField(null=True, blank=True, unique=True)
    state = models.CharField(
        max_length=16, choices=_choices(RUN_STATES), default="collecting"
    )
    stop_requested = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ms_measurement_run"


class AnalysisRow(models.Model):
    """One measurement of an analyses batch, to create or to complete.

    ``cells`` maps a field to ``{"value", "degree", "source", "conflict",
    "claims"}``; ``anchors`` name what the row was built from (``item:<id>``,
    ``analysis:<id>``, ``typed:<id>``, ``item:<id>#line:<n>``), so a rebuild
    finds the row again whatever its key; ``written`` records what the writer
    created.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    run = models.ForeignKey(
        MeasurementRun, on_delete=models.CASCADE, related_name="rows"
    )
    position = models.PositiveIntegerField()
    kind = models.CharField(max_length=16, choices=_choices(ROW_KINDS), default="point")
    key = models.CharField(max_length=96)
    origin = models.CharField(max_length=16, choices=_choices(ROW_ORIGINS))
    analysis_id = models.UUIDField(null=True, blank=True)
    anchors = models.JSONField(default=list, blank=True)
    cells = models.JSONField(default=dict, blank=True)
    state = models.CharField(
        max_length=16, choices=_choices(ROW_STATES), default="draft"
    )
    written = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ms_analysis_row"
        constraints = [
            models.UniqueConstraint(
                fields=["run", "key"], name="ms_analysis_row_run_key_uniq"
            )
        ]
        indexes = [
            models.Index(fields=["run", "position"], name="ms_analysis_row_run_pos_idx")
        ]


class AnalysisSetting(models.Model):
    """A choice a user made once (column meaning, word, source priority)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="analysis_settings",
    )
    kind = models.CharField(max_length=16, choices=_choices(SETTING_KINDS))
    key = models.CharField(max_length=200)
    value = models.JSONField()
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ms_analysis_setting"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "kind", "key"], name="ms_analysis_setting_uniq"
            )
        ]


class MeasurementItem(models.Model):
    """One file of a run: its facts, proposal, decision and what was written."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    run = models.ForeignKey(
        MeasurementRun, on_delete=models.CASCADE, related_name="items"
    )
    origin = models.CharField(max_length=8, choices=_choices(ITEM_ORIGINS))
    source_name = models.CharField(max_length=200)
    relative_dir = models.CharField(max_length=400, blank=True)
    sha256 = models.CharField(max_length=64)
    size = models.BigIntegerField()
    staged_name = models.CharField(max_length=255, blank=True)
    source_file_id = models.UUIDField(null=True, blank=True)
    source_analysis_id = models.UUIDField(null=True, blank=True)
    detected_format = models.CharField(max_length=32, blank=True)
    outcome = models.CharField(
        max_length=16, choices=_choices(ITEM_OUTCOMES), default="pending"
    )
    reason = models.CharField(max_length=32, blank=True)
    content_preset = models.CharField(max_length=32, blank=True)
    facts = models.JSONField(default=list, blank=True)
    warnings = models.JSONField(default=list, blank=True)
    tokens = models.JSONField(default=list, blank=True)
    proposed_analysis_id = models.UUIDField(null=True, blank=True)
    chosen_analysis_id = models.UUIDField(null=True, blank=True)
    cause = models.CharField(max_length=32, blank=True)
    decision = models.CharField(
        max_length=8, choices=_choices(ITEM_DECISIONS), default="pending"
    )
    display_config_id = models.UUIDField(null=True, blank=True)
    display_source = models.CharField(
        max_length=16, choices=_choices(ITEM_DISPLAY_SOURCES), default="none"
    )
    nature = models.CharField(
        max_length=16, choices=_choices(NATURES), default="measure"
    )
    row = models.ForeignKey(
        AnalysisRow,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="files",
    )
    paired_item = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    state = models.CharField(
        max_length=16, choices=_choices(ITEM_STATES), default="queued"
    )
    claimed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    touched_at = models.DateTimeField(null=True, blank=True)
    written = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=32, blank=True)

    class Meta:
        db_table = "ms_measurement_item"
        constraints = [
            models.UniqueConstraint(
                fields=["run", "sha256"],
                condition=models.Q(origin="upload"),
                name="ms_measurement_item_run_sha_uniq",
            ),
            models.UniqueConstraint(
                fields=["run", "source_file_id"],
                condition=models.Q(origin="stored"),
                name="ms_measurement_item_run_file_uniq",
            ),
        ]


class MeasurementDecision(models.Model):
    """Undo journal of the reviewer's bulk actions: the fields each changed."""

    run = models.ForeignKey(
        MeasurementRun, on_delete=models.CASCADE, related_name="decisions"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=32)
    before = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "ms_measurement_decision"
        ordering = ["-created_at", "-id"]


class MeasurementNameCode(models.Model):
    """A file-name code a user taught the matcher (technique family or `ignore`)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="measurement_name_codes",
    )
    code = models.CharField(max_length=32)
    family = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "ms_measurement_name_code"
        constraints = [
            models.UniqueConstraint(
                Lower("code"), "user", name="ms_measurement_code_user_code_uniq"
            )
        ]
