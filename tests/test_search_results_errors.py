"""The project's ``search_results`` route answers errors without request values.

``CoreSearchResultsMessageTests`` pins the core behaviour the route works around:
when it fails, core no longer puts request values in its messages, and the route, its module and
this file are removed (see ``manuspectrum/views/search_results.py``).

Usage:
    python manage.py test tests.test_search_results_errors --settings="tests.test_settings"
"""

import json
from unittest import mock

from django.contrib.auth.models import User
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import resolve
from django.utils import translation

from arches.app.views import search as core_search

from manuspectrum.views import search_results as project_search

MARKER = "not-a-number-7f3a"


class SearchResultsRouteTests(SimpleTestCase):
    def test_the_core_url_resolves_to_the_project_view(self):
        for language in ("en", "fr"):
            with translation.override(language):
                match = resolve(f"/{language}/search/resources")
            self.assertIs(match.func, project_search.search_results)
            self.assertEqual(match.url_name, "search_results")


class SearchResultsPassThroughTests(SimpleTestCase):
    def run_with_core_answer(self, answer, **kwargs):
        request = RequestFactory().get("/en/search/resources")
        with mock.patch.object(
            project_search.search, "search_results", return_value=answer
        ) as core:
            result = project_search.search_results(request, **kwargs)
        core.assert_called_once_with(request, returnDsl=kwargs.get("returnDsl", False))
        return result

    def test_a_successful_answer_is_returned_unchanged(self):
        answer = HttpResponse(json.dumps({"total_results": 1}), status=200)
        self.assertIs(self.run_with_core_answer(answer), answer)

    def test_the_query_returned_for_return_dsl_is_unchanged(self):
        query = object()
        self.assertIs(self.run_with_core_answer(query, returnDsl=True), query)


class SearchResultsErrorTests(TestCase):
    def get(self, **params):
        return self.client.get("/en/search/resources", params)

    def assert_no_request_value(self, response, status):
        self.assertEqual(response.status_code, status)
        body = response.content.decode()
        self.assertNotIn(MARKER, body)
        payload = json.loads(body)
        self.assertEqual(payload["title"], "Search Failed")
        self.assertEqual(
            payload["message"], "There was an error retrieving the search results"
        )

    def test_a_filter_error_carries_no_request_value(self):
        self.assert_no_request_value(self.get(**{"paging-filter": MARKER}), 500)

    def test_an_unknown_search_view_carries_no_request_value(self):
        self.assert_no_request_value(self.get(**{"search-view": MARKER}), 400)


class CoreSearchResultsMessageTests(TestCase):
    """Arches 8.1.6 core behaviour; remove the project route once this fails.

    The request carries Arches' ``anonymous`` user, as the ``SetAnonymousUser``
    middleware sets it: Django's ``AnonymousUser`` fails core's nodegroup
    lookup before the filters run (``ANONYMOUS_USER_NAME`` is ``None``).
    """

    def core(self, **params):
        request = RequestFactory().get("/en/search/resources", params)
        request.user = User.objects.get(username="anonymous")
        return core_search.search_results(request)

    def assert_carries_the_value(self, response, status):
        message = json.loads(response.content)["message"]
        self.assertNotEqual(
            message,
            "There was an error retrieving the search results",
            "core failed before the filters ran: this test checks nothing",
        )
        self.assertEqual(response.status_code, status)
        self.assertIn(MARKER, message)

    def test_core_puts_a_filter_parameter_in_its_message(self):
        self.assert_carries_the_value(self.core(**{"paging-filter": MARKER}), 500)

    def test_core_puts_an_unknown_search_view_name_in_its_message(self):
        self.assert_carries_the_value(self.core(**{"search-view": MARKER}), 400)
