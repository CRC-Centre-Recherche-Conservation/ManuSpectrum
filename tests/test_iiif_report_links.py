"""``iiif.report_links.links``: the IIIF Presentation links a reader may read for one record.

Usage:
    python manage.py test tests.test_iiif_report_links --settings=tests.test_settings
"""

import uuid
from unittest import mock

from django.conf import settings
from django.template import Context, Template
from django.test import Client, RequestFactory
from django.utils import translation

from arches.app.models.models import IIIFManifest, Node

from manuspectrum.iiif import ids
from manuspectrum.iiif.report_links import links
from manuspectrum.templatetags.iiif_report import iiif_report_links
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


class ReportLinksTagTests(IIIFCase):
    def render(self, rid, source="{% iiif_report_links as a %}"):
        request = RequestFactory().get("/")
        request.user = self.anonymous
        context = Context({"request": request, "resourceid": str(rid)})
        Template("{% load iiif_report %}" + source).render(context)
        return request, context

    def test_labels_follow_the_active_language(self):
        rid = self.documents["open"].pk
        request = RequestFactory().get("/")
        request.user = self.anonymous

        with translation.override("fr"):
            rows = iiif_report_links({"request": request, "resourceid": str(rid)})
        self.assertEqual(
            [row["label"] for row in rows],
            ["Manifeste", "Annotations (analyses)", "Matériaux identifiés"],
        )
        self.assertEqual(set(rows[0]), {"label", "v3", "v2", "url"})

    def test_the_tag_reads_the_request_user_once(self):
        rid = self.documents["open"].pk
        request = RequestFactory().get("/")
        request.user = self.anonymous
        context = Context({"request": request, "resourceid": str(rid)})
        template = Template(
            "{% load iiif_report %}{% iiif_report_links as a %}{% iiif_report_links as b %}"
        )
        with mock.patch(
            "manuspectrum.iiif.report_links.links", return_value=[]
        ) as patched:
            template.render(context)
        patched.assert_called_once()

    def test_no_request_or_no_resource_id_gives_no_rows(self):

        self.assertEqual(iiif_report_links({"resourceid": "x"}), [])
        request = RequestFactory().get("/")
        self.assertEqual(iiif_report_links({"request": request}), [])

    def imaging_rows(self):
        request = RequestFactory().get("/")
        request.user = self.anonymous
        with translation.override("fr"):
            return iiif_report_links(
                {"request": request, "resourceid": str(self.analyses["open"].pk)}
            )

    def test_an_imaging_label_is_picked_in_the_active_language(self):
        with mock.patch(
            "manuspectrum.iiif.report_links.facts.imaging_manifests",
            return_value=[("m", {"en": ["XRF maps"], "fr": ["Cartes XRF"]})],
        ):
            rows = self.imaging_rows()
        self.assertEqual(rows[-1]["label"], "Cartes XRF")
        self.assertEqual((rows[-1]["v3"], rows[-1]["v2"]), ("", ""))

    def test_an_imaging_link_without_a_label_is_named_generically(self):
        with mock.patch(
            "manuspectrum.iiif.report_links.facts.imaging_manifests",
            return_value=[("m", {})],
        ):
            rows = self.imaging_rows()
        self.assertEqual(rows[-1]["label"], "Manifeste d'imagerie")


class ReportPageTests(IIIFCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # The fixture's geojson nodes have an empty config; core's report context reads it.
        Node.objects.filter(datatype="geojson-feature-collection").update(
            config={"layerActivated": False}
        )

    def test_a_document_report_carries_the_menu_and_its_urls(self):
        rid = self.documents["open"].pk
        response = self.client.get(f"/en/report/{rid}")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("data-ms-iiif-menu", html)
        self.assertIn(ids.manifest(rid, 3), html)
        self.assertIn(ids.manifest(rid, 2), html)
        self.assertIn("js/utils/iiif-report-menu.js", html)

    def test_the_menu_and_its_script_appear_once(self):
        html = self.client.get(
            f"/en/report/{self.documents['open'].pk}"
        ).content.decode()

        self.assertEqual(html.count("data-ms-iiif-menu"), 1)
        self.assertEqual(html.count("js/utils/iiif-report-menu.js"), 1)

    def test_a_sample_report_has_no_menu_nor_script(self):
        response = self.client.get(f"/en/report/{self.samples['s1'].pk}")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn("data-ms-iiif-menu", html)
        self.assertNotIn("iiif-report-menu.js", html)

    def test_an_embargoed_report_shows_no_menu(self):
        rid = self.documents["embargoed"].pk
        self.embargo(self.documents["embargoed"])
        self.assertNotEqual(self.client.get(f"/en/report/{rid}").status_code, 200)

        self.client.force_login(self.editor)
        response = self.client.get(f"/en/report/{rid}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("data-ms-iiif-menu", response.content.decode())
