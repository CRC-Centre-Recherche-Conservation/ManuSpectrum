"""``LocaleMiddleware`` that leaves language-neutral machine answers alone.

Django's middleware rewrites an unprefixed 404 into a redirect to ``/<lang>/…``
when that path resolves, and adds ``Content-Language`` and
``Vary: Accept-Language`` to every answer. A response marked
``language_neutral`` (the public concept URIs, ``views/concept_uris.py``, whose
item path also resolves under ``/<lang>/`` to Arches' ``plugins`` route) is
returned as the view built it.
"""

from django.middleware.locale import LocaleMiddleware


class ProjectLocaleMiddleware(LocaleMiddleware):
    def process_response(self, request, response):
        if getattr(response, "language_neutral", False):
            return response
        return super().process_response(request, response)
