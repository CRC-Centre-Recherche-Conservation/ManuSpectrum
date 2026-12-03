import json
import re
import uuid
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import caches
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext

from arches.app.models.models import NodeGroup
from arches.app.utils.permission_backend import assign_perm, remove_perm

from manuspectrum.constants.measurement_files import (
    CAUSES,
    ERROR_LABELS,
    REASON_LABELS,
    REFUSAL_LABELS,
)
from manuspectrum.constants.xy_presets import XY_PRESETS
from manuspectrum.measurement_files import (
    catalogue,
    decisions,
    prepare,
    staging,
    undo,
    writer,
)
from manuspectrum.measurement_files.converters.csv_writer import CONTRACT_CODES
from manuspectrum.measurement_files.converters.base import UNREADABLE_LABELS
from manuspectrum.models import (
    MeasurementDecision,
    MeasurementItem,
    MeasurementNameCode,
    MeasurementRun,
    RendererConfig,
)
from manuspectrum.views import measurement_files as views
from tests import test_measurement_prepare as base
from tests.measurement_fixtures import elio_mca

counts = base.counts
ELIO = base.ELIO
MZXML_TWO_GRIDS = base.MZXML_TWO_GRIDS


class ReviewCase(base.PrepareCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.editor)

    def reviewed(self):
        self.prepare_all()
        self.assertEqual(self.run.state, "review")

    def url(self, name, **kw):
        return reverse(f"api-measurement-{name}", args=[self.run.id], **kw)

    def act(self, action, items, params=None, run_url=None):
        return self.client.post(
            run_url or self.url("decisions"),
            json.dumps(
                {
                    "action": action,
                    "item_ids": [str(i.id) for i in items],
                    "params": params or {},
                }
            ),
            content_type="application/json",
        )

    def undo(self):
        return self.client.post(self.url("decisions-undo"))

    def fields(self, item):
        item = self.item(item)
        return {f: getattr(item, f) for f in decisions.FIELDS}

    def changed_fields(self, before, item):
        after = self.fields(item)
        return {f for f in before if before[f] != after[f]}


class ActionTests(ReviewCase):
    def test_assign_changes_its_fields_and_logs_before(self):
        item = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        before = self.fields(item)
        self.assertEqual(self.item(item).cause, "no_analysis")
        response = self.act("assign", [item], {"analysis_id": self.target("xrf7")})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["changed"], 1)
        after = self.item(item)
        self.assertEqual(str(after.chosen_analysis_id), self.target("xrf7"))
        self.assertEqual((after.decision, after.cause), ("ready", ""))
        self.assertEqual(after.display_config_id, self.config("xrf"))
        self.assertEqual(
            self.changed_fields(before, item),
            {
                "chosen_analysis_id",
                "decision",
                "cause",
                "display_config_id",
                "display_source",
            },
        )
        row = MeasurementDecision.objects.get()
        self.assertEqual(row.action, "assign")
        self.assertEqual(row.before["items"][str(item.id)]["decision"], "pending")
        self.assertEqual(row.before["items"][str(item.id)]["cause"], "no_analysis")

    def test_assign_to_no_analysis_sets_the_file_aside(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.act("assign", [item], {"analysis_id": None})
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("aside", "no_analysis"))

    def test_assign_refuses_an_unknown_analysis_and_changes_nothing(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        response = self.act("assign", [item], {"analysis_id": str(uuid.uuid4())})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (400, "unknown_analysis"),
        )
        self.assertEqual(MeasurementDecision.objects.count(), 0)
        self.assertEqual(self.item(item).decision, "ready")

    def test_assign_to_an_analysis_with_the_same_format_is_already_provided(self):
        self.stored_file(self.targets["xrf9"], "old.MCA", elio_mca(counts(5)))
        item = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        self.act("assign", [item], {"analysis_id": self.target("xrf9")})
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("pending", "already_provided"))

    def test_add_anyway_clears_already_provided(self):
        self.stored_file(self.targets["xrf9"], "old.MCA", elio_mca(counts(5)))
        item = self.upload("X9_f1r.mca", elio_mca(counts(9)))
        self.reviewed()
        before = self.fields(item)
        self.act("add_anyway", [item])
        self.assertEqual(
            (self.item(item).decision, self.item(item).cause),
            ("ready", "already_provided"),
        )
        self.assertEqual(self.changed_fields(before, item), {"decision"})

    def test_keep_replicas_settles_the_same_target_files(self):
        first = self.upload("X10_f1r.mca", elio_mca(counts(1)))
        second = self.upload("X10_f1r_bis.mca", elio_mca(counts(2)))
        self.reviewed()
        self.act("keep_replicas", [first, second])
        for item in (first, second):
            item = self.item(item)
            self.assertEqual((item.decision, item.cause), ("ready", "same_target"))
        self.assertEqual(len(MeasurementDecision.objects.get().before["items"]), 2)

    def test_validate_accepts_a_content_vs_display_proposal(self):
        item = self.upload("IR3_f1r.0", base.OPUS)
        self.reviewed()
        self.act("validate", [item])
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("ready", "content_vs_display"))
        self.assertEqual(item.display_config_id, self.config("ftir"))

    def test_validate_skips_what_it_cannot_accept(self):
        item = self.upload("F2_f1r.0", base.OPUS)
        self.reviewed()
        response = self.act("validate", [item])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_set_aside_touches_only_the_decision(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        before = self.fields(item)
        self.act("set_aside", [item])
        self.assertEqual(self.changed_fields(before, item), {"decision"})
        self.assertEqual(self.item(item).decision, "aside")

    def test_a_decision_keeps_the_run_from_the_purge(self):
        from datetime import timedelta

        from django.utils import timezone

        from manuspectrum.measurement_files import purge
        from manuspectrum.models import MeasurementRun

        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        old = timezone.now() - timedelta(days=31)
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            updated_at=old, heartbeat_at=old
        )
        self.act("set_aside", [item])
        purge.purge()
        self.assertTrue(MeasurementRun.objects.filter(pk=self.run.pk).exists())

    def test_restore_proposal_reopens_a_file_set_aside(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.act("assign", [item], {"analysis_id": self.target("xrf8")})
        self.act("set_aside", [item])
        response = self.act("restore_proposal", [item])
        self.assertEqual(response.status_code, 200, response.content)
        item = self.item(item)
        self.assertIsNone(item.chosen_analysis_id)
        self.assertEqual(str(item.proposed_analysis_id), self.target("xrf7"))
        self.assertEqual((item.decision, item.cause), ("ready", ""))

    def test_apply_display_by_configuration_technique_and_none(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        config = RendererConfig.objects.create(
            rendererid=uuid.uuid4(), name="Custom XRF", config={}
        )
        before = self.fields(item)
        self.act("apply_display", [item], {"config_id": str(config.pk)})
        item = self.item(item)
        self.assertEqual(
            (item.display_config_id, item.display_source), (config.pk, "chosen")
        )
        self.assertEqual(
            self.changed_fields(before, item), {"display_config_id", "display_source"}
        )
        self.act("apply_display", [item], {"none": True})
        item = self.item(item)
        self.assertEqual((item.display_config_id, item.display_source), (None, "none"))
        self.act("apply_display", [item], {"technique": True})
        item = self.item(item)
        self.assertEqual(
            (item.display_config_id, item.display_source),
            (self.config("xrf"), "technique"),
        )

    def test_apply_display_refuses_an_unknown_configuration(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        response = self.act("apply_display", [item], {"config_id": str(uuid.uuid4())})
        self.assertEqual(response.json()["error"], "unknown_display")

    def test_apply_display_clears_content_vs_display(self):
        item = self.upload("IR3_f1r.0", base.OPUS)
        self.reviewed()
        self.act(
            "apply_display", [item], {"config_id": str(self.config("ftir_reflection"))}
        )
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("ready", "content_vs_display"))

    def test_raw_only_keeps_the_raw_file_alone(self):
        item = self.upload("X7_f1r.mca", elio_mca([1]))
        self.reviewed()
        self.assertEqual(self.item(item).cause, "unreadable_raw")
        before = self.fields(item)
        self.act("assign", [item], {"analysis_id": self.target("xrf7")})
        self.act("raw_only", [item])
        item = self.item(item)
        self.assertEqual((item.outcome, item.reason), ("raw_only", "kept_raw"))
        self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertEqual(item.display_source, "none")
        self.assertEqual(
            self.changed_fields(before, item),
            {"chosen_analysis_id", "outcome", "reason", "decision", "cause"},
        )

    def test_each_action_writes_exactly_one_row(self):
        item = self.upload("X7_f1r.mca", ELIO)
        other = self.upload("X8_f1r.mca", base.ELIO_NO_CAL)
        self.reviewed()
        self.act("set_aside", [item, other])
        self.assertEqual(MeasurementDecision.objects.count(), 1)
        self.act("restore_proposal", [item, other])
        self.assertEqual(MeasurementDecision.objects.count(), 2)

    def test_a_settled_file_is_skipped(self):
        self.stored_file(self.targets["xrf9"], "old.mca", base.ELIO)
        item = self.upload("X9_f1r.mca", base.ELIO)
        ok = self.upload("X7_f1r.mca", elio_mca(counts(4)))
        self.reviewed()
        response = self.act("set_aside", [item, ok])
        body = response.json()
        self.assertEqual(body["changed"], 1)
        self.assertEqual(
            [(s["id"], s["reason"]) for s in body["skipped"]],
            [(str(item.id), "settled")],
        )

    def test_skipped_items_carry_their_label(self):
        self.stored_file(self.targets["xrf9"], "old.mca", base.ELIO)
        item = self.upload("X9_f1r.mca", base.ELIO)
        ok = self.upload("X7_f1r.mca", elio_mca(counts(4)))
        self.reviewed()
        self.run.language = "fr"
        self.run.save(update_fields=["language"])
        body = self.act("set_aside", [item, ok]).json()
        with translation.override("fr"):
            expected = gettext(REFUSAL_LABELS["settled"])
        self.assertNotEqual(expected, REFUSAL_LABELS["settled"])
        self.assertEqual([s["label"] for s in body["skipped"]], [expected])

    def test_a_pair_follows_the_item_acted_on(self):
        raw = self.upload("X7_f1r.mca", elio_mca([1]))
        csv = self.upload("X7_f1r.csv", (base.CONTRACT / "xrf.csv").read_bytes())
        self.reviewed()
        self.assertEqual(self.item(csv).paired_item_id, raw.id)
        self.act("set_aside", [csv])
        self.assertEqual(self.item(raw).decision, "aside")
        self.undo()
        self.assertNotEqual(self.item(raw).decision, "aside")

    def test_the_items_must_belong_to_the_run(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        stranger = MeasurementItem(id=uuid.uuid4())
        response = self.act("set_aside", [stranger])
        self.assertEqual(response.status_code, 404)

    def test_bad_requests(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.assertEqual(self.act("explode", []).status_code, 400)
        self.assertEqual(self.act("set_aside", []).status_code, 400)


class FileMakers:
    def unreadable(self, name="X7_f1r.mca", seed=1):
        return self.upload(name, elio_mca([seed]))

    def pair(self):
        raw = self.unreadable("X7_f1r.mca")
        csv = self.upload("X7_f1r.csv", (base.CONTRACT / "xrf.csv").read_bytes())
        return raw, csv

    def stored(self, key="xrf11"):
        analysis = self.targets[key]
        file_id = self.stored_file(analysis, "stored.mca", ELIO)
        return MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name="stored.mca",
            sha256="d" * 64,
            size=len(ELIO),
            source_file_id=file_id,
            source_analysis_id=analysis.pk,
        )


class SkipReasonTests(FileMakers, ReviewCase):
    """A skipped item is named with its reason next to the items the action changed."""

    def skipped(self, action, items, params=None):
        response = self.act(action, items, params)
        self.assertEqual(response.status_code, 200, response.content)
        return {s["id"]: s["reason"] for s in response.json()["skipped"]}

    def test_validate_skips_a_file_whose_cause_it_cannot_accept(self):
        good = self.upload("IR3_f1r.0", base.OPUS)
        unreadable = self.unreadable()
        self.reviewed()
        self.assertEqual(
            self.skipped("validate", [good, unreadable]),
            {str(unreadable.id): "not_validatable"},
        )
        self.assertEqual(self.item(good).decision, "ready")

    def test_restore_proposal_skips_a_paired_file_and_a_raw_kept_alone(self):
        raw, _csv = self.pair()
        kept = self.unreadable("X8_f1r.mca", seed=2)
        moved = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        self.act("raw_only", [kept])
        self.act("assign", [moved], {"analysis_id": self.target("xrf9")})
        self.assertEqual(
            self.skipped("restore_proposal", [moved, raw, kept]),
            {str(raw.id): "paired", str(kept.id): "raw_only_kept"},
        )
        self.assertIsNone(self.item(moved).chosen_analysis_id)

    def test_restore_proposal_of_an_unreadable_raw_waits_for_a_choice_again(self):
        item = self.unreadable()
        self.reviewed()
        self.act("assign", [item], {"analysis_id": self.target("xrf8")})
        self.assertEqual(str(self.item(item).chosen_analysis_id), self.target("xrf8"))
        self.assertEqual(self.act("restore_proposal", [item]).status_code, 200)
        item = self.item(item)
        self.assertIsNone(item.chosen_analysis_id)
        self.assertEqual(str(item.proposed_analysis_id), self.target("xrf7"))
        self.assertEqual((item.decision, item.cause), ("pending", "unreadable_raw"))

    def test_restore_proposal_of_a_stored_file_keeps_its_analysis(self):
        stored = self.stored()
        self.reviewed()
        self.act("apply_display", [stored], {"none": True})
        self.assertEqual(self.item(stored).display_source, "none")
        self.assertEqual(self.act("restore_proposal", [stored]).status_code, 200)
        stored = self.item(stored)
        self.assertEqual(stored.proposed_analysis_id, self.targets["xrf11"].pk)
        self.assertEqual((stored.decision, stored.cause), ("ready", ""))
        self.assertEqual(stored.display_config_id, self.config("xrf"))

    def test_apply_display_skips_a_file_with_no_csv(self):
        good = self.upload("X8_f1r.mca", ELIO)
        unreadable = self.unreadable()
        self.reviewed()
        self.assertEqual(
            self.skipped("apply_display", [good, unreadable], {"none": True}),
            {str(unreadable.id): "no_csv"},
        )
        self.assertEqual(self.item(good).display_source, "none")

    def test_apply_display_brings_a_file_set_aside_back_into_the_batch(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.act("set_aside", [item])
        self.assertEqual(self.item(item).decision, "aside")
        self.act("apply_display", [item], {"technique": True})
        self.assertEqual(self.item(item).decision, "ready")

    def test_add_anyway_skips_what_was_not_already_provided(self):
        self.stored_file(self.targets["xrf9"], "old.MCA", elio_mca(counts(5)))
        provided = self.upload("X9_f1r.mca", elio_mca(counts(9)))
        plain = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.assertEqual(
            self.skipped("add_anyway", [provided, plain]),
            {str(plain.id): "not_already_provided"},
        )
        self.assertEqual(self.item(provided).decision, "ready")

    def test_add_anyway_on_a_raw_kept_alone_makes_it_ready_without_a_display_question(
        self,
    ):
        self.stored_file(self.targets["xrf9"], "old.mzxml", MZXML_TWO_GRIDS)
        item = self.upload("X9_f1r.mzxml", MZXML_TWO_GRIDS + b" ")
        self.reviewed()
        self.assertEqual(self.item(item).cause, "already_provided")
        self.act("add_anyway", [item])
        item = self.item(item)
        self.assertEqual(
            (item.outcome, item.decision, item.cause),
            ("raw_only", "ready", "already_provided"),
        )

    def test_keep_replicas_skips_other_causes_and_a_name_alert_with_no_analysis(self):
        first = self.upload("X10_f1r.mca", elio_mca(counts(1)))
        second = self.upload("X10_f1r_bis.mca", elio_mca(counts(2)))
        plain = self.upload("X7_f1r.mca", ELIO)
        alert = self.upload("X7_f1r_blanc.mca", elio_mca(counts(8)))
        self.reviewed()
        self.assertEqual(self.item(alert).cause, "name_alert")
        self.assertIsNone(self.item(alert).proposed_analysis_id)
        self.assertEqual(
            self.skipped("keep_replicas", [first, second, plain, alert]),
            {str(plain.id): "not_replicas", str(alert.id): "no_analysis"},
        )

    def test_raw_only_skips_a_paired_file_and_a_stored_one(self):
        raw, _csv = self.pair()
        alone = self.unreadable("X8_f1r.mca", seed=2)
        stored = self.stored()
        self.reviewed()
        self.assertEqual(
            self.skipped("raw_only", [alone, raw, stored]),
            {str(raw.id): "paired", str(stored.id): "nothing_to_write"},
        )
        self.assertEqual(self.item(alone).reason, "kept_raw")

    def test_assign_skips_a_stored_file_whose_analysis_is_fixed(self):
        stored = self.stored()
        moved = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        self.assertEqual(
            self.skipped(
                "assign", [stored, moved], {"analysis_id": self.target("xrf8")}
            ),
            {str(stored.id): "fixed_analysis"},
        )

    def test_a_file_that_is_not_prepared_is_skipped_and_one_already_aside_is_unchanged(
        self,
    ):
        aside = self.upload("X7_f1r.mca", ELIO)
        failed = self.upload("X8_f1r.mca", elio_mca(counts(2)))
        fresh = self.upload("X9_f1r.mca", elio_mca(counts(3)))
        self.reviewed()
        self.act("set_aside", [aside])
        MeasurementItem.objects.filter(pk=failed.pk).update(state="failed")
        self.assertEqual(
            self.skipped("set_aside", [aside, failed, fresh]),
            {str(aside.id): "unchanged", str(failed.id): "not_prepared"},
        )
        self.assertEqual(self.item(fresh).decision, "aside")


class PairedFollowTests(FileMakers, ReviewCase):
    def test_a_partner_that_is_no_longer_prepared_is_left_alone(self):
        raw, csv = self.pair()
        self.reviewed()
        MeasurementItem.objects.filter(pk=csv.pk).update(state="failed")
        before = self.item(csv).decision
        self.assertEqual(self.act("set_aside", [raw]).status_code, 200)
        self.assertEqual(self.item(raw).decision, "aside")
        self.assertEqual(self.item(csv).decision, before)

    def test_assigning_a_pair_to_an_analysis_without_technique_asks_for_a_display(self):
        raw, csv = self.pair()
        self.reviewed()
        self.act("assign", [raw], {"analysis_id": self.target("blank")})
        for item in (raw, csv):
            item = self.item(item)
            self.assertEqual(
                (item.decision, item.cause), ("pending", "no_display"), item.source_name
            )


class ActionValidationTests(ReviewCase):
    def error(self, response, status, code):
        self.assertEqual(
            (response.status_code, response.json()["error"]), (status, code)
        )

    def test_assign_needs_an_analysis_id(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.error(self.act("assign", [item], {}), 400, "bad_request")
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_apply_display_needs_exactly_one_choice_and_a_real_configuration(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.error(self.act("apply_display", [item], {}), 400, "bad_request")
        self.error(
            self.act("apply_display", [item], {"none": True, "technique": True}),
            400,
            "bad_request",
        )
        self.error(
            self.act("apply_display", [item], {"config_id": "not-a-uuid"}),
            400,
            "bad_request",
        )
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_params_must_be_an_object(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        response = self.client.post(
            self.url("decisions"),
            json.dumps(
                {"action": "set_aside", "item_ids": [str(item.id)], "params": []}
            ),
            content_type="application/json",
        )
        self.error(response, 400, "bad_request")

    def test_a_body_that_is_not_an_object_is_a_bad_request(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        for body in ("[1]", "not json"):
            with self.subTest(body=body):
                response = self.client.post(
                    self.url("decisions"), body, content_type="application/json"
                )
                self.error(response, 400, "bad_request")

    def test_validate_codes_refuses_an_empty_or_malformed_dictionary(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.error(self.act("validate_codes", [], {}), 400, "bad_request")
        self.error(self.act("validate_codes", [], {"a b": "fors"}), 400, "bad_code")
        self.assertEqual(MeasurementNameCode.objects.count(), 0)

    def full_dictionary(self):
        MeasurementNameCode.objects.bulk_create(
            [
                MeasurementNameCode(user=self.editor, code=f"k{n}", family="fors")
                for n in range(decisions.MAX_CODES)
            ]
        )

    def test_a_dictionary_at_its_cap_refuses_a_new_code_in_both_routes(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.full_dictionary()
        self.error(
            self.act("validate_codes", [], {"new": "fors"}), 409, "too_many_codes"
        )
        response = self.client.post(
            reverse("api-measurement-codes"),
            json.dumps({"code": "new", "family": "fors"}),
            content_type="application/json",
        )
        self.error(response, 409, "too_many_codes")
        self.assertEqual(MeasurementNameCode.objects.count(), decisions.MAX_CODES)

    def test_a_code_already_in_a_full_dictionary_can_still_change_family(self):
        self.full_dictionary()
        response = self.client.post(
            reverse("api-measurement-codes"),
            json.dumps({"code": "K1", "family": "xrf"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MeasurementNameCode.objects.get(code="k1").family, "xrf")

    def test_the_common_codes_are_listed_next_to_the_users_own(self):
        body = self.client.get(reverse("api-measurement-codes")).json()
        self.assertIn({"code": "FORS", "family": "fors"}, body["common"])
        self.assertIn({"code": "X", "family": "xrf"}, body["common"])
        self.assertEqual(
            [c["code"] for c in body["common"]],
            sorted(c["code"] for c in body["common"]),
        )
        self.assertEqual(body["codes"], [])

    def test_deleting_a_code_needs_its_name(self):
        response = self.client.delete(reverse("api-measurement-codes"))
        self.error(response, 400, "bad_request")


class DecisionScopeTests(ReviewCase):
    def pending(self, cause, decision="pending"):
        return MeasurementItem.objects.create(
            run=self.run,
            origin="upload",
            source_name=f"{uuid.uuid4().hex[:6]}.mca",
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            state="prepared",
            decision=decision,
            outcome="csv",
            cause=cause,
        )

    def post(self, **body):
        return self.client.post(
            self.url("decisions"), json.dumps(body), content_type="application/json"
        )

    def error(self, response, status, code):
        self.assertEqual(
            (response.status_code, response.json()["error"]), (status, code)
        )

    def decisions_of(self, *items):
        return [self.item(i).decision for i in items]

    def test_a_decision_by_cause_takes_the_pending_items_of_that_cause(self):
        self.reviewed()
        a, b = self.pending("already_provided"), self.pending("already_provided")
        done = self.pending("already_provided", decision="ready")
        other = self.pending("near_name")
        response = self.post(action="set_aside", cause="already_provided")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["changed"], 2)
        self.assertEqual(self.decisions_of(a, b), ["aside", "aside"])
        self.assertEqual(self.decisions_of(done, other), ["ready", "pending"])

    def test_an_action_the_cause_does_not_offer_is_refused(self):
        self.reviewed()
        self.pending("already_provided")
        self.error(
            self.post(action="keep_replicas", cause="already_provided"),
            400,
            "bad_action",
        )
        self.error(self.post(action="set_aside", cause="nope"), 400, "bad_action")
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_all_pending_sets_aside_every_pending_item(self):
        self.reviewed()
        a, b = self.pending("already_provided"), self.pending("near_name")
        done = self.pending("near_name", decision="ready")
        response = self.post(action="set_aside", all_pending=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.decisions_of(a, b, done), ["aside", "aside", "ready"])

    def test_all_pending_is_for_set_aside_only(self):
        self.reviewed()
        self.pending("near_name")
        self.error(self.post(action="validate", all_pending=True), 400, "bad_action")

    def test_item_ids_and_cause_together_are_a_bad_request(self):
        self.reviewed()
        item = self.pending("already_provided")
        self.error(
            self.post(
                action="set_aside", cause="already_provided", item_ids=[str(item.id)]
            ),
            400,
            "bad_request",
        )
        self.error(
            self.post(action="set_aside", all_pending=True, cause="near_name"),
            400,
            "bad_request",
        )
        self.error(
            self.post(action="validate_codes", all_pending=True, params={"x": "xrf"}),
            400,
            "bad_request",
        )

    def test_a_cause_with_nothing_pending_is_nothing_changed(self):
        self.reviewed()
        self.pending("already_provided", decision="aside")
        self.error(
            self.post(action="set_aside", cause="already_provided"),
            422,
            "nothing_changed",
        )
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_a_refused_decision_and_a_refused_undo_speak_the_run_language(self):
        self.reviewed()
        self.pending("already_provided", decision="aside")
        MeasurementRun.objects.filter(pk=self.run.pk).update(language="fr")
        self.client.cookies["django_language"] = "en"
        decision = self.post(action="set_aside", cause="already_provided")
        self.assertEqual(decision.json()["message"], "Rien n'a changé.")
        undone = self.undo()
        self.assertEqual(undone.status_code, 409)
        self.assertEqual(undone.json()["message"], "Rien à annuler.")

    def test_the_answer_carries_review_causes_and_totals(self):
        self.reviewed()
        item = self.pending("already_provided")
        self.pending("near_name")
        answer = self.act("set_aside", [item]).json()
        self.assertEqual(answer["causes"], self.client.get(self.url("causes")).json())
        run = self.client.get(self.url("run")).json()
        self.assertEqual(answer["review"], run["summary"]["review"])
        self.assertEqual(
            answer["totals"], self.client.get(self.url("analyses")).json()["totals"]
        )
        undone = self.undo().json()
        self.assertEqual(undone["causes"], self.client.get(self.url("causes")).json())
        run = self.client.get(self.url("run")).json()
        self.assertEqual(undone["review"], run["summary"]["review"])
        self.assertEqual(
            undone["totals"], self.client.get(self.url("analyses")).json()["totals"]
        )


class ReadingEdgeTests(ReviewCase):
    def test_a_page_that_is_not_a_number_is_a_bad_request(self):
        response = self.client.get(self.url("items"), {"page": "two"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "bad_request")

    def test_the_picker_of_an_unknown_item_is_a_bodyless_404(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        response = self.client.get(self.url("analyses"), {"item": str(uuid.uuid4())})
        self.assertEqual((response.status_code, response.content), (404, b""))

    def test_the_preview_of_an_unknown_item_is_a_bodyless_404(self):
        response = self.client.get(
            reverse("api-measurement-preview", args=[self.run.id, uuid.uuid4()])
        )
        self.assertEqual((response.status_code, response.content), (404, b""))


class ReviewStateTests(ReviewCase):
    def test_actions_and_undo_are_refused_outside_review(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.run.state = "writing"
        self.run.save()
        response = self.act("set_aside", [item])
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (409, "run_not_in_review"),
        )
        self.assertEqual(self.undo().status_code, 409)
        response = self.act("validate_codes", [], {"Xq": "xrf"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.item(item).decision, "ready")
        self.assertFalse(MeasurementNameCode.objects.exists())


class RunReadyToWriteTests(ReviewCase):
    def test_run_view_carries_the_server_rule(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        read = lambda: self.client.get(self.url("run")).json()["ready_to_write"]
        self.assertEqual(read(), decisions.ready_to_write(self.run))
        self.assertTrue(read())
        item = self.item(item)
        item.decision = "pending"
        item.save()
        self.assertFalse(read())
        self.assertEqual(read(), decisions.ready_to_write(self.run))


class UndoTests(ReviewCase):
    def test_undo_restores_the_last_action_and_deletes_its_row(self):
        item = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        original = self.fields(item)
        self.act("assign", [item], {"analysis_id": self.target("xrf7")})
        self.act("set_aside", [item])
        response = self.undo()
        self.assertEqual(response.json()["undone"], "set_aside")
        self.assertEqual(self.item(item).decision, "ready")
        self.assertEqual(MeasurementDecision.objects.count(), 1)
        self.undo()
        self.assertEqual(self.fields(item), original)
        self.assertEqual(MeasurementDecision.objects.count(), 0)
        self.assertEqual(self.undo().status_code, 409)

    def test_undo_of_a_display_change(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        original = self.fields(item)
        self.act("apply_display", [item], {"none": True})
        self.undo()
        self.assertEqual(self.fields(item), original)


class HiddenAnalysisTests(FileMakers, ReviewCase):
    def hide(self, resource):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, resource)

    def show(self, resource):
        with self.captureOnCommitCallbacks(execute=True):
            remove_perm("no_access_to_resourceinstance", self.editor, resource)

    def listed(self):
        body = self.client.get(self.url("analyses")).json()
        return {row["id"] for row in body["analyses"]}

    def label_of(self, item):
        rows = self.client.get(self.url("items")).json()["items"]
        return next(r["analysis"] for r in rows if r["id"] == str(item.id))

    def ready_then_hidden(self, name="X7_f1r.mca", key="xrf7"):
        item = self.upload(name, ELIO)
        self.reviewed()
        self.assertEqual(self.item(item).decision, "ready")
        self.hide(self.targets[key])
        return item

    def test_an_analysis_restricted_after_the_snapshot_leaves_the_batch(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        wanted = self.target("xrf7")
        self.assertIn(wanted, self.listed())
        self.assertEqual(self.label_of(item), {"id": wanted, "label": "X 7"})
        before = self.client.get(self.url("analyses")).json()["totals"]["analyses"]
        self.hide(self.targets["xrf7"])
        self.assertNotIn(wanted, self.listed())
        self.assertIn(self.target("xrf8"), self.listed())
        self.assertIsNone(self.label_of(item))
        after = self.client.get(self.url("analyses")).json()["totals"]["analyses"]
        self.assertEqual(after, before - 1)

    def test_a_lifted_restriction_shows_the_analysis_again(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.hide(self.targets["xrf7"])
        self.assertNotIn(self.target("xrf7"), self.listed())
        self.show(self.targets["xrf7"])
        self.assertIn(self.target("xrf7"), self.listed())

    def test_a_hidden_document_leaves_no_card(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.hide(self.document)
        self.assertEqual(self.listed(), set())
        self.assertEqual(prepare.load_snapshot(self.run), ([], ""))

    def test_a_superuser_owner_still_sees_every_analysis(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.hide(self.targets["xrf7"])
        User.objects.filter(pk=self.editor.pk).update(is_superuser=True)
        self.assertIn(self.target("xrf7"), self.listed())

    def test_assigning_a_hidden_analysis_is_refused_like_an_unknown_one(self):
        item = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        self.hide(self.targets["xrf8"])
        hidden = self.act("assign", [item], {"analysis_id": self.target("xrf8")})
        unknown = self.act("assign", [item], {"analysis_id": str(uuid.uuid4())})
        self.assertEqual(hidden.status_code, unknown.status_code)
        self.assertEqual(hidden.json(), unknown.json())
        self.assertIsNone(self.item(item).chosen_analysis_id)

    def test_the_preview_of_a_stored_file_of_a_hidden_analysis_is_a_404(self):
        item = self.stored()
        self.reviewed()
        url = reverse("api-measurement-preview", args=[self.run.id, item.id])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.hide(self.targets["xrf11"])
        response = self.client.get(url)
        self.assertEqual((response.status_code, response.content), (404, b""))
        self.show(self.targets["xrf11"])
        self.assertEqual(self.client.get(url).status_code, 200)

    def queries(self, name):
        self.client.get(self.url(name))
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(self.client.get(self.url(name)).status_code, 200)
        return len(captured)

    def test_the_queries_do_not_grow_with_the_number_of_analyses(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.hide(self.targets["xrf8"])
        small = {name: self.queries(name) for name in ("items", "analyses")}
        for number in range(4):
            analysis = self.new_resource("analysis", f"Extra {number}")
            self.tile(analysis, "component_observed", self.refs(self.comp1))
        staging.run_dir(self.run.id).joinpath(prepare.CATALOGUE_FILE).unlink()
        large = {name: self.queries(name) for name in ("items", "analyses")}
        self.assertEqual(large, small)

    def test_an_action_on_an_item_whose_target_is_hidden_is_skipped(self):
        item = self.ready_then_hidden()
        before = self.fields(item)
        response = self.act("apply_display", [item], {"none": True})
        self.assertEqual(response.status_code, 422, response.content)
        self.assertEqual(self.fields(item), before)
        done = self.act("set_aside", [item])
        self.assertEqual(done.status_code, 200)
        self.assertEqual(self.item(item).decision, "aside")

    def test_a_skipped_action_names_its_reason(self):
        item = self.upload("X7_f1r.mca", ELIO)
        other = self.upload("X8_f1r.mca", elio_mca(counts(3)))
        self.reviewed()
        self.hide(self.targets["xrf7"])
        response = self.act("apply_display", [item, other], {"none": True})
        skipped = {s["id"]: s["reason"] for s in response.json()["skipped"]}
        self.assertEqual(skipped, {str(item.id): "no_analysis"})

    def test_a_restored_proposal_never_picks_a_hidden_analysis(self):
        item = self.ready_then_hidden()
        response = self.act("restore_proposal", [item])
        self.assertIn(response.status_code, (200, 422), response.content)
        self.assertNotEqual(
            str(self.item(item).proposed_analysis_id), self.target("xrf7")
        )
        self.assertNotEqual(
            str(self.item(item).chosen_analysis_id), self.target("xrf7")
        )

    def test_a_restored_proposal_sets_a_stored_item_of_a_hidden_analysis_aside(self):
        item = self.stored()
        self.reviewed()
        self.assertEqual(self.item(item).decision, "ready")
        self.hide(self.targets["xrf11"])
        self.act("restore_proposal", [item])
        self.assertEqual(self.item(item).decision, "aside")
        self.assertIsNone(self.item(item).proposed_analysis_id)

    def test_the_row_names_a_proposed_analysis_only_when_its_card_is_known(self):
        item = self.ready_then_hidden()
        rows = self.client.get(self.url("items")).json()["items"]
        row = next(r for r in rows if r["id"] == str(item.id))
        self.assertIsNone(row["analysis"])
        self.assertIsNone(row["proposed_analysis_id"])

    def test_the_search_no_longer_matches_a_closed_technique(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        before = self.client.get(self.url("analyses"), {"q": "xrf"}).json()["analyses"]
        self.assertTrue(before)
        group = NodeGroup.objects.get(
            pk=self.nodes[("analysis", "analysis_technique_used")].nodegroup_id
        )
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("write_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        after = self.client.get(self.url("analyses"), {"q": "xrf"}).json()["analyses"]
        self.assertEqual(after, [])
        with self.captureOnCommitCallbacks(execute=True):
            remove_perm("write_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        again = self.client.get(self.url("analyses"), {"q": "xrf"}).json()["analyses"]
        self.assertEqual(len(again), len(before))

    def test_a_closed_file_list_group_shows_no_file_name(self):
        self.stored_file(self.targets["xrf9"], "old.mca", ELIO)
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        names = lambda: {
            f["name"]
            for a in self.client.get(self.url("analyses")).json()["analyses"]
            for f in a["files"]
        }
        self.assertIn("old.mca", names())
        group = NodeGroup.objects.get(
            pk=self.nodes[("analysis", "measurement_point_data")].nodegroup_id
        )
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("write_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        self.assertNotIn("old.mca", names())
        with self.captureOnCommitCallbacks(execute=True):
            remove_perm("write_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        self.assertIn("old.mca", names())

    def test_the_preview_of_a_stored_file_follows_the_shared_guard(self):
        item = self.stored()
        self.reviewed()
        url = reverse("api-measurement-preview", args=[self.run.id, item.id])
        for resource in (self.document,):
            self.hide(resource)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.show(resource)
            self.assertEqual(self.client.get(url).status_code, 200)
        group = NodeGroup.objects.get(
            pk=self.nodes[("analysis", "measurement_point_data")].nodegroup_id
        )
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("write_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_own_run_attaches_the_requesting_user(self):
        request = RequestFactory().get("/")
        request.user = self.editor
        run = views.RunBase().own_run(request, self.run.id)
        self.assertIs(run.user, self.editor)


class WrittenItemTests(ReviewCase):
    def written_item(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        return item

    def test_an_action_on_a_written_item_is_refused_whole(self):
        item = self.written_item()
        other = self.upload_after_review("Zz_f1r.mca")
        MeasurementItem.objects.filter(pk=item.pk).update(state="written")
        response = self.act("set_aside", [item, other])
        self.assertEqual(
            (response.status_code, response.json()),
            (409, {"error": "written", "message": mock.ANY}),
        )
        self.assertEqual(self.item(other).decision, "pending")
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def upload_after_review(self, name):
        item = MeasurementItem.objects.create(
            run=self.run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            state="prepared",
            decision="pending",
            outcome="csv",
            cause="no_analysis",
        )
        return item

    def test_the_undo_of_a_decision_touching_a_written_item_is_refused(self):
        item = self.written_item()
        self.act("set_aside", [item])
        MeasurementItem.objects.filter(pk=item.pk).update(state="written")
        response = self.undo()
        self.assertEqual(
            (response.status_code, response.json()),
            (409, {"error": "written", "message": mock.ANY}),
        )
        self.assertEqual(self.item(item).decision, "aside")
        self.assertEqual(MeasurementDecision.objects.count(), 1)


class ApplyActionArgumentTests(ReviewCase):
    def refused(self, action, item_ids, **kw):
        with self.assertRaises(decisions.ActionError) as caught:
            decisions.apply_action(self.run.pk, action, item_ids, {}, **kw)
        return caught.exception.reason

    def test_a_cause_with_item_ids_is_a_bad_request(self):
        self.assertEqual(
            self.refused("set_aside", [str(uuid.uuid4())], cause="already_provided"),
            "bad_request",
        )

    def test_all_pending_with_item_ids_is_a_bad_request(self):
        self.assertEqual(
            self.refused("set_aside", [str(uuid.uuid4())], all_pending=True),
            "bad_request",
        )

    def test_validate_codes_with_a_selection_is_a_bad_request(self):
        self.assertEqual(
            self.refused("validate_codes", [str(uuid.uuid4())]), "bad_request"
        )

    def test_all_pending_must_be_the_boolean_true(self):
        self.reviewed()
        response = self.client.post(
            self.url("decisions"),
            json.dumps({"action": "set_aside", "all_pending": "yes"}),
            content_type="application/json",
        )
        self.assertEqual(
            (response.status_code, response.json()["error"]), (400, "bad_request")
        )


class MalformedInputTests(ReviewCase):
    def test_item_ids_that_are_not_uuids_are_a_400(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        for ids in (["not-a-uuid"], ["x", str(uuid.uuid4())], [1], [None]):
            with self.subTest(ids=ids):
                response = self.client.post(
                    self.url("decisions"),
                    json.dumps({"action": "set_aside", "item_ids": ids}),
                    content_type="application/json",
                )
                self.assertEqual(
                    (response.status_code, response.json()),
                    (400, {"error": "bad_request", "message": mock.ANY}),
                )

    def test_a_concurrent_first_write_of_a_code_updates_instead_of_failing(self):
        real = MeasurementNameCode.objects.filter
        first = []

        def losing(*args, **kwargs):
            if "code__iexact" in kwargs and not first:
                first.append(1)
                return real(pk__in=[])
            return real(*args, **kwargs)

        MeasurementNameCode.objects.create(user=self.editor, code="Xq", family="fors")
        with mock.patch.object(MeasurementNameCode.objects, "filter", losing):
            before = decisions.write_codes(self.editor, {"xq": "xrf"})
        self.assertEqual(before, {"Xq": "fors"})
        row = MeasurementNameCode.objects.get(user=self.editor)
        self.assertEqual((row.code, row.family), ("Xq", "xrf"))


class DisplayFollowUpTests(ReviewCase):
    def blocked(self):
        """A file assigned to an analysis with no technique that already holds a file of its format."""
        self.stored_file(self.targets["blank"], "old.MCA", elio_mca(counts(5)))
        item = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        self.act("assign", [item], {"analysis_id": self.target("blank")})
        self.assertEqual(self.item(item).cause, "already_provided")
        return item

    def test_add_anyway_still_asks_for_a_display_when_the_analysis_has_none(self):
        item = self.blocked()
        self.act("add_anyway", [item])
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("pending", "no_display"))

    def test_keep_replicas_still_asks_for_a_display_when_the_analysis_has_none(self):
        first = self.upload("R6_f1r.mca", elio_mca(counts(1)))
        second = self.upload("R6_f1r_bis.mca", elio_mca(counts(2)))
        self.reviewed()
        for item in (first, second):
            self.act("assign", [item], {"analysis_id": self.target("blank")})
        self.assertEqual(self.item(first).cause, "same_target")
        self.act("keep_replicas", [first, second])
        for item in (first, second):
            item = self.item(item)
            self.assertEqual((item.decision, item.cause), ("pending", "no_display"))

    def test_a_chosen_display_survives_the_decision(self):
        item = self.blocked()
        self.act("apply_display", [item], {"config_id": str(self.config("xrf"))})
        self.act("add_anyway", [item])
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("ready", "already_provided"))
        self.assertEqual(item.display_source, "chosen")


class PairedDisplayTests(ReviewCase):
    def test_assigning_a_pair_gives_its_csv_the_display_of_the_new_analysis(self):
        raw = self.upload("Zz_f1r.wdf", base.WDF)
        csv = self.upload("Zz_f1r.csv", (base.CONTRACT / "xrf.csv").read_bytes())
        self.reviewed()
        raw, csv = self.item(raw), self.item(csv)
        self.assertEqual(csv.paired_item_id, raw.id)
        self.assertIsNone(csv.display_config_id)
        response = self.act("assign", [raw], {"analysis_id": self.target("xrf7")})
        self.assertEqual(response.status_code, 200, response.content)
        csv = self.item(csv)
        self.assertEqual(csv.display_config_id, self.config("xrf"))
        self.assertEqual(csv.display_source, "technique")
        self.assertEqual(str(csv.chosen_analysis_id), self.target("xrf7"))

    def test_reassigning_a_pair_to_another_technique_follows_it(self):
        raw = self.upload("R5_f1r.wdf", base.WDF)
        csv = self.upload("R5_f1r.csv", (base.CONTRACT / "raman.csv").read_bytes())
        self.reviewed()
        self.assertEqual(self.item(csv).display_config_id, self.config("raman"))
        self.act("assign", [raw], {"analysis_id": self.target("xrf7")})
        self.assertEqual(self.item(csv).display_config_id, self.config("xrf"))


class ValidateCodesCostTests(ReviewCase):
    def test_the_keys_of_the_analyses_are_read_once_for_the_whole_action(self):
        for number in range(3):
            self.upload(f"f1r_Xq{number}8.mca", elio_mca(counts(number)))
        self.reviewed()
        with mock.patch.object(
            decisions.matching, "analysis_keys", wraps=decisions.matching.analysis_keys
        ) as spy:
            response = self.act("validate_codes", [], {"Xq": "xrf"})
        self.assertEqual(response.status_code, 200, response.content)
        editable = len([c for c in prepare.load_snapshot(self.run)[0] if c.editable])
        self.assertEqual(spy.call_count, editable)

    def test_the_stored_files_of_a_target_are_hashed_once_for_the_action(self):
        self.stored_file(self.targets["xrf8"], "old.mca", b"old bytes")
        for number in range(3):
            self.upload(f"f1r_Xq{number}8.mca", elio_mca(counts(number)))
        self.reviewed()
        with mock.patch.object(
            prepare.catalogue, "stored_sha256", wraps=prepare.catalogue.stored_sha256
        ) as spy:
            self.act("validate_codes", [], {"Xq": "xrf"})
        self.assertLessEqual(spy.call_count, 1)


class ForeignCodeChangeTests(ReviewCase):
    def post_code(self, code, family):
        return self.client.post(
            reverse("api-measurement-codes"),
            json.dumps({"code": code, "family": family}),
            content_type="application/json",
        )

    def test_undoing_a_dictionary_change_leaves_a_later_change_alone(self):
        self.upload("f1r_Xq8.mca", ELIO)
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.post_code("Xq", "fors")
        self.undo()
        self.assertEqual(MeasurementNameCode.objects.get().family, "fors")

    def test_undoing_a_changed_family_leaves_a_later_change_alone(self):
        MeasurementNameCode.objects.create(user=self.editor, code="Xq", family="fors")
        self.upload("f1r_Xq8.mca", ELIO)
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.post_code("Xq", "ignore")
        self.undo()
        self.assertEqual(MeasurementNameCode.objects.get().family, "ignore")


class DictionaryTests(ReviewCase):
    def codes(self):
        return self.client.get(reverse("api-measurement-codes")).json()

    def test_crud_is_case_insensitive_and_per_user(self):
        url = reverse("api-measurement-codes")
        post = lambda payload: self.client.post(
            url, json.dumps(payload), content_type="application/json"
        )
        self.assertEqual(post({"code": "Ffsc", "family": "fors"}).status_code, 201)
        self.assertEqual(post({"code": "FFSC", "family": "ignore"}).status_code, 200)
        rows = self.codes()["codes"]
        self.assertEqual([(r["code"], r["family"]) for r in rows], [("Ffsc", "ignore")])
        self.assertEqual(post({"code": "x y", "family": "fors"}).status_code, 400)
        self.assertEqual(post({"code": "Zq", "family": "nonsense"}).status_code, 400)
        other = User.objects.create_user("dict_other", password="pw")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        MeasurementNameCode.objects.create(user=other, code="Ffsc", family="xrf")
        self.assertEqual(len(self.codes()["codes"]), 1)
        self.assertEqual(self.client.delete(url + "?code=ffsc").status_code, 200)
        self.assertEqual(self.codes()["codes"], [])
        self.assertEqual(self.client.delete(url + "?code=ffsc").status_code, 404)
        self.assertTrue(MeasurementNameCode.objects.filter(user=other).exists())

    def test_validate_codes_reproposes_the_files_it_unblocks(self):
        item = self.upload("f1r_Xq8.mca", ELIO)
        other = self.upload("Zz_f1r.mca", base.ELIO_NO_CAL)
        self.reviewed()
        self.assertEqual(self.item(item).cause, "unknown_codes")
        before = {i.id: self.fields(i) for i in (item, other)}
        response = self.act("validate_codes", [], {"Xq": "xrf"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["changed"], 1)
        item = self.item(item)
        self.assertEqual(str(item.proposed_analysis_id), self.target("xrf8"))
        self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertEqual(self.fields(other), before[other.id])
        self.assertEqual(
            MeasurementNameCode.objects.get(user=self.editor).family, "xrf"
        )
        self.undo()
        self.assertFalse(MeasurementNameCode.objects.exists())
        self.assertEqual(self.fields(item), before[item.id])

    def test_validate_codes_undo_restores_a_changed_family(self):
        MeasurementNameCode.objects.create(user=self.editor, code="Xq", family="fors")
        self.upload("f1r_Xq8.mca", ELIO)
        self.reviewed()
        self.act("validate_codes", [], {"xq": "xrf"})
        self.assertEqual(MeasurementNameCode.objects.get().family, "xrf")
        self.undo()
        self.assertEqual(MeasurementNameCode.objects.get().family, "fors")

    def test_a_dictionary_entry_is_used_by_the_next_prepare(self):
        MeasurementNameCode.objects.create(user=self.editor, code="Xq", family="xrf")
        item = self.upload("f1r_Xq8.mca", ELIO)
        self.reviewed()
        self.assertEqual(str(self.item(item).proposed_analysis_id), self.target("xrf8"))

    def test_validate_codes_refuses_a_bad_family(self):
        self.upload("f1r_Xq8.mca", ELIO)
        self.reviewed()
        self.assertEqual(
            self.act("validate_codes", [], {"Xq": "nope"}).status_code, 400
        )
        self.assertFalse(MeasurementNameCode.objects.exists())


class ReadingTests(ReviewCase):
    def prepared(self):
        self.upload("X7_f1r.mca", ELIO)
        self.upload("IR3_f1r.0", base.OPUS)
        self.upload("X10_f1r.mca", elio_mca(counts(1)))
        self.upload("X10_f1r_bis.mca", elio_mca(counts(2)))
        self.upload("Zz_f9v.mca", elio_mca(counts(8)))
        self.reviewed()

    def test_items_carry_analysis_technique_display_and_tokens(self):
        self.prepared()
        body = self.client.get(self.url("items")).json()
        self.assertEqual(body["total"], 5)
        self.assertFalse(body["ready_to_write"])
        row = next(r for r in body["items"] if r["name"] == "X7_f1r.mca")
        self.assertEqual(row["analysis"], {"id": self.target("xrf7"), "label": "X 7"})
        self.assertEqual(row["technique"]["preset"], "xrf")
        self.assertEqual(
            row["display"],
            {
                "config_id": XY_PRESETS["xrf"]["config_id"],
                "name": XY_PRESETS["xrf"]["name"],
                "source": "technique",
                "auto": True,
            },
        )
        self.assertTrue(row["tokens"])
        self.assertEqual(row["decision"], "ready")

    def test_items_filter_by_decision_state_cause_and_search(self):
        self.prepared()
        get = lambda **q: self.client.get(self.url("items"), q).json()
        self.assertEqual(get(decision="ready")["total"], 1)
        self.assertEqual(get(decision="pending")["total"], 4)
        self.assertEqual(get(state="prepared")["total"], 5)
        self.assertEqual(get(state="written")["total"], 0)
        self.assertEqual(get(state="nonsense").get("error"), "bad_request")
        self.assertEqual(get(cause="same_target")["total"], 2)
        self.assertEqual(get(q="IR3")["total"], 1)
        self.assertEqual(get(q="x 7")["total"], 1)
        self.assertEqual(get(q="NOPE")["total"], 0)
        self.assertEqual(get(cause="same_target", q="bis")["total"], 1)
        self.assertEqual(
            self.client.get(self.url("items"), {"group": "x"}).status_code, 400
        )

    def test_items_group_and_page(self):
        self.prepared()
        body = self.client.get(self.url("items"), {"group": "state"}).json()
        groups = [r["group"] for r in body["items"]]
        self.assertEqual(groups, sorted(groups))
        self.assertEqual(set(groups), {"ready", "pending"})
        self.assertEqual(
            self.client.get(self.url("items"), {"page": 2}).json()["items"], []
        )

    def test_causes_are_sorted_by_count_with_labels_and_actions(self):
        self.prepared()
        rows = self.client.get(self.url("causes")).json()
        self.assertEqual(rows[0]["cause"], "same_target")
        self.assertEqual((rows[0]["pending"], rows[0]["settled"]), (2, 0))
        self.assertIn("keep_replicas", rows[0]["actions"])
        self.assertEqual(
            rows[0]["label"], "Several files target the same analysis and role."
        )
        pending = [r["pending"] for r in rows]
        self.assertEqual(pending, sorted(pending, reverse=True))

    def near_name(self, **fields):
        return MeasurementItem.objects.create(
            run=self.run,
            origin="upload",
            source_name="X10.mca",
            sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            size=1,
            state="prepared",
            outcome="csv",
            cause="near_name",
            **fields,
        )

    def near_name_actions(self):
        rows = {r["cause"]: r for r in self.client.get(self.url("causes")).json()}
        return rows["near_name"]["actions"]

    def test_a_cause_offers_to_validate_only_what_has_an_analysis(self):
        self.reviewed()
        self.near_name(decision="pending")
        self.near_name(decision="ready", chosen_analysis_id=uuid.uuid4())
        self.assertEqual(self.near_name_actions(), ["assign"])
        self.near_name(decision="pending", proposed_analysis_id=uuid.uuid4())
        self.assertEqual(self.near_name_actions(), ["validate", "assign"])

    def test_a_settled_cause_stays_listed_and_undo_makes_it_pending_again(self):
        first = self.upload("X10_f1r.mca", elio_mca(counts(1)))
        second = self.upload("X10_f1r_bis.mca", elio_mca(counts(2)))
        self.reviewed()
        self.act("keep_replicas", [first, second])
        rows = {r["cause"]: r for r in self.client.get(self.url("causes")).json()}
        self.assertEqual(
            (rows["same_target"]["pending"], rows["same_target"]["settled"]), (0, 2)
        )
        listed = self.client.get(self.url("items"), {"cause": "same_target"}).json()
        self.assertEqual(
            sorted(r["decision"] for r in listed["items"]), ["ready", "ready"]
        )
        self.undo()
        rows = {r["cause"]: r for r in self.client.get(self.url("causes")).json()}
        self.assertEqual(
            (rows["same_target"]["pending"], rows["same_target"]["settled"]), (2, 0)
        )

    def test_labels_follow_the_run_language(self):
        self.upload("X10_f1r.mca", elio_mca(counts(1)))
        self.upload("X10_f1r_bis.mca", elio_mca(counts(2)))
        self.run.language = "fr"
        self.run.save()
        self.reviewed()
        rows = self.client.get(self.url("causes")).json()
        self.assertEqual(
            rows[0]["label"],
            "Plusieurs fichiers visent la même analyse et le même rôle.",
        )

    def test_ready_to_write_when_nothing_is_pending(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.assertTrue(self.client.get(self.url("items")).json()["ready_to_write"])
        self.act("set_aside", [item])
        self.assertTrue(self.client.get(self.url("items")).json()["ready_to_write"])

    def test_last_action_is_reported(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.assertIsNone(self.client.get(self.url("items")).json()["last_action"])
        self.act("set_aside", [item])
        last = self.client.get(self.url("items")).json()["last_action"]
        self.assertEqual((last["action"], last["items"]), ("set_aside", 1))


class PickerTests(ReviewCase):
    def test_counts_filters_and_proposal(self):
        self.stored_file(self.targets["xrf9"], "old.mca", elio_mca(counts(5)))
        item = self.upload("X7_f1r.mca", ELIO)
        self.upload("X7_f1r_b.mca", elio_mca(counts(6)))
        self.reviewed()
        get = lambda **q: self.client.get(self.url("analyses"), q).json()
        cards = {c["name"]: c for c in get(item=str(item.id))["analyses"]}
        self.assertEqual(cards["X 7"]["receives"], 2)
        self.assertTrue(cards["X 7"]["proposed"])
        self.assertFalse(cards["X 8"]["proposed"])
        self.assertEqual(cards["X 9"]["already"], 1)
        self.assertEqual(cards["X 9"]["receives"], 0)
        self.assertTrue(cards["X 9"]["same_format"])
        self.assertFalse(cards["X 7"]["same_format"])
        technique = get(technique="ftir")
        self.assertEqual([c["name"] for c in technique["analyses"]], ["IR 3"])
        self.assertEqual(technique["hidden"], len(cards) - 1)
        folio = get(folio="1r")
        self.assertTrue(folio["analyses"])
        self.assertTrue(all("f1r" in c["folios"] for c in folio["analyses"]))
        self.assertEqual(len(folio["analyses"]) + folio["hidden"], len(cards))
        nothing = get(folio="f9z")
        self.assertEqual((nothing["analyses"], nothing["hidden"]), ([], len(cards)))
        self.assertEqual(get(q="x 1")["analyses"][0]["name"], "X 10")

    def test_the_picker_reads_the_snapshot_not_the_database(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        from unittest import mock

        with mock.patch(
            "manuspectrum.measurement_files.catalogue.document_analyses",
            side_effect=AssertionError("database read"),
        ):
            body = self.client.get(self.url("analyses")).json()
        self.assertTrue(body["analyses"])

    def test_an_aside_file_does_not_count_as_received(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        self.act("set_aside", [item])
        cards = {
            c["name"]: c
            for c in self.client.get(self.url("analyses")).json()["analyses"]
        }
        self.assertEqual(cards["X 7"]["receives"], 0)


class PreviewTests(ReviewCase):
    def test_returns_the_csv_description_and_display(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        response = self.client.get(
            reverse("api-measurement-preview", args=[self.run.id, item.id])
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("private", response["Cache-Control"])
        body = response.json()
        self.assertEqual(
            body["csv"], staging.read(self.run.id, f"{item.id}-converted.csv").decode()
        )
        self.assertEqual(set(body["description"]), {"en", "fr"})
        self.assertEqual(body["display"]["config_id"], XY_PRESETS["xrf"]["config_id"])
        self.assertEqual(body["display"]["source"], "technique")

    def test_a_raw_only_item_has_no_csv(self):
        item = self.upload("X7_f1r.mca", elio_mca([1]))
        self.reviewed()
        body = self.client.get(
            reverse("api-measurement-preview", args=[self.run.id, item.id])
        ).json()
        self.assertIsNone(body["csv"])
        self.assertIsNone(body["description"])

    def test_a_lone_csv_previews_its_own_text(self):
        data = (base.CONTRACT / "xrf.csv").read_bytes()
        item = self.upload("lone.csv", data)
        self.reviewed()
        body = self.client.get(
            reverse("api-measurement-preview", args=[self.run.id, item.id])
        ).json()
        self.assertEqual(body["csv"], data.decode())

    def test_another_user_gets_a_bodyless_404_everywhere(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        other = User.objects.create_user("review_other", password="pw")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        for response in (
            self.client.get(
                reverse("api-measurement-preview", args=[self.run.id, item.id])
            ),
            self.client.get(self.url("items")),
            self.client.get(self.url("causes")),
            self.client.get(self.url("analyses")),
            self.act("set_aside", [item]),
            self.undo(),
        ):
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.content, b"")
        self.assertEqual(self.item(item).decision, "ready")

    def test_a_user_outside_the_group_is_refused(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        outsider = User.objects.create_user("review_plain", password="pw")
        self.client.force_login(outsider)
        response = self.client.get(
            reverse("api-measurement-preview", args=[self.run.id, item.id])
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            self.client.get(reverse("api-measurement-codes")).status_code, 403
        )


class CatalogueTests(ReviewCase):
    def test_every_cause_and_unreadable_code_has_a_french_translation(self):
        with translation.override("fr"):
            for table in (CAUSES, UNREADABLE_LABELS):
                for key, msgid in table.items():
                    text = translation.gettext(msgid)
                    self.assertNotEqual(text, msgid, key)

    def test_every_cause_with_actions_names_known_actions(self):
        for cause, actions in decisions.CAUSE_ACTIONS.items():
            self.assertIn(cause, CAUSES)
            self.assertTrue(set(actions) <= set(decisions.ACTIONS), cause)


SOURCES = ("writer.py", "prepare.py", "undo.py")


def _error_literals():
    root = __import__("pathlib").Path(writer.__file__).parent
    found = set(writer.WRITE_ERRORS) | set(prepare.TIMEOUT_ERRORS.values())
    found.add(undo.UNDO_FAILED)
    pattern = re.compile(r"(?:error\s*=\s*|Refused\(|\"failed\",\s*)\"([a-z_]+)\"")
    for name in SOURCES:
        found |= set(pattern.findall((root / name).read_text()))
    found -= {"", "failed"}
    return found


class LabelTests(FileMakers, ReviewCase):
    def test_every_reason_and_error_label_has_a_french_translation(self):
        with translation.override("fr"):
            for table in (REASON_LABELS, ERROR_LABELS):
                for key, msgid in table.items():
                    self.assertNotEqual(translation.gettext(msgid), msgid, key)

    def test_the_reason_table_names_every_contract_code(self):
        self.assertTrue(set(CONTRACT_CODES) <= set(REASON_LABELS))
        self.assertTrue({"no_reader", "no_series", "kept_raw"} <= set(REASON_LABELS))

    def test_the_error_table_names_every_error_the_server_writes(self):
        literals = _error_literals()
        self.assertTrue(
            {"prepare_timeout", "write_timeout", "type_not_allowed", "bytes_missing"}
            <= literals
        )
        self.assertEqual(literals - set(ERROR_LABELS), set())

    def lone_csv_row(self, data):
        item = self.upload("X7_f1r.csv", data)
        self.reviewed()
        rows = self.client.get(self.url("items")).json()["items"]
        return next(r for r in rows if r["id"] == str(item.id))

    def test_a_lone_csv_refused_for_non_finite_gets_the_contract_label(self):
        row = self.lone_csv_row(b"a,b\n1,1e999\n2,3\n")
        self.assertEqual((row["cause"], row["reason"]), ("csv_contract", "non_finite"))
        self.assertEqual(row["reason_label"], REASON_LABELS["non_finite"])
        self.assertNotEqual(row["reason_label"], UNREADABLE_LABELS["non_finite"])

    def test_the_reason_label_is_french_in_a_french_run(self):
        self.run.language = "fr"
        self.run.save()
        row = self.lone_csv_row(b"a,b\n1,2\n3\n")
        self.assertEqual(row["reason"], "row_length")
        with translation.override("fr"):
            expected = translation.gettext(REASON_LABELS["row_length"])
        self.assertEqual(row["reason_label"], expected)
        self.assertNotEqual(expected, REASON_LABELS["row_length"])

    def test_a_converter_code_keeps_its_own_label(self):
        item = self.unreadable()
        self.reviewed()
        rows = self.client.get(self.url("items")).json()["items"]
        row = next(r for r in rows if r["id"] == str(item.id))
        self.assertEqual(row["outcome"], "unreadable")
        self.assertEqual(row["reason_label"], UNREADABLE_LABELS[row["reason"]])

    def test_a_raw_only_too_large_item_has_no_reason_label(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        MeasurementItem.objects.filter(pk=item.pk).update(
            outcome="raw_only", reason="too_large"
        )
        rows = self.client.get(self.url("items")).json()["items"]
        row = next(r for r in rows if r["id"] == str(item.id))
        self.assertEqual(row["reason_label"], "")

    def test_a_failed_item_carries_its_error_label_in_the_run_language(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        MeasurementItem.objects.filter(pk=item.pk).update(
            state="failed", error="analysis_missing"
        )
        MeasurementItem.objects.filter(pk=item.pk).update(
            touched_at=self.run.created_at
        )
        type(self.run).objects.filter(pk=self.run.pk).update(language="fr")
        with translation.override("fr"):
            expected = translation.gettext(ERROR_LABELS["analysis_missing"])
        recent = self.client.get(reverse("api-measurement-run", args=[self.run.id]))
        first = recent.json()["recent"][0]
        self.assertEqual(
            (first["error"], first["error_label"]), ("analysis_missing", expected)
        )
        rows = self.client.get(self.url("items"), {"state": "failed"}).json()["items"]
        self.assertEqual(rows[0]["error_label"], expected)
        self.assertNotEqual(expected, ERROR_LABELS["analysis_missing"])
        files = self.client.get(self.url("files")).json()["items"]
        self.assertEqual(files[0]["error_label"], expected)

    def test_an_item_without_error_has_an_empty_label(self):
        self.upload("X7_f1r.mca", ELIO)
        self.reviewed()
        row = self.client.get(self.url("items")).json()["items"][0]
        self.assertEqual((row["error"], row["error_label"]), ("", ""))

    def test_content_family(self):
        item = self.upload("X7_f1r.mca", ELIO)
        plain = self.upload("zz.mca", b"nothing readable")
        self.reviewed()
        MeasurementItem.objects.filter(pk=item.pk).update(content_preset="xrf_channel")
        MeasurementItem.objects.filter(pk=plain.pk).update(content_preset="")
        rows = {r["id"]: r for r in self.client.get(self.url("items")).json()["items"]}
        self.assertEqual(rows[str(item.id)]["content_family"], "xrf")
        self.assertIsNone(rows[str(plain.id)]["content_family"])


class JournalTests(ReviewCase):
    def test_last_action_counts_the_journal(self):
        item = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        self.assertIsNone(self.client.get(self.url("items")).json()["last_action"])
        self.act("assign", [item], {"analysis_id": self.target("xrf7")})
        answer = self.act("set_aside", [item]).json()["last_action"]
        newest = MeasurementDecision.objects.first()
        self.assertEqual((answer["journal"], answer["id"]), (2, newest.pk))
        self.assertEqual(answer["action"], "set_aside")
        listed = self.client.get(self.url("items")).json()["last_action"]
        self.assertEqual(listed, answer)
        self.assertEqual(self.undo().json()["last_action"]["journal"], 1)
        self.assertIsNone(self.undo().json()["last_action"])


class AnalysisViewTests(ReviewCase):
    def listing(self, **query):
        return self.client.get(self.url("analyses"), query).json()

    def row(self, name, **query):
        return next(r for r in self.listing(**query)["analyses"] if r["name"] == name)

    def incoming(self, analysis, **fields):
        card = {
            c.name: c
            for c in catalogue.document_analyses(self.document.pk, self.editor)
        }["C raw"]
        return MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name="c.mca",
            sha256="e" * 64,
            size=3,
            source_file_id=card.files[0].file_id,
            source_analysis_id=analysis.pk,
            chosen_analysis_id=analysis.pk,
            outcome=fields.pop("outcome", "csv"),
            state=fields.pop("state", "prepared"),
            decision=fields.pop("decision", "ready"),
            **fields,
        )

    def test_totals_match_the_status_and_ignore_the_filters(self):
        status = catalogue.document_status(self.document.pk, self.editor)
        totals = self.listing()["totals"]
        self.assertEqual(totals["analyses"], status["analyses"])
        self.assertEqual(totals["complete_before"], status["complete"])
        self.assertEqual(totals["complete_after"], status["complete"])
        filtered = self.listing(q="zzzz")
        self.assertEqual(filtered["analyses"], [])
        self.assertEqual(filtered["totals"], totals)

    def test_a_ready_stored_csv_completes_its_analysis(self):
        before = self.listing()["totals"]["complete_before"]
        self.incoming(self.a_raw)
        body = self.listing()
        self.assertEqual(body["totals"]["complete_after"], before + 1)
        self.assertEqual(self.row("C raw")["after"], "complete")
        self.assertEqual(
            self.row("C raw")["files"],
            [{"name": "c.mca", "raw": True, "csv_twin": False}],
        )

    def test_a_pending_item_is_listed_but_does_not_count_after(self):
        item = self.incoming(self.a_raw, decision="pending")
        row = self.row("C raw")
        self.assertEqual(
            row["incoming"],
            [
                {
                    "id": str(item.id),
                    "name": "c.mca",
                    "decision": "pending",
                    "origin": "stored",
                    "state": "prepared",
                }
            ],
        )
        self.assertEqual(row["after"], "raw_without_csv")

    def test_written_items_keep_their_place(self):
        before = self.listing()["totals"]
        self.incoming(self.a_raw, state="written", written={"tiles": [{"role": "csv"}]})
        body = self.listing()
        self.assertEqual(len(self.row("C raw")["incoming"]), 1)
        self.assertEqual(
            body["totals"]["complete_after"], before["complete_before"] + 1
        )
        self.assertEqual(body["totals"]["complete_before"], before["complete_before"])
        self.assertEqual(body["totals"]["analyses"], before["analyses"])

    def test_a_failed_write_is_listed_but_adds_nothing(self):
        before = self.listing()["totals"]
        item = self.incoming(self.a_raw, state="failed")
        body = self.listing()
        row = self.row("C raw")
        self.assertEqual(row["after"], "raw_without_csv")
        self.assertEqual(
            row["incoming"],
            [
                {
                    "id": str(item.id),
                    "name": "c.mca",
                    "decision": "ready",
                    "origin": "stored",
                    "state": "failed",
                }
            ],
        )
        self.assertEqual(body["totals"]["complete_after"], before["complete_before"])

    def test_receives_counts_the_listed_files(self):
        self.incoming(self.a_raw, state="written", written={"tiles": [{"role": "csv"}]})
        row = self.row("C raw")
        self.assertEqual(row["receives"], len(row["incoming"]))
        self.assertEqual(row["receives"], 1)

    def test_an_aside_item_is_not_incoming(self):
        self.incoming(self.a_raw, decision="aside")
        self.assertEqual(self.row("C raw")["incoming"], [])
        self.assertEqual(self.row("C raw")["after"], "raw_without_csv")

    def test_a_queued_item_is_not_incoming(self):
        self.incoming(self.a_raw, state="queued")
        self.assertEqual(self.row("C raw")["incoming"], [])

    def test_a_non_editable_card_is_a_row_marked_so(self):
        body = self.listing()
        retired = next(r for r in body["analyses"] if r["name"] == "D retired")
        self.assertFalse(retired["editable"])
        self.assertTrue(self.row("C raw")["editable"])
        self.assertEqual(body["totals"]["analyses"], len(body["analyses"]))

    def test_a_query_changes_the_rows_not_the_totals(self):
        every = self.listing()
        some = self.listing(q="C raw")
        self.assertEqual([r["name"] for r in some["analyses"]], ["C raw"])
        self.assertEqual(some["totals"], every["totals"])


class GoldenTests(ReviewCase):
    """The review rows and the preview as the measurement routes answered before their builders were shared."""

    def answers(self):
        item = self.upload("X7_f1r.mca", ELIO)
        lone = self.upload("lone.csv", (base.CONTRACT / "xrf.csv").read_bytes())
        self.reviewed()
        listed = self.client.get(self.url("items")).json()
        preview = self.client.get(
            reverse("api-measurement-preview", args=[self.run.id, item.id])
        ).json()
        text = json.dumps([listed, preview])
        for key, stand_in in (
            (item.id, "<item>"),
            (lone.id, "<lone>"),
            (self.item(item).proposed_analysis_id, "<analysis>"),
        ):
            text = text.replace(str(key), stand_in)
        listed, preview = json.loads(text)
        return item, listed, preview

    def test_the_review_rows_keep_their_shape(self):
        _, listed, _ = self.answers()
        self.assertEqual(
            listed,
            {
                "items": [
                    {
                        "analysis": None,
                        "cause": "no_analysis",
                        "cause_label": "No analysis matches this file.",
                        "content_family": None,
                        "decision": "pending",
                        "display": {
                            "auto": False,
                            "config_id": None,
                            "name": None,
                            "source": "none",
                        },
                        "error": "",
                        "error_label": "",
                        "format": "csv",
                        "group": "",
                        "group_folio": "",
                        "id": "<lone>",
                        "name": "lone.csv",
                        "origin": "upload",
                        "outcome": "csv",
                        "paired_item_id": None,
                        "proposed_analysis_id": None,
                        "reason": "",
                        "reason_label": "",
                        "relative_dir": "",
                        "state": "prepared",
                        "technique": None,
                        "tokens": [
                            {"meaning": "word", "piece": "lone", "source": "name"}
                        ],
                    },
                    {
                        "analysis": {"id": "<analysis>", "label": "X 7"},
                        "cause": "",
                        "cause_label": "",
                        "content_family": "xrf",
                        "decision": "ready",
                        "display": {
                            "auto": True,
                            "config_id": XY_PRESETS["xrf"]["config_id"],
                            "name": XY_PRESETS["xrf"]["name"],
                            "source": "technique",
                        },
                        "error": "",
                        "error_label": "",
                        "format": "elio_mca",
                        "group": "",
                        "group_folio": "f1r",
                        "id": "<item>",
                        "name": "X7_f1r.mca",
                        "origin": "upload",
                        "outcome": "csv",
                        "paired_item_id": None,
                        "proposed_analysis_id": "<analysis>",
                        "reason": "",
                        "reason_label": "",
                        "relative_dir": "",
                        "state": "prepared",
                        "technique": {"label": "xrf", "preset": "xrf"},
                        "tokens": [
                            {"meaning": "code", "piece": "X7", "source": "common"},
                            {"meaning": "folio", "piece": "f1r", "source": "name"},
                        ],
                    },
                ],
                "last_action": None,
                "page": 1,
                "pages": 1,
                "ready_to_write": False,
                "total": 2,
            },
        )

    def test_the_preview_keeps_its_shape(self):
        item, _, preview = self.answers()
        self.assertEqual(
            set(preview), {"csv", "description", "display", "facts", "warnings"}
        )
        self.assertEqual(
            preview["csv"],
            staging.read(self.run.id, f"{item.id}-converted.csv").decode(),
        )
        self.assertEqual(
            preview["display"],
            {
                "config_id": XY_PRESETS["xrf"]["config_id"],
                "name": XY_PRESETS["xrf"]["name"],
                "config": preview["display"]["config"],
                "source": "technique",
            },
        )
        self.assertIsInstance(preview["display"]["config"], dict)
        self.assertEqual(preview["facts"], self.item(item).facts)
        self.assertEqual(preview["warnings"], self.item(item).warnings)
