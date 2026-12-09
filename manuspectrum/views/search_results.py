"""The ``search_results`` route, with fixed error messages.

TEMPORARY: wraps core behaviour. Re-check at every Arches upgrade and remove
this module, its route in ``urls.py`` and ``tests/test_search_results_errors.py``
once ``CoreSearchResultsMessageTests`` fails (core no longer puts request values
in its error messages).

Delegates to ``arches.app.views.search.search_results`` (Arches 8.1.6, same in
8.1.7). Two core error messages carry request values verbatim:

- ``StandardSearchView.handle_search_results_query``
  (``arches/app/search/components/standard_search_view.py``) puts ``str(err)``
  of any exception raised while the filters build the query in its message;
- ``search_results`` answers ``"No search-view named {search-view}"``.

What differs from core: an error answer keeps its status and gets core's own
generic title and message instead.
"""

from django.utils.translation import gettext as _

from arches.app.utils.response import JSONErrorResponse
from arches.app.views import search


def search_results(request, returnDsl=False):
    """Core ``search_results``; an error answer carries no request value."""
    response = search.search_results(request, returnDsl=returnDsl)
    status = getattr(response, "status_code", None)
    if status is None or status < 400:
        return response
    return JSONErrorResponse(
        _("Search Failed"),
        _("There was an error retrieving the search results"),
        status=status,
    )
