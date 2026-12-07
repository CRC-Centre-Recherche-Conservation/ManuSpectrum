"""Public URIs of controlled-list items and lists.

Usage:
    python manage.py test tests.test_concept_uris --settings="tests.test_settings"
"""

import json
import re
import uuid

from arches.extensions.controlled_lists.models import List, ListItem, ListItemValue
from arches.extensions.controlled_lists.utils.skos import ARCHES
from django.conf import settings
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import resolve

from manuspectrum.iiif.facts import BACK_OFFICE_ITEM
from manuspectrum.views.concept_uris import prefers_html

BROWSER = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
SKOS = "http://www.w3.org/2004/02/skos/core#"
DCT = "http://purl.org/dc/terms/"


def label(item, language, value, valuetype="prefLabel"):
    ListItemValue.objects.create(
        list_item=item, valuetype_id=valuetype, language_id=language, value=value
    )


class AcceptTests(SimpleTestCase):
    def prefers(self, accept):
        request = RequestFactory().get("/", HTTP_ACCEPT=accept)
        return prefers_html(request)

    def test_accept_decides_between_page_and_data(self):
        self.assertTrue(self.prefers(BROWSER))
        self.assertFalse(self.prefers("*/*"))
        self.assertFalse(self.prefers(""))
        self.assertFalse(self.prefers("application/ld+json"))
        self.assertFalse(self.prefers("text/html;q=0.5, application/ld+json"))
        self.assertFalse(self.prefers("text/html;q=0.5, application/json;q=0.9"))


class ConceptUriTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vocab = List.objects.create(name="pigments")
        cls.parent = ListItem.objects.create(
            list=cls.vocab, uri="http://vocab.example/blue", sortorder=0
        )
        cls.child = ListItem.objects.create(
            list=cls.vocab,
            uri="http://vocab.example/azurite",
            sortorder=0,
            parent=cls.parent,
        )
        label(cls.child, "en", "azurite")
        label(cls.child, "fr", "azurite (fr)")
        label(cls.parent, "en", "blue")
        cls.local = ListItem.objects.create(list=cls.vocab, uri="", sortorder=1)
        cls.local.uri = cls.local.generate_uri()
        cls.local.save()
        label(cls.local, "en", "local")

    def item_path(self, item):
        return f"{BACK_OFFICE_ITEM}{item.pk}"

    def nodes(self, response):
        return {node["@id"]: node for node in json.loads(response.content)}

    def assertCors(self, response):
        self.assertEqual(response["Access-Control-Allow-Origin"], "*")
        self.assertNotIn("Access-Control-Allow-Credentials", response)
        self.assertIn("Accept", response["Vary"])

    def test_the_stored_uri_of_a_local_item_resolves_to_the_item_route(self):
        path = self.local.uri.removeprefix(settings.PUBLIC_SERVER_ADDRESS.rstrip("/"))

        self.assertEqual(resolve(path).url_name, "concept-uri-item")

    def test_an_item_answers_skos_json_ld_at_its_namespace_form_without_login(self):
        response = self.client.get(f"/{self.child.pk}")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("application/ld+json"))
        nodes = self.nodes(response)
        concept = next(n for n in nodes.values() if SKOS + "Concept" in n["@type"])
        self.assertEqual(
            {(v["@value"], v["@language"]) for v in concept[SKOS + "prefLabel"]},
            {("azurite", "en"), ("azurite (fr)", "fr")},
        )
        self.assertEqual(concept[DCT + "identifier"][0]["@value"], self.child.uri)
        self.assertEqual(
            [b["@id"] for b in concept[SKOS + "broader"]],
            [str(ARCHES[str(self.parent.pk)])],
        )
        self.assertEqual(
            [b["@id"] for b in concept[SKOS + "inScheme"]],
            [str(ARCHES[str(self.vocab.pk)])],
        )
        self.assertCors(response)

    def test_every_id_of_an_answer_resolves_to_the_concept_route(self):
        namespace = str(ARCHES)
        for identifier in self.nodes(self.client.get(f"/{self.child.pk}")):
            with self.subTest(identifier=identifier):
                self.assertTrue(identifier.startswith(namespace), identifier)
                path = "/" + identifier.removeprefix(namespace)
                self.assertEqual(resolve(path).url_name, "concept-uri")

    def test_the_data_answer_is_language_neutral(self):
        response = self.client.get(f"/{self.child.pk}", HTTP_ACCEPT_LANGUAGE="fr")

        self.assertNotIn("Content-Language", response)
        self.assertNotIn("Accept-Language", response["Vary"])

    def test_the_item_path_sends_a_data_reader_to_the_namespace_form(self):
        for item in (self.child, self.local):
            with self.subTest(item=item.pk):
                response = self.client.get(self.item_path(item), HTTP_ACCEPT="*/*")
                self.assertEqual(response.status_code, 303)
                self.assertEqual(response["Location"], str(ARCHES[str(item.pk)]))
                self.assertEqual(response["Cache-Control"], "public, max-age=3600")
                self.assertCors(response)

    def test_an_item_with_an_external_uri_is_reached_by_its_namespace_form(self):
        response = self.client.get(f"/{self.parent.pk}")

        self.assertEqual(response.status_code, 200)
        self.assertIn("http://vocab.example/blue", response.content.decode())

    def test_a_list_answers_as_a_concept_scheme_at_the_root(self):
        response = self.client.get(f"/{self.vocab.pk}")

        self.assertEqual(response.status_code, 200)
        nodes = self.nodes(response).values()
        scheme = next(n for n in nodes if SKOS + "ConceptScheme" in n["@type"])
        self.assertEqual(scheme[DCT + "title"][0]["@value"], "pigments")
        self.assertFalse([n for n in nodes if SKOS + "Concept" in n["@type"]])

    def test_a_list_is_not_served_under_the_item_path(self):
        response = self.client.get(self.item_path(self.vocab))

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.content, b"")

    def test_a_browser_is_sent_to_the_back_office_page_in_its_language(self):
        for language in ("en", "fr"):
            for path, kind, target in (
                (self.item_path(self.local), "item", self.local),
                (f"/{self.child.pk}", "item", self.child),
                (f"/{self.vocab.pk}", "list", self.vocab),
            ):
                with self.subTest(language=language, path=path):
                    response = self.client.get(
                        path, HTTP_ACCEPT=BROWSER, HTTP_ACCEPT_LANGUAGE=language
                    )
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(
                        response["Location"],
                        f"/{language}/plugins/controlled-list-manager/{kind}/{target.pk}",
                    )
                    self.assertCors(response)

    def test_unknown_ids_and_ids_of_other_kinds_answer_a_bodyless_404_with_cors(self):
        value = ListItemValue.objects.first()
        for path in (
            f"/{uuid.uuid4()}",
            f"/{value.pk}",
            f"{BACK_OFFICE_ITEM}{value.pk}",
            f"{BACK_OFFICE_ITEM}{uuid.uuid4()}",
        ):
            for accept in ("*/*", BROWSER):
                with self.subTest(path=path, accept=accept):
                    response = self.client.get(path, HTTP_ACCEPT=accept)
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(response.content, b"")
                    self.assertCors(response)

    def test_only_the_canonical_spelling_of_an_id_is_served(self):
        pk = self.child.pk
        for spelling in (
            str(pk).upper(),
            f"urn:uuid:{pk}",
            f"{{{pk}}}",
            pk.hex,
            "x",
            f"{pk}/more",
        ):
            with self.subTest(spelling=spelling):
                response = self.client.get(f"{BACK_OFFICE_ITEM}{spelling}")
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.content, b"")
                self.assertCors(response)

    def test_etag_and_not_modified_with_cors_and_cache_headers(self):
        path = f"/{self.child.pk}"
        first = self.client.get(path)
        self.assertEqual(first["Cache-Control"], "public, no-cache")
        second = self.client.get(path, HTTP_IF_NONE_MATCH=first["ETag"])
        self.assertEqual(second.status_code, 304)
        self.assertEqual(second["ETag"], first["ETag"])
        self.assertCors(second)

    def test_the_etag_follows_the_content(self):
        path = f"/{self.child.pk}"
        before = self.client.get(path)["ETag"]
        label(self.child, "en", "azurite blue", valuetype="altLabel")

        self.assertNotEqual(self.client.get(path)["ETag"], before)

    def test_the_queries_of_a_data_answer_do_not_grow_with_its_values(self):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.client.get(f"/{self.child.pk}")
            return len(captured)

        before = queries()
        for number in range(6):
            label(self.child, "en", f"alias {number}", valuetype="altLabel")
            label(self.child, "fr", f"alias fr {number}", valuetype="altLabel")

        self.assertEqual(queries(), before)

    @override_settings(CORS_ALLOW_ALL_ORIGINS=True)
    def test_a_preflight_is_answered_without_credentials(self):
        response = self.client.options(
            f"/{self.child.pk}",
            HTTP_ORIGIN="https://viewer.example",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["Access-Control-Allow-Origin"], "*")
        self.assertNotIn("Access-Control-Allow-Credentials", response)

    def test_a_write_is_refused_with_its_allowed_methods(self):
        response = self.client.post(f"/{self.child.pk}")

        self.assertEqual(response.status_code, 405)
        self.assertIn("GET", response["Allow"])

    def test_the_routes_sit_below_the_language_boundary(self):
        self.assertEqual(resolve(f"/{self.child.pk}").url_name, "concept-uri")
        self.assertEqual(
            resolve(self.item_path(self.child)).url_name, "concept-uri-item"
        )
        self.assertEqual(
            resolve(f"/en{self.item_path(self.child)}").url_name, "plugins"
        )

    def test_django_cors_headers_stays_off_the_concept_paths_only(self):
        covered = re.compile(settings.CORS_URLS_REGEX).match
        self.assertIsNone(covered(f"/{self.child.pk}"))
        self.assertIsNone(covered(self.item_path(self.child)))
        self.assertIsNotNone(covered(f"/en{self.item_path(self.child)}"))
        self.assertIsNotNone(covered("/en/api/controlled_lists"))
