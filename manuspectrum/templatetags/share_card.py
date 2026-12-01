import html
import re
import uuid

from django import template
from django.conf import settings
from django.urls import reverse
from django.utils import translation
from django.utils.html import strip_tags
from django.utils.text import Truncator
from django.utils.translation import gettext, override

from arches.app.models.models import ResourceInstance
from arches.app.utils.search_thumbnail_fetcher_factory import (
    SearchThumbnailFetcherFactory,
)

from manuspectrum.utils import search_thumbnail_fetchers  # noqa: F401  (registers)
from manuspectrum.views.explorer.values import label

register = template.Library()

DESCRIPTION_CHARS = 200


def _placeholders():
    """The « Undefined » text Arches stores for a missing name, in every site language."""
    found = set()
    for code, _name in settings.LANGUAGES:
        with override(code):
            found.add(gettext("Undefined"))
    return found


def _texts(descriptors, key, skip=()):
    return {
        lang: entry.get(key)
        for lang, entry in (descriptors or {}).items()
        if isinstance(entry, dict)
        and isinstance(entry.get(key), str)
        and entry[key].strip() not in skip
    }


def _plain(text):
    return re.sub(r"\s+", " ", html.unescape(strip_tags(text or ""))).strip()


def _collapsed(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _picked(descriptors, key, skip=(), markup=False):
    """The *key* descriptor in the active language; HTML is stripped only when *markup* (the description)."""
    clean = _plain if markup else _collapsed
    texts = {lang: clean(text) for lang, text in _texts(descriptors, key, skip).items()}
    found = label(texts, translation.get_language() or settings.LANGUAGE_CODE)
    return found["value"] if found else ""


def _thumbnail_path(resource):
    """Path of the resource's thumbnail, "" when its model has no fetcher or the resource no source.

    Reads the database only: the fetcher's ``_has_source`` never goes to the
    network, and the image itself is fetched by the reader of the card.
    """
    fetcher = SearchThumbnailFetcherFactory.registry.get(str(resource.graph_id))
    if fetcher is None:
        return ""
    try:
        has_source = fetcher(resource)._has_source()
    except Exception:
        return ""
    if not has_source:
        return ""
    return reverse("thumbnail", kwargs={"resource_id": resource.pk})


@register.simple_tag(takes_context=True)
def resource_share_card(context):
    """What the link preview of a resource report says, from ``context["resourceid"]``.

    Returns ``title`` (name, else model), ``name``, ``model``, ``description``
    (plain text of the ``description`` descriptor, at most 200 characters, else
    the model name) and ``thumbnail`` (path, "" when there is none).

    Renders only inside ``ResourceReportView``, which Arches decorates with
    ``can_read_resource_instance``: a reader refused never reaches it. The
    values are those ``ResourceDescriptors`` gives the page's own header for the
    same reader (the stored ``resource_instances.descriptors``, which Arches
    does not filter by nodegroup), so the card shows nothing the page does not.
    An unknown or malformed id gives an empty card. The card is built once per
    request.
    """
    request = context.get("request")
    cached = getattr(request, "_ms_share_card", None)
    if cached is not None:
        return cached
    card = _card(context.get("resourceid"))
    if request is not None:
        request._ms_share_card = card
    return card


def _card(resourceid):
    empty = {"title": "", "name": "", "model": "", "description": "", "thumbnail": ""}
    try:
        resource_id = uuid.UUID(str(resourceid))
    except ValueError:
        return empty
    resource = (
        ResourceInstance.objects.filter(pk=resource_id).select_related("graph").first()
    )
    if resource is None:
        return empty
    model = str(resource.graph.name or "")
    skip = _placeholders()
    name = _picked(resource.descriptors, "name", skip)
    description = _picked(resource.descriptors, "description", skip, markup=True)
    return {
        "title": name or model,
        "name": name,
        "model": model,
        "description": (
            Truncator(description).chars(DESCRIPTION_CHARS) if description else model
        ),
        "thumbnail": _thumbnail_path(resource),
    }
