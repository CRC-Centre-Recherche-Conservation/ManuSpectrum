import io
import json
import uuid
from datetime import timedelta
from unittest import mock

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth.models import User
from django.core.cache import cache, caches
from django.core.exceptions import PermissionDenied
from django.test import override_settings
from django.utils import timezone

from arches.app.models.models import NodeGroup, ResourceInstance
from arches.app.utils.permission_backend import assign_perm, remove_perm

from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS, XY_PRESETS
from manuspectrum.measurement_files import (
    catalogue,
    intake,
    matching,
    prepare,
    staging,
    writer,
)
from manuspectrum.models import MeasurementItem, MeasurementNameCode, MeasurementRun
from manuspectrum.tasks import measurement_prepare_task
from tests import matching_fixtures
from tests import test_measurement_catalogue as base
from tests.explorer_fixtures import DRAFT
from tests.measurement_fixtures import FIXTURES, elio_mca
from tests.test_measurement_mzxml import (
    document as mzxml_document,
    peaks as mzxml_peaks,
)

CONTRACT = FIXTURES / "contract"


def technique_item(preset):
    return next(i for i, p in TECHNIQUE_PRESETS.items() if p == preset)


def counts(seed=0, n=60):
    return [(i * 7 + seed) % 97 + 1 for i in range(n)]


ELIO = elio_mca(counts())
ELIO_NO_CAL = elio_mca(counts(3), calibration=((0, "0"), (0, "0")))
OPUS = (FIXTURES / "indores_albi" / "IR1_parchment.0").read_bytes()
WDF = b"WDF1" + bytes(64)
MZXML_TWO_GRIDS = mzxml_document(
    mzxml_peaks([100.5, 101.25], [1.0, 2.5]), mzxml_peaks([100.5, 102.0], [1.0, 2.5])
)


class PrepareCase(base.CatalogueCase):
    """Catalogue of ``CatalogueCase`` plus analyses on ``f. 1r`` named by technique and number."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.tile_values(
            cls.document,
            "document",
            value_of_identifier=cls.string_value("AB 12"),
            type_of_identifier=cls.reference_value(
                "https://example.org/shelfmark", "Shelfmark"
            ),
        )
        cls.targets = {}
        for key, name, preset in (
            ("xrf7", "X 7", "xrf"),
            ("xrf8", "X 8", "xrf"),
            ("xrf9", "X 9", "xrf"),
            ("xrf10", "X 10", "xrf"),
            ("xrf11", "X 11", "xrf"),
            ("ir3", "IR 3", "ftir"),
            ("f2", "F 2", "fors"),
            ("r5", "R 5", "raman"),
            ("blank", "R 6", None),
        ):
            analysis = cls.new_resource("analysis", name)
            cls.tile(analysis, "component_observed", cls.refs(cls.comp1))
            if preset:
                cls.tile(
                    analysis, "analysis_technique_used", [cls.technique_entry(preset)]
                )
            cls.targets[key] = analysis

    @staticmethod
    def technique_entry(preset):
        item = technique_item(preset)
        return {
            "uri": f"https://example.org/{preset}",
            "list_id": str(uuid.uuid4()),
            "labels": [
                {
                    "id": str(uuid.uuid4()),
                    "value": preset,
                    "language_id": "en",
                    "list_item_id": item,
                    "valuetype_id": "prefLabel",
                }
            ],
        }

    def setUp(self):
        super().setUp()
        patched = matching_fixtures.patches()
        self.addCleanup(matching_fixtures.stop, patched)
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.document.pk,
            language="en",
            state="preparing",
        )

    def upload(self, name, data, relative_dir=""):
        """Add a file the way intake does, which needs the run ``collecting``; the run goes back to its state."""
        state = self.run.state
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="collecting")
        self.run.refresh_from_db()
        try:
            item = intake.accept_upload(self.run, name, relative_dir, io.BytesIO(data))
        finally:
            MeasurementRun.objects.filter(pk=self.run.pk).update(state=state)
            self.run.refresh_from_db()
        self.assertIsInstance(item, MeasurementItem, item)
        return item

    def prepare_all(self):
        while prepare.prepare_run(self.run):
            pass
        self.run.refresh_from_db()

    def item(self, item):
        item.refresh_from_db()
        return item

    def target(self, key):
        return str(self.targets[key].pk)

    def config(self, preset):
        return uuid.UUID(XY_PRESETS[preset]["config_id"])


class ConversionTests(PrepareCase):
    def test_a_converted_file_is_ready_on_the_technique_display(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(self.run.state, "review")
        self.assertEqual(
            (item.outcome, item.detected_format, item.content_preset, item.state),
            ("csv", "elio_mca", "xrf", "prepared"),
        )
        self.assertEqual(str(item.proposed_analysis_id), self.target("xrf7"))
        self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertEqual(item.display_config_id, self.config("xrf"))
        self.assertEqual(item.display_source, "technique")
        self.assertIn("tube_voltage", {f["key"] for f in item.facts})
        self.assertTrue(item.tokens)
        csv = staging.read(self.run.id, f"{item.id}-converted.csv").decode()
        self.assertTrue(csv.startswith("channel") or csv.startswith("energy"))
        description = json.loads(
            staging.read(self.run.id, f"{item.id}-description.json")
        )
        self.assertEqual(set(description), {"en", "fr"})

    def test_a_location_note_with_a_superscript_digit_still_reaches_the_review(self):
        item = self.upload("X7_f1r.mca", ELIO, relative_dir="zone ²/point ①")
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(self.run.state, "review")
        self.assertEqual((item.state, item.error), ("prepared", ""))
        self.assertEqual(str(item.proposed_analysis_id), self.target("xrf7"))

    def test_a_file_without_calibration_gets_the_channel_display(self):
        item = self.upload("X8_f1r.mca", ELIO_NO_CAL)
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(item.content_preset, "xrf_channel")
        self.assertEqual(item.display_config_id, self.config("xrf_channel"))
        self.assertEqual(item.display_source, "converter")
        self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertIn("no_calibration", item.warnings)

    def test_opus_reflectance_on_an_absorbance_technique_is_content_vs_display(self):
        item = self.upload("IR3_f1r.0", OPUS)
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(item.content_preset, "ftir_reflection")
        self.assertEqual(str(item.proposed_analysis_id), self.target("ir3"))
        self.assertEqual((item.decision, item.cause), ("pending", "content_vs_display"))
        self.assertEqual(item.display_config_id, self.config("ftir"))

    def test_a_format_on_the_wrong_technique_is_format_vs_technique(self):
        item = self.upload("F2_f1r.0", OPUS)
        self.prepare_all()
        item = self.item(item)
        self.assertIsNone(item.proposed_analysis_id)
        self.assertEqual(
            (item.decision, item.cause), ("pending", "format_vs_technique")
        )

    def test_a_pdf_is_not_a_measure(self):
        item = self.upload("notes.pdf", b"%PDF-1.4\n%binary \xff\xfe\x00 stream")
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(
            (item.outcome, item.decision, item.cause),
            ("not_measure", "aside", "not_measure"),
        )

    def test_an_unreadable_known_format_waits_for_a_choice(self):
        item = self.upload("X7_f1r.mca", elio_mca([1]))
        self.prepare_all()
        item = self.item(item)
        self.assertEqual((item.outcome, item.reason), ("unreadable", "too_few_points"))
        self.assertEqual((item.decision, item.cause), ("pending", "unreadable_raw"))
        self.assertEqual(item.display_source, "none")

    def test_a_csv_over_the_viewer_limit_keeps_the_raw_only(self):
        item = self.upload("X7_f1r.mca", ELIO)
        with override_settings(SPECTRUM_PREVIEW_MAX_BYTES=10):
            self.prepare_all()
        item = self.item(item)
        self.assertEqual((item.outcome, item.reason), ("raw_only", "too_large"))
        self.assertEqual((item.decision, item.cause), ("pending", "too_large"))

    def test_a_stored_raw_is_converted_from_its_file_and_keeps_its_analysis(self):
        analysis = self.targets["xrf11"]
        file_id = self.stored_file(analysis, "stored.mca", ELIO)
        item = MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name="stored.mca",
            sha256="d" * 64,
            size=len(ELIO),
            source_file_id=file_id,
            source_analysis_id=analysis.pk,
        )
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(item.outcome, "csv")
        self.assertEqual(item.proposed_analysis_id, analysis.pk)
        self.assertEqual((item.decision, item.cause), ("ready", ""))

    def test_a_stored_raw_of_a_hidden_analysis_is_not_read_and_is_missing(self):
        analysis = self.targets["xrf11"]
        file_id = self.stored_file(analysis, "stored.mca", ELIO)
        item = MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name="stored.mca",
            sha256="d" * 64,
            size=len(ELIO),
            source_file_id=file_id,
            source_analysis_id=analysis.pk,
        )
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, analysis)
        with mock.patch.object(prepare, "_load_bytes") as read:
            self.prepare_all()
        read.assert_not_called()
        item = self.item(item)
        self.assertEqual((item.state, item.error), ("failed", "missing"))
        self.assertNotIn(item.error, writer.WRITE_ERRORS)
        self.assertEqual(item.source_name, "stored.mca")
        self.assertEqual(self.run.state, "review")

    def test_a_stored_raw_of_another_family_is_format_vs_technique(self):
        analysis = self.targets["f2"]
        file_id = self.stored_file(analysis, "stored.0", OPUS)
        item = MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name="stored.0",
            sha256="e" * 64,
            size=len(OPUS),
            source_file_id=file_id,
            source_analysis_id=analysis.pk,
        )
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(
            (item.decision, item.cause), ("pending", "format_vs_technique")
        )
        self.assertEqual(item.proposed_analysis_id, analysis.pk)

    def test_a_stored_raw_that_cannot_be_read_fails_as_missing(self):
        item = MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name="gone.mca",
            sha256="f" * 64,
            size=1,
            source_file_id=uuid.uuid4(),
            source_analysis_id=self.targets["xrf7"].pk,
        )
        self.prepare_all()
        item = self.item(item)
        self.assertEqual((item.state, item.error), ("failed", "missing"))
        self.assertEqual(self.run.state, "review")

    def test_a_shelfmark_of_another_document_is_set_for_a_choice(self):
        mine = self.upload("AB12_X7_f1r.mca", ELIO)
        other = self.upload("AB13_X7_f1r.mca", ELIO_NO_CAL)
        self.prepare_all()
        self.assertEqual(self.item(mine).proposed_analysis_id, self.targets["xrf7"].pk)
        other = self.item(other)
        self.assertEqual((other.decision, other.cause), ("pending", "other_shelfmark"))

    def test_the_shelfmark_is_the_identifier_typed_as_one(self):
        self.assertEqual(
            prepare.document_shelfmark(self.document.pk, self.editor, "en"), "AB 12"
        )


class RawOnlyTests(PrepareCase):
    def test_a_file_the_reader_gives_no_series_for_is_kept_raw_only(self):
        item = self.upload("X7_f1r.mzxml", MZXML_TWO_GRIDS)
        self.prepare_all()
        item = self.item(item)
        self.assertEqual((item.outcome, item.reason), ("raw_only", "no_series"))
        self.assertIn("grids_differ", item.warnings)
        self.assertEqual(str(item.proposed_analysis_id), self.target("xrf7"))
        self.assertEqual(item.display_source, "none")

    def test_a_stored_raw_without_series_has_nothing_to_write_and_is_set_aside(self):
        analysis = self.targets["xrf11"]
        file_id = self.stored_file(analysis, "stored.mzxml", MZXML_TWO_GRIDS)
        item = MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name="stored.mzxml",
            sha256="a" * 64,
            size=len(MZXML_TWO_GRIDS),
            source_file_id=file_id,
            source_analysis_id=analysis.pk,
        )
        self.prepare_all()
        item = self.item(item)
        self.assertEqual((item.outcome, item.reason), ("raw_only", "no_series"))
        self.assertEqual(item.decision, "aside")


class FinishRunTests(PrepareCase):
    def test_finishing_reads_the_catalogue_itself_and_opens_the_review(self):
        prepare.finish_run(self.run)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "review")

    def test_finishing_leaves_a_run_that_is_not_preparing_alone(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        prepare.finish_run(self.run)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "writing")

    def test_finishing_waits_while_an_item_is_still_queued(self):
        self.upload("X7_f1r.mca", ELIO)
        prepare.finish_run(self.run)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "preparing")


class ShelfmarkTests(PrepareCase):
    def test_a_model_without_the_identifier_role_has_no_shelfmark(self):
        base.Node.objects.filter(
            pk=self.nodes[("document", "value_of_identifier")].pk
        ).update(alias="value_of_identifier_gone")
        cache.clear()
        self.assertEqual(
            prepare.document_shelfmark(self.document.pk, self.editor, "en"), ""
        )


class DatabaseCauseTests(PrepareCase):
    def test_the_same_bytes_on_the_target_analysis_are_in_database(self):
        self.stored_file(self.targets["xrf9"], "old.mca", ELIO)
        item = self.upload("X9_f1r.mca", ELIO)
        self.prepare_all()
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("aside", "in_database"))

    def test_the_source_hash_of_a_converted_csv_is_in_database(self):
        item = self.upload("X9_f1r.mca", ELIO)
        csv = self.stored_file(self.targets["xrf9"], "other.csv", b"x,y\n")
        node = self.nodes[("analysis", "measurement_point_data")]
        tile = base.TileModel.objects.get(
            resourceinstance=self.targets["xrf9"], nodegroup_id=node.nodegroup_id
        )
        entries = tile.data[str(node.nodeid)]
        for entry in entries:
            if entry["file_id"] == csv:
                entry["msSourceSha256"] = item.sha256
        base.TileModel.objects.filter(pk=tile.pk).update(data=tile.data)
        self.prepare_all()
        self.assertEqual(self.item(item).cause, "in_database")

    def test_a_file_of_the_same_format_already_on_the_analysis_is_already_provided(
        self,
    ):
        self.stored_file(self.targets["xrf9"], "old.MCA", elio_mca(counts(5)))
        item = self.upload("X9_f1r.mca", elio_mca(counts(9)))
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(item.proposed_analysis_id, self.targets["xrf9"].pk)
        self.assertEqual((item.decision, item.cause), ("pending", "already_provided"))

    def test_several_uploads_on_one_analysis_are_the_same_target(self):
        first = self.upload("X10_f1r.mca", elio_mca(counts(1)))
        second = self.upload("X10_f1r_bis.mca", elio_mca(counts(2)))
        self.prepare_all()
        for item in (self.item(first), self.item(second)):
            self.assertEqual(item.proposed_analysis_id, self.targets["xrf10"].pk)
            self.assertEqual((item.decision, item.cause), ("pending", "same_target"))


class LabCsvTests(PrepareCase):
    def test_a_lab_csv_beside_a_convertible_raw_is_set_aside(self):
        raw = self.upload("X7_f1r.mca", ELIO)
        csv = self.upload("X7_f1r.csv", (CONTRACT / "xrf.csv").read_bytes())
        self.prepare_all()
        csv, raw = self.item(csv), self.item(raw)
        self.assertEqual((csv.decision, csv.cause), ("aside", "lab_csv_set_aside"))
        self.assertEqual(csv.paired_item_id, raw.id)
        self.assertEqual((raw.decision, raw.cause), ("ready", ""))

    def test_an_opus_twin_named_with_the_full_raw_name_is_set_aside(self):
        raw = self.upload("IR3_f1r.0", OPUS)
        csv = self.upload(
            "IR3_f1r.0.csv", (CONTRACT / "ftir_reflection.csv").read_bytes()
        )
        self.prepare_all()
        self.assertEqual(self.item(csv).cause, "lab_csv_set_aside")

    def test_a_csv_in_another_folder_is_not_a_twin(self):
        self.upload("X7_f1r.mca", ELIO)
        csv = self.upload("X7_f1r.csv", (CONTRACT / "xrf.csv").read_bytes(), "other")
        self.prepare_all()
        self.assertNotEqual(self.item(csv).cause, "lab_csv_set_aside")

    def test_a_lone_csv_that_holds_the_contract_is_ready(self):
        item = self.upload("F2_f1r.csv", (CONTRACT / "fors.csv").read_bytes())
        self.prepare_all()
        item = self.item(item)
        self.assertEqual((item.outcome, item.detected_format), ("csv", "csv"))
        self.assertEqual(str(item.proposed_analysis_id), self.target("f2"))
        self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertEqual(item.display_config_id, self.config("fors"))

    def test_a_lone_csv_that_breaks_the_contract_is_set_aside_with_its_code(self):
        item = self.upload(
            "F2_f1r.csv", (CONTRACT / "refused" / "bom.csv").read_bytes()
        )
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(
            (item.outcome, item.reason, item.decision, item.cause),
            ("unreadable", "bom", "aside", "csv_contract"),
        )

    def test_an_unreadable_raw_and_its_csv_are_ready_together(self):
        raw = self.upload("R5_f1r.wdf", WDF)
        csv = self.upload("R5_f1r.csv", (CONTRACT / "raman.csv").read_bytes())
        self.prepare_all()
        raw, csv = self.item(raw), self.item(csv)
        self.assertEqual(raw.outcome, "unsupported")
        self.assertEqual((raw.paired_item_id, csv.paired_item_id), (csv.id, raw.id))
        for item in (raw, csv):
            self.assertEqual(str(item.proposed_analysis_id), self.target("r5"))
            self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertEqual(csv.display_config_id, self.config("raman"))

    def test_an_unreadable_raw_alone_waits_for_a_choice(self):
        raw = self.upload("R5_f1r.wdf", WDF)
        self.prepare_all()
        raw = self.item(raw)
        self.assertEqual((raw.decision, raw.cause), ("pending", "unreadable_raw"))


class ChunkTests(PrepareCase):
    def test_a_chunk_reports_whether_items_remain_and_the_last_opens_the_review(self):
        for seed in range(3):
            self.upload(f"X7_f1r_{seed}.mca", elio_mca(counts(seed)))
        self.assertTrue(prepare.prepare_run(self.run, chunk=2))
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "preparing")
        self.assertFalse(prepare.prepare_run(self.run, chunk=2))
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "review")
        self.assertFalse(prepare.prepare_run(self.run))

    def test_the_catalogue_is_read_once_and_stored_in_staging(self):
        for seed in range(3):
            self.upload(f"X7_f1r_{seed}.mca", elio_mca(counts(seed)))
        with mock.patch.object(
            prepare.catalogue, "document_analyses", wraps=catalogue.document_analyses
        ) as spy:
            while prepare.prepare_run(self.run, chunk=1):
                pass
        self.assertEqual(spy.call_count, 1)
        data = json.loads((staging.run_dir(self.run.id) / "catalogue.json").read_text())
        self.assertEqual(data["shelfmark"], "AB 12")
        self.assertIn(self.target("xrf7"), {c["id"] for c in data["cards"]})
        cards, _ = prepare.load_snapshot(self.run)
        self.assertIsInstance(cards[0], catalogue.AnalysisCard)

    def test_an_interrupted_chunk_is_finished_without_redoing_the_prepared_item(self):
        items = [
            self.upload(f"X7_f1r_{seed}.mca", elio_mca(counts(seed)))
            for seed in range(3)
        ]
        real = prepare.prepare_item
        calls = []

        def flaky(item, *args, **kwargs):
            calls.append(item.id)
            if len(calls) == 2:
                raise RuntimeError("boom")
            return real(item, *args, **kwargs)

        with mock.patch.object(prepare, "prepare_item", side_effect=flaky):
            with self.assertRaises(RuntimeError):
                prepare.prepare_run(self.run, chunk=3)
        states = {i.id: self.item(i).state for i in items}
        self.assertEqual(
            sorted(states.values()), ["failed", "prepared", "queued"], states
        )
        calls.clear()
        with mock.patch.object(prepare, "prepare_item", side_effect=flaky):
            prepare.prepare_run(self.run, chunk=3)
        done = [i.id for i in items if states[i.id] == "prepared"]
        self.assertNotIn(done[0], calls)
        self.assertEqual(len(calls), 1)
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "review")

    def test_a_fresh_claim_is_not_taken_and_a_stale_one_is(self):
        fresh = self.upload("a.mca", ELIO)
        stale = self.upload("b.mca", ELIO_NO_CAL)
        now = timezone.now()
        MeasurementItem.objects.filter(pk=fresh.pk).update(
            state="claimed", claimed_at=now - timedelta(minutes=9)
        )
        MeasurementItem.objects.filter(pk=stale.pk).update(
            state="claimed", claimed_at=now - timedelta(minutes=11)
        )
        taken = prepare.claim(self.run, ("queued",), 10)
        self.assertEqual([i.id for i in taken], [stale.id])
        self.assertEqual(self.item(stale).state, "claimed")
        self.assertGreater(self.item(stale).claimed_at, now - timedelta(minutes=1))

    def test_claim_takes_at_most_the_limit_in_a_stable_order(self):
        for name in ("c.mca", "a.mca", "b.mca"):
            self.upload(name, elio_mca(counts(len(name) + ord(name[0]))))
        taken = prepare.claim(self.run, ("queued",), 2)
        self.assertEqual([i.source_name for i in taken], ["a.mca", "b.mca"])
        self.assertEqual(self.run.items.filter(state="claimed").count(), 2)

    def test_the_codes_of_the_user_reach_the_matching(self):
        MeasurementNameCode.objects.create(user=self.editor, code="Ffsc", family="fors")
        item = self.upload("Ffsc2_f1r.csv", (CONTRACT / "fors.csv").read_bytes())
        self.prepare_all()
        self.assertEqual(str(self.item(item).proposed_analysis_id), self.target("f2"))


class TaskTests(PrepareCase):
    def sent(self, app):
        return [c.kwargs.get("countdown") for c in app.send_task.call_args_list]

    def test_the_task_sends_itself_again_while_items_remain(self):
        for seed in range(2):
            self.upload(f"X7_f1r_{seed}.mca", elio_mca(counts(seed)))
        with mock.patch.object(prepare, "PREPARE_CHUNK", 1):
            with mock.patch.object(intake, "current_app") as app:
                measurement_prepare_task(str(self.run.id))
                app.send_task.assert_called_once_with(
                    "manuspectrum.measurement_prepare",
                    args=[str(self.run.id)],
                )
                app.reset_mock()
                measurement_prepare_task(str(self.run.id))
                app.send_task.assert_not_called()
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "review")

    def test_a_chunk_that_claims_nothing_while_claimed_items_remain_waits(self):
        self.upload("a.mca", ELIO)
        self.assertEqual(len(prepare.claim(self.run, ("queued",), 10)), 1)
        with mock.patch.object(intake, "current_app") as app:
            measurement_prepare_task(str(self.run.id))
        self.assertEqual(self.sent(app), [5])

    def test_a_soft_time_limit_sends_the_chain_again_and_raises(self):
        self.upload("a.mca", ELIO)
        with mock.patch.object(intake, "current_app") as app:
            with mock.patch.object(
                prepare, "prepare_item", side_effect=SoftTimeLimitExceeded()
            ):
                with self.assertRaises(SoftTimeLimitExceeded):
                    measurement_prepare_task(str(self.run.id))
        self.assertEqual(self.sent(app), [5])

    def test_any_exception_sends_the_chain_again_and_raises(self):
        self.upload("a.mca", ELIO)
        self.upload("b.mca", ELIO_NO_CAL)
        with mock.patch.object(intake, "current_app") as app:
            with mock.patch.object(
                prepare, "prepare_item", side_effect=RuntimeError("boom")
            ):
                with self.assertRaises(RuntimeError):
                    measurement_prepare_task(str(self.run.id))
        self.assertEqual(self.sent(app), [5])

    def test_an_exception_with_no_work_left_sends_nothing(self):
        self.upload("a.mca", ELIO)
        with mock.patch.object(intake, "current_app") as app:
            with mock.patch.object(
                prepare, "prepare_item", side_effect=RuntimeError("boom")
            ):
                with self.assertRaises(RuntimeError):
                    measurement_prepare_task(str(self.run.id))
        self.assertEqual(self.sent(app), [])

    def test_a_poison_last_item_ends_the_run_in_review(self):
        self.upload("a.mca", ELIO)
        with mock.patch.object(intake, "current_app"):
            with mock.patch.object(
                prepare, "prepare_item", side_effect=RuntimeError("boom")
            ):
                with self.assertRaises(RuntimeError):
                    measurement_prepare_task(str(self.run.id))
        self.run.refresh_from_db()
        self.assertEqual(self.run.state, "review")
        self.assertEqual(
            list(self.run.items.values_list("state", "error")), [("failed", "prepare")]
        )

    def test_the_tasks_are_redelivered_after_a_lost_worker(self):
        from manuspectrum import tasks

        for task in (
            tasks.measurement_prepare_task,
            tasks.measurement_write_task,
            tasks.measurement_undo_task,
        ):
            self.assertTrue(task.acks_late)
            self.assertTrue(task.reject_on_worker_lost)

    def test_the_task_ignores_an_unknown_run(self):
        with mock.patch.object(intake, "current_app") as app:
            measurement_prepare_task(str(uuid.uuid4()))
            measurement_prepare_task("not-a-uuid")
        app.send_task.assert_not_called()


class ResumeTests(PrepareCase):
    def setUp(self):
        super().setUp()
        self.item_ = self.upload("a.mca", ELIO)
        patcher = mock.patch.object(intake, "current_app")
        self.app = patcher.start()
        self.addCleanup(patcher.stop)
        cache.clear()

    def heartbeat(self, minutes, run=None):
        MeasurementRun.objects.filter(pk=(run or self.run).pk).update(
            heartbeat_at=timezone.now() - timedelta(minutes=minutes)
        )
        self.run.refresh_from_db()

    def test_a_run_just_enqueued_is_not_sent_again(self):
        self.heartbeat(0)
        self.assertFalse(intake.resume_if_stalled(self.run))
        self.app.send_task.assert_not_called()

    def test_a_run_between_two_chunks_is_not_sent_again(self):
        MeasurementItem.objects.filter(pk=self.item_.pk).update(state="queued")
        self.heartbeat(1)
        self.assertFalse(intake.resume_if_stalled(self.run))

    def test_a_silent_run_with_work_left_resends_the_task_once(self):
        self.heartbeat(11)
        self.assertTrue(intake.resume_if_stalled(self.run))
        self.app.send_task.assert_called_once_with(
            "manuspectrum.measurement_prepare", args=[str(self.run.id)]
        )
        self.run.refresh_from_db()
        self.assertFalse(intake.resume_if_stalled(self.run))
        self.assertEqual(self.app.send_task.call_count, 1)

    def test_a_silent_run_resends_whatever_the_claims_are(self):
        MeasurementItem.objects.filter(pk=self.item_.pk).update(
            state="claimed", claimed_at=timezone.now() - timedelta(minutes=2)
        )
        self.heartbeat(11)
        self.assertTrue(intake.resume_if_stalled(self.run))

    def test_two_polls_do_not_start_two_chains(self):
        self.heartbeat(11)
        sent = [intake.resume_if_stalled(self.run) for _ in range(2)]
        self.run.refresh_from_db()
        sent.append(intake.resume_if_stalled(self.run))
        self.assertEqual(sent, [True, False, False])

    def test_a_silent_run_with_nothing_left_resends_its_end_step(self):
        self.heartbeat(30)
        MeasurementItem.objects.filter(pk=self.item_.pk).update(state="prepared")
        self.assertTrue(intake.resume_if_stalled(self.run))
        self.app.send_task.assert_called_once_with(
            "manuspectrum.measurement_prepare", args=[str(self.run.id)]
        )

    def test_an_undoing_run_waiting_for_a_retry_is_left_alone(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        MeasurementItem.objects.filter(pk=self.item_.pk).update(
            state="failed", error="undo_failed"
        )
        self.heartbeat(30)
        self.assertFalse(intake.resume_if_stalled(self.run))

    def test_an_undoing_run_holding_only_the_partner_of_a_failed_root_is_left_alone(
        self,
    ):
        partner = self.upload("b.mca", ELIO_NO_CAL)
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        MeasurementItem.objects.filter(pk=self.item_.pk).update(
            state="failed", error="undo_failed", written={"tiles": [], "files": []}
        )
        MeasurementItem.objects.filter(pk=partner.pk).update(
            state="written", written={"with": str(self.item_.pk)}
        )
        self.heartbeat(30)
        self.assertFalse(intake.work_remains(self.run))
        self.assertFalse(intake.resume_if_stalled(self.run))
        self.app.send_task.assert_not_called()

    def test_an_undoing_run_with_a_root_left_is_resumed(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        for written in ({"tiles": [], "files": []}, {"skipped": "already_written"}):
            with self.subTest(written=written):
                cache.clear()
                MeasurementItem.objects.filter(pk=self.item_.pk).update(
                    state="written", written=written
                )
                self.heartbeat(30)
                self.assertTrue(intake.work_remains(self.run))
                self.assertTrue(intake.resume_if_stalled(self.run))

    def test_a_run_in_another_state_is_left_alone(self):
        self.heartbeat(30)
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="review")
        self.run.refresh_from_db()
        MeasurementItem.objects.filter(pk=self.item_.pk).update(state="queued")
        self.assertFalse(intake.resume_if_stalled(self.run))
        self.app.send_task.assert_not_called()

    def test_a_writing_run_resends_the_write_task(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        MeasurementItem.objects.filter(pk=self.item_.pk).update(
            state="prepared", decision="ready"
        )
        self.heartbeat(11)
        self.assertTrue(intake.resume_if_stalled(self.run))
        self.app.send_task.assert_called_once_with(
            "manuspectrum.measurement_write", args=[str(self.run.id)]
        )

    def test_a_chunk_sets_the_heartbeat_at_its_start_and_end(self):
        self.heartbeat(30)
        before = timezone.now()
        prepare.prepare_run(self.run)
        self.run.refresh_from_db()
        self.assertGreaterEqual(self.run.heartbeat_at, before)
        self.assertGreaterEqual(self.run.updated_at, before)


class AttemptTests(PrepareCase):
    def test_each_claim_counts_an_attempt(self):
        item = self.upload("a.mca", ELIO)
        prepare.claim(self.run, ("queued",), 5)
        self.assertEqual(self.item(item).attempts, 1)

    def test_an_item_that_used_its_attempts_fails_and_is_never_claimed_again(self):
        item = self.upload("a.mca", ELIO)
        other = self.upload("b.mca", ELIO_NO_CAL)
        for _ in range(prepare.MAX_ATTEMPTS):
            taken = prepare.claim(self.run, ("queued",), 5)
            self.assertIn(item.id, [i.id for i in taken])
            MeasurementItem.objects.filter(pk=item.pk).update(
                claimed_at=timezone.now() - timedelta(minutes=11)
            )
            MeasurementItem.objects.filter(pk=other.pk).update(
                state="queued", attempts=0
            )
        taken = prepare.claim(self.run, ("queued",), 5)
        self.assertEqual([i.id for i in taken], [other.id])
        failed = self.item(item)
        self.assertEqual((failed.state, failed.error), ("failed", "prepare_timeout"))
        self.assertEqual(prepare.claim(self.run, ("queued",), 5)[:0], [])
        self.assertEqual(self.item(item).state, "failed")

    def test_a_soft_time_limit_counts_for_the_running_item_and_refunds_the_rest(self):
        first = self.upload("a.mca", ELIO)
        second = self.upload("b.mca", ELIO_NO_CAL)
        with mock.patch.object(
            prepare, "prepare_item", side_effect=SoftTimeLimitExceeded()
        ):
            with self.assertRaises(SoftTimeLimitExceeded):
                prepare.prepare_run(self.run, chunk=2)
        first, second = self.item(first), self.item(second)
        self.assertEqual((first.state, first.attempts), ("queued", 1))
        self.assertEqual((second.state, second.attempts), ("queued", 0))

    def test_a_prepared_item_starts_its_write_attempts_from_zero(self):
        item = self.upload("X7_f1r.mca", ELIO)
        self.prepare_all()
        self.assertEqual(self.item(item).attempts, 0)

    def test_a_poison_item_times_out_after_its_attempts_and_the_run_moves_on(self):
        poison = self.upload("a.mca", ELIO)
        good = self.upload("b.mca", ELIO_NO_CAL)
        real = prepare.prepare_item

        def hangs(item, *args, **kwargs):
            if item.id == poison.id:
                raise SoftTimeLimitExceeded()
            return real(item, *args, **kwargs)

        with mock.patch.object(prepare, "prepare_item", side_effect=hangs):
            for _ in range(prepare.MAX_ATTEMPTS + 1):
                try:
                    prepare.prepare_run(self.run, chunk=1)
                except SoftTimeLimitExceeded:
                    pass
        self.run.refresh_from_db()
        self.assertEqual(self.item(poison).error, "prepare_timeout")
        self.assertEqual(self.item(good).state, "prepared")


class KeyedCardsTests(PrepareCase):
    def test_the_keys_of_the_analyses_are_read_once_per_chunk(self):
        for seed in range(3):
            self.upload(f"X7_f1r_{seed}.mca", elio_mca(counts(seed)))
        with mock.patch.object(
            matching, "analysis_keys", wraps=matching.analysis_keys
        ) as spy:
            prepare.prepare_run(self.run, chunk=3)
        editable = len([c for c in prepare.load_snapshot(self.run)[0] if c.editable])
        self.assertEqual(spy.call_count, editable)


class SnapshotTests(PrepareCase):
    def test_an_undone_run_never_gets_its_staging_back(self):
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undone")
        self.run.refresh_from_db()
        staging.remove_run(self.run.id)
        self.assertEqual(prepare.load_snapshot(self.run), ([], ""))
        self.assertFalse((staging.root() / str(self.run.id)).exists())

    def test_a_refused_read_is_not_stored(self):
        with mock.patch.object(
            prepare.catalogue, "document_analyses", side_effect=PermissionDenied
        ):
            self.assertEqual(prepare.load_snapshot(self.run), ([], ""))
        self.assertFalse((staging.run_dir(self.run.id) / "catalogue.json").exists())
        cards, _ = prepare.load_snapshot(self.run)
        self.assertTrue(cards)


class HiddenTargetTests(PrepareCase):
    def hide(self, resource):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, resource)

    def restrict(self, alias):
        group = NodeGroup.objects.get(pk=self.nodes[("analysis", alias)].nodegroup_id)
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("write_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        self.run.refresh_from_db()
        return group

    def release(self, group):
        with self.captureOnCommitCallbacks(execute=True):
            remove_perm("write_nodegroup", self.editor, group)
        caches["user_permission"].clear()
        self.run.refresh_from_db()

    def stored_item(self, key, name, data=ELIO):
        return self.stored_item_of(self.targets[key], name, data)

    def stored_item_of(self, analysis, name, data=ELIO):
        file_id = self.stored_file(analysis, name, data)
        return MeasurementItem.objects.create(
            run=self.run,
            origin="stored",
            source_name=name,
            sha256="d" * 64,
            size=len(data),
            source_file_id=file_id,
            source_analysis_id=analysis.pk,
        )

    def card_of(self, key):
        return next(
            c for c in prepare.load_snapshot(self.run)[0] if c.id == self.target(key)
        )

    def test_the_hidden_set_is_read_before_the_items_are_claimed(self):
        item = self.upload("X7_f1r.mca", ELIO)
        with mock.patch.object(prepare, "load_snapshot", return_value=([], "")):
            with mock.patch.object(
                prepare, "hidden_resource_ids", side_effect=RuntimeError("boom")
            ):
                with self.assertRaises(RuntimeError):
                    prepare.prepare_run(self.run)
        item = self.item(item)
        self.assertEqual((item.state, item.attempts), ("queued", 0))

    def test_an_upload_whose_target_is_hidden_between_two_chunks_is_not_ready(self):
        self.upload("X7_f1r.mca", ELIO)
        self.upload("X8_f1r.mca", elio_mca(counts(2)))
        self.assertTrue(prepare.prepare_run(self.run, chunk=1))
        first = self.run.items.get(state="prepared")
        self.assertEqual(first.decision, "ready")
        self.hide(ResourceInstance.objects.get(pk=first.proposed_analysis_id))
        self.prepare_all()
        first = self.item(first)
        self.assertEqual((first.decision, first.cause), ("pending", "no_analysis"))
        self.assertIsNone(first.proposed_analysis_id)

    def test_a_stored_item_whose_target_is_hidden_between_two_chunks_is_aside(self):
        self.stored_item("xrf11", "a.mca")
        self.stored_item("xrf10", "b.mca")
        self.assertTrue(prepare.prepare_run(self.run, chunk=1))
        first = self.run.items.get(state="prepared")
        self.assertEqual(first.decision, "ready")
        self.hide(ResourceInstance.objects.get(pk=first.proposed_analysis_id))
        self.prepare_all()
        self.assertEqual(self.item(first).decision, "aside")

    def test_the_catalogue_follows_a_file_list_nodegroup_restriction(self):
        self.stored_file(self.targets["xrf9"], "old.mca", ELIO)
        self.assertEqual([f.name for f in self.card_of("xrf9").files], ["old.mca"])
        group = self.restrict("measurement_point_data")
        card = self.card_of("xrf9")
        self.assertEqual((card.files, card.parent_tile_id), ((), None))
        self.assertEqual(card.technique_preset, "xrf")
        self.release(group)
        self.assertEqual([f.name for f in self.card_of("xrf9").files], ["old.mca"])

    def test_the_catalogue_follows_a_technique_nodegroup_restriction(self):
        self.assertEqual(self.card_of("xrf9").technique_preset, "xrf")
        group = self.restrict("analysis_technique_used")
        card = self.card_of("xrf9")
        self.assertEqual(
            (card.technique_ids, card.technique_label, card.technique_preset),
            ((), {}, None),
        )
        self.release(group)
        self.assertEqual(self.card_of("xrf9").technique_preset, "xrf")

    def test_the_catalogue_drops_the_location_texts_when_their_group_is_closed(self):
        self.tile_values(
            self.targets["xrf9"], "analysis", note_about_location="Upper margin"
        )
        prepare.load_snapshot(self.run)
        path = staging.run_dir(self.run.id) / "catalogue.json"
        path.unlink()
        self.assertIn("Upper margin", self.card_of("xrf9").folio_sources)
        group = self.restrict("note_about_location")
        self.assertEqual(self.card_of("xrf9").folio_sources, ())
        self.release(group)
        self.assertIn("Upper margin", self.card_of("xrf9").folio_sources)

    def test_a_restriction_never_rewrites_the_stored_snapshot(self):
        self.stored_file(self.targets["xrf9"], "old.mca", ELIO)
        prepare.load_snapshot(self.run)
        path = staging.run_dir(self.run.id) / "catalogue.json"
        before = (path.stat().st_mtime_ns, path.read_bytes())
        group = self.restrict("measurement_point_data")
        self.assertEqual(self.card_of("xrf9").files, ())
        self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), before)
        self.release(group)
        self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), before)

    def test_an_undone_run_blanks_the_closed_fields_too(self):
        self.stored_file(self.targets["xrf9"], "old.mca", ELIO)
        prepare.load_snapshot(self.run)
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undone")
        self.run.refresh_from_db()
        self.restrict("measurement_point_data")
        card = self.card_of("xrf9")
        self.assertEqual(card.files, ())
        self.assertEqual(card.technique_preset, "xrf")

    def test_the_snapshot_costs_no_query_on_a_warm_cache(self):
        prepare.load_snapshot(self.run)
        prepare.load_snapshot(self.run)
        with self.assertNumQueries(0):
            prepare.load_snapshot(self.run)

    def test_a_stored_item_without_a_card_is_set_aside_not_proposed(self):
        item = self.stored_item("xrf11", "lone.mca")
        MeasurementRun.objects.filter(pk=self.run.pk).update(project_id=self.p1.pk)
        self.run.refresh_from_db()
        (staging.run_dir(self.run.id) / "catalogue.json").unlink(missing_ok=True)
        cards = prepare.load_snapshot(self.run)[0]
        self.assertNotIn(self.target("xrf11"), {c.id for c in cards})
        self.prepare_all()
        item = self.item(item)
        self.assertEqual(item.state, "prepared")
        self.assertEqual((item.decision, item.cause), ("aside", "no_analysis"))
        self.assertIsNone(item.proposed_analysis_id)

    def test_an_uploaded_csv_paired_with_a_stored_raw_keeps_its_own_proposal(self):
        raw = self.stored_item("xrf11", "X8_f1r.0", WDF)
        csv = self.upload("X8_f1r.csv", (CONTRACT / "xrf.csv").read_bytes())
        self.assertTrue(prepare.prepare_run(self.run, chunk=1))
        self.assertEqual(self.item(raw).state, "prepared")
        self.hide(self.targets["xrf11"])
        self.prepare_all()
        csv = self.item(csv)
        self.assertEqual(str(csv.proposed_analysis_id), self.target("xrf8"))
        self.assertNotEqual(csv.cause, "no_analysis")

    def test_without_a_files_role_uploads_still_prepare(self):
        item = self.upload("X7_f1r.mca", ELIO)
        with mock.patch.object(prepare, "role_node", return_value=None):
            self.prepare_all()
        self.assertEqual(self.item(item).state, "prepared")

    def test_without_a_files_role_a_stored_item_is_refused(self):
        item = self.stored_item("xrf11", "stored.mca")
        with mock.patch.object(prepare, "role_node", return_value=None):
            self.prepare_all()
        self.assertEqual(self.item(item).error, "missing")

    def test_the_visible_set_is_read_once_for_three_stored_items(self):
        for key, name in (("xrf11", "a.mca"), ("xrf10", "b.mca"), ("xrf9", "c.mca")):
            self.stored_item(key, name)
        with mock.patch.object(
            prepare, "visible_set", wraps=prepare.visible_set
        ) as spy:
            self.prepare_all()
        self.assertEqual(spy.call_count, 1)

    def test_the_visible_set_is_not_read_for_uploads_only(self):
        self.upload("X7_f1r.mca", ELIO)
        with mock.patch.object(prepare, "visible_set") as spy:
            self.prepare_all()
        spy.assert_not_called()

    def test_a_stored_file_of_a_hidden_document_is_not_read(self):
        item = self.stored_item("xrf11", "stored.mca")
        self.hide(self.document)
        with mock.patch.object(prepare, "_load_bytes") as read:
            self.prepare_all()
        read.assert_not_called()
        item = self.item(item)
        self.assertEqual((item.state, item.error), ("failed", "missing"))

    def test_a_stored_file_under_a_hidden_project_is_not_read(self):
        item = self.stored_item("xrf11", "stored.mca")
        self.tile(self.targets["xrf11"], "analysis_by_project", self.refs(self.p1))
        self.hide(self.p1)
        with mock.patch.object(prepare, "_load_bytes") as read:
            self.prepare_all()
        read.assert_not_called()
        self.assertEqual(
            (self.item(item).state, self.item(item).error), ("failed", "missing")
        )

    def test_a_stored_file_of_a_hidden_file_list_nodegroup_is_not_read(self):
        item = self.stored_item("xrf11", "stored.mca")
        self.restrict("measurement_point_data")
        with mock.patch.object(prepare, "_load_bytes") as read:
            self.prepare_all()
        read.assert_not_called()
        self.assertEqual(
            (self.item(item).state, self.item(item).error), ("failed", "missing")
        )

    def test_an_ordinary_stored_file_is_read_for_every_kind_of_owner(self):
        draft = self.new_resource("analysis", "Draft one", state=DRAFT)
        self.tile(draft, "component_observed", self.refs(self.comp1))
        for owner in (
            self.editor,
            User.objects.create_superuser("boss", "b@manuspectrum.test", "pw"),
        ):
            MeasurementRun.objects.filter(pk=self.run.pk).update(user=owner)
            self.run.refresh_from_db()
            guard = prepare.stored_guard(self.run)
            self.assertTrue(guard(self.targets["xrf11"].pk))
            self.assertTrue(guard(draft.pk))
