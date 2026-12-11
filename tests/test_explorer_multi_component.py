"""An analysis observing several Components of one Document, on every Explorer surface.

Usage:
    python manage.py test tests.test_explorer_multi_component --settings="tests.test_settings"
"""

from unittest import mock

from django.http import QueryDict

from manuspectrum.utils.public_visibility import visible_set
from manuspectrum.views.explorer.manifest import build_manifest
from manuspectrum.views.explorer.scopes import resolve_scope
from manuspectrum.views.explorer.service import (
    analysis_payload,
    build_bundle,
    document_payload,
    facet_payload,
    match_payload,
    search_payload,
    structure,
)
from tests.explorer_contract import assert_shape
from tests.explorer_fixtures import CANVAS_2, POINT
from tests.test_explorer_api import FETCH, CorpusCase
from tests.test_explorer_export_package import PackageCase
from tests.test_explorer_manifest import fetched
from tests.test_explorer_service import FORS, GREEN, RED, ServiceCase
from tests.test_explorer_synthesis import SynthesisCase, item_id

FEATURE = "9d2a4f10-61c3-4b8e-a0d7-5c1e3f7b2a64"


def colour_both(case):
    """Red on the open component, green on the second one."""
    ref = case.reference_value
    case.tile(case.components["open"], "color_features", ref(RED, "Red", "Rouge"))
    case.tile(case.components["second"], "color_features", ref(GREEN, "Green", "Vert"))


class TwoComponentCase(ServiceCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.add_two_component_analysis()
        colour_both(cls)
        cls.tile(
            cls.analyses["multi"],
            "analysis_technique_used",
            cls.reference_value(FORS, "Reflectance (FORS)"),
        )
        cls.both = sorted(str(cls.components[k].pk) for k in ("open", "second"))
        cls.multi_id = str(cls.analyses["multi"].pk)

    def search(self, text=""):
        return search_payload(self.query(f"{text}&size=50"), self.anonymous, "en")

    def hit(self, payload):
        (hit,) = [r for r in payload["results"] if r["id"] == self.multi_id]
        return hit

    def facet(self, payload, key):
        return {
            v["id"]: v
            for f in payload["facets"]
            if f["key"] == key
            for v in f["values"]
        }

    def bundle(self):
        return build_bundle(self.anonymous, "en", visible_set(self.anonymous))


class StructureTests(TwoComponentCase):
    def test_the_chain_names_the_document_and_every_component_sorted(self):
        chains = self.bundle().chains

        self.assertEqual(
            chains[self.multi_id], (str(self.documents["open"].pk), tuple(self.both))
        )
        self.assertEqual(
            chains[str(self.analyses["on_document"].pk)],
            (str(self.documents["open"].pk), ()),
        )

    def bundle_without_names_of(self, *keys):
        from manuspectrum.views.explorer import service

        gone = {str(self.components[k].pk) for k in keys}
        real = service.names

        def names(ids, language, user):
            return {k: v for k, v in real(ids, language, user).items() if k not in gone}

        with mock.patch.object(service, "names", names):
            return self.bundle()

    def test_a_row_whose_components_all_lack_a_name_is_left_out(self):
        bundle = self.bundle_without_names_of("open", "second")

        self.assertNotIn(self.multi_id, bundle.by_id)

    def test_a_row_keeps_the_components_that_have_a_name(self):
        bundle = self.bundle_without_names_of("second")

        self.assertEqual(
            bundle.by_id[self.multi_id]["components"],
            [str(self.components["open"].pk)],
        )

    def test_a_component_of_another_document_is_left_out_of_the_chain(self):
        elsewhere = self.components["embargoed"]
        self.tile(
            self.analyses["multi"],
            "component_observed",
            self.refs(self.components["open"], self.components["second"], elsewhere),
        )
        visible = visible_set(self.anonymous)

        document, components = structure(visible, self.anonymous)[self.multi_id]

        self.assertIn(document, {str(d.pk) for d in self.documents.values()})
        if document == str(self.documents["open"].pk):
            self.assertEqual(components, tuple(self.both))
        else:
            self.assertEqual(components, (str(elsewhere.pk),))


class SearchTests(TwoComponentCase):
    def test_the_hit_lists_both_components(self):
        payload = self.search()

        hit = self.hit(payload)
        assert_shape(self, hit, "AnalysisHit")
        self.assertEqual(sorted(c["id"] for c in hit["components"]), self.both)

    def test_filtering_on_either_component_keeps_the_analysis_once(self):
        for component in self.both:
            results = self.search(f"part={component}")["results"]

            self.assertEqual(
                [r["id"] for r in results].count(self.multi_id), 1, component
            )

    def test_the_colour_of_either_component_keeps_the_analysis(self):
        for colour in (RED, GREEN):
            ids = {r["id"] for r in self.search(f"colour={colour}")["results"]}

            self.assertIn(self.multi_id, ids, colour)

    def test_facets_count_the_analysis_once_per_value_and_once_in_the_total(self):
        payload = self.search()

        parts = self.facet(payload, "part")
        for component in self.both:
            rows = [
                r
                for r in payload["results"]
                if component in [c["id"] for c in r["components"]]
            ]
            self.assertEqual(parts[component]["count"], len(rows), component)
        self.assertEqual(parts[str(self.components["second"].pk)]["count"], 1)
        self.assertEqual(self.facet(payload, "colour")[GREEN]["count"], 1)
        self.assertEqual([r["id"] for r in payload["results"]].count(self.multi_id), 1)
        both = self.search(f"part={self.both[0]}&part={self.both[1]}")
        found = [r["id"] for r in both["results"]]
        self.assertEqual(len(found), len(set(found)))
        self.assertEqual(both["total"], len(found))

    def test_the_part_facet_lists_every_component_of_the_row(self):
        facet = facet_payload("part", self.query(), self.anonymous, "en")

        self.assertTrue(set(self.both) <= {v["id"] for v in facet["values"]})


class PeriodTests(TwoComponentCase):
    """``open`` is produced 801-900 and ``second`` 1401-1500: no span in between."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for key, start, end in (("open", "0801", "0900"), ("second", "1401", "1500")):
            cls.tile_values(
                cls.components[key],
                "component",
                date_start_of_production_time=start,
                date_end_of_production_time=end,
                type_of_production_time=False,
            )

    def found(self, text):
        payload = search_payload(self.query(f"{text}&size=50"), self.anonymous, "en")
        return {r["id"] for r in payload["results"]}

    def test_the_row_carries_one_span_per_dated_component(self):
        rows = {r["id"]: r for r in self.bundle().rows}

        self.assertEqual(
            rows[self.multi_id]["periods"]["production"],
            [(801, 900, False), (1401, 1500, False)],
        )

    def test_a_century_between_the_spans_does_not_match(self):
        self.assertNotIn(self.multi_id, self.found("period=1101,1200"))
        self.assertIn(self.multi_id, self.found("period=801,900"))
        self.assertIn(self.multi_id, self.found("period=1450,1460"))

    def test_within_one_span_keeps_the_row(self):
        self.assertIn(self.multi_id, self.found("period=801,900&periodMatch=within"))
        self.assertNotIn(
            self.multi_id, self.found("period=1101,1200&periodMatch=within")
        )

    def test_the_range_facet_counts_the_row_once_in_each_century_it_spans(self):
        facet = search_payload(self.query("size=50"), self.anonymous, "en")["period"]
        rows = self.bundle().rows
        spans = {r["id"]: r["periods"]["production"] or () for r in rows}

        def holding(bucket):
            return {
                i
                for i, found in spans.items()
                if any(s[0] <= bucket["to"] and s[1] >= bucket["from"] for s in found)
            }

        self.assertEqual((facet["min"], facet["max"]), (801, 1500))
        for bucket in facet["buckets"]:
            self.assertEqual(bucket["count"], len(holding(bucket)), bucket)
        in_buckets = [
            b["from"] for b in facet["buckets"] if self.multi_id in holding(b)
        ]
        self.assertEqual(in_buckets, [801, 1401])


class DocumentTests(TwoComponentCase):
    def test_the_document_row_lists_both_components(self):
        payload = document_payload(self.documents["open"].pk, self.anonymous, "en")

        (row,) = [a for a in payload["analyses"] if a["id"] == self.multi_id]
        assert_shape(self, row, "DocumentAnalysis")
        self.assertEqual(row["components"], self.both)
        self.assertTrue(set(self.both) <= {c["id"] for c in payload["components"]})

    def test_match_keeps_the_analysis_through_either_component(self):
        for component in self.both:
            kept = match_payload(
                self.documents["open"].pk,
                self.query(f"part={component}"),
                self.anonymous,
                "en",
            )["kept"]["analyses"]

            self.assertIn(self.multi_id, kept, component)

    def test_the_analysis_payload_lists_both_components(self):
        payload = analysis_payload(self.analyses["multi"].pk, self.anonymous, "en")

        assert_shape(self, payload, "AnalysisPayload")
        self.assertEqual(sorted(c["id"] for c in payload["components"]), self.both)


class MaterialTests(TwoComponentCase):
    def test_a_material_citing_the_analysis_is_linked_to_both_components(self):
        material = self.new_resource("characterization", "Cites the two parts")
        self.tile(material, "object_observed", self.refs(self.documents["open"]))
        self.tile(material, "evidence_analyses", self.refs(self.analyses["multi"]))

        linked = self.bundle().material_components[str(material.pk)]

        self.assertEqual(sorted(linked), self.both)


class EventsTests(TwoComponentCase):
    def test_each_event_lists_the_analysis_once_and_the_component_event_holds_it(self):
        events = self.bundle().events

        for event in events:
            self.assertEqual(
                len(event["analyses"]), len(set(event["analyses"])), event["id"]
            )
        own = [
            e
            for e in events
            if e["type"] == "production"
            and e["carrier"]["id"] == str(self.components["open"].pk)
        ]
        self.assertTrue(own)
        for event in own:
            self.assertIn(self.multi_id, event["analyses"])


class SynthesisTests(SynthesisCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        multi = cls.add_two_component_analysis()
        colour_both(cls)
        cls.tile(multi, "analysis_technique_used", cls.reference_value(FORS, "T fors"))
        cls.zone(multi, [(FEATURE, CANVAS_2, POINT)])

    def test_coverage_counts_it_once_in_each_component_cell_and_once_in_the_row(self):
        payload = self.payload([self.an("multi")])

        (row,) = payload["coverage"]
        self.assertEqual(row["counts"], {item_id(FORS): 1})
        cells = {
            c["component"]["id"]: c["counts"]
            for c in row["components"]
            if c["component"]
        }
        self.assertEqual(
            cells,
            {
                str(self.components[k].pk): {item_id(FORS): 1}
                for k in ("open", "second")
            },
        )
        self.assertFalse([c for c in row["components"] if c["component"] is None])


class ExportTests(PackageCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        multi = cls.add_two_component_analysis()
        cls.tile(
            multi, "literal_location_of_analysis", cls.annotation_value(CANVAS_2, POINT)
        )

    def test_the_analyses_table_has_one_row_naming_both_components(self):
        members = self.members(f"ids=an:{self.analyses['multi'].pk}:-")

        (row,) = self.rows(members["metadata/analyses.csv"])
        self.assertEqual(
            sorted(row["component_id"].split("; ")),
            sorted(str(self.components[k].pk) for k in ("open", "second")),
        )
        self.assertEqual(len(row["component"].split("; ")), 2)

    def test_the_document_package_holds_the_analysis_once(self):
        members = self.members(self.document_query())

        rows = self.rows(members["metadata/analyses.csv"])
        self.assertEqual(
            [r["id"] for r in rows].count(str(self.analyses["multi"].pk)), 1
        )

    def test_the_crate_action_names_both_components_and_the_document(self):
        graph = self.crate(f"ids=an:{self.analyses['multi'].pk}:-")

        actions = [
            e
            for e in graph.values()
            if str(self.analyses["multi"].pk) in str(e.get("@id", "")) and "object" in e
        ]
        self.assertEqual(len(actions), 1)
        self.assertEqual(len(actions[0]["object"]), 3)


class ManifestTests(CorpusCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        multi = cls.add_two_component_analysis()
        cls.tile(
            multi, "literal_location_of_analysis", cls.annotation_value(CANVAS_2, POINT)
        )

    def test_the_explorer_manifest_places_the_analysis_as_a_single_one_would(self):
        twin = self.new_resource("analysis", "X05 — one part")
        self.tile(twin, "component_observed", self.refs(self.components["second"]))
        self.tile(
            twin, "literal_location_of_analysis", self.annotation_value(CANVAS_2, POINT)
        )

        def mentions(analysis):
            scope = resolve_scope(QueryDict(f"ids=an:{analysis.pk}:-"), "en")
            self.assertEqual(list(scope.analyses), [str(analysis.pk)])
            with mock.patch(FETCH, side_effect=fetched):
                return str(build_manifest(scope)).count(str(analysis.pk))

        self.assertEqual(mentions(self.analyses["multi"]), mentions(twin))
