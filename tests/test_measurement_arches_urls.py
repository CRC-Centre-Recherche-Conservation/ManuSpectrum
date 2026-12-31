"""The project's ``arches_urls.htm`` block parses to the attributes it names."""

from html.parser import HTMLParser

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse


class _Attributes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = []

    def handle_starttag(self, tag, attrs):
        if "arches-urls" in dict(attrs).get("class", "").split():
            self.names.extend(name for name, _ in attrs)


class ArchesUrlsTests(SimpleTestCase):
    def test_the_measurement_routes_resolve_to_the_api_bases(self):
        html = render_to_string("arches_urls.htm")
        for name, url in (
            ("measurement_runs", reverse("api-measurement-run-create")),
            ("measurement_codes", reverse("api-measurement-codes")),
            ("measurement_documents", reverse("api-measurement-documents")),
        ):
            self.assertIn(f'{name}="{url}"', html)
            self.assertTrue(url.endswith(("/runs", "/codes", "/documents")))

    def test_every_attribute_is_a_name_and_none_is_a_stray_comma(self):
        parser = _Attributes()
        parser.feed(render_to_string("arches_urls.htm"))
        self.assertIn("analysis_explorer", parser.names)
        self.assertIn("renderer_config", parser.names)
        for name in (
            "measurement_runs",
            "measurement_codes",
            "measurement_documents",
        ):
            self.assertIn(name, parser.names)
        self.assertEqual(
            [
                n
                for n in parser.names
                if not n.replace("_", "").isalnum() and n != "class"
            ],
            [],
        )

    def test_the_analysis_campaign_routes_resolve_to_the_api_bases(self):
        html = render_to_string("arches_urls.htm")
        for name, url, tail in (
            ("analysis_runs", reverse("api-analysis-run-create"), "/runs"),
            ("analysis_fields", reverse("api-analysis-fields"), "/fields"),
            (
                "analysis_techniques",
                reverse("api-analysis-techniques"),
                "/techniques",
            ),
            ("analysis_settings", reverse("api-analysis-settings"), "/settings"),
        ):
            self.assertIn(f'{name}="{url}"', html)
            self.assertTrue(url.endswith(tail))
            self.assertIn("/api/analysis-batches/", url)

    def test_the_analysis_campaign_attributes_are_names(self):
        parser = _Attributes()
        parser.feed(render_to_string("arches_urls.htm"))
        for name in (
            "analysis_runs",
            "analysis_fields",
            "analysis_techniques",
            "analysis_settings",
        ):
            self.assertIn(name, parser.names)

    def test_the_document_image_url_is_a_function_of_the_document_id(self):
        html = render_to_string("arches_urls.htm")
        placeholder = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        path = reverse("api-analysis-document-image", args=[placeholder])
        self.assertIn("analysis_document_image=", html)
        self.assertIn(f'"{path}".replace("{placeholder}", documentid)', html)
        self.assertTrue(path.endswith(f"/documents/{placeholder}/image"))

    def test_the_document_manifest_url_is_a_function_of_the_document_id(self):
        html = render_to_string("arches_urls.htm")
        placeholder = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        path = reverse("iiif-v3-manifest", args=[placeholder])
        self.assertIn("iiif_manifest_v3=", html)
        self.assertIn(f'"{path}".replace("{placeholder}", documentid)', html)
        self.assertTrue(path.endswith(f"/iiif/v3/manifest/{placeholder}"))
        parser = _Attributes()
        parser.feed(html)
        self.assertIn("iiif_manifest_v3", parser.names)
