"""An analysis observing several components: summary rollups and IIIF.

Usage:
    python manage.py test tests.test_analysis_component_observed_list --settings="tests.test_settings"
"""

import uuid
from unittest import mock

from django.test import Client, SimpleTestCase


from manuspectrum.constants.summary_configs import SEED_CONFIGS
from manuspectrum.iiif import ids
from manuspectrum.views.summary_service import run_rollup
from tests.explorer_fixtures import CANVAS, MANIFEST, POINT, SOURCE_MANIFEST, IIIFCase
from tests.test_summary_service import (
    analysis_index,
    component_index,
    document_index,
    page,
)


class ObservedIndex:
    """A search index of Analyses, each listing the Components it observes in ``ids``."""

    def __init__(self, observed):
        self.observed = observed

    def search(self, index=None, **kwargs):
        filters = kwargs["query"]["bool"]["filter"]
        wanted = next(
            f["nested"]["query"]["bool"]["filter"][0]["terms"]["ids.id"]
            for f in filters
            if "nested" in f
        )
        hits = [a for a, targets in self.observed.items() if set(targets) & set(wanted)]
        return page(len(hits), hits)


class SeveralComponentsSummaryTests(SimpleTestCase):
    def test_an_analysis_observing_two_components_is_counted_once_in_each(self):
        rollup = next(
            r for r in SEED_CONFIGS["component"]["rollups"] if r["key"] == "analyses"
        )
        indexes = {
            "document": document_index(),
            "component": component_index(),
            "analysis": analysis_index(),
        }
        es = ObservedIndex({"both": ["c-1", "c-2"], "only-first": ["c-1"]})
        with mock.patch(
            "manuspectrum.views.summary_service.list_labels", return_value={}
        ):
            counts = {
                component: run_rollup(
                    es,
                    "test_resources",
                    {"resourceinstanceid": component, "tiles": []},
                    rollup,
                    indexes,
                    2,
                    "en",
                )["count"]
                for component in ("c-1", "c-2")
            }
        self.assertEqual(counts, {"c-1": 2, "c-2": 1})


class SeveralComponentsIIIFTests(IIIFCase):
    def setUp(self):
        super().setUp()
        self.visitor = Client()

    def second_component(self, document):
        component = self.new_resource("component", "f. 2r — rubric")
        self.tile(component, "item_visual_is_part_of_document", self.refs(document))
        return component

    def test_the_annotation_of_an_analysis_observing_two_components_names_both(self):
        document = self.documents["open"]
        second = self.second_component(document)
        analysis = self.new_resource("analysis", "X10 — two components")
        self.tile(
            analysis,
            "component_observed",
            self.refs(self.components["open"], second),
        )
        feature = str(uuid.uuid4())
        self.zone(analysis, [(feature, CANVAS, POINT)])

        body = self.visitor.get(f"/iiif/v3/annotation/{analysis.pk}").content.decode()

        for component in (self.components["open"], second):
            self.assertIn(ids.report(component.pk), body)

    def test_an_analysis_also_observing_another_document_stays_on_its_own_canvas(self):
        other_manifest = "https://example.org/iiif/ms60/manifest"
        other_canvas = "https://example.org/iiif/ms60/canvas/f1r"
        other = self.new_resource("document", "Ms 60")
        self.tile(other, "facsimiles", other_manifest)
        other_component = self.new_resource("component", "f. 1r — Ms 60")
        self.tile(other_component, "item_visual_is_part_of_document", self.refs(other))
        analysis = self.new_resource("analysis", "X11 — two documents")
        self.tile(
            analysis,
            "component_observed",
            self.refs(self.components["open"], other_component),
        )
        feature = str(uuid.uuid4())
        self.zone(analysis, [(feature, CANVAS, POINT)])
        manifests = {
            MANIFEST: SOURCE_MANIFEST,
            other_manifest: {
                **SOURCE_MANIFEST,
                "id": other_manifest,
                "items": [{**SOURCE_MANIFEST["items"][0], "id": other_canvas}],
            },
        }
        self.fetch.side_effect = manifests.get

        def zones_of(document, page_number):
            url = f"/iiif/v3/annotation-collection/{document.pk}/page-{page_number}"
            response = self.visitor.get(url)
            self.assertEqual(response.status_code, 200, url)
            return [item["id"] for item in response.json()["items"]]

        mine = ids.annotation(analysis.pk, feature)
        self.assertIn(mine, zones_of(self.documents["open"], 1))
        self.assertNotIn(mine, zones_of(self.documents["open"], 3))
        self.assertNotIn(mine, zones_of(other, 1))
