import re
import textwrap
import uuid

from django import template
from django.conf import settings
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext, override

from arches.app.models.models import ResourceInstance
from arches.app.utils.search_thumbnail_fetcher_factory import (
    SearchThumbnailFetcherFactory,
)

from manuspectrum.utils import search_thumbnail_fetchers  # noqa: F401  (registers)
from manuspectrum.views.summary_service import plain_text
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


def _description(markup):
    """*markup* as the plain text of the summary popup (``plain_text``), cut on a word.

    A first word longer than ``DESCRIPTION_CHARS`` is cut inside, so the
    result is never a bare « … ».
    """
    text = " ".join(plain_text(markup).split())
    short = textwrap.shorten(text, DESCRIPTION_CHARS, placeholder="…")
    if text and short == "…":
        short = text[: DESCRIPTION_CHARS - 1] + "…"
    return short


def _picked(descriptors, key, skip=(), markup=False):
    """The *key* descriptor in the active language, cleaned, else "".

    A description is reduced to plain text of at most ``DESCRIPTION_CHARS``
    characters (``_description``); a name only has its whitespace collapsed.
    A text equal to a placeholder in *skip* after cleaning counts as missing.
    """
    texts = {}
    for lang, entry in (descriptors or {}).items():
        text = entry.get(key) if isinstance(entry, dict) else None
        if not isinstance(text, str):
            continue
        text = _description(text) if markup else re.sub(r"\s+", " ", text).strip()
        if text and text not in skip:
            texts[lang] = text
    found = label(texts, translation.get_language() or settings.LANGUAGE_CODE)
    return found["value"] if found else ""


def _thumbnail_path(resource):
    """Path of the resource's thumbnail, "" when its model has no fetcher or the resource no source.

    Asks the fetcher's public ``get_thumbnail(retrieve=False)``: it answers
    from the database and the miss memory, never from the network, and logs its
    own errors. The image itself is fetched by the reader of the card.
    """
    fetcher = SearchThumbnailFetcherFactory.registry.get(str(resource.graph_id))
    if fetcher is None or fetcher(resource).get_thumbnail(retrieve=False) is None:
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
    report shows ``displayname`` from the report API
    (``resource-report-abstract.js``, ``resource.displayname()``), that is the
    stored ``resource_instances.descriptors``, which Arches does not filter by
    nodegroup (core search shows them the same way): the card shows nothing the
    page does not. A Draft resource is named like any other (D50).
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
        "description": description or model,
        "thumbnail": _thumbnail_path(resource),
    }
