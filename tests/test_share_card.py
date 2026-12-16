import re
from html import unescape

from django.template import Context, Template
from django.test import RequestFactory

from arches.app.models.models import Node, ResourceInstance

from manuspectrum.templatetags.share_card import resource_share_card
from tests.explorer_fixtures import MANIFEST, ExplorerCase

UNKNOWN = "00000000-0000-4000-8000-000000000001"


def meta(html, key):
    found = re.search(
        r'<meta (?:property|name)="%s" content="([^"]*)"' % re.escape(key), html
    )
    return unescape(found.group(1)) if found else None


def title(html):
    return unescape(re.search(r"<title>(.*?)</title>", html, re.S).group(1)).strip()


class ShareCardCase(ExplorerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # The fixture's geojson nodes have an empty config; core's report context reads it.
        Node.objects.filter(datatype="geojson-feature-collection").update(
            config={"layerActivated": False}
        )

    def describe(self, resource, **by_language):
        """Store descriptors, ``{"en": {"name": ..., "description": ...}}`` as ``en=dict(...)``."""
        ResourceInstance.objects.filter(pk=resource.pk).update(descriptors=by_language)

    def report(self, resource, lang="en"):
        response = self.client.get(f"/{lang}/report/{resource.pk}")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


class ReportCardTests(ShareCardCase):
    def test_name_and_model_in_the_active_language(self):
        doc = self.documents["open"]
        self.describe(
            doc,
            en={"name": "Ms 59 (en)", "description": "A codex"},
            fr={"name": "Ms 59 (fr)", "description": "Un codex"},
        )
        english, french = self.report(doc, "en"), self.report(doc, "fr")
        self.assertEqual(title(english), "Ms 59 (en) · document · ManuSpectrum")
        self.assertEqual(meta(english, "og:title"), "Ms 59 (en)")
        self.assertEqual(meta(english, "og:description"), "A codex")
        self.assertEqual(meta(english, "og:locale"), "en_US")
        self.assertEqual(title(french), "Ms 59 (fr) · document · ManuSpectrum")
        self.assertEqual(meta(french, "og:description"), "Un codex")
        self.assertEqual(meta(french, "og:locale"), "fr_FR")
        self.assertEqual(meta(english, "og:type"), "website")
        self.assertEqual(meta(english, "og:site_name"), "ManuSpectrum")
        self.assertEqual(
            meta(english, "og:url"), f"http://testserver/en/report/{doc.pk}"
        )

    def test_a_name_in_one_language_serves_the_other(self):
        doc = self.documents["open"]
        self.describe(doc, fr={"name": "Seulement français", "description": ""})
        html = self.report(doc, "en")
        self.assertEqual(meta(html, "og:title"), "Seulement français")
        self.assertEqual(meta(html, "og:description"), "document")

    def test_the_undefined_placeholder_is_no_name(self):
        doc = self.documents["open"]
        self.describe(doc, en={"name": "Undefined"}, fr={"name": "Indéfini"})
        html = self.report(doc, "fr")
        self.assertEqual(title(html), "document · ManuSpectrum")
        self.assertEqual(meta(html, "og:title"), "document")

    def test_description_is_plain_text_cut_at_two_hundred_characters(self):
        doc = self.documents["open"]
        self.describe(
            doc,
            en={
                "name": "N",
                "description": "<p>Hello   <b>world</b> &amp; co\n</p>" + "word " * 80,
            },
        )
        text = meta(self.report(doc), "og:description")
        self.assertTrue(text.startswith("Hello world & co word"))
        self.assertNotIn("<", text)
        self.assertLessEqual(len(text), 200)
        self.assertTrue(text.endswith("…"))

    def test_markup_in_a_name_is_escaped(self):
        doc = self.documents["open"]
        self.describe(
            doc, en={"name": '"><script>alert(1)</script>', "description": '"x" <i>y'}
        )
        html = self.report(doc)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertEqual(
            meta(html, "og:title"),
            '"><script>alert(1)</script>',
        )
        self.assertEqual(meta(html, "og:description"), '"x" y')
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)

    def test_a_resource_the_visitor_may_not_read_leaks_no_name(self):
        doc = self.documents["embargoed"]
        self.describe(doc, en={"name": "Secret codex", "description": "Secret text"})
        self.embargo(doc)
        response = self.client.get(f"/en/report/{doc.pk}")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("Secret", response.content.decode())

    def test_without_a_thumbnail_source_the_site_image_is_a_large_card(self):
        doc = self.documents["open"]
        self.describe(doc, en={"name": "N"})
        html = self.report(doc)
        self.assertTrue(meta(html, "og:image").endswith("img/landing/og-image.png"))
        self.assertEqual(meta(html, "og:image:width"), "1200")
        self.assertEqual(meta(html, "twitter:card"), "summary_large_image")

    def test_a_thumbnail_source_gives_the_resource_image_and_a_small_card(self):
        doc = self.documents["open"]
        self.tile(doc, "facsimiles", MANIFEST)
        self.describe(doc, en={"name": "N"})
        html = self.report(doc)
        self.assertEqual(
            meta(html, "og:image"), f"http://testserver/en/thumbnail/{doc.pk}"
        )
        self.assertEqual(meta(html, "twitter:card"), "summary")
        self.assertIsNone(meta(html, "og:image:width"))

    def test_a_model_without_a_fetcher_keeps_the_site_image(self):
        place = self.places["paris"]
        self.describe(place, en={"name": "Paris"})
        html = self.report(place)
        self.assertTrue(meta(html, "og:image").endswith("og-image.png"))

    def test_rendering_never_reaches_the_network_side_of_the_fetcher(self):
        from unittest import mock

        doc = self.documents["open"]
        self.tile(doc, "facsimiles", MANIFEST)
        module = "manuspectrum.utils.search_thumbnail_fetchers"
        with (
            mock.patch(
                f"{module}._manifest_payload", side_effect=AssertionError("network")
            ),
            mock.patch(
                f"{module}._cached_image", side_effect=AssertionError("network")
            ),
            mock.patch(
                f"{module}.safe_fetch",
                side_effect=AssertionError("network"),
            ),
        ):
            html = self.report(doc)
        self.assertEqual(
            meta(html, "og:image"), f"http://testserver/en/thumbnail/{doc.pk}"
        )

    def test_a_fetcher_that_only_implements_get_thumbnail_gives_the_thumbnail(self):
        from unittest import mock

        from arches.app.utils.search_thumbnail_fetcher import SearchThumbnailFetcher
        from arches.app.utils.search_thumbnail_fetcher_factory import (
            SearchThumbnailFetcherFactory,
        )

        class Only(SearchThumbnailFetcher):
            def get_thumbnail(self, retrieve=False):
                return True

        place = self.places["paris"]
        registry = {str(place.graph_id): Only}
        with mock.patch.dict(SearchThumbnailFetcherFactory.registry, registry):
            html = self.report(place)
        self.assertEqual(
            meta(html, "og:image"), f"http://testserver/en/thumbnail/{place.pk}"
        )
        self.assertEqual(meta(html, "twitter:card"), "summary")

    def test_a_recent_thumbnail_miss_gives_the_site_image(self):
        from manuspectrum.utils.search_thumbnail_fetchers import _remember_miss

        doc = self.documents["open"]
        self.tile(doc, "facsimiles", MANIFEST)
        _remember_miss(doc)
        html = self.report(doc)
        self.assertTrue(meta(html, "og:image").endswith("og-image.png"))
        self.assertEqual(meta(html, "twitter:card"), "summary_large_image")

    def test_a_draft_is_named_like_any_resource(self):
        doc = self.documents["open"]
        self.make_draft(doc)
        self.describe(doc, en={"name": "Draft codex", "description": "d"})
        self.assertEqual(meta(self.report(doc), "og:title"), "Draft codex")

    def test_paragraphs_of_a_description_are_separated(self):
        doc = self.documents["open"]
        self.describe(
            doc,
            en={
                "name": "N",
                "description": "<p><strong>Recueil de médecine</strong></p>"
                "<p>Support : Parchemin</p>",
            },
        )
        self.assertEqual(
            meta(self.report(doc), "og:description"),
            "Recueil de médecine Support : Parchemin",
        )

    def test_a_placeholder_inside_markup_is_no_text(self):
        doc = self.documents["open"]
        self.describe(doc, en={"name": "N", "description": "<p>Undefined</p>"})
        self.assertEqual(meta(self.report(doc), "og:description"), "document")

    def test_nested_lists_and_tables_keep_their_words_apart(self):
        doc = self.documents["open"]
        self.describe(
            doc,
            en={
                "name": "N",
                "description": "<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>"
                "<table><tr><td>d</td><td>e</td></tr></table>Titre<p>f",
            },
        )
        self.assertEqual(meta(self.report(doc), "og:description"), "a b c d e Titre f")

    def test_a_first_word_longer_than_the_limit_is_cut_inside(self):
        doc = self.documents["open"]
        self.describe(doc, en={"name": "N", "description": "x" * 250})
        self.assertEqual(meta(self.report(doc), "og:description"), "x" * 199 + "…")


class TagTests(ShareCardCase):
    def card(self, resourceid):
        request = RequestFactory().get("/en/report/x")
        return resource_share_card({"resourceid": resourceid, "request": request})

    def test_unknown_and_malformed_ids_give_an_empty_card(self):
        for value in (UNKNOWN, "not-a-uuid", None):
            self.assertEqual(self.card(value)["title"], "", value)

    def test_the_card_is_built_once_per_request(self):
        request = RequestFactory().get("/")
        context = {"resourceid": str(self.documents["open"].pk), "request": request}
        resource_share_card(context)
        with self.assertNumQueries(0):
            resource_share_card(context)

    def test_template_renders_the_card_as_a_variable(self):
        out = Template(
            "{% load share_card %}{% resource_share_card as c %}{{ c.title }}"
        ).render(
            Context(
                {
                    "resourceid": self.documents["open"].pk,
                    "request": RequestFactory().get("/"),
                }
            )
        )
        self.assertEqual(out, "document")


class DataLabCardTests(ShareCardCase):
    def page(self, query, lang="en"):
        response = self.client.get(f"/{lang}/discover{query}")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_a_visible_document_names_the_card(self):
        doc = self.documents["open"]
        html = self.page(f"?doc={doc.pk}")
        self.assertEqual(meta(html, "og:title"), "Ms 59 · Data Lab — ManuSpectrum")
        self.assertEqual(
            meta(html, "og:url"), f"http://testserver/en/discover?doc={doc.pk}"
        )
        self.assertRegex(html, r'<link rel="canonical" href="[^"?]*/en/discover">')
        french = self.page(f"?doc={doc.pk}", "fr")
        self.assertIn("Laboratoire des données", meta(french, "og:title"))

    def test_the_visitor_s_view_decides_whoever_asks(self):
        doc = self.documents["embargoed"]
        self.embargo(doc)
        self.client.force_login(self.editor)
        html = self.page(f"?doc={doc.pk}")
        self.assertNotIn("Ms 211", html)
        self.assertEqual(
            meta(html, "og:title"),
            "Data Lab · Analyses, spectra and images — ManuSpectrum",
        )

    def test_hidden_unknown_and_malformed_documents_keep_the_generic_card(self):
        generic = self.page("")
        hidden = self.documents["embargoed"]
        self.embargo(hidden)
        for query in (f"?doc={hidden.pk}", f"?doc={UNKNOWN}", "?doc=nope"):
            html = self.page(query)
            self.assertEqual(meta(html, "og:title"), meta(generic, "og:title"), query)
            self.assertEqual(
                meta(html, "og:url"), "http://testserver/en/discover", query
            )

    def test_the_first_doc_value_counts_and_the_value_is_normalised(self):
        first, second = self.documents["open"], self.documents["embargoed"]
        html = self.page(f"?doc={first.pk}&doc={second.pk}")
        self.assertEqual(meta(html, "og:title"), "Ms 59 · Data Lab — ManuSpectrum")
        self.assertEqual(
            meta(html, "og:url"), f"http://testserver/en/discover?doc={first.pk}"
        )
        html = self.page(f"?doc=%20{str(first.pk).upper()}%20")
        self.assertEqual(meta(html, "og:title"), "Ms 59 · Data Lab — ManuSpectrum")
        html = self.page(f"?doc=nope&doc={first.pk}")
        self.assertEqual(
            meta(html, "og:title"),
            "Data Lab · Analyses, spectra and images — ManuSpectrum",
        )

    def test_the_generic_page_is_unchanged(self):
        html = self.page("")
        self.assertEqual(meta(html, "og:url"), "http://testserver/en/discover")


class ReportHeadTests(ShareCardCase):
    def test_each_link_preview_tag_is_written_once(self):
        doc = self.documents["open"]
        self.describe(doc, en={"name": "N", "description": "D"})
        html = self.report(doc)
        for key in ("og:title", "og:description", "og:type", "twitter:card"):
            with self.subTest(key=key):
                self.assertEqual(
                    len(re.findall(r'(?:property|name)="%s"' % key, html)), 1
                )
