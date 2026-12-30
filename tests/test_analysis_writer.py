"""Writing one row of an analyses batch: resources and tiles through Arches, add only, journalled.

Usage:
    python manage.py test tests.test_analysis_writer --settings=ms82_test_settings --noinput
"""

import threading
import uuid
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth.models import Group, User
from django.core.cache import caches
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from arches.app.models.models import (
    CardModel,
    EditLog,
    Node,
    NodeGroup,
    ResourceInstance,
    ResourceXResource,
    TileModel,
)
from arches.app.utils.permission_backend import (
    assign_perm,
    remove_perm,
    user_can_read_resource,
)

from manuspectrum.accounts import creation
from manuspectrum.accounts.embargo import NO_ACCESS
from manuspectrum.analysis_batches import plan, writer
from manuspectrum.constants.analysis_batches import (
    IDENTIFIER_INTERNAL_ITEM,
    NAME_TYPE_PREFERRED_ITEM,
)
from manuspectrum.measurement_files import writer as files_writer
from manuspectrum.measurement_files.writer import digest
from manuspectrum.models import AnalysisRow, Embargo, MeasurementRun
from manuspectrum.utils.public_visibility import anonymous_user, visible_set
from tests.explorer_fixtures import DRAFT
from tests.test_analysis_plan import (
    CANVAS,
    CANVAS_B,
    FRAME,
    FRAME_B,
    MANIFEST,
    SERVICE,
    SERVICE_B,
    PlanCase,
    checked_zones,
    export_zone,
    frame_of,
    position,
)
from tests.test_analysis_targets import make_list
from tests.test_measurement_writer import publish_graph


def stored_tiles(resource, alias, slug="analysis", case=None):
    node = case.nodes[(slug, alias)]
    return list(
        TileModel.objects.filter(
            resourceinstance_id=resource, nodegroup_id=node.nodegroup_id
        ).order_by("sortorder", "tileid")
    )


def two_targets(case):
    """Patch ``plan.plan_row`` so every ``target`` of a tile op lists the Document then the Component of *case* (``case.second``), as an Analysis observing two targets."""
    real = plan.plan_row

    def listing(ctx, row):
        found = real(ctx, row)
        found.ops = [
            (
                replace(
                    op,
                    values={**op.values, "target": [op.values["target"], case.second]},
                )
                if "target" in op.values
                else op
            )
            for op in found.ops
        ]
        return found

    return mock.patch.object(plan, "plan_row", listing)


class WriteFixtures:
    """Helpers over the plan fixtures: a run in ``writing``, contexts, writes, stored tiles."""

    @classmethod
    def build_write_nodes(cls):
        """The zone of an Analysis hangs in the observed nodegroup (one card in the real model); the three created models are published."""
        zone = cls.nodes[("analysis", "literal_location_of_analysis")]
        observed = cls.nodes[("analysis", "component_observed")]
        old = zone.nodegroup
        Node.objects.filter(pk=zone.pk).update(nodegroup_id=observed.nodegroup_id)
        old.delete()
        cls.nodes[("analysis", "literal_location_of_analysis")] = Node.objects.get(
            pk=zone.pk
        )
        names = make_list(
            cls,
            ("analysis", "type_of_name"),
            [(NAME_TYPE_PREFERRED_ITEM, "Preferred name", "Nom préféré")],
        )
        for slug in ("sample", "component"):
            Node.objects.filter(pk=cls.nodes[(slug, "type_of_name")].pk).update(
                config={"controlledList": str(names.pk)}
            )
        make_list(
            cls,
            ("analysis", "type_of_identifier"),
            [(IDENTIFIER_INTERNAL_ITEM, "Internal identifier", "Identifiant interne")],
        )
        for slug in ("analysis", "sample", "component"):
            for group in {
                n.nodegroup_id
                for n in Node.objects.filter(graph=cls.graphs[slug])
                if n.nodegroup_id
            }:
                CardModel.objects.create(
                    cardid=uuid.uuid4(),
                    name=str(group),
                    graph=cls.graphs[slug],
                    nodegroup_id=group,
                    active=True,
                    visible=True,
                )
            publish_graph(cls.graphs[slug])

    def writing(self, **options):
        run = self.run_of(**options)
        MeasurementRun.objects.filter(pk=run.pk).update(state="writing")
        run.refresh_from_db()
        return run

    def ctx(self, run, frames=True):
        return plan.context(run, {SERVICE: FRAME} if frames else {})

    def write(self, run, row, ctx=None, touched=None, **options):
        touched = set() if touched is None else touched
        with self.captureOnCommitCallbacks(execute=True):
            return writer.write_row(run, row.pk, ctx or self.ctx(run), touched)

    def row_now(self, row):
        return AnalysisRow.objects.get(pk=row.pk)

    def tiles_of(self, resource, alias, slug="analysis"):
        return stored_tiles(resource, alias, slug, case=self)

    def values_of(self, resource, alias, slug="analysis"):
        node = self.nodes[(slug, alias)]
        return [
            t.data.get(str(node.nodeid)) for t in self.tiles_of(resource, alias, slug)
        ]

    def only_text(self, value, language="en"):
        return value[language]["value"]


class WriteCase(WriteFixtures, PlanCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.build_write_nodes()


class NewRowTests(WriteCase):
    def test_a_new_row_becomes_a_draft_analysis_with_its_author(self):
        run = self.writing()
        row = self.new_row(run)
        result = self.write(run, row)
        self.assertEqual((result.state, result.error), ("written", ""))
        found = self.row_now(row)
        analysis = ResourceInstance.objects.get(pk=found.written["analysis"])
        self.assertEqual(found.state, "written")
        self.assertEqual(str(found.analysis_id), str(analysis.pk))
        self.assertEqual(analysis.principaluser_id, self.user.id)
        self.assertEqual(str(analysis.resource_instance_lifecycle_state_id), DRAFT)
        self.assertEqual(
            str(creation.creators_of([analysis.pk])[str(analysis.pk)]),
            str(self.user.id),
        )
        self.assertFalse(
            EditLog.objects.filter(resourceinstanceid=analysis.pk)
            .filter(userid__in=("", None))
            .exists()
        )

    def test_the_edit_log_names_the_user_and_the_transaction_of_the_run(self):
        run = self.writing()
        row = self.new_row(run, statement=None)
        self.write(run, row)
        analysis = self.row_now(row).written["analysis"]
        rows = list(EditLog.objects.filter(resourceinstanceid=analysis))
        self.assertEqual(sorted({r.edittype for r in rows}), ["create", "tile create"])
        self.assertEqual({str(r.userid) for r in rows}, {str(self.user.id)})
        self.assertEqual(
            {str(r.transactionid) for r in rows}, {str(run.transaction_id)}
        )
        self.assertEqual(
            len([r for r in rows if r.edittype == "tile create"]),
            len(self.row_now(row).written["tiles"]),
        )

    def test_a_note_is_stored_in_the_run_language_and_counted_to_translate(self):
        run = self.writing()
        row = self.new_row(run, note="upper margin")
        bare = self.new_row(run, code="X04", folio="13r")
        self.write(run, row)
        self.write(run, bare)
        self.assertEqual(self.row_now(row).written["to_translate"], 1)
        self.assertEqual(self.row_now(bare).written["to_translate"], 0)
        analysis = self.row_now(row).written["analysis"]
        stored = [
            {language: found["value"] for language, found in value.items()}
            for value in self.values_of(analysis, "content_of_statement")
        ]
        self.assertIn({"en": "upper margin"}, stored)

    def test_the_tiles_hold_the_values_of_the_plan_in_their_stored_form(self):
        run = self.writing()
        row = self.new_row(run, note="upper margin")
        self.write(run, row)
        analysis = self.row_now(row).written["analysis"]
        (name,) = self.values_of(analysis, "label_of_name")
        self.assertEqual(
            name,
            {
                "en": {"value": "X03 - f12v", "direction": "ltr"},
                "fr": {"value": "X03 - f12v", "direction": "ltr"},
            },
        )
        (technique,) = self.values_of(analysis, "analysis_technique_used")
        self.assertEqual(
            technique[0]["labels"][0]["list_item_id"], self.technique_ids[0]
        )
        (observed,) = self.values_of(analysis, "component_observed")
        self.assertEqual([r["resourceId"] for r in observed], [str(self.document.pk)])
        self.assertEqual(
            {"relationship", "inverseRelationship"} < set(observed[0]), True
        )
        (start,) = self.values_of(analysis, "analysis_start_date")
        self.assertEqual(start, "2026-02-12")
        statements = self.tiles_of(analysis, "content_of_statement")
        self.assertEqual([t.sortorder for t in statements], [0, 1])
        node = str(self.nodes[("analysis", "content_of_statement")].nodeid)
        self.assertEqual(self.only_text(statements[1].data[node]), "upper margin")

    def test_every_node_of_a_written_nodegroup_is_present(self):
        run = self.writing()
        row = self.new_row(run)
        self.write(run, row)
        analysis = self.row_now(row).written["analysis"]
        (tile,) = self.tiles_of(analysis, "component_observed")
        self.assertEqual(
            set(tile.data),
            {
                str(self.nodes[("analysis", a)].nodeid)
                for a in ("component_observed", "literal_location_of_analysis")
            },
        )
        self.assertIsNone(
            tile.data[
                str(self.nodes[("analysis", "literal_location_of_analysis")].nodeid)
            ]
        )

    def test_no_tile_is_a_provisional_edit_for_a_non_reviewer(self):
        run = self.writing()
        row = self.new_row(run)
        self.write(run, row)
        written = self.row_now(row).written
        tiles = TileModel.objects.filter(pk__in=[t["id"] for t in written["tiles"]])
        self.assertEqual(tiles.count(), len(written["tiles"]))
        for tile in tiles:
            self.assertTrue(any(v is not None for v in tile.data.values()))
            self.assertFalse(tile.provisionaledits)

    def test_the_journal_names_every_tile_with_its_digest(self):
        run = self.writing()
        row = self.new_row(run, point="blue 1", sample=True)
        self.write(run, row)
        written = self.row_now(row).written
        self.assertEqual(written["action"], "create")
        self.assertEqual(
            [r["model"] for r in written["resources"]], ["sample", "analysis"]
        )
        self.assertEqual(written["fills"], [])
        self.assertEqual(set(written["digests"]), {t["id"] for t in written["tiles"]})
        for entry in written["tiles"]:
            tile = TileModel.objects.get(pk=entry["id"])
            self.assertEqual(written["digests"][entry["id"]], digest(tile.data))
            self.assertEqual(str(tile.resourceinstance_id), entry["resource"])
        self.assertEqual(
            written["spot"], {"key": "12v|blue 1", "identifier": "f12v-P04"}
        )
        self.assertEqual(written["embargo"], [])

    def test_the_journal_says_whether_the_row_targeted_the_whole_document(self):
        run = self.writing(components=self.create_component())
        whole = self.new_row(run)
        placed = self.new_row(run, word="lettrine", code="X04")
        self.write(run, whole)
        self.write(run, placed)
        self.assertIs(self.row_now(whole).written["whole_document"], True)
        self.assertIs(self.row_now(placed).written["whole_document"], False)

    def test_the_relation_rows_exist(self):
        run = self.writing(components=self.create_component())
        row = self.new_row(run, word="lettrine", point="blue 1", sample=True)
        self.write(run, row)
        by_model = {r["model"]: r["id"] for r in self.row_now(row).written["resources"]}
        links = {
            (str(x.from_resource_id), str(x.to_resource_id))
            for x in ResourceXResource.objects.all()
        }
        self.assertIn((by_model["analysis"], by_model["component"]), links)
        self.assertIn((by_model["analysis"], by_model["sample"]), links)
        self.assertIn((by_model["sample"], by_model["component"]), links)
        self.assertIn((by_model["component"], str(self.document.pk)), links)

    def test_the_zone_is_stored_with_its_stamp(self):
        run = self.writing()
        row = self.new_row(run, position=position())
        self.write(run, row)
        analysis = self.row_now(row).written["analysis"]
        (zone,) = self.values_of(analysis, "literal_location_of_analysis")
        (feature,) = zone["features"]
        for key in ("msUnit", "msImageWidth", "msImageHeight", "msFrame"):
            self.assertIn(key, feature["properties"])
        self.assertEqual(feature["properties"]["msFrame"], "read")

    def test_a_row_with_two_frames_stores_two_features_in_one_zone_tile(self):
        run = self.writing()
        frames = [frame_of(), frame_of(SERVICE_B, width=750, height=1000)]
        row = self.new_row(run, position={"frames": frames})
        both = mock.patch.object(
            plan.geometry,
            "document_canvases",
            return_value=(MANIFEST, [CANVAS, CANVAS_B]),
        )
        with both:
            ctx = plan.context(run, {SERVICE: FRAME, SERVICE_B: FRAME_B})
        self.write(run, row, ctx)
        analysis = self.row_now(row).written["analysis"]
        (zone,) = self.values_of(analysis, "literal_location_of_analysis")
        first, second = zone["features"]
        self.assertEqual(
            (first["properties"]["canvas"], second["properties"]["canvas"]),
            (SERVICE, SERVICE_B),
        )
        self.assertEqual(
            (first["properties"]["msUnit"], second["properties"]["msUnit"]), (32, 16)
        )

    def test_a_point_and_a_rectangle_on_one_page_are_stored_as_two_features(self):
        run = self.writing()
        row = self.new_row(
            run, position={"frames": [position(), frame_of(), position(x=300, y=400)]}
        )
        self.write(run, row)
        analysis = self.row_now(row).written["analysis"]
        (zone,) = self.values_of(analysis, "literal_location_of_analysis")
        self.assertEqual(
            [f["geometry"]["type"] for f in zone["features"]],
            ["Point", "Polygon", "Point"],
        )
        self.assertEqual(
            {f["properties"]["canvas"] for f in zone["features"]}, {SERVICE}
        )

    def test_a_created_component_is_written_with_the_zone_of_its_export(self):
        zone = export_zone()
        run = self.writing(
            components=self.create_component(),
            component_zones=[zone],
            confirmed_zones=checked_zones(zone),
        )
        row = self.new_row(run, word="lettrine")
        self.write(run, row)
        written = self.row_now(row).written
        component = next(
            r["id"] for r in written["resources"] if r["model"] == "component"
        )
        (zone,) = self.values_of(component, "location_in_document", "component")
        (feature,) = zone["features"]
        self.assertEqual(feature["properties"]["msFrame"], "read")
        self.assertEqual(feature["geometry"]["type"], "Polygon")
        (tile,) = self.tiles_of(component, "location_in_document", "component")
        self.assertIn(
            str(tile.pk), [t["id"] for t in written["tiles"] if t["role"] == "location"]
        )

    def test_a_component_zone_nobody_checked_is_not_written(self):
        run = self.writing(
            components=self.create_component(), component_zones=[export_zone()]
        )
        row = self.new_row(run, word="lettrine")
        self.write(run, row)
        written = self.row_now(row).written
        component = next(
            r["id"] for r in written["resources"] if r["model"] == "component"
        )
        self.assertEqual(
            list(self.tiles_of(component, "location_in_document", "component")), []
        )

    def test_the_sample_gets_its_own_zone(self):
        run = self.writing()
        row = self.new_row(run, position=position(), sample=True, point="blue 1")
        self.write(run, row)
        sample = next(
            r["id"]
            for r in self.row_now(row).written["resources"]
            if r["model"] == "sample"
        )
        (zone,) = self.values_of(
            sample, "location_in_object_of_sampling_taking", "sample"
        )
        self.assertEqual(len(zone["features"]), 1)
        (taking,) = self.tiles_of(
            sample, "location_in_object_of_sampling_taking", "sample"
        )
        self.assertEqual(
            [
                r["resourceId"]
                for r in taking.data[
                    str(self.nodes[("sample", "sampling_taking_from_object")].nodeid)
                ]
            ],
            [str(self.document.pk)],
        )

    def test_the_second_row_of_a_group_reuses_the_component(self):
        run = self.writing(components=self.create_component())
        first = self.new_row(run, word="lettrine")
        second = self.new_row(run, word="lettrine", code="X04")
        ctx = self.ctx(run)
        self.write(run, first, ctx)
        self.write(run, second, ctx)
        made = [
            r
            for row in (first, second)
            for r in self.row_now(row).written["resources"]
            if r["model"] == "component"
        ]
        self.assertEqual(len(made), 1)
        (observed_1,) = self.values_of(
            self.row_now(first).written["analysis"], "component_observed"
        )
        (observed_2,) = self.values_of(
            self.row_now(second).written["analysis"], "component_observed"
        )
        self.assertEqual(
            {observed_1[0]["resourceId"], observed_2[0]["resourceId"]}, {made[0]["id"]}
        )

    def test_a_context_built_before_the_other_row_wrote_still_reuses_its_component(
        self,
    ):
        run = self.writing(components=self.create_component())
        first = self.new_row(run, word="lettrine")
        second = self.new_row(run, word="lettrine", code="X04")
        stale = self.ctx(run)
        self.write(run, first)
        self.write(run, second, stale)
        self.assertEqual(
            [r["model"] for r in self.row_now(second).written["resources"]],
            ["analysis"],
        )
        self.assertEqual(
            writer.created(run, "component", "12v|lettrine"),
            self.row_now(first).written["resources"][0]["id"],
        )

    def test_created_finds_nothing_for_a_row_that_was_undone(self):
        run = self.writing(components=self.create_component())
        row = self.new_row(run, word="lettrine")
        self.write(run, row)
        AnalysisRow.objects.filter(pk=row.pk).update(state="undone")
        self.assertIsNone(writer.created(run, "component", "12v|lettrine"))


class StoredAnalysisTests(WriteCase):
    def completing(self, run, **cells):
        cells.setdefault("technique", "xrf")
        cells.setdefault("code", "X05")
        cells.setdefault("folio", "12v")
        return self.row(run, analysis_id=self.stored_analysis.pk, **cells)

    def setUp(self):
        super().setUp()
        self.stored_analysis = self.new_resource("analysis", "X05 - f12v")
        self.tile(self.stored_analysis, "component_observed", self.refs(self.document))
        self.tile(self.stored_analysis, "analysis_start_date", "2025-11-03")
        TileModel.objects.filter(
            pk=self.tiles_of(self.stored_analysis, "label_of_name")[0].pk
        ).update(
            data={
                str(
                    self.nodes[("analysis", "label_of_name")].nodeid
                ): self.string_value("X05 - f12v", "X05 - f12v")
            }
        )

    def test_a_filled_field_is_left_as_it_was(self):
        run = self.writing()
        row = self.completing(run, date="2026-02-12")
        result = self.write(run, row)
        self.assertEqual(result.state, "written")
        self.assertEqual(
            self.values_of(self.stored_analysis, "analysis_start_date"), ["2025-11-03"]
        )
        written = self.row_now(row).written
        self.assertEqual(written["fills"], [])
        self.assertEqual(written["action"], "nothing")

    def test_an_empty_node_of_a_stored_tile_is_filled_and_the_old_data_kept(self):
        run = self.writing()
        zone_tile = self.tiles_of(self.stored_analysis, "component_observed")[0]
        old = dict(zone_tile.data)
        row = self.completing(run, position=position())
        self.write(run, row)
        written = self.row_now(row).written
        self.assertEqual(written["action"], "complete")
        (fill,) = written["fills"]
        self.assertEqual(fill["tile"], str(zone_tile.pk))
        self.assertEqual(fill["resource"], str(self.stored_analysis.pk))
        self.assertEqual(fill["old"], old)
        stored = TileModel.objects.get(pk=zone_tile.pk)
        self.assertEqual(written["digests"][str(zone_tile.pk)], digest(stored.data))
        zone_node = str(self.nodes[("analysis", "literal_location_of_analysis")].nodeid)
        self.assertEqual(len(stored.data[zone_node]["features"]), 1)
        node = str(self.nodes[("analysis", "component_observed")].nodeid)
        self.assertEqual(
            [r["resourceId"] for r in stored.data[node]],
            [r["resourceId"] for r in old[node]],
        )
        edit = EditLog.objects.get(
            tileinstanceid=str(zone_tile.pk), transactionid=run.transaction_id
        )
        self.assertEqual(
            (edit.edittype, str(edit.userid)), ("tile edit", str(self.user.id))
        )

    def test_a_missing_language_of_a_name_is_added_never_replaced(self):
        run = self.writing()
        TileModel.objects.filter(
            pk=self.tiles_of(self.stored_analysis, "label_of_name")[0].pk
        ).update(
            data={
                str(self.nodes[("analysis", "label_of_name")].nodeid): {
                    "en": {"value": "Mine", "direction": "ltr"}
                }
            }
        )
        row = self.completing(run)
        self.write(run, row)
        (name,) = self.values_of(self.stored_analysis, "label_of_name")
        self.assertEqual(name["en"]["value"], "Mine")
        self.assertEqual(name["fr"]["value"], "X05 - f12v")

    def test_a_field_filled_between_plan_and_write_is_left(self):
        run = self.writing()
        run.project_id = self.p1.pk
        run.save()
        row = self.completing(run)
        ctx = self.ctx(run)
        self.assertTrue(plan.plan_row(ctx, row).ops_for("project"))
        self.tile(self.stored_analysis, "analysis_by_project", self.refs(self.p1))
        stale = self.ctx(run)
        stale.tiles[str(self.stored_analysis.pk)].clear()
        result = self.write(run, row, stale)
        self.assertEqual(result.state, "written")
        (project,) = self.values_of(self.stored_analysis, "analysis_by_project")
        self.assertEqual([r["resourceId"] for r in project], [str(self.p1.pk)])
        self.assertEqual(self.row_now(row).written["tiles"], [])

    def test_a_node_filled_after_the_plan_is_not_overwritten_by_its_fill(self):
        run = self.writing()
        row = self.completing(run, position=position())
        ctx = self.ctx(run)
        (observed,) = self.tiles_of(self.stored_analysis, "component_observed")
        zone_node = str(self.nodes[("analysis", "literal_location_of_analysis")].nodeid)
        theirs = {"type": "FeatureCollection", "features": [{"id": "theirs"}]}
        data = dict(observed.data)
        data[zone_node] = theirs
        TileModel.objects.filter(pk=observed.pk).update(data=data)
        with mock.patch.object(writer, "_reload_tiles"):
            result = self.write(run, row, ctx)
        self.assertEqual(result.state, "written")
        self.assertEqual(TileModel.objects.get(pk=observed.pk).data[zone_node], theirs)
        self.assertEqual(self.row_now(row).written["fills"], [])
        self.assertFalse(
            EditLog.objects.filter(
                tileinstanceid=str(observed.pk), transactionid=run.transaction_id
            ).exists()
        )

    def test_a_tile_added_for_a_missing_card(self):
        run = self.writing()
        row = self.completing(run, date="2025-11-03")
        run.project_id = self.p1.pk
        run.save()
        self.write(run, row)
        (project,) = self.values_of(self.stored_analysis, "analysis_by_project")
        self.assertEqual([r["resourceId"] for r in project], [str(self.p1.pk)])
        (entry,) = self.row_now(row).written["tiles"]
        self.assertEqual(
            (entry["role"], entry["resource"]),
            ("project", str(self.stored_analysis.pk)),
        )
        edit = EditLog.objects.get(tileinstanceid=entry["id"])
        self.assertNotEqual(edit.note, "resource creation")


class SeveralTargetsTests(WriteCase):
    def links_of(self, analysis):
        return sorted(
            str(x.to_resource_id)
            for x in ResourceXResource.objects.filter(from_resource_id=analysis)
            if x.tile_id
            and str(x.tile.nodegroup_id)
            == str(self.nodes[("analysis", "component_observed")].nodegroup_id)
        )

    def test_a_created_analysis_with_two_targets_has_one_relation_row_each(self):
        for bulk in (False, True):
            with (
                self.subTest(bulk=bulk),
                override_settings(ANALYSIS_BATCH_BULK_WRITE=bulk),
            ):
                self.second = str(self.part.pk)
                run = self.writing()
                row = self.new_row(run, code=f"X1{int(bulk)}")
                with two_targets(self):
                    result = self.write(run, row)
                self.assertEqual((result.state, result.error), ("written", ""))
                analysis = self.row_now(row).written["analysis"]
                (observed,) = self.values_of(analysis, "component_observed")
                self.assertEqual(
                    [r["resourceId"] for r in observed],
                    [str(self.document.pk), str(self.part.pk)],
                )
                self.assertEqual(
                    self.links_of(analysis),
                    sorted([str(self.document.pk), str(self.part.pk)]),
                )

    def test_a_stored_analysis_with_two_components_keeps_both_when_completed(self):
        other = self.new_resource("component", "Other")
        self.tile(other, "item_visual_is_part_of_document", self.refs(self.document))
        analysis = self.new_resource("analysis", "X05 - f12v")
        self.tile(analysis, "component_observed", self.refs(other, self.part))
        run = self.writing()
        row = self.row(
            run,
            analysis_id=analysis.pk,
            technique="xrf",
            folio="12v",
            position=position(),
        )
        self.write(run, row)
        written = self.row_now(row).written
        self.assertEqual(len(written["fills"]), 1)
        (observed,) = self.values_of(analysis, "component_observed")
        self.assertEqual(
            [r["resourceId"] for r in observed], [str(other.pk), str(self.part.pk)]
        )
        self.assertEqual(
            self.links_of(analysis), sorted([str(other.pk), str(self.part.pk)])
        )


class EmbargoTests(WriteCase):
    def visible(self):
        return visible_set(anonymous_user())

    @override_settings(
        SHARED_RECORD_GRAPH_SLUGS=("document", "component", "group", "person", "place")
    )
    def test_under_embargo_the_visitor_cannot_read_the_analysis_and_can_read_the_component(
        self,
    ):
        run = self.writing(components=self.create_component(), embargo=True)
        row = self.new_row(run, word="lettrine", sample=True, point="blue 1")
        self.write(run, row)
        written = self.row_now(row).written
        by_model = {r["model"]: r["id"] for r in written["resources"]}
        self.assertEqual(
            sorted(written["embargo"]),
            sorted([by_model["analysis"], by_model["sample"]]),
        )
        from manuspectrum.utils.public_visibility import forget_visibility

        forget_visibility()
        visible = self.visible()
        self.assertNotIn(by_model["analysis"], visible.analyses)
        self.assertIn(by_model["component"], visible.components)
        visitor = anonymous_user()
        self.assertFalse(
            user_can_read_resource(
                visitor, resource=ResourceInstance.objects.get(pk=by_model["analysis"])
            )
        )
        self.assertTrue(
            user_can_read_resource(
                visitor, resource=ResourceInstance.objects.get(pk=by_model["component"])
            )
        )
        rows = Embargo.objects.filter(resourceinstance_id__in=written["embargo"])
        self.assertEqual(rows.count(), 2)
        self.assertEqual({r.set_by_id for r in rows}, {self.user.id})

    def test_without_embargo_the_analysis_is_visible_to_the_visitor(self):
        run = self.writing()
        row = self.new_row(run)
        self.write(run, row)
        from manuspectrum.utils.public_visibility import forget_visibility

        forget_visibility()
        self.assertIn(self.row_now(row).written["analysis"], self.visible().analyses)
        self.assertFalse(Embargo.objects.exists())

    def test_a_stored_analysis_is_never_embargoed(self):
        run = self.writing(embargo=True)
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        row = self.row(
            run, analysis_id=stored.pk, date="2026-02-12", technique="xrf", code="X05"
        )
        self.write(run, row)
        self.assertEqual(self.row_now(row).written["embargo"], [])
        self.assertFalse(Embargo.objects.exists())


class RefusalTests(WriteCase):
    def test_a_deleted_component_fails_that_row_only(self):
        run = self.writing(
            components={
                "12v|lettrine": {"action": "existing", "component": str(self.part.pk)}
            }
        )
        bad = self.new_row(run, word="lettrine")
        good = self.new_row(run, code="X04")
        ctx = self.ctx(run)
        self.part.delete()
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        first = self.write(run, bad, ctx)
        self.assertEqual((first.state, first.error), ("failed", "target_missing"))
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )
        second = self.write(run, good, ctx)
        self.assertEqual(second.state, "written")
        self.assertEqual(
            (self.row_now(bad).state, self.row_now(bad).error),
            ("failed", "target_missing"),
        )

    def test_a_missing_analysis_fails_with_analysis_missing(self):
        run = self.writing()
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        row = self.row(
            run, analysis_id=stored.pk, date="2026-02-12", technique="xrf", code="X05"
        )
        ctx = self.ctx(run)
        stored.delete()
        result = self.write(run, row, ctx)
        self.assertEqual((result.state, result.error), ("failed", "analysis_missing"))

    def test_an_analysis_no_longer_editable_fails_with_not_editable(self):
        run = self.writing()
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        row = self.row(
            run, analysis_id=stored.pk, date="2026-02-12", technique="xrf", code="X05"
        )
        ctx = self.ctx(run)
        self.assertTrue(ctx.cards[str(stored.pk)].editable)
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.user, stored)
        before = TileModel.objects.count()
        result = self.write(run, row, ctx)
        self.assertEqual((result.state, result.error), ("failed", "not_editable"))
        self.assertEqual(TileModel.objects.count(), before)

    def test_a_user_without_write_on_a_nodegroup_writes_nothing(self):
        run = self.writing()
        row = self.new_row(run)
        ctx = self.ctx(run)
        ctx.writable.discard(
            str(self.nodes[("analysis", "analysis_technique_used")].nodegroup_id)
        )
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        result = self.write(run, row, ctx)
        self.assertEqual((result.state, result.error), ("failed", "not_editable"))
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )

    def test_a_model_the_user_may_not_create_writes_nothing(self):
        run = self.writing()
        row = self.new_row(run)
        ctx = self.ctx(run)
        ctx.creatable.discard(str(self.graphs["analysis"].pk))
        result = self.write(run, row, ctx)
        self.assertEqual((result.state, result.error), ("failed", "not_creatable"))

    def test_a_list_item_that_is_gone_fails_the_row_with_list_item_missing(self):
        run = self.writing()
        row = self.new_row(run)
        ctx = self.ctx(run)
        from arches.extensions.controlled_lists.models import ListItem

        ListItem.objects.filter(pk=self.technique_ids[0]).delete()
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        result = self.write(run, row, ctx)
        self.assertEqual((result.state, result.error), ("failed", "list_item_missing"))
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )

    def test_a_blocked_row_is_refused_as_not_ready(self):
        run = self.writing()
        row = self.new_row(run, technique=None)
        result = self.write(run, row)
        self.assertEqual((result.state, result.error), ("failed", "not_ready"))

    @override_settings(ANALYSIS_BATCH_BULK_WRITE=False)
    def test_a_failed_row_leaves_no_resource_and_no_tile(self):
        run = self.writing(components=self.create_component())
        row = self.new_row(run, word="lettrine", sample=True, point="blue 1")
        ctx = self.ctx(run)
        real = writer._save_tile
        calls = []

        def third_fails(run, tile, journal, role):
            calls.append(role)
            if len(calls) == 3:
                raise RuntimeError("boom")
            return real(run, tile, journal, role)

        before = (
            TileModel.objects.count(),
            ResourceInstance.objects.count(),
            EditLog.objects.count(),
            ResourceXResource.objects.count(),
        )
        with mock.patch.object(writer, "_save_tile", third_fails):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                result = self.write(run, row, ctx)
        self.assertEqual((result.state, result.error), ("failed", "write_failed"))
        self.assertEqual(
            (
                TileModel.objects.count(),
                ResourceInstance.objects.count(),
                EditLog.objects.count(),
                ResourceXResource.objects.count(),
            ),
            before,
        )
        self.assertEqual(self.row_now(row).written, {})
        self.assertEqual(ctx.resolved, {})
        self.assertEqual(ctx.planned_components, set())
        self.assertEqual(ctx.planned_spots, {})

    @override_settings(ANALYSIS_BATCH_BULK_WRITE=False)
    def test_a_failed_row_does_not_stop_the_next_one_from_planning_its_component(self):
        run = self.writing(components=self.create_component())
        first = self.new_row(run, word="lettrine")
        second = self.new_row(run, word="lettrine", code="X04")
        ctx = self.ctx(run)
        real = writer._save_tile
        failing = {"on": True}

        def maybe(run, tile, journal, role):
            if failing["on"] and role == "technique":
                raise RuntimeError("boom")
            return real(run, tile, journal, role)

        with mock.patch.object(writer, "_save_tile", maybe):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.assertEqual(self.write(run, first, ctx).state, "failed")
            failing["on"] = False
            self.assertEqual(self.write(run, second, ctx).state, "written")
        models = [r["model"] for r in self.row_now(second).written["resources"]]
        self.assertEqual(models, ["component", "analysis"])

    @override_settings(ANALYSIS_BATCH_BULK_WRITE=False)
    def test_the_time_limit_rolls_the_row_back_and_leaves_it_ready(self):
        run = self.writing()
        row = self.new_row(run)
        ctx = self.ctx(run)
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        real = writer._save_tile
        count = []

        def slow(run, tile, journal, role):
            count.append(role)
            if len(count) == 2:
                raise SoftTimeLimitExceeded()
            return real(run, tile, journal, role)

        with mock.patch.object(writer, "_save_tile", slow):
            with self.assertRaises(SoftTimeLimitExceeded):
                self.write(run, row, ctx)
        self.assertEqual(self.row_now(row).state, "ready")
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )
        self.assertEqual(ctx.resolved, {})
        self.assertEqual(self.write(run, row, ctx).state, "written")


class HiddenSinceTests(WriteCase):
    def hide(self, resource):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, resource)
        caches["user_permission"].clear()

    def assert_refused(self, run, row, ctx, error):
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        result = self.write(run, row, ctx)
        self.assertEqual((result.state, result.error), ("failed", error))
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )

    def test_a_component_hidden_since_the_plan_is_not_written_to(self):
        run = self.writing(
            components={
                "12v|lettrine": {"action": "existing", "component": str(self.part.pk)}
            }
        )
        row = self.new_row(run, word="lettrine")
        ctx = self.ctx(run)
        self.hide(self.part)
        self.assert_refused(run, row, ctx, "target_missing")

    def test_a_sample_hidden_since_the_plan_is_not_linked(self):
        sample = self.new_resource("sample", "Stored sample")
        self.tile(
            sample,
            "sampling_taking_from_object",
            self.refs(self.document),
            slug="sample",
        )
        run = self.writing()
        row = self.new_row(run, sample={"resource": str(sample.pk)})
        ctx = self.ctx(run)
        self.hide(sample)
        self.assert_refused(run, row, ctx, "target_missing")

    def test_a_document_hidden_since_the_plan_writes_nothing(self):
        run = self.writing()
        row = self.new_row(run)
        ctx = self.ctx(run)
        self.hide(self.document)
        self.assert_refused(run, row, ctx, "target_missing")

    def test_an_analysis_hidden_since_the_dry_run_is_not_completed(self):
        run = self.writing()
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        row = self.row(
            run, analysis_id=stored.pk, date="2026-02-12", technique="xrf", code="X05"
        )
        ctx = self.ctx(run)
        self.hide(stored)
        self.assert_refused(run, row, ctx, "not_editable")

    def test_the_hidden_set_is_read_once_for_the_rows_of_a_chunk(self):
        run = self.writing()
        rows = [self.new_row(run, code=f"X{n:02d}", point=f"p{n}") for n in range(3)]
        ctx = self.ctx(run)
        with mock.patch.object(
            files_writer,
            "hidden_resource_ids",
            wraps=files_writer.hidden_resource_ids,
        ) as spy:
            for row in rows:
                self.assertEqual(self.write(run, row, ctx).state, "written")
        self.assertEqual(spy.call_count, 1)


class GateTests(WriteCase):
    def test_a_run_that_is_not_writing_writes_nothing(self):
        run = self.run_of()
        row = self.new_row(run)
        before = ResourceInstance.objects.count()
        result = self.write(run, row)
        self.assertEqual((result.state, result.error), ("ready", ""))
        self.assertEqual(ResourceInstance.objects.count(), before)

    def test_a_row_that_is_not_ready_is_skipped(self):
        run = self.writing()
        row = self.new_row(run)
        self.assertEqual(self.write(run, row).state, "written")
        before = ResourceInstance.objects.count()
        again = self.write(run, row)
        self.assertEqual(again.state, "written")
        self.assertEqual(ResourceInstance.objects.count(), before)

    def test_the_resources_created_and_touched_join_touched_on_commit(self):
        run = self.writing()
        row = self.new_row(run)
        touched = set()
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            writer.write_row(run, row.pk, self.ctx(run), touched)
        self.assertEqual(touched, set())
        for callback in callbacks:
            callback()
        self.assertEqual(touched, {self.row_now(row).written["analysis"]})


class TileDataTests(WriteCase):
    def op(self, **kwargs):
        return plan.Op(**{"kind": "tile", "model": "analysis", "role": "x", **kwargs})

    def test_texts_resources_dates_items_and_zones_take_the_stored_form(self):
        run = self.writing()
        ctx = self.ctx(run)
        resolve = lambda ref: ref
        op = self.op(
            resource="r",
            values={"start": "2026-02-12", "end": "2026-02-13"},
        )
        data = writer.tile_data(ctx, op, resolve)
        self.assertEqual(sorted(v for v in data.values()), ["2026-02-12", "2026-02-13"])
        zone = {"id": "f", "type": "Feature"}
        data = writer.tile_data(
            ctx,
            self.op(resource="r", values={"target": str(self.part.pk), "zone": zone}),
            resolve,
        )
        self.assertIn({"type": "FeatureCollection", "features": [zone]}, data.values())
        self.assertIn(
            [
                {
                    "resourceId": str(self.part.pk),
                    "relationship": "",
                    "inverseRelationship": "",
                    "resourceXresourceId": "",
                }
            ],
            data.values(),
        )
        data = writer.tile_data(
            ctx,
            self.op(resource="r", values={"target": str(self.part.pk), "zone": None}),
            resolve,
        )
        self.assertIsNone(
            data[str(self.nodes[("analysis", "literal_location_of_analysis")].nodeid)]
        )

    def test_a_placeholder_is_resolved_through_the_resolver(self):
        ctx = self.ctx(self.writing())
        data = writer.tile_data(
            ctx,
            self.op(resource="r", values={"sample_used": "new:sample:k"}),
            {"new:sample:k": "abc"}.__getitem__,
        )
        self.assertEqual(list(data.values())[0][0]["resourceId"], "abc")

    def test_a_missing_list_item_is_a_refusal(self):
        ctx = self.ctx(self.writing())
        with self.assertRaises(writer.Refused) as caught:
            writer.tile_data(
                ctx,
                self.op(resource="r", values={"technique": str(uuid.uuid4())}),
                lambda ref: ref,
            )
        self.assertEqual(caught.exception.code, "list_item_missing")

    def test_a_list_item_is_read_once_per_chunk(self):
        ctx = self.ctx(self.writing())
        op = self.op(resource="r", values={"technique": self.technique_ids[0]})
        writer.tile_data(ctx, op, lambda ref: ref)
        with CaptureQueriesContext(connection) as seen:
            writer.tile_data(ctx, op, lambda ref: ref)
        self.assertEqual(len(seen), 0)


class CostTests(WriteCase):
    def test_writing_the_ninth_row_costs_the_queries_of_the_second(self):
        run = self.writing(components=self.create_component())
        rows = [self.new_row(run, word="lettrine", code=f"X{n:02d}") for n in range(9)]
        ctx = self.ctx(run)
        counts = []
        for row in rows:
            with self.captureOnCommitCallbacks(execute=True):
                with CaptureQueriesContext(connection) as seen:
                    writer.write_row(run, row.pk, ctx, set())
            counts.append(len(seen))
        print("queries per row of a chunk:", counts)
        self.assertGreater(counts[1], 20)
        self.assertEqual(counts[1], counts[8])


class ConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        WriteCase.setUpTestData()
        self.case = WriteCase("setUp")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_two_runs_completing_the_same_analysis_add_the_project_once(self):
        case = self.case
        stored = case.new_resource("analysis", "X05 - f12v")
        case.tile(stored, "component_observed", case.refs(case.document))
        case.tile(stored, "analysis_start_date", "2025-11-03")
        runs, rows, contexts = [], [], []
        for _ in range(2):
            run = case.writing()
            run.project_id = case.p1.pk
            run.save()
            rows.append(
                case.row(
                    run,
                    analysis_id=stored.pk,
                    technique="xrf",
                    code="X05",
                    folio="12v",
                )
            )
            runs.append(run)
        contexts = [case.ctx(run) for run in runs]
        meeting = threading.Barrier(2)
        met = []
        real = writer._execute

        def together(run, ctx, row, fresh):
            try:
                meeting.wait(timeout=1.5)
                met.append(True)
            except threading.BrokenBarrierError:
                pass
            return real(run, ctx, row, fresh)

        def go(index):
            try:
                return writer.write_row(
                    runs[index], rows[index].pk, contexts[index], set()
                )
            finally:
                connection.close()

        with mock.patch.object(writer, "_execute", together):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(go, range(2)))
        self.assertEqual([r.state for r in results], ["written", "written"])
        self.assertEqual(len(case.tiles_of(stored, "analysis_by_project")), 1)
        self.assertEqual(
            sorted(
                AnalysisRow.objects.filter(run__in=runs).values_list("state", flat=True)
            ),
            ["written", "written"],
        )
        journals = [AnalysisRow.objects.get(pk=r.pk).written for r in rows]
        self.assertEqual(sorted(len(j["tiles"]) for j in journals), [0, 1])


class NestedCardTests(WriteCase):
    def reparent(self, child, parent):
        NodeGroup.objects.filter(pk=self.nodes[child].nodegroup_id).update(
            parentnodegroup_id=self.nodes[parent].nodegroup_id
        )

    def test_the_taking_date_of_a_created_sample_hangs_under_its_taking_tile(self):
        run = self.writing()
        row = self.new_row(run, point="blue 1", sample=True)
        self.write(run, row)
        sample = next(
            r["id"]
            for r in self.row_now(row).written["resources"]
            if r["model"] == "sample"
        )
        (taking,) = self.tiles_of(
            sample, "location_in_object_of_sampling_taking", "sample"
        )
        (date,) = self.tiles_of(sample, "date_start_of_of_sample_taking", "sample")
        self.assertEqual(
            (str(date.parenttile_id), taking.parenttile_id),
            (str(taking.pk), None),
        )

    def test_a_tile_added_to_a_stored_resource_hangs_under_its_stored_parent(self):
        self.reparent(
            ("analysis", "analysis_start_date"), ("analysis", "component_observed")
        )
        stored = self.new_resource("analysis", "X07 - f12v")
        (parent,) = [self.tile(stored, "component_observed", self.refs(self.document))]
        run = self.writing()
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X07",
            folio="12v",
            date="2026-02-12",
        )
        self.write(run, row)
        (date,) = self.tiles_of(stored, "analysis_start_date")
        self.assertEqual(str(date.parenttile_id), str(parent.pk))
        written = self.row_now(row).written
        self.assertEqual([t["role"] for t in written["tiles"]], ["date"])

    def test_a_missing_parent_is_a_blank_tile_the_row_journals_and_the_plan_shows(
        self,
    ):
        group = NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="1")
        node = Node.objects.create(
            nodeid=uuid.uuid4(),
            graph=self.graphs["sample"],
            nodegroup=group,
            name="wrapper",
            alias="wrapper",
            datatype="string",
            istopnode=False,
        )
        NodeGroup.objects.filter(
            pk=self.nodes[("sample", "date_start_of_of_sample_taking")].nodegroup_id
        ).update(parentnodegroup_id=group.pk)
        CardModel.objects.create(
            cardid=uuid.uuid4(),
            name="wrapper",
            graph=self.graphs["sample"],
            nodegroup=group,
            active=True,
            visible=True,
        )
        publish_graph(self.graphs["sample"])
        run = self.writing()
        row = self.new_row(run, point="blue 1", sample=True)
        shown = plan.plan_row(self.ctx(run), row)
        self.assertEqual(
            [op.role for op in shown.ops if op.model == "sample" and op.kind == "tile"],
            ["name", "taking", "parent", "taking_date"],
        )
        self.write(run, row)
        written = self.row_now(row).written
        sample = next(r["id"] for r in written["resources"] if r["model"] == "sample")
        (blank,) = TileModel.objects.filter(
            resourceinstance_id=sample, nodegroup_id=group.pk
        )
        self.assertEqual(blank.data, {str(node.pk): None})
        self.assertIn(
            {"id": str(blank.pk), "resource": sample, "role": "parent"},
            written["tiles"],
        )
        self.assertIn(str(blank.pk), written["digests"])
        (date,) = self.tiles_of(sample, "date_start_of_of_sample_taking", "sample")
        self.assertEqual(str(date.parenttile_id), str(blank.pk))
