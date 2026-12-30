"""The campaign writes the tiles of the records it creates in bulk: what is stored is what ``Tile.save`` stores.

The same campaign is written twice from the same fixtures, once per value of
``ANALYSIS_BATCH_BULK_WRITE`` (each pass is rolled back), and what each leaves
in the database is compared after the created ids are replaced by the
journal's role and key.

Usage:
    python manage.py test tests.test_analysis_bulk_write --settings=ms82_test_settings --noinput
"""

import collections
import contextlib
import json
import re
import uuid
from unittest import mock

from celery.exceptions import SoftTimeLimitExceeded
from django.db import connection, transaction
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from guardian.models import GroupObjectPermission, UserObjectPermission

from arches.app.datatypes.datatypes import DataTypeFactory
from arches.app.models.models import (
    CardModel,
    ConstraintModel,
    EditLog,
    Function,
    FunctionXGraph,
    GeoJSONGeometry,
    ResourceInstance,
    ResourceXResource,
    TileModel,
)
from arches.app.models.resource import Resource
from arches.app.models.tile import Tile
from arches.app.utils.betterJSONSerializer import JSONSerializer

from manuspectrum.analysis_batches import publish, undo, writer
from manuspectrum.measurement_files.writer import digest
from manuspectrum.models import AnalysisRow, Embargo, EmbargoEvent, MeasurementRun
from tests import test_analysis_write_run as write_run
from tests.test_analysis_plan import position
from tests.test_analysis_undo import UndoCase

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
EPHEMERAL = "<ephemeral>"

ALLOWED = {
    "resources": {
        "id": "database sequence",
        "createdtime": "clock",
        "last_updated": "clock",
        "resourceinstanceid": "replaced by the journal's role and key",
    },
    "tiles": {
        "id": "database sequence",
        "createdtime": "clock",
        "last_updated": "clock",
        "tileid": "replaced by the journal's role and nth occurrence",
        "resourceinstance_id": "replaced by the journal's role and key",
    },
    "relations": {
        "resourcexid": "random id of the relation row",
        "created": "clock",
        "modified": "clock",
    },
    "edit_log": {
        "editlogid": "random id of the row",
        "timestamp": "clock",
        "resourcedisplayname": (
            "Tile.save names the resource as it was before that tile's own "
            "descriptor refresh, the bulk path as it is once the row is written"
        ),
    },
    "geometries": {"id": "database sequence"},
    "embargo": {"id": "database sequence", "created": "clock"},
    "embargo_events": {
        "id": "database sequence",
        "at": "clock",
        "embargo_id": "replaced by the embargoed resource's label",
    },
    "document": {
        "date_created": "clock",
        "date_last_edited": "clock",
    },
    "document_tiles": {
        "id": "database sequence",
        "createdtime": "clock",
        "last_updated": "clock",
    },
    "document_order": (
        "the lists of the document (tiles, ids, terms, strings) are compared as "
        "sets: Arches builds them from an unordered read of the tiles"
    ),
    "journal": {
        "digests": (
            "sha1 of data holding random ids: each is checked against its own "
            "stored tile, then masked"
        ),
    },
    "ephemeral": (
        "uuids made at random in either pass (relation row ids stored in tile "
        "data, zone feature ids): any uuid found in one pass only"
    ),
}


def dump(row, section):
    """Every concrete column of *row* as plain JSON, less the columns ``ALLOWED[section]`` names."""
    skip = ALLOWED.get(section, {})
    out = {}
    for field in row._meta.concrete_fields:
        if field.attname not in skip and field.name not in skip:
            out[field.attname] = getattr(row, field.attname)
    return json.loads(json.dumps(out, default=str, sort_keys=True))


def dump_values(values, section):
    skip = ALLOWED.get(section, {})
    return json.loads(
        json.dumps(
            {k: v for k, v in values.items() if k not in skip},
            default=str,
            sort_keys=True,
        )
    )


def differences(left, right, path=""):
    """The shortest paths at which two JSON values differ, with both sides."""
    if isinstance(left, dict) and isinstance(right, dict):
        found = []
        for key in sorted(set(left) | set(right)):
            if key not in left or key not in right:
                found.append(f"{path}/{key}: {left.get(key)!r} != {right.get(key)!r}")
            else:
                found += differences(left[key], right[key], f"{path}/{key}")
        return found
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        found = []
        for index, (a, b) in enumerate(zip(left, right)):
            found += differences(a, b, f"{path}[{index}]")
        return found
    return [] if left == right else [f"{path}: {left!r} != {right!r}"]


SETS = (
    "tiles",
    "relations",
    "edit_log",
    "geometries",
    "grants",
    "embargo",
    "embargo_events",
    "documents",
    "pairing",
)


def canonical(value):
    """*value* with every list sorted by its JSON text (``ALLOWED["document_order"]``).

    Lists inside a value are sorted too: Arches reads the labels of a list item
    without an order, so two passes may store them in either order.
    """
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted(
            (canonical(v) for v in value),
            key=lambda v: json.dumps(v, sort_keys=True, default=str),
        )
    return value


def labels_of(run):
    """``{created id: label}``: resources by model and key, tiles by resource label, role and rank, the run's transaction as ``TX``."""
    labels = {str(run.transaction_id): "TX"}
    rows = list(AnalysisRow.objects.filter(run=run).order_by("position"))
    for row in rows:
        for made in (row.written or {}).get("resources", []):
            labels[made["id"]] = f"{made['model']}:{made['key']}"
        if row.written and row.written.get("action") == "complete":
            labels[str(row.analysis_id)] = f"stored:{row.key}"
    seen = collections.Counter()
    for row in rows:
        for entry in (row.written or {}).get("tiles", []):
            owner = labels.get(entry["resource"], f"other:{entry['resource']}")
            rank = seen[(owner, entry["role"])]
            seen[(owner, entry["role"])] += 1
            labels[entry["id"]] = f"tile:{owner}/{entry['role']}#{rank}"
    return labels


def scrub(value, labels):
    """*value* (JSON) with every uuid of *labels* replaced by its label, in strings and in keys."""

    def text(string):
        return UUID.sub(lambda m: labels.get(m.group(0), m.group(0)), string)

    if isinstance(value, str):
        return text(value)
    if isinstance(value, list):
        return [scrub(v, labels) for v in value]
    if isinstance(value, dict):
        return {text(k): scrub(v, labels) for k, v in value.items()}
    return value


def document_of(resource_id):
    """The document ``Resource.index`` would send to Elasticsearch, and its terms' sources, without sending anything."""
    resource = Resource.objects.get(pk=resource_id)
    document, terms = resource.get_documents_to_index(
        datatype_factory=DataTypeFactory(),
        node_datatypes={
            str(n["nodeid"]): n["datatype"]
            for n in resource.get_serialized_graph()["nodes"]
        },
    )
    document["root_ontology_class"] = resource.get_root_ontology()
    doc = JSONSerializer().serializeToPython(document)
    doc = {k: v for k, v in doc.items() if k not in ALLOWED["document"]}
    doc["tiles"] = sorted(
        (
            {k: v for k, v in t.items() if k not in ALLOWED["document_tiles"]}
            for t in doc.get("tiles", [])
        ),
        key=lambda t: UUID.sub(EPHEMERAL, json.dumps(t, sort_keys=True, default=str)),
    )
    for name in ("ids", "strings"):
        if isinstance(doc.get(name), list):
            doc[name] = sorted(
                doc[name],
                key=lambda v: UUID.sub(
                    EPHEMERAL, json.dumps(v, sort_keys=True, default=str)
                ),
            )
    return json.loads(
        json.dumps(
            {
                "document": doc,
                "terms": sorted(
                    json.dumps(t["_source"], default=str, sort_keys=True) for t in terms
                ),
            },
            default=str,
            sort_keys=True,
        )
    )


class BulkCase(UndoCase):
    """Campaigns written under both values of the switch, each pass rolled back."""

    def setUp(self):
        super().setUp()
        self.name_descriptors()

    def name_descriptors(self):
        """The project's descriptor function on the three graphs: a name and a map popup from the label, an Analysis description from its Sample (a name read from another resource)."""
        function = Function.objects.get(classname="MultiDescriptor")
        label = {slug: self.nodes[(slug, "label_of_name")] for slug in self.graph_slugs}
        for slug in self.graph_slugs:
            own = {
                "nodegroup_id": str(label[slug].nodegroup_id),
                "string_template": f"<{label[slug].alias}>",
            }
            description = own
            if slug == "analysis":
                sample = self.nodes[("analysis", "sample_used")]
                description = {
                    "nodegroup_id": str(sample.nodegroup_id),
                    "string_template": "<sample_used>",
                }
            FunctionXGraph.objects.create(
                graph=self.graphs[slug],
                function=function,
                config={
                    "descriptor_types": {
                        "name": own,
                        "map_popup": own,
                        "description": description,
                    }
                },
            )

    graph_slugs = ("analysis", "sample", "component")

    def build(self, embargo=False):
        """A campaign over the cases of the brief; returns its run, in ``writing``."""
        self.counter = 0
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        self.tile(stored, "analysis_start_date", "2025-11-03")
        self.stored_one = stored
        options = {
            "components": self.create_component(),
            "operators": [str(self.operator_person.pk)],
            "place": str(self.lyon.pk),
            "instruments": {"xrf": str(self.instrument.pk)},
        }
        if embargo:
            options["embargo"] = True
        run = self.writing(**options)
        run.project_id = self.p1.pk
        run.save()
        rows = [
            dict(key="r1", code="X01", word="lettrine", sample=True, point="blue 1"),
            dict(
                key="r2",
                code="X02",
                word="lettrine",
                sample=True,
                point="blue 1",
                position=position(300, 400),
            ),
            dict(key="r3", code="X03", point="p3", position=position(120, 220)),
            dict(key="r4", code="X04", point="p3"),
            dict(key="r5", code="X06"),
        ]
        for cells in rows:
            self.new_row(run, **cells)
        self.row(
            run,
            key="r6",
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            position=position(),
        )
        later = self.new_resource("analysis", "X07 - f12v")
        self.tile(later, "component_observed", self.refs(self.document))
        self.row(
            run,
            key="r7",
            analysis_id=later.pk,
            technique="xrf",
            code="X07",
            folio="12v",
            sample=True,
        )
        return run

    def pairing(self, every, labels):
        """Each resource-instance value a tile of *every* stores, with the ``resource_x_resource`` row its ``resourceXresourceId`` names; every id must name one."""
        relations = {
            str(r.resourcexid): r
            for r in ResourceXResource.objects.filter(from_resource_id__in=every)
        }
        found = []
        for tile in TileModel.objects.filter(resourceinstance_id__in=every):
            for node, value in tile.data.items():
                for item in value if isinstance(value, list) else []:
                    if not (isinstance(item, dict) and "resourceXresourceId" in item):
                        continue
                    relation = relations.get(item["resourceXresourceId"])
                    self.assertIsNotNone(relation, f"relation of {item} in {tile.pk}")
                    found.append(
                        json.dumps(
                            {
                                "tile": labels.get(str(tile.pk), "extra"),
                                "owner": str(tile.resourceinstance_id),
                                "node": node,
                                "to": item["resourceId"],
                                "relation": [
                                    str(relation.from_resource_id),
                                    str(relation.to_resource_id),
                                    str(relation.node_id),
                                    str(relation.tile_id),
                                ],
                            },
                            sort_keys=True,
                        )
                    )
        self.assertTrue(found, "the campaign stores resource-instance values")
        return sorted(found)

    def snapshot(self, run):
        """What the written campaign left, with created ids replaced by labels; ``(sections, raw uuids found)``."""
        labels = labels_of(run)
        rows = list(AnalysisRow.objects.filter(run=run).order_by("position"))
        created = {
            made["id"]: labels[made["id"]]
            for row in rows
            for made in (row.written or {}).get("resources", [])
        }
        stored = {
            str(row.analysis_id): f"stored:{row.key}"
            for row in rows
            if row.written and row.written["action"] == "complete"
        }
        every = set(created) | set(stored)
        labels = {**labels, **stored}
        out = {}

        out["resources"] = {
            labels[pk]: dump(ResourceInstance.objects.get(pk=pk), "resources")
            for pk in sorted(every)
        }
        tiles = collections.defaultdict(list)
        for tile in TileModel.objects.filter(resourceinstance_id__in=every):
            tiles[
                labels.get(
                    str(tile.pk),
                    f"extra:{labels[str(tile.resourceinstance_id)]}/{tile.nodegroup_id}",
                )
            ].append(dump(tile, "tiles"))
        out["tiles"] = {
            label: sorted(items, key=lambda i: json.dumps(i, sort_keys=True))
            for label, items in tiles.items()
        }
        out["relations"] = sorted(
            json.dumps(dump(r, "relations"), sort_keys=True)
            for r in ResourceXResource.objects.filter(from_resource_id__in=every)
            | ResourceXResource.objects.filter(to_resource_id__in=every)
        )
        out["edit_log"] = [
            dump(e, "edit_log")
            for e in EditLog.objects.filter(
                resourceinstanceid__in=[str(pk) for pk in every]
            )
        ]
        out["geometries"] = sorted(
            json.dumps(dump(g, "geometries"), sort_keys=True)
            for g in GeoJSONGeometry.objects.filter(resourceinstance_id__in=every)
        )
        out["grants"] = sorted(
            [
                *(
                    ("user", g.user_id, g.permission.codename, g.object_pk)
                    for g in UserObjectPermission.objects.filter(
                        object_pk__in=[str(pk) for pk in every]
                    ).select_related("permission")
                ),
                *(
                    ("group", g.group_id, g.permission.codename, g.object_pk)
                    for g in GroupObjectPermission.objects.filter(
                        object_pk__in=[str(pk) for pk in every]
                    ).select_related("permission")
                ),
            ],
            key=str,
        )
        out["embargo"] = sorted(
            json.dumps(dump(e, "embargo"), sort_keys=True)
            for e in Embargo.objects.filter(resourceinstance_id__in=every)
        )
        out["embargo_events"] = sorted(
            json.dumps(
                {
                    **dump(e, "embargo_events"),
                    "resource": str(e.embargo.resourceinstance_id),
                },
                sort_keys=True,
            )
            for e in EmbargoEvent.objects.filter(
                embargo__resourceinstance_id__in=every
            ).select_related("embargo")
        )
        journals = {}
        for row in rows:
            journal = json.loads(json.dumps(row.written or {}))
            for tile_id, value in journal.get("digests", {}).items():
                stored_data = TileModel.objects.get(pk=tile_id).data
                self.assertEqual(value, digest(stored_data), f"digest of {tile_id}")
            journal["digests"] = {k: "ok" for k in journal.get("digests", {})}
            journals[row.key] = journal
        out["journals"] = journals
        out["row_states"] = {r.key: (r.state, r.error) for r in rows}
        out["documents"] = {
            labels[pk]: document_of(pk) for pk in sorted(every, key=labels.get)
        }
        out["pairing"] = self.pairing(every, labels)
        out = scrub(out, labels)
        return out, set(UUID.findall(json.dumps(out)))

    def outcomes(self, run):
        """What publishing and then removing the campaign does: counts and the removal's report, ids masked."""
        labels = labels_of(run)
        created = [
            pk
            for pk in labels
            if pk
            in {
                made["id"]
                for row in AnalysisRow.objects.filter(run=run)
                for made in (row.written or {}).get("resources", [])
            }
        ]
        point = transaction.savepoint()
        published = publish.publish(run, self.user)
        transaction.savepoint_rollback(point)
        MeasurementRun.objects.filter(pk=run.pk).update(state="undoing")
        run.refresh_from_db()
        calls = 0
        with self.commit_at_once():
            while undo.undo_run(run):
                calls += 1
                self.assertLess(calls, 60)
        run.refresh_from_db()
        left = {
            "resources": ResourceInstance.objects.filter(pk__in=created).count(),
            "tiles": TileModel.objects.filter(resourceinstance_id__in=created).count(),
            "relations": ResourceXResource.objects.filter(
                from_resource_id__in=created
            ).count(),
        }
        return scrub(
            {
                "published": published,
                "run": run.state,
                "rows": sorted(
                    AnalysisRow.objects.filter(run=run).values_list("key", "state")
                ),
                "report": undo.report(run),
                "left": left,
            },
            labels,
        )

    def written(self, bulk, embargo=False):
        """``(snapshot, uuids it holds, outcomes)`` of the campaign written with the switch at *bulk*; the whole pass is rolled back."""
        with transaction.atomic():
            with override_settings(ANALYSIS_BATCH_BULK_WRITE=bulk):
                run = self.build(embargo)
                self.run = run
                self.drive(run)
            self.assertEqual(
                run.state, "written", run.error if hasattr(run, "error") else ""
            )
            states = AnalysisRow.objects.filter(run=run).values_list("state", "error")
            self.assertEqual(
                sorted(states), [("written", "")] * 7, "every row is written"
            )
            snapshot, found = self.snapshot(run)
            outcomes = self.outcomes(run)
            transaction.set_rollback(True)
        return snapshot, found, outcomes

    def same(self, first, second):
        """The two passes hold the same, ephemeral uuids (found in one pass only) masked; reports each section that differs."""
        (a, found_a, out_a), (b, found_b, out_b) = first, second
        common = found_a & found_b

        def mask(value):
            text = UUID.sub(
                lambda m: m.group(0) if m.group(0) in common else EPHEMERAL,
                json.dumps(value, sort_keys=True),
            )
            return json.loads(text)

        a, b, out_a, out_b = mask(a), mask(b), mask(out_a), mask(out_b)
        for side in (a, b):
            for name in SETS:
                side[name] = canonical(side[name])
        found = differences(a, b)
        if found:
            self.fail("the passes differ:\n" + "\n".join(found[:40]))
        self.assertEqual(out_a, out_b, "publish and undo")
        self.assertEqual(out_b["run"], "undone")
        self.assertEqual(out_b["left"], {"resources": 0, "tiles": 0, "relations": 0})
        self.assertTrue(out_b["published"]["published"] > 0)
        return a


class IdentityTests(BulkCase):
    def test_two_passes_with_the_switch_off_hold_the_same(self):
        first = self.written(False)
        second = self.written(False)
        self.same(first, second)

    def test_the_campaign_written_in_bulk_holds_what_tile_save_stores(self):
        reference = self.written(False)
        bulk = self.written(True)
        self.named(self.same(reference, bulk))

    def named(self, merged):
        """The descriptors the identity compares are real: names, and a description read from another resource."""
        analysis = merged["resources"]["analysis:r1"]["descriptors"]
        self.assertEqual(analysis["en"]["name"], "X01 - initial - f12v")
        self.assertIn("Sample", analysis["en"]["description"])

    def test_an_embargoed_campaign_written_in_bulk_holds_what_tile_save_stores(self):
        reference = self.written(False, embargo=True)
        bulk = self.written(True, embargo=True)
        merged = self.same(reference, bulk)
        self.assertTrue(merged["grants"] and merged["embargo"])
        self.named(merged)


class EmbargoScopeTests(BulkCase):
    def embargoed(self, shared):
        with override_settings(SHARED_RECORD_GRAPH_SLUGS=shared):
            snapshot, _, _ = self.written(True, embargo=True)
        return len(snapshot["embargo"])

    def test_the_embargo_leaves_out_exactly_the_models_that_carry_no_record_permission(
        self,
    ):
        default = ("document", "component", "group", "person", "place")
        every = self.embargoed(default)
        fewer = self.embargoed((*default, "sample"))
        more = self.embargoed(tuple(s for s in default if s != "component"))
        self.assertLess(fewer, every)
        self.assertGreater(more, every)


class DescriptorTests(BulkCase):
    """A name or a description that reads another record of the row is what ``Tile.save`` leaves, whichever tiles of the record went in bulk."""

    def after(self, bulk, triggering=None):
        """``{label: (descriptors, document)}`` of the records a Sample-asking row creates, written with the switch at *bulk*; the pass is rolled back."""
        with transaction.atomic():
            with override_settings(ANALYSIS_BATCH_BULK_WRITE=bulk):
                if triggering is not None:
                    FunctionXGraph.objects.create(
                        graph=self.graphs["analysis"],
                        function=Function.objects.get(classname="XYTechniqueConfig"),
                        config={"triggering_nodegroups": triggering},
                    )
                self.counter = 0
                run = self.writing(components=self.create_component())
                self.new_row(run, key="r1", code="X01", word="lettrine", sample=True)
                self.drive(run)
            self.assertEqual(run.state, "written")
            labels = labels_of(run)
            found = {
                labels[made["id"]]: (
                    ResourceInstance.objects.get(pk=made["id"]).descriptors,
                    document_of(made["id"]),
                )
                for row in AnalysisRow.objects.filter(run=run)
                for made in row.written["resources"]
            }
            transaction.set_rollback(True)
        return scrub(json.loads(json.dumps(found, default=str)), labels)

    def test_every_tile_of_the_analysis_on_tile_save_and_its_sample_in_bulk(self):
        reference = self.after(False, triggering=[])
        bulk = self.after(True, triggering=[])
        self.assertIn("Sample", reference["analysis:r1"][0]["en"]["description"])
        self.assertEqual(
            reference["analysis:r1"][0], bulk["analysis:r1"][0], "descriptors"
        )
        self.assertEqual(
            differences(
                json.loads(UUID.sub(EPHEMERAL, json.dumps(reference))),
                json.loads(UUID.sub(EPHEMERAL, json.dumps(bulk))),
            ),
            [],
        )


class Spied(BulkCase):
    """One row written with the switch at *bulk* while ``Tile.save`` and the tile ``bulk_create`` are watched."""

    def write_spied(self, bulk, rows, **options):
        run = self.writing(components=self.create_component(), **options)
        self.run = run
        built = [self.new_row(run, **cells) for cells in rows]
        saved, inserted = [], []
        real_save = Tile.save
        real_create = TileModel.objects.bulk_create

        def save(tile, **kwargs):
            saved.append(tile)
            return real_save(tile, **kwargs)

        def create(objs, *args, **kwargs):
            objs = list(objs)
            if objs and isinstance(objs[0], TileModel):
                inserted.append(objs)
            return real_create(objs, *args, **kwargs)

        with (
            override_settings(ANALYSIS_BATCH_BULK_WRITE=bulk),
            mock.patch.object(Tile, "save", autospec=True, side_effect=save),
            mock.patch.object(TileModel.objects, "bulk_create", side_effect=create),
        ):
            self.drive(run)
        self.assertEqual(run.state, "written")
        return built, saved, inserted

    def created_ids(self):
        return {
            made["id"]
            for row in AnalysisRow.objects.filter(run=self.run)
            for made in (row.written or {}).get("resources", [])
        }

    def groups(self, tiles):
        return {str(t.nodegroup_id) for t in tiles}

    def nodegroup(self, alias, slug="analysis"):
        return str(self.nodes[(slug, alias)].nodegroup_id)


class EligibilityTests(Spied):
    ROWS = [dict(code="X01", word="lettrine", sample=True, point="p1")]

    def test_every_tile_of_a_created_resource_goes_in_bulk_without_a_zone(self):
        _, saved, inserted = self.write_spied(True, self.ROWS)
        self.assertEqual(saved, [])
        (one,) = inserted
        made = self.created_ids()
        self.assertEqual({str(t.resourceinstance_id) for t in one} <= made, True)
        self.assertEqual(
            len(one), sum(len(r.written["tiles"]) for r in AnalysisRow.objects.all())
        )

    def test_the_switch_off_saves_every_tile_with_tile_save(self):
        _, saved, inserted = self.write_spied(False, self.ROWS)
        self.assertEqual(inserted, [])
        self.assertEqual(
            len(saved), sum(len(r.written["tiles"]) for r in AnalysisRow.objects.all())
        )

    def test_a_zone_goes_through_tile_save_and_the_rest_in_bulk(self):
        rows = [dict(self.ROWS[0], position=position())]
        _, saved, inserted = self.write_spied(True, rows)
        zones = {
            self.nodegroup("literal_location_of_analysis"),
            self.nodegroup("location_in_object_of_sampling_taking", "sample"),
        }
        self.assertEqual(self.groups(saved), zones)
        self.assertEqual(len(saved), 2, "the Analysis's zone and the Sample's")
        one = [t for batch in inserted for t in batch]
        self.assertFalse(zones & self.groups(one))
        self.assertTrue(len(one) > 5)
        for tile in saved:
            stored = TileModel.objects.get(pk=tile.tileid)
            features = [
                v["features"]
                for v in stored.data.values()
                if isinstance(v, dict) and v.get("features")
            ]
            self.assertEqual(
                [f[0]["properties"]["msFrame"] for f in features], ["read"]
            )

    def test_the_tiles_added_to_a_stored_resource_go_through_tile_save(self):
        stored = self.new_resource("analysis", "X05 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        run = self.writing(operators=[str(self.operator_person.pk)])
        self.run = run
        self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X05",
            folio="12v",
            position=position(),
        )
        saved = []
        real = Tile.save

        def save(tile, **kwargs):
            saved.append(tile)
            return real(tile, **kwargs)

        with (
            mock.patch.object(Tile, "save", autospec=True, side_effect=save),
            mock.patch.object(
                TileModel.objects, "bulk_create", side_effect=AssertionError("bulk")
            ),
        ):
            self.drive(run)
        self.assertEqual(run.state, "written")
        self.assertTrue(saved)
        self.assertEqual({str(t.resourceinstance_id) for t in saved}, {str(stored.pk)})

    def test_a_graph_function_triggered_by_a_nodegroup_keeps_its_tiles_on_tile_save(
        self,
    ):
        group = self.nodegroup("analysis_technique_used")
        self.bind_function(self.graphs["analysis"], [group])
        _, saved, inserted = self.write_spied(True, self.ROWS)
        self.assertEqual(self.groups(saved), {group})
        self.assertNotIn(group, self.groups(inserted[0]))
        self.assertTrue(len(inserted[0]) > 5)

    def test_a_graph_function_triggered_by_every_nodegroup_keeps_the_graphs_tiles_on_tile_save(
        self,
    ):
        self.bind_function(self.graphs["analysis"], [])
        _, saved, inserted = self.write_spied(True, self.ROWS)
        analysis = next(
            made["id"]
            for r in AnalysisRow.objects.all()
            for made in r.written["resources"]
            if made["model"] == "analysis"
        )
        self.assertEqual({str(t.resourceinstance_id) for t in saved}, {analysis})
        self.assertNotIn(analysis, {str(t.resourceinstance_id) for t in inserted[0]})
        self.assertTrue(inserted[0])

    def test_a_global_function_keeps_every_tile_on_tile_save(self):
        function = Function.objects.get(classname="XYTechniqueConfig")
        Function.objects.create(
            functionid=uuid.uuid4(),
            name="global stand-in",
            functiontype="global",
            modulename=function.modulename,
            classname=function.classname,
            defaultconfig={},
        )
        _, saved, inserted = self.write_spied(True, self.ROWS)
        self.assertEqual(inserted, [])
        self.assertTrue(saved)

    def test_a_primary_descriptors_function_never_blocks_the_bulk_path(self):
        self.assertTrue(
            FunctionXGraph.objects.filter(
                graph=self.graphs["analysis"],
                function__functiontype="primarydescriptors",
            ).exists()
        )
        _, saved, inserted = self.write_spied(True, self.ROWS)
        self.assertEqual(saved, [])

    def test_a_card_with_a_unique_constraint_keeps_its_tiles_on_tile_save(self):
        group = self.nodegroup("value_of_identifier")
        card = CardModel.objects.get(nodegroup_id=group)
        ConstraintModel.objects.create(card=card, uniquetoallinstances=False)
        _, saved, inserted = self.write_spied(True, self.ROWS)
        self.assertEqual(self.groups(saved), {group})
        self.assertNotIn(group, self.groups(inserted[0]))

    def test_a_nodegroup_holding_a_file_list_is_never_bulk(self):
        group = self.nodegroup("measurement_point_data")
        ctx = self.ctx(self.writing())
        self.assertEqual(writer._group_facts(ctx, group), (False, True))

    def test_the_decisions_are_read_once_per_graph_and_per_chunk(self):
        run = self.writing(components=self.create_component())
        for n in range(3):
            self.new_row(run, code=f"X0{n}", word="lettrine")
        self.run = run
        with CaptureQueriesContext(connection) as captured:
            self.drive(run)
        reads = [
            q["sql"]
            for q in captured.captured_queries
            if "functions_x_graphs" in q["sql"]
            and "NOT" in q["sql"]
            and "primarydescriptors" in q["sql"]
        ]
        self.assertEqual(len(reads), 2, "the Component's graph and the Analysis's")
        globals_ = [q for q in captured.captured_queries if "'global'" in q["sql"]]
        self.assertEqual(len(globals_), 1)

    def bind_function(self, graph, triggering):
        function = Function.objects.get(classname="XYTechniqueConfig")
        FunctionXGraph.objects.create(
            graph=graph,
            function=function,
            config={"triggering_nodegroups": triggering},
        )


class FailureTests(Spied):
    def row_and_counts(self):
        run = self.writing(components=self.create_component())
        self.run = run
        row = self.new_row(run, code="X01", word="lettrine", sample=True, point="p1")
        return run, row

    def counts(self):
        return {
            "resources": ResourceInstance.objects.count(),
            "tiles": TileModel.objects.count(),
            "relations": ResourceXResource.objects.count(),
            "edits": EditLog.objects.count(),
        }

    def test_a_failure_of_the_edit_log_insert_leaves_nothing_of_the_row(self):
        run, row = self.row_and_counts()
        before = self.counts()
        with mock.patch.object(
            EditLog.objects, "bulk_create", side_effect=RuntimeError("edit log")
        ):
            self.drive(run)
        row.refresh_from_db()
        self.assertEqual((row.state, row.error), ("failed", "write_failed"))
        self.assertEqual(self.counts(), before)

    def test_a_refusal_after_the_insert_leaves_nothing_of_the_row(self):
        run, row = self.row_and_counts()
        before = self.counts()
        with mock.patch.object(
            writer.bulk_tiles, "save_descriptors", side_effect=ValueError("late")
        ):
            self.drive(run)
        row.refresh_from_db()
        self.assertEqual((row.state, row.error), ("failed", "write_failed"))
        self.assertEqual(self.counts(), before)

    def test_a_tile_whose_graph_gives_no_node_table_fails_the_row_as_tile_save_would(
        self,
    ):
        run, row = self.row_and_counts()
        before = self.counts()
        with mock.patch.object(writer.bulk_tiles, "nodes_by_id", return_value={}):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.drive(run)
        row.refresh_from_db()
        self.assertEqual((row.state, row.error), ("failed", "write_failed"))
        self.assertEqual(self.counts(), before)

    def test_a_key_of_the_tile_data_missing_from_the_node_table_fails_the_row(self):
        run, row = self.row_and_counts()
        before = self.counts()
        real = writer.bulk_tiles.nodes_by_id

        def without_one(graph):
            nodes = real(graph)
            nodes.pop(str(self.nodes[("analysis", "label_of_name")].nodeid), None)
            return nodes

        with mock.patch.object(writer.bulk_tiles, "nodes_by_id", without_one):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.drive(run)
        row.refresh_from_db()
        self.assertEqual((row.state, row.error), ("failed", "write_failed"))
        self.assertEqual(self.counts(), before)

    def test_the_soft_time_limit_rises_and_the_row_stays_ready(self):
        run, row = self.row_and_counts()
        before = self.counts()
        with (
            mock.patch.object(
                TileModel.objects, "bulk_create", side_effect=SoftTimeLimitExceeded()
            ),
            self.commit_at_once(),
        ):
            with self.assertRaises(SoftTimeLimitExceeded):
                writer.write_run(run)
        row.refresh_from_db()
        self.assertEqual(row.state, "ready")
        self.assertEqual(self.counts(), before)


class MidRowFailureTests(Spied):
    """The bulk twins of the ``Tile.save`` refusal tests of ``test_analysis_writer``: the writer's patch point (``_save_tile``) is not on the bulk path."""

    def failing_hook(self, fail_at):
        real = writer.bulk_tiles.run_hook
        calls = []

        after = Tile.datatype_post_save_actions

        def step(name):
            calls.append(name)
            if fail_at(calls):
                raise RuntimeError("boom")

        def hook(tiles, nodes, factory, name):
            step(name)
            return real(tiles, nodes, factory, name)

        def post(tile, request=None):
            step("post_tile_save")
            return after(tile, request)

        patches = contextlib.ExitStack()
        patches.enter_context(mock.patch.object(writer.bulk_tiles, "run_hook", hook))
        patches.enter_context(
            mock.patch.object(Tile, "datatype_post_save_actions", post)
        )
        return patches

    def test_a_failed_row_leaves_no_resource_and_no_tile(self):
        run = self.writing(components=self.create_component())
        row = self.new_row(run, word="lettrine", sample=True, point="blue 1")
        ctx = self.ctx(run)
        before = (
            TileModel.objects.count(),
            ResourceInstance.objects.count(),
            EditLog.objects.count(),
            ResourceXResource.objects.count(),
        )
        with self.failing_hook(lambda calls: len(calls) == 3):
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

    def test_a_row_failed_after_its_insert_leaves_nothing_and_the_next_row_plans_its_component(
        self,
    ):
        run = self.writing(components=self.create_component())
        first = self.new_row(run, word="lettrine")
        second = self.new_row(run, word="lettrine", code="X04")
        ctx = self.ctx(run)
        before = (TileModel.objects.count(), ResourceInstance.objects.count())
        with self.failing_hook(lambda calls: "post_tile_save" in calls):
            with self.assertLogs("manuspectrum.analysis_batches.writer", "ERROR"):
                self.assertEqual(self.write(run, first, ctx).state, "failed")
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )
        self.assertEqual(self.write(run, second, ctx).state, "written")
        models = [r["model"] for r in self.row_now(second).written["resources"]]
        self.assertEqual(models, ["component", "analysis"])

    def test_the_time_limit_in_a_hook_rolls_the_row_back_and_leaves_it_ready(self):
        run = self.writing()
        row = self.new_row(run)
        ctx = self.ctx(run)
        before = (TileModel.objects.count(), ResourceInstance.objects.count())

        with mock.patch.object(
            Tile, "datatype_post_save_actions", side_effect=SoftTimeLimitExceeded()
        ):
            with self.assertRaises(SoftTimeLimitExceeded):
                self.write(run, row, ctx)
        self.assertEqual(self.row_now(row).state, "ready")
        self.assertEqual(
            (TileModel.objects.count(), ResourceInstance.objects.count()), before
        )
        self.assertEqual(ctx.resolved, {})
        self.assertEqual(self.write(run, row, ctx).state, "written")


class ViewUndoTests(write_run.MicroViewWriteCase, UndoCase):
    """The undo takes the macro/micro views back through the tile journal."""

    def stored_with_view(self):
        stored = self.new_resource("analysis", "X07 - f12v")
        self.tile(stored, "component_observed", self.refs(self.document))
        run = self.writing()
        self.run = run
        row = self.row(
            run,
            analysis_id=stored.pk,
            technique="xrf",
            code="X07",
            folio="12v",
            date="2026-02-12",
        )
        self.view(row, "S1_f12v_X07_loupe.jpg", self.JPEG)
        self.drive(run)
        self.assertEqual(self.states(run), ["written"])
        return stored, row

    JPEG = b"\xff\xd8\xff\xe0jpeg-bytes"

    def test_the_undo_removes_the_view_tile_and_the_parent_the_row_made(self):
        stored, row = self.stored_with_view()
        written = self.written(row)
        roles = [t["role"] for t in written["tiles"]]
        self.assertIn("micro", roles)
        self.assertIn("parent", roles)
        self.undo()
        self.assertEqual(self.row_states(), ["undone"])
        self.assertEqual(self.micro_tiles(str(stored.pk)), [])
        self.assertFalse(
            TileModel.objects.filter(
                resourceinstance_id=stored.pk, nodegroup_id=self.wrapper.nodegroup_id
            ).exists()
        )
        self.assertTrue(
            TileModel.objects.filter(
                resourceinstance_id=stored.pk,
                nodegroup_id=self.nodes[
                    ("analysis", "component_observed")
                ].nodegroup_id,
            ).exists()
        )

    def test_a_view_edited_since_is_kept(self):
        stored, row = self.stored_with_view()
        (tile,) = self.micro_tiles(str(stored.pk))
        node = str(self.nodes[("analysis", "micro_macro_imaging")].nodeid)
        tile.data[node][0]["name"] = "renamed.jpg"
        tile.save()
        self.undo()
        self.assertEqual(self.row_states(), ["kept"])
        self.assertEqual(len(self.micro_tiles(str(stored.pk))), 1)
