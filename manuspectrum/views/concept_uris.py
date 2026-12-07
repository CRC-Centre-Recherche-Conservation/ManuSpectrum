"""Public, language-neutral URIs of controlled-list items and lists.

Two routes below the language boundary answer for the same resources:

- ``plugins/controlled-list-manager/item/<uuid>`` (``iiif.facts.BACK_OFFICE_ITEM``), the
  URI Arches stores for an item that has no external one
  (``ListItem.generate_uri``);
- ``<uuid>``, the SKOS namespace form (``ARCHES_NAMESPACE_FOR_DATA_EXPORT`` +
  id) that the package export names every concept (an item) and every concept
  scheme (a list) with.

``Accept`` is negotiated with ``HttpRequest.get_preferred_type``. A reader that
prefers ``text/html`` is redirected (302) to the back-office page of the item
or list, under the language it negotiates. Any other reader of the item path
is sent (303) to the namespace form, so the URL that describes the item is
the subject of the description; the root route serves the SKOS description as
JSON-LD, written by ``arches.extensions.controlled_lists.utils.skos.SKOSWriter``
(Arches 8.2), the triples of the package export, from what the public list API
already serves. A list description holds the scheme only, not its items.

On the item path the id must be the canonical lower-case hyphenated UUID:
anything else, and any unknown id, answers a bodyless 404. The root route
matches that form only (Django's ``uuid`` converter); an unknown id there is a
bodyless 404 too. Every answer carries ``Access-Control-Allow-Origin: *`` (no
credentials, ``iiif_cors``); the answers of ``get`` also carry ``Vary: Accept``. ``CORS_URLS_REGEX`` keeps ``django-cors-headers`` off these
paths, and the 404 of the item path relies on ``ProjectLocaleMiddleware`` and
the ``language_neutral`` mark: ``/<lang>/plugins/…`` resolves, so
``LocaleMiddleware`` would redirect it.
"""

import hashlib
import uuid

from arches.extensions.controlled_lists.models import List, ListItem, ListItemValue
from arches.extensions.controlled_lists.utils.skos import ARCHES, SKOSWriter
from django.db.models import Prefetch
from django.http import (
    HttpResponse,
    HttpResponseNotFound,
    HttpResponseNotModified,
    HttpResponseRedirect,
)
from django.urls import reverse
from django.utils import translation
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.utils.decorators import method_decorator
from django.views import View

from manuspectrum.utils.cache import etag_already_held
from manuspectrum.views.iiif.cors import iiif_cors

JSON_LD = "application/ld+json"
OFFERED_TYPES = (JSON_LD, "application/json", "text/html")
PLUGIN_SLUG = "controlled-list-manager"


def language_neutral(response):
    """Mark *response* for ``ProjectLocaleMiddleware`` and vary it on ``Accept``."""
    response.language_neutral = True
    patch_vary_headers(response, ("Accept",))
    return response


def prefers_html(request):
    return request.get_preferred_type(OFFERED_TYPES) == "text/html"


def canonical_id(raw):
    """The UUID *raw* spells in its canonical form, else ``None``."""
    try:
        parsed = uuid.UUID(str(raw))
    except ValueError:
        return None
    return parsed if str(parsed) == str(raw) else None


def page(request, kind, identifier):
    """302 to the back-office page of the item or list, in the negotiated language."""
    with translation.override(translation.get_language_from_request(request)):
        target = reverse(
            "plugins", kwargs={"slug": PLUGIN_SLUG, "path": f"{kind}/{identifier}"}
        )
    response = HttpResponseRedirect(target)
    patch_cache_control(response, private=True, no_store=True)
    patch_vary_headers(response, ("Accept-Language", "Cookie"))
    return response


def namespace_form(identifier):
    """303 to the namespace form, the subject of the SKOS description."""
    response = HttpResponseRedirect(str(ARCHES[str(identifier)]))
    response.status_code = 303
    patch_cache_control(response, public=True, max_age=3600)
    return response


def description(request, lists, items):
    body = SKOSWriter().write_controlled_lists(lists, items, format="json-ld")
    etag = (
        '"%s"'
        % hashlib.sha1(body.encode("utf-8"), usedforsecurity=False).hexdigest()[:20]
    )
    if etag_already_held(request, etag):
        response = HttpResponseNotModified()
    else:
        response = HttpResponse(body, content_type=f"{JSON_LD}; charset=utf-8")
    response["ETag"] = etag
    patch_cache_control(response, public=True, no_cache=True)
    return response


def load_item(identifier):
    return (
        ListItem.objects.filter(pk=identifier)
        .select_related("list", "parent")
        .prefetch_related(
            "children",
            Prefetch(
                "list_item_values",
                ListItemValue.objects.select_related("valuetype", "language"),
            ),
        )
        .first()
    )


@method_decorator(iiif_cors, name="dispatch")
class ControlledListItemView(View):
    """``plugins/controlled-list-manager/item/<uuid>``: a list item."""

    http_method_names = ["get", "head", "options"]

    def get(self, request, item_id):
        return language_neutral(self.answer(request, canonical_id(item_id)))

    def answer(self, request, identifier):
        if identifier is None or not ListItem.objects.filter(pk=identifier).exists():
            return HttpResponseNotFound()
        if prefers_html(request):
            return page(request, "item", identifier)
        return namespace_form(identifier)


@method_decorator(iiif_cors, name="dispatch")
class SkosConceptView(View):
    """``<uuid>`` at the root: a list item (concept) or a list (concept scheme)."""

    http_method_names = ["get", "head", "options"]

    def get(self, request, concept_id):
        return language_neutral(self.answer(request, concept_id))

    def answer(self, request, identifier):
        html = prefers_html(request)
        if html and ListItem.objects.filter(pk=identifier).exists():
            return page(request, "item", identifier)
        if html and List.objects.filter(pk=identifier).exists():
            return page(request, "list", identifier)
        if html:
            return HttpResponseNotFound()
        item = load_item(identifier)
        if item is not None:
            return description(request, [item.list], [item])
        found = List.objects.filter(pk=identifier).first()
        if found is not None:
            return description(request, [found], [])
        return HttpResponseNotFound()
