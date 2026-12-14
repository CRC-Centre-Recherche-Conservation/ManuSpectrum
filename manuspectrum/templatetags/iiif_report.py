from django import template
from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext

from manuspectrum.iiif import report_links
from manuspectrum.utils.public_visibility import request_memo
from manuspectrum.views.explorer.values import label

register = template.Library()


def _imaging_label(texts):
    """The stored label map ``{lang: [texts]}`` in the active language, else the generic name."""
    first = {
        lang: next((t for t in values if isinstance(t, str) and t.strip()), "")
        for lang, values in (texts or {}).items()
        if isinstance(values, (list, tuple))
    }
    found = label(first, translation.get_language() or settings.LANGUAGE_CODE)
    return found["value"] if found else gettext("Imaging manifest")


def _row(link):
    if link.kind == "manifest":
        text = gettext("Manifest")
    elif link.kind == "analyses":
        text = gettext("Annotations (analyses)")
    elif link.kind == "materials":
        text = gettext("Identified materials")
    elif link.kind == "zone":
        text = gettext("Zone %(number)s · view %(position)s") % {
            "number": link.number,
            "position": link.position,
        }
    else:
        text = _imaging_label(link.label)
    return {"label": text, "v3": link.v3, "v2": link.v2, "url": link.url}


@register.simple_tag(takes_context=True)
def iiif_report_links(context):
    """The IIIF links of ``context["resourceid"]`` for ``request.user``, as rows for the report menu.

    Each row has ``label`` (active language), ``v3``, ``v2`` and ``url``, empty
    strings when absent. ``[]`` without a request or a resource id. Built once
    per request.
    """
    request = context.get("request")
    resource_id = context.get("resourceid")
    if request is None or not resource_id:
        return []
    cached = getattr(request, "_ms_iiif_links", None)
    if cached is not None:
        return cached
    user = getattr(request, "user", None)
    with request_memo(user):
        rows = [_row(link) for link in report_links.links(resource_id, user)]
    request._ms_iiif_links = rows
    return rows
