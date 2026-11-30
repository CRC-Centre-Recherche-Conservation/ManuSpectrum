"""``LocaleMiddleware`` that leaves language-neutral machine answers alone.

Django's middleware rewrites an unprefixed 404 into a redirect to ``/<lang>/…``
when that path resolves. ``/plugins/controlled-list-manager/item/<uuid>`` is
such a path (Arches' ``plugins`` route lives under the language prefix), so the
bodyless 404 of an unknown concept URI would become a redirect to the sign-in
page. A response marked ``language_neutral`` is returned as the view built it,
without the redirect, ``Content-Language`` or ``Vary: Accept-Language``.
"""

from django.middleware.locale import LocaleMiddleware


class ProjectLocaleMiddleware(LocaleMiddleware):
    def process_response(self, request, response):
        if getattr(response, "language_neutral", False):
            return response
        return super().process_response(request, response)
