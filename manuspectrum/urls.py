from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path, re_path
from django.views.generic import RedirectView, TemplateView

from arches.app.views.auth import PasswordResetView

from manuspectrum.accounts.notices import AccountPasswordResetForm
from manuspectrum.accounts.activation import AcceptTermsView, ActivateAccountView
from manuspectrum.accounts.password_reset import PasswordResetConfirmView
from manuspectrum.accounts.twofactor import TwoFactorResetView, TwoFactorSetupView
from manuspectrum.observability.csp import CspReportView
from manuspectrum.observability.views import MetricsView
from manuspectrum.sitemaps import DocumentSitemap, StaticSitemap
from manuspectrum.views.legal_pages import LegalPageView
from manuspectrum.views.renderer_config import RendererConfigView, RendererView
from manuspectrum.views.biblissima_proxy import (
    BiblissimaAddAltNameView,
    BiblissimaCheckDuplicatesView,
    BiblissimaCreateAllView,
    BiblissimaCreateResourceView,
    BiblissimaEntityView,
    BiblissimaIlluminationDetailView,
    BiblissimaLinkToProjectView,
    BiblissimaManuscriptIlluminationsView,
    BiblissimaSearchManuscriptsView,
    BiblissimaSearchView,
    BiblissimaStatsView,
    BiblissimaSuggestView,
)
from manuspectrum.views.iiif.context import (
    XYReadingContextView,
    XYReadingDocView,
    XYReadingSchemaView,
)
from manuspectrum.views.iiif.auth import (
    LoginView as IIIFLoginView,
    LogoutView as IIIFLogoutView,
    ProbeView as IIIFProbeView,
    TokenView as IIIFTokenView,
    TokenViewV2 as IIIFTokenViewV2,
)
from manuspectrum.views.iiif.content_state import ContentStateView
from manuspectrum.views.iiif.data import RawDataView, SeriesDataView
from manuspectrum.views.iiif.manifests import (
    DocumentManifestView,
    DocumentManifestViewV2,
    LegacyManifestView,
    StoredManifestView,
)
from manuspectrum.views.iiif.annotations import (
    AnnotationView,
    AnnotationViewV2,
    CharacterizationCollectionView,
    CharacterizationCollectionViewV2,
    CharacterizationPageView,
    CharacterizationPageViewV2,
    CollectionView,
    CollectionViewV2,
    PageView,
    PageViewV2,
)
from manuspectrum.views.analysis_explorer import AnalysisExplorerPageView
from manuspectrum.views.search_redirect import SearchTermRedirectView
from manuspectrum.views.search_results import search_results
from manuspectrum.views.explorer.api import (
    ExplorerAnalysisView,
    ExplorerDocumentMatchView,
    ExplorerDocumentView,
    ExplorerEventsView,
    ExplorerFacetView,
    ExplorerHomeView,
    ExplorerItemsView,
    ExplorerManifestView,
    ExplorerSearchView,
    ExplorerShareView,
    ExplorerSynthesisView,
)
from manuspectrum.views.explorer.events_export import (
    ExplorerEventsCsvView,
    ExplorerEventsGeoJsonView,
)
from manuspectrum.views.analysis_batches import (
    BatchCreateView,
    BatchDecisionsView,
    BatchDocumentImageView,
    BatchDocumentManifestView,
    BatchFileDecisionsView,
    BatchFilePreviewView,
    BatchImageView,
    BatchFilesView,
    BatchOptionsView,
    BatchPagesView,
    BatchPlacementsView,
    BatchFieldsView,
    BatchTablesView,
    BatchTargetsView,
    BatchPlanView,
    BatchPublishView,
    BatchReportView,
    BatchRetryView,
    BatchStopView,
    BatchUndoView,
    BatchWorkbookView,
    BatchWriteView,
    BatchPrepareView,
    BatchRowView,
    BatchRowsView,
    BatchSettingsView,
    BatchSettingView,
    BatchToDecideView,
    BatchView,
    TechniquesView,
)
from manuspectrum.views.explorer.export import ExplorerExportView
from manuspectrum.views.explorer.series import ExplorerSeriesView
from manuspectrum.views.graph_nodes import RelatableNodesView
from manuspectrum.views.health import HealthzView, ReadyzView
from manuspectrum.iiif.facts import BACK_OFFICE_ITEM
from manuspectrum.views.concept_uris import (
    ControlledListItemView,
    SkosConceptView,
)
from manuspectrum.views.knockout_templates import knockout_template
from manuspectrum.views.manifest_manager import ManifestManagerView
from manuspectrum.views.measurement_files import (
    CodesView,
    DocumentStatusView,
    DocumentsView,
    RunAnalysesView,
    RunCausesView,
    RunCreateView,
    RunDecisionsView,
    RunFilesView,
    RunItemsView,
    RunPrepareView,
    RunRemoveView,
    RunPreviewView,
    RunRetryView,
    RunStopView,
    RunStoredView,
    RunBatchUndoView,
    RunUndoView,
    RunView,
    RunWriteView,
)
from manuspectrum.views.model_graph import ModelGraphView
from manuspectrum.views.mvt import EmptyTileMVTView
from manuspectrum.views.plugin import PluginView
from manuspectrum.views.site_notice import SiteNoticeView
from manuspectrum.views.spectrum_preview import SpectrumPreviewView
from manuspectrum.views.summary import SummaryBatchView, SummaryView
from manuspectrum.views.summary_config import SummaryConfigView
from manuspectrum.views.thumbnail import CachedThumbnailView

urlpatterns = [
    # SEO: Arches serves the homepage at both "/" and "/index.htm" (names
    # `root` and `home`) — duplicate content. Project templates only link
    # `root`; anything still hitting /index.htm gets a permanent redirect.
    # MUST stay above the `arches.urls` include: its first `^index.htm`
    # pattern would answer first.
    path(
        "index.htm",
        RedirectView.as_view(pattern_name="root", permanent=True, query_string=True),
    ),
    # Override password reset to send branded HTML email
    path(
        "password_reset/",
        PasswordResetView.as_view(
            form_class=AccountPasswordResetForm,
            html_email_template_name="registration/password_reset_email_html.html",
        ),
        name="password_reset",
    ),
    # Arches core routes answered by project views. Each entry copies the core
    # pattern and name verbatim (arches/urls.py). Resolution takes the first
    # match, and these come before the `arches.urls` include. reverse() takes
    # the last registered pattern of a name, the core one, so {% url %},
    # reverse() and urls.json keep building the core URL, which then resolves
    # here: a pattern that differed from core's would never be requested. Above
    # the language boundary because those URLs carry the language prefix.
    re_path(
        r"^thumbnail/(?P<resource_id>%s)$" % settings.UUID_REGEX,
        CachedThumbnailView.as_view(),
        name="thumbnail",
    ),
    # The mailed password-reset link sets a short-lived SameSite=Lax cookie
    # with its token and redirects to the form: a redirect started from a
    # webmail would lose the SameSite=Strict session cookie.
    path(
        "reset/<uidb64>/<token>/",
        PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    # Core order: an id pattern before its slug twin, which would also match
    # an id and look it up as a slug.
    path("plugins/<uuid:pluginid>", PluginView.as_view(), name="plugins"),
    path("plugins/<uuid:pluginid>/<path:path>", PluginView.as_view(), name="plugins"),
    path("plugins/<slug:slug>", PluginView.as_view(), name="plugins"),
    path("plugins/<slug:slug>/<path:path>", PluginView.as_view(), name="plugins"),
    re_path(
        r"^mvt/(?P<nodeid>%s)/(?P<zoom>[0-9]+|\{z\})/(?P<x>[0-9]+|\{x\})/(?P<y>[0-9]+|\{y\}).pbf$"
        % settings.UUID_REGEX,
        EmptyTileMVTView.as_view(),
        name="mvt",
    ),
    re_path(
        r"^templates/(?P<template>[a-zA-Z_\-./]*)",
        knockout_template,
        name="templates",
    ),
    re_path(
        r"^image-service-manager",
        ManifestManagerView.as_view(),
        name="manifest_manager",
    ),
    # Temporary: generic error messages (see the module docstring); re-check
    # at every Arches upgrade.
    re_path(r"^search/resources$", search_results, name="search_results"),
]

# NOTE: media is NOT served from this URLconf, at this or any other point.
# MEDIA_URL is "/files/", the same prefix as Arches' own ``file_access`` route
# (files/<uuid>), and django.conf.urls.static.static() registers a catch-all
# "^files/(?P<path>.*)$" rooted at MEDIA_ROOT. Mounted above the Arches
# include it shadows that route entirely — every /files/<uuid> download becomes
# a 404 on a file literally named <uuid>.
#
# MEDIA_ROOT is still the Python package — see the KNOWN EXPOSURE note in
# settings.py. Arches serves media through files/<uuid>, which resolves the
# path from the database and honours RESTRICT_MEDIA_ACCESS; a front-end alias
# bypasses both.

urlpatterns.append(path("", include("arches.extensions.querysets.urls")))
# controlled_lists ships the Controlled List Manager plugin and the
# reference-datatype APIs; vue_components serves the Vue widgets they render
# with. The latter is namespaced (app_name).
urlpatterns.append(path("", include("arches.extensions.controlled_lists.urls")))
urlpatterns.append(path("", include("arches.extensions.vue_components.urls")))

handler400 = "arches.app.views.main.custom_400"
handler403 = "arches.app.views.main.custom_403"
handler404 = "arches.app.views.main.custom_404"
handler500 = "arches.app.views.main.custom_500"

# Ensure Arches core urls are superseded by project-level urls
urlpatterns.append(path("", include("arches.urls")))

### Manuspectrum URL — public About pages. Registered BEFORE the i18n wrap so
### they get language-prefixed routes (/en/about/team, /fr/about/team) like the
### rest of the UI. API endpoints, robots.txt and sitemap.xml stay below the
### wrap on purpose: they are language-neutral URLs.
for _slug, _name, _tpl in [
    ("about/model", "about-model", "views/pages/conceptual-model.htm"),
    ("about/explorer", "about-explorer", "views/pages/graph-explorer.htm"),
    ("about/data", "about-data", "views/pages/data.htm"),
    ("about/team", "about-team", "views/pages/team.htm"),
    ("about/contact", "about-contact", "views/pages/contact.htm"),
]:
    urlpatterns.append(
        path(_slug, TemplateView.as_view(template_name=_tpl), name=_name)
    )

### Legal pages: same language-prefixed mechanism as the About pages, with the
### durations read from the settings.
for _slug, _name, _tpl in [
    ("about/legal", "about-legal", "views/pages/legal.htm"),
    ("about/privacy", "about-privacy", "views/pages/privacy.htm"),
    ("about/terms", "about-terms", "views/pages/terms.htm"),
    ("accessibilite", "about-accessibility", "views/pages/accessibility.htm"),
]:
    urlpatterns.append(
        path(_slug, LegalPageView.as_view(template_name=_tpl), name=_name)
    )

### Two-factor enrolment of the signed-in user (Arches' own settings page is
### refused at the edge) and the personal re-enrolment link of a reset;
### wrapped like every page.
urlpatterns += [
    path("account/two-factor", TwoFactorSetupView.as_view(), name="account-two-factor"),
    path(
        "account/two-factor/reset/<token>",
        TwoFactorResetView.as_view(),
        name="account-two-factor-reset",
    ),
]

### Account activation from the invitation link and (re)acceptance of the terms
### of use; wrapped like every page.
urlpatterns += [
    path(
        "account/activate/<uidb64>/<token>",
        ActivateAccountView.as_view(),
        name="account-activate",
    ),
    path("account/terms", AcceptTermsView.as_view(), name="account-terms"),
]

### Analysis Explorer page: wrapped, so /en/discover and /fr/discover; the
### application state lives in the query string, never in the path.
urlpatterns.append(
    path("discover", AnalysisExplorerPageView.as_view(), name="analysis-explorer")
)

### Homepage search form target: wrapped like the search page it redirects to
### (a GET page redirect, /en/search-term, /fr/search-term).
urlpatterns.append(
    path("search-term", SearchTermRedirectView.as_view(), name="search-term")
)

### Model-graph API: wrapped too, so the URL carries the language
### (/en/api/model-graph, /fr/api/model-graph). Its payload is localised, so
### the language belongs in the path rather than in per-request negotiation —
### two languages, two cache keys, two URLs. Templates reverse
### {% url 'model-graph' %} per request language, so consumers pick the right
### one for free.
urlpatterns.append(
    path("api/model-graph", ModelGraphView.as_view(), name="model-graph")
)

### Relatable nodes of one model, read by the summary Function's configuration
### form in the designer. Wrapped like model-graph: the field and model labels
### it carries are the ones of the request language.
urlpatterns.append(
    re_path(
        r"^function-config/relatable-nodes/(?P<graphid>%s)$" % settings.UUID_REGEX,
        RelatableNodesView.as_view(),
        name="relatable-nodes",
    )
)

### Summary configuration of one model, read and written by the Vue form in the
### designer. Wrapped like the endpoint above: its normalisation warnings are
### shown to the curator as returned (the 412 carries a translated message too,
### which the form replaces with its own). The PUT and the DELETE
### are safe under the wrap because the form builds this URL with
### generateArchesURL, which always writes the language prefix in — the bare
### path a browser would replay as a GET is never asked for.
urlpatterns.append(
    path(
        "api/summary-config/<uuid:graphid>",
        SummaryConfigView.as_view(),
        name="summary-config",
    )
)

### Summary popups of the search map and the IIIF viewer. Wrapped like
### model-graph, and for the same reason: the payload carries the field
### labels, model names and bucket labels of the request language, and the
### path is what keys its cache. GET only.
urlpatterns.append(
    re_path(
        r"^api/summary/(?P<resourceid>%s)$" % settings.UUID_REGEX,
        SummaryView.as_view(),
        name="api-summary",
    )
)
urlpatterns.append(
    path("api/summary", SummaryBatchView.as_view(), name="api-summary-batch")
)

### Explorer (« Découvrir les données ») Corpus APIs. Wrapped like api/summary:
### the payloads carry names and labels of the request language, and the path
### keys the browser cache. GET only.
urlpatterns.append(
    path("api/explorer/search", ExplorerSearchView.as_view(), name="explorer-search")
)
urlpatterns.append(
    path(
        "api/explorer/document/<uuid:resourceid>",
        ExplorerDocumentView.as_view(),
        name="explorer-document",
    )
)
urlpatterns.append(
    path(
        "api/explorer/document/<uuid:resourceid>/match",
        ExplorerDocumentMatchView.as_view(),
        name="explorer-document-match",
    )
)
urlpatterns.append(
    path(
        "api/explorer/facet/<str:key>",
        ExplorerFacetView.as_view(),
        name="explorer-facet",
    )
)
urlpatterns.append(
    path("api/explorer/home", ExplorerHomeView.as_view(), name="explorer-home")
)
urlpatterns.append(
    path(
        "api/explorer/analysis/<uuid:resourceid>",
        ExplorerAnalysisView.as_view(),
        name="explorer-analysis",
    )
)
urlpatterns.append(
    path("api/explorer/items", ExplorerItemsView.as_view(), name="explorer-items")
)
urlpatterns.append(
    path("api/explorer/share", ExplorerShareView.as_view(), name="explorer-share")
)
urlpatterns.append(
    path(
        "api/explorer/synthesis",
        ExplorerSynthesisView.as_view(),
        name="explorer-synthesis",
    )
)
urlpatterns.append(
    path(
        "api/explorer/events",
        ExplorerEventsView.as_view(),
        name="explorer-events",
    )
)

if settings.ROOT_URLCONF == __name__:
    # set_language must live INSIDE i18n_patterns: Django's view calls
    # translate_url() with the REQUEST's active language, so the request has to
    # carry the language it is switching AWAY from. Wrapped, the Arches
    # switcher posts to /fr/i18n/setlang from French pages and to
    # /en/i18n/setlang from English ones.
    urlpatterns.append(path("i18n/", include("django.conf.urls.i18n")))

    if settings.SHOW_LANGUAGE_SWITCH is True:
        # Every URL under the wrap carries its language: /en/about/team,
        # /fr/about/team, and no bare twin. An unprefixed path 404s inside the
        # wrap; LocaleMiddleware then redirects it to the prefixed URL for the
        # language it negotiates — the django_language cookie first, then the
        # Accept-Language header, then LANGUAGE_CODE. A prefix already in the
        # path always wins, so a shared link keeps its language.
        #
        # That redirect is a 302 and must stay one: its target depends on the
        # request, which is why Django patches Vary: Accept-Language, Cookie
        # onto it. A 301 is cached by the browser for good, so a visitor who
        # once arrived with a French browser would keep landing on /fr/ after
        # switching the site to English — the request would never reach the
        # server again.
        #
        # ┌───────────────────────────────────────────────────────────────────┐
        # │ OPS / SECURITY — verify BEFORE deploying with French enabled.      │
        # │ Wrapping ALL routes means every Arches path resolves ONLY under a  │
        # │ language prefix: /en/admin/, /fr/admin/, /en/rdm/, /fr/graph/ …    │
        # │ Django auth is INTACT (these still 302 to the login), so this is   │
        # │ NOT an app-level bypass. BUT if the edge (nginx / WAF / reverse    │
        # │ proxy) restricts admin or internal tooling by PATH PREFIX          │
        # │ — e.g. `location /admin/ { allow 10.0.0.0/8; deny all; }` —        │
        # │ that rule now matches NOTHING and guards nothing.                  │
        # │ Action: make the edge ACLs match the language prefix, e.g.         │
        # │   location ~ ^/(en|fr)/admin/  { … }                               │
        # │ (regex, or duplicate the location blocks). Tracked as GH issue.    │
        # └───────────────────────────────────────────────────────────────────┘
        # The xyReading documents are JSON-LD ids and live unprefixed below the
        # boundary; a language-prefixed request is sent there for good. Added
        # only when the wrap exists: unwrapped, these paths would be the
        # documents' own.
        for _suffix, _target, _name in [
            ("1.jsonld", "iiif-xy-reading-context", "iiif-xy-reading-context-prefixed"),
            ("1", "iiif-xy-reading-doc", "iiif-xy-reading-doc-prefixed"),
            (
                "1/schema.json",
                "iiif-xy-reading-schema",
                "iiif-xy-reading-schema-prefixed",
            ),
        ]:
            urlpatterns.append(
                path(
                    f"iiif/context/xy-reading/{_suffix}",
                    RedirectView.as_view(
                        pattern_name=_target, permanent=True, query_string=True
                    ),
                    name=_name,
                )
            )
        urlpatterns = i18n_patterns(*urlpatterns, prefix_default_language=True)

# ============================================================================
# LANGUAGE BOUNDARY — everything appended BELOW this line sits OUTSIDE
# i18n_patterns and is therefore language-NEUTRAL: one URL, no /en/ or /fr/
# twin. Correct for machine endpoints: Biblissima proxy, IIIF, robots.txt,
# sitemap.xml. Anything a HUMAN reads in a language (pages, or APIs whose
# payload is localised like model-graph) must be registered ABOVE the wrap.
# LocaleMiddleware turns a 404 on a bare path into a redirect to /<lang><path>
# when that path resolves; a bare route whose /<lang> twin exists (Arches'
# ``plugins``) answers its 404 through ProjectLocaleMiddleware, with the
# ``language_neutral`` mark of its response.
# ============================================================================

### Manuspectrum URL - Biblissima proxy

urlpatterns.append(
    path(
        "api/biblissima/suggest",
        BiblissimaSuggestView.as_view(),
        name="biblissima-suggest",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/entity/<str:qid>",
        BiblissimaEntityView.as_view(),
        name="biblissima-entity",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/search",
        BiblissimaSearchView.as_view(),
        name="biblissima-search",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/search-manuscripts",
        BiblissimaSearchManuscriptsView.as_view(),
        name="biblissima-search-manuscripts",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/check-duplicates",
        BiblissimaCheckDuplicatesView.as_view(),
        name="biblissima-check-duplicates",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/manuscript-illuminations",
        BiblissimaManuscriptIlluminationsView.as_view(),
        name="biblissima-manuscript-illuminations",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/illumination/<str:ifdata_hash>",
        BiblissimaIlluminationDetailView.as_view(),
        name="biblissima-illumination-detail",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/create-resource",
        BiblissimaCreateResourceView.as_view(),
        name="biblissima-create-resource",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/create-all",
        BiblissimaCreateAllView.as_view(),
        name="biblissima-create-all",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/add-alt-name",
        BiblissimaAddAltNameView.as_view(),
        name="biblissima-add-alt-name",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/stats",
        BiblissimaStatsView.as_view(),
        name="biblissima-stats",
    )
)
urlpatterns.append(
    path(
        "api/biblissima/link-to-project",
        BiblissimaLinkToProjectView.as_view(),
        name="biblissima-link-to-project",
    )
)

### Manuspectrum URL - Site announcement
###
### Language-neutral: the payload carries every language, and nginx serves the
### last snapshot of it while Django cannot answer.
urlpatterns.append(
    path("api/site-notice", SiteNoticeView.as_view(), name="site-notice")
)

### Manuspectrum URL - Spectrum preview
###
### Language-neutral: the payload is a pair of number arrays, and the browser
### caches one answer per file for a day whatever page asks for it.
urlpatterns.append(
    re_path(
        r"^api/spectrum-preview/(?P<file_id>%s)$" % settings.UUID_REGEX,
        SpectrumPreviewView.as_view(),
        name="api-spectrum-preview",
    )
)

### Explorer products of a scope (manifest, series CSV, data package).
###
### Language-neutral: a IIIF client dereferences the manifest and a browser
### downloads the files; the language is the `lang` query parameter.
urlpatterns.append(
    path(
        "iiif/v3/explorer-manifest",
        ExplorerManifestView.as_view(),
        name="iiif-v3-explorer-manifest",
    )
)
urlpatterns.append(
    path(
        "api/explorer/series.csv",
        ExplorerSeriesView.as_view(),
        name="explorer-series-csv",
    )
)
urlpatterns.append(
    path("api/explorer/export", ExplorerExportView.as_view(), name="explorer-export")
)
urlpatterns.append(
    path(
        "api/explorer/events.csv",
        ExplorerEventsCsvView.as_view(),
        name="explorer-events-csv",
    )
)
urlpatterns.append(
    path(
        "api/explorer/events.geojson",
        ExplorerEventsGeoJsonView.as_view(),
        name="explorer-events-geojson",
    )
)

### Manuspectrum URL - IIIF Annotations
###
### v3 = Presentation 3 / Web Annotation, v2 = Presentation 2.1 / Open
### Annotation; ``page-<n>`` is the canvas position in the Document's manifest.
### ``characterization-collection`` is the identified-materials layer.
for version, collection, page, annotation, materials, materials_page in (
    (
        3,
        CollectionView,
        PageView,
        AnnotationView,
        CharacterizationCollectionView,
        CharacterizationPageView,
    ),
    (
        2,
        CollectionViewV2,
        PageViewV2,
        AnnotationViewV2,
        CharacterizationCollectionViewV2,
        CharacterizationPageViewV2,
    ),
):
    urlpatterns += [
        path(
            f"iiif/v{version}/annotation-collection/<uuid:resource_id>",
            collection.as_view(),
            name=f"iiif-v{version}-annotation-collection",
        ),
        path(
            f"iiif/v{version}/annotation/<uuid:resource_id>",
            annotation.as_view(),
            name=f"iiif-v{version}-annotation",
        ),
        path(
            f"iiif/v{version}/annotation/<uuid:resource_id>/<uuid:feature_id>",
            annotation.as_view(),
            name=f"iiif-v{version}-annotation-zone",
        ),
        path(
            f"iiif/v{version}/annotation-collection/<uuid:resource_id>"
            "/page-<int:page_num>",
            page.as_view(),
            name=f"iiif-v{version}-annotation-page",
        ),
        path(
            f"iiif/v{version}/characterization-collection/<uuid:resource_id>",
            materials.as_view(),
            name=f"iiif-v{version}-characterization-collection",
        ),
        path(
            f"iiif/v{version}/characterization-collection/<uuid:resource_id>"
            "/page-<int:page_num>",
            materials_page.as_view(),
            name=f"iiif-v{version}-characterization-page",
        ),
    ]

### IIIF Content State 1.0 of one analysis or identified-material zone.
urlpatterns.append(
    path(
        "iiif/v3/content-state/<uuid:resource_id>/<uuid:feature_id>",
        ContentStateView.as_view(),
        name="iiif-v3-content-state",
    )
)

### The manifest of a Document or Component (Presentation 3).
urlpatterns.append(
    path(
        "iiif/v3/manifest/<uuid:resource_id>",
        DocumentManifestView.as_view(),
        name="iiif-v3-manifest",
    )
)
urlpatterns.append(
    path(
        "iiif/v2/manifest/<uuid:resource_id>",
        DocumentManifestViewV2.as_view(),
        name="iiif-v2-manifest",
    )
)

### Manifests stored in Arches (imaging manifests, Document facsimiles), as
### the IIIF output names them.
urlpatterns.append(
    path(
        "iiif/manifest/<uuid:globalid>",
        StoredManifestView.as_view(),
        name="iiif-manifest",
    )
)

### The bare path a manifest tile stores (``/manifest/<uuid>``) leads to it.
### Arches' own ``manifest`` route stays under ``/en|fr/``.
urlpatterns.append(
    path(
        "manifest/<uuid:globalid>",
        LegacyManifestView.as_view(),
        name="manifest-legacy",
    )
)

### IIIF data and the xyReading extension.
###
### ``data/<file>/raw`` serves a stored file, ``data/<file>/series.csv`` its
### clean CSV; ``context/xy-reading/1`` documents the extension, its JSON-LD
### context and its JSON Schema.
urlpatterns += [
    path("iiif/data/<uuid:file_id>/raw", RawDataView.as_view(), name="iiif-data-raw"),
    path(
        "iiif/data/<uuid:file_id>/series.csv",
        SeriesDataView.as_view(),
        name="iiif-data-series",
    ),
    path(
        "iiif/context/xy-reading/1.jsonld",
        XYReadingContextView.as_view(),
        name="iiif-xy-reading-context",
    ),
    path(
        "iiif/context/xy-reading/1",
        XYReadingDocView.as_view(),
        name="iiif-xy-reading-doc",
    ),
    path(
        "iiif/context/xy-reading/1/schema.json",
        XYReadingSchemaView.as_view(),
        name="iiif-xy-reading-schema",
    ),
]

### IIIF Auth 1.0 and 2.0.
###
### ``auth/login`` is the Auth 1.0 login service and the Auth 2.0 access
### service; ``auth/1/token`` and ``auth/2/token`` the token services;
### ``auth/2/probe/<file>`` the Auth 2.0 probe of a stored file;
### ``auth/logout`` the logout service of both.
urlpatterns += [
    path("iiif/auth/login", IIIFLoginView.as_view(), name="iiif-auth-login"),
    path("iiif/auth/1/token", IIIFTokenView.as_view(), name="iiif-auth-token-1"),
    path("iiif/auth/2/token", IIIFTokenViewV2.as_view(), name="iiif-auth-token-2"),
    path(
        "iiif/auth/2/probe/<uuid:file_id>",
        IIIFProbeView.as_view(),
        name="iiif-auth-probe",
    ),
    path("iiif/auth/logout", IIIFLogoutView.as_view(), name="iiif-auth-logout"),
]

### Renderer metadata and XY renderer configuration.
###
### Language-neutral: nothing here is cached, and the only translated strings
### are error messages, which LocaleMiddleware still resolves from the cookie
### or the Accept-Language header on an unprefixed path. Above the wrap these
### take POST and DELETE, and a bare write would be answered with a redirect
### that a browser replays as a GET — a silent no-op instead of a 403.
### Localised payloads that ARE cached, like model-graph, stay above the wrap
### so the language keys the cache.
urlpatterns += [
    re_path(
        r"^renderer/(?P<renderer_id>[^\/]+)", RendererView.as_view(), name="renderer"
    ),
    # A UUID converter, not a catch-all segment. The two protections on a
    # seeded preset are decided by comparing the captured value against
    # canonical ids, while the row it names is resolved by a UUIDField that
    # also accepts uppercase, hyphen-free, braced and urn:-prefixed spellings.
    # A permissive pattern let those two disagree, and "7A1C…" skipped the
    # guard while deleting the row it protects. Django's converter admits the
    # canonical form only; anything else is a 404 before the view is reached.
    # The frontend only ever echoes server-returned ids, so no client changes.
    path(
        "renderer_config/<uuid:renderer_config_id>",
        RendererConfigView.as_view(),
        name="renderer_config",
    ),
    # Anchored: without the ``$`` this pattern also swallowed every id the
    # converter above rejects, so a malformed one fell through to the create
    # branch and silently made a new configuration instead of failing.
    re_path(
        r"^renderer_config/$", RendererConfigView.as_view(), name="renderer_config"
    ),
]


### Public URIs of controlled-list items and lists (views/concept_uris.py).
### ``plugins/controlled-list-manager/item/<uuid>`` is the URI Arches stores for
### an item without an external one; ``<uuid>`` is the SKOS namespace form.
### The bare ``plugins/`` path does not match Arches' ``plugins`` route, which
### lives under ``/en|fr/`` only. The item route takes any tail: the view's own
### bodyless 404 (not the generic one) relies on ``ProjectLocaleMiddleware``.
urlpatterns += [
    path(
        BACK_OFFICE_ITEM.lstrip("/") + "<path:item_id>",
        ControlledListItemView.as_view(),
        name="concept-uri-item",
    ),
    path("<uuid:concept_id>", SkosConceptView.as_view(), name="concept-uri"),
]


### SEO — robots.txt & sitemap.xml

sitemaps = {
    "static": StaticSitemap,
    "documents": DocumentSitemap,
}

urlpatterns.append(
    path(
        "robots.txt",
        TemplateView.as_view(template_name="robots.txt", content_type="text/plain"),
        name="robots",
    )
)
urlpatterns.append(
    path(
        "sitemap.xml",
        sitemap,
        {"sitemaps": sitemaps},
        name="django.contrib.sitemaps.views.sitemap",
    )
)
urlpatterns.append(path("healthz", HealthzView.as_view(), name="healthz"))
urlpatterns.append(path("readyz", ReadyzView.as_view(), name="readyz"))
urlpatterns.append(path("metrics", MetricsView.as_view(), name="metrics"))
urlpatterns.append(path("api/csp-report", CspReportView.as_view(), name="csp-report"))

### Measurement files (batch workflow)

for _route, _view, _name in [
    ("runs", RunCreateView, "api-measurement-run-create"),
    ("runs/<uuid:run_id>", RunView, "api-measurement-run"),
    ("runs/<uuid:run_id>/files", RunFilesView, "api-measurement-files"),
    ("runs/<uuid:run_id>/stored", RunStoredView, "api-measurement-stored"),
    ("runs/<uuid:run_id>/remove", RunRemoveView, "api-measurement-remove"),
    ("runs/<uuid:run_id>/prepare", RunPrepareView, "api-measurement-prepare"),
    ("runs/<uuid:run_id>/write", RunWriteView, "api-measurement-write"),
    ("runs/<uuid:run_id>/retry", RunRetryView, "api-measurement-retry"),
    ("runs/<uuid:run_id>/stop", RunStopView, "api-measurement-stop"),
    ("runs/<uuid:run_id>/undo", RunBatchUndoView, "api-measurement-undo"),
    ("runs/<uuid:run_id>/items", RunItemsView, "api-measurement-items"),
    ("runs/<uuid:run_id>/causes", RunCausesView, "api-measurement-causes"),
    ("runs/<uuid:run_id>/analyses", RunAnalysesView, "api-measurement-analyses"),
    ("runs/<uuid:run_id>/decisions", RunDecisionsView, "api-measurement-decisions"),
    (
        "runs/<uuid:run_id>/decisions/undo",
        RunUndoView,
        "api-measurement-decisions-undo",
    ),
    (
        "runs/<uuid:run_id>/items/<uuid:item_id>/preview",
        RunPreviewView,
        "api-measurement-preview",
    ),
    ("codes", CodesView, "api-measurement-codes"),
    ("documents", DocumentsView, "api-measurement-documents"),
    (
        "documents/<uuid:document_id>/status",
        DocumentStatusView,
        "api-measurement-document-status",
    ),
]:
    urlpatterns.append(
        path(f"api/measurement-files/{_route}", _view.as_view(), name=_name)
    )

### Analyses batch (campaign workflow)

for _route, _view, _name in [
    ("runs", BatchCreateView, "api-analysis-run-create"),
    ("runs/<uuid:run_id>", BatchView, "api-analysis-run"),
    ("runs/<uuid:run_id>/options", BatchOptionsView, "api-analysis-options"),
    ("runs/<uuid:run_id>/files", BatchFilesView, "api-analysis-files"),
    (
        "runs/<uuid:run_id>/files/decisions",
        BatchFileDecisionsView,
        "api-analysis-file-decisions",
    ),
    (
        "runs/<uuid:run_id>/files/<uuid:item_id>/preview",
        BatchFilePreviewView,
        "api-analysis-file-preview",
    ),
    (
        "runs/<uuid:run_id>/files/<uuid:item_id>/image",
        BatchImageView,
        "api-analysis-image",
    ),
    ("runs/<uuid:run_id>/prepare", BatchPrepareView, "api-analysis-prepare"),
    ("runs/<uuid:run_id>/rows", BatchRowsView, "api-analysis-rows"),
    ("runs/<uuid:run_id>/rows/<uuid:row_id>", BatchRowView, "api-analysis-row"),
    ("runs/<uuid:run_id>/pages", BatchPagesView, "api-analysis-pages"),
    (
        "runs/<uuid:run_id>/document-manifest",
        BatchDocumentManifestView,
        "api-analysis-document-manifest",
    ),
    (
        "documents/<uuid:document_id>/image",
        BatchDocumentImageView,
        "api-analysis-document-image",
    ),
    (
        "runs/<uuid:run_id>/placements",
        BatchPlacementsView,
        "api-analysis-placements",
    ),
    ("runs/<uuid:run_id>/to-decide", BatchToDecideView, "api-analysis-to-decide"),
    ("runs/<uuid:run_id>/tables", BatchTablesView, "api-analysis-tables"),
    ("runs/<uuid:run_id>/targets", BatchTargetsView, "api-analysis-targets"),
    ("runs/<uuid:run_id>/decisions", BatchDecisionsView, "api-analysis-decisions"),
    ("runs/<uuid:run_id>/plan", BatchPlanView, "api-analysis-plan"),
    ("runs/<uuid:run_id>/write", BatchWriteView, "api-analysis-write"),
    ("runs/<uuid:run_id>/stop", BatchStopView, "api-analysis-stop"),
    ("runs/<uuid:run_id>/retry", BatchRetryView, "api-analysis-retry"),
    ("runs/<uuid:run_id>/undo", BatchUndoView, "api-analysis-undo"),
    ("runs/<uuid:run_id>/publish", BatchPublishView, "api-analysis-publish"),
    ("runs/<uuid:run_id>/report", BatchReportView, "api-analysis-report"),
    ("runs/<uuid:run_id>/workbook", BatchWorkbookView, "api-analysis-workbook"),
    ("fields", BatchFieldsView, "api-analysis-fields"),
    ("techniques", TechniquesView, "api-analysis-techniques"),
    ("settings", BatchSettingsView, "api-analysis-settings"),
    ("settings/<str:kind>/<path:key>", BatchSettingView, "api-analysis-setting"),
]:
    urlpatterns.append(
        path(f"api/analysis-batches/{_route}", _view.as_view(), name=_name)
    )
