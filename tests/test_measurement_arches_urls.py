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
