"""The one conversion from image pixels to a stamped annotation zone.

Usage:
    python manage.py test tests.test_analysis_geometry --settings=tests.test_settings --noinput
"""

import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from arches.app.models.models import IIIFManifest, TileModel
from arches.app.models.tile import Tile

from manuspectrum.analysis_batches import geometry, placement
from manuspectrum.iiif import frames
from manuspectrum.iiif.frames import STAMP_KEYS
from manuspectrum.iiif.sources import canvas_index
from manuspectrum.iiif.units import Frame

from tests import test_manifest_registry as reg

SERVICE = "https://h/iiif/3/a.tif"
MANIFEST = "https://h/manifest/book"
NODE = str(uuid.uuid4())
CANVAS = {
    "id": "https://h/canvas/1",
    "label": "f31v",
    "image": {"service": SERVICE, "url": None, "width": 4429, "height": 6074},
}
FRAME = Frame(32, 4429, 6074, "read")


def point(x, y, width, height, image=SERVICE):
    return {
        "image": image,
        "width": width,
        "height": height,
        "shape": "point",
        "x": x,
        "y": y,
    }


def rect(x, y, w, h, width, height, image=SERVICE):
    return {**point(x, y, width, height, image), "shape": "rect", "w": w, "h": h}


class ConversionTests(SimpleTestCase):
    def test_the_worked_case_of_the_design(self):
        made = geometry.feature(
            point(100, 200, 729, 1000), CANVAS, FRAME, MANIFEST, NODE
        )
        self.assertEqual(
            made["geometry"], {"type": "Point", "coordinates": [18.985768, -37.9625]}
        )
        self.assertEqual(
            {k: made["properties"][k] for k in STAMP_KEYS},
            {
                "msUnit": 32,
                "msImageWidth": 4429,
                "msImageHeight": 6074,
                "msFrame": "read",
            },
        )

    def test_the_feature_names_its_image_service_manifest_and_node(self):
        made = geometry.feature(
            point(100, 200, 729, 1000), CANVAS, FRAME, MANIFEST, NODE
        )
        props = made["properties"]
        self.assertEqual(
            (props["canvas"], props["manifest"], props["nodeId"]),
            (SERVICE, MANIFEST, NODE),
        )
        self.assertEqual(made["type"], "Feature")
        self.assertEqual(str(uuid.UUID(made["id"], version=4)), made["id"])

    def test_the_style_is_the_one_the_annotation_card_writes(self):
        props = geometry.feature(point(1, 1, 729, 1000), CANVAS, FRAME, MANIFEST, NODE)[
            "properties"
        ]
        self.assertEqual(
            {
                k: props[k]
                for k in (
                    "color",
                    "fillColor",
                    "weight",
                    "radius",
                    "opacity",
                    "fillOpacity",
                )
            },
            {
                "color": "#3388ff",
                "fillColor": "#3388ff",
                "weight": 3,
                "radius": 10,
                "opacity": 1,
                "fillOpacity": 0.2,
            },
        )

    def test_each_feature_has_its_own_id(self):
        position = point(1, 1, 729, 1000)
        ids = {
            geometry.feature(position, CANVAS, FRAME, MANIFEST, NODE)["id"]
            for _ in range(3)
        }
        self.assertEqual(len(ids), 3)

    def test_a_rectangle_is_a_closed_polygon(self):
        made = geometry.feature(
            rect(100, 200, 50, 80, 729, 1000), CANVAS, FRAME, MANIFEST, NODE
        )
        ring = made["geometry"]["coordinates"][0]
        self.assertEqual(made["geometry"]["type"], "Polygon")
        self.assertEqual(len(ring), 5)
        self.assertEqual(ring[0], ring[-1])
        left, right = ring[0][0], ring[1][0]
        top, bottom = ring[0][1], ring[2][1]
        self.assertLess(left, right)
        self.assertGreater(top, bottom)
        self.assertEqual(ring[1], [right, top])
        self.assertEqual(ring[2], [right, bottom])
        self.assertEqual(ring[3], [left, bottom])
        self.assertEqual(left, 18.985768)
        self.assertEqual(top, -37.9625)

    def test_coordinates_outside_the_image_are_clamped_to_it(self):
        made = geometry.feature(
            rect(700, 950, 100, 100, 729, 1000), CANVAS, FRAME, MANIFEST, NODE
        )
        ring = made["geometry"]["coordinates"][0]
        self.assertEqual(
            ring[2],
            [geometry.leaflet_round(4429 / 32), geometry.leaflet_round(-6074 / 32)],
        )
        outside = geometry.feature(
            point(-5, 2000, 729, 1000), CANVAS, FRAME, MANIFEST, NODE
        )
        self.assertEqual(
            outside["geometry"]["coordinates"],
            [0.0, geometry.leaflet_round(-6074 / 32)],
        )

    def test_proportions_that_differ_are_refused_never_stretched(self):
        frame = Frame(32, 4429, 5000, "read")
        with self.assertRaises(geometry.Unplaced) as caught:
            geometry.feature(point(1, 1, 729, 1000), CANVAS, frame, MANIFEST, NODE)
        self.assertEqual(caught.exception.code, "zone_proportions")

    def test_a_small_difference_of_proportions_is_accepted(self):
        geometry.feature(point(1, 1, 729, 1004), CANVAS, FRAME, MANIFEST, NODE)

    def test_a_position_without_size_is_refused(self):
        for width, height in ((0, 1000), (729, 0), (-1, 1000)):
            with self.subTest(width=width, height=height):
                with self.assertRaises(geometry.Unplaced) as caught:
                    geometry.feature(
                        point(1, 1, width, height), CANVAS, FRAME, MANIFEST, NODE
                    )
                self.assertEqual(caught.exception.code, "zone_proportions")


class ServiceTests(SimpleTestCase):
    def test_an_address_of_a_region_names_its_service(self):
        self.assertEqual(
            geometry.service_of("https://h/iiif/3/a.tif/full/max/0/default.jpg"),
            SERVICE,
        )

    def test_an_info_json_and_a_trailing_slash_are_dropped(self):
        for address in (SERVICE + "/info.json", SERVICE + "/", SERVICE):
            with self.subTest(address=address):
                self.assertEqual(geometry.service_of(address), SERVICE)

    def test_a_legacy_host_is_rewritten(self):
        with self.settings(
            EXPLORER_LEGACY_HOSTS=("old.example",),
            PUBLIC_SERVER_ADDRESS="http://dev.example:8000/",
        ):
            self.assertEqual(
                geometry.service_of(
                    "http://old.example:8000/iiifserver/x.tif/info.json"
                ),
                "http://dev.example:8000/iiifserver/x.tif",
            )


class CanvasTests(SimpleTestCase):
    def test_a_canvas_is_found_by_its_image_service(self):
        other = {
            **CANVAS,
            "id": "c2",
            "image": {**CANVAS["image"], "service": "https://h/x"},
        }
        found = geometry.canvas_for(
            point(1, 1, 729, 1000, SERVICE + "/full/max/0/default.jpg"), [other, CANVAS]
        )
        self.assertIs(found, CANVAS)

    def test_a_canvas_is_found_by_its_id(self):
        found = geometry.canvas_for(point(1, 1, 729, 1000, CANVAS["id"]), [CANVAS])
        self.assertIs(found, CANVAS)

    def test_an_image_outside_the_document_manifest_is_not_placed(self):
        with self.assertRaises(geometry.Unplaced) as caught:
            geometry.canvas_for(point(1, 1, 729, 1000, "https://h/other"), [CANVAS])
        self.assertEqual(caught.exception.code, "zone_not_in_document")

    def test_a_canvas_without_image_service_is_refused(self):
        bare = {**CANVAS, "image": {**CANVAS["image"], "service": None}}
        with self.assertRaises(geometry.Unplaced) as caught:
            geometry.canvas_for(point(1, 1, 729, 1000, CANVAS["id"]), [bare])
        self.assertEqual(caught.exception.code, "zone_without_service")


class RepeatedServiceTests(SimpleTestCase):
    """A manifest that lists one image service on two canvases: the writer places a zone where the IIIF readers do (``CanvasIndex``: the last canvas wins)."""

    SECOND = {**CANVAS, "id": "https://h/canvas/2", "label": "f31v bis"}

    def test_the_last_canvas_of_a_repeated_service_takes_the_zone(self):
        found = geometry.canvas_for(
            point(1, 1, 729, 1000, SERVICE), [CANVAS, self.SECOND]
        )
        self.assertIs(found, self.SECOND)

    def test_the_last_page_of_a_repeated_service_takes_the_row(self):
        pages = geometry.pages_of([CANVAS, self.SECOND])
        index = geometry.page_index(pages)
        found = geometry.page_of(point(1, 1, 729, 1000, SERVICE), None, index)
        self.assertEqual(found, (self.SECOND["id"], "image"))

    def test_the_writer_and_the_readers_agree(self):
        canvases = [CANVAS, self.SECOND]
        written = geometry.canvas_for(point(1, 1, 729, 1000, SERVICE), canvases)
        self.assertEqual(canvas_index(canvases)[SERVICE][0], written["id"])


class FramesTests(SimpleTestCase):
    def test_one_read_per_distinct_service(self):
        with mock.patch.object(
            geometry, "frame_for_service", side_effect=[FRAME, None]
        ) as read:
            found = geometry.frames_for([SERVICE, "https://h/b", SERVICE], MANIFEST)
        self.assertEqual(found, {SERVICE: FRAME, "https://h/b": None})
        self.assertEqual(read.call_count, 2)
        read.assert_any_call(SERVICE, MANIFEST, SERVICE)


class DocumentTests(reg.AnnotationFixtures):
    def node(self):
        return SimpleNamespace(
            nodeid=str(self.other.pk), nodegroup_id=str(self.nodegroup.pk)
        )

    def store(self, value):
        TileModel.objects.create(
            tileid=uuid.uuid4(),
            resourceinstance_id=self.resource.pk,
            nodegroup_id=self.nodegroup.pk,
            data={str(self.other.pk): value},
        )

    def test_the_document_manifest_gives_its_canvases(self):
        IIIFManifest.objects.create(
            url=reg.URL, label="Book", manifest=reg.v2_manifest()
        )
        self.store(reg.URL)
        with mock.patch.object(geometry, "role_node", return_value=self.node()):
            url, canvases = geometry.document_canvases(self.resource.pk)
        self.assertEqual(url, reg.URL)
        self.assertEqual(
            [geometry.service_of(c["image"]["service"]) for c in canvases],
            [reg.SERVICE],
        )

    def test_a_document_without_manifest_has_none(self):
        with mock.patch.object(geometry, "role_node", return_value=self.node()):
            self.assertEqual(geometry.document_canvases(self.resource.pk), ("", []))

    def test_a_manifest_that_is_not_registered_has_no_canvas(self):
        self.store(reg.URL)
        with mock.patch.object(geometry, "role_node", return_value=self.node()):
            url, canvases = geometry.document_canvases(self.resource.pk)
        self.assertEqual((url, canvases), (reg.URL, []))

    def test_an_unresolved_role_gives_none(self):
        with mock.patch.object(geometry, "role_node", return_value=None):
            self.assertEqual(geometry.document_canvases(self.resource.pk), ("", []))


def manifest_of(count, version=2, unserved=()):
    """A Presentation 2 (or 3) manifest of *count* canvases named ``f<n>r``; those in *unserved* have no image service."""
    if version == 3:
        return {
            "@context": "http://iiif.io/api/presentation/3/context.json",
            "id": "https://h/m",
            "type": "Manifest",
            "items": [],
        }
    canvases = []
    for n in range(1, count + 1):
        resource = (
            {} if n in unserved else {"service": {"@id": f"https://h/iiif/3/p{n}"}}
        )
        canvases.append(
            {
                "@id": f"https://h/canvas/{n}",
                "label": f"f{n}r",
                "width": 100,
                "height": 200,
                "images": [{"resource": resource}],
            }
        )
    return {
        "@context": "http://iiif.io/api/presentation/2/context.json",
        "@type": "sc:Manifest",
        "@id": MANIFEST,
        "sequences": [{"canvases": canvases}],
    }


class PagesTests(SimpleTestCase):
    def pages(self, url, manifest, document="d1"):
        with mock.patch.object(
            geometry, "_stored_manifest", return_value=(url, manifest)
        ):
            return geometry.document_pages(document)

    def test_each_canvas_is_a_page_with_its_folio_key_and_service(self):
        found = self.pages(MANIFEST, manifest_of(2))
        self.assertEqual(found["manifest"], MANIFEST)
        first = found["pages"][0]
        self.assertEqual(first["canvas"], "https://h/canvas/1")
        self.assertEqual((first["label"], first["folio"]), ("f1r", "1r"))
        self.assertEqual(first["service"], "https://h/iiif/3/p1")
        self.assertEqual((first["width"], first["height"]), (100, 200))
        self.assertEqual((first["placeable"], first["reason"]), (True, None))

    def test_a_label_without_a_digit_has_no_folio_key(self):
        manifest = manifest_of(1)
        manifest["sequences"][0]["canvases"][0]["label"] = "front cover"
        (page,) = self.pages(MANIFEST, manifest)["pages"]
        self.assertIsNone(page["folio"])

    def test_a_canvas_without_image_service_is_not_placeable(self):
        found = self.pages(MANIFEST, manifest_of(2, unserved=(2,)))
        second = found["pages"][1]
        self.assertEqual((second["placeable"], second["reason"]), (False, "no_service"))
        self.assertIsNone(second["service"])

    def test_a_document_without_manifest_has_no_page(self):
        found = self.pages("", None)
        self.assertEqual(
            (found["manifest"], found["viewer_manifest"], found["pages"]),
            (None, None, []),
        )

    def test_a_stored_v2_manifest_is_what_the_viewer_reads(self):
        found = self.pages(MANIFEST, manifest_of(1))
        self.assertEqual(found["viewer_manifest"], MANIFEST)

    def test_a_stored_v3_manifest_is_read_through_the_projects_v2_route(self):
        found = self.pages(MANIFEST, manifest_of(0, version=3), document="d1")
        self.assertEqual(found["manifest"], MANIFEST)
        self.assertTrue(found["viewer_manifest"].endswith("/iiif/v2/manifest/d1"))


class PageOfTests(SimpleTestCase):
    PAGES = [
        {"canvas": "c1", "service": "https://h/iiif/3/a", "folio": "1r"},
        {"canvas": "c2", "service": "https://h/iiif/3/b", "folio": "2r"},
        {"canvas": "c3", "service": None, "folio": "3r"},
    ]

    def found(self, position, folio=None):
        return geometry.page_of(position, folio, geometry.page_index(self.PAGES))

    def test_a_position_sits_on_the_page_whose_image_it_names(self):
        spot = point(1, 2, 10, 20, "https://h/iiif/3/b")
        self.assertEqual(self.found(spot, "1r"), ("c2", "image"))

    def test_the_image_is_read_through_the_one_rule_of_service_of(self):
        for image in (
            "https://h/iiif/3/b/info.json",
            "https://h/iiif/3/b/",
            "https://h/iiif/3/b/full/max/0/default.jpg",
        ):
            with self.subTest(image=image):
                self.assertEqual(
                    self.found(point(1, 2, 10, 20, image)), ("c2", "image")
                )

    def test_a_canvas_without_service_is_named_by_its_canvas_id(self):
        self.assertEqual(self.found(point(1, 2, 10, 20, "c3")), ("c3", "image"))

    def test_an_image_the_document_lacks_falls_back_to_the_folio(self):
        spot = point(1, 2, 10, 20, "https://h/elsewhere")
        self.assertEqual(self.found(spot, " 2R "), ("c2", "folio"))
        self.assertEqual(self.found(spot, "9z"), (None, None))
        self.assertEqual(self.found(spot), (None, None))

    def test_a_row_without_a_real_position_sits_where_its_folio_says(self):
        self.assertEqual(self.found({"shape": "none"}, "1r"), ("c1", "folio"))
        self.assertEqual(self.found(None, "3r"), ("c3", "folio"))

    def test_a_row_of_frames_sits_on_the_page_of_its_first_frame_that_names_one(self):
        elsewhere = rect(1, 2, 3, 4, 10, 20, "https://h/elsewhere")
        on_b = rect(1, 2, 3, 4, 10, 20, "https://h/iiif/3/b")
        on_a = rect(1, 2, 3, 4, 10, 20, "https://h/iiif/3/a")
        self.assertEqual(
            self.found({"frames": [elsewhere, on_b, on_a]}, "1r"), ("c2", "image")
        )
        self.assertEqual(self.found({"frames": [on_a, on_b]}), ("c1", "image"))

    def test_a_row_of_frames_that_names_no_page_follows_its_folio(self):
        elsewhere = rect(1, 2, 3, 4, 10, 20, "https://h/elsewhere")
        self.assertEqual(self.found({"frames": [elsewhere]}, "3r"), ("c3", "folio"))
        self.assertEqual(self.found({"frames": []}, "2r"), ("c2", "folio"))

    def test_the_export_counts_and_zones_follow_the_same_rule(self):
        spot = point(1, 2, 10, 20, "https://h/iiif/3/a/info.json")
        counts = geometry.export_counts([(spot, None), (spot, "9z")], self.PAGES)
        self.assertEqual(counts, {"zones": 2, "matched": 2})
        (zone,) = geometry.export_zones(
            [
                {
                    "label": "L",
                    "folio": "2r",
                    "position": rect(1, 2, 3, 4, 10, 20, "https://h/iiif/3/a/"),
                }
            ],
            self.PAGES,
        )
        self.assertEqual(zone["canvas"], "c1")


class SavedZoneTests(reg.AnnotationFixtures):
    def test_a_saved_zone_keeps_the_stamp_the_batch_wrote(self):
        made = geometry.feature(
            point(100, 200, 729, 1000), CANVAS, FRAME, MANIFEST, str(self.annotation.pk)
        )
        tile = Tile(
            resourceinstance_id=self.resource.pk,
            nodegroup_id=self.nodegroup.pk,
            data={
                str(self.annotation.pk): {
                    "type": "FeatureCollection",
                    "features": [made],
                },
                str(self.other.pk): None,
            },
        )
        tile.serialized_graph = {
            "nodes": [
                {"nodeid": str(self.annotation.pk), "datatype": "annotation"},
                {
                    "nodeid": str(self.other.pk),
                    "datatype": "geojson-feature-collection",
                },
            ],
            "cards": [],
            "widgets": [],
        }
        with mock.patch("manuspectrum.iiif.units.safe_fetch") as fetch:
            fetch.side_effect = AssertionError("no request expected")
            with frames.trusted_writes():
                tile.save(index=False)
        row = TileModel.objects.get(pk=tile.pk)
        stored = row.data[str(self.annotation.pk)]["features"][0]["properties"]
        self.assertEqual(
            {k: stored[k] for k in STAMP_KEYS},
            {k: made["properties"][k] for k in STAMP_KEYS},
        )


class ComponentZoneTests(SimpleTestCase):
    def zone(self, label, position, folio="12v"):
        return {"label": label, "folio": folio, "position": position}

    def test_a_point_inside_a_rectangle_of_its_image_is_inside(self):
        box = rect(10, 20, 100, 200, 729, 1000)
        self.assertTrue(geometry.inside(box, point(50, 100, 729, 1000)))
        self.assertTrue(geometry.inside(box, point(10, 20, 729, 1000)))
        self.assertFalse(geometry.inside(box, point(111, 100, 729, 1000)))
        self.assertFalse(geometry.inside(box, point(50, 221, 729, 1000)))

    def test_a_rectangle_without_its_size_holds_nothing(self):
        box = rect(10, 20, 100, 200, 729, 1000)
        del box["w"]
        self.assertFalse(geometry.inside(box, point(50, 100, 729, 1000)))
        no_size = rect(10, 20, 100, 200, 0, 1000)
        self.assertFalse(geometry.inside(no_size, point(50, 100, 729, 1000)))

    def test_a_rectangle_is_inside_by_its_centre(self):
        box = rect(10, 20, 100, 200, 729, 1000)
        self.assertTrue(geometry.inside(box, rect(80, 180, 40, 40, 729, 1000)))
        self.assertFalse(geometry.inside(box, rect(95, 180, 40, 40, 729, 1000)))

    def test_the_sizes_of_the_two_images_are_compared_as_fractions(self):
        box = rect(10, 20, 100, 200, 729, 1000)
        self.assertTrue(geometry.inside(box, point(100, 200, 1458, 2000)))
        self.assertFalse(geometry.inside(box, point(240, 200, 1458, 2000)))

    def test_a_point_zone_holds_nothing_and_another_image_neither(self):
        self.assertFalse(
            geometry.inside(point(10, 20, 729, 1000), point(10, 20, 729, 1000))
        )
        other = rect(0, 0, 729, 1000, 729, 1000, "https://h/iiif/3/other")
        self.assertFalse(geometry.inside(other, point(5, 5, 729, 1000)))

    def test_the_image_is_compared_by_its_service(self):
        box = rect(0, 0, 729, 1000, 729, 1000, SERVICE + "/info.json")
        self.assertTrue(geometry.inside(box, point(5, 5, 729, 1000)))

    def test_a_degenerate_size_holds_nothing(self):
        box = {**rect(0, 0, 10, 10, 0, 0)}
        self.assertFalse(geometry.inside(box, point(5, 5, 729, 1000)))

    def test_the_smallest_zone_that_holds_the_point_wins(self):
        large = self.zone("Page", rect(0, 0, 700, 900, 729, 1000))
        small = self.zone("Initial", rect(40, 40, 100, 100, 729, 1000))
        there = point(60, 60, 729, 1000)
        self.assertIs(geometry.containing_zone(there, [large, small]), small)
        self.assertIs(geometry.containing_zone(there, [small, large]), small)

    def test_no_zone_holds_a_point_outside_or_on_another_page(self):
        zones = [
            self.zone("Initial", rect(40, 40, 100, 100, 729, 1000)),
            self.zone(
                "Border", rect(0, 0, 729, 1000, 729, 1000, "https://h/other"), "13r"
            ),
        ]
        self.assertIsNone(geometry.containing_zone(point(400, 400, 729, 1000), zones))
        self.assertIsNone(geometry.containing_zone(point(60, 60, 729, 1000), zones[1:]))

    def test_a_zone_without_position_is_skipped(self):
        zones = [{"label": "Initial", "folio": "12v", "position": None}]
        self.assertIsNone(geometry.containing_zone(point(1, 1, 729, 1000), zones))

    def test_the_services_of_the_zones_are_read_with_those_of_the_rows(self):
        found = geometry.services_of(
            [], [CANVAS], extra=[rect(0, 0, 5, 5, 729, 1000), None]
        )
        self.assertEqual(found, [SERVICE])

    def test_the_export_zones_name_the_page_they_sit_on(self):
        pages = [
            {"canvas": "c1", "service": SERVICE, "folio": "12v"},
            {"canvas": "c2", "service": "https://h/iiif/3/b", "folio": "13r"},
        ]
        zones = [
            {**self.zone("Initial", rect(1, 2, 3, 4, 729, 1000)), "export": "a.csv"},
            self.zone("Lost", rect(1, 2, 3, 4, 729, 1000, "https://h/zzz"), "13r"),
            self.zone("Bare", rect(1, 2, 3, 4, 729, 1000, "https://h/yyy"), None),
            {"label": "No position", "folio": "12v", "position": None},
        ]
        found = geometry.export_zones(zones, pages)
        self.assertEqual(
            [(z["label"], z["canvas"]) for z in found],
            [("Initial", "c1"), ("Lost", "c2"), ("Bare", None)],
        )
        self.assertEqual(found[0]["position"], rect(1, 2, 3, 4, 729, 1000))
        self.assertEqual(set(found[0]), {"label", "folio", "canvas", "by", "position"})
        self.assertEqual([z["by"] for z in found], ["image", "folio", None])


class SourceTests(SimpleTestCase):
    def test_only_the_writer_inserts_tiles_in_bulk_and_in_one_place(self):
        root = Path(geometry.__file__).parent
        for path in root.rglob("*.py"):
            source = path.read_text()
            with self.subTest(path=path.name):
                calls = [
                    line.strip()
                    for line in source.splitlines()
                    if "bulk_create(" in line and "AnalysisRow" not in line
                ]
                built = re.findall(r"\bTileModel\(", source)
                if path.name == "writer.py":
                    self.assertEqual(calls, ["TileModel.objects.bulk_create("])
                    self.assertEqual(len(built), 1)
                else:
                    self.assertEqual(calls, [])
                    self.assertEqual(built, [])


class StoredZoneTests(SimpleTestCase):
    def feature(self, geometry):
        return {
            "geometry": geometry,
            "properties": {
                "msUnit": 8,
                "msImageWidth": 729,
                "msImageHeight": 1000,
                "msFrame": "read",
                "canvas": SERVICE,
            },
        }

    def test_a_feature_of_unusable_geometry_has_no_centre(self):
        for geometry in (
            {"type": "Polygon", "coordinates": None},
            {"type": "Polygon", "coordinates": []},
            {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
        ):
            with self.subTest(geometry=geometry):
                self.assertIsNone(
                    placement.centre_of({"features": [self.feature(geometry)]})
                )

    def test_the_stored_zones_are_none_without_a_zone_node(self):
        with mock.patch.object(placement, "role_node", return_value=None):
            self.assertEqual(placement.stored_zones([uuid.uuid4()]), {})
