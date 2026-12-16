"""The dry run: what a campaign would create, complete, leave alone or refuse.

Usage:
    python manage.py test tests.test_analysis_plan --settings=ms82_test_settings --noinput
"""

import itertools
import json
import uuid
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import caches
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from arches.app.models.models import (
    Node,
    NodeGroup,
    ResourceInstance,
    TileModel,
)
from arches.app.utils.permission_backend import assign_perm

from manuspectrum.analysis_batches import closeups, placement, plan, targets
from manuspectrum.constants.analysis_batches import (
    IDENTIFIER_INTERNAL_ITEM,
    NAME_TYPE_PREFERRED_ITEM,
)
from manuspectrum.iiif import units
from manuspectrum.iiif.units import Frame
from manuspectrum.measurement_files import decisions
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from manuspectrum.utils.role_links import role_node
from manuspectrum.utils.roles import ROLES
from tests.test_analysis_targets import XRF_ITEMS, TargetsCase, offer

SERVICE = "https://h.example/iiif/3/f12v.tif"
MANIFEST = "https://h.example/manifest/book"
CANVAS = {
    "id": "https://h.example/canvas/12v",
    "label": "f12v",
    "image": {"service": SERVICE, "url": None, "width": 4429, "height": 6074},
}
FRAME = Frame(32, 4429, 6074, "read")
SERVICE_B = "https://h.example/iiif/3/f13r.tif"
CANVAS_B = {
    "id": "https://h.example/canvas/13r",
    "label": "f13r",
    "image": {"service": SERVICE_B, "url": None, "width": 3000, "height": 4000},
}
FRAME_B = Frame(16, 3000, 4000, "read")
NEW_ROLES = (
    "an_name_type",
    "an_identifier_type",
    "an_place",
    "sample_name",
    "sample_name_type",
    "sample_from",
    "sample_project",
    "sample_start",
    "comp_name_type",
)
# (slug, alias, datatype, node whose nodegroup it shares, or None for its own)
EXTRA_NODES = [
    ("analysis", "type_of_name", "reference", ("analysis", "label_of_name")),
    (
        "analysis",
        "type_of_identifier",
        "reference",
        ("analysis", "value_of_identifier"),
    ),
    ("analysis", "analysis_took_place_at_place", "resource-instance-list", None),
    ("sample", "type_of_name", "reference", ("sample", "label_of_name")),
    (
        "sample",
        "sampling_taking_from_object",
        "resource-instance-list",
        ("sample", "location_in_object_of_sampling_taking"),
    ),
    (
        "sample",
        "sample_taking_motivated_by_project",
        "resource-instance",
        ("sample", "location_in_object_of_sampling_taking"),
    ),
    ("sample", "date_start_of_of_sample_taking", "date", None),
    ("component", "type_of_name", "reference", ("component", "label_of_name")),
]


def position(x=100, y=200, image=SERVICE, width=729, height=1000):
    return {
        "image": image,
        "width": width,
        "height": height,
        "shape": "point",
        "x": x,
        "y": y,
    }


def frame_of(image=SERVICE, x=10, y=20, w=50, h=60, width=729, height=1000):
    return {
        "image": image,
        "width": width,
        "height": height,
        "shape": "rect",
        "x": x,
        "y": y,
        "w": w,
        "h": h,
    }


def export_zone(label="Lettrine", folio="12v", image=SERVICE):
    """A component zone as an Annotate-On export leaves it in ``options["component_zones"]``."""
    return {
        "label": label,
        "folio": folio,
        "position": {**position(100, 200, image), "shape": "rect", "w": 50, "h": 80},
        "export": "export.csv",
    }


def checked_zones(*zones):
    """The ``confirmed_zones`` option of a run whose person checked *zones* on the image."""
    return {targets.zone_key(z): z["position"] for z in zones}


def of_model(row_plan, model, role):
    return [op for op in row_plan.ops_for(role) if op.model == model]


def tile_roles(row_plan):
    return [op.role for op in row_plan.ops if op.kind == "tile"]


def add_plan_nodes(cls):
    """The nodes of the roles the planner writes that the Explorer fixtures lack, in the nodegroup the real model gives them."""
    for slug, alias, datatype, shares in EXTRA_NODES:
        group = (
            NodeGroup.objects.get(pk=cls.nodes[shares].nodegroup_id)
            if shares
            else NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="n")
        )
        cls.nodes[(slug, alias)] = Node.objects.create(
            nodeid=uuid.uuid4(),
            graph=cls.graphs[slug],
            nodegroup=group,
            name=alias,
            alias=alias,
            datatype=datatype,
            istopnode=False,
        )
    date = cls.nodes[("sample", "date_start_of_of_sample_taking")]
    NodeGroup.objects.filter(pk=date.nodegroup_id).update(
        parentnodegroup_id=cls.nodes[
            ("sample", "location_in_object_of_sampling_taking")
        ].nodegroup_id
    )


class PlanCase(TargetsCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        add_plan_nodes(cls)
        offer(cls, ("analysis", "analysis_took_place_at_place"), "place")
        cls.operator_person = cls.new_resource("person", "Ana Lyst")
        cls.lyon = cls.places["lyon"]
        cls.part = cls.new_resource("component", "Lettrine - f12v")
        cls.tile(cls.part, "item_visual_is_part_of_document", cls.refs(cls.document))
        cls.stored = cls.new_resource("analysis", "X05 - f12v")
        cls.tile(cls.stored, "component_observed", cls.refs(cls.document))
        cls.tile(cls.stored, "analysis_start_date", "2025-11-03", slug="analysis")
        cls.spot_holder = cls.new_resource("analysis", "X06 - f12v")
        cls.tile(cls.spot_holder, "component_observed", cls.refs(cls.document))
        cls.tile(
            cls.spot_holder,
            "value_of_identifier",
            cls.string_value("f12v-P03"),
            slug="analysis",
        )

    def setUp(self):
        super().setUp()
        canvases = mock.patch.object(
            plan.geometry, "document_canvases", return_value=(MANIFEST, [CANVAS])
        )
        canvases.start()
        self.addCleanup(canvases.stop)
        self.counter = 0

    def run_of(self, **options):
        options.setdefault("techniques", {"xrf": XRF_ITEMS[0]})
        return self.run_with(**options)

    def row(self, run, key=None, analysis_id=None, **cells):
        self.counter += 1
        cells.setdefault("date", "2026-02-12")
        values = {
            field: {
                "value": value,
                "degree": "typed",
                "source": "typed",
                "conflict": False,
                "claims": [],
            }
            for field, value in cells.items()
            if value is not None
        }
        return AnalysisRow.objects.create(
            run=run,
            position=self.counter,
            key=key or f"row-{self.counter}",
            origin="existing" if analysis_id else "sources",
            analysis_id=analysis_id,
            cells=values,
            state="ready",
        )

    def new_row(self, run, **cells):
        cells.setdefault("code", "X03")
        cells.setdefault("technique", "xrf")
        cells.setdefault("folio", "12v")
        return self.row(run, **cells)

    def plan_of(self, row, ctx=None):
        return plan.plan_row(ctx or plan.context(row.run), row)

    def plans(self, run):
        return {p.row_id: p for p in plan.plan_run(run).rows}

    def create_component(self, key="12v|lettrine"):
        return {
            key: {
                "action": "create",
                "name": {"en": "Initial", "fr": "Lettrine"},
                "type": self.type_item,
                "colour": self.colour_item,
            }
        }


class NewRowTests(PlanCase):
    def test_a_new_row_plans_its_four_required_tiles_first(self):
        run = self.run_of()
        found = self.plan_of(self.new_row(run))
        self.assertEqual(found.action, "create")
        self.assertEqual(
            tile_roles(found)[:4], ["name", "technique", "observed", "date"]
        )
        self.assertEqual(found.ops[0].kind, "resource")
        self.assertEqual(found.ops[0].model, "analysis")

    def test_the_name_the_technique_and_the_target_are_planned_in_plain_values(self):
        run = self.run_of()
        found = self.plan_of(self.new_row(run))
        self.assertEqual(
            found.ops_for("name")[0].values,
            {
                "an_name": {"en": "X03 - f12v", "fr": "X03 - f12v"},
                "an_name_type": NAME_TYPE_PREFERRED_ITEM,
            },
        )
        self.assertEqual(
            found.ops_for("technique")[0].values, {"technique": XRF_ITEMS[0]}
        )
        self.assertEqual(
            found.ops_for("observed")[0].values,
            {"target": str(self.document.pk), "zone": None},
        )
        self.assertIn("targets_document", found.warnings)

    def test_the_statement_names_the_chosen_technique_item(self):
        found = self.plan_of(self.new_row(self.run_of()))
        self.assertEqual(
            found.ops_for("statement")[0].values["statement_content"],
            {
                "en": "Handheld XRF: measurement spot X03, f. 12v.",
                "fr": "Fluorescence X de poche : point de mesure X03, f. 12v.",
            },
        )

    def test_the_code_is_an_internal_identifier_and_the_note_a_second_statement(self):
        found = self.plan_of(self.new_row(self.run_of(), note="upper margin"))
        self.assertEqual(
            found.ops_for("identifier")[0].values,
            {
                "an_identifier": {"en": "X03", "fr": "X03"},
                "an_identifier_type": IDENTIFIER_INTERNAL_ITEM,
            },
        )
        self.assertEqual(
            found.ops_for("note")[0].values,
            {"statement_content": {"en": "upper margin"}},
        )

    def test_the_note_is_written_in_the_language_of_the_run_only(self):
        run = self.run_of()
        MeasurementRun.objects.filter(pk=run.pk).update(language="fr")
        run.refresh_from_db()
        found = self.plan_of(self.new_row(run, note="marge haute"))
        self.assertEqual(
            found.ops_for("note")[0].values,
            {"statement_content": {"fr": "marge haute"}},
        )

    def test_a_month_is_its_first_and_last_day(self):
        run = self.run_of()
        month = self.plan_of(
            self.new_row(run, date={"start": "2026-02-01", "end": "2026-02-28"})
        )
        self.assertEqual(
            month.ops_for("date")[0].values,
            {"start": "2026-02-01", "end": "2026-02-28"},
        )
        day = self.plan_of(self.new_row(run))
        self.assertEqual(day.ops_for("date")[0].values, {"start": "2026-02-12"})

    def test_the_campaign_constants_become_optional_tiles(self):
        run = self.run_of(
            operators=[str(self.operator_person.pk)],
            place=str(self.lyon.pk),
            instruments={"xrf": str(self.instrument.pk)},
        )
        run.project_id = self.p1.pk
        run.save()
        found = self.plan_of(self.new_row(run))
        self.assertEqual(
            found.ops_for("operators")[0].values,
            {"operators": [str(self.operator_person.pk)]},
        )
        self.assertEqual(
            found.ops_for("place")[0].values, {"an_place": [str(self.lyon.pk)]}
        )
        self.assertEqual(
            found.ops_for("instrument")[0].values,
            {"instrument": str(self.instrument.pk)},
        )
        self.assertEqual(
            found.ops_for("project")[0].values,
            {"analysis_by_project": str(self.p1.pk)},
        )

    def test_the_tiles_of_a_row_without_a_value_are_not_planned(self):
        found = self.plan_of(self.new_row(self.run_of()))
        self.assertEqual(
            sorted(tile_roles(found)),
            sorted(
                ["name", "technique", "observed", "date", "identifier", "statement"]
            ),
        )


class ComponentTests(PlanCase):
    def test_twelve_rows_of_one_group_create_one_component(self):
        run = self.run_of(components=self.create_component())
        rows = [self.new_row(run, word="lettrine") for _ in range(12)]
        ctx = plan.context(run)
        plans = [plan.plan_row(ctx, r) for r in rows]
        made = [
            op
            for p in plans
            for op in p.ops
            if op.kind == "resource" and op.model == "component"
        ]
        self.assertEqual(len(made), 1)
        self.assertEqual(
            {p.ops_for("observed")[0].values["target"] for p in plans},
            {"new:component:12v|lettrine"},
        )

    def test_a_created_component_has_its_name_type_document_and_colour(self):
        run = self.run_of(components=self.create_component())
        found = self.plan_of(self.new_row(run, word="lettrine"))
        by_role = {op.role: op for op in found.ops if op.model == "component"}
        self.assertEqual(
            by_role["name"].values,
            {
                "comp_name": {"en": "Initial - f12v", "fr": "Lettrine - f12v"},
                "comp_name_type": NAME_TYPE_PREFERRED_ITEM,
            },
        )
        self.assertEqual(by_role["type"].values, {"comp_type": self.type_item})
        self.assertEqual(
            by_role["part_of"].values,
            {"item_visual_is_part_of_document": str(self.document.pk)},
        )
        self.assertEqual(by_role["colour"].values, {"comp_colour": self.colour_item})
        self.assertEqual(
            {op.resource for op in by_role.values()}, {"new:component:12v|lettrine"}
        )

    def test_a_component_without_colour_has_no_colour_tile(self):
        choice = self.create_component()
        choice["12v|lettrine"]["colour"] = None
        found = self.plan_of(
            self.new_row(self.run_of(components=choice), word="lettrine")
        )
        self.assertNotIn("colour", [op.role for op in found.ops])

    def test_the_component_comes_before_the_analysis(self):
        run = self.run_of(components=self.create_component())
        found = self.plan_of(self.new_row(run, word="lettrine"))
        self.assertEqual(
            [(op.kind, op.model) for op in found.ops if op.kind == "resource"],
            [("resource", "component"), ("resource", "analysis")],
        )

    def test_the_name_of_an_analysis_carries_the_zone_of_a_created_component(self):
        run = self.run_of(components=self.create_component())
        found = self.plan_of(self.new_row(run, word="lettrine"))
        self.assertEqual(
            of_model(found, "analysis", "name")[0].values["an_name"],
            {"en": "X03 - initial - f12v", "fr": "X03 - lettrine - f12v"},
        )

    def test_a_chosen_component_is_the_target_and_gives_its_zone(self):
        run = self.run_of(
            components={
                "12v|lettrine": {"action": "existing", "component": str(self.part.pk)}
            }
        )
        found = self.plan_of(self.new_row(run, word="lettrine"))
        self.assertEqual(
            found.ops_for("observed")[0].values["target"], str(self.part.pk)
        )
        self.assertFalse(
            [
                op
                for op in found.ops
                if op.kind == "resource" and op.model == "component"
            ]
        )
        self.assertEqual(
            of_model(found, "analysis", "name")[0].values["an_name"]["en"],
            "X03 - lettrine - f12v",
        )
        self.assertNotIn("targets_document", found.warnings)

    def test_the_document_can_be_chosen_for_a_word(self):
        run = self.run_of(components={"12v|lettrine": {"action": "document"}})
        found = self.plan_of(self.new_row(run, word="lettrine"))
        self.assertEqual(
            found.ops_for("observed")[0].values["target"], str(self.document.pk)
        )

    def test_a_group_without_a_choice_blocks_its_rows(self):
        found = self.plan_of(self.new_row(self.run_of(), word="lettrine"))
        self.assertEqual(
            (found.action, found.blockers), ("blocked", ["component_undecided"])
        )
        self.assertEqual(found.ops, [])

    def test_a_blocked_row_does_not_create_the_component_for_its_group(self):
        run = self.run_of(components=self.create_component())
        blocked = self.new_row(run, word="lettrine", technique=None)
        later = self.new_row(run, word="lettrine")
        ctx = plan.context(run)
        self.assertEqual(plan.plan_row(ctx, blocked).action, "blocked")
        made = [
            op
            for op in plan.plan_row(ctx, later).ops
            if op.kind == "resource" and op.model == "component"
        ]
        self.assertEqual(len(made), 1)

    def test_a_component_already_written_is_named_by_its_id(self):
        run = self.run_of(components=self.create_component())
        row = self.new_row(run, word="lettrine")
        ctx = plan.context(run)
        ctx.resolved["new:component:12v|lettrine"] = str(self.part.pk)
        found = plan.plan_row(ctx, row)
        self.assertEqual(
            found.ops_for("observed")[0].values["target"], str(self.part.pk)
        )
        self.assertFalse([op for op in found.ops if op.model == "component"])


class SampleAndSpotTests(PlanCase):
    def test_two_sampled_rows_at_one_spot_share_one_sample(self):
        run = self.run_of()
        rows = [
            self.new_row(run, code=code, point="blue 1", sample=True)
            for code in ("X03", "X04")
        ]
        ctx = plan.context(run)
        plans = [plan.plan_row(ctx, r) for r in rows]
        samples = [
            op
            for p in plans
            for op in p.ops
            if op.kind == "resource" and op.model == "sample"
        ]
        self.assertEqual(len(samples), 1)
        self.assertEqual(
            {p.ops_for("sample_used")[0].values["sample_used"] for p in plans},
            {samples[0].resource},
        )

    def test_the_sample_is_planned_before_the_analysis(self):
        found = self.plan_of(self.new_row(self.run_of(), sample=True))
        models = [op.model for op in found.ops if op.kind == "resource"]
        self.assertEqual(models, ["sample", "analysis"])

    def test_the_sample_is_taken_from_the_target_with_the_project_and_the_date(self):
        run = self.run_of()
        run.project_id = self.p1.pk
        run.save()
        found = self.plan_of(self.new_row(run, sample=True))
        sample = {op.role: op for op in found.ops if op.model == "sample"}
        self.assertEqual(
            sample["name"].values,
            {
                "sample_name": {
                    "en": "Sample X03 - f12v",
                    "fr": "Prélèvement X03 - f12v",
                },
                "sample_name_type": NAME_TYPE_PREFERRED_ITEM,
            },
        )
        self.assertEqual(
            sample["taking"].values,
            {
                "sample_from": [str(self.document.pk)],
                "sample_zone": None,
                "sample_project": str(self.p1.pk),
            },
        )
        self.assertEqual(sample["taking_date"].values, {"sample_start": "2026-02-12"})

    def test_a_sample_without_a_spot_gets_its_own(self):
        run = self.run_of()
        ctx = plan.context(run)
        resources = {
            op.resource
            for r in (self.new_row(run, sample=True), self.new_row(run, sample=True))
            for op in plan.plan_row(ctx, r).ops
            if op.kind == "resource" and op.model == "sample"
        }
        self.assertEqual(len(resources), 2)

    def test_a_stored_sample_plans_only_the_link(self):
        sample = self.new_resource("sample", "Stored sample")
        self.tile(
            sample,
            "sampling_taking_from_object",
            self.refs(self.document),
            slug="sample",
        )
        found = self.plan_of(
            self.new_row(self.run_of(), sample={"resource": str(sample.pk)})
        )
        self.assertEqual(
            found.ops_for("sample_used")[0].values, {"sample_used": str(sample.pk)}
        )
        self.assertFalse([op for op in found.ops if op.model == "sample"])

    def test_a_row_that_declines_the_sample_plans_none(self):
        found = self.plan_of(self.new_row(self.run_of(), sample=False))
        self.assertFalse([op for op in found.ops if op.model == "sample"])
        self.assertFalse(found.ops_for("sample_used"))

    def test_rows_sharing_a_spot_get_one_identifier(self):
        run = self.run_of()
        ctx = plan.context(run)
        values = [
            plan.plan_row(ctx, self.new_row(run, code=code, point="blue 1"))
            .ops_for("point")[0]
            .values
            for code in ("X03", "X04")
        ]
        self.assertEqual(values[0], values[1])
        self.assertEqual(
            values[0],
            {
                "an_identifier": {"en": "f12v-P04", "fr": "f12v-P04"},
                "an_identifier_type": IDENTIFIER_INTERNAL_ITEM,
            },
        )

    def test_spots_are_numbered_after_those_of_the_document(self):
        run = self.run_of()
        ctx = plan.context(run)
        numbers = [
            plan.plan_row(ctx, self.new_row(run, point=point))
            .ops_for("point")[0]
            .values["an_identifier"]["en"]
            for point in ("a", "b", "a")
        ]
        self.assertEqual(numbers, ["f12v-P04", "f12v-P05", "f12v-P04"])

    def test_a_blocked_row_does_not_take_a_spot_number(self):
        run = self.run_of()
        ctx = plan.context(run)
        plan.plan_row(ctx, self.new_row(run, point="a", technique=None))
        found = plan.plan_row(ctx, self.new_row(run, point="a"))
        self.assertEqual(
            found.ops_for("point")[0].values["an_identifier"]["en"], "f12v-P04"
        )

    def test_a_row_without_a_page_numbers_its_spot_after_doc(self):
        found = self.plan_of(self.new_row(self.run_of(), folio=None, point="a"))
        self.assertEqual(
            found.ops_for("point")[0].values["an_identifier"]["en"], "doc-P01"
        )


class ZoneTests(PlanCase):
    def frames(self, **kw):
        return {SERVICE: FRAME, **kw}

    def test_a_position_inside_the_manifest_becomes_a_stamped_zone(self):
        run = self.run_of()
        row = self.new_row(run, position=position())
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        zone = found.ops_for("observed")[0].values["zone"]
        self.assertEqual(zone["properties"]["msFrame"], "read")
        self.assertEqual(
            zone["properties"]["nodeId"],
            str(self.nodes[("analysis", "literal_location_of_analysis")].nodeid),
        )
        self.assertEqual(
            (found.zone_state, found.warnings), ("placed", ["targets_document"])
        )

    def test_a_position_outside_the_manifest_warns_and_keeps_the_row(self):
        run = self.run_of()
        row = self.new_row(
            run, position=position(image="https://h.example/iiif/3/other.tif")
        )
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertEqual(found.action, "create")
        self.assertIsNone(found.ops_for("observed")[0].values["zone"])
        self.assertIn("zone_not_in_document", found.warnings)

    def test_a_position_on_another_proportion_warns_and_is_not_stretched(self):
        run = self.run_of()
        row = self.new_row(run, position=position(width=1000, height=1000))
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertIn("zone_proportions", found.warnings)
        self.assertIsNone(found.ops_for("observed")[0].values["zone"])

    def test_an_image_the_writer_could_not_read_warns(self):
        run = self.run_of()
        row = self.new_row(run, position=position())
        found = plan.plan_row(plan.context(run, frames={SERVICE: None}), row)
        self.assertIn("zone_image_unreadable", found.warnings)
        self.assertEqual(found.zone_state, "unplaced")

    def test_an_estimated_frame_is_said(self):
        run = self.run_of()
        row = self.new_row(run, position=position())
        frames = {SERVICE: Frame(32, 4429, 6074, "estimated")}
        found = plan.plan_row(plan.context(run, frames=frames), row)
        self.assertIn("zone_estimated", found.warnings)
        self.assertEqual(found.zone_state, "estimated")

    def test_unchecked_zones_count_every_position_of_the_row(self):
        run = self.run_of()
        self.new_row(run, position={"frames": [position(), position(5, 6)]})
        with mock.patch.object(units, "known_info", return_value=None):
            result = plan.plan_run(run)
        self.assertEqual(
            (result.counts["zones"], result.counts["zones_unchecked"]), (2, 2)
        )

    def test_the_dry_run_without_a_kept_read_leaves_the_zone_unchecked_and_counts_it(
        self,
    ):
        run = self.run_of()
        row = self.new_row(run, position=position())
        with mock.patch.object(units, "known_info", return_value=None):
            result = plan.plan_run(run)
        (found,) = result.rows
        self.assertIsNone(found.ops_for("observed")[0].values["zone"])
        self.assertEqual(found.warnings, ["targets_document"])
        self.assertEqual(
            (result.counts["zones"], result.counts["zones_unchecked"]), (1, 1)
        )
        self.assertEqual(found.row_id, str(row.pk))

    def test_the_dry_run_uses_a_kept_read(self):
        run = self.run_of()
        self.new_row(run, position=position())
        info = units.ImageInfo(4429, 6074, 1024)
        with mock.patch.object(units, "known_info", return_value=info):
            result = plan.plan_run(run)
        zone = result.rows[0].ops_for("observed")[0].values["zone"]
        self.assertEqual(zone["properties"]["msImageWidth"], 4429)
        self.assertEqual(
            (result.counts["zones"], result.counts["zones_unchecked"]), (1, 0)
        )

    def test_the_sample_zone_is_the_position_of_the_measurement_with_its_own_node(self):
        run = self.run_of()
        row = self.new_row(run, position=position(), sample=True)
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        sample_zone = {op.role: op for op in found.ops}["taking"].values["sample_zone"]
        zone = found.ops_for("observed")[0].values["zone"]
        self.assertEqual(sample_zone["geometry"], zone["geometry"])
        self.assertNotEqual(sample_zone["id"], zone["id"])
        self.assertEqual(
            sample_zone["properties"]["nodeId"],
            str(self.nodes[("sample", "location_in_object_of_sampling_taking")].nodeid),
        )

    def test_close_spots_that_share_no_spot_are_listed_once(self):
        run = self.run_of()
        near = self.new_row(run, position=position(100, 200), point="a")
        also = self.new_row(run, position=position(103, 201), point="b")
        self.new_row(run, position=position(600, 900), point="c")
        with mock.patch.object(units, "known_info", return_value=None):
            result = plan.plan_run(run)
        self.assertEqual(
            [w for w in result.warnings if w["code"] == "spots_close"],
            [{"code": "spots_close", "rows": [str(near.pk), str(also.pk)]}],
        )

    def test_close_measurements_of_one_spot_are_not_listed(self):
        run = self.run_of()
        self.new_row(run, position=position(100, 200), point="a")
        self.new_row(run, position=position(103, 201), point="a")
        with mock.patch.object(units, "known_info", return_value=None):
            warnings = plan.plan_run(run).warnings
        self.assertEqual([w for w in warnings if w["code"] == "spots_close"], [])


class UncheckedPositionTests(PlanCase):
    def exported(self, row):
        """*row* with its position cell as an Annotate-On export gave it."""
        row.cells["position"]["source"] = "annotations"
        row.cells["position"]["degree"] = "read"
        row.save()
        return row

    def frames(self):
        return {SERVICE: FRAME}

    def test_an_export_position_nobody_checked_blocks_its_row_and_writes_no_zone(self):
        run = self.run_of()
        row = self.exported(self.new_row(run, position=position()))
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertEqual(found.action, "blocked")
        self.assertEqual(found.blockers, ["position_unchecked"])
        self.assertEqual(found.ops, [])
        self.assertEqual(found.zone_state, "to_check")

    def test_only_that_row_is_blocked(self):
        run = self.run_of()
        self.exported(self.new_row(run, position=position()))
        other = self.new_row(run, code="X04", position=position(300, 400))
        plans = {p.row_id: p for p in plan.plan_run(run, frames=self.frames()).rows}
        self.assertEqual(plans[str(other.pk)].action, "create")
        self.assertEqual(plans[str(other.pk)].zone_state, "placed")

    def test_a_confirmed_position_is_written_as_a_zone(self):
        run = self.run_of()
        row = self.new_row(run, position=position())
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertEqual(found.action, "create")
        self.assertIsNotNone(found.ops_for("observed")[0].values["zone"])

    def test_an_export_position_on_an_analysis_that_holds_a_zone_does_not_block(self):
        run = self.run_of()
        row = self.exported(
            self.row(
                run,
                analysis_id=self.zoned().pk,
                technique="xrf",
                position=position(),
            )
        )
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertNotIn("position_unchecked", found.blockers)

    def test_an_export_position_on_an_analysis_without_zone_blocks(self):
        run = self.run_of()
        row = self.exported(
            self.row(
                run, analysis_id=self.stored.pk, technique="xrf", position=position()
            )
        )
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertEqual(found.blockers, ["position_unchecked"])

    def test_the_run_counts_the_zones_to_check(self):
        run = self.run_of()
        self.exported(self.new_row(run, position=position()))
        self.exported(self.new_row(run, code="X04", position=position(5, 6)))
        self.new_row(run, code="X05", position=position(7, 8))
        result = plan.plan_run(run, frames=self.frames())
        self.assertEqual(result.counts["zones_to_check"], 2)
        self.assertEqual(result.counts["zones"], 1)
        self.assertEqual(result.counts["blocked"], 2)

    def test_a_row_holding_several_positions_counts_each_one(self):
        run = self.run_of()
        several = {"frames": [position(), position(5, 6), position(7, 8)]}
        self.exported(self.new_row(run, position=several))
        self.new_row(run, code="X05", position={"frames": [position(), position(1, 2)]})
        result = plan.plan_run(run, frames=self.frames())
        self.assertEqual(result.counts["zones_to_check"], 3)
        self.assertEqual(result.counts["zones"], 2)

    def test_no_position_is_created_without_zone_and_without_warning(self):
        run = self.run_of()
        row = self.new_row(run, position={"shape": "none"})
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertEqual(found.action, "create")
        self.assertIsNone(found.ops_for("observed")[0].values["zone"])
        self.assertEqual(found.zone_state, "none")
        self.assertEqual(found.warnings, ["targets_document"])

    def test_no_position_on_an_existing_analysis_adds_no_zone(self):
        run = self.run_of()
        row = self.existing_row(run, position={"shape": "none"})
        found = plan.plan_row(plan.context(run, frames=self.frames()), row)
        self.assertEqual(found.blockers, [])
        self.assertFalse(found.ops_for("observed"))
        self.assertEqual(found.zone_state, "none")

    def existing_row(self, run, analysis=None, **cells):
        cells.setdefault("technique", "xrf")
        return self.row(run, analysis_id=(analysis or self.stored).pk, **cells)

    def test_close_spots_ignore_a_row_without_position(self):
        run = self.run_of()
        self.new_row(run, position={"shape": "none"})
        self.new_row(run, code="X04", position={"shape": "none"})
        with mock.patch.object(units, "known_info", return_value=None):
            self.assertEqual(plan.plan_run(run).warnings, [])

    def test_the_stored_zones_of_a_set_of_analyses_are_read_in_one_query(self):
        zoned = self.zoned()
        ids = [zoned.pk, self.stored.pk, self.part.pk]
        with CaptureQueriesContext(connection) as queries:
            found = placement.stored_zones(ids)
        self.assertEqual(found, {str(zoned.pk): None})
        reads = [q for q in queries if 'FROM "tiles"' in q["sql"]]
        self.assertEqual(len(reads), 1)

    def test_a_stamped_zone_gives_its_centre_in_the_pixels_of_its_frame(self):
        zone = {
            "features": [
                {
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [1.0, -2.0],
                                [3.0, -2.0],
                                [3.0, -6.0],
                                [1.0, -6.0],
                                [1.0, -2.0],
                            ]
                        ],
                    },
                    "properties": {
                        "canvas": SERVICE,
                        "msUnit": 32,
                        "msImageWidth": 4429,
                        "msImageHeight": 6074,
                        "msFrame": "read",
                    },
                }
            ]
        }
        self.assertEqual(
            placement.centre_of(zone),
            {
                "image": SERVICE,
                "width": 4429,
                "height": 6074,
                "shape": "point",
                "x": 64.0,
                "y": 128.0,
            },
        )

    def test_a_zone_without_a_usable_stamp_has_no_centre(self):
        bare = {"type": "Point", "coordinates": [1.0, -1.0]}
        for zone in (
            None,
            {"features": []},
            {"features": [{"geometry": bare, "properties": {"canvas": SERVICE}}]},
            {
                "features": [
                    {
                        "geometry": bare,
                        "properties": {
                            "canvas": SERVICE,
                            "msUnit": 0,
                            "msImageWidth": 1,
                            "msImageHeight": 1,
                        },
                    }
                ]
            },
            *[
                {
                    "features": [
                        {
                            "geometry": bare,
                            "properties": {
                                "canvas": SERVICE,
                                "msUnit": unit,
                                "msImageWidth": 100,
                                "msImageHeight": 100,
                                "msFrame": frame,
                            },
                        }
                    ]
                }
                for unit, frame in ((8.0, "read"), (12, "read"), (8, "guessed"))
            ],
        ):
            with self.subTest(zone=zone):
                self.assertIsNone(placement.centre_of(zone))

    def zoned(self):
        analysis = self.new_resource("analysis", "X08 - f12v")
        self.tile(analysis, "component_observed", self.refs(self.document))
        self.tile(
            analysis,
            "literal_location_of_analysis",
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "id": str(uuid.uuid4()),
                        "type": "Feature",
                        "geometry": {"type": "Point", "coordinates": [1.0, -1.0]},
                        "properties": {"canvas": SERVICE},
                    }
                ],
            },
        )
        return analysis


class ExistingAnalysisTests(PlanCase):
    def existing_row(self, run, analysis=None, **cells):
        cells.setdefault("technique", "xrf")
        return self.row(run, analysis_id=(analysis or self.stored).pk, **cells)

    def test_a_filled_field_is_a_difference_never_an_op(self):
        run = self.run_of()
        found = self.plan_of(self.existing_row(run, date="2026-02-12"))
        self.assertEqual(
            found.differences,
            [{"field": "date", "stored": "2025-11-03", "yours": "2026-02-12"}],
        )
        self.assertFalse([op for op in found.ops if op.role == "date"])

    def test_a_difference_on_a_card_the_user_may_not_read_is_not_shown(self):
        row = self.existing_row(self.run_of(), date="2026-02-12")
        date_group = str(self.nodes[("analysis", "analysis_start_date")].nodegroup_id)
        everything = {str(n.nodegroup_id) for n in Node.objects.all() if n.nodegroup_id}
        with mock.patch.object(
            plan, "readable_nodegroup_ids", return_value=everything - {date_group}
        ):
            found = self.plan_of(row)
        self.assertEqual(found.differences, [])
        self.assertEqual([d["field"] for d in self.plan_of(row).differences], ["date"])

    def test_a_date_that_agrees_is_neither_a_difference_nor_an_op(self):
        found = self.plan_of(self.existing_row(self.run_of(), date="2025-11-03"))
        self.assertEqual(found.differences, [])
        self.assertFalse([op for op in found.ops if op.role == "date"])

    def test_an_empty_end_date_is_filled_when_the_table_gives_one(self):
        found = self.plan_of(
            self.existing_row(
                self.run_of(), date={"start": "2025-11-03", "end": "2025-11-30"}
            )
        )
        (fill,) = found.ops_for("date")
        self.assertEqual((fill.kind, fill.values), ("fill", {"end": "2025-11-30"}))
        self.assertTrue(fill.tile)

    def test_both_dates_of_one_empty_tile_are_one_fill(self):
        empty = self.new_resource("analysis", "X09 - f12v")
        self.tile(empty, "component_observed", self.refs(self.document))
        tile = self.tile_values(
            empty, "analysis", analysis_start_date=None, analysis_end_date=None
        )
        found = self.plan_of(
            self.existing_row(
                self.run_of(),
                empty,
                date={"start": "2026-02-01", "end": "2026-02-28"},
            )
        )
        (fill,) = found.ops_for("date")
        self.assertEqual(
            (fill.kind, fill.tile, fill.values),
            ("fill", str(tile.pk), {"start": "2026-02-01", "end": "2026-02-28"}),
        )

    def test_no_two_fills_of_a_row_name_the_same_stored_tile(self):
        row = self.existing_row(self.run_of(), self.stored, date="2026-02-12")
        draft = plan._Draft(None, row)
        draft.op("fill", "analysis", "date", "a", {"start": "x"}, tile="t1")
        with self.assertRaisesMessage(ValueError, "same stored tile"):
            draft.op("fill", "analysis", "date", "a", {"end": "y"}, tile="t1")

    def test_a_missing_date_card_gets_a_tile(self):
        analysis = self.spot_holder
        found = self.plan_of(
            self.existing_row(self.run_of(), analysis, date="2026-02-12")
        )
        (op,) = found.ops_for("date")
        self.assertEqual((op.kind, op.values), ("tile", {"start": "2026-02-12"}))

    def test_a_campaign_date_never_completes_a_stored_analysis(self):
        run = self.run_of()
        row = self.existing_row(run, self.spot_holder)
        AnalysisRow.objects.filter(pk=row.pk).update(
            cells={
                **row.cells,
                "date": {"value": "2026-02-12", "degree": "assumed", "conflict": False},
            }
        )
        row.refresh_from_db()
        self.assertFalse(self.plan_of(row).ops_for("date"))

    def test_a_name_missing_in_one_language_is_generated_not_copied(self):
        analysis = self.new_resource("analysis", "X08 - f12v")
        component = self.new_resource("component", "x")
        TileModel.objects.filter(
            resourceinstance=component,
            nodegroup=self.nodes[("component", "label_of_name")].nodegroup,
        ).update(
            data={
                str(self.nodes[("component", "label_of_name")].nodeid): {
                    "en": {"value": "Initial - f12v", "direction": "ltr"},
                    "fr": {"value": "Lettrine - f12v", "direction": "ltr"},
                }
            }
        )
        self.tile(
            component, "item_visual_is_part_of_document", self.refs(self.document)
        )
        self.tile(analysis, "component_observed", self.refs(component))
        found = self.plan_of(
            self.existing_row(
                self.run_of(), analysis, code="X08", folio="12v", date="2025-11-03"
            )
        )
        (fill,) = found.ops_for("name")
        self.assertEqual(fill.kind, "fill")
        self.assertEqual(fill.values, {"an_name": {"fr": "X08 - lettrine - f12v"}})
        self.assertTrue(fill.tile)

    def listed(self, *targets, name="X08 - f12v"):
        """A stored analysis named in English only whose observed node lists *targets* in order."""
        analysis = self.new_resource("analysis", name)
        self.tile(analysis, "component_observed", self.refs(*targets))
        return analysis

    def named_component(self, en, fr):
        component = self.new_resource("component", "x")
        TileModel.objects.filter(
            resourceinstance=component,
            nodegroup=self.nodes[("component", "label_of_name")].nodegroup,
        ).update(
            data={
                str(self.nodes[("component", "label_of_name")].nodeid): {
                    "en": {"value": en, "direction": "ltr"},
                    "fr": {"value": fr, "direction": "ltr"},
                }
            }
        )
        self.tile(
            component, "item_visual_is_part_of_document", self.refs(self.document)
        )
        return component

    def name_fill(self, analysis, run=None, **cells):
        cells.setdefault("code", "X08")
        cells.setdefault("folio", "12v")
        cells.setdefault("date", "2025-11-03")
        (fill,) = self.plan_of(
            self.existing_row(run or self.run_of(), analysis, **cells)
        ).ops_for("name")
        return fill.values["an_name"]["fr"]

    def test_with_several_targets_the_first_component_names_the_analysis(self):
        pigment = self.named_component("Pigment - f12v", "Pigment - f12v")
        initial = self.named_component("Initial - f12v", "Lettrine - f12v")
        analysis = self.listed(self.document, pigment, initial)
        self.assertEqual(self.name_fill(analysis), "X08 - pigment - f12v")

    def test_with_several_targets_the_component_the_row_names_wins(self):
        pigment = self.named_component("Pigment - f12v", "Pigment - f12v")
        initial = self.named_component("Initial - f12v", "Lettrine - f12v")
        analysis = self.listed(pigment, initial)
        run = self.run_of(
            components={
                "12v|lettrine": {"action": "existing", "component": str(initial.pk)}
            }
        )
        self.assertEqual(
            self.name_fill(analysis, run, word="lettrine"), "X08 - lettrine - f12v"
        )

    def test_a_word_naming_an_observed_component_with_no_choice_names_it(self):
        pigment = self.named_component("Pigment - f12v", "Pigment - f12v")
        border = self.named_component("Border - f12v", "Bordure - f12v")
        analysis = self.listed(pigment, border)
        self.assertEqual(
            self.name_fill(analysis, word="border"), "X08 - bordure - f12v"
        )
        self.assertEqual(self.target_differences(analysis, word="border"), [])

    def test_a_word_naming_a_component_the_list_lacks_falls_back_to_the_first(self):
        pigment = self.named_component("Pigment - f12v", "Pigment - f12v")
        initial = self.named_component("Initial - f12v", "Lettrine - f12v")
        analysis = self.listed(pigment)
        run = self.run_of(
            components={
                "12v|lettrine": {"action": "existing", "component": str(initial.pk)}
            }
        )
        self.assertEqual(
            self.name_fill(analysis, run, word="lettrine"), "X08 - pigment - f12v"
        )

    def test_a_list_holding_the_document_and_a_component_takes_the_component(self):
        initial = self.named_component("Initial - f12v", "Lettrine - f12v")
        analysis = self.listed(self.document, initial)
        self.assertEqual(self.name_fill(analysis), "X08 - lettrine - f12v")

    def test_a_list_of_the_document_alone_or_a_foreign_target_adds_no_zone_name(self):
        foreign = self.new_resource("component", "Elsewhere")
        for targets in ((self.document,), (foreign, self.document)):
            analysis = self.listed(*targets)
            self.assertEqual(self.name_fill(analysis), "X08 - f12v")

    def test_a_completed_analysis_with_two_components_gets_no_op_on_its_targets(self):
        first = self.named_component("Pigment - f12v", "Pigment - f12v")
        second = self.named_component("Initial - f12v", "Lettrine - f12v")
        analysis = self.listed(first, second)
        self.tile(analysis, "analysis_start_date", "2025-11-03")
        run = self.run_of()
        found = self.plan_of(
            self.existing_row(
                run,
                analysis,
                code="X08",
                folio="12v",
                date="2025-11-03",
                position=position(),
            ),
            plan.context(run, frames={SERVICE: FRAME}),
        )
        self.assertEqual(found.differences, [])
        self.assertTrue(found.ops)
        self.assertFalse([op for op in found.ops if "target" in op.values])
        self.assertEqual(
            {op.role for op in found.ops if op.kind == "fill"} - {"name", "observed"},
            set(),
        )
        (fill,) = found.ops_for("observed")
        self.assertEqual(list(fill.values), ["zone"])

    def target_differences(self, analysis, run=None, **cells):
        cells.setdefault("folio", "12v")
        cells.setdefault("date", "2025-11-03")
        found = self.plan_of(self.existing_row(run or self.run_of(), analysis, **cells))
        self.assertFalse([op for op in found.ops if "target" in op.values])
        return [d for d in found.differences if d["field"] == "target"]

    def test_a_word_naming_a_component_the_analysis_does_not_observe_is_a_difference(
        self,
    ):
        first = self.named_component("Pigment - f12v", "Pigment - f12v")
        second = self.named_component("Border - f12v", "Bordure - f12v")
        third = self.named_component("Initial - f12v", "Lettrine - f12v")
        analysis = self.listed(first, second)
        (found,) = self.target_differences(analysis, word="initial")
        self.assertEqual(found["stored"], [str(first.pk), str(second.pk)])
        self.assertEqual(found["yours"], [str(third.pk)])

    def test_a_word_naming_an_observed_component_or_none_is_no_difference(self):
        first = self.named_component("Pigment - f12v", "Pigment - f12v")
        second = self.named_component("Border - f12v", "Bordure - f12v")
        analysis = self.listed(first, second)
        self.assertEqual(self.target_differences(analysis, word="border"), [])
        self.assertEqual(self.target_differences(analysis), [])

    def test_a_word_matching_no_component_is_carried_as_typed(self):
        first = self.named_component("Pigment - f12v", "Pigment - f12v")
        analysis = self.listed(first)
        (found,) = self.target_differences(analysis, word="Marginalia")
        self.assertEqual((found["yours"], found["yours_names"]), ([], ["Marginalia"]))

    def test_the_component_chosen_for_the_word_is_the_one_compared(self):
        first = self.named_component("Pigment - f12v", "Pigment - f12v")
        other = self.named_component("Initial - f12v", "Lettrine - f12v")
        analysis = self.listed(first)
        run = self.run_of(
            components={
                "12v|lettrine": {"action": "existing", "component": str(other.pk)}
            }
        )
        (found,) = self.target_differences(analysis, run, word="lettrine")
        self.assertEqual(found["yours"], [str(other.pk)])

    def test_a_name_missing_in_one_language_of_a_row_without_code_is_left(self):
        found = self.plan_of(
            self.existing_row(self.run_of(), folio="12v", date="2025-11-03")
        )
        self.assertFalse(found.ops_for("name"))

    def test_the_technique_of_a_stored_analysis_is_never_an_op_nor_to_decide(self):
        run = self.run_of(techniques={})
        found = self.plan_of(self.existing_row(run, technique="xrf"))
        self.assertFalse(found.ops_for("technique"))
        self.assertEqual(found.blockers, [])

    def test_an_empty_zone_is_filled(self):
        run = self.run_of()
        row = self.existing_row(run, position=position())
        found = plan.plan_row(plan.context(run, frames={SERVICE: FRAME}), row)
        (fill,) = found.ops_for("observed")
        self.assertEqual(fill.kind, "fill")
        self.assertEqual(fill.values["zone"]["properties"]["msFrame"], "read")
        self.assertNotIn("target", fill.values)

    def zoned(self, coordinates=(18.985768, -37.9625)):
        analysis = self.new_resource("analysis", "X07 - f12v")
        self.tile(analysis, "component_observed", self.refs(self.document))
        self.tile(
            analysis,
            "literal_location_of_analysis",
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "id": str(uuid.uuid4()),
                        "type": "Feature",
                        "geometry": {
                            "type": "Point",
                            "coordinates": list(coordinates),
                        },
                        "properties": {"canvas": SERVICE},
                    }
                ],
            },
        )
        return analysis

    def test_a_stored_zone_is_never_touched(self):
        run = self.run_of()
        row = self.existing_row(run, self.zoned(), position=position(300, 400))
        found = plan.plan_row(plan.context(run, frames={SERVICE: FRAME}), row)
        self.assertFalse(found.ops_for("observed"))
        self.assertIn("zone_differs", found.warnings)

    def test_a_stored_zone_the_table_agrees_with_is_silent(self):
        run = self.run_of()
        row = self.existing_row(run, self.zoned(), position=position(100, 200))
        found = plan.plan_row(plan.context(run, frames={SERVICE: FRAME}), row)
        self.assertFalse(found.ops_for("observed"))
        self.assertNotIn("zone_differs", found.warnings)

    def test_a_stored_zone_equal_to_the_table_at_six_decimals_is_silent(self):
        run = self.run_of()
        stored = self.zoned((18.985768004, -37.962500003))
        row = self.existing_row(run, stored, position=position(100, 200))
        found = plan.plan_row(plan.context(run, frames={SERVICE: FRAME}), row)
        self.assertNotIn("zone_differs", found.warnings)

    def test_the_campaign_fills_what_the_stored_analysis_lacks(self):
        run = self.run_of(operators=[str(self.operator_person.pk)])
        run.project_id = self.p1.pk
        run.save()
        found = self.plan_of(self.existing_row(run, date="2025-11-03"))
        self.assertEqual(
            sorted(op.role for op in found.ops if op.role != "name"),
            ["operators", "project"],
        )
        self.assertEqual(found.action, "complete")

    def test_a_row_that_adds_nothing_is_nothing(self):
        analysis = self.zoned()
        TileModel.objects.filter(
            resourceinstance=analysis,
            nodegroup=self.nodes[("analysis", "label_of_name")].nodegroup,
        ).update(
            data={
                str(self.nodes[("analysis", "label_of_name")].nodeid): {
                    "en": {"value": "X07", "direction": "ltr"},
                    "fr": {"value": "X07", "direction": "ltr"},
                }
            }
        )
        found = self.plan_of(self.existing_row(self.run_of(), analysis, date=None))
        self.assertEqual((found.action, found.ops), ("nothing", []))

    def test_an_analysis_of_another_project_is_blocked(self):
        run = self.run_of()
        run.project_id = self.p1.pk
        run.save()
        found = self.plan_of(self.existing_row(run, self.a_name))
        self.assertEqual((found.action, found.blockers), ("blocked", ["other_project"]))

    def test_an_analysis_with_a_project_is_blocked_in_a_run_without_one(self):
        found = self.plan_of(self.existing_row(self.run_of(), self.a_link))
        self.assertEqual(found.blockers, ["other_project"])

    def test_an_analysis_the_user_cannot_edit_is_blocked(self):
        run = self.run_of()
        run.project_id = self.p2.pk
        run.save()
        found = self.plan_of(self.existing_row(run, self.a_retired))
        self.assertEqual(found.blockers, ["not_editable"])

    def test_an_analysis_unknown_to_the_document_is_blocked(self):
        stranger = self.new_resource("analysis", "Elsewhere")
        found = self.plan_of(self.existing_row(self.run_of(), stranger))
        self.assertEqual(found.blockers, ["not_editable"])

    def test_a_spot_identifier_is_added_unless_one_is_stored(self):
        run = self.run_of()
        added = self.plan_of(self.existing_row(run, point="a", folio="12v"))
        self.assertEqual(
            added.ops_for("point")[0].values["an_identifier"]["en"], "f12v-P04"
        )
        kept = self.plan_of(
            self.existing_row(run, self.spot_holder, point="a", folio="12v")
        )
        self.assertFalse(kept.ops_for("point"))

    def test_a_sample_is_planned_for_a_stored_analysis_without_one(self):
        found = self.plan_of(self.existing_row(self.run_of(), sample=True))
        self.assertEqual(
            [op.model for op in found.ops if op.kind == "resource"], ["sample"]
        )
        self.assertTrue(found.ops_for("sample_used"))

    def test_the_new_row_tiles_a_stored_analysis_never_gets(self):
        found = self.plan_of(self.existing_row(self.run_of(), code="X05", note="x"))
        self.assertFalse(
            [op for op in found.ops if op.role in ("identifier", "statement", "note")]
        )


class SharedSpotTests(PlanCase):
    def point_of(self, found):
        return [op.values["an_identifier"]["en"] for op in found.ops_for("point")]

    def rows(self, run, order):
        made = {
            "new": lambda: self.new_row(run, point="a"),
            "holder": lambda: self.row(
                run,
                analysis_id=self.spot_holder.pk,
                technique="xrf",
                point="a",
                folio="12v",
            ),
            "bare": lambda: self.row(
                run,
                analysis_id=self.stored.pk,
                technique="xrf",
                point="a",
                folio="12v",
            ),
        }
        return {name: made[name]() for name in order}

    def planned(self, order):
        run = self.run_of()
        rows = self.rows(run, order)
        ctx = plan.context(run)
        return {name: plan.plan_row(ctx, row) for name, row in rows.items()}

    def test_a_new_row_takes_the_identifier_a_stored_analysis_holds_whatever_the_order(
        self,
    ):
        for order in (("new", "holder"), ("holder", "new")):
            found = self.planned(order)
            self.assertEqual(self.point_of(found["new"]), ["f12v-P03"], order)
            self.assertEqual(self.point_of(found["holder"]), [], order)

    def test_a_stored_analysis_without_one_gets_the_identifier_of_its_spot(self):
        for order in (("bare", "holder"), ("holder", "bare")):
            found = self.planned(order)
            self.assertEqual(self.point_of(found["bare"]), ["f12v-P03"], order)


class SampleCheckTests(PlanCase):
    def sample_of(self, target):
        sample = self.new_resource("sample", "S")
        self.tile(
            sample, "sampling_taking_from_object", self.refs(target), slug="sample"
        )
        return sample

    def planned(self, sample_id):
        run = self.run_of()
        return self.plan_of(self.new_row(run, sample={"resource": str(sample_id)}))

    def test_a_sample_of_the_document_is_linked_with_no_new_resource(self):
        sample = self.sample_of(self.document)
        found = self.planned(sample.pk)
        self.assertEqual(
            found.ops_for("sample_used")[0].values, {"sample_used": str(sample.pk)}
        )
        self.assertFalse([op for op in found.ops if op.model == "sample"])

    def test_a_sample_of_a_component_of_the_document_is_linked(self):
        sample = self.sample_of(self.part)
        self.assertEqual(self.planned(sample.pk).blockers, [])

    def test_anything_else_is_refused(self):
        other = self.sample_of(self.documents["open"])
        unreadable = self.sample_of(self.document)
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, unreadable)
        caches["user_permission"].clear()
        for named in (other.pk, self.part.pk, unreadable.pk, uuid.uuid4()):
            found = self.planned(named)
            self.assertEqual(
                (found.action, found.blockers), ("blocked", ["sample_unknown"]), named
            )


class BlockerTests(PlanCase):
    def test_a_conflict_blocks_the_row(self):
        run = self.run_of()
        row = self.new_row(run)
        cells = dict(row.cells)
        cells["folio"] = {**cells["folio"], "conflict": True}
        AnalysisRow.objects.filter(pk=row.pk).update(cells=cells)
        row.refresh_from_db()
        self.assertEqual(self.plan_of(row).blockers, ["conflict"])

    def test_a_new_row_without_its_required_fields_is_blocked(self):
        run = self.run_of()
        for missing in ("code", "technique", "date"):
            row = self.new_row(run, **{missing: None})
            self.assertEqual(
                self.plan_of(row).blockers, [f"{missing}_missing"], missing
            )

    def test_a_row_lacking_two_fields_names_both(self):
        row = self.new_row(self.run_of(), code=None, date=None)
        self.assertEqual(self.plan_of(row).blockers, ["code_missing", "date_missing"])

    def test_missing_fields_name_what_a_new_row_lacks(self):
        run = self.run_of()
        self.assertEqual(plan.missing_fields(self.new_row(run)), [])
        self.assertEqual(
            plan.missing_fields(self.new_row(run, code=None, date=None)),
            ["code", "date"],
        )

    def test_a_technique_without_a_choice_blocks_the_row(self):
        found = self.plan_of(self.new_row(self.run_of(techniques={})))
        self.assertEqual(found.blockers, ["technique_undecided"])

    def pending(self, row, key="a | b"):
        return {
            "to_decide": [
                {"kind": "ambiguous_pair", "key": key, "rows": [row.key], "detail": {}}
            ]
        }

    def test_a_row_named_by_an_undecided_pair_is_blocked(self):
        run = self.run_of()
        row = self.new_row(run)
        run.options = {**run.options, **self.pending(row)}
        run.save()
        found = self.plan_of(row)
        self.assertEqual(
            (found.action, found.blockers), ("blocked", ["pair_undecided"])
        )
        self.assertEqual(found.ops, [])

    def test_a_decided_pair_no_longer_blocks(self):
        run = self.run_of()
        row = self.new_row(run)
        run.options = {
            **run.options,
            **self.pending(row),
            "pairs": {"a | b": {"action": "separate", "value": None}},
        }
        run.save()
        self.assertEqual(self.plan_of(row).blockers, [])

    def test_a_user_who_cannot_create_in_the_model_is_blocked(self):
        viewer = User.objects.create_user("plan_viewer", password="pw")
        run = self.run_of()
        run.user = viewer
        run.save()
        found = self.plan_of(self.new_row(run))
        self.assertIn("not_creatable", found.blockers)

    def test_a_nodegroup_the_user_may_not_write_blocks_the_row(self):
        group = self.nodes[("analysis", "value_of_identifier")].nodegroup
        assign_perm("read_nodegroup", self.editor, NodeGroup.objects.get(pk=group.pk))
        caches["user_permission"].clear()
        run = self.run_of()
        found = self.plan_of(self.new_row(run))
        self.assertEqual((found.action, found.blockers), ("blocked", ["not_editable"]))
        self.assertEqual(found.ops, [])


class RunPlanTests(PlanCase):
    def test_the_counts_add_up_to_the_rows(self):
        run = self.run_of(components=self.create_component())
        self.new_row(run, word="lettrine", sample=True)
        self.new_row(run, word="lettrine")
        self.new_row(run, technique=None)
        self.row(
            run,
            analysis_id=self.stored.pk,
            technique="xrf",
            date="2025-11-03",
            code="X05",
            folio="12v",
        )
        result = plan.plan_run(run)
        counts = result.counts
        self.assertEqual(
            counts["create"]
            + counts["complete"]
            + counts["nothing"]
            + counts["blocked"],
            len(result.rows),
        )
        self.assertEqual(
            {
                k: counts[k]
                for k in ("create", "complete", "blocked", "components", "samples")
            },
            {"create": 2, "complete": 1, "blocked": 1, "components": 1, "samples": 1},
        )

    def test_the_files_of_the_rows_are_counted(self):
        run = self.run_of()
        row = self.new_row(run)
        MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="a.csv",
            sha256="a" * 64,
            size=1,
            nature="measure",
            row=row,
            touched_at=timezone.now(),
        )
        self.assertEqual(plan.plan_run(run).counts["files"], 1)

    def test_the_files_of_a_blocked_row_are_not_counted(self):
        run = self.run_of()
        ready = self.new_row(run, point="a")
        blocked = self.new_row(run, word="lettrine", point="b")
        for row, name in ((ready, "a.csv"), (blocked, "b.csv")):
            MeasurementItem.objects.create(
                run=run,
                origin="upload",
                source_name=name,
                sha256=name[0] * 64,
                size=1,
                nature="measure",
                row=row,
                touched_at=timezone.now(),
            )
        result = plan.plan_run(run)
        self.assertEqual(result.counts["blocked"], 1)
        self.assertEqual(result.counts["files"], 1)
        self.assertEqual(plan.blocked_ids(result), {str(blocked.id)})

    def test_planning_writes_nothing(self):
        run = self.run_of(components=self.create_component())
        self.new_row(run, word="lettrine", sample=True, point="a")
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        plan.plan_run(run)
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )

    def test_a_shelfmark_is_part_of_the_names(self):
        run = self.run_of()
        self.new_row(run)
        with mock.patch.object(
            plan.prepare, "load_snapshot", return_value=([], "BM MS 1")
        ):
            (found,) = plan.plan_run(run).rows
        self.assertEqual(
            found.ops_for("name")[0].values["an_name"]["en"], "X03 - f12v - BM MS 1"
        )

    def test_planning_reads_the_same_number_of_queries_for_10_and_100_rows(self):
        run = self.run_of(components=self.create_component())

        def fill(count):
            AnalysisRow.objects.filter(run=run).delete()
            self.counter = 0
            for n in range(count):
                self.new_row(
                    run,
                    code=f"X{n:03d}",
                    word="lettrine" if n % 2 else None,
                    sample=bool(n % 3 == 0),
                    point=f"p{n % 7}",
                    position=position(10 + n, 50),
                )
            self.row(
                run, analysis_id=self.stored.pk, technique="xrf", position=position()
            )
            self.row(run, analysis_id=self.zoned_stored().pk, technique="xrf")

        def queries():
            plan.plan_run(run)
            with CaptureQueriesContext(connection) as seen:
                plan.plan_run(run)
            return len(seen)

        fill(10)
        few = queries()
        self.assertGreater(few, 5)
        fill(100)
        many = queries()
        self.assertEqual(few, many)

    def zoned_stored(self):
        return self.spot_holder


class NameTests(PlanCase):
    def test_a_row_that_creates_carries_the_name_the_plan_computed(self):
        run = self.run_of()
        row = self.new_row(run)
        found = plan.plan_run(run).rows[0]
        self.assertEqual(found.name, {"en": "X03 - f12v", "fr": "X03 - f12v"})
        self.assertEqual(found.name, found.ops_for("name")[0].values["an_name"])
        self.assertEqual(found.row_id, str(row.pk))

    def test_a_row_that_does_not_create_has_no_name(self):
        run = self.run_of()
        self.new_row(run, technique=None)
        self.row(
            run,
            analysis_id=self.stored.pk,
            technique="xrf",
            date="2025-11-03",
            code="X05",
            folio="12v",
        )
        found = plan.plan_run(run).rows
        self.assertEqual([f.action for f in found], ["blocked", "complete"])
        self.assertEqual([f.name for f in found], [None, None])

    def test_two_rows_that_create_one_name_are_flagged_with_both_ids(self):
        run = self.run_of()
        first, second = self.new_row(run), self.new_row(run)
        self.new_row(run, code="X04")
        shared = [w for w in plan.plan_run(run).warnings if w["code"] == "names_shared"]
        self.assertEqual(
            shared,
            [
                {
                    "code": "names_shared",
                    "name": "X03 - f12v",
                    "rows": [str(first.pk), str(second.pk)],
                }
            ],
        )

    def test_a_blocked_row_does_not_share_a_name(self):
        run = self.run_of()
        self.new_row(run)
        self.new_row(run, technique=None)
        warnings = plan.plan_run(run).warnings
        self.assertEqual([w for w in warnings if w["code"] == "names_shared"], [])

    def test_the_names_are_compared_in_the_language_of_the_run(self):
        numbers = itertools.count()

        def name(code, zone, folio, shelfmark):
            return {"en": "same", "fr": f"distinct {next(numbers)}"}

        with mock.patch.object(plan.names, "analysis_name", side_effect=name):
            for language, expected in (("en", 1), ("fr", 0)):
                run = self.run_of()
                MeasurementRun.objects.filter(pk=run.pk).update(language=language)
                run.refresh_from_db()
                self.new_row(run)
                self.new_row(run)
                shared = [
                    w
                    for w in plan.plan_run(run).warnings
                    if w["code"] == "names_shared"
                ]
                self.assertEqual(len(shared), expected, language)

    def test_at_most_a_hundred_names_are_flagged(self):
        run = self.run_of()
        for n in range(101):
            self.new_row(run, code=f"C{n:03d}")
            self.new_row(run, code=f"C{n:03d}")
        shared = [w for w in plan.plan_run(run).warnings if w["code"] == "names_shared"]
        self.assertEqual(len(shared), 100)


class WrittenRowTests(PlanCase):
    def journal(self, row, **parts):
        row.state = parts.pop("state", "written")
        row.written = {"action": "create", "resources": [], "spot": None, **parts}
        row.save()
        return row

    def test_the_journal_of_a_written_row_seeds_the_context(self):
        run = self.run_of(components=self.create_component())
        done = self.journal(
            self.new_row(run, word="lettrine", point="blue 1", sample=True),
            resources=[
                {"id": str(self.part.pk), "model": "component", "key": "12v|lettrine"},
                {
                    "id": str(self.spot_holder.pk),
                    "model": "sample",
                    "key": "12v|blue 1",
                },
            ],
            spot={"key": "12v|blue 1", "identifier": "f12v-P07"},
        )
        ctx = plan.context(run)
        self.assertEqual(
            ctx.resolved,
            {
                "new:component:12v|lettrine": str(self.part.pk),
                "new:sample:12v|blue 1": str(self.spot_holder.pk),
            },
        )
        self.assertEqual(ctx.planned_components, {"new:component:12v|lettrine"})
        self.assertEqual(ctx.planned_samples, {"new:sample:12v|blue 1"})
        self.assertEqual(ctx.planned_spots["12v|blue 1"], "f12v-P07")
        self.assertEqual(done.state, "written")

    def test_a_row_that_is_not_written_seeds_nothing(self):
        run = self.run_of(components=self.create_component())
        self.journal(
            self.new_row(run, word="lettrine"),
            state="undone",
            resources=[
                {"id": str(self.part.pk), "model": "component", "key": "12v|lettrine"}
            ],
        )
        self.assertEqual(plan.context(run).resolved, {})

    def test_a_later_row_of_the_group_reuses_the_component_a_written_row_made(self):
        run = self.run_of(components=self.create_component())
        self.journal(
            self.new_row(run, word="lettrine"),
            resources=[
                {"id": str(self.part.pk), "model": "component", "key": "12v|lettrine"}
            ],
        )
        later = self.new_row(run, word="lettrine", code="X04")
        found = self.plan_of(later)
        self.assertFalse([op for op in found.ops if op.model == "component"])
        self.assertEqual(
            found.ops_for("observed")[0].values["target"], str(self.part.pk)
        )

    def test_a_row_written_undone_or_kept_plans_nothing(self):
        run = self.run_of()
        for state in ("written", "undone", "kept"):
            row = self.journal(self.new_row(run, technique=None), state=state)
            found = self.plan_of(row)
            self.assertEqual(
                (found.action, found.ops, found.blockers), ("nothing", [], []), state
            )

    def test_the_journal_counts_the_created_analyses_that_targeted_the_document(self):
        run = self.run_of()
        self.journal(self.new_row(run), whole_document=True)
        self.journal(self.new_row(run), whole_document=True)
        self.journal(self.new_row(run), whole_document=False)
        self.journal(self.new_row(run))
        self.journal(self.new_row(run), action="complete", whole_document=True)
        self.journal(self.new_row(run), state="undone", whole_document=True)
        counts = plan.journal_counts(run)
        self.assertEqual(counts["whole_document"], 2)
        self.assertEqual(counts["created"], 4)

    def test_the_journal_counts_the_notes_written_in_one_language(self):
        run = self.run_of()
        self.journal(self.new_row(run), to_translate=1)
        self.journal(self.new_row(run), to_translate=1)
        self.journal(self.new_row(run), to_translate=0)
        self.journal(self.new_row(run))
        self.journal(self.new_row(run), state="undone", to_translate=1)
        self.assertEqual(plan.journal_counts(run)["to_translate"], 2)

    def test_the_journal_counts_the_manifests_published_and_their_images(self):
        run = self.run_of()
        done = {"globalid": "g1", "items": ["a", "b", "c"], "done": True}
        self.journal(self.new_row(run), manifest=done)
        self.journal(
            self.new_row(run),
            manifest={"globalid": "g2", "items": ["d"], "done": False},
        )
        self.journal(self.new_row(run), state="undone", manifest=done)
        self.journal(self.new_row(run))
        counts = plan.journal_counts(run)
        self.assertEqual((counts["manifests"], counts["images"]), (1, 3))

    def test_the_journal_does_not_count_an_undo_failure_as_a_failed_write(self):
        run = self.run_of()
        for error in ("undo_failed", "image_service"):
            row = self.journal(self.new_row(run))
            row.error = error
            row.save()
        self.assertEqual(plan.journal_counts(run)["failed"], 1)

    def test_the_journal_counts_a_written_file_once_whatever_it_stored(self):
        run = self.run_of()
        row = self.journal(self.new_row(run))
        for name, stored in (("a.csv", ["f1", "f2"]), ("b.csv", ["f3"])):
            MeasurementItem.objects.create(
                run=run,
                origin="upload",
                source_name=name,
                sha256=name[0] * 64,
                size=1,
                nature="measure",
                row=row,
                state="written",
                written={"files": stored},
                touched_at=timezone.now(),
            )
        self.assertEqual(plan.journal_counts(run)["files"], 2)

    def test_the_counts_say_how_many_rows_are_written(self):
        run = self.run_of()
        self.journal(self.new_row(run))
        self.journal(self.new_row(run), state="undone")
        self.new_row(run)
        counts = plan.plan_run(run).counts
        self.assertEqual(
            (counts["written"], counts["nothing"], counts["create"]), (1, 2, 1)
        )


class ImagingPlanTests(PlanCase):
    def imaging_row(self, run, images=("Ca K.tif", "Fe K.tif"), **cells):
        row = self.new_row(run, **cells)
        AnalysisRow.objects.filter(pk=row.pk).update(kind="imaging")
        row.refresh_from_db()
        for name in images:
            self.image(run, row, name)
        return row

    def image(self, run, row, name):
        return MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="image",
            state="prepared",
            outcome="not_measure",
            decision="aside",
            row=row,
            touched_at=timezone.now(),
        )

    def test_an_imaging_row_plans_its_manifest_tile_after_the_others(self):
        run = self.run_of()
        found = self.plan_of(self.imaging_row(run))
        self.assertEqual(found.action, "create")
        (op,) = found.ops_for("imaging")
        self.assertEqual(op.kind, "tile")
        self.assertEqual(
            op.values, {"imaging": f"new:manifest:{op.resource.split(':', 2)[2]}"}
        )
        self.assertGreater(
            found.ops.index(op), found.ops.index(found.ops_for("statement")[0])
        )

    def test_the_row_says_its_images_become_public_at_creation(self):
        run = self.run_of(embargo=True)
        found = self.plan_of(self.imaging_row(run))
        self.assertEqual((found.images, found.public_at_creation), (2, True))

    def test_an_imaging_row_without_image_plans_no_manifest(self):
        run = self.run_of()
        found = self.plan_of(self.imaging_row(run, images=()))
        self.assertEqual(found.ops_for("imaging"), [])
        self.assertEqual((found.images, found.public_at_creation), (0, False))

    def test_an_imaging_row_without_image_warns(self):
        run = self.run_of()
        found = self.plan_of(self.imaging_row(run, images=()))
        self.assertIn("imaging_without_images", found.warnings)
        found = self.plan_of(self.imaging_row(run, point="b"))
        self.assertNotIn("imaging_without_images", found.warnings)

    def test_a_point_row_with_images_only_warns(self):
        run = self.run_of()
        row = self.new_row(run)
        self.image(run, row, "close-up.jpg")
        self.assertIn("point_images_only", self.plan_of(row).warnings)

    def test_a_point_row_with_a_measurement_file_and_images_does_not_warn(self):
        run = self.run_of()
        row = self.new_row(run)
        self.image(run, row, "close-up.jpg")
        MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="X3.mca",
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="measure",
            state="prepared",
            outcome="csv",
            decision="ready",
            row=row,
            touched_at=timezone.now(),
        )
        self.assertNotIn("point_images_only", self.plan_of(row).warnings)

    def test_a_failed_file_does_not_make_a_point_row_a_measurement(self):
        run = self.run_of()
        row = self.new_row(run)
        self.image(run, row, "close-up.jpg")
        MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="X3.mca",
            sha256=uuid.uuid4().hex * 2,
            size=1,
            nature="measure",
            state="failed",
            row=row,
            touched_at=timezone.now(),
        )
        self.assertIn("point_images_only", self.plan_of(row).warnings)

    def blockers_of(self, kind, technique, typed):
        run = self.run_of(techniques={"xrf": XRF_ITEMS[0]})
        row = self.new_row(run, technique=technique, type=typed)
        row.kind = kind
        row.save()
        return self.plan_of(row).blockers

    def test_a_typed_macro_micro_type_with_an_xrf_technique_is_blocked(self):
        self.assertIn(
            "type_technique", self.blockers_of("imaging", "xrf", "macro_micro")
        )

    def test_a_typed_chemical_imaging_or_point_type_with_a_macro_technique_is_blocked(
        self,
    ):
        for typed, kind in (("chemical_imaging", "imaging"), ("point", "point")):
            self.assertIn(
                "type_technique",
                self.blockers_of(kind, decisions.MACRO_MICRO, typed),
                typed,
            )

    def test_a_type_that_fits_its_technique_is_not_blocked(self):
        for typed, kind, technique in (
            ("macro_micro", "imaging", decisions.MACRO_MICRO),
            ("chemical_imaging", "imaging", "xrf"),
            ("point", "point", "xrf"),
        ):
            self.assertNotIn(
                "type_technique", self.blockers_of(kind, technique, typed), typed
            )

    def test_a_point_row_without_images_does_not_warn(self):
        run = self.run_of()
        found = self.plan_of(self.new_row(run))
        self.assertNotIn("point_images_only", found.warnings)
        self.assertNotIn("imaging_without_images", found.warnings)

    def test_a_point_row_plans_no_manifest_whatever_its_images(self):
        run = self.run_of()
        row = self.new_row(run)
        self.image(run, row, "close-up.jpg")
        found = self.plan_of(row)
        self.assertEqual(found.ops_for("imaging"), [])

    def test_the_counts_name_manifests_images_and_photos(self):
        run = self.run_of()
        self.imaging_row(run, point="a")
        self.imaging_row(run, point="b", images=("Cu K.png",))
        photo = self.new_row(run, point="c")
        self.image(run, photo, "close-up.jpg")
        counts = plan.plan_run(run).counts
        self.assertEqual(
            (counts["manifests"], counts["images"], counts["photos"]), (2, 3, 1)
        )

    def test_the_images_are_not_counted_among_the_files(self):
        run = self.run_of()
        self.imaging_row(run)
        self.assertEqual(plan.plan_run(run).counts["files"], 0)

    def test_a_format_the_manifest_view_skips_blocks_the_row(self):
        run = self.run_of()
        found = self.plan_of(self.imaging_row(run, images=("Ca K.tif", "map.bmp")))
        self.assertEqual(found.action, "blocked")
        self.assertIn("image_format", found.blockers)

    def test_a_float_image_out_of_range_blocks_the_row_that_would_publish_it(self):
        run = self.run_of()
        row = self.imaging_row(run, images=("Ca K.tif", "Fe K.tif"))
        MeasurementItem.objects.filter(row=row, source_name="Fe K.tif").update(
            cause="image_float_range"
        )
        found = self.plan_of(row)
        self.assertEqual(found.action, "blocked")
        self.assertIn("image_range", found.blockers)

    def test_a_readable_image_adds_no_range_blocker(self):
        run = self.run_of()
        found = self.plan_of(self.imaging_row(run, images=("Ca K.tif",)))
        self.assertNotIn("image_range", found.blockers)

    def test_a_blocked_row_counts_no_manifest_and_no_image(self):
        run = self.run_of()
        self.imaging_row(run, images=("map.bmp",))
        counts = plan.plan_run(run).counts
        self.assertEqual((counts["manifests"], counts["images"]), (0, 0))

    def test_a_bmp_is_no_blocker_of_a_point_row(self):
        run = self.run_of()
        row = self.new_row(run)
        self.image(run, row, "close-up.bmp")
        self.assertNotEqual(self.plan_of(row).action, "blocked")

    def test_an_analysis_that_holds_a_manifest_plans_no_second_one(self):
        self.tile(
            self.stored, "chemical_imaging_manifest", "/manifest/" + str(uuid.uuid4())
        )
        run = self.run_of()
        row = self.imaging_row(run, analysis_id=self.stored.pk, images=("map.bmp",))
        found = self.plan_of(row)
        self.assertEqual(found.ops_for("imaging"), [])
        self.assertNotIn("image_format", found.blockers)

    def test_an_analysis_without_manifest_gets_one(self):
        run = self.run_of()
        row = self.imaging_row(run, analysis_id=self.stored.pk)
        found = self.plan_of(row)
        self.assertEqual(found.action, "complete")
        self.assertEqual(len(found.ops_for("imaging")), 1)

    def test_the_manifest_tile_needs_the_nodegroup_to_be_writable(self):
        run = self.run_of()
        row = self.imaging_row(run)
        ctx = plan.context(run)
        node = ctx.nodes["imaging"]
        ctx.writable.discard(str(node.nodegroup_id))
        self.assertEqual(plan.plan_row(ctx, row).action, "blocked")

    def test_the_images_are_read_once_for_the_whole_plan(self):
        run = self.run_of()
        for n in range(3):
            self.imaging_row(run, point=f"p{n}")
        plan.plan_run(run)
        with CaptureQueriesContext(connection) as three:
            plan.plan_run(run)
        for n in range(4):
            self.imaging_row(run, point=f"q{n}")
        with CaptureQueriesContext(connection) as seven:
            plan.plan_run(run)
        self.assertEqual(len(three), len(seven))


class MicroViewPlanTests(PlanCase):
    """An image attached to a point row is a view of its analysis: a tile of the micro-imaging card."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        node = cls.nodes[("analysis", "micro_macro_imaging")]
        top = NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="1")
        middle = NodeGroup.objects.create(
            nodegroupid=uuid.uuid4(), cardinality="1", parentnodegroup=top
        )
        NodeGroup.objects.filter(pk=node.nodegroup_id).update(parentnodegroup=middle)
        cls.micro_chain = (str(top.pk), str(middle.pk))

    image = ImagingPlanTests.image
    imaging_row = ImagingPlanTests.imaging_row

    def photo(self, run, name="close-up.jpg", **fields):
        row = self.new_row(run)
        item = self.image(run, row, name)
        for key, value in fields.items():
            setattr(item, key, value)
        item.save()
        return row, item

    def test_a_point_row_plans_the_views_of_its_images_in_one_micro_tile(self):
        run = self.run_of()
        row, first = self.photo(run, "a.jpg")
        second = self.image(run, row, "b.png")
        found = self.plan_of(row)
        (op,) = found.ops_for("micro")
        self.assertEqual(op.kind, "tile")
        self.assertEqual(op.values, {"micro": [str(first.id), str(second.id)]})
        self.assertGreater(
            found.ops.index(op), found.ops.index(found.ops_for("statement")[0])
        )

    def test_the_tile_hangs_under_two_blank_parents_written_first(self):
        run = self.run_of()
        row, _ = self.photo(run)
        found = self.plan_of(row)
        ops = found.ops
        micro = ops.index(found.ops_for("micro")[0])
        parents = [o for o in ops if o.role == "parent" and o.group in self.micro_chain]
        self.assertEqual([o.group for o in parents], list(self.micro_chain))
        self.assertTrue(all(ops.index(o) < micro for o in parents))

    def test_a_row_without_image_plans_no_micro_tile(self):
        run = self.run_of()
        found = self.plan_of(self.new_row(run))
        self.assertEqual(found.ops_for("micro"), [])

    def test_the_images_of_an_imaging_row_are_its_manifest_not_its_views(self):
        run = self.run_of()
        found = self.plan_of(self.imaging_row(run))
        self.assertEqual(found.ops_for("micro"), [])

    def test_an_existing_analysis_is_given_the_views(self):
        run = self.run_of()
        row = self.new_row(run)
        AnalysisRow.objects.filter(pk=row.pk).update(analysis_id=self.stored.pk)
        row.refresh_from_db()
        self.image(run, row, "close-up.jpg")
        found = self.plan_of(row)
        self.assertEqual(found.action, "complete")
        self.assertEqual(len(found.ops_for("micro")), 1)

    def test_a_format_the_card_does_not_take_blocks_the_row(self):
        run = self.run_of()
        row, _ = self.photo(run, "close-up.tif")
        found = self.plan_of(row)
        self.assertEqual(found.action, "blocked")
        self.assertIn("view_limits", found.blockers)

    def test_a_size_over_the_card_limit_blocks_the_row(self):
        run = self.run_of()
        row, _ = self.photo(run, size=10 * 1024 * 1024 + 1)
        self.assertIn("view_limits", self.plan_of(row).blockers)

    def test_more_views_than_the_card_takes_block_the_row(self):
        run = self.run_of()
        row, _ = self.photo(run)
        self.image(run, row, "b.jpg")
        with mock.patch.object(
            plan.closeups,
            "limits",
            return_value=closeups.Limits((".jpg",), None, 1),
        ):
            found = self.plan_of(row)
        self.assertIn("view_limits", found.blockers)

    def test_the_micro_tile_needs_the_nodegroup_to_be_writable(self):
        run = self.run_of()
        row, _ = self.photo(run)
        ctx = plan.context(run)
        ctx.writable.discard(str(ctx.nodes["micro"].nodegroup_id))
        self.assertEqual(plan.plan_row(ctx, row).action, "blocked")

    def test_a_row_already_written_plans_nothing(self):
        run = self.run_of()
        row, _ = self.photo(run)
        AnalysisRow.objects.filter(pk=row.pk).update(state="written")
        row.refresh_from_db()
        self.assertEqual(self.plan_of(row).ops, [])


class FramesPlanTests(PlanCase):
    def setUp(self):
        super().setUp()
        both = mock.patch.object(
            plan.geometry,
            "document_canvases",
            return_value=(MANIFEST, [CANVAS, CANVAS_B]),
        )
        both.start()
        self.addCleanup(both.stop)

    def plan_frames(self, frames, **cells):
        run = self.run_of()
        row = self.new_row(run, position={"frames": frames}, **cells)
        known = {SERVICE: FRAME, SERVICE_B: FRAME_B}
        return plan.plan_row(plan.context(run, frames=known), row)

    def test_two_frames_on_two_pages_make_two_features_in_one_zone_stamped_per_canvas(
        self,
    ):
        found = self.plan_frames(
            [frame_of(), frame_of(SERVICE_B, width=750, height=1000)]
        )
        (observed,) = found.ops_for("observed")
        first, second = observed.values["zone"]
        self.assertEqual(
            (first["properties"]["canvas"], second["properties"]["canvas"]),
            (SERVICE, SERVICE_B),
        )
        self.assertEqual(
            (first["properties"]["msUnit"], second["properties"]["msUnit"]), (32, 16)
        )
        self.assertEqual(found.zone_state, "placed")
        self.assertNotEqual(first["id"], second["id"])

    def test_the_names_of_a_row_on_several_pages_carry_no_folio(self):
        found = self.plan_frames(
            [frame_of(), frame_of(SERVICE_B, width=750, height=1000)]
        )
        name = found.ops_for("name")[0].values["an_name"]["en"]
        self.assertNotIn("12v", name)

    def test_a_row_with_one_frame_keeps_the_folio_in_its_name(self):
        found = self.plan_frames([frame_of()])
        self.assertIn("12v", found.ops_for("name")[0].values["an_name"]["en"])

    def test_a_frame_that_cannot_be_placed_leaves_the_whole_zone_unwritten(self):
        found = self.plan_frames(
            [frame_of(), frame_of("https://h.example/iiif/3/other.tif")]
        )
        self.assertIsNone(found.ops_for("observed")[0].values["zone"])
        self.assertEqual(found.zone_state, "unplaced")
        self.assertIn("zone_not_in_document", found.warnings)

    def test_a_single_shape_is_still_read_as_before(self):
        run = self.run_of()
        row = self.new_row(run, position=position())
        found = plan.plan_row(plan.context(run, frames={SERVICE: FRAME}), row)
        zone = found.ops_for("observed")[0].values["zone"]
        self.assertEqual(zone["properties"]["canvas"], SERVICE)
        self.assertEqual(found.zone_state, "placed")

    def test_a_point_row_writes_one_feature_per_position_points_and_polygons_mixed(
        self,
    ):
        run = self.run_of()
        row = self.new_row(
            run,
            position={"frames": [position(), frame_of(), position(x=300, y=400)]},
        )
        known = {SERVICE: FRAME, SERVICE_B: FRAME_B}
        found = plan.plan_row(plan.context(run, frames=known), row)
        zone = found.ops_for("observed")[0].values["zone"]
        self.assertEqual(
            [f["geometry"]["type"] for f in zone], ["Point", "Polygon", "Point"]
        )
        self.assertEqual(len({f["id"] for f in zone}), 3)
        self.assertEqual(found.zone_state, "placed")

    def test_several_positions_on_one_page_keep_the_folio_in_the_name(self):
        found = self.plan_frames([frame_of(), frame_of(x=300)])
        self.assertIn("12v", found.ops_for("name")[0].values["an_name"]["en"])

    def test_the_counts_say_positions_not_rows(self):
        run = self.run_of()
        self.new_row(run, position={"frames": [position(), frame_of(), frame_of(x=9)]})
        self.new_row(run, position=position(x=500, y=700), point="b")
        known = {SERVICE: FRAME, SERVICE_B: FRAME_B}
        self.assertEqual(plan.plan_run(run, frames=known).counts["zones"], 4)

    def test_the_sample_zone_is_the_first_position(self):
        run = self.run_of()
        row = self.new_row(
            run,
            position={"frames": [position(x=7, y=8), position(x=300, y=400)]},
            sample=True,
        )
        known = {SERVICE: FRAME, SERVICE_B: FRAME_B}
        found = plan.plan_row(plan.context(run, frames=known), row)
        taking = {op.role: op for op in found.ops}["taking"]
        zone = taking.values["sample_zone"]
        self.assertIsInstance(zone, dict)
        self.assertEqual(
            zone["geometry"]["coordinates"],
            found.ops_for("observed")[0].values["zone"][0]["geometry"]["coordinates"],
        )

    def test_close_spots_read_every_frame(self):
        run = self.run_of()
        self.new_row(run, position={"frames": [frame_of()]}, point="a")
        self.new_row(run, position=position(x=40, y=50), point="b")
        with mock.patch.object(units, "known_info", return_value=None):
            warnings = plan.plan_run(run).warnings
        self.assertEqual(
            [w["code"] for w in warnings if w["code"] == "spots_close"], ["spots_close"]
        )


class PointInOtherComponentTests(PlanCase):
    def setUp(self):
        super().setUp()
        self.other = self.new_resource("component", "Initiale - f12v")
        self.tile(
            self.other, "item_visual_is_part_of_document", self.refs(self.document)
        )

    def stored_zone(self, component, canvas=CANVAS, frame=FRAME, **box):
        node = self.nodes[("component", "location_in_document")]
        feature = plan.geometry.feature(
            frame_of(**{"x": 50, "y": 100, "w": 200, "h": 300, **box}),
            canvas,
            frame,
            MANIFEST,
            str(node.nodeid),
        )
        self.tile(
            component,
            "location_in_document",
            {"type": "FeatureCollection", "features": [feature]},
            slug="component",
        )

    def chosen(self):
        return {"12v|lettrine": {"action": "existing", "component": str(self.part.pk)}}

    def planned(self, choice=None, at=(100, 200), **cells):
        run = self.run_of(components=choice or self.chosen())
        if at:
            cells["position"] = position(*at)
        row = self.new_row(run, word="lettrine", **cells)
        return plan.plan_row(
            plan.context(run, frames={SERVICE: FRAME, SERVICE_B: FRAME_B}), row
        )

    def test_a_point_inside_the_zone_of_another_component_is_a_warning(self):
        self.stored_zone(self.other)
        found = self.planned()
        self.assertIn("point_in_other_component", found.warnings)
        self.assertEqual(found.action, "create")

    def test_a_point_inside_the_zone_of_its_own_component_says_nothing(self):
        self.stored_zone(self.part)
        self.assertNotIn("point_in_other_component", self.planned().warnings)

    def test_any_position_of_the_row_inside_another_zone_is_a_warning(self):
        self.stored_zone(self.other)
        found = self.planned(
            at=None, position={"frames": [position(600, 900), position(100, 200)]}
        )
        self.assertIn("point_in_other_component", found.warnings)

    def test_a_point_outside_every_zone_says_nothing(self):
        self.stored_zone(self.other)
        found = self.planned(at=(600, 900))
        self.assertNotIn("point_in_other_component", found.warnings)

    def test_a_component_created_with_the_row_is_another_component(self):
        self.stored_zone(self.other)
        found = self.planned(self.create_component())
        self.assertIn("point_in_other_component", found.warnings)

    def test_a_zone_on_another_page_holds_nothing(self):
        self.stored_zone(
            self.other, canvas=CANVAS_B, frame=FRAME_B, width=3000, height=4000
        )
        self.assertNotIn("point_in_other_component", self.planned().warnings)

    def test_a_row_without_a_position_has_nothing_to_compare(self):
        self.stored_zone(self.other)
        self.assertNotIn("point_in_other_component", self.planned(at=None).warnings)

    def test_a_row_on_the_whole_document_is_never_in_another_component(self):
        self.stored_zone(self.other)
        found = self.planned({"12v|lettrine": {"action": "document"}})
        self.assertIn("targets_document", found.warnings)
        self.assertNotIn("point_in_other_component", found.warnings)

    def test_a_zone_in_a_nodegroup_the_reader_may_not_read_holds_nothing(self):
        self.stored_zone(self.other)
        run = self.run_of(components=self.chosen())
        row = self.new_row(run, word="lettrine", position=position())
        with mock.patch.object(
            plan, "readable_nodegroup_ids", return_value=frozenset()
        ):
            ctx = plan.context(run, frames={SERVICE: FRAME})
        found = plan.plan_row(ctx, row)
        self.assertNotIn("point_in_other_component", found.warnings)

    def test_the_same_zone_is_a_warning_when_the_reader_may_read_it(self):
        self.stored_zone(self.other)
        run = self.run_of(components=self.chosen())
        row = self.new_row(run, word="lettrine", position=position())
        ctx = plan.context(run, frames={SERVICE: FRAME})
        self.assertIn("point_in_other_component", plan.plan_row(ctx, row).warnings)


class ComponentZoneTests(PlanCase):
    def planned(self, zones, choice=None, rows=1, frames=True):
        run = self.run_of(
            components=choice or self.create_component(),
            component_zones=zones,
            confirmed_zones=checked_zones(*zones),
        )
        made = [self.new_row(run, word="lettrine") for _ in range(rows)]
        ctx = plan.context(run, frames=self.frames() if frames else None)
        return [plan.plan_row(ctx, r) for r in made]

    def frames(self):
        return {SERVICE: FRAME}

    def zone_ops(self, found):
        return [op for p in found for op in p.ops if op.role == "location"]

    def test_comp_zone_is_a_role_the_plan_writes(self):
        self.assertIn("comp_zone", plan.WRITTEN_ROLES)

    def test_a_created_component_takes_the_zone_of_its_word_and_page(self):
        found = self.planned([export_zone()])
        (op,) = self.zone_ops(found)
        self.assertEqual(
            (op.kind, op.model, op.resource),
            ("tile", "component", "new:component:12v|lettrine"),
        )
        feature = op.values["comp_zone"]
        self.assertEqual(feature["geometry"]["type"], "Polygon")
        self.assertEqual(feature["properties"]["msFrame"], "read")
        self.assertEqual(
            feature["properties"]["nodeId"],
            str(self.nodes[("component", "location_in_document")].nodeid),
        )

    def test_the_zone_comes_after_the_component_it_belongs_to(self):
        (first,) = self.planned([export_zone()])
        roles = [op.role for op in first.ops if op.model == "component"]
        self.assertEqual(roles[0], "")
        self.assertLess(roles.index("part_of"), roles.index("location"))

    def test_twelve_rows_of_the_group_write_one_zone(self):
        found = self.planned([export_zone()], rows=12)
        self.assertEqual(len(self.zone_ops(found)), 1)

    def test_a_zone_of_another_word_or_page_is_not_taken(self):
        for zone in (
            export_zone(label="Initial"),
            export_zone(folio="13r"),
        ):
            self.assertEqual(self.zone_ops(self.planned([zone])), [], zone)

    def test_an_existing_component_keeps_its_own_zone(self):
        choice = {
            "12v|lettrine": {"action": "existing", "component": str(self.part.pk)}
        }
        self.assertEqual(self.zone_ops(self.planned([export_zone()], choice)), [])

    def test_the_dry_run_without_a_kept_read_plans_no_zone(self):
        with mock.patch.object(units, "known_info", return_value=None):
            found = self.planned([export_zone()], frames=False)
        self.assertEqual(self.zone_ops(found), [])

    def checked(self, zone):
        return {"confirmed_zones": checked_zones(zone)}

    def planned_after(self, zones, confirmed):
        run = self.run_of(
            components=self.create_component(),
            component_zones=zones,
            **confirmed,
        )
        made = self.new_row(run, word="lettrine")
        return plan.plan_row(plan.context(run, frames=self.frames()), made)

    def test_a_zone_nobody_checked_on_the_image_is_not_written(self):
        found = self.planned_after([export_zone()], {})
        self.assertEqual(self.zone_ops([found]), [])
        self.assertIn("component_zone_to_check", found.warnings)
        self.assertEqual(found.action, "create")

    def test_a_checked_zone_is_written_and_says_nothing(self):
        zone = export_zone()
        found = self.planned_after([zone], self.checked(zone))
        self.assertEqual(len(self.zone_ops([found])), 1)
        self.assertNotIn("component_zone_to_check", found.warnings)

    def test_a_zone_checked_before_the_export_moved_is_to_check_again(self):
        zone = export_zone()
        moved = {**zone, "position": {**zone["position"], "x": 999}}
        found = self.planned_after([moved], self.checked(zone))
        self.assertEqual(self.zone_ops([found]), [])
        self.assertIn("component_zone_to_check", found.warnings)

    def test_a_zone_the_document_does_not_hold_is_a_warning_not_a_tile(self):
        other = export_zone(image="https://h.example/iiif/3/other.tif")
        (found,) = self.planned([other])
        self.assertEqual(self.zone_ops([found]), [])
        self.assertIn("zone_not_in_document", found.warnings)

    def test_an_unchecked_zone_off_the_document_warns_to_check_not_the_geometry(
        self,
    ):
        other = export_zone(image="https://h.example/iiif/3/other.tif")
        found = self.planned_after([other], {})
        self.assertIn("component_zone_to_check", found.warnings)
        self.assertNotIn("zone_not_in_document", found.warnings)

    def test_the_services_of_the_zones_are_read_with_those_of_the_rows(self):
        run = self.run_of(
            components=self.create_component(), component_zones=[export_zone()]
        )
        self.new_row(run, word="lettrine")
        with mock.patch.object(units, "known_info", return_value=None) as known:
            plan.context(run)
        known.assert_called_once_with(SERVICE)


class RolesTests(PlanCase):
    def test_every_new_role_resolves_to_a_node(self):
        for role in NEW_ROLES:
            self.assertIsNotNone(role_node(*ROLES[role]), role)

    def test_the_plan_reads_every_role_it_writes(self):
        ctx = plan.context(self.run_of())
        for role in plan.WRITTEN_ROLES:
            self.assertIsNotNone(ctx.nodes[role], role)


PKG = Path(__file__).resolve().parents[1] / "pkg" / "graphs" / "resource_models"


class PackageAliasTests(SimpleTestCase):
    def test_the_new_role_aliases_exist_in_the_package_models(self):
        if not PKG.is_dir() or not (PKG / "Analysis.json").exists():
            self.skipTest("the pkg submodule is not checked out")
        files = {
            "analysis": "Analysis",
            "sample": "Sample",
            "component": "Component",
        }
        aliases = {}
        for slug, name in files.items():
            graph = json.loads((PKG / f"{name}.json").read_text("utf-8"))["graph"][0]
            aliases[slug] = {n["alias"] for n in graph["nodes"]}
        for role in NEW_ROLES:
            slug, alias = ROLES[role]
            self.assertIn(alias, aliases[slug], role)
