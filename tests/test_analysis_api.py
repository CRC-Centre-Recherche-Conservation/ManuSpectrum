from datetime import timedelta
import io
import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext
from openpyxl import load_workbook

from arches.app.models.models import (
    Node,
    NodeGroup,
    Plugin,
    ResourceInstance,
    TileModel,
)
from arches.app.models.resource import Resource
from arches.app.utils.permission_backend import assign_perm, remove_perm
from arches.extensions.controlled_lists.models import List, ListItem, ListItemValue

from manuspectrum.analysis_batches import closeups, geometry, placement
from manuspectrum.analysis_batches import rows as batch_rows
from manuspectrum.analysis_batches import undo as batch_undo
from manuspectrum.analysis_batches import settings_store, writer
from manuspectrum.analysis_batches import targets as batch_targets
from manuspectrum.constants import analysis_batches as batch_constants
from manuspectrum.constants import measurement_files as measurement_constants
from manuspectrum.constants.analysis_batches import (
    MAX_EXCLUDED_WORDS,
    MAX_PAIRS,
    MAX_TYPED_ROWS,
)
from manuspectrum.measurement_files import decisions, intake, matching, prepare, staging
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.models import (
    AnalysisRow,
    MeasurementDecision,
    MeasurementItem,
    MeasurementRun,
)
from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS, XY_PRESETS
from manuspectrum.views import analysis_batches as batch_views
from manuspectrum.views import measurement_files as measurement_views
from tests.explorer_fixtures import ACTIVE, DRAFT
from tests.test_analysis_source_annotate_on import export_bytes, line
from tests.test_analysis_geometry import MANIFEST, manifest_of
from tests.test_analysis_plan import add_plan_nodes
from tests.test_analysis_targets import XRF_ITEMS, make_lists
from tests.test_measurement_api_intake import IntakeCase, zip_bytes

CAMPAIGN = {"date_start": "2026-02-10", "date_end": "2026-02-12"}
TABLE = "Code;Folio;Zone;Opérateur\nX3;12v;rouge;Ana\nX4;12v;bleu;Ben\n"


class ApiCase(IntakeCase):
    def name(self, route, run=None, **kwargs):
        if run is not None:
            kwargs = {"run_id": run.id, **kwargs}
        return reverse(f"api-analysis-{route}", kwargs=kwargs or None)

    def make_batch(self, user=None, state="collecting", **options):
        return self.make_run(user=user, kind="analyses", state=state, options=options)

    def send(self, method, url, body=None):
        if method == "get":
            return self.client.get(url)
        return getattr(self.client, method)(
            url,
            json.dumps(body) if body is not None else "",
            content_type="application/json",
        )

    def post_files(self, run, files):
        return self.client.post(self.name("files", run), {"files": files})

    def measure(self, run, name, **extra):
        return MeasurementItem.objects.create(
            **extra,
            run=run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="measure",
            state="prepared",
            outcome="csv",
            decision="ready",
            touched_at=timezone.now(),
        )

    def reviewed(self, names=("X3_f12v.mca", "X4_f12v.mca"), **options):
        run = self.make_batch(state="review", **{**CAMPAIGN, **options})
        for name in names:
            self.measure(run, name)
        batch_rows.build_rows(run)
        return run

    def table_upload(self, run, text=TABLE, name="points.csv"):
        return self.post_files(
            run, SimpleUploadedFile(name, text.encode("utf-8"), "text/csv")
        )

    def prepared_from(self, run):
        with mock.patch.object(intake, "current_app"):
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.name("prepare", run))
        while prepare.prepare_run(run):
            pass
        run.refresh_from_db()
        return run


class RunTests(ApiCase):
    def create(self, **extra):
        payload = {
            "workflow_id": str(uuid.uuid4()),
            "document_id": str(self.document.pk),
            "language": "en",
            **extra,
        }
        return self.send("post", self.name("run-create"), payload), payload

    def test_creating_a_run_is_idempotent_and_needs_no_editable_analysis(self):
        response, payload = self.create(options=CAMPAIGN)
        self.assertEqual(response.status_code, 201)
        run = response.json()["run"]
        self.assertEqual((run["kind"], run["state"]), ("analyses", "collecting"))
        self.assertEqual(run["options"]["date_start"], "2026-02-10")
        again = self.send("post", self.name("run-create"), payload)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(MeasurementRun.objects.filter(kind="analyses").count(), 1)

    def test_creating_a_run_answers_private_no_store(self):
        response, _ = self.create()
        self.assertIn("private", response.headers["Cache-Control"])
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_an_unreadable_document_is_not_available(self):
        response, _ = self.create(document_id=str(uuid.uuid4()))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], "document_unavailable")

    def test_a_workflow_id_of_another_user_or_kind_is_a_bodyless_404(self):
        other = User.objects.create_user("other_editor", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        taken = self.make_batch(user=other)
        files = self.make_run(kind="files")
        for run in (taken, files):
            response = self.send(
                "post",
                self.name("run-create"),
                {
                    "workflow_id": str(run.id),
                    "document_id": str(self.document.pk),
                    "language": "en",
                },
            )
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.content, b"")

    def test_options_of_a_new_run_are_validated(self):
        response, _ = self.create(options={"nope": 1})
        self.assertEqual(response.status_code, 400)

    def test_a_preparing_run_says_how_far_the_reading_is(self):
        run = self.make_batch(state="preparing")
        for state in ("queued", "queued", "claimed", "prepared", "failed"):
            item = self.measure(run, f"{uuid.uuid4().hex}.mca")
            MeasurementItem.objects.filter(pk=item.pk).update(state=state)
        body = self.client.get(self.name("run", run)).json()
        progress = body["progress"]
        self.assertEqual(progress, measurement_views._counts(run))
        self.assertEqual(
            (progress["queued"], progress["claimed"], progress["prepared"]), (2, 1, 1)
        )
        self.assertEqual((progress["failed"], progress["total"]), (1, 5))

    def test_the_progress_is_null_outside_the_preparation(self):
        for state in ("collecting", "review"):
            run = self.make_batch(state=state)
            body = self.client.get(self.name("run", run)).json()
            self.assertIsNone(body["progress"], state)

    def test_the_progress_costs_one_query_whatever_the_files(self):
        run = self.make_batch(state="preparing")
        self.measure(run, "a.mca")
        self.client.get(self.name("run", run))
        with CaptureQueriesContext(connection) as one:
            self.client.get(self.name("run", run))
        for n in range(6):
            item = self.measure(run, f"more{n}.mca")
            MeasurementItem.objects.filter(pk=item.pk).update(state="queued")
        with CaptureQueriesContext(connection) as seven:
            self.client.get(self.name("run", run))
        self.assertEqual(len(seven), len(one))

    def test_the_run_answers_its_counts_rows_and_pending_decisions(self):
        run = self.reviewed()
        body = self.client.get(self.name("run", run)).json()
        self.assertEqual(body["run"]["id"], str(run.id))
        self.assertEqual(body["run"]["state"], "review")
        self.assertEqual(
            set(body["counts"]),
            {"measure", "image", "table", "annotations", "set_aside"},
        )
        self.assertEqual(body["counts"]["measure"], 2)
        self.assertEqual(body["rows"]["total"], 2)
        self.assertIn("ready", body["rows"])
        self.assertEqual(body["to_decide"], len(batch_rows.to_decide(run)))
        self.assertGreaterEqual(body["to_decide"], 1)

    def test_a_failed_build_is_reported_by_the_run_with_its_reason(self):
        run = self.reviewed()
        shown = self.client.get(self.name("run", run)).json()["run"]
        self.assertEqual(
            (shown["build_failed"], shown["build_failed_label"]), ("", None)
        )
        for reason, start in (
            ("time_limit", "The table could not be rebuilt in time"),
            ("unexpected", "The table could not be rebuilt."),
        ):
            batch_rows.set_options(run, build_failed=reason)
            shown = self.client.get(self.name("run", run)).json()["run"]
            self.assertEqual(shown["build_failed"], reason)
            self.assertTrue(shown["build_failed_label"].startswith(start), reason)

    def test_the_failed_build_is_worded_in_the_language_of_the_page(self):
        run = self.reviewed()
        batch_rows.set_options(run, build_failed="unexpected")
        shown = self.client.get(self.name("run", run) + "?lang=fr").json()["run"]
        self.assertTrue(
            shown["build_failed_label"].startswith("Le tableau n"),
            shown["build_failed_label"],
        )


class OptionsTests(ApiCase):
    def patch(self, run, body):
        return self.send("patch", self.name("options", run), body)

    def test_the_campaign_is_merged_into_the_options(self):
        run = self.make_batch(naming_rule_confirmed=True)
        operator, place = str(uuid.uuid4()), str(uuid.uuid4())
        response = self.patch(
            run,
            {
                **CAMPAIGN,
                "operators": [operator],
                "place": place,
                "embargo": True,
                "include_existing": False,
            },
        )
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.options["date_start"], "2026-02-10")
        self.assertEqual(run.options["operators"], [operator])
        self.assertEqual(run.options["place"], place)
        self.assertIs(run.options["embargo"], True)
        self.assertIs(run.options["naming_rule_confirmed"], True)

    def test_options_reject_an_unknown_key(self):
        run = self.make_batch()
        self.assertEqual(self.patch(run, {"colour": "red"}).status_code, 400)
        self.assertEqual(self.patch(run, {"embargo": "yes"}).status_code, 400)
        self.assertEqual(self.patch(run, {"date_start": "10/02/2026"}).status_code, 400)
        self.assertEqual(self.patch(run, {"operators": ["x"]}).status_code, 400)
        self.assertEqual(self.patch(run, {"place": 3}).status_code, 400)

    def test_a_day_is_stored_as_its_iso_form_and_only_that_form_is_read(self):
        run = self.make_batch()
        self.assertEqual(self.patch(run, {"date_start": "2026-W07-4"}).status_code, 400)
        self.assertEqual(self.patch(run, {"date_start": "20260210"}).status_code, 400)
        self.assertEqual(
            self.patch(run, {"date_start": "２０２６-02-10"}).status_code, 400
        )
        self.assertEqual(self.patch(run, {"date_start": "2026-02-10"}).status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.options["date_start"], "2026-02-10")

    def test_a_body_nested_beyond_the_parser_is_a_bad_request(self):
        run = self.make_batch()
        response = self.client.patch(
            self.name("options", run),
            "[" * 100000,
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "bad_request")

    def test_busy_is_worded(self):
        run = self.make_batch(state="preparing")
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        response = self.patch(run, {"embargo": True})
        self.assertEqual(
            response.json()["message"],
            "La campagne est en cours de traitement : réessayez dans un instant.",
        )
        MeasurementRun.objects.filter(pk=run.pk).update(language="en")
        self.assertEqual(
            self.patch(run, {"embargo": True}).json()["message"],
            "The campaign is being processed: try again in a moment.",
        )

    def test_an_end_before_the_start_is_refused(self):
        run = self.make_batch(date_start="2026-02-10")
        response = self.patch(run, {"date_end": "2026-02-01"})
        self.assertEqual(response.status_code, 400)
        run.refresh_from_db()
        self.assertNotIn("date_end", run.options)

    def test_a_campaign_date_change_rebuilds_the_rows(self):
        run = self.reviewed()

        def dates():
            return {
                r.key: r.cells["date"]["value"]
                for r in AnalysisRow.objects.filter(run=run)
            }

        before = dates()
        self.assertTrue(before)
        response = self.patch(run, {"date_start": "2026-03-01", "date_end": None})
        self.assertEqual(response.status_code, 200)
        after = dates()
        self.assertEqual(set(after), set(before))
        self.assertNotEqual(after, before)

    def test_a_storage_that_cannot_be_read_answers_503_and_keeps_the_dates(self):
        run = self.reviewed()
        with mock.patch.object(batch_rows, "build_rows", side_effect=OSError("gone")):
            response = self.patch(run, {"date_start": "2026-02-11"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "storage_unavailable")
        run.refresh_from_db()
        self.assertEqual(run.options["date_start"], CAMPAIGN["date_start"])

    def test_an_option_that_does_not_touch_the_rows_does_not_rebuild_them(self):
        run = self.reviewed()
        with mock.patch.object(batch_rows, "build_rows") as build:
            self.patch(run, {"embargo": True})
        build.assert_not_called()

    def test_a_preparing_run_is_busy(self):
        run = self.make_batch(state="preparing")
        response = self.patch(run, {"embargo": True})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "busy")


class FilesTests(ApiCase):
    def test_files_of_every_nature_are_accepted_or_refused_by_name(self):
        run = self.make_batch()
        response = self.post_files(
            run,
            [
                SimpleUploadedFile("S1_f12v_X03.mca", b"alpha"),
                SimpleUploadedFile("S1_f12v_map2-Fe.png", b"\x89PNG\r\n\x1a\n-fe"),
                SimpleUploadedFile("rapport.pdf", b"%PDF-1.4"),
            ],
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            {(a["name"], a["nature"]) for a in body["accepted"]},
            {("S1_f12v_X03.mca", "measure"), ("S1_f12v_map2-Fe.png", "image")},
        )
        (refusal,) = body["rejected"]
        self.assertEqual(
            (refusal["name"], refusal["reason"]), ("rapport.pdf", "document_set_aside")
        )
        self.assertTrue(refusal["label"])
        self.assertEqual(body["counts"]["measure"], 1)
        self.assertEqual(body["counts"]["set_aside"], 1)
        self.assertTrue(all("id" in a for a in body["accepted"]))

    def test_a_set_aside_document_is_worded(self):
        run = self.make_batch()
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        body = self.post_files(run, SimpleUploadedFile("rapport.pdf", b"%PDF")).json()
        self.assertEqual(
            body["rejected"][0]["label"],
            "Ce document n'a pas été lu : la campagne lit les fichiers de mesure, "
            "les tableaux et les images, pas les rapports ni les présentations.",
        )

    def test_an_image_that_belongs_to_a_row_is_not_set_aside(self):
        run = self.make_batch(state="review")
        row = batch_rows.add_row(run)

        def image(name, **extra):
            return MeasurementItem.objects.create(
                **extra,
                run=run,
                origin="upload",
                source_name=name,
                sha256=uuid.uuid4().hex * 2,
                size=1,
                nature="image",
                state="prepared",
                outcome="not_measure",
                decision="aside",
                touched_at=timezone.now(),
            )

        belonging = image("S1_f12v_map2-Fe.png", row=row)
        alone = image("S1_f13v_map.png")
        shown = {
            f["name"]: f
            for f in self.client.get(self.name("files", run)).json()["files"]
        }
        self.assertEqual(shown[belonging.source_name]["decision"], "ready")
        self.assertIsNone(shown[belonging.source_name]["cause"])
        self.assertEqual(shown[alone.source_name]["decision"], "aside")
        aside = self.client.get(self.name("files", run) + "?aside=1").json()
        self.assertEqual([f["name"] for f in aside["files"]], [alone.source_name])
        self.assertEqual(aside["total"], 1)

    def test_a_zip_is_expanded(self):
        run = self.make_batch()
        archive = zip_bytes([("S1_f1v_X01.mca", b"one"), ("S1_f1v_X02.mca", b"two")])
        response = self.post_files(run, SimpleUploadedFile("batch.zip", archive))
        self.assertEqual(len(response.json()["accepted"]), 2)

    def test_a_file_added_in_review_is_taken_by_the_next_prepare(self):
        run = self.reviewed()
        response = self.table_upload(run, "Code;Folio;Zone\nX5;13r;rouge\n", "late.csv")
        self.assertEqual(len(response.json()["accepted"]), 1)
        with mock.patch.object(intake, "current_app"):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(
                    self.client.post(self.name("prepare", run)).status_code, 202
                )
        while prepare.prepare_run(run):
            pass
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 3)

    def test_a_file_added_while_preparing_is_busy(self):
        run = self.make_batch(state="preparing")
        response = self.post_files(run, SimpleUploadedFile("S1_f1v_X01.mca", b"one"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "busy")

    def test_a_files_run_keeps_refusing_files_in_review(self):
        run = self.make_run(kind="files", state="review")
        self.assertFalse(intake.accepts_files(run))

    def test_the_prepare_route_starts_then_repeats_then_refuses(self):
        run = self.make_batch()
        self.post_files(run, SimpleUploadedFile("S1_f1v_X01.mca", b"one"))
        with mock.patch.object(intake, "current_app"):
            with self.captureOnCommitCallbacks(execute=True):
                first = self.client.post(self.name("prepare", run))
        self.assertEqual(first.status_code, 202)
        self.assertEqual(self.client.post(self.name("prepare", run)).status_code, 202)
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        refused = self.client.post(self.name("prepare", run))
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.json()["error"], "busy")


class EmptyCampaignTests(ApiCase):
    def prepare(self, run):
        with mock.patch.object(intake, "current_app"):
            with self.captureOnCommitCallbacks(execute=True):
                return self.client.post(self.name("prepare", run))

    def test_preparing_a_run_with_no_file_reaches_review_with_no_row(self):
        run = self.make_batch(**CAMPAIGN)
        self.assertEqual(self.prepare(run).status_code, 202)
        while prepare.prepare_run(run):
            pass
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 0)

    def test_a_typed_row_is_added_to_a_collecting_run_with_no_file(self):
        run = self.make_batch(**CAMPAIGN)
        answer = self.client.post(
            self.name("rows", run), "{}", content_type="application/json"
        )
        self.assertEqual(answer.status_code, 201)
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)

    def test_a_typed_row_survives_the_preparation_of_an_empty_run(self):
        run = self.make_batch(**CAMPAIGN)
        self.client.post(self.name("rows", run), "{}", content_type="application/json")
        self.prepare(run)
        while prepare.prepare_run(run):
            pass
        run.refresh_from_db()
        self.assertEqual(run.state, "review")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)


class RowsTests(ApiCase):
    def row_url(self, run, row):
        return self.name("row", run, row_id=row.id)

    def test_rows_come_in_order_without_their_claims(self):
        run = self.reviewed()
        body = self.client.get(self.name("rows", run)).json()
        rows = body["rows"]
        self.assertEqual(
            [r["position"] for r in rows], sorted(r["position"] for r in rows)
        )
        first = rows[0]
        self.assertEqual(
            {
                "id",
                "position",
                "kind",
                "origin",
                "state",
                "analysis_id",
                "cells",
                "files",
            }
            <= set(first),
            True,
        )
        self.assertTrue(first["files"])
        self.assertEqual(set(first["files"][0]), {"id", "name", "nature", "outcome"})
        for cell in first["cells"].values():
            self.assertEqual(set(cell), {"value", "degree", "source", "conflict"})

    def test_a_row_says_what_it_lacks(self):
        run = self.reviewed()
        created = self.send("post", self.name("rows", run), {"kind": "point"})
        listed = {
            r["id"]: r for r in self.client.get(self.name("rows", run)).json()["rows"]
        }
        self.assertEqual(
            listed[created.json()["row"]["id"]]["missing"], ["code", "technique"]
        )
        self.assertEqual(
            [r["missing"] for r in listed.values() if r["origin"] == "sources"],
            [[], []],
        )

    def test_a_row_carries_its_key(self):
        run = self.reviewed()
        row = AnalysisRow.objects.filter(run=run).first()
        body = self.client.get(self.name("rows", run)).json()
        self.assertIn(row.key, [r["key"] for r in body["rows"]])

    def test_row_writes_are_private_no_store(self):
        run = self.reviewed()
        created = self.send("post", self.name("rows", run), {"kind": "point"})
        row = AnalysisRow.objects.get(pk=created.json()["row"]["id"])
        patched = self.send(
            "patch", self.row_url(run, row), {"field": "note", "value": "x"}
        )
        deleted = self.client.delete(self.row_url(run, row))
        for response in (created, patched, deleted):
            self.assertIn("private", response.headers["Cache-Control"])
            self.assertIn("no-store", response.headers["Cache-Control"])

    def test_one_row_comes_with_every_claim_on_request(self):
        run = self.reviewed()
        row = AnalysisRow.objects.filter(run=run).first()
        url = f"{self.name('rows', run)}?row={row.id}&claims=1"
        body = self.client.get(url).json()
        self.assertEqual([r["id"] for r in body["rows"]], [str(row.id)])
        self.assertTrue(all("claims" in c for c in body["rows"][0]["cells"].values()))
        missing = self.client.get(f"{self.name('rows', run)}?row={uuid.uuid4()}")
        self.assertEqual(missing.status_code, 404)

    def test_a_typed_row_is_added_edited_and_deleted(self):
        run = self.reviewed()
        created = self.send("post", self.name("rows", run), {"kind": "point"})
        self.assertEqual(created.status_code, 201)
        row_id = created.json()["row"]["id"]
        row = AnalysisRow.objects.get(pk=row_id)
        self.assertEqual(row.origin, "typed")
        edited = self.send(
            "patch", self.row_url(run, row), {"field": "code", "value": "Z9"}
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["row"]["cells"]["code"]["value"], "Z9")
        self.assertEqual(edited.json()["row"]["cells"]["code"]["degree"], "typed")
        deleted = self.client.delete(self.row_url(run, row))
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(AnalysisRow.objects.filter(pk=row_id).exists())

    def test_a_file_name_is_typed_through_the_api(self):
        run = self.reviewed()
        row = AnalysisRow.objects.filter(run=run).first()
        url = self.row_url(run, row)
        done = self.send("patch", url, {"field": "file", "value": "blue_1.spx"})
        self.assertEqual(done.status_code, 200)
        cell = done.json()["row"]["cells"]["file"]
        self.assertEqual((cell["value"], cell["degree"]), ("blue_1.spx", "typed"))
        for value in (5, "x" * 201):
            bad = self.send("patch", url, {"field": "file", "value": value})
            self.assertEqual(bad.status_code, 400)

    def typed_rows(self, run, count=3):
        return [batch_rows.add_row(run) for _ in range(count)]

    def bulk(self, run, ids, field="note", value="x"):
        return self.send(
            "patch",
            self.name("rows", run),
            {"rows": [str(i) for i in ids], "field": field, "value": value},
        )

    def test_one_request_types_a_value_into_many_rows(self):
        run = self.reviewed()
        found = self.typed_rows(run)
        answer = self.bulk(run, [r.pk for r in found], "technique", "xrf")
        self.assertEqual(answer.status_code, 200)
        body = answer.json()
        self.assertEqual({r["id"] for r in body["rows"]}, {str(r.pk) for r in found})
        for sent in body["rows"]:
            self.assertEqual(sent["cells"]["technique"]["value"], "xrf")
            self.assertEqual(sent["cells"]["technique"]["degree"], "typed")
        for row in AnalysisRow.objects.filter(pk__in=[r.pk for r in found]):
            self.assertEqual(row.cells["technique"]["value"], "xrf")
        self.assertIn("no-store", answer.headers["Cache-Control"])

    def test_a_written_row_refuses_the_whole_bulk_request(self):
        run = self.reviewed()
        found = self.typed_rows(run)
        AnalysisRow.objects.filter(pk=found[1].pk).update(state="written")
        answer = self.bulk(run, [r.pk for r in found])
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))
        self.assertFalse(
            any(
                "note" in r.cells
                for r in AnalysisRow.objects.filter(pk__in=[r.pk for r in found])
            )
        )

    def test_an_unknown_row_refuses_the_whole_bulk_request_with_a_404(self):
        run = self.reviewed()
        found = self.typed_rows(run, 2)
        answer = self.bulk(run, [*(r.pk for r in found), uuid.uuid4()])
        self.assertEqual((answer.status_code, answer.content), (404, b""))
        self.assertFalse(
            any(
                "note" in r.cells
                for r in AnalysisRow.objects.filter(pk__in=[r.pk for r in found])
            )
        )

    def test_a_bad_bulk_request_is_a_400(self):
        run = self.reviewed()
        found = self.typed_rows(run, 1)
        ids = [found[0].pk]
        for body in (
            {"field": "note", "value": "x"},
            {"rows": "all", "field": "note", "value": "x"},
            {"rows": [], "field": "note", "value": "x"},
            {"rows": ["nope"], "field": "note", "value": "x"},
            {"rows": [str(i) for i in ids], "value": "x"},
            {"rows": [str(i) for i in ids], "field": "note"},
        ):
            answer = self.send("patch", self.name("rows", run), body)
            self.assertEqual(
                (answer.status_code, answer.json()["error"]), (400, "bad_request")
            )
        for field, value, code in (
            ("colour", "red", "unknown_field"),
            ("technique", "nope", "bad_value"),
        ):
            answer = self.bulk(run, ids, field, value)
            self.assertEqual((answer.status_code, answer.json()["error"]), (400, code))

    def test_a_bulk_request_on_a_run_that_cannot_be_edited_is_busy(self):
        run = self.reviewed()
        found = self.typed_rows(run, 1)
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        answer = self.bulk(run, [found[0].pk])
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))

    def test_the_bulk_request_of_another_user_is_a_bodyless_404(self):
        run = self.reviewed()
        found = self.typed_rows(run, 1)
        other = User.objects.create_user("bulk_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        answer = self.bulk(run, [found[0].pk])
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_the_queries_of_a_bulk_request_do_not_grow_with_the_rows(self):
        counts = {}
        for size in (5, 50):
            run = self.reviewed()
            found = self.typed_rows(run, size)
            with CaptureQueriesContext(connection) as captured:
                answer = self.bulk(run, [r.pk for r in found])
            self.assertEqual(answer.status_code, 200)
            counts[size] = len(captured)
        self.assertEqual(counts[5], counts[50])

    def test_typing_into_a_row_that_is_gone_answers_404(self):
        run = self.reviewed()
        row = AnalysisRow.objects.filter(run=run).first()
        stale = AnalysisRow.objects.get(pk=row.pk)
        AnalysisRow.objects.filter(pk=row.pk).delete()
        with mock.patch.object(batch_views.BatchRowView, "row_of", return_value=stale):
            patched = self.send(
                "patch", self.row_url(run, row), {"field": "note", "value": "x"}
            )
            deleted = self.client.delete(self.row_url(run, row))
        for response in (patched, deleted):
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.content, b"")

    def test_a_value_the_field_does_not_take_is_a_bad_value(self):
        run = self.reviewed()
        row = AnalysisRow.objects.filter(run=run).first()
        for field, value in (("date", "12/02/2026"), ("folio", 12), ("technique", "x")):
            response = self.send(
                "patch", self.row_url(run, row), {"field": field, "value": value}
            )
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["error"], "bad_value")

    def test_a_bad_kind_or_field_is_refused(self):
        run = self.reviewed()
        self.assertEqual(
            self.send("post", self.name("rows", run), {"kind": "video"}).status_code,
            400,
        )
        row = AnalysisRow.objects.filter(run=run).first()
        bad = self.send(
            "patch", self.row_url(run, row), {"field": "colour", "value": "x"}
        )
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["error"], "unknown_field")
        self.assertEqual(
            self.send("patch", self.row_url(run, row), {"value": "x"}).status_code, 400
        )

    def test_deleting_a_row_that_is_not_typed_is_refused(self):
        run = self.reviewed()
        row = AnalysisRow.objects.filter(run=run).exclude(origin="typed").first()
        response = self.client.delete(self.row_url(run, row))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "not_typed")
        self.assertTrue(AnalysisRow.objects.filter(pk=row.pk).exists())

    def test_a_row_of_another_run_is_not_found(self):
        run, other = self.reviewed(), self.reviewed(names=("X9_f1r.mca",))
        row = AnalysisRow.objects.filter(run=other).first()
        patch = self.send(
            "patch", self.row_url(run, row), {"field": "note", "value": "x"}
        )
        self.assertEqual(patch.status_code, 404)
        self.assertEqual(self.client.delete(self.row_url(run, row)).status_code, 404)

    def test_writes_are_busy_while_the_run_prepares(self):
        run = self.reviewed()
        row = AnalysisRow.objects.filter(run=run).first()
        MeasurementRun.objects.filter(pk=run.pk).update(state="preparing")
        for response in (
            self.send("post", self.name("rows", run), {}),
            self.send("patch", self.row_url(run, row), {"field": "note", "value": "x"}),
            self.client.delete(self.row_url(run, row)),
        ):
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()["error"], "busy")

    def test_typing_the_missing_technique_makes_the_row_ready(self):
        run = self.make_batch(**CAMPAIGN)
        self.table_upload(
            run, "Code;Folio;Zone;Technique\nQ7;12v;rouge;mystery\n", "points.csv"
        )
        run = self.prepared_from(run)
        row = AnalysisRow.objects.get(run=run)
        self.assertEqual(row.state, "draft")
        response = self.send(
            "patch", self.row_url(run, row), {"field": "technique", "value": "xrf"}
        )
        self.assertEqual(response.json()["row"]["state"], "ready")
        row.refresh_from_db()
        self.assertEqual(row.state, "ready")


class GroupingTests(ApiCase):
    def image(self, run, name, relative_dir=""):
        return MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name=name,
            relative_dir=relative_dir,
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="image",
            state="prepared",
            touched_at=timezone.now(),
        )

    def decide(self, run, action, value, kind="group"):
        return self.send(
            "post",
            self.name("decisions", run),
            {"kind": kind, "action": action, "value": value},
        )

    def listed(self, run):
        return self.client.get(self.name("rows", run)).json()["rows"]

    def spectra(self):
        run = self.reviewed()
        return run, self.listed(run)

    def photos(self, folder=""):
        run = self.make_batch(state="review", **CAMPAIGN)
        for name in ("alpha.jpg", "beta.jpg"):
            self.image(run, name, folder)
        batch_rows.build_rows(run)
        return run, self.listed(run)

    def test_a_row_answers_its_type_and_no_grouping(self):
        run, found = self.spectra()
        self.assertEqual({r["type"] for r in found}, {"point"})
        self.assertEqual({r["grouping"] for r in found}, {None})
        run, found = self.photos()
        self.assertEqual({r["type"] for r in found}, {"macro_micro"})

    def test_the_type_is_typed_through_the_row_route_and_the_rows_follow(self):
        run, found = self.photos()
        row = found[0]
        done = self.send(
            "patch",
            self.name("row", run, row_id=row["id"]),
            {"field": "type", "value": "chemical_imaging"},
        )
        self.assertEqual(done.status_code, 200)
        shown = done.json()["row"]
        self.assertEqual(shown["type"], "chemical_imaging")
        self.assertEqual(shown["kind"], "imaging")
        self.assertNotIn("technique", shown["cells"])
        self.assertEqual(shown["cells"]["type"]["degree"], "typed")

    def test_the_type_is_typed_in_bulk_and_a_wrong_value_is_refused(self):
        run, found = self.spectra()
        ids = [r["id"] for r in found]
        done = self.send(
            "patch",
            self.name("rows", run),
            {"rows": ids, "field": "type", "value": "macro_micro"},
        )
        self.assertEqual(done.status_code, 200)
        self.assertEqual(
            {(r["type"], r["kind"]) for r in done.json()["rows"]},
            {("macro_micro", "imaging")},
        )
        wrong = self.send(
            "patch",
            self.name("rows", run),
            {"rows": ids, "field": "type", "value": "x"},
        )
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.json()["error"], "bad_value")

    def test_joining_rows_makes_one_row_that_says_it_is_grouped(self):
        run, found = self.spectra()
        ids = [r["id"] for r in found]
        done = self.decide(run, "join", {"rows": ids})
        self.assertEqual(done.status_code, 200)
        (row,) = self.listed(run)
        self.assertEqual(row["id"], ids[0])
        self.assertEqual(row["grouping"]["by"], "hand")
        self.assertEqual(row["grouping"]["count"], 2)
        self.assertEqual(
            sorted(row["grouping"]["names"]), ["X3_f12v.mca", "X4_f12v.mca"]
        )
        run.refresh_from_db()
        self.assertEqual(len(run.options["groups"]), 1)

    def test_joined_imaging_rows_are_one_row(self):
        run, found = self.photos()
        self.assertEqual(
            self.decide(run, "join", {"rows": [r["id"] for r in found]}).status_code,
            200,
        )
        (row,) = self.listed(run)
        self.assertEqual(row["grouping"]["count"], 2)

    def test_a_fixed_row_refuses_the_join_and_the_separation(self):
        run, found = self.spectra()
        AnalysisRow.objects.filter(pk=found[0]["id"]).update(state="written")
        ids = [r["id"] for r in found]
        for action, value in (("join", {"rows": ids}), ("separate", {"row": ids[0]})):
            refused = self.decide(run, action, value)
            self.assertEqual(refused.status_code, 409)
            self.assertEqual(refused.json()["error"], "group_written")
            self.assertTrue(refused.json()["message"])

    def test_rows_of_two_types_are_refused(self):
        run, found = self.spectra()
        self.send(
            "patch",
            self.name("row", run, row_id=found[0]["id"]),
            {"field": "type", "value": "chemical_imaging"},
        )
        refused = self.decide(run, "join", {"rows": [r["id"] for r in found]})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], "group_kinds")
        self.assertTrue(refused.json()["message"])

    def test_two_stored_analyses_are_refused(self):
        run, found = self.spectra()
        for row in found:
            AnalysisRow.objects.filter(pk=row["id"]).update(analysis_id=uuid.uuid4())
        refused = self.decide(run, "join", {"rows": [r["id"] for r in found]})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], "group_analyses")

    def test_a_malformed_join_is_a_bad_request(self):
        run, found = self.spectra()
        one = found[0]["id"]
        for value in (
            {"rows": [one]},
            {"rows": [one, str(uuid.uuid4())]},
            {"rows": "x"},
            {},
            "x",
        ):
            refused = self.decide(run, "join", value)
            self.assertEqual(refused.status_code, 400, value)
            self.assertEqual(refused.json()["error"], "bad_request")

    def test_a_join_is_bounded(self):
        run, found = self.spectra()
        anchors = [{"anchors": [f"item:{n}", f"item:{n}b"]} for n in range(500)]
        batch_rows.set_options(run, groups=anchors)
        refused = self.decide(run, "join", {"rows": [r["id"] for r in found]})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], "too_many")

    def test_separating_a_hand_group_drops_its_decision(self):
        run, found = self.spectra()
        self.decide(run, "join", {"rows": [r["id"] for r in found]})
        (joined,) = self.listed(run)
        done = self.decide(run, "separate", {"row": joined["id"]})
        self.assertEqual(done.status_code, 200)
        self.assertEqual(len(self.listed(run)), 2)
        run.refresh_from_db()
        self.assertEqual(run.options["groups"], [])

    def test_separating_a_folder_group_stores_a_split(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        for name in ("Fe.png", "Cu.png", "Pb.png"):
            self.image(run, name, "MAXRF/f1")
        batch_rows.build_rows(run)
        (row,) = self.listed(run)
        self.assertEqual(row["grouping"]["by"], "folder")
        self.assertEqual(row["cells"]["code"]["value"], "f1")
        done = self.decide(run, "separate", {"row": row["id"]})
        self.assertEqual(done.status_code, 200)
        found = self.listed(run)
        self.assertEqual(len(found), 3)
        self.assertEqual({r["grouping"] for r in found}, {None})
        run.refresh_from_db()
        self.assertEqual(len(run.options["splits"]), 1)

    def test_a_row_that_is_no_grouping_cannot_be_separated(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.measure(run, "X3_f12v.mca")
        self.measure(run, "X3_f12v.txt")
        batch_rows.build_rows(run)
        (row,) = self.listed(run)
        self.assertEqual(len(row["files"]), 2)
        refused = self.decide(run, "separate", {"row": row["id"]})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], "group_not_separable")
        self.assertEqual(self.decide(run, "separate", {"row": "x"}).status_code, 400)

    def type_cell(self, run, row_id, field, value):
        done = self.send(
            "patch",
            self.name("row", run, row_id=row_id),
            {"field": field, "value": value},
        )
        self.assertEqual(done.status_code, 200)

    def test_separate_gives_every_row_its_files_its_typed_values_and_the_head_its_id(
        self,
    ):
        run, found = self.spectra()
        names = {r["id"]: [f["name"] for f in r["files"]] for r in found}
        head, other = (r["id"] for r in found)
        self.type_cell(run, head, "note", "head note")
        self.type_cell(run, other, "note", "other note")
        self.type_cell(run, other, "folio", "99r")
        for row_id in (head, other):
            self.type_cell(run, row_id, "type", "chemical_imaging")
        self.decide(run, "join", {"rows": [other, head]})
        (joined,) = self.listed(run)
        self.assertEqual(joined["id"], other)
        self.decide(run, "separate", {"row": other})
        again = {r["files"][0]["name"]: r for r in self.listed(run)}
        self.assertEqual(len(again), 2)
        first, second = (names[head][0], names[other][0])
        self.assertEqual(again[second]["id"], other)
        self.assertEqual(again[first]["cells"]["note"]["value"], "head note")
        self.assertEqual(again[second]["cells"]["note"]["value"], "other note")
        self.assertEqual(again[second]["cells"]["folio"]["value"], "99r")
        self.assertNotEqual(again[first]["cells"]["folio"]["value"], "99r")
        self.assertEqual(again[first]["cells"]["type"]["value"], "chemical_imaging")
        self.assertEqual([f["name"] for f in again[first]["files"]], names[head])

    def placed(self, run, row_id, value):
        self.type_cell(run, row_id, "position", value)

    POINT = {
        "image": "https://h/iiif/3/p1",
        "width": 100,
        "height": 200,
        "shape": "point",
        "x": 10,
        "y": 20,
    }

    def test_a_hand_join_gives_the_head_every_position_head_first(self):
        run, found = self.spectra()
        head, other = (r["id"] for r in found)
        first, second = self.POINT, {**self.POINT, "x": 50}
        self.placed(run, head, first)
        self.placed(run, other, second)
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        self.assertEqual(
            joined["cells"]["position"]["value"], {"frames": [first, second]}
        )
        self.assertEqual(joined["positions"], 2)
        self.assertTrue(joined["grouping"]["positions_gathered"])

    def test_one_position_among_the_joined_rows_is_not_a_gathering(self):
        run, found = self.spectra()
        head, other = (r["id"] for r in found)
        self.placed(run, other, self.POINT)
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        self.assertEqual(joined["cells"]["position"]["value"], self.POINT)
        self.assertFalse(joined["grouping"]["positions_gathered"])

    def test_the_head_holding_two_positions_alone_is_not_a_gathering(self):
        run, found = self.spectra()
        head, other = (r["id"] for r in found)
        self.placed(run, head, {"frames": [self.POINT, {**self.POINT, "x": 50}]})
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        self.assertEqual(joined["positions"], 2)
        self.assertFalse(joined["grouping"]["positions_gathered"])

    def test_a_join_across_folios_keeps_every_position(self):
        run = self.reviewed(names=("X3_f12v.mca", "X4_f13r.mca"))
        head, other = (r["id"] for r in self.listed(run))
        first, second = self.POINT, {**self.POINT, "x": 50}
        self.placed(run, head, first)
        self.placed(run, other, second)
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        self.assertEqual(joined["positions"], 2)
        self.assertTrue(joined["grouping"]["positions_gathered"])

    def gathered_head(self):
        canvases = mock.patch.object(
            geometry,
            "document_canvases",
            return_value=(MANIFEST, geometry.canvases_of(manifest_of(3))),
        )
        canvases.start()
        self.addCleanup(canvases.stop)
        run, found = self.spectra()
        head, other = (r["id"] for r in found)
        self.placed(run, head, self.POINT)
        self.placed(run, other, {**self.POINT, "x": 50})
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        self.assertTrue(joined["grouping"]["positions_gathered"])
        return run, joined["id"]

    def test_a_placement_on_the_head_ends_the_gathering(self):
        for position in (
            {"frames": [self.POINT]},
            {**self.POINT, "x": 70},
            {"shape": "none"},
            None,
        ):
            with self.subTest(position=position):
                run, head = self.gathered_head()
                self.send(
                    "post",
                    self.name("placements", run),
                    {"items": [{"row": head, "position": position}]},
                )
                (joined,) = self.listed(run)
                self.assertFalse(joined["grouping"]["positions_gathered"])

    def test_a_confirmation_on_the_head_ends_the_gathering(self):
        run, head = self.gathered_head()
        self.send(
            "post",
            self.name("placements", run),
            {"items": [{"row": head, "confirm": True}]},
        )
        (joined,) = self.listed(run)
        self.assertFalse(joined["grouping"]["positions_gathered"])

    def test_a_point_or_folio_alone_keeps_the_gathering(self):
        run, head = self.gathered_head()
        self.send(
            "post",
            self.name("placements", run),
            {"items": [{"row": head, "folio": "12r"}]},
        )
        (joined,) = self.listed(run)
        self.assertTrue(joined["grouping"]["positions_gathered"])

    def test_a_rebuild_does_not_gather_twice(self):
        run, found = self.spectra()
        head, other = (r["id"] for r in found)
        self.placed(run, head, self.POINT)
        self.placed(run, other, {**self.POINT, "x": 50})
        self.decide(run, "join", {"rows": [head, other]})
        batch_rows.build_rows(run)
        (joined,) = self.listed(run)
        self.assertEqual(joined["positions"], 2)

    def test_separate_gives_each_row_back_its_own_position(self):
        run, found = self.spectra()
        names = {r["id"]: r["files"][0]["name"] for r in found}
        head, other = names
        first, second = self.POINT, {**self.POINT, "x": 50}
        self.placed(run, head, first)
        self.placed(run, other, second)
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        self.decide(run, "separate", {"row": joined["id"]})
        again = {r["files"][0]["name"]: r for r in self.listed(run)}
        self.assertEqual(again[names[head]]["cells"]["position"]["value"], first)
        self.assertEqual(again[names[other]]["cells"]["position"]["value"], second)

    def three_photos(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        for name in ("alpha.jpg", "beta.jpg", "gamma.jpg"):
            self.image(run, name)
        batch_rows.build_rows(run)
        return run, {r["files"][0]["name"]: r["id"] for r in self.listed(run)}

    def test_undoing_a_rejoin_gives_back_the_earlier_group(self):
        run, ids = self.three_photos()
        alpha, beta, gamma = (ids[n] for n in ("alpha.jpg", "beta.jpg", "gamma.jpg"))
        self.decide(run, "join", {"rows": [alpha, beta]})
        self.decide(run, "join", {"rows": [gamma, alpha]})
        (all_three,) = self.listed(run)
        self.assertEqual(all_three["grouping"]["count"], 3)
        self.decide(run, "separate", {"row": all_three["id"]})
        found = sorted(
            self.listed(run),
            key=lambda r: -r["grouping"]["count"] if r["grouping"] else 0,
        )
        self.assertEqual([(r["grouping"] or {}).get("count") for r in found], [2, None])

    def test_a_separation_without_a_head_anchor_still_cleans_the_head_row(self):
        run, found = self.spectra()
        head, part = (r["id"] for r in found)
        self.type_cell(run, part, "note", "part note")
        self.decide(run, "join", {"rows": [head, part]})
        run.refresh_from_db()
        groups = run.options["groups"]
        groups[0].pop("head")
        run.options = {**run.options, "groups": groups}
        run.save(update_fields=["options"])
        (joined,) = self.listed(run)
        self.decide(run, "separate", {"row": joined["id"]})
        by_file = {r["files"][0]["name"]: r for r in self.listed(run)}
        first, second = (f["files"][0]["name"] for f in found)
        self.assertNotIn("note", by_file[first]["cells"])
        self.assertEqual(by_file[second]["cells"]["note"]["value"], "part note")

    def test_a_part_whose_files_are_gone_comes_back_as_a_typed_row(self):
        run, found = self.spectra()
        head, other = (r["id"] for r in found)
        self.type_cell(run, other, "note", "other note")
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        gone = [f["name"] for f in found[1]["files"]]
        MeasurementItem.objects.filter(run=run, source_name__in=gone).delete()
        self.decide(run, "separate", {"row": joined["id"]})
        again = self.listed(run)
        typed = [r for r in again if r["origin"] == "typed"]
        self.assertEqual([r["cells"]["note"]["value"] for r in typed], ["other note"])

    def test_a_build_drops_the_anchors_of_files_that_are_gone_from_the_groupings(self):
        run, ids = self.three_photos()
        rows = [ids[n] for n in ("alpha.jpg", "beta.jpg", "gamma.jpg")]
        self.decide(run, "join", {"rows": rows})
        MeasurementItem.objects.filter(run=run, source_name="gamma.jpg").delete()
        batch_rows.build_rows(run)
        run.refresh_from_db()
        (entry,) = run.options["groups"]
        self.assertEqual(len(entry["anchors"]), 2)
        MeasurementItem.objects.filter(run=run, source_name="beta.jpg").delete()
        batch_rows.build_rows(run)
        run.refresh_from_db()
        self.assertEqual(run.options["groups"], [])

    def test_a_build_drops_a_separation_whose_files_are_gone(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        for name in ("Fe.png", "Cu.png", "Pb.png"):
            self.image(run, name, "MAXRF/f1")
        batch_rows.build_rows(run)
        (row,) = self.listed(run)
        self.decide(run, "separate", {"row": row["id"]})
        MeasurementItem.objects.filter(run=run).delete()
        batch_rows.build_rows(run)
        run.refresh_from_db()
        self.assertEqual(run.options["splits"], [])

    def test_the_head_keeps_its_identity_fields_in_a_hand_group(self):
        run, found = self.spectra()
        head, other = (r["id"] for r in found)
        code = found[0]["cells"]["code"]["value"]
        self.type_cell(run, other, "code", "Z9")
        self.decide(run, "join", {"rows": [head, other]})
        (joined,) = self.listed(run)
        self.assertEqual(joined["cells"]["code"]["value"], code)
        self.assertFalse(joined["cells"]["code"]["conflict"])

    def test_a_group_decision_needs_no_key_but_another_kind_does(self):
        run, found = self.spectra()
        body = {
            "kind": "group",
            "action": "join",
            "value": {"rows": [r["id"] for r in found]},
        }
        self.assertEqual(
            self.send("post", self.name("decisions", run), body).status_code, 200
        )
        body = {"kind": "technique", "action": "choose", "value": "xrf"}
        self.assertEqual(
            self.send("post", self.name("decisions", run), body).status_code, 400
        )

    def test_a_typed_row_cannot_be_grouped(self):
        run, found = self.spectra()
        typed = batch_rows.add_row(run)
        refused = self.decide(run, "join", {"rows": [found[0]["id"], str(typed.id)]})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], "group_typed")
        self.assertTrue(refused.json()["message"])

    def test_the_head_is_the_first_row_sent(self):
        run, found = self.spectra()
        ids = [r["id"] for r in found]
        self.decide(run, "join", {"rows": ids[::-1]})
        (row,) = self.listed(run)
        self.assertEqual(row["id"], ids[1])
        undone = self.decide(run, "separate", {"row": ids[1]})
        self.assertEqual(undone.status_code, 200)
        self.assertEqual(len(self.listed(run)), 2)

    def test_the_type_of_a_stored_analysis_is_refused(self):
        run, found = self.spectra()
        AnalysisRow.objects.filter(pk=found[0]["id"]).update(analysis_id=uuid.uuid4())
        refused = self.send(
            "patch",
            self.name("row", run, row_id=found[0]["id"]),
            {"field": "type", "value": "chemical_imaging"},
        )
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], "type_stored")
        self.assertTrue(refused.json()["message"])
        bulk = self.send(
            "patch",
            self.name("rows", run),
            {"rows": [r["id"] for r in found], "field": "type", "value": "point"},
        )
        self.assertEqual(bulk.json()["error"], "type_stored")

    def test_a_stray_error_message_is_never_an_error_code(self):
        run, found = self.spectra()
        with mock.patch.object(batch_rows, "set_cell", side_effect=ValueError("x y")):
            with self.assertRaises(ValueError):
                self.send(
                    "patch",
                    self.name("row", run, row_id=found[0]["id"]),
                    {"field": "note", "value": "a"},
                )

    def test_forgetting_a_folder_separation_brings_the_folder_group_back(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        for name in ("Fe.png", "Cu.png", "Pb.png"):
            self.image(run, name, "MAXRF/f1")
        batch_rows.build_rows(run)
        (row,) = self.listed(run)
        self.decide(run, "separate", {"row": row["id"]})
        first = self.listed(run)[0]
        self.assertEqual(len(self.listed(run)), 3)
        done = self.send(
            "post",
            self.name("decisions", run),
            {"kind": "group", "forget": True, "value": {"row": first["id"]}},
        )
        self.assertEqual(done.status_code, 200)
        (back,) = self.listed(run)
        self.assertEqual(back["grouping"]["by"], "folder")

    def test_forgetting_a_group_drops_it_and_rebuilds(self):
        run, found = self.spectra()
        self.decide(run, "join", {"rows": [r["id"] for r in found]})
        (joined,) = self.listed(run)
        done = self.send(
            "post",
            self.name("decisions", run),
            {"kind": "group", "forget": True, "value": {"row": joined["id"]}},
        )
        self.assertEqual(done.status_code, 200)
        self.assertEqual(len(self.listed(run)), 2)
        bad = self.send(
            "post",
            self.name("decisions", run),
            {"kind": "group", "forget": True, "value": {"row": str(uuid.uuid4())}},
        )
        self.assertEqual(bad.status_code, 400)


class DecisionTests(ApiCase):
    def decide(self, run, kind, key, action, value=None, remember=None):
        body = {"kind": kind, "key": key, "action": action}
        if value is not None:
            body["value"] = value
        if remember is not None:
            body["remember"] = remember
        return self.send("post", self.name("decisions", run), body)

    def tabled(self, **options):
        run = self.make_batch(state="collecting", **{**CAMPAIGN, **options})
        self.post_files(run, SimpleUploadedFile("S1_f12v_X03.mca", b"alpha"))
        self.table_upload(run)
        return self.prepared_from(run)

    def test_to_decide_lists_what_the_build_left(self):
        run = self.tabled()
        body = self.client.get(self.name("to-decide", run)).json()
        found = {(i["kind"], i["key"]) for i in body["items"]}
        self.assertIn(("naming_rule", "files"), found)
        self.assertIn(("unknown_column", "Opérateur"), found)
        self.assertEqual(
            set(body["items"][0]), {"kind", "key", "rows", "detail", "label"}
        )

    def test_the_naming_rule_is_confirmed(self):
        run = self.tabled()
        response = self.decide(run, "naming_rule", "files", "confirm")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("naming_rule", {i["kind"] for i in response.json()["items"]})
        run.refresh_from_db()
        self.assertIs(run.options["naming_rule_confirmed"], True)

    def test_a_map_decision_is_remembered_for_the_next_batch(self):
        first = self.tabled()
        response = self.decide(
            first, "unknown_column", "Opérateur", "map", "note", remember=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            ("unknown_column", "Opérateur"),
            {(i["kind"], i["key"]) for i in response.json()["items"]},
        )
        self.assertEqual(
            settings_store.load(self.editor, "column")["operateur"], "note"
        )
        second = self.tabled()
        self.assertNotIn(
            ("unknown_column", "Opérateur"),
            {
                (i["kind"], i["key"])
                for i in self.client.get(self.name("to-decide", second)).json()["items"]
            },
        )

    def test_an_answer_without_remember_applies_to_this_campaign_only(self):
        first = self.tabled()
        response = self.decide(first, "unknown_column", "Opérateur", "map", "note")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            ("unknown_column", "Opérateur"),
            {(i["kind"], i["key"]) for i in response.json()["items"]},
        )
        self.assertEqual(settings_store.load(self.editor, "column"), {})
        first.refresh_from_db()
        self.assertEqual(first.options["answers"], {"column": {"operateur": "note"}})
        again = self.client.get(self.name("to-decide", first)).json()["items"]
        self.assertNotIn(
            ("unknown_column", "Opérateur"), {(i["kind"], i["key"]) for i in again}
        )
        second = self.tabled()
        self.assertIn(
            ("unknown_column", "Opérateur"),
            {
                (i["kind"], i["key"])
                for i in self.client.get(self.name("to-decide", second)).json()["items"]
            },
        )

    def test_an_answer_can_be_changed_in_the_campaign(self):
        run = self.tabled()
        self.decide(run, "unknown_column", "Opérateur", "ignore")
        self.decide(run, "unknown_column", "Opérateur", "map", "note")
        run.refresh_from_db()
        self.assertEqual(run.options["answers"], {"column": {"operateur": "note"}})

    def test_an_answer_wins_over_the_remembered_one_in_this_campaign(self):
        settings_store.remember(self.editor, "column", "Opérateur", "ignore")
        run = self.tabled()
        self.decide(run, "unknown_column", "Opérateur", "map", "note")
        tables = self.client.get(self.name("tables", run)).json()["tables"]
        columns = {c["header"]: c["field"] for c in tables[0]["columns"]}
        self.assertEqual(columns["Opérateur"], "note")
        self.assertEqual(
            settings_store.load(self.editor, "column"), {"operateur": "ignore"}
        )

    def test_remember_must_be_a_bool(self):
        run = self.tabled()
        for bad in ("yes", 1, None, [True]):
            response = self.send(
                "post",
                self.name("decisions", run),
                {
                    "kind": "unknown_column",
                    "key": "Opérateur",
                    "action": "ignore",
                    "remember": bad,
                },
            )
            self.assertEqual(response.status_code, 400, bad)
        self.assertEqual(settings_store.load(self.editor, "column"), {})

    def test_an_ignored_column_is_not_asked_again(self):
        first = self.tabled()
        self.decide(first, "unknown_column", "Opérateur", "ignore", remember=True)
        self.assertEqual(
            settings_store.load(self.editor, "column")["operateur"], "ignore"
        )
        second = self.tabled()
        found = {
            (i["kind"], i["key"])
            for i in self.client.get(self.name("to-decide", second)).json()["items"]
        }
        self.assertNotIn(("unknown_column", "Opérateur"), found)

    def test_an_unknown_word_is_mapped_to_a_family_or_excluded(self):
        run = self.tabled()
        mapped = self.decide(run, "unknown_word", "rouge", "map", "xrf", remember=True)
        self.assertEqual(mapped.status_code, 200)
        self.assertEqual(settings_store.load(self.editor, "word")["rouge"], "xrf")
        self.assertEqual(
            self.decide(run, "unknown_word", "rouge", "map", "nonsense").status_code,
            400,
        )
        excluded = self.decide(run, "unknown_word", "bleu", "exclude")
        self.assertEqual(excluded.status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.options["excluded_words"], ["bleu"])
        self.decide(run, "unknown_word", "bleu", "exclude")
        run.refresh_from_db()
        self.assertEqual(run.options["excluded_words"], ["bleu"])

    def exported(self, genre, name="7"):
        run = self.make_batch(state="collecting", **CAMPAIGN)
        data = export_bytes([line(Name=name, Character=genre, Identifier="12v")])
        self.post_files(run, SimpleUploadedFile("export.csv", data, "text/csv"))
        return self.prepared_from(run)

    def pending(self, run):
        body = self.client.get(self.name("to-decide", run)).json()
        return {(i["kind"], i["key"]) for i in body["items"]}

    def test_an_unknown_genre_is_mapped_to_a_kind_and_a_family(self):
        run = self.exported("Mystery")
        self.assertIn(("unknown_word", "Mystery"), self.pending(run))
        for bad in (
            "xrf",
            {"kind": "sample", "family": None},
            {"kind": "point", "family": "nonsense"},
            {"kind": "point"},
        ):
            self.assertEqual(
                self.decide(run, "unknown_word", "Mystery", "map", bad).status_code, 400
            )
        value = {"kind": "imaging", "family": "xrf"}
        response = self.decide(
            run, "unknown_word", "Mystery", "map", value, remember=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            ("unknown_word", "Mystery"),
            {(i["kind"], i["key"]) for i in response.json()["items"]},
        )
        self.assertEqual(
            settings_store.load(self.editor, "word")["genre:mystery"], value
        )
        row = AnalysisRow.objects.get(run=run)
        self.assertEqual(row.kind, "imaging")
        self.assertEqual(row.cells["technique"]["value"], "xrf")
        self.assertNotIn(
            ("unknown_word", "Mystery"), self.pending(self.exported("Mystery"))
        )

    def test_an_excluded_genre_or_word_is_no_longer_asked_about(self):
        run = self.exported("Mystery")
        self.decide(run, "unknown_word", "Mystery", "exclude")
        self.assertNotIn(("unknown_word", "Mystery"), self.pending(run))
        run.refresh_from_db()
        self.assertEqual(run.options["excluded_words"], ["Mystery"])
        words = self.make_batch(state="collecting", **CAMPAIGN)
        self.table_upload(words, "Code;Folio;Zone;Technique\nS1;12v;rouge;Quantum\n")
        words = self.prepared_from(words)
        self.assertIn(("unknown_word", "Quantum"), self.pending(words))
        self.decide(words, "unknown_word", "Quantum", "exclude")
        self.assertNotIn(("unknown_word", "Quantum"), self.pending(words))
        row = AnalysisRow.objects.get(run=words)
        self.assertIsNone(row.cells["technique"]["value"])

    def test_a_setting_key_that_would_not_fit_is_refused(self):
        genre = "g" * 199
        run = self.exported(genre)
        self.assertIn(("unknown_word", genre), self.pending(run))
        response = self.decide(
            run, "unknown_word", genre, "map", {"kind": "point", "family": None}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(settings_store.load(self.editor, "word"), {})
        self.assertEqual(
            self.decide(run, "unknown_column", "c" * 201, "ignore").status_code, 400
        )

    def test_a_storage_that_cannot_be_read_answers_503_and_keeps_the_decision_undone(
        self,
    ):
        run = self.tabled()
        with mock.patch.object(batch_rows, "build_rows", side_effect=OSError("gone")):
            response = self.decide(run, "naming_rule", "files", "confirm")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "storage_unavailable")
        run.refresh_from_db()
        self.assertNotIn("naming_rule_confirmed", run.options)

    def test_deciding_refreshes_the_batch_date(self):
        run = self.tabled()
        old = timezone.now() - timedelta(days=40)
        MeasurementRun.objects.filter(pk=run.pk).update(updated_at=old)
        self.decide(run, "unknown_column", "Opérateur", "ignore")
        run.refresh_from_db()
        self.assertGreater(run.updated_at, old + timedelta(days=39))

    def test_a_kept_source_is_remembered_for_that_field(self):
        run = self.tabled()
        response = self.decide(run, "conflict", "date", "keep", "table", remember=True)
        self.assertEqual(response.status_code, 200)
        order = settings_store.load(self.editor, "priority")["date"]
        self.assertEqual(order[2], "table")
        self.assertEqual(sorted(order), sorted(set(order)))
        self.assertIn("campaign", order)
        self.assertEqual(
            self.decide(run, "conflict", "date", "keep", "nowhere").status_code, 400
        )

    def test_a_kept_source_goes_after_existing_and_typed(self):
        run = self.tabled()
        self.decide(run, "conflict", "date", "keep", "table", remember=True)
        self.assertEqual(
            settings_store.load(self.editor, "priority")["date"],
            ["existing", "typed", "table", "header", "name", "campaign"],
        )
        self.decide(run, "conflict", "code", "keep", "name", remember=True)
        order = settings_store.load(self.editor, "priority")["code"]
        self.assertEqual(order[:3], ["existing", "typed", "name"])
        self.assertEqual(sorted(order), sorted(set(order)))

    def test_a_decision_key_over_200_characters_is_refused(self):
        run = self.tabled()
        response = self.decide(run, "unknown_word", "x" * 201, "exclude")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "bad_request")
        self.assertEqual(
            self.decide(run, "unknown_word", "x" * 200, "exclude").status_code, 200
        )

    def test_a_pair_decision_is_kept_in_the_options(self):
        run = self.make_batch(state="collecting")
        self.assertEqual(
            self.decide(
                run, "ambiguous_pair", "a | b", "join", "xrf:3@12v"
            ).status_code,
            200,
        )
        self.assertEqual(
            self.decide(run, "ambiguous_pair", "c | d", "separate").status_code, 200
        )
        run.refresh_from_db()
        self.assertEqual(
            run.options["pairs"],
            {
                "a | b": {"action": "join", "value": "xrf:3@12v"},
                "c | d": {"action": "separate", "value": None},
            },
        )

    def test_an_unknown_kind_or_action_is_refused(self):
        run = self.tabled()
        for kind, action in (
            ("colour", "map"),
            ("naming_rule", "map"),
            ("unknown_column", "keep"),
        ):
            response = self.decide(run, kind, "x", action, "note")
            self.assertEqual(response.status_code, 400, (kind, action))
            self.assertEqual(response.json()["error"], "bad_request")
        self.assertEqual(
            self.decide(run, "unknown_column", "x", "map", "bogus").status_code, 400
        )
        self.assertEqual(
            self.send("post", self.name("decisions", run), {"kind": 3}).status_code, 400
        )


class TargetChoiceTests(ApiCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)

    def decide(
        self, run, kind, key, action=None, value=None, remember=None, forget=None
    ):
        body = {"kind": kind, "key": key}
        for name, given in (
            ("action", action),
            ("value", value),
            ("remember", remember),
            ("forget", forget),
        ):
            if given is not None:
                body[name] = given
        return self.send("post", self.name("decisions", run), body)

    def test_a_technique_item_typed_in_the_cell_makes_the_row_ready(self):
        run = self.make_batch(**CAMPAIGN)
        self.table_upload(
            run, "Code;Folio;Zone;Technique\nQ7;12v;rouge;mystery\n", "points.csv"
        )
        run = self.prepared_from(run)
        row = AnalysisRow.objects.get(run=run)
        response = self.send(
            "patch",
            self.name("row", run, row_id=row.id),
            {"field": "technique", "value": XRF_ITEMS[1]},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["row"]["state"], "ready")
        row.refresh_from_db()
        self.assertEqual(row.cells["technique"]["value"], XRF_ITEMS[1])
        plan = self.client.get(self.name("plan", run)).json()
        self.assertNotIn("technique_undecided", str(plan))

    def test_a_value_that_is_neither_a_family_nor_an_item_is_refused(self):
        run = self.make_batch(**CAMPAIGN)
        self.table_upload(
            run, "Code;Folio;Zone;Technique\nQ7;12v;rouge;mystery\n", "points.csv"
        )
        run = self.prepared_from(run)
        row = AnalysisRow.objects.get(run=run)
        response = self.send(
            "patch",
            self.name("row", run, row_id=row.id),
            {"field": "technique", "value": str(uuid.uuid4())},
        )
        self.assertEqual(response.status_code, 400)

    def typed_run(self, **options):
        run = self.make_batch(state="review", **{**CAMPAIGN, **options})
        row = batch_rows.add_row(run)
        for field, value in (
            ("code", "X3"),
            ("technique", "xrf"),
            ("folio", "12v"),
            ("word", "Lettrine"),
        ):
            batch_rows.set_cell(row, field, value)
        batch_rows.build_rows(run)
        run.refresh_from_db()
        return run

    def kinds(self, response):
        return {(i["kind"], i["key"]) for i in response.json()["items"]}

    def test_a_built_run_asks_its_technique_and_its_component(self):
        run = self.typed_run()
        found = self.kinds(self.client.get(self.name("to-decide", run)))
        self.assertIn(("technique", "xrf"), found)
        self.assertIn(("component", "12v|lettrine"), found)

    def test_a_technique_is_chosen_and_remembered(self):
        run = self.typed_run()
        response = self.decide(
            run, "technique", "xrf", "choose", XRF_ITEMS[0], remember=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(("technique", "xrf"), self.kinds(response))
        run.refresh_from_db()
        self.assertEqual(run.options["techniques"], {"xrf": XRF_ITEMS[0]})
        self.assertEqual(
            settings_store.load(self.editor, "technique"), {"xrf": XRF_ITEMS[0]}
        )

    def test_a_technique_choice_is_withdrawn_and_its_question_comes_back(self):
        run = self.typed_run()
        self.decide(run, "technique", "xrf", "choose", XRF_ITEMS[0])
        response = self.decide(run, "technique", "xrf", forget=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(("technique", "xrf"), self.kinds(response))
        run.refresh_from_db()
        self.assertEqual(run.options["techniques"], {})

    def test_a_technique_chosen_without_remember_is_not_stored_in_the_settings(self):
        run = self.typed_run()
        self.decide(run, "technique", "xrf", "choose", XRF_ITEMS[0])
        run.refresh_from_db()
        self.assertEqual(run.options["techniques"], {"xrf": XRF_ITEMS[0]})
        self.assertEqual(settings_store.load(self.editor, "technique"), {})

    def test_an_item_outside_the_technique_list_is_a_bad_value(self):
        run = self.typed_run()
        for value in (str(uuid.uuid4()), "not an id", {"x": 1}):
            response = self.decide(run, "technique", "xrf", "choose", value)
            self.assertEqual(response.status_code, 400, value)
            self.assertEqual(response.json()["error"], "bad_value")
        run.refresh_from_db()
        self.assertNotIn("techniques", run.options)

    def test_a_family_that_does_not_exist_is_refused(self):
        run = self.typed_run()
        response = self.decide(run, "technique", "nope", "choose", XRF_ITEMS[0])
        self.assertEqual(response.status_code, 400)

    def test_a_component_is_chosen_three_ways(self):
        key = "12v|lettrine"
        for action, value, expected in (
            (
                "existing",
                str(self.comp1.pk),
                {"action": "existing", "component": str(self.comp1.pk)},
            ),
            ("document", None, {"action": "document"}),
            (
                "create",
                {
                    "name": {"en": "Initial", "fr": "Lettrine"},
                    "type": self.type_item,
                    "colour": self.colour_item,
                },
                {
                    "action": "create",
                    "name": {"en": "Initial", "fr": "Lettrine"},
                    "type": self.type_item,
                    "colour": self.colour_item,
                },
            ),
        ):
            run = self.typed_run()
            response = self.decide(run, "component", key, action, value)
            self.assertEqual(response.status_code, 200, action)
            self.assertNotIn(("component", key), self.kinds(response), action)
            run.refresh_from_db()
            self.assertEqual(run.options["components"][key], expected)

    def test_a_pair_that_names_no_pending_pair_is_dropped_by_the_rebuild(self):
        run = self.typed_run()
        response = self.decide(run, "ambiguous_pair", "a | b", "separate")
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.options["pairs"], {})

    def test_a_component_creation_needs_both_languages_and_a_listed_type(self):
        run = self.typed_run()
        good = {"name": {"en": "Initial", "fr": "Lettrine"}, "type": self.type_item}
        for bad in (
            {**good, "name": {"en": "Initial"}},
            {**good, "name": {"en": "Initial", "fr": " "}},
            {**good, "type": str(uuid.uuid4())},
            {**good, "colour": str(uuid.uuid4())},
            {"name": good["name"]},
        ):
            response = self.decide(run, "component", "12v|lettrine", "create", bad)
            self.assertEqual((response.status_code, str(bad)), (400, str(bad)))
        run.refresh_from_db()
        self.assertNotIn("components", run.options)

    def test_an_existing_component_must_belong_to_the_document(self):
        run = self.typed_run()
        response = self.decide(
            run,
            "component",
            "12v|lettrine",
            "existing",
            str(self.components["open"].pk),
        )
        self.assertEqual(response.status_code, 400)

    def test_a_component_decision_needs_its_notice(self):
        run = self.typed_run()
        response = self.decide(run, "component", "9z|unknown", "document")
        self.assertEqual(response.status_code, 400)

    def typed_row(self, run, word, folio="12v", code="X9", **extra):
        row = batch_rows.add_row(run)
        for field, value in (
            ("code", code),
            ("technique", "xrf"),
            ("word", word),
            *(([("folio", folio)] if folio else [])),
            *extra.items(),
        ):
            batch_rows.set_cell(row, field, value)
        batch_rows.build_rows(run)
        return row

    def rows_of(self, run):
        return {
            r["id"]: r for r in self.client.get(self.name("rows", run)).json()["rows"]
        }

    def notices(self, run, kind="component"):
        items = self.client.get(self.name("to-decide", run)).json()["items"]
        return {i["key"]: i for i in items if i["kind"] == kind}

    def test_a_row_carries_the_key_of_the_notice_that_lists_it(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        accented = self.typed_row(run, "Étoile Ornée")
        bare = self.typed_row(run, "Lettrine", folio=None, code="X8")
        rows = self.rows_of(run)
        notices = self.notices(run)
        for row in (accented, bare):
            group = rows[str(row.id)]["group"]
            self.assertIsNotNone(group)
            self.assertEqual(notices[group]["rows"], [rows[str(row.id)]["key"]])
        self.assertTrue(rows[str(bare.id)]["group"].startswith("-|"))
        self.assertNotEqual(rows[str(accented.id)]["group"], "12v|Étoile Ornée")

    def test_a_row_without_a_word_or_on_a_stored_analysis_has_no_group(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = batch_rows.add_row(run)
        stored = AnalysisRow.objects.create(
            run=run,
            position=5,
            key="existing",
            origin="existing",
            analysis_id=uuid.uuid4(),
            cells={
                "word": {"value": "Lettrine", "degree": "typed", "source": "typed"},
                "folio": {"value": "12v", "degree": "typed", "source": "typed"},
            },
            state="ready",
        )
        rows = self.rows_of(run)
        self.assertIsNone(rows[str(row.id)]["group"])
        self.assertIsNone(rows[str(stored.id)]["group"])

    def test_the_answers_that_return_rows_carry_the_group(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = self.typed_row(run, "Lettrine")
        one = self.client.get(f"{self.name('rows', run)}?row={row.id}").json()
        self.assertEqual(one["rows"][0]["group"], "12v|lettrine")
        many = self.send(
            "patch",
            self.name("rows", run),
            {"rows": [str(row.id)], "field": "word", "value": "Ornement"},
        ).json()
        self.assertEqual(many["rows"][0]["group"], "12v|ornement")
        single = self.send(
            "patch",
            self.name("row", run, row_id=row.id),
            {"field": "word", "value": "Lettrine"},
        ).json()
        self.assertEqual(single["row"]["group"], "12v|lettrine")

    def test_typing_a_new_word_gives_the_new_group_its_notice(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = self.typed_row(run, "Lettrine")
        self.assertEqual(set(self.notices(run)), {"12v|lettrine"})
        self.send(
            "patch",
            self.name("row", run, row_id=row.id),
            {"field": "word", "value": "Ornement"},
        )
        self.assertEqual(set(self.notices(run)), {"12v|ornement"})
        self.send(
            "patch",
            self.name("rows", run),
            {"rows": [str(row.id)], "field": "word", "value": "Lettrine"},
        )
        self.assertEqual(set(self.notices(run)), {"12v|lettrine"})
        self.send(
            "patch",
            self.name("row", run, row_id=row.id),
            {"field": "folio", "value": "13r"},
        )
        self.assertEqual(set(self.notices(run)), {"13r|lettrine"})

    def test_typing_a_technique_family_changes_the_technique_notice(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = self.typed_row(run, "Lettrine")
        self.assertEqual(set(self.notices(run, "technique")), {"xrf"})
        self.send(
            "patch",
            self.name("row", run, row_id=row.id),
            {"field": "technique", "value": "xrd"},
        )
        self.assertEqual(set(self.notices(run, "technique")), {"xrd"})

    def test_a_component_choice_gone_stale_is_asked_again_when_the_notices_refresh(
        self,
    ):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.typed_row(run, "Lettrine")
        key = "12v|lettrine"
        stale = {"action": "existing", "component": str(uuid.uuid4())}
        batch_rows.set_options(run, components={key: stale})
        batch_rows.refresh_notices(run)
        self.assertIn(key, self.notices(run))

    def test_an_edit_that_cannot_change_the_notices_rebuilds_nothing(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = self.typed_row(run, "Lettrine")
        with mock.patch.object(
            batch_rows, "refresh_notices", wraps=batch_rows.refresh_notices
        ) as refresh:
            for field, value in (("date", "2026-02-11"), ("note", "x"), ("code", "X7")):
                answer = self.send(
                    "patch",
                    self.name("row", run, row_id=row.id),
                    {"field": field, "value": value},
                )
                self.assertEqual(answer.status_code, 200, field)
            self.assertEqual(refresh.call_count, 0)
            self.send(
                "patch",
                self.name("row", run, row_id=row.id),
                {"field": "word", "value": "Ornement"},
            )
            self.assertEqual(refresh.call_count, 1)

    def test_a_decided_group_is_listed_and_can_be_decided_again(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = self.typed_row(run, "Lettrine")
        key = "12v|lettrine"
        created = {
            "name": {"en": "Initial", "fr": "Lettrine"},
            "type": self.type_item,
            "colour": self.colour_item,
        }
        for action, value, stored in (
            (
                "existing",
                str(self.comp1.pk),
                {"action": "existing", "component": str(self.comp1.pk)},
            ),
            ("create", created, {"action": "create", **created}),
            ("document", None, {"action": "document"}),
        ):
            answer = self.decide(run, "component", key, action, value)
            self.assertEqual(answer.status_code, 200, action)
            self.assertNotIn(key, self.notices(run))
            body = self.client.get(self.name("to-decide", run)).json()
            self.assertEqual(
                body["decided"],
                [
                    {
                        "key": key,
                        "rows": [self.rows_of(run)[str(row.id)]["key"]],
                        "decision": stored,
                    }
                ],
                action,
            )

    def test_a_group_with_a_written_row_cannot_be_decided_again(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = self.typed_row(run, "Lettrine")
        self.decide(run, "component", "12v|lettrine", "document")
        AnalysisRow.objects.filter(pk=row.pk).update(state="written")
        answer = self.decide(
            run, "component", "12v|lettrine", "existing", str(self.comp1.pk)
        )
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))
        run.refresh_from_db()
        self.assertEqual(
            run.options["components"]["12v|lettrine"], {"action": "document"}
        )
        self.assertEqual(
            self.client.get(self.name("to-decide", run)).json()["decided"], []
        )

    def test_a_group_nobody_holds_is_not_decided_again(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.typed_row(run, "Lettrine")
        self.decide(run, "component", "12v|lettrine", "document")
        answer = self.decide(run, "component", "9z|unknown", "document")
        self.assertEqual(answer.status_code, 400)

    def test_deciding_a_group_again_is_refused_to_another_user(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.typed_row(run, "Lettrine")
        other = User.objects.create_user("group_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        answer = self.decide(run, "component", "12v|lettrine", "document")
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_the_typed_rows_of_a_campaign_are_bounded(self):
        run = self.make_batch(state="review")
        AnalysisRow.objects.bulk_create(
            AnalysisRow(
                run=run, position=n, key=f"typed:{n}", kind="point", origin="typed"
            )
            for n in range(MAX_TYPED_ROWS)
        )
        response = self.send("post", self.name("rows", run), {})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "too_many")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), MAX_TYPED_ROWS)

    def test_the_excluded_words_are_bounded(self):
        run = self.make_batch(
            state="collecting",
            excluded_words=[f"word{n}" for n in range(MAX_EXCLUDED_WORDS)],
        )
        response = self.decide(run, "unknown_word", "one more", "exclude")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "too_many")
        again = self.decide(run, "unknown_word", "word3", "exclude")
        self.assertEqual(again.status_code, 200)

    def test_the_pair_decisions_are_bounded(self):
        run = self.make_batch(
            state="collecting",
            pairs={
                f"p{n}": {"action": "separate", "value": None} for n in range(MAX_PAIRS)
            },
        )
        response = self.decide(run, "ambiguous_pair", "one more", "separate")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "too_many")
        again = self.decide(run, "ambiguous_pair", "p3", "join", "x")
        self.assertEqual(again.status_code, 200)

    def test_the_too_many_message_is_worded_in_both_languages(self):
        run = self.make_batch(
            state="collecting", excluded_words=["w"] * MAX_EXCLUDED_WORDS
        )
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        response = self.decide(run, "unknown_word", "other", "exclude")
        self.assertEqual(
            response.json()["message"], "Trop d'entrées pour une seule campagne."
        )

    def test_the_techniques_route_lists_only_the_items_of_the_family(self):
        response = self.client.get(self.name("techniques") + "?family=xrf")
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual([i["id"] for i in items], XRF_ITEMS[:2])
        self.assertEqual(set(items[0]), {"id", "labels"})
        self.assertIn("private", response.headers["Cache-Control"])

    def test_the_techniques_route_refuses_an_unknown_family(self):
        for query in ("?family=nope", "?family="):
            response = self.client.get(self.name("techniques") + query)
            self.assertEqual((query, response.status_code), (query, 400))

    def test_the_techniques_route_without_family_lists_every_item_with_its_family(self):
        spare = ListItem.objects.create(
            id=uuid.uuid4(),
            list=List.objects.get(name="campaign.analysis_technique_used"),
            uri="https://example.org/no-preset",
            sortorder=9,
        )
        ListItemValue.objects.create(
            list_item=spare, valuetype_id="prefLabel", language_id="en", value="Zeta"
        )
        response = self.client.get(self.name("techniques"))
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual(
            [i["id"] for i in items],
            [
                c["id"]
                for c in batch_targets.labelled(
                    batch_targets.ordered_techniques(
                        batch_targets.items_of("technique")
                    )
                )
            ],
        )
        self.assertEqual(items[-1]["id"], str(spare.id))
        self.assertEqual(set(items[0]), {"id", "labels", "family"})
        families = {i["id"]: i["family"] for i in items}
        self.assertEqual(families[XRF_ITEMS[0]], "xrf")
        self.assertIsNone(families[str(spare.id)])

    def test_the_techniques_route_sorts_in_the_language_of_the_lang_parameter(self):
        made = []
        for sortorder, (en, fr) in enumerate((("Alpha", "Zeta"), ("Beta", "Eta"))):
            item = ListItem.objects.create(
                id=uuid.uuid4(),
                list=List.objects.get(name="campaign.analysis_technique_used"),
                uri=f"https://example.org/lang-{sortorder}",
                sortorder=20 + sortorder,
            )
            for code, text in (("en", en), ("fr", fr)):
                ListItemValue.objects.create(
                    list_item=item,
                    valuetype_id="prefLabel",
                    language_id=code,
                    value=text,
                )
            made.append(str(item.id))

        def order(lang):
            response = self.client.get(self.name("techniques") + f"?lang={lang}")
            return [i["id"] for i in response.json()["items"] if i["id"] in made]

        self.assertEqual(order("en"), made)
        self.assertEqual(order("fr"), made[::-1])

    def test_the_techniques_route_is_for_resource_editors(self):
        reader = User.objects.create_user("plain_reader_2", password="x")
        self.client.force_login(reader)
        response = self.client.get(self.name("techniques") + "?family=xrf")
        self.assertEqual(response.status_code, 403)

    def test_an_instrument_that_is_not_one_is_dropped_from_the_options(self):
        run = self.make_batch()
        response = self.send(
            "patch",
            self.name("options", run),
            {
                "instruments": {
                    "xrf": str(self.operator.pk),
                    "fors": str(self.instrument.pk),
                }
            },
        )
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.options["instruments"], {"fors": str(self.instrument.pk)})
        self.assertEqual(
            response.json()["run"]["options"]["instruments"],
            {"fors": str(self.instrument.pk)},
        )

    def test_the_instruments_option_is_checked_for_shape(self):
        run = self.make_batch()
        for bad in ({"nope": str(self.instrument.pk)}, {"xrf": "x"}, ["xrf"], "xrf"):
            response = self.send(
                "patch", self.name("options", run), {"instruments": bad}
            )
            self.assertEqual((str(bad), response.status_code), (str(bad), 400))


class FieldTrialDecisionTests(ApiCase):
    def decide(self, run, kind, key, action, value=None, remember=None):
        body = {"kind": kind, "key": key, "action": action}
        if value is not None:
            body["value"] = value
        if remember is not None:
            body["remember"] = remember
        return self.send("post", self.name("decisions", run), body)

    def mixed(self, **options):
        run = self.make_batch(state="review", **{**CAMPAIGN, **options})
        for name in ("AB12_f12v_X03.mca", "Shelf4417_f10r_X04.mca"):
            self.measure(run, name)
        return run

    def shelfmark(self):
        return mock.patch.object(
            batch_rows.prepare, "load_snapshot", return_value=([], "AB 12")
        )

    def kinds(self, response):
        return {i["kind"]: i for i in response.json()["items"]}

    def test_the_files_of_another_object_are_listed_to_decide(self):
        run = self.mixed()
        with self.shelfmark():
            batch_rows.build_rows(run)
        body = self.client.get(self.name("to-decide", run)).json()
        (notice,) = [i for i in body["items"] if i["kind"] == "other_object"]
        self.assertEqual(notice["key"], "files")
        self.assertEqual(notice["detail"]["count"], 1)
        self.assertEqual(notice["detail"]["examples"], ["Shelf4417_f10r_X04.mca"])

    def other_ids(self, run):
        return [
            str(i.id)
            for i in MeasurementItem.objects.filter(
                run=run, source_name__startswith="Shelf"
            )
        ]

    def test_keeping_the_files_of_another_object_reads_them_as_rows(self):
        run = self.mixed()
        with self.shelfmark():
            batch_rows.build_rows(run)
            response = self.decide(run, "other_object", "files", "keep")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("other_object", self.kinds(response))
        run.refresh_from_db()
        self.assertEqual(
            run.options["other_object"],
            {"keep": self.other_ids(run), "set_aside": []},
        )
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 2)

    def test_setting_the_files_of_another_object_aside_keeps_them_out(self):
        run = self.mixed()
        with self.shelfmark():
            batch_rows.build_rows(run)
            response = self.decide(run, "other_object", "files", "set_aside")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("other_object", self.kinds(response))
        run.refresh_from_db()
        wanted = {"keep": [], "set_aside": self.other_ids(run)}
        self.assertEqual(run.options["other_object"], wanted)
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)
        body = self.client.get(self.name("run", run)).json()
        self.assertEqual(body["run"]["options"]["other_object"], wanted)

    def test_a_later_decision_moves_only_the_files_it_covers(self):
        run = self.mixed()
        with self.shelfmark():
            batch_rows.build_rows(run)
            self.decide(run, "other_object", "files", "set_aside")
            first = self.other_ids(run)
            self.measure(run, "Shelf4417_f11r_X05.mca")
            batch_rows.build_rows(run)
            response = self.decide(run, "other_object", "files", "keep")
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        both = self.other_ids(run)
        self.assertEqual(run.options["other_object"]["set_aside"], first)
        self.assertEqual(
            run.options["other_object"]["keep"], [i for i in both if i not in first]
        )
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 2)

    def test_deciding_again_on_the_same_files_moves_them_to_the_other_list(self):
        run = self.mixed()
        MeasurementRun.objects.filter(pk=run.pk).update(state="collecting")
        with self.shelfmark():
            batch_rows.build_rows(run)
            self.decide(run, "other_object", "files", "keep")
            self.decide(run, "other_object", "files", "set_aside")
        run.refresh_from_db()
        self.assertEqual(
            run.options["other_object"],
            {"set_aside": self.other_ids(run), "keep": []},
        )

    def test_an_other_object_decision_needs_a_pending_notice(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.measure(run, "AB12_f12v_X03.mca")
        with self.shelfmark():
            batch_rows.build_rows(run)
            for action in ("keep", "set_aside"):
                response = self.decide(run, "other_object", "files", action)
                self.assertEqual(response.status_code, 400, action)
        run.refresh_from_db()
        self.assertNotIn("other_object", run.options)

    def test_an_other_object_decision_needs_its_key_and_an_action_of_its_own(self):
        run = self.mixed()
        with self.shelfmark():
            batch_rows.build_rows(run)
            for key, action in (("files", "map"), ("x", "keep"), ("files", "join")):
                response = self.decide(run, "other_object", key, action)
                self.assertEqual(response.status_code, 400, (key, action))
        run.refresh_from_db()
        self.assertNotIn("other_object", run.options)

    def twins(self, **options):
        run = self.make_batch(state="review", **{**CAMPAIGN, **options})
        for folder in ("sample_1", "sample_2"):
            self.measure(run, "x.spx", relative_dir=folder)
        return run

    def test_files_of_one_name_in_two_folders_are_listed_to_decide(self):
        run = self.twins()
        with self.shelfmark():
            batch_rows.build_rows(run)
        body = self.client.get(self.name("to-decide", run)).json()
        (notice,) = [i for i in body["items"] if i["kind"] == "same_name"]
        self.assertEqual(notice["detail"]["count"], 1)
        self.assertEqual(
            notice["detail"]["examples"], [["sample_1/x.spx", "sample_2/x.spx"]]
        )
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)

    def test_joining_or_separating_same_name_files_is_recorded_and_applied(self):
        for action, rows_wanted in (("join", 1), ("separate", 2)):
            run = self.twins()
            with self.shelfmark():
                batch_rows.build_rows(run)
                response = self.decide(run, "same_name", "files", action)
            self.assertEqual(response.status_code, 200, action)
            self.assertNotIn("same_name", self.kinds(response))
            run.refresh_from_db()
            self.assertEqual(run.options["same_name"], action)
            self.assertEqual(AnalysisRow.objects.filter(run=run).count(), rows_wanted)
            body = self.client.get(self.name("run", run)).json()
            self.assertEqual(body["run"]["options"]["same_name"], action)

    def test_a_same_name_decision_needs_a_pending_notice_and_a_known_action(self):
        run = self.mixed()
        with self.shelfmark():
            batch_rows.build_rows(run)
            self.assertEqual(
                self.decide(run, "same_name", "files", "join").status_code, 400
            )
            twins = self.twins()
            batch_rows.build_rows(twins)
            for action in ("keep", "map"):
                response = self.decide(twins, "same_name", "files", action)
                self.assertEqual(response.status_code, 400, action)
            response = self.decide(twins, "same_name", "x", "join")
            self.assertEqual(response.status_code, 400)
        twins.refresh_from_db()
        self.assertNotIn("same_name", twins.options)

    def test_a_truncated_table_takes_no_decision(self):
        run = self.mixed()
        for action in ("keep", "ignore", "confirm"):
            response = self.decide(run, "table_truncated", "big.xlsx", action)
            self.assertEqual(response.status_code, 400, action)
            self.assertEqual(response.json()["error"], "bad_request")


class PlanTests(ApiCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)
        add_plan_nodes(cls)

    def typed_run(self, state="review", **options):
        run = self.make_batch(state=state, **{**CAMPAIGN, **options})
        row = batch_rows.add_row(run)
        for field, value in (("code", "X3"), ("technique", "xrf"), ("folio", "12v")):
            batch_rows.set_cell(row, field, value)
        batch_rows.build_rows(run)
        run.refresh_from_db()
        return run

    def plan(self, run, lang=None):
        suffix = f"?lang={lang}" if lang else ""
        return self.client.get(self.name("plan", run) + suffix)

    def test_a_run_still_collecting_is_busy(self):
        run = self.typed_run(state="collecting")
        response = self.plan(run)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "busy")

    def test_a_run_of_another_user_is_a_bodyless_404(self):
        run = self.typed_run()
        other = User.objects.create_user("plan_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        response = self.plan(run)
        self.assertEqual((response.status_code, response.content), (404, b""))

    def test_the_counts_add_up_to_the_rows(self):
        run = self.typed_run(techniques={"xrf": XRF_ITEMS[0]})
        batch_rows.add_row(run)
        body = self.plan(run).json()
        counts = body["counts"]
        self.assertEqual(len(body["rows"]), 2)
        self.assertEqual(
            counts["create"]
            + counts["complete"]
            + counts["nothing"]
            + counts["blocked"],
            len(body["rows"]),
        )
        self.assertEqual((counts["create"], counts["blocked"]), (1, 1))

    def test_a_row_says_what_it_creates_and_which_tiles_it_adds(self):
        run = self.typed_run(techniques={"xrf": XRF_ITEMS[0]})
        (row,) = self.plan(run).json()["rows"]
        self.assertEqual(row["action"], "create")
        self.assertEqual(row["creates"], ["analysis"])
        self.assertEqual(row["tiles"][:4], ["name", "technique", "observed", "date"])
        self.assertEqual(row["blockers"], [])
        self.assertIn("targets_document", row["warnings"])
        self.assertEqual(row["row"], str(AnalysisRow.objects.get(run=run).pk))

    def test_an_imaging_row_says_how_many_images_it_makes_public(self):
        run = self.typed_run(techniques={"xrf": XRF_ITEMS[0]})
        row = AnalysisRow.objects.get(run=run)
        AnalysisRow.objects.filter(pk=row.pk).update(kind="imaging")
        for name in ("Ca K.tif", "Fe K.tif"):
            MeasurementItem.objects.create(
                run=run,
                origin="upload",
                source_name=name,
                sha256=name[0] * 64,
                size=1,
                nature="image",
                state="prepared",
                row=row,
            )
        body = self.plan(run).json()
        (shown,) = body["rows"]
        self.assertEqual((shown["images"], shown["public_at_creation"]), (2, True))
        self.assertEqual(shown["tiles"][-1], "imaging")
        self.assertEqual(
            (body["counts"]["manifests"], body["counts"]["images"]), (1, 2)
        )

    def test_a_row_without_images_makes_nothing_public(self):
        run = self.typed_run(techniques={"xrf": XRF_ITEMS[0]})
        (shown,) = self.plan(run).json()["rows"]
        self.assertEqual((shown["images"], shown["public_at_creation"]), (0, False))

    def stored_with(self, alias, people, slug="analysis"):
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        self.tile(stored, alias, self.refs(*people), slug=slug)
        return stored

    def named(self, name, language="en", slug="person"):
        found = self.new_resource(slug, name)
        ResourceInstance.objects.filter(pk=found.pk).update(
            descriptors={language: {"name": name}}
        )
        return found

    def existing_run(self, stored, **options):
        run = self.make_batch(
            state="review",
            techniques={"xrf": XRF_ITEMS[0]},
            **{**CAMPAIGN, **options},
        )
        for position, analysis in enumerate(stored):
            AnalysisRow.objects.create(
                run=run,
                position=position,
                key=f"existing-{position}",
                origin="existing",
                analysis_id=analysis.pk,
                cells={
                    "technique": {
                        "value": "xrf",
                        "degree": "typed",
                        "source": "typed",
                        "conflict": False,
                        "claims": [],
                    }
                },
                state="ready",
            )
        return run

    def difference_of(self, body, field):
        return [
            d for row in body["rows"] for d in row["differences"] if d["field"] == field
        ]

    def test_a_difference_on_operators_carries_the_names_beside_the_ids(self):
        ana, bob, cleo = (self.named(n) for n in ("Ana Lyst", "Bob Chem", "Cleo Phys"))
        run = self.existing_run(
            [self.stored_with("performed_by_actor", [ana, bob])],
            operators=[str(cleo.pk)],
        )
        (found,) = self.difference_of(self.plan(run).json(), "operators")
        self.assertEqual(found["stored"], sorted([str(ana.pk), str(bob.pk)]))
        by_id = {str(ana.pk): "Ana Lyst", str(bob.pk): "Bob Chem"}
        self.assertEqual(found["stored_names"], [by_id[i] for i in found["stored"]])
        self.assertEqual(found["yours"], [str(cleo.pk)])
        self.assertEqual(found["yours_names"], ["Cleo Phys"])

    def test_the_names_are_read_in_the_language_of_the_run(self):
        ana = self.named("Ana Lyst", language="fr")
        cleo = self.named("Cleo Phys", language="fr")
        run = self.existing_run(
            [self.stored_with("performed_by_actor", [ana])], operators=[str(cleo.pk)]
        )
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        (found,) = self.difference_of(self.plan(run).json(), "operators")
        self.assertEqual(
            (found["stored_names"], found["yours_names"]), (["Ana Lyst"], ["Cleo Phys"])
        )

    def test_the_name_of_a_record_the_user_may_not_read_is_blank(self):
        ana, cleo = self.named("Ana Lyst"), self.named("Cleo Phys")
        secret = self.named("Secret Person")
        assign_perm("no_access_to_resourceinstance", self.editor, secret)
        run = self.existing_run(
            [self.stored_with("performed_by_actor", [ana, secret])],
            operators=[str(cleo.pk)],
        )
        (found,) = self.difference_of(self.plan(run).json(), "operators")
        by_id = {str(ana.pk): "Ana Lyst", str(secret.pk): ""}
        self.assertEqual(found["stored_names"], [by_id[i] for i in found["stored"]])
        self.assertIn("", found["stored_names"])

    def test_the_names_of_the_whole_plan_are_read_in_one_query(self):
        ana, cleo = self.named("Ana Lyst"), self.named("Cleo Phys")
        run = self.existing_run(
            [self.stored_with("performed_by_actor", [ana]) for _ in range(4)],
            operators=[str(cleo.pk)],
        )
        with mock.patch.object(batch_undo, "_names", wraps=batch_undo._names) as names:
            body = self.plan(run).json()
        self.assertEqual(len(self.difference_of(body, "operators")), 4)
        self.assertEqual(names.call_count, 1)

    def test_a_blocked_row_names_its_blocker_in_the_language_of_the_page(self):
        french = (
            "La technique de cette mesure n'est associée à aucun terme de la "
            "liste de référence."
        )
        for run_language, lang, expected in (
            ("en", "fr", french),
            ("fr", "fr", french),
            (
                "fr",
                "en",
                "The technique of this measurement is not mapped to a term of the reference list.",
            ),
        ):
            run = self.typed_run()
            MeasurementRun.objects.filter(pk=run.pk).update(language=run_language)
            body = self.plan(run, lang).json()
            self.assertEqual(body["rows"][0]["blockers"], ["technique_undecided"])
            self.assertEqual(
                body["labels"]["blockers"]["technique_undecided"],
                expected,
                (run_language, lang),
            )
            self.assertEqual(
                body["labels"]["warnings"], {}, "only the codes the answer holds"
            )

    def test_the_plan_writes_nothing(self):
        run = self.typed_run(techniques={"xrf": XRF_ITEMS[0]})
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        self.plan(run)
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )

    def test_a_document_the_user_cannot_read_is_not_available(self):
        run = self.typed_run()
        MeasurementRun.objects.filter(pk=run.pk).update(document_id=uuid.uuid4())
        response = self.plan(run)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], "document_unavailable")


class SettingsTests(ApiCase):
    def test_the_callers_settings_are_listed_and_forgotten(self):
        settings_store.remember(self.editor, "column", "Opérateur", "note")
        settings_store.remember(self.editor, "word", "rouge", "xrf")
        other = User.objects.create_user("someone_else", password="x")
        settings_store.remember(other, "column", "Secret", "note")
        body = self.client.get(self.name("settings")).json()
        self.assertEqual(body["column"], {"operateur": "note"})
        self.assertEqual(body["word"], {"rouge": "xrf"})
        self.assertEqual(body["priority"], {})
        url = self.name("setting", kind="column", key="operateur")
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(settings_store.load(self.editor, "column"), {})
        self.assertEqual(
            self.client.delete(
                self.name("setting", kind="colour", key="x")
            ).status_code,
            400,
        )


class GuardTests(ApiCase):
    def every_route(self, run):
        row = AnalysisRow.objects.filter(run=run).first()
        return [
            ("get", self.name("run", run)),
            ("patch", self.name("options", run)),
            ("post", self.name("files", run)),
            ("post", self.name("prepare", run)),
            ("get", self.name("rows", run)),
            ("post", self.name("rows", run)),
            ("patch", self.name("row", run, row_id=row.id)),
            ("delete", self.name("row", run, row_id=row.id)),
            ("get", self.name("to-decide", run)),
            ("post", self.name("decisions", run)),
            ("get", self.name("plan", run)),
            ("get", self.name("pages", run)),
            ("post", self.name("placements", run)),
        ]

    def test_another_user_gets_404_on_every_route(self):
        run = self.reviewed()
        other = User.objects.create_user("second_editor", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        for method, url in self.every_route(run):
            response = self.send(method, url, {})
            self.assertEqual((url, response.status_code), (url, 404))
            self.assertEqual(response.content, b"")

    def test_a_files_run_is_not_reachable_here(self):
        run = self.reviewed()
        files = self.make_run(kind="files", state="review")
        row = AnalysisRow.objects.filter(run=run).first()
        for method, url in self.every_route(run):
            swapped = url.replace(str(run.id), str(files.id))
            response = self.send(method, swapped, {})
            self.assertEqual((swapped, response.status_code), (swapped, 404))
            self.assertEqual(response.content, b"")
        self.assertTrue(row)

    def test_a_reader_without_the_editor_group_is_refused(self):
        run = self.reviewed()
        reader = User.objects.create_user("plain_reader", password="x")
        self.client.force_login(reader)
        for method, url in self.every_route(run) + [
            ("get", self.name("settings")),
            ("post", self.name("run-create")),
        ]:
            response = self.send(method, url, {})
            self.assertEqual((url, response.status_code), (url, 403))

    def test_answers_are_private_no_store(self):
        run = self.reviewed()
        urls = [
            ("get", self.name("run", run)),
            ("get", self.name("rows", run)),
            ("get", self.name("to-decide", run)),
            ("get", self.name("plan", run)),
            ("get", self.name("pages", run)),
            ("get", self.name("settings")),
            ("post", self.name("placements", run)),
            ("patch", self.name("options", run)),
            ("post", self.name("decisions", run)),
            ("post", self.name("files", run)),
            ("post", self.name("prepare", run)),
            ("post", self.name("rows", run)),
        ]
        for method, url in urls:
            response = self.send(method, url, {})
            cache = response.headers["Cache-Control"]
            self.assertIn("private", cache, url)
            self.assertIn("no-store", cache, url)


class DepositedFilesTests(ApiCase):
    PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16

    def deposit(self, run):
        files = [
            SimpleUploadedFile("X3_f12v.mca", b"spectrum", "application/octet-stream"),
            SimpleUploadedFile("notes.pdf", b"%PDF-1.4", "application/pdf"),
            SimpleUploadedFile("view.png", self.PNG, "image/png"),
            SimpleUploadedFile("points.csv", TABLE.encode("utf-8"), "text/csv"),
        ]
        return self.post_files(run, files)

    def listed(self, run, **query):
        suffix = "&".join(f"{k}={v}" for k, v in query.items())
        return self.client.get(
            self.name("files", run) + (f"?{suffix}" if suffix else "")
        )

    def by_name(self, run):
        return {f["name"]: f for f in self.listed(run).json()["files"]}

    def decide(self, run, items, action, **extra):
        return self.send(
            "post",
            self.name("file-decisions", run),
            {"items": [str(i.id) for i in items], "action": action, **extra},
        )

    def reviewed_run(self, *names):
        run = self.make_batch(state="review", **CAMPAIGN)
        return run, [self.measure(run, name) for name in names]

    def test_every_deposited_file_is_listed_with_its_nature(self):
        run = self.make_batch(**CAMPAIGN)
        self.assertEqual(self.deposit(run).status_code, 200)
        listed = self.by_name(run)
        self.assertEqual(
            {name: f["nature"] for name, f in listed.items()},
            {
                "X3_f12v.mca": "measure",
                "notes.pdf": "document",
                "view.png": "image",
                "points.csv": "table",
            },
        )
        self.assertEqual(listed["notes.pdf"]["reason"], "document_set_aside")
        for entry in listed.values():
            self.assertIsNone(entry["row"])
            self.assertEqual(
                set(entry),
                {
                    "id",
                    "closeup",
                    "name",
                    "folder",
                    "nature",
                    "outcome",
                    "reason",
                    "row",
                    "state",
                    "decision",
                    "cause",
                    "display",
                    "converted",
                    "reason_label",
                    "technique",
                    "content_family",
                    "added",
                    "alert",
                    "kept",
                    "removed",
                    "error",
                    "error_label",
                },
            )
        self.assertIn("private", self.listed(run).headers["Cache-Control"])

    def test_a_file_in_a_row_names_it_and_a_converted_file_says_so(self):
        run = self.reviewed()
        listed = self.by_name(run)
        row_ids = {str(r.id) for r in AnalysisRow.objects.filter(run=run)}
        for entry in listed.values():
            self.assertIn(entry["row"], row_ids)
            self.assertTrue(entry["converted"])
        lab = self.measure(run, "lab.csv")
        self.assertFalse(self.by_name(run)[lab.source_name]["converted"])

    def test_a_document_set_aside_is_listed_after_the_files_and_paged_with_them(self):
        run, _ = self.reviewed_run("a.mca", "b.mca")
        run.options = {**run.options, "set_aside": ["report.pdf", "slides.pptx"]}
        run.save(update_fields=["options"])
        with mock.patch.object(batch_views, "FILES_PER_PAGE", 3):
            first = self.listed(run).json()
            second = self.listed(run, page=2).json()
        self.assertEqual((first["total"], first["pages"]), (4, 2))
        names = [f["name"] for f in first["files"] + second["files"]]
        self.assertEqual(names, ["a.mca", "b.mca", "report.pdf", "slides.pptx"])
        document = second["files"][0]
        self.assertEqual(
            (document["id"], document["nature"], document["reason"]),
            (None, "document", "document_set_aside"),
        )
        self.assertEqual(document["decision"], "aside")

    def test_the_list_is_paged_without_losing_a_file(self):
        run, items = self.reviewed_run("a.mca", "b.mca", "c.mca", "d.mca")
        with mock.patch.object(batch_views, "FILES_PER_PAGE", 2):
            first = self.listed(run).json()
            second = self.listed(run, page=2).json()
        self.assertEqual((first["total"], first["pages"], first["page"]), (4, 2, 1))
        names = [f["name"] for f in first["files"] + second["files"]]
        self.assertEqual(names, ["a.mca", "b.mca", "c.mca", "d.mca"])
        self.assertEqual(self.listed(run, page="x").status_code, 400)

    def test_the_list_is_one_query_for_the_page_and_one_for_the_count(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        run, _ = self.reviewed_run("a.mca", "b.mca", "c.mca")
        with CaptureQueriesContext(connection) as captured:
            self.listed(run)
        reads = [q["sql"] for q in captured if "ms_measurement_item" in q["sql"]]
        self.assertEqual(len(reads), 2)
        self.assertTrue(reads[0].startswith("SELECT COUNT"))

    def test_a_run_of_another_user_has_no_file_list_and_no_decision(self):
        run, items = self.reviewed_run("a.mca")
        other = User.objects.create_user("third_editor", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        self.assertEqual(self.listed(run).status_code, 404)
        answer = self.decide(run, items, "aside")
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_a_file_set_aside_shows_it_and_restore_brings_it_back(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        answer = self.decide(run, [item], "aside")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual((answer.json()["changed"], answer.json()["skipped"]), (1, []))
        self.assertEqual(self.by_name(run)["X3_f12v.mca"]["decision"], "aside")
        self.decide(run, [item], "restore")
        self.assertNotEqual(self.by_name(run)["X3_f12v.mca"]["decision"], "aside")

    def built(self, *names):
        run = self.make_batch(state="review", **CAMPAIGN)
        items = [self.measure(run, name) for name in names]
        batch_rows.build_rows(run)
        return run, items

    def test_a_file_set_aside_takes_the_measurement_only_it_makes(self):
        run, [a, _b] = self.built("X3_f12v.mca", "X4_f12v.mca")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 2)
        self.assertEqual(self.decide(run, [a], "aside").status_code, 200)
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)
        self.assertEqual(self.decide(run, [a], "restore").status_code, 200)
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 2)

    def test_a_row_that_still_has_another_file_stays(self):
        run, [a, b] = self.built("S1_f12v_X03.mca", "S1_f12v_X03b.mca")
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)
        self.decide(run, [a], "aside")
        (row,) = AnalysisRow.objects.filter(run=run)
        self.assertEqual([i.pk for i in row.files.all()], [b.pk])

    def test_raw_only_keeps_a_convertible_raw_file_alone(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        self.assertEqual(self.decide(run, [item], "raw_only").status_code, 200)
        entry = self.by_name(run)["X3_f12v.mca"]
        self.assertEqual((entry["outcome"], entry["reason"]), ("raw_only", "kept_raw"))
        self.assertFalse(entry["converted"])

    def test_a_file_the_analysis_already_holds_shows_its_cause_and_add_decides_it(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        held = uuid.uuid4()
        MeasurementItem.objects.filter(pk=item.pk).update(
            cause="already_provided",
            decision="pending",
            display_source="chosen",
            proposed_analysis_id=held,
        )
        entry = self.by_name(run)["X3_f12v.mca"]
        self.assertEqual(
            entry["cause"],
            {
                "code": "already_provided",
                "label": "This file is already attached to the analysis.",
            },
        )
        card = SimpleNamespace(id=str(held))
        with mock.patch.object(prepare, "load_snapshot", return_value=([card], "")):
            answer = self.decide(run, [item], "add")
        self.assertEqual((answer.status_code, answer.json()["changed"]), (200, 1))
        entry = self.by_name(run)["X3_f12v.mca"]
        self.assertEqual(entry["decision"], "ready")
        self.assertEqual(entry["cause"]["code"], "already_provided")

    def test_the_cause_of_a_file_follows_the_requests_language_not_the_runs(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        MeasurementItem.objects.filter(pk=item.pk).update(
            cause="already_provided", decision="pending"
        )
        MeasurementRun.objects.filter(pk=run.pk).update(language="en")
        french = self.client.get(self.name("files", run), HTTP_ACCEPT_LANGUAGE="fr")
        self.assertEqual(
            french.json()["files"][0]["cause"]["label"],
            "Ce fichier est déjà joint à l'analyse.",
        )
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        english = self.client.get(self.name("files", run), HTTP_ACCEPT_LANGUAGE="en")
        self.assertEqual(
            english.json()["files"][0]["cause"]["label"],
            "This file is already attached to the analysis.",
        )

    @staticmethod
    def card(held):
        return SimpleNamespace(
            id=str(held),
            editable=True,
            projects=(),
            name="",
            identifiers=(),
            folio_sources=(),
            technique_label={},
            technique_preset=None,
        )

    def held_file(self, run, name="X3_f12v.mca"):
        item = MeasurementItem.objects.get(run=run, source_name=name)
        held = uuid.uuid4()
        MeasurementItem.objects.filter(pk=item.pk).update(
            cause="already_provided",
            decision="pending",
            display_source="chosen",
            proposed_analysis_id=held,
        )
        return item, mock.patch.object(
            prepare,
            "load_snapshot",
            return_value=([self.card(held)], ""),
        )

    def added(self, run):
        run.refresh_from_db()
        return run.options.get("added_files")

    def test_add_records_the_file_on_the_run_and_aside_then_restore_forgets_it(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        item, snapshot = self.held_file(run)
        with snapshot:
            self.assertEqual(self.decide(run, [item], "add").status_code, 200)
            self.assertEqual(self.added(run), [str(item.id)])
            self.assertEqual(self.decide(run, [item], "aside").status_code, 200)
            self.assertEqual(self.added(run), [])
            self.assertEqual(self.decide(run, [item], "add").status_code, 200)
            self.assertEqual(self.added(run), [str(item.id)])
        self.assertEqual(self.decide(run, [item], "restore").status_code, 200)
        self.assertEqual(self.added(run), [])

    def test_an_item_of_another_run_is_never_recorded(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        other, [foreign] = self.reviewed_run("Y4_f12v.mca")
        foreign, snapshot = self.held_file(other, "Y4_f12v.mca")
        with snapshot:
            answer = self.send(
                "post",
                self.name("file-decisions", run),
                {"items": [str(foreign.id)], "action": "add"},
            )
        self.assertEqual((answer.status_code, answer.content), (404, b""))
        self.assertFalse(self.added(run))
        self.assertFalse(self.added(other))

    def test_an_add_that_decides_nothing_records_nothing(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        self.decide(run, [item], "add")
        self.assertFalse(self.added(run))

    def test_a_file_without_a_cause_shows_none(self):
        run, _ = self.reviewed_run("X3_f12v.mca")
        self.assertIsNone(self.by_name(run)["X3_f12v.mca"]["cause"])

    def test_display_takes_a_known_configuration_only(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        from manuspectrum.models import RendererConfig

        config = RendererConfig.objects.create(
            rendererid=uuid.uuid4(), name="Custom XRF", config={}
        )
        self.assertEqual(
            self.decide(run, [item], "display", config=str(config.pk)).status_code, 200
        )
        entry = self.by_name(run)["X3_f12v.mca"]
        self.assertEqual(entry["display"]["source"], "chosen")
        self.assertEqual(entry["display"]["config_id"], str(config.pk))
        self.assertEqual(entry["display"]["name"], "Custom XRF")
        item.refresh_from_db()
        self.assertEqual(item.display_config_id, config.pk)
        unknown = self.decide(run, [item], "display", config=str(uuid.uuid4()))
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(unknown.json()["error"], "unknown_display")
        self.assertEqual(self.decide(run, [item], "display").status_code, 400)

    def test_a_decision_needs_a_run_in_review(self):
        run = self.make_batch(**CAMPAIGN)
        item = self.measure(run, "X3_f12v.mca")
        answer = self.decide(run, [item], "aside")
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))
        item.refresh_from_db()
        self.assertEqual(item.decision, "ready")

    def test_a_file_of_another_run_is_a_bodyless_404(self):
        run, _ = self.reviewed_run("a.mca")
        _, [foreign] = self.reviewed_run("b.mca")
        answer = self.decide(run, [foreign], "aside")
        self.assertEqual((answer.status_code, answer.content), (404, b""))
        foreign.refresh_from_db()
        self.assertEqual(foreign.decision, "ready")
        missing = self.send(
            "post",
            self.name("file-decisions", run),
            {"items": [str(uuid.uuid4())], "action": "aside"},
        )
        self.assertEqual((missing.status_code, missing.content), (404, b""))

    def test_an_unknown_action_is_refused(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        for action in ("nope", "assign", "set_aside", None, ["aside"], {"a": 1}):
            answer = self.decide(run, [item], action)
            self.assertEqual(
                (answer.status_code, answer.json()["error"]), (400, "bad_action")
            )

    def test_the_selection_must_be_a_list_of_ids(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        for items in ([], "x", None, ["not-an-id"]):
            answer = self.send(
                "post",
                self.name("file-decisions", run),
                {"items": items, "action": "aside"},
            )
            self.assertEqual(answer.status_code, 400, items)
        self.assertEqual(
            self.send("post", self.name("file-decisions", run), []).status_code, 400
        )

    XRF_ITEM = next(i for i, preset in TECHNIQUE_PRESETS.items() if preset == "xrf")

    def row_of(self, run, item, technique="xrf"):
        row = AnalysisRow.objects.create(
            run=run,
            key=f"k{uuid.uuid4().hex[:6]}",
            position=1,
            cells={"technique": {"value": technique}},
        )
        item.row = row
        item.save(update_fields=["row"])
        return row

    def stamp(self, item, source="technique", preset="xrf"):
        item.display_config_id = uuid.UUID(XY_PRESETS[preset]["config_id"])
        item.display_source = source
        item.content_preset = preset
        item.save(
            update_fields=["display_config_id", "display_source", "content_preset"]
        )

    def test_a_file_carries_the_display_and_technique_of_a_measurement_review_row(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        self.row_of(run, item)
        run.options = {**run.options, "techniques": {"xrf": self.XRF_ITEM}}
        run.save(update_fields=["options"])
        self.stamp(item)
        files = self.make_run(kind="files", state="review")
        twin = MeasurementItem.objects.get(pk=item.pk)
        twin.pk, twin.run, twin.row = uuid.uuid4(), files, None
        twin.save(force_insert=True)
        with mock.patch.object(prepare, "load_snapshot", return_value=([], "")):
            reviewed = self.client.get(self.url("items", files)).json()["items"][0]
        entry = self.by_name(run)["X3_f12v.mca"]
        self.assertEqual(entry["display"], reviewed["display"])
        self.assertEqual(entry["display"]["config_id"], XY_PRESETS["xrf"]["config_id"])
        self.assertEqual(entry["technique"], {"family": "xrf", "preset": "xrf"})
        self.assertEqual(entry["content_family"], reviewed["content_family"])
        self.assertEqual(entry["content_family"], "xrf")
        for key in ("reason_label", "error", "error_label"):
            self.assertEqual(entry[key], reviewed[key])

    def test_a_file_whose_family_has_no_chosen_technique_has_no_preset(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        self.assertIsNone(self.by_name(run)["X3_f12v.mca"]["technique"])
        self.row_of(run, item)
        self.assertEqual(
            self.by_name(run)["X3_f12v.mca"]["technique"],
            {"family": "xrf", "preset": None},
        )

    def test_a_failed_file_carries_its_error_and_the_sentence(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        item.error = "bytes_missing"
        item.save(update_fields=["error"])
        entry = self.by_name(run)["X3_f12v.mca"]
        self.assertEqual(entry["error"], "bytes_missing")
        self.assertEqual(entry["error_label"], measurement_views.error_label(item))
        self.assertNotEqual(entry["error_label"], "")

    def test_added_is_true_after_add_and_false_after_aside(self):
        run, _ = self.reviewed_run("X3_f12v.mca")
        item, snapshot = self.held_file(run)
        self.assertFalse(self.by_name(run)["X3_f12v.mca"]["added"])
        with snapshot:
            self.assertEqual(self.decide(run, [item], "add").status_code, 200)
            self.assertTrue(self.by_name(run)["X3_f12v.mca"]["added"])
            self.assertEqual(self.decide(run, [item], "aside").status_code, 200)
        self.assertFalse(self.by_name(run)["X3_f12v.mca"]["added"])

    def test_a_row_lists_its_files_unpaged(self):
        run, items = self.reviewed_run("a.mca", "b.mca", "c.mca")
        row = self.row_of(run, items[0])
        self.row_of(run, items[1])
        with mock.patch.object(batch_views, "FILES_PER_PAGE", 1):
            answer = self.listed(run, row=row.pk).json()
        self.assertEqual([f["name"] for f in answer["files"]], ["a.mca"])
        self.assertEqual((answer["total"], answer["page"], answer["pages"]), (1, 1, 1))

    def test_a_row_of_another_run_or_a_bad_id_is_refused(self):
        run, [item] = self.reviewed_run("a.mca")
        other, [foreign] = self.reviewed_run("b.mca")
        foreign_row = self.row_of(other, foreign)
        answer = self.listed(run, row=foreign_row.pk)
        self.assertEqual((answer.status_code, answer.content), (404, b""))
        self.assertEqual(self.listed(run, row="nope").status_code, 404)

    def test_unplaced_lists_the_files_of_no_row_and_pages_with_the_others(self):
        run, items = self.reviewed_run("a.mca", "b.mca", "c.mca")
        self.row_of(run, items[0])
        run.options = {**run.options, "set_aside": ["notes.pdf"]}
        run.save(update_fields=["options"])
        answer = self.listed(run, unplaced=1).json()
        self.assertEqual([f["name"] for f in answer["files"]], ["b.mca", "c.mca"])
        with mock.patch.object(batch_views, "FILES_PER_PAGE", 1):
            second = self.listed(run, unplaced=1, page=2).json()
        self.assertEqual(
            ([f["name"] for f in second["files"]], second["total"], second["pages"]),
            (["c.mca"], 2, 2),
        )

    def test_unplaced_leaves_out_the_tables_and_exports_that_make_no_row(self):
        run, items = self.reviewed_run("a.mca", "lab.csv", "export.csv")
        MeasurementItem.objects.filter(pk=items[1].pk).update(nature="table")
        MeasurementItem.objects.filter(pk=items[2].pk).update(nature="annotations")
        answer = self.listed(run, unplaced=1).json()
        self.assertEqual(
            ([f["name"] for f in answer["files"]], answer["total"]), (["a.mca"], 1)
        )

    def test_aside_lists_set_aside_alert_and_document_files_but_not_a_kept_one(self):
        run, items = self.reviewed_run(
            "a.mca", "b_blank.mca", "c_blank.mca", "d.mca", "e_blank.mca"
        )
        items[0].decision = "aside"
        for item in items:
            reading = matching.read_name(item.source_name, "", "", {})
            item.tokens = [
                {"piece": t.piece, "meaning": t.meaning, "source": t.source}
                for t in reading.tokens
            ]
            item.save(update_fields=["decision", "tokens"])
        items[4].cause = "unknown_codes"
        items[4].save(update_fields=["cause"])
        run.options = {
            **run.options,
            "set_aside": ["notes.pdf"],
            "kept_files": [str(items[2].pk)],
        }
        run.save(update_fields=["options"])
        names = [f["name"] for f in self.listed(run, aside=1).json()["files"]]
        self.assertEqual(names, ["a.mca", "b_blank.mca", "e_blank.mca", "notes.pdf"])
        flags = {
            f["name"]: (f["alert"], f["kept"]) for f in self.listed(run).json()["files"]
        }
        self.assertEqual(
            flags,
            {
                "a.mca": (False, False),
                "b_blank.mca": (True, False),
                "c_blank.mca": (True, True),
                "d.mca": (False, False),
                "e_blank.mca": (True, False),
                "notes.pdf": (False, False),
            },
        )

    def test_the_preview_of_a_campaign_file_is_the_measurement_preview(self):
        run, [item] = self.reviewed_run("X3_f12v.mca")
        files = self.make_run(kind="files", state="review")
        twin = MeasurementItem.objects.get(pk=item.pk)
        twin.pk, twin.run, twin.row = uuid.uuid4(), files, None
        twin.save(force_insert=True)
        self.stamp(item)
        self.stamp(twin)
        item.facts = twin.facts = {"points": 3}
        item.warnings = twin.warnings = ["w"]
        item.save(update_fields=["facts", "warnings"])
        twin.save(update_fields=["facts", "warnings"])
        for owner, entry in ((run, item), (files, twin)):
            staging.store(owner.id, entry.id, b"x,y\n1,2\n", prepare.CONVERTED_SUFFIX)
            staging.store(
                owner.id,
                entry.id,
                json.dumps({"en": "a", "fr": "b"}).encode(),
                prepare.DESCRIPTION_SUFFIX,
            )
        ours = self.client.get(self.name("file-preview", run, item_id=item.pk))
        theirs = self.client.get(
            reverse("api-measurement-preview", args=[files.id, twin.pk])
        )
        self.assertEqual(ours.status_code, 200)
        self.assertIn("no-store", ours["Cache-Control"])
        self.assertEqual(ours.json(), theirs.json())
        self.assertEqual(ours.json()["csv"], "x,y\n1,2\n")
        self.assertEqual(ours.json()["display"]["name"], XY_PRESETS["xrf"]["name"])

    def test_the_preview_of_a_file_of_another_run_or_user_is_a_bodyless_404(self):
        run, [item] = self.reviewed_run("a.mca")
        other, [foreign] = self.reviewed_run("b.mca")
        for target, pk in ((run, foreign.pk), (run, uuid.uuid4())):
            answer = self.client.get(self.name("file-preview", target, item_id=pk))
            self.assertEqual((answer.status_code, answer.content), (404, b""))
        stranger = User.objects.create_user("preview_stranger", password="x")
        stranger.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(stranger)
        answer = self.client.get(self.name("file-preview", run, item_id=item.pk))
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_the_preview_of_a_files_run_item_is_a_404_here(self):
        files = self.make_run(kind="files", state="review")
        item = self.measure(files, "a.mca")
        answer = self.client.get(self.name("file-preview", files, item_id=item.pk))
        self.assertEqual(answer.status_code, 404)


class WriteRouteTests(ApiCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)
        add_plan_nodes(cls)

    def typed_run(self, state="review", technique=True, **options):
        if technique:
            options.setdefault("techniques", {"xrf": XRF_ITEMS[0]})
        run = self.make_batch(state="collecting", **{**CAMPAIGN, **options})
        row = batch_rows.add_row(run)
        for field, value in (("code", "X3"), ("technique", "xrf"), ("folio", "12v")):
            batch_rows.set_cell(row, field, value)
        batch_rows.build_rows(run)
        MeasurementRun.objects.filter(pk=run.pk).update(state=state)
        run.refresh_from_db()
        return run

    def call(self, route, run):
        with mock.patch.object(intake, "send") as send:
            with self.captureOnCommitCallbacks(execute=True):
                answer = self.client.post(self.name(route, run))
        return answer, send

    def test_write_moves_a_reviewed_run_to_writing_and_sends_the_analysis_task(self):
        run = self.typed_run()
        answer, send = self.call("write", run)
        self.assertEqual(answer.status_code, 202)
        body = answer.json()
        self.assertEqual((body["id"], body["state"]), (str(run.id), "writing"))
        self.assertEqual(body["phase"], "rows")
        send.assert_called_once_with(intake.ANALYSIS_WRITE_TASK, run.id)
        run.refresh_from_db()
        self.assertEqual((run.state, run.stop_requested), ("writing", False))
        self.assertIsNotNone(run.heartbeat_at)

    def test_the_write_counts_only_the_rows_the_plan_lets_through(self):
        run = self.typed_run()
        other = batch_rows.add_row(run)
        for field, value in (
            ("code", "X4"),
            ("technique", "xrf"),
            ("folio", "12v"),
            ("word", "lettrine"),
        ):
            batch_rows.set_cell(other, field, value)
        answer, _ = self.call("write", run)
        body = answer.json()
        self.assertEqual((body["rows"]["ready"], body["phase"]), (1, "rows"))
        run.refresh_from_db()
        self.assertEqual(run.options["write_skipped"], [str(other.pk)])
        shown = self.client.get(self.name("run", run)).json()
        shown = shown.get("run", shown)
        self.assertEqual(shown["options"]["write_skipped"], [str(other.pk)])

    def test_a_second_write_is_busy(self):
        run = self.typed_run()
        self.call("write", run)
        answer, send = self.call("write", run)
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))
        send.assert_not_called()

    def test_a_run_that_is_not_in_review_is_busy(self):
        run = self.typed_run(state="collecting")
        answer, send = self.call("write", run)
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))
        send.assert_not_called()

    def test_a_run_whose_rows_are_all_blocked_has_nothing_to_write(self):
        run = self.typed_run(technique=False)
        answer, send = self.call("write", run)
        body = answer.json()
        self.assertEqual((answer.status_code, body["error"]), (409, "nothing_to_write"))
        self.assertEqual(body["message"], "Nothing to write: no row is ready.")
        send.assert_not_called()
        run.refresh_from_db()
        self.assertEqual(run.state, "review")

    def test_the_refusal_is_in_the_language_of_the_page(self):
        run = self.typed_run(technique=False)
        with mock.patch.object(intake, "send"):
            answer = self.client.post(self.name("write", run) + "?lang=fr")
        self.assertEqual(
            answer.json()["message"], "Rien à écrire : aucune ligne n'est prête."
        )

    def test_a_failed_row_alone_is_nothing_to_write(self):
        run = self.typed_run()
        AnalysisRow.objects.filter(run=run).update(state="failed", error="write_failed")
        answer, _ = self.call("write", run)
        self.assertEqual(answer.json()["error"], "nothing_to_write")

    def test_a_stopped_run_whose_rows_are_all_written_can_be_written_again(self):
        run = self.typed_run()
        AnalysisRow.objects.filter(run=run).update(
            state="written", written={"action": "create", "analysis": None}
        )
        answer, send = self.call("write", run)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(answer.json()["state"], "writing")
        send.assert_called_once_with(intake.ANALYSIS_WRITE_TASK, run.id)

    def test_the_run_payload_counts_rows_and_names_the_phase(self):
        run = self.typed_run()
        shown = self.client.get(self.name("run", run)).json()["run"]
        self.assertEqual((shown["rows"], shown["phase"]), ({"ready": 1}, None))
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        with mock.patch.object(intake, "resume_if_stalled"):
            shown = self.client.get(self.name("run", run)).json()["run"]
            self.assertEqual((shown["rows"], shown["phase"]), ({"ready": 1}, "rows"))
            AnalysisRow.objects.filter(run=run).update(state="written")
            AnalysisRow.objects.create(
                run=run, position=9, key="late", origin="sources", state="failed"
            )
            shown = self.client.get(self.name("run", run)).json()["run"]
        self.assertEqual(
            (shown["rows"], shown["phase"]),
            ({"written": 1, "failed": 1}, "files"),
        )

    def test_the_phase_is_images_while_a_written_row_waits_for_its_images(self):
        run = self.typed_run()
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        waiting = {"manifest": {"globalid": None, "done": False, "todo": ["x"]}}
        AnalysisRow.objects.filter(run=run).update(state="written", written=waiting)
        with mock.patch.object(intake, "resume_if_stalled"):
            shown = self.client.get(self.name("run", run)).json()["run"]
            self.assertEqual(shown["phase"], "images")
            AnalysisRow.objects.filter(run=run).update(error="image_service")
            shown = self.client.get(self.name("run", run)).json()["run"]
        self.assertEqual(shown["phase"], "files")

    def test_retry_puts_a_row_whose_images_failed_back_to_waiting(self):
        run = self.typed_run(state="written")
        failed = {"manifest": {"globalid": None, "done": False, "todo": ["x"]}}
        AnalysisRow.objects.filter(run=run).update(
            state="written", written=failed, error="image_service"
        )
        answer, send = self.call("retry", run)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(
            (answer.json()["state"], answer.json()["retried"]),
            ("writing", {"rows": 1, "files": 0}),
        )
        send.assert_called_once_with(intake.ANALYSIS_WRITE_TASK, run.id)
        row = AnalysisRow.objects.get(run=run)
        self.assertEqual((row.state, row.error), ("written", ""))

    def test_the_rows_a_write_left_out_are_never_counted_ready(self):
        run = self.typed_run()
        left_out = batch_rows.add_row(run)
        AnalysisRow.objects.filter(pk=left_out.pk).update(state="ready")
        AnalysisRow.objects.filter(run=run).exclude(pk=left_out.pk).update(
            state="written"
        )
        batch_rows.set_options(run, write_skipped=[str(left_out.pk)])
        for state in ("writing", "written", "review"):
            MeasurementRun.objects.filter(pk=run.pk).update(state=state)
            with mock.patch.object(intake, "resume_if_stalled"):
                shown = self.client.get(self.name("run", run)).json()["run"]
            self.assertEqual(shown["rows"].get("ready", 0), 0, state)
            self.assertEqual(shown["rows"]["written"], 1, state)

    def test_stop_asks_a_writing_run_to_stop(self):
        run = self.typed_run()
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        answer, _ = self.call("stop", run)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(answer.json(), {"state": "writing", "stop_requested": True})
        run.refresh_from_db()
        self.assertTrue(run.stop_requested)

    def test_stop_refuses_a_run_that_is_not_writing(self):
        run = self.typed_run()
        answer, _ = self.call("stop", run)
        self.assertEqual(
            (answer.status_code, answer.json()["error"]), (409, "run_not_writing")
        )

    def test_retry_puts_failed_rows_and_files_back_and_writes_again(self):
        run = self.typed_run(state="written")
        AnalysisRow.objects.filter(run=run).update(state="failed", error="write_failed")
        lost = self.measure(run, "lost.csv")
        MeasurementItem.objects.filter(pk=lost.pk).update(
            state="failed", error="write_failed", decision="pending"
        )
        answer, send = self.call("retry", run)
        self.assertEqual(answer.status_code, 202)
        body = answer.json()
        self.assertEqual(
            (body["state"], body["retried"]), ("writing", {"rows": 1, "files": 1})
        )
        send.assert_called_once_with(intake.ANALYSIS_WRITE_TASK, run.id)
        row = AnalysisRow.objects.get(run=run)
        self.assertEqual((row.state, row.error), ("ready", ""))
        lost.refresh_from_db()
        self.assertEqual(
            (lost.state, lost.decision, lost.error), ("prepared", "ready", "")
        )
        run.refresh_from_db()
        self.assertEqual((run.state, run.finished_at), ("writing", None))

    def test_retry_is_allowed_from_review(self):
        run = self.typed_run()
        AnalysisRow.objects.filter(run=run).update(
            state="failed", error="target_missing"
        )
        answer, _ = self.call("retry", run)
        self.assertEqual(answer.status_code, 202)

    def test_retry_leaves_a_row_that_did_not_fail_in_the_writer(self):
        run = self.typed_run(state="written")
        AnalysisRow.objects.filter(run=run).update(state="failed", error="other")
        answer, send = self.call("retry", run)
        self.assertEqual(
            (answer.status_code, answer.json()["error"]), (409, "nothing_to_retry")
        )
        send.assert_not_called()

    def test_retry_with_nothing_failed_is_refused(self):
        run = self.typed_run(state="written")
        answer, _ = self.call("retry", run)
        self.assertEqual(
            (answer.status_code, answer.json()["error"]), (409, "nothing_to_retry")
        )

    def test_retry_refuses_a_writing_run(self):
        run = self.typed_run()
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        answer, _ = self.call("retry", run)
        self.assertEqual(
            (answer.status_code, answer.json()["error"]), (409, "run_not_retryable")
        )

    def test_the_three_routes_hide_the_run_of_another_user(self):
        run = self.typed_run()
        other = User.objects.create_user("write_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        for route in ("write", "stop", "retry"):
            answer, send = self.call(route, run)
            self.assertEqual((answer.status_code, answer.content), (404, b""), route)
            send.assert_not_called()
        run.refresh_from_db()
        self.assertEqual(run.state, "review")

    def test_the_routes_refuse_a_run_of_kind_files(self):
        run = self.typed_run()
        MeasurementRun.objects.filter(pk=run.pk).update(kind="files")
        for route in ("write", "stop", "retry"):
            answer, _ = self.call(route, run)
            self.assertEqual(answer.status_code, 404, route)


class UndoRouteTests(ApiCase):
    def written(self, state="written", language="en"):
        run = self.make_batch(state=state, **CAMPAIGN)
        MeasurementRun.objects.filter(pk=run.pk).update(language=language)
        run.refresh_from_db()
        return run

    def row(self, run, position=1, state="written", **written):
        return AnalysisRow.objects.create(
            run=run,
            position=position,
            key=f"k{position}",
            origin="typed",
            state=state,
            written=written,
        )

    def call(self, route, run, method="post"):
        with mock.patch.object(intake, "send") as send:
            with self.captureOnCommitCallbacks(execute=True):
                answer = getattr(self.client, method)(self.name(route, run))
        return answer, send

    def test_undo_moves_a_written_run_to_undoing_and_sends_the_analysis_task(self):
        run = self.written()
        answer, send = self.call("undo", run)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(answer.json()["state"], "undoing")
        send.assert_called_once_with(intake.ANALYSIS_UNDO_TASK, run.id)
        run.refresh_from_db()
        self.assertEqual((run.state, run.stop_requested), ("undoing", False))
        self.assertIsNotNone(run.heartbeat_at)
        self.assertIsNone(run.finished_at)

    def test_a_second_undo_is_a_no_op(self):
        run = self.written()
        self.call("undo", run)
        answer, send = self.call("undo", run)
        self.assertEqual(
            (answer.status_code, answer.json()), (200, {"state": "undoing"})
        )
        send.assert_not_called()

    def test_an_undoing_run_held_only_by_resources_to_index_sends_the_task_again(self):
        run = self.written(state="undoing")
        MeasurementRun.objects.filter(pk=run.pk).update(
            options={**run.options, "index_pending": [str(uuid.uuid4())]}
        )
        answer, send = self.call("undo", run)
        self.assertEqual((answer.status_code, answer.json()["state"]), (202, "undoing"))
        send.assert_called_once_with(intake.ANALYSIS_UNDO_TASK, run.id)

    def test_an_undone_run_answers_undone(self):
        run = self.written(state="undone")
        answer, send = self.call("undo", run)
        self.assertEqual(
            (answer.status_code, answer.json()), (200, {"state": "undone"})
        )
        send.assert_not_called()

    def test_a_stopped_run_with_a_written_row_can_be_undone_from_review(self):
        run = self.written(state="review")
        self.row(run, 1, action="create")
        self.row(run, 2, state="ready")
        answer, send = self.call("undo", run)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(answer.json()["state"], "undoing")
        send.assert_called_once_with(intake.ANALYSIS_UNDO_TASK, run.id)
        self.assertEqual(
            sorted(AnalysisRow.objects.filter(run=run).values_list("state", flat=True)),
            ["ready", "written"],
        )

    def staged(self, run):
        item = self.measure(run, "f.csv")
        staging.store(run.id, item.id, b"x,y\n1,2\n", prepare.CONVERTED_SUFFIX)
        MeasurementDecision.objects.create(
            run=run, action="set_aside", before={"items": [str(item.id)]}
        )
        return item

    def assert_discarded(self, run, send):
        run.refresh_from_db()
        self.assertEqual(run.state, "undone")
        self.assertFalse((staging.root() / str(run.id)).exists())
        self.assertEqual(run.items.count(), 0)
        self.assertEqual(run.decisions.count(), 0)
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 0)
        send.assert_not_called()

    def test_a_collecting_run_with_files_is_discarded_at_once(self):
        run = self.written(state="collecting")
        self.staged(run)
        answer, send = self.call("undo", run)
        self.assertEqual(
            (answer.status_code, answer.json()), (200, {"state": "undone"})
        )
        self.assert_discarded(run, send)

    def test_a_review_run_with_no_written_row_is_discarded_at_once(self):
        run = self.written(state="review")
        self.staged(run)
        self.row(run, 1, state="ready")
        self.row(run, 2, state="draft")
        answer, send = self.call("undo", run)
        self.assertEqual(
            (answer.status_code, answer.json()), (200, {"state": "undone"})
        )
        self.assert_discarded(run, send)

    def test_a_review_run_with_a_written_file_takes_the_task(self):
        run = self.written(state="review")
        item = self.staged(run)
        MeasurementItem.objects.filter(pk=item.pk).update(state="written")
        answer, send = self.call("undo", run)
        self.assertEqual((answer.status_code, answer.json()["state"]), (202, "undoing"))
        send.assert_called_once_with(intake.ANALYSIS_UNDO_TASK, run.id)
        self.assertEqual(run.items.count(), 1)

    def test_a_review_run_with_a_written_row_still_takes_the_task(self):
        run = self.written(state="review")
        self.row(run, 1)
        answer, send = self.call("undo", run)
        self.assertEqual((answer.status_code, answer.json()["state"]), (202, "undoing"))
        send.assert_called_once_with(intake.ANALYSIS_UNDO_TASK, run.id)

    def test_a_run_that_is_preparing_or_writing_is_busy_for_undo(self):
        for state in ("writing", "preparing"):
            run = self.written(state=state)
            answer, send = self.call("undo", run)
            self.assertEqual(
                (answer.status_code, answer.json()["error"]), (409, "busy"), state
            )
            send.assert_not_called()
            run.refresh_from_db()
            self.assertEqual(run.state, state)

    def test_a_discarded_run_answers_undo_again_and_its_reads(self):
        run = self.written(state="collecting")
        self.call("undo", run)
        answer, send = self.call("undo", run)
        self.assertEqual(
            (answer.status_code, answer.json()), (200, {"state": "undone"})
        )
        send.assert_not_called()
        shown = self.client.get(self.name("run", run))
        self.assertEqual(
            (shown.status_code, shown.json()["run"]["state"]), (200, "undone")
        )
        report, _ = self.call("report", run, "get")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["state"], "undone")
        self.assertEqual(report.json()["report"]["removed"]["analyses"], 0)

    def test_undo_while_undoing_puts_the_failed_rows_and_files_back(self):
        run = self.written(state="undoing")
        failed = self.row(run, 1)
        AnalysisRow.objects.filter(pk=failed.pk).update(error="undo_failed")
        lost = self.measure(run, "lost.csv")
        MeasurementItem.objects.filter(pk=lost.pk).update(
            state="failed", error="undo_failed"
        )
        answer, send = self.call("undo", run)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(answer.json(), {"state": "undoing", "retried": 2})
        send.assert_called_once_with(intake.ANALYSIS_UNDO_TASK, run.id)
        failed.refresh_from_db()
        lost.refresh_from_db()
        self.assertEqual((failed.state, failed.error), ("written", ""))
        self.assertEqual((lost.state, lost.error), ("written", ""))

    def test_the_report_of_an_undone_run_lists_what_was_removed_and_kept(self):
        run = self.written(state="undone")
        analysis = str(uuid.uuid4())
        self.row(
            run,
            1,
            state="kept",
            resources=[{"id": analysis, "model": "analysis", "key": "k"}],
            undone={
                "outcome": "kept",
                "kept": [
                    {"kind": "analysis", "reason": "kept_linked", "resource": analysis}
                ],
                "removed": {"resources": [], "tiles": 2, "fills": 1},
            },
        )
        answer, _ = self.call("report", run, "get")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer["Cache-Control"], "private, no-store")
        body = answer.json()
        self.assertEqual(body["state"], "undone")
        report = body["report"]
        self.assertEqual(
            (report["removed"]["tiles"], report["removed"]["fills"]), (2, 1)
        )
        self.assertEqual(
            report["kept"],
            [
                {
                    "kind": "analysis",
                    "id": analysis,
                    "name": "",
                    "reason": "kept_linked",
                    "label": "Another record refers to it: kept.",
                }
            ],
        )

    def test_the_report_of_a_written_run_counts_what_the_write_did(self):
        run = self.written()
        self.row(run, 1, action="create")
        self.row(run, 2, action="complete")
        self.row(run, 3, action="create")
        self.row(run, 4, state="failed")
        item = self.measure(run, "a.csv")
        MeasurementItem.objects.filter(pk=item.pk).update(
            state="written", written={"files": ["f1", "f2"]}
        )
        answer, _ = self.call("report", run, "get")
        self.assertEqual(
            answer.json(),
            {
                "state": "written",
                "report": {
                    "created": 2,
                    "completed": 1,
                    "files": 1,
                    "failed": 1,
                    "held": 0,
                    "whole_document": 0,
                    "to_translate": 0,
                    "manifests": 0,
                    "images": 0,
                    "resources": [],
                },
            },
        )

    def test_the_report_says_how_many_created_analyses_target_the_document(self):
        run = self.written()
        self.row(run, 1, action="create", whole_document=True)
        self.row(run, 2, action="create", whole_document=False)
        self.row(run, 3, action="create")
        self.row(run, 4, action="complete", whole_document=True)
        answer, _ = self.call("report", run, "get")
        self.assertEqual(answer.json()["report"]["whole_document"], 1)

    def test_the_report_counts_a_file_held_back_until_the_person_says_add(self):
        run = self.written()
        row = self.row(run, 1, action="complete")
        item = self.measure(run, "held.csv")
        MeasurementItem.objects.filter(pk=item.pk).update(
            row=row, cause="already_provided", decision="pending"
        )
        answer, _ = self.call("report", run, "get")
        self.assertEqual(answer.json()["report"]["held"], 1)
        MeasurementRun.objects.filter(pk=run.pk).update(
            options={"added_files": [str(item.pk)]}
        )
        answer, _ = self.call("report", run, "get")
        self.assertEqual(answer.json()["report"]["held"], 0)
        MeasurementRun.objects.filter(pk=run.pk).update(options={})
        MeasurementItem.objects.filter(pk=item.pk).update(decision="ready")
        answer, _ = self.call("report", run, "get")
        self.assertEqual(answer.json()["report"]["held"], 0)
        MeasurementItem.objects.filter(pk=item.pk).update(decision="aside")
        answer, _ = self.call("report", run, "get")
        self.assertEqual(answer.json()["report"]["held"], 0)

    def test_the_report_is_refused_before_the_write(self):
        for state in ("collecting", "review", "writing"):
            run = self.written(state=state)
            answer, _ = self.call("report", run, "get")
            self.assertEqual(
                (answer.status_code, answer.json()["error"]), (409, "busy"), state
            )

    def test_the_routes_hide_the_run_of_another_user_and_a_files_run(self):
        run = self.written()
        other = User.objects.create_user("undo_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        for route, method in (("undo", "post"), ("report", "get")):
            answer, send = self.call(route, run, method)
            self.assertEqual((answer.status_code, answer.content), (404, b""), route)
            send.assert_not_called()
        self.client.force_login(self.editor)
        MeasurementRun.objects.filter(pk=run.pk).update(kind="files")
        for route, method in (("undo", "post"), ("report", "get")):
            answer, _ = self.call(route, run, method)
            self.assertEqual(answer.status_code, 404, route)
        run.refresh_from_db()
        self.assertEqual(run.state, "written")


class PublishRouteTests(ApiCase):
    def setUp(self):
        super().setUp()
        indexing = mock.patch.object(Resource, "index", autospec=True)
        self.index = indexing.start()
        self.addCleanup(indexing.stop)

    def written(self, state="written", language="en"):
        run = self.make_batch(state=state, **CAMPAIGN)
        MeasurementRun.objects.filter(pk=run.pk).update(language=language)
        run.refresh_from_db()
        return run

    def row(self, run, **written):
        return AnalysisRow.objects.create(
            run=run,
            position=1,
            key="k1",
            origin="typed",
            state="written",
            written=written,
        )

    def call(self, route, run):
        with mock.patch.object(intake, "send") as send:
            with self.captureOnCommitCallbacks(execute=True):
                answer = self.client.post(self.name(route, run))
        return answer, send

    def reviewer(self):
        self.editor.groups.add(Group.objects.get(name="Resource Reviewer"))

    def drafted(self, state="written"):
        run = self.written(state=state)
        draft = self.new_resource("analysis", "X01 - f12v", state=DRAFT)
        self.row(
            run,
            resources=[{"id": str(draft.pk), "model": "analysis", "key": "k"}],
        )
        return run, draft

    def state_of(self, resource):
        return str(
            ResourceInstance.objects.get(
                pk=resource.pk
            ).resource_instance_lifecycle_state_id
        )

    def test_a_reviewer_publishes_and_gets_the_counts(self):
        self.reviewer()
        run, draft = self.drafted()
        answer, send = self.call("publish", run)
        self.assertEqual(
            (answer.status_code, answer.json()), (200, {"published": 1, "left": 0})
        )
        self.assertEqual(self.state_of(draft), ACTIVE)
        send.assert_not_called()

    def test_a_creator_who_is_not_a_reviewer_gets_403_and_nothing_changes(self):
        run, draft = self.drafted()
        answer, _ = self.call("publish", run)
        self.assertEqual(
            (answer.status_code, answer.json()["error"]), (403, "not_reviewer")
        )
        self.assertEqual(answer.json()["message"], "Only a reviewer can publish.")
        self.assertEqual(self.state_of(draft), DRAFT)

    def test_the_refusal_is_in_the_language_of_the_run(self):
        run, _draft = self.drafted()
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        answer, _ = self.call("publish", run)
        self.assertEqual(answer.json()["message"], "Seul un relecteur peut publier.")

    def test_a_run_that_is_not_written_is_busy(self):
        self.reviewer()
        for state in ("collecting", "review", "writing", "undoing", "undone"):
            run, draft = self.drafted(state=state)
            answer, _ = self.call("publish", run)
            self.assertEqual(
                (answer.status_code, answer.json()["error"]), (409, "busy"), state
            )
            self.assertEqual(self.state_of(draft), DRAFT)

    def test_the_run_of_another_user_and_a_files_run_are_hidden(self):
        self.reviewer()
        run, draft = self.drafted()
        other = User.objects.create_user("publish_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        other.groups.add(Group.objects.get(name="Resource Reviewer"))
        self.client.force_login(other)
        answer, _ = self.call("publish", run)
        self.assertEqual((answer.status_code, answer.content), (404, b""))
        self.client.force_login(self.editor)
        MeasurementRun.objects.filter(pk=run.pk).update(kind="files")
        answer, _ = self.call("publish", run)
        self.assertEqual(answer.status_code, 404)
        self.assertEqual(self.state_of(draft), DRAFT)

    def test_the_run_shows_its_drafts_and_whether_it_can_be_published(self):
        run, _draft = self.drafted()
        body = self.client.get(self.name("run", run)).json()["run"]
        self.assertEqual((body["drafts"], body["can_publish"]), (1, False))
        self.reviewer()
        body = self.client.get(self.name("run", run)).json()["run"]
        self.assertEqual((body["drafts"], body["can_publish"]), (1, True))

    def test_a_run_that_is_not_written_shows_neither_key(self):
        run, _draft = self.drafted(state="review")
        body = self.client.get(self.name("run", run)).json()["run"]
        self.assertNotIn("drafts", body)
        self.assertNotIn("can_publish", body)


class RowErrorTests(ApiCase):
    def run_in(self, language="en", state="written"):
        run = self.make_batch(state=state, **CAMPAIGN)
        MeasurementRun.objects.filter(pk=run.pk).update(language=language)
        run.refresh_from_db()
        return run

    def add(self, run, position, state="failed", error=""):
        return AnalysisRow.objects.create(
            run=run,
            position=position,
            key=f"k{position}",
            origin="typed",
            kind="point",
            state=state,
            error=error,
            cells={},
        )

    def listed(self, run, lang=None):
        suffix = f"?lang={lang}" if lang else ""
        return self.client.get(self.name("rows", run) + suffix).json()["rows"]

    def test_a_failed_row_names_its_error_in_the_language_of_the_page(self):
        run = self.run_in("en")
        self.add(run, 1, error="write_failed")
        self.assertEqual(
            self.listed(run, "en")[0]["error"],
            {"code": "write_failed", "label": "Recording failed; try again."},
        )
        self.assertEqual(
            self.listed(run, "fr")[0]["error"],
            {"code": "write_failed", "label": "L'enregistrement a échoué ; réessayez."},
        )

    def test_a_row_edit_answers_its_error_in_the_language_of_the_page(self):
        run = self.run_in("en", state="review")
        row = self.add(run, 1, state="ready", error="write_failed")
        answer = self.client.patch(
            self.name("row", run, row_id=row.id) + "?lang=fr",
            json.dumps({"field": "code", "value": "X1"}),
            content_type="application/json",
        )
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(
            answer.json()["row"]["error"]["label"],
            "L'enregistrement a échoué ; réessayez.",
        )

    def test_a_row_without_error_carries_none(self):
        run = self.run_in()
        self.add(run, 1, state="written")
        self.assertIsNone(self.listed(run)[0]["error"])

    def test_every_code_a_row_can_end_with_has_its_sentence(self):
        run = self.run_in("fr")
        codes = (*writer.ROW_ERRORS, "undo_failed")
        for position, code in enumerate(codes, 1):
            self.add(run, position, error=code)
        found = {
            r["error"]["code"]: r["error"]["label"] for r in self.listed(run, "fr")
        }
        self.assertEqual(set(found), set(codes))
        for code, label in found.items():
            with self.subTest(code=code):
                self.assertTrue(label)
                self.assertNotEqual(label, batch_constants.ROW_ERROR_LABELS[code])

    def test_a_code_the_server_does_not_know_keeps_its_code_and_no_sentence(self):
        run = self.run_in()
        self.add(run, 1, error="from_a_later_version")
        self.assertEqual(
            self.listed(run)[0]["error"],
            {"code": "from_a_later_version", "label": ""},
        )

    def test_the_listing_costs_the_same_with_and_without_errors(self):
        clean, broken = self.run_in("fr"), self.run_in("fr")
        for position in range(1, 6):
            self.add(clean, position, state="written")
            self.add(broken, position, error="target_missing")
        with CaptureQueriesContext(connection) as without:
            self.listed(clean, "fr")
        with CaptureQueriesContext(connection) as with_errors:
            self.listed(broken, "fr")
        self.assertEqual(len(with_errors), len(without))

    def test_the_answers_that_return_a_row_carry_the_error_too(self):
        run = self.run_in(state="review")
        row = self.add(run, 1, state="failed", error="not_ready")
        answer = self.send(
            "patch",
            self.name("row", run, row_id=row.id),
            {"field": "date", "value": "2026-02-11"},
        )
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer.json()["row"]["error"]["code"], "not_ready")
        created = self.send("post", self.name("rows", run), {"kind": "point"})
        self.assertIsNone(created.json()["row"]["error"])


class LimitsTests(ApiCase):
    def test_the_run_answers_its_limits_on_request(self):
        run = self.make_batch()
        body = self.client.get(self.name("run", run), {"with": "limits"}).json()
        self.assertEqual(
            body["limits"],
            {
                "request_files": settings.MEASUREMENT_MAX_REQUEST_FILES,
                "request_bytes": settings.MEASUREMENT_MAX_REQUEST_BYTES,
                "zip_bytes": settings.MEASUREMENT_MAX_ZIP_BYTES,
                "file_bytes": intake.max_file_bytes(),
                "run_files": settings.MEASUREMENT_MAX_RUN_FILES,
                "run_bytes": settings.MEASUREMENT_MAX_RUN_BYTES,
                "image_bytes": settings.ANALYSIS_IMAGE_MAX_BYTES,
                "table_bytes": batch_constants.TABLE_MAX_BYTES,
            },
        )

    def test_the_limits_follow_the_settings_and_are_left_out_by_default(self):
        run = self.make_batch()
        self.assertNotIn("limits", self.client.get(self.name("run", run)).json())
        ignored = self.client.get(self.name("run", run), {"with": "nope"}).json()
        self.assertNotIn("limits", ignored)
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=1234, ANALYSIS_IMAGE_MAX_BYTES=5678
        ):
            body = self.client.get(self.name("run", run), {"with": "limits"}).json()
        self.assertEqual(body["limits"]["request_bytes"], 1234)
        self.assertEqual(body["limits"]["image_bytes"], 5678)

    def test_the_measurement_limits_keep_their_six_keys(self):
        run = self.make_run()
        body = self.client.get(
            reverse("api-measurement-run", args=[run.id]), {"with": "limits"}
        ).json()
        self.assertEqual(
            set(body["limits"]),
            {
                "request_files",
                "request_bytes",
                "zip_bytes",
                "file_bytes",
                "run_files",
                "run_bytes",
            },
        )


class LoneImageTests(ApiCase):
    def upload(self, run, name, size, query="alone=1"):
        return self.client.post(
            self.name("files", run) + (f"?{query}" if query else ""),
            {
                "files": SimpleUploadedFile(
                    name,
                    (b"\x89PNG\r\n\x1a\n" if name.endswith(".png") else b"")
                    + b"x" * size,
                )
            },
        )

    def test_a_lone_image_over_the_request_cap_is_accepted(self):
        run = self.make_batch()
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, ANALYSIS_IMAGE_MAX_BYTES=2000
        ):
            response = self.upload(run, "scan.png", 500)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            [(a["name"], a["nature"]) for a in response.json()["accepted"]],
            [("scan.png", "image")],
        )

    def test_the_same_image_without_the_flag_is_refused(self):
        run = self.make_batch()
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, ANALYSIS_IMAGE_MAX_BYTES=2000
        ):
            response = self.upload(run, "scan.png", 500, query="")
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["error"], "request_too_large")

    def test_a_lone_part_that_is_no_image_stays_under_the_request_cap(self):
        run = self.make_batch()
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, ANALYSIS_IMAGE_MAX_BYTES=2000
        ):
            for name in ("S1_f1v_X01.mca", "points.csv"):
                response = self.upload(run, name, 500)
                self.assertEqual((name, response.status_code), (name, 413))
                self.assertEqual(response.json()["error"], "request_too_large")
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_a_zip_sent_alone_is_refused_like_any_other_non_image(self):
        run = self.make_batch()
        archive = zip_bytes([("S1_f1v_X01.mca", b"x" * 500)])
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, ANALYSIS_IMAGE_MAX_BYTES=2000
        ):
            response = self.client.post(
                self.name("files", run) + "?alone=1",
                {"files": SimpleUploadedFile("pack.zip", archive)},
            )
        self.assertEqual(response.status_code, 413)

    def test_several_parts_are_never_alone(self):
        run = self.make_batch()
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, ANALYSIS_IMAGE_MAX_BYTES=2000
        ):
            response = self.client.post(
                self.name("files", run) + "?alone=1",
                {
                    "files": [
                        SimpleUploadedFile("a.png", b"x" * 300),
                        SimpleUploadedFile("b.png", b"y" * 300),
                    ]
                },
            )
        self.assertEqual(response.status_code, 413)

    def test_a_declared_length_over_the_image_cap_is_refused_before_parsing(self):
        run = self.make_batch()
        parse = "django.core.handlers.wsgi.WSGIRequest._load_post_and_files"
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, ANALYSIS_IMAGE_MAX_BYTES=400
        ):
            with mock.patch(parse, side_effect=AssertionError("parsed")):
                response = self.upload(run, "scan.png", 800)
        self.assertEqual(response.status_code, 413)
        self.assertFalse(MeasurementItem.objects.filter(run=run).exists())

    def test_the_image_cap_itself_still_refuses_an_oversized_image(self):
        run = self.make_batch()
        with override_settings(
            MEASUREMENT_MAX_REQUEST_BYTES=100, ANALYSIS_IMAGE_MAX_BYTES=2000
        ):
            response = self.upload(run, "scan.png", 1500)
            self.assertEqual(response.status_code, 200)
            body = self.upload(run, "second.png", 2500).json()
        self.assertEqual(body["error"], "request_too_large")


class MovableRunTests(ApiCase):
    def create(self, run, document, **extra):
        return self.send(
            "post",
            self.name("run-create"),
            {
                "workflow_id": str(run.id),
                "document_id": str(document.pk),
                "language": "en",
                **extra,
            },
        )

    def other_document(self):
        return self.new_resource("document", "Another manuscript")

    def test_an_empty_collecting_run_takes_another_document(self):
        run = self.make_batch()
        other = self.other_document()
        response = self.create(run, other)
        self.assertEqual(response.status_code, 200, response.content)
        run.refresh_from_db()
        self.assertEqual(run.document_id, other.pk)
        self.assertEqual(response.json()["run"]["document_id"], str(other.pk))

    def test_an_empty_run_takes_another_project(self):
        run = self.make_batch()
        response = self.create(run, self.document, project_id=str(self.p1.pk))
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.project_id, self.p1.pk)

    def test_the_same_document_returns_the_stored_run_untouched(self):
        run = self.make_batch(date_start="2026-02-10")
        response = self.create(run, self.document)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["run"]["id"], str(run.id))

    def test_a_run_holding_an_item_answers_409(self):
        run = self.make_batch()
        self.measure(run, "S1_f1v_X01.mca")
        response = self.create(run, self.other_document())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "run_document_mismatch")
        run.refresh_from_db()
        self.assertEqual(run.document_id, self.document.pk)

    def test_a_run_past_collecting_answers_409(self):
        run = self.make_batch(state="review")
        response = self.create(run, self.other_document())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "run_document_mismatch")

    def test_an_unreadable_document_is_not_available(self):
        run = self.make_batch()
        response = self.send(
            "post",
            self.name("run-create"),
            {
                "workflow_id": str(run.id),
                "document_id": str(uuid.uuid4()),
                "language": "en",
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"], "document_unavailable")
        run.refresh_from_db()
        self.assertEqual(run.document_id, self.document.pk)


UUID_LITERAL = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I
)


class FieldsTests(ApiCase):
    NODES = {
        "project": ("analysis", "analysis_by_project"),
        "operators": ("analysis", "performed_by_actor"),
        "place": ("analysis", "analysis_took_place_at_place"),
        "instrument": ("analysis", "instrument"),
        "component": ("analysis", "component_observed"),
        "sample": ("analysis", "sample_used"),
    }

    def configure(self, **graphs):
        """Give each field's node the ``config["graphs"]`` of *graphs* (slugs) and drop the memoised indexes."""
        for field, slugs in graphs.items():
            slug, alias = self.NODES[field]
            node = Node.objects.filter(graph=self.graphs[slug], alias=alias).first()
            node = node or Node.objects.create(
                nodeid=uuid.uuid4(),
                graph=self.graphs[slug],
                nodegroup=NodeGroup.objects.create(nodegroupid=uuid.uuid4()),
                name=alias,
                alias=alias,
                datatype="resource-instance-list",
                istopnode=False,
            )
            node.config = {
                "graphs": [{"graphid": str(self.graphs[s].pk)} for s in slugs]
            }
            node.save()
        cache.clear()

    def test_every_field_lists_the_graphs_of_the_node_the_campaign_writes(self):
        self.configure(
            project=["project"],
            operators=["person", "group"],
            place=["place"],
            instrument=["sample"],
            component=["document", "component"],
            sample=["sample"],
        )
        body = self.client.get(self.name("fields")).json()
        graph = lambda slug: str(self.graphs[slug].pk)
        self.assertEqual(
            {k: body[k] for k in self.NODES},
            {
                "project": {"graphids": [graph("project")]},
                "operators": {"graphids": [graph("person"), graph("group")]},
                "place": {"graphids": [graph("place")]},
                "instrument": {"graphids": [graph("sample")]},
                "component": {"graphids": [graph("component")]},
                "sample": {"graphids": [graph("sample")]},
            },
        )

    def test_the_fields_answer_carries_the_server_bounds_and_vocabularies(self):
        body = self.client.get(self.name("fields")).json()
        self.assertEqual(body["image_max_bytes"], settings.ANALYSIS_IMAGE_MAX_BYTES)
        self.assertEqual(body["bulk_max"], batch_constants.MAX_BULK_ROWS)
        self.assertEqual(body["decision_key_max"], batch_constants.DECISION_KEY_MAX)
        self.assertEqual(body["staging_days"], settings.MEASUREMENT_STAGING_DAYS)
        self.assertEqual(body["languages"], ["en", "fr"])
        self.assertEqual(body["families"]["fors"], {"en": "FORS", "fr": "FORS"})
        self.assertEqual(
            body["families"]["macro_micro"]["fr"],
            "Macrophotographie et microphotographie",
        )
        self.assertEqual(set(body["families"]), set(decisions.FAMILIES))
        self.assertIn(".gif", body["image_suffixes"])
        self.assertEqual(
            body["manifest_suffixes"], list(batch_constants.MANIFEST_SUFFIXES)
        )

    def test_the_closeup_formats_are_the_ones_of_the_card(self):
        found = closeups.Limits((".jpg", ".tif"), 5 << 20, 3)
        with mock.patch.object(closeups, "limits", return_value=found):
            body = self.client.get(self.name("fields")).json()
        self.assertEqual(
            body["closeup"],
            {
                "formats": ["JPG", "TIF"],
                "suffixes": [".jpg", ".tif"],
                "max_bytes": 5 << 20,
            },
        )

    def test_the_closeup_refusal_names_the_formats_the_card_takes(self):
        found = closeups.Limits((".jpg", ".tif"), 5 << 20, 3)
        with mock.patch.object(closeups, "limits", return_value=found):
            text = batch_views._label("closeup_format")
        self.assertIn("JPG or TIF", text)
        self.assertNotIn("%(", text)

    def make_plugin(self, slug, workflow=True, **extra):
        return Plugin.objects.create(
            pluginid=uuid.uuid4(),
            name=slug,
            icon="fa fa-table",
            component=f"views/components/plugins/{slug}",
            componentname=slug,
            config={"is_workflow": workflow},
            slug=slug,
            sortorder=99,
            **extra,
        )

    def test_the_workflows_are_the_registered_ones_the_user_may_view(self):
        seen = self.make_plugin("seen-workflow")
        self.make_plugin("hidden-workflow")
        self.make_plugin("not-a-workflow", workflow=False)
        assign_perm("view_plugin", self.editor, seen)
        workflows = self.client.get(self.name("fields")).json()["workflows"]
        self.assertIn("seen-workflow", workflows)
        self.assertIn("analysis-campaign-workflow", workflows)
        self.assertNotIn("hidden-workflow", workflows)
        self.assertNotIn("not-a-workflow", workflows)
        self.assertEqual(workflows, sorted(workflows))

    def test_a_workflow_the_user_lost_the_right_to_view_is_not_listed(self):
        campaign = Plugin.objects.get(slug="analysis-campaign-workflow")
        before = self.client.get(self.name("fields")).json()["workflows"]
        self.assertIn(campaign.slug, before)
        remove_perm("view_plugin", Group.objects.get(name="Resource Editor"), campaign)
        after = self.client.get(self.name("fields")).json()["workflows"]
        self.assertNotIn(campaign.slug, after)

    def test_an_unconfigured_node_gives_an_empty_list(self):
        self.configure(project=[], component=["document"])
        body = self.client.get(self.name("fields")).json()
        self.assertEqual(body["project"], {"graphids": []})
        self.assertEqual(body["component"], {"graphids": []})

    def test_the_answer_is_private_and_needs_the_editor_group(self):
        response = self.client.get(self.name("fields"))
        self.assertIn("no-store", response.headers["Cache-Control"])
        reader = User.objects.create_user("fields_reader", password="x")
        self.client.force_login(reader)
        self.assertEqual(self.client.get(self.name("fields")).status_code, 403)

    def test_the_view_module_holds_no_graph_id(self):
        source = Path(batch_views.__file__).read_text()
        self.assertEqual(UUID_LITERAL.findall(source), [])


class LabelTests(ApiCase):
    def test_no_label_the_api_words_keeps_a_placeholder(self):
        found = closeups.Limits((".jpg", ".png", ".bmp"), 5 << 20, 3)
        tables = (
            batch_constants.PLAN_BLOCKERS,
            batch_constants.PLAN_WARNINGS,
            batch_constants.ERROR_LABELS,
            batch_constants.REFUSAL_LABELS,
            batch_constants.ROW_ERROR_LABELS,
            measurement_constants.CAUSES,
        )
        with mock.patch.object(closeups, "limits", return_value=found):
            for language in ("en", "fr"):
                with translation.override(language):
                    for table in tables:
                        for code, msgid in table.items():
                            self.assertNotIn(
                                "%(", batch_views._worded(msgid), (language, code)
                            )
                    for code in batch_constants.ERROR_LABELS:
                        self.assertNotIn("%(", batch_views._label(code), code)

    def test_the_files_list_words_a_closeup_cause_and_error_with_the_formats(self):
        run = self.make_batch(state="review")
        self.measure(
            run, "F1_f1r_macro.jpeg", cause="closeup_format", error="closeup_format"
        )
        run.language = "fr"
        run.save(update_fields=["language"])
        found = closeups.Limits((".jpg", ".png"), 5 << 20, 3)
        with mock.patch.object(closeups, "limits", return_value=found):
            body = self.client.get(self.name("files", run)).json()
        (entry,) = body["files"]
        for text in (entry["cause"]["label"], entry["error_label"]):
            self.assertIn("JPG", text)
            self.assertNotIn("%(", text)

    def test_the_plan_words_every_blocker_and_warning_without_a_placeholder(self):
        run = self.make_batch(state="review")
        run.language = "fr"
        run.save(update_fields=["language"])
        found = closeups.Limits((".jpg", ".png"), 5 << 20, 3)
        planned = {
            "blockers": list(batch_constants.PLAN_BLOCKERS),
            "warnings": list(batch_constants.PLAN_WARNINGS),
        }
        result = SimpleNamespace(counts={}, warnings=[], rows=[object()])
        with (
            mock.patch.object(closeups, "limits", return_value=found),
            mock.patch.object(batch_views.plan, "plan_run", return_value=result),
            mock.patch.object(batch_views, "_difference_names", return_value={}),
            mock.patch.object(batch_views, "_planned_row", return_value=planned),
        ):
            labels = self.client.get(self.name("plan", run)).json()["labels"]
        self.assertEqual(set(labels["blockers"]), set(batch_constants.PLAN_BLOCKERS))
        self.assertEqual(set(labels["warnings"]), set(batch_constants.PLAN_WARNINGS))
        for group in labels.values():
            for code, text in group.items():
                self.assertNotIn("%(", text, code)
        self.assertIn("JPG", labels["blockers"]["view_limits"])

    def listed(self, language):
        """The run's items as the request reads them: *language* is the one the request asks for."""
        run = self.make_batch(
            state="review",
            to_decide=[
                {"kind": kind, "key": "k", "rows": [], "detail": {}}
                for kind in batch_constants.TO_DECIDE
            ],
        )
        return (
            run,
            self.client.get(
                self.name("to-decide", run), HTTP_ACCEPT_LANGUAGE=language
            ).json()["items"],
        )

    def test_every_item_to_decide_carries_its_sentence_in_the_requests_language(self):
        run, items = self.listed("fr")
        self.assertEqual(len(items), len(batch_constants.TO_DECIDE))
        with translation.override("fr"):
            for item in items:
                msgid = batch_constants.TO_DECIDE_LABELS[item["kind"]]
                self.assertEqual(item["label"], gettext(msgid), item["kind"])
                self.assertNotEqual(item["label"], msgid, item["kind"])

    def test_the_sentence_is_english_for_an_english_request(self):
        _, items = self.listed("en")
        for item in items:
            self.assertEqual(
                item["label"], batch_constants.TO_DECIDE_LABELS[item["kind"]]
            )

    def test_a_decision_answers_the_items_with_their_label(self):
        run = self.make_batch(
            state="collecting",
            to_decide=[
                {"kind": "naming_rule", "key": "files", "rows": [], "detail": {}}
            ],
        )
        other = {"kind": "same_name", "key": "files", "rows": [], "detail": {}}
        MeasurementRun.objects.filter(pk=run.pk).update(
            options={**run.options, "to_decide": [*run.options["to_decide"], other]}
        )
        response = self.client.post(
            self.name("decisions", run),
            json.dumps({"kind": "same_name", "key": "files", "action": "join"}),
            content_type="application/json",
            HTTP_ACCEPT_LANGUAGE="fr",
        )
        self.assertEqual(response.status_code, 200)
        for item in response.json()["items"]:
            self.assertTrue(item["label"])
            self.assertNotEqual(
                item["label"], batch_constants.TO_DECIDE_LABELS[item["kind"]]
            )


class TableRouteTests(ApiCase):
    SHEET = "Campagne de mars;;\nCode;Zone;Autre\nCode2;Folio;Zone\nX3;12v;rouge\n"

    def sheeted(self, text=SHEET, name="points.csv"):
        run = self.make_batch(state="collecting", **CAMPAIGN)
        self.post_files(run, SimpleUploadedFile("S1_f12v_X03.mca", b"alpha"))
        self.table_upload(run, text, name)
        return self.prepared_from(run)

    def tables(self, run):
        return self.client.get(self.name("tables", run))

    def decide(self, run, key, value):
        return self.send(
            "post",
            self.name("decisions", run),
            {"kind": "table_header", "key": key, "action": "set", "value": value},
        )

    def unknown(self, run):
        body = self.client.get(self.name("to-decide", run)).json()
        return sorted(i["key"] for i in body["items"] if i["kind"] == "unknown_column")

    def test_a_table_shows_its_detected_header_and_what_is_recognised(self):
        run = self.sheeted()
        response = self.tables(run)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        (shown,) = response.json()["tables"]
        self.assertEqual((shown["name"], shown["header_line"]), ("points.csv", 2))
        self.assertEqual((shown["recognised"], shown["total"]), (2, 3))
        self.assertEqual(
            [(c["header"], c["field"]) for c in shown["columns"]],
            [("Code", "code"), ("Zone", "word"), ("Autre", None)],
        )
        self.assertEqual(shown["lines"][0], ["Campagne de mars"])
        self.assertEqual(shown["lines"][2], ["Code2", "Folio", "Zone"])
        self.assertTrue(shown["item"])

    def test_a_chosen_header_line_changes_the_columns_and_the_rows(self):
        run = self.sheeted()
        before = self.client.get(self.name("rows", run)).json()["rows"]
        self.assertEqual(len(before), 2)
        self.assertEqual(self.unknown(run), ["Autre"])
        response = self.decide(run, "points.csv", "3")
        self.assertEqual(response.status_code, 200)
        (shown,) = self.tables(run).json()["tables"]
        self.assertEqual(shown["header_line"], 3)
        self.assertEqual(
            [(c["header"], c["field"]) for c in shown["columns"]],
            [("Code2", None), ("Folio", "folio"), ("Zone", "word")],
        )
        self.assertEqual(self.unknown(run), ["Code2"])
        after = self.client.get(self.name("rows", run)).json()["rows"]
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0]["cells"]["folio"]["value"], "12v")
        run.refresh_from_db()
        (item,) = run.items.filter(nature="table")
        self.assertEqual(run.options["table_headers"], {str(item.pk): 3})
        shown_run = self.client.get(self.name("run", run)).json()["run"]
        self.assertEqual(shown_run["options"]["table_headers"], {str(item.pk): 3})

    def test_the_chosen_line_survives_a_new_read(self):
        run = self.sheeted()
        self.decide(run, "points.csv", "3")
        run = self.prepared_from(run)
        (shown,) = self.tables(run).json()["tables"]
        self.assertEqual(shown["header_line"], 3)
        self.assertEqual(len(self.client.get(self.name("rows", run)).json()["rows"]), 1)

    def test_a_line_outside_the_first_twenty_or_a_table_that_is_not_there_is_a_bad_value(
        self,
    ):
        run = self.sheeted()
        for key, value in (
            ("points.csv", "21"),
            ("points.csv", "0"),
            ("points.csv", "two"),
            ("points.csv", "-1"),
            ("other.csv", "2"),
            ("X3_f12v_X03.mca", "2"),
        ):
            response = self.decide(run, key, value)
            self.assertEqual((response.status_code, key, value), (400, key, value))
            self.assertEqual(response.json()["error"], "bad_value")
        run.refresh_from_db()
        self.assertNotIn("table_headers", run.options)

    def test_the_table_cells_are_cut_and_the_lines_are_eight_at_most(self):
        lines = "Code;Zone;Folio\n" + "\n".join(
            f"X{n};{'x' * 200};12v" for n in range(11)
        )
        run = self.sheeted(lines)
        (shown,) = self.tables(run).json()["tables"]
        self.assertEqual(len(shown["lines"]), 8)
        self.assertEqual(len(shown["lines"][1][1]), 80)

    def test_a_run_without_a_table_lists_none_and_another_users_run_is_a_404(self):
        run = self.make_batch(state="review")
        self.assertEqual(self.tables(run).json(), {"tables": []})
        other = User.objects.create_user("table_other", password="x")
        foreign = self.make_batch(user=other)
        response = self.tables(foreign)
        self.assertEqual((response.status_code, response.content), (404, b""))

    def test_a_storage_that_cannot_be_read_answers_503(self):
        run = self.sheeted()
        with mock.patch.object(staging, "read", side_effect=OSError("gone")):
            response = self.tables(run)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "storage_unavailable")

    def test_a_table_gone_from_the_staging_is_listed_with_its_reason(self):
        run = self.sheeted()
        with mock.patch.object(staging, "read", side_effect=FileNotFoundError("x")):
            (shown,) = self.tables(run).json()["tables"]
        self.assertEqual(shown["error"], "staged_missing")
        self.assertEqual((shown["lines"], shown["columns"]), ([], []))

    def test_the_queries_do_not_grow_with_the_tables(self):
        run = self.sheeted()
        self.tables(run)
        with CaptureQueriesContext(connection) as one:
            self.tables(run)
        for n in range(4):
            self.table_upload(run, self.SHEET + f"X{n};1{n}v;bleu\n", f"more{n}.csv")
        run = self.prepared_from(run)
        with CaptureQueriesContext(connection) as five:
            body = self.tables(run).json()
        self.assertEqual(len(body["tables"]), 5)
        self.assertEqual(len(five), len(one))

    TWINS = (
        ("a/points.csv", "Titre;;\nCode;Zone;Autre\nCode2;Folio;Zone\nX3;12v;rouge\n"),
        ("b/points.csv", "Code;Zone;Autre\nX4;12v;bleu\n"),
    )

    def twins(self):
        run = self.make_batch(state="collecting", **CAMPAIGN)
        self.post_files(run, SimpleUploadedFile("S1_f12v_X03.mca", b"alpha"))
        files = [SimpleUploadedFile("points.csv", t.encode()) for _, t in self.TWINS]
        self.client.post(
            self.name("files", run),
            {"files": files, "paths": [path for path, _ in self.TWINS]},
        )
        return self.prepared_from(run)

    def header_lines(self, run):
        return {t["item"]: t["header_line"] for t in self.tables(run).json()["tables"]}

    def test_two_tables_of_one_name_keep_each_its_own_header_line(self):
        run = self.twins()
        first, second = [
            str(i.pk) for i in run.items.filter(nature="table").order_by("relative_dir")
        ]
        self.assertEqual(self.header_lines(run), {first: 2, second: 1})
        self.assertEqual(self.decide(run, first, "3").status_code, 200)
        self.assertEqual(self.header_lines(run), {first: 3, second: 1})
        run.refresh_from_db()
        self.assertEqual(run.options["table_headers"], {first: 3})

    def test_a_name_shared_by_two_tables_cannot_be_chosen_by_name(self):
        run = self.twins()
        response = self.decide(run, "points.csv", "3")
        self.assertEqual(
            (response.status_code, response.json()["error"]), (400, "bad_value")
        )

    def test_a_header_line_stored_under_the_file_name_is_still_read(self):
        run = self.sheeted()
        run.options = {**run.options, "table_headers": {"points.csv": 3}}
        run.save(update_fields=["options"])
        (shown,) = self.tables(run).json()["tables"]
        self.assertEqual(shown["header_line"], 3)
        batch_rows.build_rows(run)
        self.assertEqual(self.unknown(run), ["Code2"])


class TableRemovalTests(ApiCase):
    SHEET = "Code;Folio;Zone\nX3;12v;rouge\nX7;3r;bleu\n"

    def deposited(self):
        run = self.reviewed()
        self.table_upload(run, self.SHEET)
        run = self.prepared_from(run)
        return run, run.items.get(nature="table")

    def decide(self, run, item, action):
        return self.send(
            "post",
            self.name("file-decisions", run),
            {"items": [str(item.pk)], "action": action},
        )

    def rows(self, run):
        return self.client.get(self.name("rows", run)).json()["rows"]

    def listed_files(self, run):
        return self.client.get(self.name("files", run)).json()["files"]

    def codes(self, run):
        return sorted(
            (r["cells"].get("code") or {}).get("value") or "" for r in self.rows(run)
        )

    def test_a_table_set_aside_leaves_the_rows_only_it_made(self):
        run, item = self.deposited()
        self.assertEqual(len(self.rows(run)), 3)
        response = self.decide(run, item, "aside")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["changed"], 1)
        self.assertEqual(len(self.rows(run)), 2)
        shown = {f["name"]: f for f in self.listed_files(run)}
        self.assertTrue(shown["points.csv"]["removed"])
        self.assertFalse(shown["X3_f12v.mca"]["removed"])
        run.refresh_from_db()
        self.assertEqual(run.options["removed_sources"], [str(item.pk)])

    def test_the_aside_list_holds_a_table_only_once_it_is_removed(self):
        run, item = self.deposited()
        item.refresh_from_db()
        self.assertEqual(item.decision, "aside")

        def aside():
            answer = self.client.get(self.name("files", run) + "?aside=1").json()
            return [f["name"] for f in answer["files"]], answer["total"]

        self.assertEqual(aside(), ([], 0))
        self.decide(run, item, "aside")
        self.assertEqual(aside(), (["points.csv"], 1))
        self.decide(run, item, "restore")
        self.assertEqual(aside(), ([], 0))

    def test_a_row_it_completed_loses_its_claims(self):
        run, item = self.deposited()
        word = lambda: [
            c["value"] for r in self.rows(run) for c in [r["cells"].get("word")] if c
        ]
        self.assertIn("rouge", str(word()))
        self.decide(run, item, "aside")
        self.assertEqual(word(), [])

    def test_the_header_line_chosen_for_it_is_dropped(self):
        run, item = self.deposited()
        rows_module = batch_rows
        rows_module.set_options(run, table_headers={str(item.pk): 1, "other": 4})
        self.decide(run, item, "aside")
        run.refresh_from_db()
        self.assertEqual(run.options["table_headers"], {"other": 4})

    def test_the_removed_table_leaves_the_tables_list_and_comes_back(self):
        run, item = self.deposited()
        self.decide(run, item, "aside")
        self.assertEqual(
            self.client.get(self.name("tables", run)).json(), {"tables": []}
        )
        response = self.decide(run, item, "restore")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.rows(run)), 3)
        run.refresh_from_db()
        self.assertEqual(run.options["removed_sources"], [])
        self.assertFalse(
            {f["name"]: f for f in self.listed_files(run)}["points.csv"]["removed"]
        )
        self.assertEqual(
            len(self.client.get(self.name("tables", run)).json()["tables"]), 1
        )

    def test_setting_aside_twice_changes_nothing(self):
        run, item = self.deposited()
        self.decide(run, item, "aside")
        again = self.decide(run, item, "aside")
        self.assertEqual(again.status_code, 422)
        self.assertEqual(again.json()["error"], "nothing_changed")

    def test_a_run_that_is_writing_or_written_refuses(self):
        for state in ("writing", "written"):
            with self.subTest(state):
                run, item = self.deposited()
                MeasurementRun.objects.filter(pk=run.pk).update(state=state)
                response = self.decide(run, item, "aside")
                self.assertEqual(
                    (response.status_code, response.json()["error"]), (409, "busy")
                )
                run.refresh_from_db()
                self.assertNotIn("removed_sources", run.options)

    def test_a_table_and_a_measurement_in_one_request_are_refused(self):
        run, item = self.deposited()
        measure = run.items.filter(nature="measure").first()
        response = self.send(
            "post",
            self.name("file-decisions", run),
            {"items": [str(item.pk), str(measure.pk)], "action": "aside"},
        )
        self.assertEqual(response.status_code, 400)
        run.refresh_from_db()
        self.assertNotIn("removed_sources", run.options)

    def test_the_table_of_another_run_is_a_404(self):
        run, _ = self.deposited()
        _, foreign = self.deposited()
        self.assertEqual(self.decide(run, foreign, "aside").status_code, 404)


class KeepFileTests(ApiCase):
    def decide(self, run, items, action):
        return self.send(
            "post",
            self.name("file-decisions", run),
            {"items": [str(i.id) for i in items], "action": action},
        )

    def kept(self, run):
        run.refresh_from_db()
        return run.options.get("kept_files")

    def blank(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        blank = self.measure(run, "S1_f12v_X03_blank.mca", cause="name_alert")
        other = self.measure(run, "S1_f12v_X04.mca")
        batch_rows.build_rows(run)
        return run, blank, other

    def keys(self, run):
        return sorted(AnalysisRow.objects.filter(run=run).values_list("key", flat=True))

    def test_a_file_set_aside_for_an_alert_word_is_read_once_kept(self):
        run, blank, _ = self.blank()
        self.assertEqual(len(self.keys(run)), 1)
        response = self.decide(run, [blank], "keep")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["changed"], 1)
        self.assertEqual(response.json()["skipped"], [])
        self.assertEqual(self.kept(run), [str(blank.id)])
        batch_rows.build_rows(run)
        self.assertEqual(len(self.keys(run)), 2)
        batch_rows.build_rows(run)
        self.assertEqual(len(self.keys(run)), 2)
        self.assertEqual(self.kept(run), [str(blank.id)])

    def test_aside_puts_the_file_back(self):
        run, blank, _ = self.blank()
        self.decide(run, [blank], "keep")
        self.assertEqual(self.decide(run, [blank], "aside").status_code, 200)
        self.assertEqual(self.kept(run), [])
        batch_rows.build_rows(run)
        self.assertEqual(len(self.keys(run)), 1)

    def test_keeping_a_file_rebuilds_the_rows_in_the_same_request(self):
        run, blank, _ = self.blank()
        self.assertEqual(len(self.keys(run)), 1)
        self.assertEqual(self.decide(run, [blank], "keep").status_code, 200)
        self.assertEqual(len(self.keys(run)), 2)

    def test_setting_a_kept_file_aside_takes_its_row_away_in_the_same_request(self):
        run, blank, _ = self.blank()
        self.decide(run, [blank], "keep")
        self.assertEqual(len(self.keys(run)), 2)
        self.assertEqual(self.decide(run, [blank], "aside").status_code, 200)
        self.assertEqual(len(self.keys(run)), 1)

    def builds(self, run, items, action):
        with mock.patch.object(
            batch_rows, "build_rows", wraps=batch_rows.build_rows
        ) as build:
            answer = self.decide(run, items, action)
        return answer, build.call_count

    def test_a_decision_that_changed_something_rebuilds_once(self):
        run, blank, _ = self.blank()
        answer, count = self.builds(run, [blank], "keep")
        self.assertEqual((answer.status_code, count), (200, 1))
        answer, count = self.builds(run, [blank], "restore")
        self.assertEqual((answer.status_code, count), (200, 1))

    def test_a_refused_or_unchanged_decision_rebuilds_nothing(self):
        run, blank, other = self.blank()
        self.decide(run, [blank], "keep")
        answer, count = self.builds(run, [blank], "keep")
        self.assertEqual((answer.status_code, count), (422, 0))
        answer, count = self.builds(run, [other], "aside")
        self.assertEqual((answer.status_code, count), (200, 1))
        answer, count = self.builds(run, [other], "aside")
        self.assertEqual(count, 0)
        answer, count = self.builds(run, [other], "raw_only")
        self.assertEqual(count, 1)
        answer, count = self.builds(run, [other], "raw_only")
        self.assertEqual(count, 0)
        answer, count = self.builds(run, [other], "display")
        self.assertEqual((answer.status_code, count), (400, 0))
        collecting = self.make_batch(**CAMPAIGN)
        item = self.measure(collecting, "S1_f12v_X03_blank.mca")
        answer, count = self.builds(collecting, [item], "keep")
        self.assertEqual((answer.status_code, count), (409, 0))

    def test_keeping_twice_changes_nothing_the_second_time(self):
        run, blank, _ = self.blank()
        self.decide(run, [blank], "keep")
        again = self.decide(run, [blank], "keep")
        self.assertEqual(
            (again.status_code, again.json()["error"]), (422, "nothing_changed")
        )
        self.assertEqual(self.kept(run), [str(blank.id)])

    def test_a_file_that_is_no_measurement_is_refused_with_the_code_of_its_nature(self):
        run, blank, _ = self.blank()
        image = MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="view.png",
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="image",
            state="prepared",
            touched_at=timezone.now(),
        )
        response = self.decide(run, [blank, image], "keep")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["changed"], 1)
        (skipped,) = response.json()["skipped"]
        self.assertEqual(
            (skipped["id"], skipped["reason"]), (str(image.id), "not_measure")
        )
        self.assertTrue(skipped["label"])
        self.assertEqual(self.kept(run), [str(blank.id)])

    def test_a_selection_of_no_measurement_alone_is_nothing_changed(self):
        run, _, _ = self.blank()
        image = MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="view.png",
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="image",
            state="prepared",
            touched_at=timezone.now(),
        )
        answer = self.decide(run, [image], "keep")
        self.assertEqual(
            (answer.status_code, answer.json()["error"]), (422, "nothing_changed")
        )
        self.assertFalse(self.kept(run))

    def test_a_file_of_another_run_is_a_bodyless_404_and_keeping_needs_a_review(self):
        run, _, _ = self.blank()
        _, foreign, _ = self.blank()
        answer = self.decide(run, [foreign], "keep")
        self.assertEqual((answer.status_code, answer.content), (404, b""))
        self.assertFalse(self.kept(run))
        collecting = self.make_batch(**CAMPAIGN)
        item = self.measure(collecting, "S1_f12v_X03_blank.mca")
        answer = self.decide(collecting, [item], "keep")
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))

    def test_the_selection_must_be_a_list_of_ids(self):
        run, _, _ = self.blank()
        for items in ([], "x", None, ["not-an-id"]):
            answer = self.send(
                "post",
                self.name("file-decisions", run),
                {"items": items, "action": "keep"},
            )
            self.assertEqual(answer.status_code, 400, items)


class TargetsRouteTests(ApiCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)
        add_plan_nodes(cls)
        cls.sample = cls.new_resource("sample", "Sample of the page")
        cls.tile(
            cls.sample,
            "sampling_taking_from_object",
            cls.refs(cls.comp1),
            slug="sample",
        )

    def targets(self, run):
        return self.client.get(self.name("targets", run))

    def test_the_components_and_samples_of_the_document_come_with_their_names(self):
        run = self.make_batch(state="review")
        response = self.targets(run)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        body = response.json()
        self.assertEqual(
            sorted(body["components"], key=lambda c: c["name"]),
            [
                {"id": str(self.comp1.pk), "name": "f. 1r"},
                {"id": str(self.comp2.pk), "name": "f. 2v"},
            ],
        )
        self.assertEqual(
            body["samples"], [{"id": str(self.sample.pk), "name": "Sample of the page"}]
        )

    def test_the_type_and_colour_lists_are_the_ones_that_validate_a_choice(self):
        body = self.targets(self.make_batch(state="review")).json()
        for key, role in (("component_types", "comp_type"), ("colours", "comp_colour")):
            self.assertEqual(
                body[key],
                [
                    {"id": item, "labels": labels}
                    for item, labels in batch_targets.items_of(role).items()
                ],
            )
        self.assertEqual([c["id"] for c in body["component_types"]], [self.type_item])
        self.assertEqual(body["colours"][0]["labels"], {"en": "Blue", "fr": "Bleu"})

    def test_a_component_or_sample_the_user_may_not_read_is_left_out(self):
        hidden = self.new_resource("component", "Hidden part")
        self.tile(hidden, "item_visual_is_part_of_document", self.refs(self.document))
        hidden_sample = self.new_resource("sample", "Hidden sample")
        self.tile(
            hidden_sample,
            "sampling_taking_from_object",
            self.refs(self.document),
            slug="sample",
        )
        for resource in (hidden, hidden_sample):
            assign_perm("no_access_to_resourceinstance", self.editor, resource)
        body = self.targets(self.make_batch(state="review")).json()
        self.assertEqual(
            {c["id"] for c in body["components"]},
            {str(self.comp1.pk), str(self.comp2.pk)},
        )
        self.assertEqual([s["id"] for s in body["samples"]], [str(self.sample.pk)])

    def test_any_state_answers_and_another_users_run_is_a_404(self):
        for state in ("collecting", "preparing", "written"):
            self.assertEqual(
                self.targets(self.make_batch(state=state)).status_code, 200
            )
        other = User.objects.create_user("targets_other", password="x")
        response = self.targets(self.make_batch(user=other))
        self.assertEqual((response.status_code, response.content), (404, b""))

    def test_the_queries_do_not_grow_with_the_components_and_samples(self):
        run = self.make_batch(state="review")
        self.targets(run)
        with CaptureQueriesContext(connection) as small:
            self.targets(run)
        for n in range(6):
            part = self.new_resource("component", f"Part {n}")
            self.tile(part, "item_visual_is_part_of_document", self.refs(self.document))
            made = self.new_resource("sample", f"Sample {n}")
            self.tile(
                made, "sampling_taking_from_object", self.refs(part), slug="sample"
            )
        with CaptureQueriesContext(connection) as large:
            body = self.targets(run).json()
        self.assertEqual((len(body["components"]), len(body["samples"])), (8, 7))
        self.assertEqual(len(large), len(small))

    def test_a_proposal_of_the_component_notice_names_its_component(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        row = batch_rows.add_row(run)
        for field, value in (
            ("code", "X3"),
            ("technique", "xrf"),
            ("folio", "12v"),
            ("word", "f. 1r"),
        ):
            batch_rows.set_cell(row, field, value)
        batch_rows.build_rows(run)
        items = self.client.get(self.name("to-decide", run)).json()["items"]
        (notice,) = [i for i in items if i["kind"] == "component"]
        self.assertEqual(
            notice["detail"]["proposals"],
            [{"component": str(self.comp1.pk), "reason": "name", "name": "f. 1r"}],
        )


class ReportResourcesTests(ApiCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)
        add_plan_nodes(cls)
        cls.made_analysis = cls.new_resource("analysis", "X03 - f12v")
        cls.made_sample = cls.new_resource("sample", "Sample X03 - f12v")
        cls.made_component = cls.new_resource("component", "Lettrine - f12v")
        cls.stored = cls.new_resource("analysis", "X05 - f12v")
        cls.second = cls.new_resource("analysis", "=1+1")

    def setUp(self):
        super().setUp()
        self.run = self.make_batch(state="written", **CAMPAIGN)

    def written(
        self, position, action, resources, analysis, to_translate=None, **cells
    ):
        values = {
            field: {
                "value": value,
                "degree": "typed",
                "source": "typed",
                "conflict": False,
                "claims": [],
            }
            for field, value in cells.items()
        }
        return AnalysisRow.objects.create(
            run=self.run,
            position=position,
            key=f"k{position}",
            origin="typed",
            state="written",
            cells=values,
            analysis_id=analysis.pk if action == "complete" else None,
            written={
                "action": action,
                "analysis": str(analysis.pk),
                "resources": [
                    {"id": str(r.pk), "model": m, "key": f"{m}-{position}"}
                    for m, r in resources
                ],
                **({} if to_translate is None else {"to_translate": to_translate}),
            },
        )

    def report(self, suffix=""):
        return self.client.get(self.name("report", self.run) + suffix)

    def campaign(self):
        created = self.written(
            1,
            "create",
            [
                ("component", self.made_component),
                ("sample", self.made_sample),
                ("analysis", self.made_analysis),
            ],
            self.made_analysis,
            code="X03",
            technique="xrf",
            folio="12v",
        )
        completed = self.written(2, "complete", [], self.stored, code="X05")
        return created, completed

    def test_the_report_lists_what_the_campaign_created_and_completed_with_names(self):
        created, completed = self.campaign()
        resources = self.report().json()["report"]["resources"]
        self.assertEqual(
            [(r["model"], r["action"], r["name"], r["row"]) for r in resources],
            [
                ("component", "created", "Lettrine - f12v", str(created.pk)),
                ("sample", "created", "Sample X03 - f12v", str(created.pk)),
                ("analysis", "created", "X03 - f12v", str(created.pk)),
                ("analysis", "completed", "X05 - f12v", str(completed.pk)),
            ],
        )
        self.assertEqual(
            resources[2]["id"],
            str(self.made_analysis.pk),
        )

    def test_the_names_are_read_in_the_language_of_the_reader_not_of_the_run(self):
        sample = ResourceInstance.objects.create(
            graph=self.graphs["sample"], resource_instance_lifecycle_state_id=ACTIVE
        )
        self.tile(
            sample,
            "label_of_name",
            self.string_value("Sample X03 - f12v", "Prélèvement X03 - f12v"),
        )
        self.written(1, "create", [("sample", sample)], sample, code="X03")
        self.assertEqual(self.run.language, "en")
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        (found,) = self.report().json()["report"]["resources"]
        self.assertEqual(found["name"], "Prélèvement X03 - f12v")

    def test_the_names_follow_the_language_the_page_asks_for(self):
        sample = ResourceInstance.objects.create(
            graph=self.graphs["sample"], resource_instance_lifecycle_state_id=ACTIVE
        )
        self.tile(
            sample,
            "label_of_name",
            self.string_value("Sample X03 - f12v", "Prélèvement X03 - f12v"),
        )
        self.written(1, "create", [("sample", sample)], sample, code="X03")
        (found,) = self.report("?lang=fr").json()["report"]["resources"]
        self.assertEqual(found["name"], "Prélèvement X03 - f12v")
        (found,) = self.report("?lang=en").json()["report"]["resources"]
        self.assertEqual(found["name"], "Sample X03 - f12v")

    def test_an_unknown_language_is_a_bad_request(self):
        self.campaign()
        self.assertEqual(self.report("?lang=xx").status_code, 400)

    def test_a_resource_the_user_can_no_longer_read_is_listed_without_its_name(self):
        self.campaign()
        assign_perm("no_access_to_resourceinstance", self.editor, self.made_sample)
        resources = self.report().json()["report"]["resources"]
        names = {r["model"]: r["name"] for r in resources if r["action"] == "created"}
        self.assertEqual(
            names,
            {"component": "Lettrine - f12v", "sample": "", "analysis": "X03 - f12v"},
        )

    def test_a_resource_without_a_name_is_listed_with_an_empty_one(self):
        self.campaign()
        TileModel.objects.filter(resourceinstance=self.made_analysis).delete()
        self.assertEqual(self.report().json()["report"]["resources"][2]["name"], "")

    def test_the_names_cost_a_fixed_number_of_queries(self):
        counts = {}
        for extra in (0, 20):
            AnalysisRow.objects.filter(run=self.run).delete()
            self.campaign()
            for n in range(extra):
                other = self.new_resource("analysis", f"Y{n}")
                self.written(10 + n, "create", [("analysis", other)], other, code="Y")
            self.report()
            with CaptureQueriesContext(connection) as captured:
                self.report()
            counts[extra] = len(captured)
        self.assertEqual(counts[0], counts[20])

    def test_the_csv_has_a_header_and_one_line_per_analysis(self):
        self.campaign()
        response = self.report("?format=csv")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="campaign-{self.run.id}.csv"',
        )
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn("Content-Encoding", response)
        text = (
            b"".join(response.streaming_content).decode("utf-8-sig")
            if response.streaming
            else response.content.decode("utf-8-sig")
        )
        lines = text.strip().split("\r\n")
        self.assertEqual(
            lines[0], "Code,Name,Technique,Folio,Action,Address,Notes to translate"
        )
        self.assertEqual(len(lines), 3)
        base = settings.PUBLIC_SERVER_ADDRESS.rstrip("/")
        self.assertEqual(
            lines[1],
            f"X03,X03 - f12v,xrf,f12v,created,"
            f"{base}/en/report/{self.made_analysis.pk},",
        )
        self.assertTrue(lines[2].startswith("X05,X05 - f12v,,,completed,"))

    def test_the_report_and_its_csv_say_which_notes_wait_for_a_translation(self):
        self.written(
            1,
            "create",
            [("analysis", self.made_analysis)],
            self.made_analysis,
            to_translate=1,
            code="X03",
        )
        self.written(2, "create", [("analysis", self.second)], self.second, code="Y")
        self.assertEqual(self.report().json()["report"]["to_translate"], 1)
        lines = self.report("?format=csv").content.decode("utf-8-sig").splitlines()
        self.assertEqual([line.rsplit(",", 1)[1] for line in lines[1:]], ["1", ""])

    def test_the_csv_header_is_in_the_language_of_the_run_in_a_stable_column_order(
        self,
    ):
        self.campaign()
        header = (
            lambda: self.report("?format=csv")
            .content.decode("utf-8-sig")
            .splitlines()[0]
        )
        self.assertEqual(
            header(), "Code,Name,Technique,Folio,Action,Address,Notes to translate"
        )
        MeasurementRun.objects.filter(pk=self.run.pk).update(language="fr")
        fr = header()
        self.assertEqual(fr.count(","), 6)
        self.assertNotEqual(
            fr, "Code,Name,Technique,Folio,Action,Address,Notes to translate"
        )
        self.assertTrue(fr.startswith("Code,Nom,Technique,Folio,"), fr)

    def test_the_csv_starts_with_a_byte_order_mark_and_names_the_address_in_the_language_of_the_run(
        self,
    ):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(language="fr")
        response = self.report("?format=csv")
        body = response.content
        self.assertTrue(body.startswith(b"\xef\xbb\xbf"))
        self.assertIn(f"/fr/report/{self.made_analysis.pk}".encode(), body)

    def test_a_code_that_opens_a_formula_is_neutralised(self):
        self.written(1, "create", [("analysis", self.second)], self.second, code="=1+1")
        text = self.report("?format=csv").content.decode("utf-8-sig")
        line = text.strip().split("\r\n")[1]
        self.assertTrue(line.startswith("'=1+1,"), line)
        self.assertNotIn(",=1+1", line)

    def test_the_csv_is_refused_before_the_write_and_for_another_user(self):
        self.campaign()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="review")
        answer = self.report("?format=csv")
        self.assertEqual((answer.status_code, answer.json()["error"]), (409, "busy"))
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="written")
        other = User.objects.create_user("csv_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        answer = self.report("?format=csv")
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_an_unknown_format_is_a_400(self):
        self.campaign()
        answer = self.report("?format=xml")
        self.assertEqual(
            (answer.status_code, answer.json()["error"]), (400, "bad_request")
        )


class PagesRouteTests(ApiCase):
    def pages(self, run, manifest=None, url=MANIFEST):
        stored = (url, manifest) if manifest is not None else ("", None)
        with mock.patch.object(geometry, "_stored_manifest", return_value=stored):
            return self.client.get(self.name("pages", run))

    def position_row(self, run, key, position, source="annotations", folio=None):
        claim = {
            "value": position,
            "source": source,
            "raw": "",
            "locator": "",
            "rule": "",
        }
        cells = {
            "position": {
                "value": position,
                "degree": "read",
                "source": source,
                "conflict": False,
                "claims": [claim],
            }
        }
        if folio is not None:
            cells["folio"] = {"value": folio, "degree": "read", "source": "name"}
        return AnalysisRow.objects.create(
            run=run,
            position=AnalysisRow.objects.filter(run=run).count(),
            key=key,
            origin="sources",
            cells=cells,
            state="draft",
        )

    def test_the_pages_of_the_document_are_listed_in_any_state(self):
        for state in ("collecting", "review", "written"):
            response = self.pages(self.make_batch(state=state), manifest_of(3))
            self.assertEqual(response.status_code, 200, state)
            self.assertIn("no-store", response.headers["Cache-Control"])
            body = response.json()
            self.assertEqual(body["manifest"], MANIFEST)
            self.assertEqual(body["viewer_manifest"], MANIFEST)
            self.assertEqual([p["folio"] for p in body["pages"]], ["1r", "2r", "3r"])

    def test_a_document_without_manifest_has_no_page_and_no_manifest(self):
        body = self.pages(self.make_batch()).json()
        self.assertEqual(
            body,
            {
                "manifest": None,
                "viewer_manifest": None,
                "pages": [],
                "export": {"zones": 0, "matched": 0, "component_zones": []},
                "zone_node": str(role_node(*ROLES["zone"]).nodeid),
            },
        )

    def test_the_export_counts_its_zones_and_those_that_name_a_page(self):
        run = self.make_batch(state="review")
        on_page = {
            "image": "https://h/iiif/3/p2",
            "width": 100,
            "height": 200,
            "shape": "point",
            "x": 1,
            "y": 2,
        }
        self.position_row(run, "a", on_page)
        self.position_row(run, "b", {**on_page, "image": "https://h/iiif/3/other"})
        self.position_row(run, "c", on_page, source="typed")
        self.position_row(run, "d", {"shape": "none"})
        body = self.pages(run, manifest_of(3)).json()
        self.assertEqual(
            {k: body["export"][k] for k in ("zones", "matched")},
            {"zones": 2, "matched": 1},
        )

    def test_a_position_the_person_confirmed_still_counts_as_the_export_gave_it(self):
        run = self.make_batch(state="review")
        on_page = {
            "image": "https://h/iiif/3/p2",
            "width": 100,
            "height": 200,
            "shape": "point",
            "x": 1,
            "y": 2,
        }
        row = self.position_row(run, "a", on_page)
        cell = row.cells["position"]
        cell["source"] = "typed"
        cell["claims"].append({**cell["claims"][0], "source": "typed"})
        AnalysisRow.objects.filter(pk=row.pk).update(cells=row.cells)
        body = self.pages(run, manifest_of(3)).json()
        self.assertEqual(
            {k: body["export"][k] for k in ("zones", "matched")},
            {"zones": 1, "matched": 1},
        )

    def test_the_export_lists_its_component_zones_with_the_page_they_sit_on(self):
        run = self.make_batch(state="review")
        zone = {
            "image": "https://h/iiif/3/p2",
            "width": 100,
            "height": 200,
            "shape": "rect",
            "x": 1,
            "y": 2,
            "w": 30,
            "h": 40,
        }
        MeasurementRun.objects.filter(pk=run.pk).update(
            options={
                "component_zones": [
                    {"label": "Initial", "folio": "2r", "position": zone},
                    {"label": "Lost", "folio": None, "position": None},
                ]
            }
        )
        body = self.pages(run, manifest_of(3)).json()
        self.assertEqual(
            body["export"]["component_zones"],
            [
                {
                    "label": "Initial",
                    "folio": "2r",
                    "canvas": "https://h/canvas/2",
                    "by": "image",
                    "key": "2r|initial",
                    "confirmed": False,
                    "position": zone,
                }
            ],
        )

    def test_a_position_counts_on_the_page_its_row_sits_on_like_the_step_groups_it(
        self,
    ):
        run = self.make_batch(state="review")
        elsewhere = {
            "image": "https://h/iiif/3/other",
            "width": 100,
            "height": 200,
            "shape": "point",
            "x": 1,
            "y": 2,
        }
        self.position_row(run, "a", elsewhere, folio="2r")
        self.position_row(run, "b", elsewhere, folio="9z")
        self.position_row(run, "c", elsewhere)
        body = self.pages(run, manifest_of(3)).json()
        self.assertEqual(
            {k: body["export"][k] for k in ("zones", "matched")},
            {"zones": 3, "matched": 1},
        )

    def test_the_component_zones_carry_their_key_and_whether_they_were_checked(self):
        run = self.make_batch(state="review")
        zone = {
            "image": "https://h/iiif/3/p2",
            "width": 100,
            "height": 200,
            "shape": "rect",
            "x": 1,
            "y": 2,
            "w": 30,
            "h": 40,
        }
        MeasurementRun.objects.filter(pk=run.pk).update(
            options={
                "component_zones": [
                    {"label": "Initial", "folio": "2r", "position": zone},
                    {"label": "Border", "folio": "2r", "position": zone},
                ],
                "confirmed_zones": {"2r|initial": zone},
            }
        )
        body = self.pages(run, manifest_of(3)).json()
        self.assertEqual(
            [(z["key"], z["confirmed"]) for z in body["export"]["component_zones"]],
            [("2r|initial", True), ("2r|border", False)],
        )

    def test_the_pages_name_the_node_of_an_analysis_zone(self):
        body = self.pages(self.make_batch(state="review"), manifest_of(1)).json()
        self.assertEqual(body["zone_node"], str(role_node(*ROLES["zone"]).nodeid))

    def test_two_zones_of_one_key_are_checked_together(self):
        run = self.make_batch(state="review")
        zone = {
            "image": "https://h/iiif/3/p2",
            "width": 100,
            "height": 200,
            "shape": "rect",
            "x": 1,
            "y": 2,
            "w": 30,
            "h": 40,
        }
        MeasurementRun.objects.filter(pk=run.pk).update(
            options={
                "component_zones": [
                    {"label": "Initial", "folio": "2r", "position": zone},
                    {
                        "label": "Initial",
                        "folio": "2r",
                        "position": {**zone, "x": 50},
                    },
                ],
                "confirmed_zones": {"2r|initial": zone},
            }
        )
        body = self.pages(run, manifest_of(3)).json()
        self.assertEqual(
            [z["confirmed"] for z in body["export"]["component_zones"]],
            [True, True],
        )

    def test_the_sql_count_does_not_grow_with_the_canvases(self):
        counts = []
        self.pages(self.make_batch(state="review"), manifest_of(1))
        for canvases in (10, 300):
            run = self.make_batch(state="review")
            with CaptureQueriesContext(connection) as queries:
                response = self.pages(run, manifest_of(canvases))
            self.assertEqual(len(response.json()["pages"]), canvases)
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])

    def test_the_run_of_another_user_is_a_bodyless_404(self):
        run = self.make_batch(state="review")
        other = User.objects.create_user("pages_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        response = self.pages(run, manifest_of(1))
        self.assertEqual((response.status_code, response.content), (404, b""))


class PlacementRouteTests(ApiCase):
    SERVICE = "https://h/iiif/3/p2"
    POINT = {
        "image": "https://h/iiif/3/p2",
        "width": 100,
        "height": 200,
        "shape": "point",
        "x": 10,
        "y": 20,
    }

    def setUp(self):
        super().setUp()
        canvases = mock.patch.object(
            geometry,
            "document_canvases",
            return_value=(MANIFEST, geometry.canvases_of(manifest_of(3))),
        )
        canvases.start()
        self.addCleanup(canvases.stop)
        self.run = self.make_batch(state="review")
        self.rows = [self.row(n) for n in range(3)]

    def row(self, n, **cells):
        return AnalysisRow.objects.create(
            run=self.run,
            position=n,
            key=f"r{n}",
            origin="sources",
            cells={
                f: {
                    "value": v,
                    "degree": "read",
                    "source": "annotations" if f == "position" else "typed",
                    "conflict": False,
                    "claims": [],
                }
                for f, v in cells.items()
            },
            state="draft",
        )

    def post(self, items, run=None):
        return self.send("post", self.name("placements", run or self.run), items)

    def test_a_point_is_placed_and_the_row_comes_back_with_its_state(self):
        response = self.post(
            {"items": [{"row": str(self.rows[0].id), "position": self.POINT}]}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        (row,) = response.json()["rows"]
        self.assertEqual(row["placement"], "placed")
        self.assertEqual(row["cells"]["position"]["value"], self.POINT)
        self.assertEqual(row["cells"]["position"]["source"], "typed")

    def listed(self):
        return {
            r["id"]: r
            for r in self.client.get(self.name("rows", self.run)).json()["rows"]
        }

    def test_each_row_carries_the_page_it_sits_on_and_what_says_so(self):
        by_image = self.row(5, position={**self.POINT, "image": self.SERVICE + "/"})
        by_folio = self.row(6, folio="3r")
        foreign = self.row(
            7, position={**self.POINT, "image": "https://h/iiif/3/other"}, folio="1r"
        )
        nowhere = self.row(8, position={"shape": "none"})
        shown = self.listed()
        found = {
            n: (shown[str(r.id)]["page"], shown[str(r.id)]["page_by"])
            for n, r in (
                ("image", by_image),
                ("folio", by_folio),
                ("foreign", foreign),
                ("none", nowhere),
            )
        }
        self.assertEqual(
            found,
            {
                "image": ("https://h/canvas/2", "image"),
                "folio": ("https://h/canvas/3", "folio"),
                "foreign": ("https://h/canvas/1", "folio"),
                "none": (None, None),
            },
        )

    def test_a_row_of_frames_carries_the_page_of_each_frame(self):
        rect = {**self.POINT, "shape": "rect", "w": 5, "h": 6}
        frames = self.row(
            9,
            position={
                "frames": [
                    {**rect, "image": "https://h/iiif/3/p3"},
                    {**rect, "image": "https://h/iiif/3/other"},
                    {**rect, "image": "https://h/iiif/3/p1"},
                ]
            },
        )
        single = self.row(10, position=self.POINT)
        shown = self.listed()
        self.assertEqual(
            (shown[str(frames.id)]["page"], shown[str(frames.id)]["page_by"]),
            ("https://h/canvas/3", "image"),
        )
        self.assertEqual(
            shown[str(frames.id)]["frame_pages"],
            ["https://h/canvas/3", None, "https://h/canvas/1"],
        )
        self.assertEqual(shown[str(single.id)]["frame_pages"], ["https://h/canvas/2"])

    def test_a_row_says_how_many_positions_it_holds_and_on_which_pages(self):
        rect = {**self.POINT, "shape": "rect", "w": 5, "h": 6}
        several = self.row(
            9,
            position={
                "frames": [
                    {**self.POINT, "image": "https://h/iiif/3/p3"},
                    {**rect, "image": "https://h/iiif/3/p3"},
                    {**rect, "image": "https://h/iiif/3/other"},
                    {**rect, "image": "https://h/iiif/3/p1"},
                ]
            },
        )
        single = self.row(10, position=self.POINT)
        none = self.row(11, position={"shape": "none"})
        empty = self.row(12)
        shown = self.listed()
        found = {
            n: (shown[str(r.id)]["positions"], shown[str(r.id)]["position_pages"])
            for n, r in (
                ("several", several),
                ("single", single),
                ("none", none),
                ("empty", empty),
            )
        }
        self.assertEqual(
            found,
            {
                "several": (4, ["f3r", "f1r"]),
                "single": (1, ["f2r"]),
                "none": (0, []),
                "empty": (0, []),
            },
        )

    def test_positions_of_any_row_are_placed_through_the_route_and_come_back(self):
        value = {
            "frames": [self.POINT, {**self.POINT, "shape": "rect", "w": 5, "h": 6}]
        }
        response = self.post(
            {"items": [{"row": str(self.rows[0].id), "position": value}]}
        )
        self.assertEqual(response.status_code, 200)
        (row,) = response.json()["rows"]
        self.assertEqual(row["cells"]["position"]["value"], value)
        self.assertEqual(row["positions"], 2)
        self.assertEqual(row["position_pages"], ["f2r"])
        bad = self.post(
            {"items": [{"row": str(self.rows[0].id), "position": {"frames": []}}]}
        )
        self.assertEqual(bad.status_code, 400)

    def test_a_placed_row_keeps_the_page_of_its_image_in_every_spelling(self):
        for n, image in enumerate(
            (
                self.SERVICE,
                self.SERVICE + "/info.json",
                self.SERVICE + "/full/max/0/default.jpg",
            )
        ):
            with self.subTest(image=image):
                row = self.row(30 + n)
                (placed,) = self.post(
                    {
                        "items": [
                            {
                                "row": str(row.id),
                                "position": {**self.POINT, "image": image},
                            }
                        ]
                    }
                ).json()["rows"]
                self.assertEqual(
                    (placed["page"], placed["page_by"]),
                    ("https://h/canvas/2", "image"),
                )

    def test_a_row_listing_without_position_or_folio_reads_no_manifest(self):
        with mock.patch.object(geometry, "document_canvases") as read:
            self.client.get(self.name("rows", self.run))
        read.assert_not_called()

    def test_confirming_a_position_whose_image_is_not_the_documents_is_a_400(self):
        far = self.row(7, position={**self.POINT, "image": "https://h/iiif/3/other"})
        response = self.post({"items": [{"row": str(far.id), "confirm": True}]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "zone_not_in_document")
        self.assertEqual(self.listed()[str(far.id)]["placement"], "to_check")

    def test_a_stored_analysis_sits_on_the_page_of_its_zone(self):
        stored = self.row(7, folio="1r")
        analysis = uuid.uuid4()
        AnalysisRow.objects.filter(pk=stored.pk).update(analysis_id=analysis)
        centre = {**self.POINT, "image": self.SERVICE + "/"}
        with mock.patch.object(
            placement, "stored_zones", return_value={str(analysis): centre}
        ):
            shown = self.listed()[str(stored.id)]
        self.assertEqual(
            (shown["page"], shown["page_by"]), ("https://h/canvas/2", "image")
        )

    def test_a_stored_analysis_without_a_readable_zone_keeps_the_page_of_its_folio(
        self,
    ):
        stored = self.row(7, folio="1r")
        analysis = uuid.uuid4()
        AnalysisRow.objects.filter(pk=stored.pk).update(analysis_id=analysis)
        with mock.patch.object(
            placement, "stored_zones", return_value={str(analysis): None}
        ):
            shown = self.listed()[str(stored.id)]
        self.assertEqual(
            (shown["page"], shown["page_by"]), ("https://h/canvas/1", "folio")
        )

    def test_a_zone_on_an_image_outside_the_document_is_not_checked(self):
        far = {
            **self.POINT,
            "image": "https://h/iiif/3/other",
            "shape": "rect",
            "w": 30,
            "h": 40,
        }
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            options={
                "component_zones": [
                    {"label": "Initial", "folio": "2r", "position": far}
                ]
            }
        )
        response = self.post({"items": [], "zones": {"2r|initial": True}})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "zone_not_in_document")
        self.run.refresh_from_db()
        self.assertFalse(self.run.options.get("confirmed_zones"))
        back = self.post({"items": [], "zones": {"2r|initial": False}})
        self.assertEqual(back.status_code, 200)

    def test_a_placed_position_refreshes_the_component_notices(self):
        with mock.patch.object(
            batch_rows, "refresh_notices", wraps=batch_rows.refresh_notices
        ) as refresh:
            self.post(
                {"items": [{"row": str(self.rows[0].id), "position": self.POINT}]}
            )
            self.assertEqual(refresh.call_count, 1)
            first = self.row(7, position=self.POINT)
            self.post({"items": [{"row": str(first.id), "confirm": True}]})
            self.assertEqual(refresh.call_count, 2)
            self.post({"items": [{"row": str(first.id), "point": "P1"}]})
            self.assertEqual(refresh.call_count, 2)

    def zoned_run(self):
        zone = {**self.POINT, "shape": "rect", "w": 30, "h": 40}
        MeasurementRun.objects.filter(pk=self.run.pk).update(
            options={
                "component_zones": [
                    {"label": "Initial", "folio": "2r", "position": zone}
                ]
            }
        )
        return zone

    def test_a_component_zone_is_checked_with_the_page_and_taken_back(self):
        zone = self.zoned_run()
        answer = self.post({"items": [], "zones": {"2r|initial": True}})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["confirmed_zones"], ["2r|initial"])
        self.run.refresh_from_db()
        self.assertEqual(self.run.options["confirmed_zones"], {"2r|initial": zone})
        back = self.post({"items": [], "zones": {"2r|initial": False}})
        self.assertEqual(back.json()["confirmed_zones"], [])

    def test_the_zones_and_the_rows_are_checked_in_one_call(self):
        self.zoned_run()
        first = self.row(7, position=self.POINT)
        answer = self.post(
            {
                "items": [{"row": str(first.id), "confirm": True}],
                "zones": {"2r|initial": True},
            }
        ).json()
        self.assertEqual(answer["rows"][0]["placement"], "placed")
        self.assertEqual(answer["confirmed_zones"], ["2r|initial"])

    def test_a_zone_the_export_does_not_hold_or_a_malformed_choice_is_a_400(self):
        self.zoned_run()
        for zones in ({"9z|nothing": True}, {"2r|initial": "yes"}, ["2r|initial"]):
            with self.subTest(zones=zones):
                self.assertEqual(
                    self.post({"items": [], "zones": zones}).status_code, 400
                )
        self.assertEqual(self.post({"items": []}).status_code, 400)

    def test_the_row_listing_carries_each_placement_state(self):
        exported = self.row(5, position={**self.POINT, "x": 1})
        decided = self.row(6, position={"shape": "none"})
        self.post({"items": [{"row": str(self.rows[0].id), "position": self.POINT}]})
        shown = {
            r["id"]: r["placement"]
            for r in self.client.get(self.name("rows", self.run)).json()["rows"]
        }
        self.assertEqual(shown[str(self.rows[0].id)], "placed")
        self.assertEqual(shown[str(self.rows[1].id)], "to_place")
        self.assertEqual(shown[str(exported.id)], "to_check")
        self.assertEqual(shown[str(decided.id)], "none")

    def test_the_stored_zones_are_read_once_for_the_listing(self):
        with mock.patch.object(
            placement, "stored_zones", wraps=placement.stored_zones
        ) as read:
            self.client.get(self.name("rows", self.run))
        self.assertEqual(read.call_count, 1)

    def test_confirming_the_page_is_one_call(self):
        first = self.row(7, position=self.POINT)
        second = self.row(8, position={**self.POINT, "x": 50})
        response = self.post(
            {"items": [{"row": str(r.id), "confirm": True} for r in (first, second)]}
        )
        self.assertEqual(
            [r["placement"] for r in response.json()["rows"]], ["placed", "placed"]
        )

    def test_an_image_outside_the_document_is_a_400_with_its_sentence(self):
        response = self.post(
            {
                "items": [
                    {
                        "row": str(self.rows[0].id),
                        "position": {**self.POINT, "image": "https://h/iiif/3/other"},
                    }
                ]
            }
        )
        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertEqual(body["error"], "zone_not_in_document")
        self.assertTrue(body["message"])

    def test_a_written_row_and_a_run_not_editable_are_409_busy(self):
        AnalysisRow.objects.filter(pk=self.rows[0].pk).update(state="written")
        item = {"items": [{"row": str(self.rows[0].id), "position": self.POINT}]}
        self.assertEqual(self.post(item).status_code, 409)
        self.assertEqual(self.post(item).json()["error"], "busy")
        written = self.make_batch(state="written")
        self.assertEqual(self.post(item, written).status_code, 409)

    def test_a_gone_row_is_a_bodyless_404(self):
        response = self.post(
            {"items": [{"row": str(uuid.uuid4()), "position": self.POINT}]}
        )
        self.assertEqual((response.status_code, response.content), (404, b""))

    def test_a_malformed_call_is_a_400(self):
        for body in (
            {},
            {"items": []},
            {"items": "x"},
            {"items": [{"row": str(self.rows[0].id)}]},
            {"items": [{"row": str(self.rows[0].id), "position": {"shape": "circle"}}]},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.post(body).status_code, 400)
        self.assertEqual(
            self.client.post(
                self.name("placements", self.run), "[", content_type="application/json"
            ).status_code,
            400,
        )

    def test_the_sql_count_does_not_grow_with_the_items(self):
        made = [self.row(20 + n) for n in range(50)]
        self.post({"items": [{"row": str(made[0].id), "position": self.POINT}]})
        counts = []
        for count in (5, 50):
            items = [{"row": str(r.id), "position": self.POINT} for r in made[:count]]
            with CaptureQueriesContext(connection) as queries:
                response = self.post({"items": items})
            self.assertEqual(response.status_code, 200)
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])


class IsolatedImageTests(ApiCase):
    """An image that forms no group is a view of the measurement its name codes, or an analysis of its own."""

    def image(self, run, name, size=1, **extra):
        return MeasurementItem.objects.create(
            **extra,
            run=run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex * 2,
            size=size,
            nature="image",
            state="prepared",
            touched_at=timezone.now(),
        )

    def campaign(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.measure(run, "X3_f12v.mca")
        near = self.image(run, "X3_f12v_loupe.jpg")
        far = self.image(run, "X9_f12v_loupe.jpg")
        batch_rows.build_rows(run)
        return run, near, far

    def decide(self, run, items, action):
        return self.send(
            "post",
            self.name("file-decisions", run),
            {"items": [str(i.id) for i in items], "action": action},
        )

    def kind_of(self, item):
        item.refresh_from_db()
        return item.row.kind

    def shown(self, run):
        return {
            f["id"]: f
            for f in self.send("get", self.name("files", run)).json()["files"]
        }

    def test_the_run_exposes_the_isolated_images_their_targets_and_the_choices(self):
        run, near, far = self.campaign()
        options = self.send("get", self.name("run", run)).json()["run"]["options"]
        self.assertEqual(
            sorted(options["ungrouped_images"]), sorted([str(near.id), str(far.id)])
        )
        self.assertEqual(
            options["image_targets"], {str(near.id): "X3", str(far.id): None}
        )

    def test_a_file_says_whether_it_is_a_view_or_an_analysis_of_its_own(self):
        run, near, far = self.campaign()
        shown = self.shown(run)
        self.assertEqual(
            shown[str(near.id)]["closeup"], {"mode": "attach", "target": "X3"}
        )
        self.assertEqual(shown[str(far.id)]["closeup"], {"mode": "own", "target": None})

    def test_a_file_that_is_no_isolated_image_has_no_closeup(self):
        run, _, _ = self.campaign()
        measure = next(f for f in self.shown(run).values() if f["nature"] == "measure")
        self.assertIsNone(measure["closeup"])

    def test_own_makes_the_image_an_analysis_of_its_own_and_attach_takes_it_back(self):
        run, near, _ = self.campaign()
        answer = self.decide(run, [near], "own")
        self.assertEqual((answer.status_code, answer.json()["changed"]), (200, 1))
        self.assertEqual(self.kind_of(near), "imaging")
        run.refresh_from_db()
        self.assertEqual(run.options["image_choices"], {str(near.id): "own"})
        answer = self.decide(run, [near], "attach")
        self.assertEqual((answer.status_code, answer.json()["changed"]), (200, 1))
        self.assertEqual(self.kind_of(near), "point")
        self.assertEqual(self.shown(run)[str(near.id)]["closeup"]["mode"], "attach")

    def test_the_choice_survives_a_rebuild(self):
        run, near, _ = self.campaign()
        self.decide(run, [near], "own")
        batch_rows.build_rows(run)
        self.assertEqual(self.kind_of(near), "imaging")

    def test_attach_to_an_image_whose_name_codes_no_measurement_is_refused(self):
        run, _, far = self.campaign()
        answer = self.decide(run, [far], "attach")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["changed"], 0)
        (skipped,) = answer.json()["skipped"]
        self.assertEqual(
            (skipped["id"], skipped["reason"]), (str(far.id), "closeup_no_row")
        )
        self.assertTrue(skipped["label"])
        self.assertEqual(self.kind_of(far), "imaging")

    def test_attach_to_an_image_the_card_does_not_take_is_refused_with_its_reason(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.measure(run, "X3_f12v.mca")
        tif = self.image(run, "X3_f12v_loupe.tif")
        big = self.image(run, "X3_f12v_wide.jpg", size=11 * 1024 * 1024)
        batch_rows.build_rows(run)
        answer = self.decide(run, [tif, big], "attach")
        reasons = {s["id"]: s["reason"] for s in answer.json()["skipped"]}
        self.assertEqual(
            reasons,
            {str(tif.id): "closeup_format", str(big.id): "closeup_too_large"},
        )
        self.assertEqual(answer.json()["changed"], 0)

    def refused_run(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.measure(run, "X3_f12v.mca")
        tif = self.image(run, "X3_f12v_loupe.tif")
        wide = self.image(run, "Lone_view.jpg", size=11 * 1024 * 1024)
        fine = self.image(run, "Lone_other.jpg")
        batch_rows.build_rows(run)
        return run, tif, wide, fine

    def test_an_isolated_photo_the_card_refuses_is_set_aside_with_the_reason_and_has_no_row(
        self,
    ):
        run, tif, wide, fine = self.refused_run()
        shown = self.shown(run)
        for item, code in ((tif, "closeup_format"), (wide, "closeup_too_large")):
            found = shown[str(item.id)]
            self.assertEqual(
                (found["decision"], found["cause"]["code"], found["row"]),
                ("aside", code, None),
            )
            self.assertTrue(found["cause"]["label"])
        self.assertNotEqual(shown[str(fine.id)]["decision"], "aside")
        self.assertEqual(
            sorted(
                r.cells["code"]["value"] for r in AnalysisRow.objects.filter(run=run)
            ),
            ["Lone_other", "X3"],
        )
        listed = self.send("get", self.name("files", run) + "?aside=1").json()
        self.assertEqual(
            {f["name"] for f in listed["files"]},
            {"X3_f12v_loupe.tif", "Lone_view.jpg"},
        )

    def test_the_reason_goes_when_the_card_takes_the_photo_again(self):
        run, tif, _, _ = self.refused_run()
        with mock.patch.object(
            closeups,
            "limits",
            return_value=closeups.Limits((".tif", ".jpg"), None, None),
        ):
            batch_rows.build_rows(run)
        tif.refresh_from_db()
        self.assertEqual(tif.cause, "")
        self.assertIsNotNone(tif.row_id)

    def test_attach_beyond_the_count_the_card_takes_is_refused(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.measure(run, "X3_f12v.mca")
        first = self.image(run, "X3_f12v_a.jpg")
        second = self.image(run, "X3_f12v_b.jpg")
        batch_rows.build_rows(run)
        self.decide(run, [first, second], "own")
        with mock.patch.object(
            closeups, "limits", return_value=closeups.Limits((".jpg",), None, 1)
        ):
            answer = self.decide(run, [first, second], "attach")
        self.assertEqual(answer.json()["changed"], 1)
        (skipped,) = answer.json()["skipped"]
        self.assertEqual(skipped["reason"], "closeup_too_many")

    def test_own_for_a_photo_the_card_refuses_is_refused_with_the_cards_reason(self):
        run = self.make_batch(state="review", **CAMPAIGN)
        self.measure(run, "X3_f12v.mca")
        tif = self.image(run, "X3_f12v_loupe.tif")
        bmp = self.image(run, "X3_f12v_other.bmp")
        batch_rows.build_rows(run)
        answer = self.decide(run, [tif, bmp], "own")
        (skipped,) = answer.json()["skipped"]
        self.assertEqual(
            (skipped["id"], skipped["reason"]), (str(tif.id), "closeup_format")
        )
        self.assertEqual(answer.json()["changed"], 1)
        self.assertEqual(self.kind_of(bmp), "imaging")

    def test_an_image_in_a_written_row_is_refused(self):
        run, near, _ = self.campaign()
        near.refresh_from_db()
        AnalysisRow.objects.filter(pk=near.row_id).update(state="written")
        answer = self.decide(run, [near], "own")
        (skipped,) = answer.json()["skipped"]
        self.assertEqual(skipped["reason"], "closeup_written")
        self.assertEqual(answer.json()["changed"], 0)

    def test_a_file_that_is_not_an_isolated_image_is_refused(self):
        run, _, _ = self.campaign()
        measure = MeasurementItem.objects.get(run=run, nature="measure")
        answer = self.decide(run, [measure], "own")
        (skipped,) = answer.json()["skipped"]
        self.assertEqual(skipped["reason"], "closeup_not_isolated")

    def test_a_decision_rebuilds_once_and_a_refusal_rebuilds_nothing(self):
        run, near, far = self.campaign()
        with mock.patch.object(
            batch_rows, "build_rows", wraps=batch_rows.build_rows
        ) as build:
            self.decide(run, [near], "own")
            self.assertEqual(build.call_count, 1)
            self.decide(run, [far], "attach")
            self.assertEqual(build.call_count, 1)

    def test_a_file_of_another_run_is_a_bodyless_404(self):
        run, near, _ = self.campaign()
        other = self.make_batch(state="review", **CAMPAIGN)
        answer = self.decide(other, [near], "own")
        self.assertEqual(answer.status_code, 404)
        self.assertEqual(answer.content, b"")

    def test_a_run_outside_review_is_busy(self):
        run, near, _ = self.campaign()
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        self.assertEqual(self.decide(run, [near], "own").status_code, 409)


class WorkbookRouteTests(ApiCase):
    XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    def get(self, run):
        return self.client.get(self.name("workbook", run))

    def test_a_collecting_or_review_run_gets_its_workbook(self):
        for state in ("collecting", "review"):
            run = self.make_batch(state=state, **CAMPAIGN)
            answer = self.get(run)
            self.assertEqual(answer.status_code, 200, state)
            self.assertEqual(answer["Content-Type"], self.XLSX)
            self.assertEqual(
                answer["Content-Disposition"],
                f'attachment; filename="campaign-{run.id}.xlsx"',
            )
            self.assertTrue(answer.content.startswith(b"PK"))

    def test_the_workbook_is_private_and_never_stored(self):
        answer = self.get(self.make_batch(**CAMPAIGN))
        self.assertIn("private", answer["Cache-Control"])
        self.assertIn("no-store", answer["Cache-Control"])
        self.assertNotIn("Content-Encoding", answer)

    def test_the_workbook_lists_the_files_of_the_rows(self):
        run = self.reviewed()
        answer = self.get(run)
        sheet = load_workbook(io.BytesIO(answer.content)).worksheets[0]
        names = [c.value for c in sheet["B"]][1:]
        self.assertEqual(sorted(names), ["X3_f12v.mca", "X4_f12v.mca"])

    def test_the_workbook_is_busy_in_any_other_state(self):
        for state in ("preparing", "writing", "written", "undoing"):
            run = self.make_batch(state=state, **CAMPAIGN)
            answer = self.get(run)
            self.assertEqual(
                (answer.status_code, answer.json()["error"]), (409, "busy"), state
            )

    def test_the_workbook_of_another_user_is_a_bodyless_404(self):
        run = self.make_batch(**CAMPAIGN)
        other = User.objects.create_user("workbook_other", password="x")
        other.groups.add(Group.objects.get(name="Resource Editor"))
        self.client.force_login(other)
        answer = self.get(run)
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_the_workbook_of_a_measurement_run_is_a_bodyless_404(self):
        run = self.make_run(kind="files")
        answer = self.get(run)
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_the_workbook_is_written_in_the_language_of_the_run(self):
        run = self.make_batch(**CAMPAIGN)
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        sheet = load_workbook(io.BytesIO(self.get(run).content)).worksheets[0]
        self.assertIn("Prélèvement", [c.value for c in sheet[1]])


class UploadQueryCountTests(ApiCase):
    def queries_for(self, count):
        run = self.make_batch()
        files = [
            SimpleUploadedFile(f"S{n}_f1v_X{n:02d}.mca", f"spectrum {n}".encode())
            for n in range(count)
        ]
        with CaptureQueriesContext(connection) as queries:
            answer = self.post_files(run, files)
        self.assertEqual(len(answer.json()["accepted"]), count)
        return len(queries)

    def test_the_queries_of_a_deposit_do_not_grow_with_its_files(self):
        self.queries_for(1)
        small, large = self.queries_for(2), self.queries_for(20)
        self.assertEqual(small, large)

    def test_a_pdf_dropped_twice_is_listed_once(self):
        run = self.make_batch()
        for _ in range(2):
            self.post_files(run, SimpleUploadedFile("thing.pdf", b"%PDF-1.4"))
        self.assertEqual(self.client.get(self.name("files", run)).json()["total"], 1)
        run.refresh_from_db()
        self.assertEqual(run.options["set_aside"], ["thing.pdf"])
