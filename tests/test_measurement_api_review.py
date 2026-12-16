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
    matching,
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
from tests.measurement_invariants import assert_nothing_unasked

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
        self.assertEqual((item.decision, item.cause), ("ready", "unreadable_raw"))
        self.assertEqual(item.display_source, "none")
        self.assertEqual(
            self.changed_fields(before, item),
            {"chosen_analysis_id", "outcome", "reason", "decision"},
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
        for action in (["set_aside"], {"a": 1}):
            with self.subTest(action=action):
                response = self.client.post(
                    self.url("decisions"),
                    {"action": action, "item_ids": []},
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 400, response.content)


UNREAD = b"OMNI-like \xff\xfe\x00 stream"
PDF = b"%PDF-1.4\n%binary \xff\xfe\x00 stream"


class KeptNotMeasureTests(ReviewCase):
    """A file no converter recognises starts set aside; assigning it to an Analysis keeps it as it is.

    A document or an image stays aside.
    """

    def unread(self, name="notes.spa", data=UNREAD):
        return self.upload(name, data)

    def assign(self, item, key="xrf7"):
        return self.act("assign", [item], {"analysis_id": self.target(key)})

    def test_assigning_a_set_aside_file_keeps_it_raw_and_ready(self):
        item = self.unread()
        self.reviewed()
        self.assertEqual(
            (self.item(item).decision, self.item(item).cause),
            ("aside", "not_measure"),
        )
        response = self.assign(item)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual((body["changed"], body["skipped"]), (1, []))
        item = self.item(item)
        self.assertEqual(
            (item.outcome, item.reason, item.decision, item.cause),
            ("raw_only", decisions.KEPT_RAW, "ready", ""),
        )
        self.assertEqual(str(item.chosen_analysis_id), self.target("xrf7"))
        self.assertEqual((item.display_config_id, item.display_source), (None, "none"))

    def test_without_an_analysis_or_with_another_action_it_stays_settled(self):
        item = self.unread()
        self.reviewed()
        before = self.fields(item)
        cases = [
            ("assign", {"analysis_id": None}),
            ("validate", {}),
            ("set_aside", {}),
            ("restore_proposal", {}),
            ("raw_only", {}),
            ("keep_replicas", {}),
            ("add_anyway", {}),
            ("apply_display", {"none": True}),
        ]
        for action, params in cases:
            with self.subTest(action=action):
                response = self.act(action, [item], params)
                self.assertEqual(response.status_code, 422, response.content)
                self.assertEqual(self.fields(item), before)
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_the_skip_reason_is_settled_when_the_action_does_not_apply(self):
        item = self.unread()
        plain = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        response = self.act("raw_only", [item, plain])
        skipped = [(s["id"], s["reason"]) for s in response.json()["skipped"]]
        self.assertEqual(skipped, [(str(item.id), "settled")])

    def test_an_unknown_analysis_is_refused_and_changes_nothing(self):
        item = self.unread()
        self.reviewed()
        before = self.fields(item)
        response = self.act("assign", [item], {"analysis_id": str(uuid.uuid4())})
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (400, "unknown_analysis"),
        )
        self.assertEqual(self.fields(item), before)
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_bytes_the_analysis_already_holds_set_it_aside_as_in_database(self):
        self.stored_file(self.targets["xrf7"], "old.spa", UNREAD)
        item = self.unread()
        self.reviewed()
        response = self.assign(item)
        self.assertEqual(response.status_code, 200, response.content)
        item = self.item(item)
        self.assertEqual(
            (item.outcome, item.reason, item.decision, item.cause),
            ("raw_only", decisions.KEPT_RAW, "aside", "in_database"),
        )

    def test_a_file_held_by_another_analysis_does_not_block_it(self):
        self.stored_file(self.targets["xrf9"], "old.spa", UNREAD)
        item = self.unread()
        self.reviewed()
        self.assign(item)
        self.assertEqual(
            (self.item(item).cause, self.item(item).decision), ("", "ready")
        )

    def test_two_kept_files_for_one_analysis_are_same_target(self):
        first = self.unread("a.spa", UNREAD + b"1")
        second = self.unread("b.spa", UNREAD + b"2")
        self.reviewed()
        self.assign(first)
        self.assertEqual(self.item(first).decision, "ready")
        self.assign(second)
        for item in (first, second):
            item = self.item(item)
            self.assertEqual((item.cause, item.decision), ("same_target", "pending"))

    def test_undo_restores_the_item_exactly(self):
        item = self.unread()
        self.reviewed()
        original = self.fields(item)
        self.assign(item)
        self.assertNotEqual(self.fields(item), original)
        self.assertEqual(self.undo().json()["undone"], "assign")
        self.assertEqual(self.fields(item), original)
        self.assertEqual(self.item(item).chosen_analysis_id, None)

    def test_set_aside_then_assign_again_works(self):
        item = self.unread()
        self.reviewed()
        self.assign(item)
        self.assertEqual(self.act("set_aside", [item]).status_code, 200)
        self.assertEqual(self.item(item).decision, "aside")
        self.assertEqual(self.item(item).cause, "")
        response = self.assign(item, "xrf9")
        self.assertEqual(response.status_code, 200, response.content)
        item = self.item(item)
        self.assertEqual(
            (item.decision, str(item.chosen_analysis_id)),
            ("ready", self.target("xrf9")),
        )

    def test_restore_proposal_keeps_it_kept(self):
        item = self.unread()
        plain = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        self.act("assign", [item, plain], {"analysis_id": self.target("xrf9")})
        response = self.act("restore_proposal", [item, plain])
        skipped = [(s["id"], s["reason"]) for s in response.json()["skipped"]]
        self.assertEqual(skipped, [(str(item.id), "raw_only_kept")])
        kept = self.item(item)
        self.assertEqual((kept.outcome, kept.reason), ("raw_only", decisions.KEPT_RAW))
        self.assertEqual(str(kept.chosen_analysis_id), self.target("xrf9"))

    def test_a_batch_changes_the_unread_file_and_the_measurement_alike(self):
        item = self.unread()
        plain = self.upload("Zz_f1r.mca", ELIO)
        self.reviewed()
        response = self.act(
            "assign", [item, plain], {"analysis_id": self.target("xrf7")}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["skipped"], [])
        item, plain = self.item(item), self.item(plain)
        self.assertEqual(response.json()["changed"], 2)
        self.assertEqual(
            [(i.outcome, i.cause) for i in (item, plain)],
            [("raw_only", "same_target"), ("csv", "same_target")],
        )

    def test_a_document_or_an_image_stays_aside(self):
        items = [
            self.upload(name, PDF + name.encode())
            for name in ("report.pdf", "REPORT2.PDF", "notes.md", "page.rtf")
        ]
        png = self.upload("photo.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        self.reviewed()
        for item in [*items, png]:
            with self.subTest(name=item.source_name):
                before = self.fields(item)
                response = self.assign(item)
                self.assertEqual(response.status_code, 422, response.content)
                self.assertEqual(self.fields(item), before)
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_the_bytes_of_an_image_or_a_pdf_under_another_name_stay_aside(self):
        items = [
            self.upload("photo.spa", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32),
            self.upload("scan.spx", PDF + b"x"),
        ]
        self.reviewed()
        for item in items:
            with self.subTest(name=item.source_name):
                row = self.item(item)
                self.assertEqual(
                    (row.decision, row.cause, row.reason),
                    ("aside", "not_measure", "document_content"),
                )
                before = self.fields(item)
                response = self.assign(item)
                self.assertEqual(response.status_code, 422, response.content)
                self.assertEqual(self.fields(item), before)
        rows = self.client.get(
            reverse("api-measurement-items", args=[self.run.id])
        ).json()["items"]
        self.assertEqual({r["assignable"] for r in rows}, {False})
        self.assertTrue(all(r["reason_label"] for r in rows))

    def test_a_row_says_whether_it_can_go_to_an_analysis(self):
        unread, pdf = self.unread(), self.upload("report.pdf", PDF)
        self.reviewed()
        rows = self.client.get(
            reverse("api-measurement-items", args=[self.run.id])
        ).json()["items"]
        self.assertEqual(
            {row["id"]: row["assignable"] for row in rows},
            {str(unread.id): True, str(pdf.id): False},
        )

    def test_the_batch_run_is_ready_to_write(self):
        item = self.unread()
        self.reviewed()
        self.assertTrue(decisions.ready_to_write(self.run))
        self.assign(item)
        self.assertTrue(decisions.ready_to_write(self.run))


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
        with mock.patch.object(matching, "_list_codes", return_value={"fors": "fors"}):
            body = self.client.get(reverse("api-measurement-codes")).json()
        self.assertIn({"code": "FORS", "family": "fors"}, body["common"])
        self.assertIn({"code": "X", "family": "xrf"}, body["common"])
        self.assertEqual(
            [c["code"] for c in body["common"]],
            sorted(c["code"] for c in body["common"]),
        )
        self.assertEqual(body["codes"], [])
        self.assertEqual(
            body["family_words"]["mass_spec"]["fr"], "Spectrométrie de masse"
        )
        self.assertEqual(set(body["family_words"]), set(decisions.FAMILIES))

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
            rows[0]["label"],
            "Several files are assigned to the same analysis and role.",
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
            "Plusieurs fichiers sont affectés à la même analyse pour le même rôle.",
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
    def test_a_search_does_not_compute_the_creation_offer(self):
        self.reviewed()
        url = self.url("analyses")
        with mock.patch.object(
            views, "_creation", return_value={"graph_id": "g"}
        ) as spy:
            plain = self.client.get(url).json()
            searched = self.client.get(url, {"q": "x"}).json()
            refreshed = self.client.get(url, {"refresh": str(uuid.uuid4())}).json()
        self.assertEqual(plain["create"], {"graph_id": "g"})
        self.assertIsNone(searched["create"])
        self.assertEqual(refreshed["create"], {"graph_id": "g"})
        self.assertEqual(spy.call_count, 2)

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
                        "assignable": True,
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
                        "assignable": True,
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


class ChoicesCase(ReviewCase):
    def files(self, count):
        items = [
            self.upload(f"Zz{n}_f1r.mca", elio_mca(counts(n))) for n in range(count)
        ]
        self.reviewed()
        return items

    def assign(self, items, key):
        response = self.act("assign", items, {"analysis_id": self.target(key)})
        self.assertEqual(response.status_code, 200, response.content)

    def listing(self):
        response = self.client.get(self.url("decisions"))
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def undo_body(self, **body):
        return self.client.post(
            self.url("decisions-undo"),
            json.dumps(body),
            content_type="application/json",
        )

    def newest_id(self):
        return self.run.decisions.first().pk

    def remove(self, decision, last="newest", **extra):
        last = self.newest_id() if last == "newest" else last
        return self.undo_body(decision=decision.pk, last=last, **extra)

    def remove_all(self, last="newest"):
        last = self.newest_id() if last == "newest" else last
        return self.undo_body(all=True, last=last)

    def decision_of(self, action, nth=0):
        return MeasurementDecision.objects.filter(action=action)[nth]

    def journal(self):
        return [
            (d.pk, d.action, sorted(d.before.get("items", {})), d.before.get("codes"))
            for d in self.run.decisions.all()
        ]

    def all_fields(self, items):
        return {i.pk: self.fields(i) for i in items}


class ChoicesListTests(ChoicesCase):
    def test_the_list_is_empty_before_any_choice(self):
        self.files(1)
        self.assertEqual(self.listing(), {"decisions": [], "total": 0})

    def test_the_list_holds_each_choice_newest_first(self):
        first, second = self.files(2)
        self.assign([first], "xrf7")
        self.act("set_aside", [second])
        data = self.listing()
        newest, oldest = MeasurementDecision.objects.all()
        self.assertEqual(data["total"], 2)
        self.assertEqual(
            data["decisions"],
            [
                {
                    "id": newest.pk,
                    "action": "set_aside",
                    "items": 1,
                    "codes": 0,
                    "names": [second.source_name],
                    "analysis": None,
                    "created_at": newest.created_at.isoformat(),
                    "removable": True,
                },
                {
                    "id": oldest.pk,
                    "action": "assign",
                    "items": 1,
                    "codes": 0,
                    "names": [first.source_name],
                    "analysis": "X 7",
                    "created_at": oldest.created_at.isoformat(),
                    "removable": True,
                },
            ],
        )

    def test_the_names_are_the_first_three_in_name_order(self):
        items = self.files(4)
        self.act("set_aside", items)
        row = self.listing()["decisions"][0]
        self.assertEqual(row["items"], 4)
        self.assertEqual(row["names"], sorted(i.source_name for i in items)[:3])

    def test_the_analysis_is_the_one_the_choice_led_to_after_a_later_choice(self):
        first, second = self.files(2)
        self.assign([first, second], "xrf7")
        self.assign([first], "xrf8")
        rows = self.listing()["decisions"]
        self.assertEqual([r["analysis"] for r in rows], ["X 8", "X 7"])

    def test_an_assign_to_nothing_names_no_analysis(self):
        (item,) = self.files(1)
        self.assign([item], "xrf7")
        self.act("assign", [item], {"analysis_id": None})
        self.assertIsNone(self.listing()["decisions"][0]["analysis"])

    def test_a_dictionary_choice_counts_its_codes(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.assertEqual(self.listing()["decisions"][0]["codes"], 1)

    def test_the_list_is_bounded_and_says_how_many_there_are(self):
        items = self.files(3)
        for item in items:
            self.act("set_aside", [item])
            self.act("restore_proposal", [item])
        with mock.patch.object(decisions, "LIST_LIMIT", 4):
            data = self.listing()
        self.assertEqual((len(data["decisions"]), data["total"]), (4, 6))
        self.assertEqual(
            data["decisions"][0]["id"], MeasurementDecision.objects.first().pk
        )

    def test_the_number_of_queries_does_not_grow_with_the_choices(self):
        items = self.files(4)
        self.assign(items[:1], "xrf7")
        with CaptureQueriesContext(connection) as one:
            self.listing()
        for item in items[1:]:
            self.assign([item], "xrf8")
            self.act("set_aside", [item])
        with CaptureQueriesContext(connection) as several:
            self.listing()
        self.assertEqual(len(one), len(several))

    def test_another_user_and_an_unknown_run_get_a_404(self):
        self.files(1)
        stranger = User.objects.create_user("stranger", password="x")
        stranger.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(self.url("decisions")).status_code, 404)
        self.client.force_login(self.editor)
        missing = reverse("api-measurement-decisions", args=[uuid.uuid4()])
        self.assertEqual(self.client.get(missing).status_code, 404)


class ReplayTests(FileMakers, ChoicesCase):
    def stamp(self):
        return [(d.pk, d.action, d.created_at) for d in self.run.decisions.all()]

    def test_removing_the_older_leaves_the_newer_as_it_was_and_keeps_the_journal(self):
        first, second = self.files(2)
        original = self.fields(first)
        self.act("set_aside", [first])
        self.act("set_aside", [second])
        after_second = self.fields(second)
        newer = self.run.decisions.first()
        newer_stamp = (newer.pk, newer.created_at)
        response = self.remove(self.run.decisions.last())
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(
            (data["undone"], data["undone_count"], data["dropped"]),
            ("set_aside", 1, 0),
        )
        self.assertNotIn("also", data)
        self.assertEqual(self.fields(first), original)
        self.assertEqual(self.fields(second), after_second)
        (kept,) = self.run.decisions.all()
        self.assertEqual((kept.pk, kept.created_at), newer_stamp)
        self.assertEqual(list(kept.before["items"]), [str(second.pk)])

    def test_the_same_file_decided_again_is_replayed_on_the_restored_state(self):
        (item,) = self.files(1)
        self.assign([item], "xrf7")
        self.act("set_aside", [item])
        later = self.run.decisions.first()
        data = self.remove(self.run.decisions.last()).json()
        self.assertEqual((data["undone_count"], data["dropped"]), (1, 0))
        self.assertEqual(self.item(item).decision, "aside")
        self.assertIsNone(self.item(item).chosen_analysis_id)
        (kept,) = self.run.decisions.all()
        self.assertEqual(kept.pk, later.pk)
        self.assertEqual(kept.before["items"][str(item.pk)]["decision"], "pending")

    def test_a_replayed_decision_that_changes_nothing_is_dropped(self):
        (item,) = self.files(1)
        original = self.fields(item)
        self.act("set_aside", [item])
        self.act("restore_proposal", [item])
        data = self.remove(self.run.decisions.last()).json()
        self.assertEqual((data["undone_count"], data["dropped"]), (2, 1))
        self.assertEqual(self.fields(item), original)
        self.assertEqual(self.run.decisions.count(), 0)

    def test_a_replay_refused_by_the_server_refuses_the_whole_removal(self):
        first, second = self.files(2)
        self.act("set_aside", [first])
        self.act("set_aside", [second])
        snapshot = (self.all_fields([first, second]), self.journal())

        def refuse(run, action, ids, params, *skip):
            raise decisions.ActionError("unknown_analysis")

        with mock.patch.object(decisions, "_run_action", refuse):
            response = self.remove(self.run.decisions.last())
        self.assertEqual(
            (response.status_code, response.json()["error"]), (409, "cannot_replay")
        )
        self.assertEqual((self.all_fields([first, second]), self.journal()), snapshot)

    def test_a_validation_is_not_cancelled_by_removing_a_later_decision(self):
        (item,) = self.files(1)
        self.assign([item], "blank")
        self.act("validate", [item])
        validated = self.fields(item)
        self.act("set_aside", [item])
        self.remove(self.run.decisions.first())
        self.assertEqual(self.fields(item), validated)

    def test_a_removal_never_leaves_two_ready_files_on_one_analysis(self):
        first = self.upload("X7_f1r.mca", elio_mca(counts(1)))
        second = self.upload("X7_f1r_bis.mca", elio_mca(counts(2)))
        self.reviewed()
        originals = self.all_fields([first, second])
        self.act("keep_replicas", [second])
        self.assign([first], "xrf8")
        self.remove(self.run.decisions.last())
        self.assertEqual(
            (self.item(second).cause, self.item(second).decision),
            ("same_target", "pending"),
        )
        self.undo()
        self.assertEqual(self.all_fields([first, second]), originals)

    def test_an_undo_after_a_removal_never_settles_a_conflict_by_itself(self):
        first = self.upload("X7_f1r.mca", elio_mca(counts(1)))
        second = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        originals = self.all_fields([first, second])
        self.assign([first], "xrf8")
        self.assign([second], "xrf7")
        self.act("set_aside", [second])
        self.remove(self.run.decisions.last())
        self.undo()
        rows = [self.item(first), self.item(second)]
        self.assertNotEqual([(r.cause, r.decision) for r in rows], [("", "ready")] * 2)
        self.remove_all()
        self.assertEqual(self.all_fields([first, second]), originals)

    def test_an_unreadable_raw_is_never_pending_without_a_cause(self):
        first = self.unreadable("X7_f1r.mca", 1)
        second = self.unreadable("X7_f1r_bis.mca", 2)
        self.reviewed()
        self.act("set_aside", [first])
        self.act("raw_only", [second])
        self.undo()
        for item in (first, second):
            row = self.item(item)
            self.assertFalse(
                row.decision == "pending" and row.cause == "", item.source_name
            )

    def test_assigning_an_unreadable_raw_asks_for_what_to_do_with_it(self):
        item = self.unreadable("X7_f1r.mca", 1)
        self.reviewed()
        self.assign([item], "xrf8")
        row = self.item(item)
        self.assertEqual((row.cause, row.decision), ("unreadable_raw", "pending"))

    def test_set_everything_aside_replays_the_files_it_was_recorded_with(self):
        a, b, c = self.files(3)
        self.assign([a], "xrf7")
        response = self.client.post(
            self.url("decisions"),
            json.dumps({"action": "set_aside", "all_pending": True}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        recorded = self.run.decisions.first().before["selected"]
        self.assertEqual(sorted(recorded), sorted(str(i.pk) for i in (b, c)))
        self.remove(self.run.decisions.last())
        self.assertEqual(self.item(a).decision, "pending")
        for item in (b, c):
            self.assertEqual(self.item(item).decision, "aside")

    def test_a_decision_without_what_it_needs_to_replay_is_refused(self):
        first, second = self.files(2)
        self.act("set_aside", [first])
        self.act("set_aside", [second])
        newest = self.run.decisions.first()
        before = dict(newest.before)
        before.pop("params")
        before.pop("selected")
        newest.before = before
        newest.save()
        snapshot = self.all_fields([first, second])
        response = self.remove(self.run.decisions.last())
        self.assertEqual(
            (response.status_code, response.json()["error"]), (409, "old_decision")
        )
        self.assertEqual(self.all_fields([first, second]), snapshot)
        self.assertEqual(self.run.decisions.count(), 2)
        self.assertEqual(self.remove(newest).status_code, 200)
        self.assertEqual(self.remove_all().status_code, 200)

    def test_every_decision_records_what_it_takes_to_replay_it(self):
        a, b = self.files(2)
        self.assign([a], "xrf7")
        self.act("apply_display", [a], {"config_id": str(self.config("xrf"))})
        self.act("set_aside", [b])
        rows = {d.action: d.before for d in self.run.decisions.all()}
        self.assertEqual(rows["assign"]["params"], {"analysis_id": self.target("xrf7")})
        self.assertEqual(rows["assign"]["selected"], [str(a.pk)])
        self.assertEqual(
            rows["apply_display"]["params"], {"config_id": str(self.config("xrf"))}
        )
        json.dumps(rows)

    def test_a_pair_goes_back_together_and_is_a_rival_in_the_replay(self):
        raw, csv = self.pair()
        other = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        originals = self.all_fields([raw, csv, other])
        self.act("set_aside", [raw])
        self.assign([other], "xrf7")
        self.remove(self.run.decisions.last())
        for item in (raw, csv, other):
            self.assertEqual(self.item(item).cause, "same_target", item.source_name)
        self.remove_all()
        self.assertEqual(self.all_fields([raw, csv, other]), originals)

    def test_a_kept_not_measure_file_and_a_raw_only_come_back(self):
        item = self.upload("notes.spa", UNREAD)
        other = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        originals = self.all_fields([item, other])
        self.assign([item], "xrf7")
        self.act("raw_only", [other])
        self.remove(self.run.decisions.last())
        self.assertEqual(self.fields(item), originals[item.pk])
        self.assertEqual(self.item(other).outcome, "raw_only")
        self.remove_all()
        self.assertEqual(self.all_fields([item, other]), originals)

    def test_a_dictionary_choice_is_removed_and_the_later_decision_replayed(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        other = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.act("set_aside", [other])
        data = self.remove(self.run.decisions.last()).json()
        self.assertEqual(data["undone"], "validate_codes")
        self.assertEqual(MeasurementNameCode.objects.count(), 0)
        self.assertEqual(self.item(other).decision, "aside")

    def test_a_code_changed_elsewhere_is_left_alone_by_the_undo_and_the_replay(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.act("validate_codes", [], {"Xq": "ignore"})
        MeasurementNameCode.objects.filter(code="Xq").update(family="fors")
        data = self.remove(self.run.decisions.last()).json()
        self.assertEqual((data["undone_count"], data["dropped"]), (2, 1))
        self.assertEqual(MeasurementNameCode.objects.get().family, "fors")

    def test_do_then_remove_is_the_identity(self):
        a, b, c = self.files(3)
        self.assign([a], "xrf7")
        before = self.all_fields([a, b, c])
        for action, items, params in (
            ("set_aside", [b, c], {}),
            ("assign", [b], {"analysis_id": self.target("xrf7")}),
            ("raw_only", [c], {}),
        ):
            self.act(action, items, params)
            self.remove(self.run.decisions.first())
            self.assertEqual(self.all_fields([a, b, c]), before, action)


class RemoveAllTests(FileMakers, ChoicesCase):
    def test_all_gives_the_state_right_after_the_read(self):
        a, b, c = self.files(3)
        originals = self.all_fields([a, b, c])
        self.act("set_aside", [a])
        self.assign([b], "xrf7")
        self.assign([c], "xrf7")
        self.act("apply_display", [b], {"none": True})
        data = self.remove_all().json()
        self.assertEqual((data["undone_count"], data["dropped"]), (4, 0))
        self.assertEqual(self.all_fields([a, b, c]), originals)
        self.assertEqual(MeasurementDecision.objects.count(), 0)
        self.assertIsNone(data["last_action"])

    def test_all_takes_the_dictionary_back_too(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.remove_all()
        self.assertEqual(MeasurementNameCode.objects.count(), 0)

    def test_all_goes_beyond_the_listed_decisions(self):
        items = self.files(3)
        originals = self.all_fields(items)
        for item in items:
            self.act("set_aside", [item])
            self.act("restore_proposal", [item])
        with mock.patch.object(decisions, "LIST_LIMIT", 2):
            self.assertEqual(len(self.listing()["decisions"]), 2)
            data = self.remove_all().json()
        self.assertEqual(data["undone_count"], 6)
        self.assertEqual(self.all_fields(items), originals)

    def test_all_with_a_written_item_changes_nothing(self):
        first, second = self.files(2)
        self.act("set_aside", [first])
        self.act("set_aside", [second])
        MeasurementItem.objects.filter(pk=first.pk).update(state="written")
        response = self.remove_all()
        self.assertEqual(
            (response.status_code, response.json()["error"]), (409, "written")
        )
        self.assertEqual(MeasurementDecision.objects.count(), 2)


class RemoveRefusalTests(FileMakers, ChoicesCase):
    def setUp(self):
        super().setUp()
        self.first, self.second = self.files(2)
        self.act("set_aside", [self.first])
        self.act("set_aside", [self.second])
        self.snapshot = (self.journal(), self.all_fields([self.first, self.second]))

    def refused(self, response, status, code):
        self.assertEqual(
            (response.status_code, response.json()["error"]), (status, code)
        )
        self.assertEqual(
            (self.journal(), self.all_fields([self.first, self.second])),
            self.snapshot,
        )

    def test_a_newer_decision_elsewhere_refuses(self):
        older = MeasurementDecision.objects.last()
        self.refused(self.remove(older, last=older.pk), 409, "journal_changed")
        self.refused(self.remove_all(last=older.pk), 409, "journal_changed")

    def test_a_written_item_of_the_decision_refuses(self):
        MeasurementItem.objects.filter(pk=self.first.pk).update(state="written")
        older = MeasurementDecision.objects.last()
        response = self.remove(older)
        self.assertEqual(
            (response.status_code, response.json()["error"]), (409, "written")
        )
        self.assertEqual(MeasurementDecision.objects.count(), 2)
        self.assertEqual(self.item(self.second).decision, "aside")

    def test_a_decision_of_another_run_is_unknown(self):
        foreign_run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.document.pk,
            language="en",
            state="review",
        )
        foreign = MeasurementDecision.objects.create(
            run=foreign_run, action="set_aside", before={"items": {}}
        )
        self.refused(
            self.remove(foreign, last=self.run.decisions.first().pk),
            404,
            "unknown_decision",
        )
        self.refused(
            self.undo_body(decision=999999999, last=self.newest_id()),
            404,
            "unknown_decision",
        )

    def test_a_malformed_body_is_a_bad_request(self):
        newest = self.newest_id()
        for body in (
            {"decision": "x"},
            {"decision": True},
            {"decision": newest, "last": "x"},
            {"all": False},
            {"all": "yes"},
            {"decision": newest, "all": True},
            {"to": newest},
        ):
            self.refused(self.undo_body(**body), 400, "bad_request")
        raw = self.client.post(
            self.url("decisions-undo"), "[1]", content_type="application/json"
        )
        self.assertEqual(raw.status_code, 400)

    def test_it_is_refused_outside_review(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        response = self.remove(MeasurementDecision.objects.last())
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (409, "run_not_in_review"),
        )

    def test_without_a_body_it_still_takes_the_newest(self):
        data = self.undo().json()
        self.assertEqual((data["undone"], data["undone_count"]), ("set_aside", 1))
        self.assertEqual(self.item(self.second).decision, "pending")
        self.assertEqual(self.item(self.first).decision, "aside")


class ToConfirmTests(FileMakers, ChoicesCase):
    def test_a_name_with_a_letter_after_its_number_is_proposed_to_be_confirmed(self):
        item = self.upload("f1r_XRF_07_000x.mca", elio_mca(counts(1)))
        self.reviewed()
        row = self.item(item)
        self.assertEqual(
            (row.cause, row.decision, str(row.proposed_analysis_id)),
            ("to_confirm", "pending", self.target("xrf7")),
        )
        self.assertEqual(row.display_config_id, self.config("xrf"))

    def test_two_numbers_for_one_family_and_one_analysis_are_to_be_confirmed(self):
        item = self.upload("f1r_XRF_07_XRF_77.mca", elio_mca(counts(1)))
        self.reviewed()
        row = self.item(item)
        self.assertEqual(
            (row.cause, str(row.proposed_analysis_id)),
            ("to_confirm", self.target("xrf7")),
        )

    def test_validating_clears_the_cause_and_makes_the_file_ready(self):
        item = self.upload("f1r_XRF_07_000x.mca", elio_mca(counts(1)))
        self.reviewed()
        self.assertEqual(self.act("validate", [item]).status_code, 200)
        row = self.item(item)
        self.assertEqual((row.cause, row.decision), ("", "ready"))
        self.undo()
        self.assertEqual(self.item(item).cause, "to_confirm")

    def test_validating_many_files_to_one_analysis_asks_about_the_replicas(self):
        items = [
            self.upload(f"f1r_XRF_07_000{letter}.mca", elio_mca(counts(n)))
            for n, letter in enumerate("abcdefghij")
        ]
        self.reviewed()
        self.assertEqual(self.act("validate", items).status_code, 200)
        for item in items:
            row = self.item(item)
            self.assertEqual((row.cause, row.decision), ("same_target", "pending"))
        self.act("keep_replicas", items)
        for item in items:
            self.assertEqual(self.item(item).decision, "ready")

    def test_a_technique_mismatch_still_wins(self):
        item = self.upload("F7a_f1r.mca", elio_mca(counts(1)))
        self.reviewed()
        self.assertEqual(self.item(item).cause, "format_vs_technique")

    def test_a_pair_follows_the_validation(self):
        raw = self.unreadable("f1r_XRF_07_000x.mca", 1)
        csv = self.upload(
            "f1r_XRF_07_000x.csv", (base.CONTRACT / "xrf.csv").read_bytes()
        )
        self.reviewed()
        self.assertEqual(self.item(csv).cause, "to_confirm")
        self.act("validate", [csv])
        for item in (raw, csv):
            row = self.item(item)
            self.assertEqual((row.cause, row.decision), ("", "ready"), item.source_name)

    def test_the_cause_lists_its_actions_in_order(self):
        self.upload("f1r_XRF_07_000x.mca", elio_mca(counts(1)))
        self.reviewed()
        rows = {r["cause"]: r for r in self.client.get(self.url("causes")).json()}
        self.assertEqual(
            rows["to_confirm"]["actions"], ["validate", "assign", "set_aside"]
        )
        self.assertEqual(
            rows["to_confirm"]["label"],
            "The file name closely matches one analysis: confirmation required.",
        )

    def test_a_validation_is_replayed_after_an_earlier_removal(self):
        first = self.upload("f1r_XRF_07_000x.mca", elio_mca(counts(1)))
        second = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.act("set_aside", [second])
        self.act("validate", [first])
        self.remove(self.run.decisions.last())
        self.assertEqual(
            (self.item(first).cause, self.item(first).decision), ("", "ready")
        )
        self.assertEqual(self.item(second).decision, "pending")


class AnswerGuardTests(FileMakers, ChoicesCase):
    def where(self, item):
        item = self.item(item)
        target = item.chosen_analysis_id or item.proposed_analysis_id
        key = next((k for k, v in self.targets.items() if v.pk == target), None)
        return (key, item.cause, item.decision)

    def test_a_validation_is_not_replayed_on_another_analysis(self):
        item = self.upload("f1r_XRF_07_000x.mca", elio_mca(counts(1)))
        self.reviewed()
        self.assertEqual(self.where(item), ("xrf7", "to_confirm", "pending"))
        self.assign([item], "blank")
        self.act("validate", [item])
        data = self.remove(self.run.decisions.last()).json()
        self.assertEqual(self.where(item), ("xrf7", "to_confirm", "pending"))
        self.assertEqual((data["dropped"], data["asked_again"]), (1, 1))

    def test_add_anyway_is_not_replayed_on_another_analysis(self):
        self.stored_file(self.targets["xrf9"], "old.MCA", elio_mca(counts(5)))
        self.stored_file(self.targets["xrf8"], "old.MCA", elio_mca(counts(6)))
        item = self.upload("X9_f1r.mca", elio_mca(counts(9)))
        self.reviewed()
        self.assertEqual(self.where(item), ("xrf9", "already_provided", "pending"))
        self.assign([item], "xrf8")
        self.act("add_anyway", [item])
        self.assertEqual(self.item(item).decision, "ready")
        self.remove(self.run.decisions.last())
        self.assertEqual(self.where(item), ("xrf9", "already_provided", "pending"))

    def test_keep_replicas_is_not_replayed_on_other_files(self):
        first = self.upload("X7_f1r.mca", elio_mca(counts(1)))
        second = self.upload("X7_f1r_bis.mca", elio_mca(counts(2)))
        third = self.upload("X8_f1r.mca", elio_mca(counts(3)))
        self.reviewed()
        self.assign([first], "xrf8")
        self.act("keep_replicas", [first, third])
        self.remove(self.run.decisions.last())
        self.assertEqual(self.where(first), ("xrf7", "same_target", "pending"))
        self.assertEqual(self.where(second), ("xrf7", "same_target", "pending"))
        self.assertEqual(self.where(third), ("xrf8", "", "ready"))

    def test_a_replay_skips_a_file_already_written_instead_of_refusing(self):
        first = self.upload("X7_f1r.mca", elio_mca(counts(1)))
        second = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        third = self.upload("X8_f1r.mca", elio_mca(counts(3)))
        self.reviewed()
        self.assign([second], "blank")
        self.act("set_aside", [third])
        self.act("validate", [first, second])
        MeasurementItem.objects.filter(pk=first.pk).update(state="written")
        aside = [d for d in self.run.decisions.all() if d.action == "set_aside"][0]
        response = self.remove(aside)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotEqual(self.item(third).decision, "aside")
        self.assertEqual(self.item(second).decision, "ready")


class SharedRawHelperTests(FileMakers, ChoicesCase):
    def test_validating_an_unreadable_raw_asks_what_to_do_with_it(self):
        item = self.unreadable("f1r_XRF_07_000x.mca", 1)
        self.reviewed()
        self.assertEqual(self.item(item).cause, "to_confirm")
        self.act("validate", [item])
        row = self.item(item)
        self.assertEqual((row.cause, row.decision), ("unreadable_raw", "pending"))

    def test_a_file_whose_csv_is_too_large_is_asked_about_again(self):
        item = self.upload("f1r_XRF_07_000x.mca", elio_mca(counts(1)))
        with mock.patch.object(prepare, "fits_viewer", return_value=False):
            self.reviewed()
        self.assertEqual(self.item(item).outcome, "raw_only")
        self.act("validate", [item])
        row = self.item(item)
        self.assertEqual((row.cause, row.decision), ("too_large", "pending"))
        self.act("set_aside", [item])
        self.act("restore_proposal", [item])
        self.assign([item], "xrf8")
        self.assertEqual(self.item(item).cause, "too_large")

    def pair_with_a_stored_raw(self):
        self.stored_file(self.targets["xrf7"], "old.MCA", elio_mca(counts(5)))
        raw = self.unreadable("f1r_XRF_07_000x.mca", 1)
        csv = self.upload(
            "f1r_XRF_07_000x.csv", (base.CONTRACT / "xrf.csv").read_bytes()
        )
        self.reviewed()
        return raw, csv

    def validate_pair(self, first):
        raw, csv = self.pair_with_a_stored_raw()
        for member in (raw, csv):
            self.assertEqual(self.item(member).cause, "to_confirm")

        def order(items, key=None):
            items = list(items)
            if items and hasattr(items[0], "source_name"):
                return sorted(
                    items,
                    key=lambda i: i.source_name.endswith(".csv") != (first == "csv"),
                )
            return sorted(items)

        with mock.patch.object(decisions, "sorted", order, create=True):
            self.act("validate", [raw, csv])
        for member in (raw, csv):
            row = self.item(member)
            self.assertEqual(
                (row.cause, row.decision),
                ("already_provided", "pending"),
                (first, member.source_name),
            )

    def test_validating_a_pair_raw_first_asks_about_the_stored_raw(self):
        self.validate_pair("raw")

    def test_validating_a_pair_csv_first_asks_about_the_stored_raw(self):
        self.validate_pair("csv")


class CodesRecordTests(FileMakers, ChoicesCase):
    def codes(self):
        return dict(
            MeasurementNameCode.objects.filter(user=self.run.user).values_list(
                "code", "family"
            )
        )

    def test_a_second_removal_cannot_bring_back_a_code_changed_elsewhere(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        first = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        second = self.upload("Zy_f1r.mca", elio_mca(counts(3)))
        self.reviewed()
        self.act("set_aside", [first])
        self.act("set_aside", [second])
        self.act("validate_codes", [], {"Xq": "xrf", "Yy": "fors"})
        MeasurementNameCode.objects.filter(code="Xq").update(family="raman")
        self.remove(self.run.decisions.last())
        replayed = self.run.decisions.get(action="validate_codes")
        self.assertEqual(replayed.before["params"], {"Yy": "fors"})
        self.assertEqual(self.codes(), {"Xq": "raman", "Yy": "fors"})
        self.remove(self.run.decisions.last())
        self.assertEqual(self.codes(), {"Xq": "raman", "Yy": "fors"})

    def test_a_code_the_decision_left_as_it_was_is_still_recorded(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        other = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        MeasurementNameCode.objects.create(user=self.run.user, code="Xq", family="xrf")
        self.act("set_aside", [other])
        self.act("validate_codes", [], {"Xq": "xrf", "Yy": "fors"})
        row = self.run.decisions.first()
        self.assertEqual(row.before["codes_written"], {"Xq": "xrf", "Yy": "fors"})
        MeasurementNameCode.objects.filter(code="Xq").update(family="raman")
        self.remove(self.run.decisions.last())
        self.assertEqual(self.codes().get("Xq"), "raman")

    def test_a_code_deleted_elsewhere_is_not_created_again(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        other = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.act("set_aside", [other])
        self.act("validate_codes", [], {"Xq": "xrf"})
        MeasurementNameCode.objects.filter(code="Xq").delete()
        self.remove(self.run.decisions.last())
        self.assertEqual(self.codes(), {})


class ParamsTests(FileMakers, ChoicesCase):
    def test_only_the_keys_an_action_uses_are_kept(self):
        a, b = self.files(2)
        self.act("set_aside", [a], {"junk": "x" * 100000})
        self.assertEqual(self.run.decisions.first().before["params"], {})
        self.act("assign", [b], {"analysis_id": self.target("xrf7"), "junk": 1})
        self.assertEqual(
            self.run.decisions.first().before["params"],
            {"analysis_id": self.target("xrf7")},
        )

    def raw(self, body):
        return self.client.post(
            self.url("decisions"), body, content_type="application/json"
        )

    def test_a_nul_character_or_a_nan_is_a_bad_request(self):
        (item,) = self.files(1)
        ids = '"item_ids":["%s"]' % item.pk
        for body in (
            '{"action":"assign",%s,"params":{"analysis_id":"\\u0000"}}' % ids,
            '{"action":"assign",%s,"params":{"analysis_id":NaN}}' % ids,
            '{"action":"validate_codes","params":{"a\\u0000":"xrf"}}',
            '{"action":"set_aside",%s,"params":{"x":1e999}}' % ids,
        ):
            with self.subTest(body=body):
                response = self.raw(body)
                self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(self.run.decisions.count(), 0)

    def test_a_finite_number_is_read(self):
        (item,) = self.files(1)
        ids = '"item_ids":["%s"]' % item.pk
        response = self.raw('{"action":"set_aside",%s,"params":{"x":1.5}}' % ids)
        self.assertEqual(response.status_code, 200, response.content)

    def test_parameters_that_are_not_a_mapping_or_too_many_are_refused(self):
        for action, params in (
            ("assign", []),
            (
                "validate_codes",
                {f"C{n}": "xrf" for n in range(decisions.MAX_CODES + 1)},
            ),
        ):
            with self.subTest(action=action):
                with self.assertRaises(decisions.ActionError) as refused:
                    decisions._clean_params(action, params)
                self.assertEqual(refused.exception.reason, "bad_request")


class PartnerTests(FileMakers, ChoicesCase):
    """A raw file acted on gives its CSV the same Analysis, with the display question of that Analysis."""

    def test_the_csv_of_a_raw_sent_elsewhere_asks_for_its_display(self):
        raw, csv = self.pair()
        self.reviewed()
        ctx = decisions.Context(self.run)
        raw, csv = ctx.by_pk[str(raw.pk)], ctx.by_pk[str(csv.pk)]
        raw.chosen_analysis_id = self.targets["blank"].pk
        raw.cause, raw.decision = "", "ready"
        decisions._sync_partner(ctx, raw)
        self.assertEqual(str(csv.chosen_analysis_id), str(self.targets["blank"].pk))
        for item in (raw, csv):
            self.assertEqual((item.cause, item.decision), ("no_display", "pending"))

    def test_a_too_large_file_that_still_waits_keeps_its_question(self):
        item = MeasurementItem(
            outcome="raw_only",
            reason="too_large",
            cause="same_target",
            decision="pending",
        )
        decisions._ask_about_raw(item, answered=True)
        self.assertEqual((item.cause, item.decision), ("same_target", "pending"))


class UnaskedTests(FileMakers, ChoicesCase):
    """Findings of the last review: a file never becomes ready before its question is asked."""

    def where(self, item):
        item = self.item(item)
        target = item.chosen_analysis_id or item.proposed_analysis_id
        key = next((k for k, v in self.targets.items() if v.pk == target), None)
        return (key, item.cause, item.decision)

    def settled(self):
        assert_nothing_unasked(self, self.run)

    def brought_back(self, action, params):
        first = self.upload("X7_f1r.mca", elio_mca(counts(1)))
        second = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.act("set_aside", [first])
        self.assign([second], "xrf7")
        self.act(action, [first], params)
        self.assertEqual(self.item(first).cause, "same_target")
        self.assertEqual(self.item(second).cause, "same_target")
        self.settled()

    def test_1_a_file_set_aside_then_validated_is_checked_again(self):
        self.brought_back("validate", {})

    def test_1_a_file_set_aside_then_given_a_display_is_checked_again(self):
        self.brought_back("apply_display", {"none": True})

    def test_1_the_same_after_a_removal(self):
        first = self.upload("X8_f1r.mca", elio_mca(counts(1)))
        second = self.upload("f1r_Xq8.mca", elio_mca(counts(2)))
        third = self.upload("X7b_f1r.mca", elio_mca(counts(3)))
        self.reviewed()
        self.act("set_aside", [first])
        self.act("set_aside", [second])
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.act("validate", [first])
        self.remove(self.run.decisions.order_by("pk")[1])
        self.settled()
        self.assertTrue(third)

    def test_4_a_pair_assigned_to_an_analysis_holding_its_raw_is_asked(self):
        self.stored_file(self.targets["xrf8"], "old.MCA", elio_mca(counts(5)))
        raw, csv = self.pair()
        self.reviewed()
        for label, ids in (("csv", [csv]), ("raw", [raw]), ("both", [raw, csv])):
            with self.subTest(label):
                self.assign(ids, "xrf8")
                for member in (raw, csv):
                    self.assertEqual(
                        self.where(member), ("xrf8", "already_provided", "pending")
                    )
                self.settled()
                self.undo()

    def test_12_a_live_pair_is_a_rival_when_another_file_takes_its_analysis(self):
        raw, csv = self.pair()
        other = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.assign([other], "xrf7")
        for item in (raw, csv, other):
            self.assertEqual(self.item(item).cause, "same_target", item.source_name)
        self.settled()

    def too_large(self, name, number):
        item = self.upload(name, elio_mca(counts(number)))
        return item

    def test_7_add_anyway_still_asks_about_a_too_large_file(self):
        self.stored_file(self.targets["xrf7"], "old.MCA", elio_mca(counts(5)))
        item = self.too_large("f1r_XRF_07_000x.mca", 1)
        with mock.patch.object(prepare, "fits_viewer", return_value=False):
            self.reviewed()
        self.act("validate", [item])
        self.assertEqual(self.item(item).cause, "already_provided")
        self.act("add_anyway", [item])
        row = self.item(item)
        self.assertEqual((row.cause, row.decision), ("too_large", "pending"))
        self.settled()

    def test_7_keep_replicas_still_asks_about_a_too_large_file(self):
        first = self.too_large("X7_f1r.mca", 1)
        second = self.upload("X7_f1r_bis.mca", elio_mca(counts(2)))
        with mock.patch.object(prepare, "fits_viewer", return_value=False):
            self.reviewed()
        self.act("keep_replicas", [first, second])
        for item in (first, second):
            row = self.item(item)
            self.assertEqual((row.cause, row.decision), ("too_large", "pending"))
        self.settled()

    def test_2_a_code_is_judged_once_on_the_newest_decision_that_holds_it(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "fors"})
        MeasurementNameCode.objects.filter(code="Xq").update(family="raman")
        self.act("validate_codes", [], {"Xq": "xrf"})
        self.remove(self.run.decisions.last())
        codes = dict(MeasurementNameCode.objects.values_list("code", "family"))
        self.assertEqual(codes, {"Xq": "xrf"})
        self.assertEqual(self.run.decisions.count(), 1)

    def test_2_all_never_deletes_an_entry_set_elsewhere(self):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        self.reviewed()
        self.act("validate_codes", [], {"Xq": "fors"})
        self.act("validate_codes", [], {"Xq": "xrf"})
        MeasurementNameCode.objects.filter(code="Xq").update(family="fors")
        self.remove_all()
        codes = dict(MeasurementNameCode.objects.values_list("code", "family"))
        self.assertEqual(codes, {"Xq": "fors"})

    def test_3_a_replay_refused_refuses_the_whole_removal(self):
        first = self.upload("X7_f1r.mca", elio_mca(counts(1)))
        second = self.upload("X8_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.act("set_aside", [second])
        self.assign([first], "xrf9")
        before = self.all_fields([first, second])
        stamps = self.journal()
        gone = self.target("xrf9")
        real = prepare.load_snapshot
        with mock.patch.object(
            prepare,
            "load_snapshot",
            lambda run: ([c for c in real(run)[0] if c.id != gone], real(run)[1]),
        ):
            response = self.remove(self.run.decisions.last())
        self.assertEqual(
            (response.status_code, response.json()["error"]),
            (409, "cannot_replay"),
        )
        self.assertEqual(self.all_fields([first, second]), before)
        self.assertEqual(self.journal(), stamps)

    def test_6_a_chosen_display_survives_the_validation_of_its_pair(self):
        raw = self.unreadable("f1r_XRF_07_000x.mca", 1)
        csv = self.upload(
            "f1r_XRF_07_000x.csv", (base.CONTRACT / "xrf.csv").read_bytes()
        )
        self.reviewed()
        fors = self.config("fors")
        self.act("apply_display", [csv], {"config_id": str(fors)})
        self.act("validate", [raw, csv])
        self.assertEqual(self.item(csv).display_config_id, fors)
        self.assertEqual(self.item(csv).display_source, "chosen")
        self.settled()

    def test_8_asked_again_counts_only_files_left_pending(self):
        raw = self.unreadable("f1r_XRF_07_000x.mca", 1)
        csv = self.upload(
            "f1r_XRF_07_000x.csv", (base.CONTRACT / "xrf.csv").read_bytes()
        )
        other = self.upload("X8_f1r.mca", elio_mca(counts(3)))
        self.reviewed()
        self.act("set_aside", [other])
        self.act("validate", [raw, csv])
        data = self.remove(self.run.decisions.last()).json()
        pending = [m for m in (raw, csv) if self.item(m).decision == "pending"]
        self.assertEqual(data["asked_again"], len(pending))

    def test_9_codes_that_change_nothing_are_nothing_changed(self):
        self.files(1)
        MeasurementNameCode.objects.create(user=self.run.user, code="Yy", family="fors")
        response = self.act("validate_codes", [], {"Yy": "fors"})
        self.assertEqual(
            (response.status_code, response.json()["error"]), (422, "nothing_changed")
        )
        self.assertEqual(self.run.decisions.count(), 0)

    def test_10_and_11_bad_text_and_huge_numbers_are_bad_requests(self):
        (item,) = self.files(1)
        ids = '"item_ids":["%s"]' % item.pk
        bodies = (
            '{"action":"validate_codes","params":{"\\ud800":"xrf"}}',
            '{"action":"assign",%s,"params":{"analysis_id":"\\ud800"}}' % ids,
            '{"action":"assign",%s,"params":{"analysis_id":1e999}}' % ids,
            '{"action":"set_aside",%s,"params":{"a":1e999}}' % ids,
        )
        for body in bodies:
            with self.subTest(body=body):
                response = self.client.post(
                    self.url("decisions"), body, content_type="application/json"
                )
                self.assertEqual(response.status_code, 400, response.content)
        response = self.client.post(
            self.url("decisions-undo"),
            '{"last":1e999}',
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


class QuestionsEndTests(FileMakers, ChoicesCase):
    """Answering each question once settles a file: the gate never asks the same one for ever."""

    ANSWERS = {
        "same_target": ("keep_replicas", {}),
        "already_provided": ("add_anyway", {}),
        "content_vs_display": ("validate", {}),
        "no_display": ("apply_display", {"none": True}),
    }

    def opus(self, number):
        return base.OPUS + bytes([number])

    def answer_all(self, items, answers=None, bound=None):
        answers = answers or self.ANSWERS
        given = []
        for _ in range(bound or 2 * len(items) + 2):
            rows = [self.item(i) for i in items]
            causes = sorted({r.cause for r in rows if r.decision == "pending"})
            if not causes:
                break
            action, params = answers[causes[0]]
            targets = [i for i in items if self.item(i).cause == causes[0]]
            response = self.act(action, targets, params)
            self.assertEqual(response.status_code, 200, (causes, response.content))
            given.append(causes[0])
        rows = [self.item(i) for i in items]
        self.assertEqual([r.decision for r in rows], ["ready"] * len(items), given)
        self.assertLessEqual(len(given), 2 * len(items) + 2, given)
        assert_nothing_unasked(self, self.run)
        return given

    def test_replicas_of_a_ftir_analysis_end_after_one_answer_per_question(self):
        first = self.upload("IR3_f1r.0", self.opus(1))
        second = self.upload("IR3_f1r.1", self.opus(2))
        self.reviewed()
        self.answer_all([first, second])

    def test_the_same_with_the_display_of_the_technique(self):
        first = self.upload("IR3_f1r.0", self.opus(1))
        second = self.upload("IR3_f1r.1", self.opus(2))
        self.reviewed()
        answers = {
            **self.ANSWERS,
            "content_vs_display": ("apply_display", {"technique": True}),
        }
        self.answer_all([first, second], answers)

    def test_a_file_the_analysis_already_holds_ends_after_add_anyway_and_a_display(
        self,
    ):
        self.stored_file(self.targets["ir3"], "old.0", self.opus(9))
        item = self.upload("IR3_f1r.0", self.opus(1))
        self.reviewed()
        self.answer_all([item])

    def test_replicas_on_an_analysis_without_technique_end(self):
        first = self.upload("Zz_f1r.mca", elio_mca(counts(1)))
        second = self.upload("Zy_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.assign([first, second], "blank")
        self.answer_all([first, second])

    def test_a_held_format_on_an_analysis_without_technique_ends(self):
        self.stored_file(self.targets["blank"], "old.mca", elio_mca(counts(5)))
        item = self.upload("Zz_f1r.mca", elio_mca(counts(1)))
        self.reviewed()
        self.assign([item], "blank")
        self.answer_all([item])

    def test_a_validated_file_then_a_second_one_assigned_end(self):
        first = self.upload("IR3_f1r.0", self.opus(1))
        second = self.upload("Zz_f1r.0", self.opus(2))
        self.reviewed()
        self.act("validate", [first])
        self.assign([second], "ir3")
        self.answer_all([first, second])

    def assign_pair_first(self, first):
        raw, csv = self.pair()
        self.reviewed()

        def order(items, key=None):
            items = list(items)
            if items and hasattr(items[0], "source_name"):
                return sorted(
                    items,
                    key=lambda i: i.source_name.endswith(".csv") != (first == "csv"),
                )
            return sorted(items, key=key)

        with mock.patch.object(decisions, "sorted", order, create=True):
            self.assign([raw, csv], "blank")
        for member in (raw, csv):
            row = self.item(member)
            self.assertEqual((row.cause, row.decision), ("no_display", "pending"))

    def test_assigning_a_pair_asks_the_display_raw_first(self):
        self.assign_pair_first("raw")

    def test_assigning_a_pair_asks_the_display_csv_first(self):
        self.assign_pair_first("csv")

    def test_a_stored_file_brought_back_makes_the_uploads_on_its_analysis_rivals(self):
        stored = self.stored("xrf11")
        upload = self.upload("Zz_f1r.csv", (base.CONTRACT / "xrf.csv").read_bytes())
        self.reviewed()
        for action, params in (
            ("restore_proposal", {}),
            ("validate", {}),
            ("apply_display", {"none": True}),
        ):
            with self.subTest(action=action):
                self.act("set_aside", [stored])
                self.assign([upload], "xrf11")
                self.assertEqual(self.item(upload).decision, "ready")
                response = self.act(action, [stored], params)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(self.item(upload).cause, "same_target")
                self.assertEqual(self.item(stored).cause, "")
                assert_nothing_unasked(self, self.run)
                for _ in range(3):
                    self.undo()

    def test_keeping_the_raw_of_a_too_large_file_asks_about_its_rivals(self):
        self.stored_file(self.targets["xrf7"], "old.mca", elio_mca(counts(5)))
        item = self.upload("X7_f1r.mca", elio_mca(counts(1)))
        with mock.patch.object(prepare, "fits_viewer", return_value=False):
            self.reviewed()
        self.assertEqual(self.item(item).cause, "too_large")
        self.act("raw_only", [item])
        row = self.item(item)
        self.assertEqual((row.cause, row.decision), ("already_provided", "pending"))
        assert_nothing_unasked(self, self.run)

    def test_add_anyway_on_an_unreadable_raw_asks_what_to_do_with_it(self):
        self.stored_file(self.targets["xrf7"], "old.mca", elio_mca(counts(5)))
        item = self.unreadable("X7_f1r.mca", 1)
        self.reviewed()
        self.assertEqual(self.item(item).cause, "already_provided")
        response = self.act("add_anyway", [item])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            (self.item(item).cause, self.item(item).decision),
            ("unreadable_raw", "pending"),
        )

    def test_answering_on_the_raw_of_a_pair_asks_the_display_on_its_csv(self):
        raw, csv = self.pair()
        other = self.upload("Zz_f1r.mca", elio_mca(counts(2)))
        self.reviewed()
        self.assign([csv], "blank")
        self.act("apply_display", [csv], {"none": True})
        self.assign([other], "blank")
        self.act("apply_display", [other], {"none": True})
        self.act("keep_replicas", [raw])
        for member in (raw, csv):
            row = self.item(member)
            self.assertEqual(
                (row.cause, row.decision), ("no_display", "pending"), member.source_name
            )

    def test_a_code_left_alone_by_an_older_decision_is_never_deleted_by_remove_all(
        self,
    ):
        self.upload("f1r_Xq8.mca", elio_mca(counts(1)))
        self.reviewed()
        rows = MeasurementNameCode.objects
        self.act("validate_codes", [], {"Xq": "fors"})
        self.act("validate_codes", [], {"Xq": "xrf"})
        rows.filter(code="Xq").update(family="fors")
        self.act("validate_codes", [], {"Xq": "xrf"})
        rows.filter(code="Xq").update(family="xrf")
        self.remove_all()
        self.assertEqual(dict(rows.values_list("code", "family")), {"Xq": "fors"})
