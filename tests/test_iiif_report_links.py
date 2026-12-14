"""``iiif.report_links.links``: the IIIF Presentation links a reader may read for one record.

Usage:
    python manage.py test tests.test_iiif_report_links --settings=tests.test_settings
"""

import uuid

from django.conf import settings
from django.test import Client

from arches.app.models.models import IIIFManifest

from manuspectrum.iiif import ids
from manuspectrum.iiif.report_links import links
from tests.explorer_fixtures import (
    CANVAS,
    CANVAS_2,
    FEATURES,
    MANIFEST,
    SOURCE_MANIFEST,
    IIIFCase,
)

UNKNOWN_CANVAS = "https://example.org/iiif/ms59/canvas/unknown"


def path_of(url):
    return "/" + url[len(settings.PUBLIC_SERVER_ADDRESS) :]


class ReportLinksTests(IIIFCase):
    def three_links(self, rid):
        return [
            ("manifest", ids.manifest(rid, 3), ids.manifest(rid, 2)),
            (
                "analyses",
                ids.collection(rid, "analysis", 3),
                ids.collection(rid, "analysis", 2),
            ),
            (
                "materials",
                ids.collection(rid, "characterization", 3),
                ids.collection(rid, "characterization", 2),
            ),
        ]

    def test_a_document_lists_its_manifest_and_both_collections(self):
        rid = self.documents["open"].pk
        self.assertEqual(
            [(l.kind, l.v3, l.v2) for l in links(rid, self.anonymous)],
            self.three_links(rid),
        )

    def test_a_component_lists_the_same_three_on_its_own_id(self):
        rid = self.components["open"].pk
        self.assertEqual(
            [(l.kind, l.v3, l.v2) for l in links(rid, self.anonymous)],
            self.three_links(rid),
        )

    def test_an_analysis_lists_each_located_zone_in_feature_order(self):
        rid = self.analyses["on_document"].pk
        found = links(rid, self.anonymous)
        feature = FEATURES["on_document_1"]
        self.assertEqual([l.kind for l in found], ["zone", "zone"])
        self.assertEqual([(l.number, l.position) for l in found], [(1, 1), (2, 3)])
        self.assertEqual(found[0].v3, ids.annotation(rid, feature, 3))
        self.assertEqual(found[0].v2, ids.annotation(rid, feature, 2))

    def test_a_zone_off_the_listed_canvases_is_not_listed(self):
        self.zone(
            self.analyses["open"],
            [
                (
                    "off-canvas-zone",
                    UNKNOWN_CANVAS,
                    {"type": "Point", "coordinates": [1, -1]},
                )
            ],
        )
        found = links(self.analyses["open"].pk, self.anonymous)
        self.assertEqual([l.kind for l in found], ["zone"])

    def test_an_analysis_lists_its_stored_imaging_manifest(self):
        globalid = uuid.uuid4()
        IIIFManifest.objects.create(
            globalid=globalid,
            label="XRF maps",
            url=f"/manifest/{globalid}",
            manifest={},
        )
        self.tile(
            self.analyses["open"], "chemical_imaging_manifest", f"/manifest/{globalid}"
        )
        last = links(self.analyses["open"].pk, self.anonymous)[-1]
        self.assertEqual(last.kind, "imaging")
        self.assertEqual(last.url, ids.stored_manifest(globalid))
        self.assertEqual((last.v3, last.v2), ("", ""))

    def test_an_identified_material_lists_its_zones(self):
        self.tile(
            self.characterization,
            "location_of_characterization",
            self.annotation_value(CANVAS_2, {"type": "Point", "coordinates": [5, -5]}),
        )
        rid = self.characterization.pk
        found = links(rid, self.anonymous)
        self.assertEqual([l.kind for l in found], ["zone"])
        self.assertEqual(
            found[0].v3, ids.annotation(rid, found[0].v3.rsplit("/", 1)[1], 3)
        )

    def test_an_embargoed_record_lists_nothing_to_the_visitor(self):
        self.embargo(self.documents["embargoed"])
        self.embargo(self.analyses["open"])
        self.assertEqual(links(self.documents["embargoed"].pk, self.anonymous), [])
        self.assertEqual(links(self.analyses["open"].pk, self.anonymous), [])
        self.assertTrue(links(self.analyses["open"].pk, self.editor))

    def test_other_models_and_bad_ids_list_nothing(self):
        for rid in (
            self.projects["main"].pk,
            self.samples["s1"].pk,
            uuid.uuid4(),
            "not-a-uuid",
        ):
            with self.subTest(rid=rid):
                self.assertEqual(links(rid, self.anonymous), [])

    def test_every_listed_url_answers(self):
        client = Client()
        for rid in (self.documents["open"].pk, self.analyses["on_document"].pk):
            for link in links(rid, self.anonymous):
                for url in (link.v3, link.v2):
                    if url:
                        with self.subTest(url=url):
                            self.assertEqual(client.get(path_of(url)).status_code, 200)

    def test_a_zone_placed_only_on_a_second_document_is_listed(self):
        other_manifest = "https://example.org/iiif/ms60/manifest"
        other_canvas = "https://example.org/iiif/ms60/canvas/f1r"
        other = self.new_resource("document", "Ms 60")
        self.tile(other, "facsimiles", other_manifest)
        analysis = self.new_resource("analysis", "X09 - two documents")
        self.tile(
            analysis,
            "component_observed",
            self.refs(self.documents["open"], other),
        )
        first, second = sorted(str(uuid.uuid4()) for _ in range(2))
        point = {"type": "Point", "coordinates": [1, -1]}
        self.zone(analysis, [(first, CANVAS, point), (second, other_canvas, point)])
        self.fetch.side_effect = {
            MANIFEST: SOURCE_MANIFEST,
            other_manifest: {
                **SOURCE_MANIFEST,
                "id": other_manifest,
                "items": [{**SOURCE_MANIFEST["items"][0], "id": other_canvas}],
            },
        }.get

        found = links(analysis.pk, self.anonymous)

        self.assertEqual(
            [l.v3 for l in found],
            [ids.annotation(analysis.pk, f, 3) for f in (first, second)],
        )
        client = Client()
        for link in found:
            for url in (link.v3, link.v2):
                with self.subTest(url=url):
                    self.assertEqual(client.get(path_of(url)).status_code, 200)
