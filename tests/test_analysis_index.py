"""A campaign indexes what it writes in one batch pass, and sends Elasticsearch what ``Resource.index`` sends.

``Resource.index`` pings Celery once per resource (``check_if_celery_available``);
the campaign goes through ``measurement_files.writer.index_batch`` instead. The
search engine is mocked at its methods (``index_data``, ``bulk_index``,
``refresh``), so the documents each path sends can be compared.

Undoing a campaign deletes its resources with ``Resource.delete(index=False)``,
removes their index entries (``unindex_resources``) and indexes the resources
that cited them in one pass.

Usage:
    python manage.py test tests.test_analysis_index --settings=ms82_test_settings --noinput
"""

import json
import uuid
from unittest import mock

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth.models import Group
from elasticsearch import ConnectionError, ConnectionTimeout

from arches.app.models.models import TileModel
from arches.app.models.resource import Resource
from arches.app.models.system_settings import settings
from arches.app.search.base_index import BaseIndex
from arches.app.search.search_engine_factory import SearchEngineInstance
from arches.app.utils import task_management
from arches.app.utils.betterJSONSerializer import JSONSerializer

from manuspectrum.analysis_batches import geometry, undo, writer
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.models import AnalysisRow, MeasurementRun
from tests.test_analysis_bulk_write import BulkCase
from tests.test_analysis_plan import FRAME
from tests.test_analysis_write_run import WriteRunCase


class RecordingIndex(BaseIndex):
    """A custom index that does return a document: one per resource, holding the ids of its tiles."""

    sent = []
    removed = []

    def delete_resources(self, resources=None):
        type(self).removed.extend(str(r.pk) for r in resources)

    def get_documents_to_index(self, resourceinstance, tiles):
        return {"tiles": sorted(str(t.pk) for t in tiles)}, str(resourceinstance.pk)

    def index_document(self, document=None, id=None):
        type(self).sent.append((self.index_name, id, document))


RECORDING = [
    {
        "module": "tests.test_analysis_index.RecordingIndex",
        "name": "ms_test_recording",
        "should_update_asynchronously": False,
    }
]


class IndexCase(BulkCase):
    """The campaign of ``BulkCase.build`` written with the real indexers over a mocked search engine."""

    def setUp(self):
        super(WriteRunCase, self).setUp()
        self.user.groups.add(Group.objects.get(name="Resource Reviewer"))
        self.name_descriptors()
        self.pings = 0
        self.bodies = []
        self.queue = []
        self.deletes = []
        self.searches = []
        self.cites_stored = False
        RecordingIndex.sent = []
        RecordingIndex.removed = []

        def ping():
            self.pings += 1
            return False

        def index_data(index=None, body=None, id=None, **kwargs):
            self.bodies.append(
                (index, str(id), JSONSerializer().serializeToPython(body))
            )

        def bulk_index(data, **kwargs):
            self.queue.extend(data)

        def delete(**kwargs):
            self.deletes.append(kwargs)

        def search(**kwargs):
            self.searches.append(kwargs)
            found = [str(self.stored_one.pk)] if self.cites_stored else []
            return {"hits": {"hits": [{"_id": pk} for pk in found]}}

        notifying = mock.patch("arches.app.tasks.notify_completion")
        self.notify = notifying.start()
        self.addCleanup(notifying.stop)

        for patcher in (
            mock.patch.object(
                geometry,
                "frames_for",
                side_effect=lambda services, url: {s: FRAME for s in services},
            ),
            mock.patch.object(task_management, "check_if_celery_available", ping),
            mock.patch.object(SearchEngineInstance, "index_data", index_data),
            mock.patch.object(SearchEngineInstance, "bulk_index", bulk_index),
            mock.patch.object(SearchEngineInstance, "refresh"),
            mock.patch.object(SearchEngineInstance, "delete", delete),
            mock.patch.object(SearchEngineInstance, "search", search),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def campaign(self):
        run = self.build()
        self.run = run
        self.drive(run)
        self.assertEqual(run.state, "written")
        return run

    def created(self):
        return sorted(
            made["id"]
            for row in AnalysisRow.objects.filter(run=self.run)
            for made in (row.written or {}).get("resources", [])
        )

    def sent_by_batch(self):
        """``{(kind, id): document}`` of what the bulk indexer queued, serialized as the engine does."""
        return {
            (item["_index"].rsplit("_", 1)[-1], str(item["_id"])): (
                JSONSerializer().serializeToPython(item["_source"])
            )
            for item in self.queue
        }

    def sent_by_index(self):
        return {
            (("terms" if index == "terms" else "resources"), id): body
            for index, id, body in self.bodies
        }


class PingTests(IndexCase):
    def test_a_campaign_pings_celery_for_none_of_its_resources(self):
        self.campaign()
        self.assertTrue(self.created())
        self.assertEqual(self.pings, 0)

    def test_each_chunk_makes_one_batch_pass(self):
        run = self.build()
        self.run = run
        with (
            mock.patch.object(
                files_writer, "index_resources_using_singleprocessing"
            ) as batch,
            self.commit_at_once(),
        ):
            writer.write_run(run)
        written = AnalysisRow.objects.filter(run=run, state="written").count()
        self.assertTrue(0 < written <= writer.ROW_CHUNK)
        self.assertEqual(batch.call_count, 1)
        self.assertEqual(
            sorted(str(r.pk) for r in batch.call_args.args[0]),
            sorted(
                set().union(
                    *(
                        writer._touched(row.written)
                        for row in AnalysisRow.objects.filter(run=run, state="written")
                    )
                )
            ),
        )


class IdentityTests(IndexCase):
    def test_the_batch_pass_sends_what_resource_index_sends(self):
        self.campaign()
        ids = self.created()
        models = {
            made["model"]
            for row in AnalysisRow.objects.filter(run=self.run)
            for made in (row.written or {}).get("resources", [])
        }
        self.assertEqual(models, {"analysis", "sample", "component"})
        self.bodies.clear()
        self.queue.clear()
        for pk in ids:
            Resource.objects.get(pk=pk).index()
        single = self.sent_by_index()
        self.bodies.clear()
        self.assertEqual(files_writer.index_batch(ids), set(ids))
        batch = self.sent_by_batch()
        documents = {k: v for k, v in single.items() if k[0] == "resources"}
        self.assertEqual(len(documents), len(ids))
        self.assertEqual(
            {k: v for k, v in batch.items() if k[0] == "resources"}, documents
        )
        terms = lambda found: sorted(
            json.dumps(v, sort_keys=True, default=str)
            for k, v in found.items()
            if k[0] == "terms"
        )
        self.assertTrue(terms(single))
        self.assertEqual(terms(batch), terms(single))

    def test_the_documents_carry_the_names_and_the_ontology_class(self):
        self.campaign()
        ids = self.created()
        files_writer.index_batch(ids)
        batch = self.sent_by_batch()
        for pk in ids:
            document = batch[("resources", pk)]
            self.assertTrue(
                [n for n in document["displayname"] if n["value"]], document["graph_id"]
            )
            self.assertIn("root_ontology_class", document)
            self.assertEqual(
                document["root_ontology_class"],
                Resource.objects.get(pk=pk).get_root_ontology(),
            )


class CustomIndexTests(IndexCase):
    @mock.patch.object(settings, "ELASTICSEARCH_CUSTOM_INDEXES", RECORDING)
    def test_a_custom_index_that_returns_a_document_is_fed_as_resource_index_feeds_it(
        self,
    ):
        self.campaign()
        ids = self.created()
        RecordingIndex.sent = []
        for pk in ids:
            Resource.objects.get(pk=pk).index()
        single = sorted(RecordingIndex.sent, key=lambda s: s[1])
        self.assertEqual(len(single), len(ids))
        RecordingIndex.sent = []
        files_writer.index_batch(ids)
        self.assertEqual(sorted(RecordingIndex.sent, key=lambda s: s[1]), single)
        for pk in ids:
            held = sorted(
                str(t)
                for t in TileModel.objects.filter(resourceinstance_id=pk).values_list(
                    "pk", flat=True
                )
            )
            (sent,) = [s for s in single if s[1] == pk]
            self.assertEqual(sent[2], {"tiles": held})


class ContractTests(IndexCase):
    def test_the_ids_done_are_those_indexed_or_gone(self):
        self.campaign()
        gone = str(uuid.uuid4())
        wanted = set(self.created()) | {gone}
        with mock.patch.object(files_writer, "index_resources_using_singleprocessing"):
            self.assertEqual(writer.index_resources(wanted), wanted)

    def test_a_batch_failure_is_logged_and_marks_none_of_the_ids_done(self):
        self.campaign()
        with mock.patch.object(
            files_writer,
            "index_resources_using_singleprocessing",
            side_effect=RuntimeError("elasticsearch is down"),
        ):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.assertEqual(writer.index_resources(set(self.created())), set())

    def test_one_resource_that_cannot_be_indexed_does_not_block_the_others(self):
        self.campaign()
        ids = set(self.created())
        poison = sorted(ids)[0]

        def batch(resources, **kwargs):
            if poison in {str(r.pk) for r in resources}:
                raise RuntimeError("a document cannot be built")

        with mock.patch.object(
            files_writer, "index_resources_using_singleprocessing", batch
        ):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                done = writer.index_resources(ids)
        self.assertEqual(done, ids - {poison})

    def test_the_isolating_pass_sends_no_celery_ping(self):
        self.campaign()
        ids = set(self.created())
        real = files_writer.index_batch
        calls = []

        def batch(resource_ids):
            calls.append(set(resource_ids))
            if len(calls) == 1:
                raise RuntimeError("elasticsearch hiccup")
            return real(resource_ids)

        with mock.patch.object(files_writer, "index_batch", batch):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.assertEqual(writer.index_resources(ids), ids)
        self.assertEqual(calls[0], ids)
        self.assertEqual(sorted(map(len, calls[1:])), [1] * len(ids))
        self.assertEqual(self.pings, 0)

    def test_a_pending_row_behind_a_stuck_one_is_reached(self):
        run = self.build()
        self.run = run
        with mock.patch.object(
            files_writer,
            "index_resources_using_singleprocessing",
            side_effect=RuntimeError("elasticsearch is down"),
        ):
            with (
                self.commit_at_once(),
                self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"),
            ):
                writer.write_run(run)
        pending = list(
            AnalysisRow.objects.filter(run=run, state="written")
            .exclude(written__has_key="indexed")
            .order_by("position", "id")
        )
        self.assertGreater(len(pending), 1)
        poison = sorted(writer._touched(pending[0].written))[0]

        def batch(resources, **kwargs):
            if poison in {str(r.pk) for r in resources}:
                raise RuntimeError("a document cannot be built")

        with (
            mock.patch.object(writer, "ROW_CHUNK", 1),
            mock.patch.object(
                files_writer, "index_resources_using_singleprocessing", batch
            ),
            self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"),
        ):
            writer._index_pending(run)
        indexed = {
            r.pk: r.written.get("indexed") is True
            for r in AnalysisRow.objects.filter(pk__in=[p.pk for p in pending])
        }
        self.assertFalse(indexed[pending[0].pk])
        self.assertTrue(
            [pk for pk, done in indexed.items() if done and pk != pending[0].pk]
        )

    def test_an_outage_makes_a_bounded_number_of_attempts_per_chunk(self):
        run = self.build()
        self.run = run
        attempts = []

        def batch(resources, **kwargs):
            attempts.append(sorted(str(r.pk) for r in resources))
            raise ConnectionError("elasticsearch is unreachable")

        calls = 6
        with (
            mock.patch.object(writer, "ROW_CHUNK", 1),
            mock.patch.object(
                files_writer, "index_resources_using_singleprocessing", batch
            ),
            self.commit_at_once(),
            self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"),
        ):
            for _ in range(calls):
                writer.write_run(run, chunk=1)
        self.assertLessEqual(len(attempts), 2 * calls)
        self.assertGreaterEqual(len(attempts), calls)

    def test_a_timeout_stops_the_resource_by_resource_pass(self):
        self.campaign()
        ids = set(self.created())
        attempts = []

        def batch(resources, **kwargs):
            attempts.append(1)
            raise ConnectionTimeout("timed out")

        with mock.patch.object(
            files_writer, "index_resources_using_singleprocessing", batch
        ):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.assertEqual(writer.index_resources(ids), set())
        self.assertEqual(len(attempts), 1)

    def test_the_soft_time_limit_is_raised(self):
        self.campaign()
        with mock.patch.object(
            files_writer,
            "index_resources_using_singleprocessing",
            side_effect=SoftTimeLimitExceeded(),
        ):
            with self.assertRaises(SoftTimeLimitExceeded):
                writer.index_resources(set(self.created()))

    def test_nothing_to_index_makes_no_pass(self):
        with mock.patch.object(
            files_writer, "index_resources_using_singleprocessing"
        ) as batch:
            self.assertEqual(writer.index_resources(set()), set())
        batch.assert_not_called()

    def test_a_chunk_whose_pass_failed_is_indexed_by_the_next_chunk(self):
        run = self.build()
        self.run = run
        down = {"on": True}
        calls = []

        def batch(resources, **kwargs):
            calls.append(sorted(str(r.pk) for r in resources))
            if down["on"]:
                raise RuntimeError("elasticsearch is down")

        with mock.patch.object(
            files_writer, "index_resources_using_singleprocessing", batch
        ):
            with (
                self.commit_at_once(),
                self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"),
            ):
                writer.write_run(run)
            written = list(AnalysisRow.objects.filter(run=run, state="written"))
            self.assertTrue(written)
            self.assertFalse(any("indexed" in r.written for r in written))
            down["on"] = False
            calls.clear()
            with self.commit_at_once():
                writer.write_run(run)
        again = AnalysisRow.objects.filter(pk__in=[r.pk for r in written])
        self.assertTrue(all(r.written.get("indexed") is True for r in again))
        pending = set(calls[0])
        for row in written:
            self.assertLessEqual(writer._touched(row.written), pending)


class UndoIndexTests(IndexCase):
    def undone(self):
        self.campaign()
        self.bodies.clear()
        self.queue.clear()
        self.deletes.clear()
        self.pings = 0
        self.undo()
        self.assertEqual(self.run.state, "undone")

    def deleted_ids(self):
        return sorted(
            made["id"]
            for row in AnalysisRow.objects.filter(run=self.run)
            for made in (row.written or {}).get("resources", [])
        )

    def test_the_search_for_citing_resources_reads_no_document_body(self):
        self.cites_stored = True
        self.undone()
        citing = [k for k in self.searches if "ids" in json.dumps(k.get("query"))]
        self.assertTrue(citing)
        self.assertTrue(all(k.get("source") is False for k in citing))

    def test_undo_pings_celery_for_none_of_its_deletes(self):
        self.cites_stored = True
        self.undone()
        self.assertEqual(self.pings, 0)

    def test_undo_does_not_ask_arches_to_reindex_the_citing_resources(self):
        self.cites_stored = True
        with mock.patch.object(Resource, "delete_index", autospec=True) as delete_index:
            self.undone()
        delete_index.assert_not_called()

    def test_the_index_entries_of_every_deleted_resource_are_removed(self):
        self.undone()
        ids = self.deleted_ids()
        terms = [d for d in self.deletes if d["index"] == "terms"]
        documents = [d for d in self.deletes if d["index"] == "resources"]
        for pk in ids:
            self.assertEqual(
                [pk in json.dumps(d["query"]) for d in terms].count(True), 1, pk
            )
            self.assertEqual(
                [pk in json.dumps(d["query"]) for d in documents].count(True), 1, pk
            )

    def test_the_resources_that_cited_the_deleted_ones_are_indexed_in_one_pass(self):
        self.cites_stored = True
        self.campaign()
        stored = str(self.stored_one.pk)
        self.bodies.clear()
        self.queue.clear()
        with mock.patch.object(
            files_writer,
            "index_resources_using_singleprocessing",
            wraps=files_writer.index_resources_using_singleprocessing,
        ) as batch:
            self.undo(chunk=100)
        batched = [[str(r.pk) for r in call.args[0]] for call in batch.call_args_list]
        self.assertIn(stored, [pk for call in batched for pk in call])
        self.assertIn(("resources", stored), self.sent_by_batch())
        self.assertNotIn(("resources", stored), self.sent_by_index())
        passes = [call for call in batched if stored in call]
        self.assertLessEqual(len(passes), 3)
        self.assertLess(len(passes), len(self.deleted_ids()))

    @mock.patch.object(settings, "ELASTICSEARCH_CUSTOM_INDEXES", RECORDING)
    def test_the_custom_index_entries_of_every_deleted_resource_are_removed(self):
        self.undone()
        self.assertEqual(sorted(RecordingIndex.removed), self.deleted_ids())

    def test_a_row_that_rolls_back_after_its_index_entries_went_is_indexed_again(self):
        self.campaign()
        ids = set(self.created())
        self.queue.clear()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="undoing")
        self.run.refresh_from_db()
        with (
            self.commit_at_once(),
            mock.patch.object(
                undo, "attribute_resource", side_effect=RuntimeError("edit log down")
            ),
            self.assertLogs("manuspectrum.analysis_batches.undo", "ERROR"),
        ):
            undo.undo_run(self.run)
        survivors = {pk for pk in ids if Resource.objects.filter(pk=pk).exists()}
        self.assertEqual(survivors, ids)
        self.assertTrue(self.deletes)
        sent = {pk for kind, pk in self.sent_by_batch() if kind == "resources"}
        self.assertTrue(ids & sent)

    def test_citing_resources_a_failed_pass_left_are_retried_and_the_undo_waits(self):
        self.cites_stored = True
        self.campaign()
        stored = str(self.stored_one.pk)
        real = files_writer.index_batch
        down = {"on": True}

        def batch(resource_ids):
            if down["on"]:
                raise RuntimeError("elasticsearch is down")
            return real(resource_ids)

        with (
            mock.patch.object(files_writer, "index_batch", batch),
            self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"),
        ):
            self.undo()
        self.assertEqual(self.run.state, "undoing")
        self.assertIn(stored, self.run.options["index_pending"])
        self.assertEqual(undo.report(self.run)["failed"], 1)
        down["on"] = False
        self.queue.clear()
        self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(self.run.options["index_pending"], [])
        self.assertIn(("resources", stored), self.sent_by_batch())
        self.assertEqual(undo.report(self.run)["failed"], 0)

    def test_a_resource_that_never_indexes_ends_the_undo_after_the_bound(self):
        self.cites_stored = True
        self.campaign()
        stored = str(self.stored_one.pk)

        def batch(resource_ids):
            raise RuntimeError("a document cannot be built")

        with mock.patch.object(files_writer, "index_batch", batch):
            for call in range(undo.INDEX_TRIES_MAX - 1):
                with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                    self.undo()
                self.assertEqual(self.run.state, "undoing", call)
                self.assertEqual(undo.report(self.run)["failed"], 1)
            with self.assertLogs("manuspectrum.analysis_batches", "ERROR") as logged:
                self.undo()
        self.assertEqual(self.run.state, "undone")
        self.assertEqual(undo.report(self.run)["failed"], 0)
        self.assertTrue(any(stored in line for line in logged.output))

    def test_an_outage_costs_one_attempt_per_index_call_of_the_undo(self):
        self.cites_stored = True
        self.campaign()
        attempts = []

        def batch(resource_ids):
            if resource_ids:
                attempts.append(set(resource_ids))
            raise ConnectionError("elasticsearch is unreachable")

        with mock.patch.object(files_writer, "index_batch", batch):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                calls = self.undo()
        self.assertLessEqual(len(attempts), 2 * (calls + 1))
