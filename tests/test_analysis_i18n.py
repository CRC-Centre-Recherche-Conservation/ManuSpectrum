"""Guard for the wording of the analysis-campaign vocabularies.

Every closed vocabulary has a label table keyed by exactly its values, every
reason code the analyses server emits is labelled in an analyses or a
measurement table, and every label has a French translation of its own.
"""

import ast
import re
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.utils import translation
from django.utils.functional import Promise
from django.utils.translation import gettext
from django.utils.translation.template import templatize

from manuspectrum.analysis_batches import closeups, plan, undo, writer
from manuspectrum.constants import analysis_batches as vocab
from manuspectrum.constants import measurement_files as measurement

APP = Path(settings.APP_ROOT)
SERVER = [APP / "views" / "analysis_batches.py"] + sorted(
    (APP / "analysis_batches").glob("*.py")
)
CODE = r"""["']([a-z][a-z0-9_]*)["']"""
PATTERNS = (
    re.compile(r"""\b_error\(\s*""" + CODE),
    re.compile(r"""\bRejection\([^\n]*,\s*""" + CODE + r"""\s*\)"""),
    re.compile(r"""\brefusal\b[^\n=]*=[^\n]*,\s*""" + CODE),
    re.compile(r"""\bValueError\(\s*""" + CODE),
    re.compile(r"""\b_fail\([^\n,]*,\s*""" + CODE),
    re.compile(r"""^UNREADABLE\s*=\s*""" + CODE, re.MULTILINE),
)
ANALYSES_TABLES = (
    vocab.REFUSAL_LABELS,
    vocab.ERROR_LABELS,
)
MEASUREMENT_TABLES = (
    measurement.REFUSAL_LABELS,
    measurement.ERROR_LABELS,
)


SAME_IN_FRENCH = {
    "image",
    "images",
    "document",
    "annotations",
    "Code",
    "Folio",
    "Position",
    "Technique",
    "Date",
    "Instrument",
    "Zone",
}


def emitted_codes():
    found = {}
    for path in SERVER:
        text = path.read_text(encoding="utf-8")
        for pattern in PATTERNS:
            for code in pattern.findall(text):
                found.setdefault(code, path.name)
    return found


def all_tables():
    return (
        vocab.TO_DECIDE_LABELS,
        vocab.REFUSAL_LABELS,
        vocab.ERROR_LABELS,
        vocab.ROW_ERROR_LABELS,
        vocab.NATURE_LABELS,
        vocab.ROW_KIND_LABELS,
        vocab.DEGREE_LABELS,
        vocab.SOURCE_LABELS,
        vocab.FIELD_LABELS,
        vocab.PLAN_BLOCKERS,
        vocab.PLAN_WARNINGS,
    )


class AnalysisLabelTests(SimpleTestCase):
    def test_every_to_decide_kind_has_a_label(self):
        self.assertEqual(set(vocab.TO_DECIDE_LABELS), set(vocab.TO_DECIDE))

    def test_every_nature_kind_degree_source_and_field_has_a_label(self):
        for table, values in (
            (vocab.NATURE_LABELS, vocab.NATURES),
            (vocab.ROW_KIND_LABELS, vocab.ROW_KINDS),
            (vocab.DEGREE_LABELS, vocab.DEGREES),
            (vocab.SOURCE_LABELS, vocab.SOURCES),
            (vocab.FIELD_LABELS, vocab.FIELDS),
        ):
            self.assertEqual(set(table), set(values))

    def test_the_sample_column_is_the_act_of_sampling_in_french(self):
        with translation.override("fr"):
            self.assertEqual(str(vocab.FIELD_LABELS["sample"]), "Prélèvement")
        with translation.override("en"):
            self.assertEqual(str(vocab.FIELD_LABELS["sample"]), "Sampling")
            self.assertEqual(gettext("Sampling"), "Sampling")
        with translation.override("fr"):
            self.assertEqual(gettext("Sampling"), "Échantillonnage")

    def test_the_dry_run_blockers_and_warnings_are_labelled(self):
        self.assertEqual(
            set(vocab.PLAN_BLOCKERS),
            {
                "conflict",
                "code_missing",
                "technique_missing",
                "date_missing",
                "pair_undecided",
                "technique_undecided",
                "component_undecided",
                "not_editable",
                "not_creatable",
                "other_project",
                "sample_unknown",
                "position_unchecked",
                "image_format",
                "image_range",
                "view_limits",
                "type_technique",
            },
        )
        self.assertEqual(
            set(vocab.PLAN_WARNINGS),
            {
                "targets_document",
                "zone_not_in_document",
                "zone_without_service",
                "zone_proportions",
                "component_zone_to_check",
                "zone_image_unreadable",
                "zone_estimated",
                "zone_differs",
                "point_in_other_component",
                "spots_close",
                "names_shared",
                "imaging_without_images",
                "point_images_only",
            },
        )

    def test_every_refusal_of_an_image_set_apart_has_a_label(self):
        reasons = {
            closeups.REASON_FORMAT,
            closeups.REASON_SIZE,
            closeups.REASON_COUNT,
            *re.findall(r'"(closeup_[a-z_]+)"', SERVER[0].read_text(encoding="utf-8")),
        }
        self.assertTrue(reasons <= set(vocab.ERROR_LABELS), reasons)

    def test_every_blocker_and_warning_the_planner_names_is_labelled(self):
        named = vars(plan)
        blockers = {v for k, v in named.items() if k.startswith("BLOCK_")}
        warnings = {v for k, v in named.items() if k.startswith("WARN_")}
        self.assertEqual(blockers, set(vocab.PLAN_BLOCKERS))
        self.assertEqual(warnings, set(vocab.PLAN_WARNINGS))

    def test_every_refusal_the_analyses_intake_adds_has_a_label(self):
        self.assertEqual(
            set(vocab.REFUSAL_LABELS),
            {
                "document_set_aside",
                "image_too_large",
                "table_too_large",
                "empty",
                "not_an_image",
            },
        )

    def test_every_reason_the_analyses_code_emits_has_a_label(self):
        found = emitted_codes()
        for code in (
            "document_set_aside",
            "image_too_large",
            "table_too_large",
            "unreadable_table",
            "bad_value",
            "staged_missing",
            "storage_unavailable",
        ):
            self.assertIn(code, found)
        labelled = {
            code for table in ANALYSES_TABLES + MEASUREMENT_TABLES for code in table
        }
        missing = {c: f for c, f in found.items() if c not in labelled}
        self.assertEqual(missing, {}, "codes without a label")

    def test_the_reasons_a_table_is_failed_for_are_labelled(self):
        for reason in (
            "unreadable_table",
            "table_too_long",
            "table_too_wide",
            "staged_missing",
        ):
            self.assertIn(reason, vocab.ERROR_LABELS)

    def test_every_error_a_row_can_end_with_has_a_label(self):
        self.assertEqual(
            set(vocab.ROW_ERROR_LABELS), {*writer.ROW_ERRORS, undo.UNDO_FAILED}
        )

    def test_every_reason_a_build_fails_for_is_labelled(self):
        self.assertEqual(
            {f"build_{r}" for r in vocab.BUILD_FAILURES},
            {k for k in vocab.ERROR_LABELS if k.startswith("build_")},
        )

    def test_every_label_has_a_french_translation(self):
        with translation.override("fr"):
            same = [
                msgid
                for table in all_tables()
                for msgid in table.values()
                if not isinstance(msgid, Promise)
                and gettext(msgid) == msgid
                and msgid not in SAME_IN_FRENCH
            ]
        self.assertEqual(same, [])


HELP = APP / "templates" / "help"
HELP_TEMPLATES = (
    "analysis-campaign-workflow-help.htm",
    "measurement-files-workflow-help.htm",
)
SCREEN = APP / "templates" / "views" / "components" / "workflows"
GETTEXT_CALL = re.compile(r"""gettext\((u'(?:[^'\\]|\\.)*'|u"(?:[^"\\]|\\.)*")""")


def help_msgids(name):
    path = HELP / name
    compiled = templatize(path.read_text(encoding="utf-8"), origin=str(path))
    return [ast.literal_eval(m[1:]) for m in GETTEXT_CALL.findall(compiled)]


def screen_text():
    files = [
        APP / "templates" / "javascript.htm",
        APP / "constants" / "analysis_batches.py",
        *sorted(SCREEN.rglob("*.htm")),
    ]
    return "\n".join(f.read_text(encoding="utf-8") for f in files)


class HelpTests(SimpleTestCase):
    def test_every_help_string_has_a_french_translation(self):
        with translation.override("fr"):
            same = [
                msgid
                for name in HELP_TEMPLATES
                for msgid in help_msgids(name)
                if gettext(msgid) == msgid
            ]
        self.assertEqual(same, [])

    def test_the_campaign_help_names_what_the_screen_shows(self):
        text = render_to_string("help/analysis-campaign-workflow-help.htm")
        screen = screen_text()
        for label in (
            "Download the data-entry workbook",
            "Conflicting values between sources",
            "Remove this table",
            "Include this table again",
            "Saved settings",
            "Position the imaging map",
            "Add further measurement files",
            "Create them in an analysis campaign",
            "Attach to a measurement",
            "Separate analysis",
        ):
            self.assertIn(label, text)
            self.assertIn(label, screen)

    def test_the_campaign_help_says_when_the_measurement_workflow_offers_the_campaign(
        self,
    ):
        text = " ".join(
            render_to_string("help/analysis-campaign-workflow-help.htm").split()
        )
        self.assertIn("when no analysis is proposed for the document", text)
        self.assertNotIn("holds no analysis yet", text)

    def test_the_campaign_help_says_what_photos_lose(self):
        text = render_to_string("help/analysis-campaign-workflow-help.htm")
        self.assertIn("GPS position", text)
        self.assertIn("copyright", text)

    @override_settings(
        MEASUREMENT_MAX_RUN_FILES=321,
        MEASUREMENT_MAX_RUN_BYTES=654 * 1024 * 1024,
        MEASUREMENT_MAX_ZIP_BYTES=87 * 1024 * 1024,
        MEASUREMENT_STAGING_DAYS=45,
    )
    def test_the_measurement_help_reads_its_limits_from_the_settings(self):
        text = render_to_string("help/measurement-files-workflow-help.htm")
        for value in ("321", "654", "87", "45"):
            self.assertIn(value, text)
        for value in ("500", "100 MB", "30 days"):
            self.assertNotIn(value, text)
