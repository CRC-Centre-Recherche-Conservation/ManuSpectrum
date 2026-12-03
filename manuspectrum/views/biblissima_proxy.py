"""Biblissima connector: HTTP proxy + Arches write path.

Shared module — not workflow-specific. Any feature that needs Biblissima
data (imports, enrichments, search suggestions, future connectors…) should
go through the views here rather than calling the portal / Wikibase / IIIF
endpoints directly, so that concurrency limits, caching, and user-agent /
language headers stay consistent for the whole server.

Two surface areas:

- **Read-only proxy views** (``BiblissimaSuggestView``, ``BiblissimaEntityView``,
  ``BiblissimaSearchView``, ``BiblissimaSearchManuscriptsView``,
  ``BiblissimaManuscriptIlluminationsView``, ``BiblissimaIlluminationDetailView``,
  …) — HTTP facades over the Biblissima portal, Wikibase, and IIIF manifests.
  Never write to the Arches DB. Safe to call from any frontend or service.

- **Write path** (``BiblissimaCreateResourceView``, ``BiblissimaAddAltNameView``)
  — create or annotate Arches resources from Biblissima-derived data. The
  ``Import Biblissima`` workflow plugin is the primary consumer today,
  but the endpoints are generic: they take a ``resourceType`` + payload
  and don't assume a specific UI flow.

Outbound HTTP goes through ``_bib_request()``, which holds a slot of a
concurrency semaphore that is per worker process: a request that waits longer
than ``BIBLISSIMA_SLOT_TIMEOUT`` for a slot gets ``BiblissimaBusy``, answered
503.

- The suggest view uses the no-retry ``_get_besteffort_session()`` through
  the guarded fetch, under its own whole-request deadline
  (``BIBLISSIMA_SUGGEST_DEADLINE``).
- The entity, search, manuscript-search, manuscript-illuminations and
  illumination views run their upstream calls under one request budget
  (``_upstream_budget(VIEW_DEADLINE)``): no retry, a connect within
  ``BIBLISSIMA_IIIF_CONNECT_TIMEOUT``, a Biblissima host found unreachable or
  answering 403, 429 or 503 is not called again in the same request, and no
  call starts after the ``BIBLISSIMA_VIEW_DEADLINE`` backstop. An answer built while a call failed
  says ``"partial": true`` and is not stored by ``cache_page``
  (``_budgeted_answer``); when nothing usable came back, the view answers the
  failure.
- The write path and the management commands keep the retry policy of
  ``_build_biblissima_session()`` (the shared ``_get_biblissima_session()``
  or a session of their own), which does not honour ``Retry-After``.

Sessions force ``Accept-Language: fr`` so that scraped portal field labels
(``Type :``, ``Lieu de fabrication :``, …) always match our French field map
regardless of the end-user's browser locale.

## Attention points for devs

- **HTML parsing**: use ``lxml.html`` + XPath (see
  ``BiblissimaIlluminationDetailView``). Regex is only used for URL-level
  string transformations on already-extracted values, never to find
  content inside HTML.
- **Caching**: the entity and manuscript-search views are wrapped with
  ``@cache_page(1800)``, the manuscript-illuminations and illumination views
  with ``@cache_page(3600)``; the descriptor search view has no page cache and
  memoises only the parsed IIIF manifest. Code changes to any parser are
  **invisible** until the cache expires or is flushed::

      redis-cli --scan --pattern "*biblissima*" | xargs -r redis-cli DEL
      redis-cli --scan --pattern "*views.decorators.cache*" | xargs -r redis-cli DEL

- **Type resolution**: ``_resolve_biblissima_type`` returns
  ``(valueid, is_fallback)``. ``is_fallback=True`` only when **no** input
  term matched the mapping at all — an explicit ``"Enluminure"`` matches
  and returns ``is_fallback=False`` even though it happens to share the
  same valueid as the generic default. Callers that want to flag items
  needing user review must check the flag, not compare valueids.
"""

import contextvars
import logging
import re
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from html import unescape
from urllib.parse import urlencode, urlsplit

import requests
from lxml import html as lxml_html
from requests.adapters import HTTPAdapter
from urllib3.exceptions import MaxRetryError, ReadTimeoutError
from urllib3.util.retry import Retry
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.utils.cache import patch_cache_control
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views import View
from django.views.decorators.cache import cache_control, cache_page, never_cache

from arches.app.models.models import ResourceInstance
from arches.app.models.models import TileModel
from arches.app.models.tile import Tile
from arches.extensions.controlled_lists.models import ListItem
from arches.app.utils import permission_backend
from arches.app.utils.decorators import group_required

from manuspectrum.accounts.workflows import (
    WorkflowTransactionError,
    workflow_transaction,
)
from manuspectrum.iiif.frames import leaflet_round
from manuspectrum.iiif.units import (
    REFUSED,
    ImageInfo,
    assumed_unit,
    frame_assumed,
    frame_from_info,
    image_info,
    stamp_max_age,
    unit_of_frame,
    unit_of_info,
)
from manuspectrum.observability import metrics
from manuspectrum.utils.budget import (
    BudgetSpent,
    UpstreamBudget,
    budget_var,
    capped_timeout,
    upstream_budget,
)
from manuspectrum.utils.cache import get_or_build, stable_cache_key
from manuspectrum.utils.dates import (
    CENTURY_MAPPING,
    parse_century,
    parse_historical_date,
)
from manuspectrum.utils.http import (
    ResponseTooLargeError,
    UnsafeURLError,
    assert_url_is_safe,
    get_user_agent,
    safe_fetch,
)

logger = logging.getLogger(__name__)

# Mapping / graph / node-id constants live in a dedicated package so this
# file stays focused on request handling and tile creation logic. Star
# import is intentional — the names are referenced unprefixed throughout
# the module and across the tests.
from manuspectrum.constants.biblissima import *  # noqa: F401,F403,E402

# Runtime/network configuration is loaded from Django settings (tunable
# per environment via settings_local.py). Module-level aliases preserve
# the unprefixed names that the rest of the file (and the tests) already
# reference, so no call site has to read ``settings.BIBLISSIMA_*``.
from django.conf import settings  # noqa: E402

BIBLISSIMA_WIKIBASE = settings.BIBLISSIMA_WIKIBASE_URL
BIBLISSIMA_IIIF_MANIFEST = settings.BIBLISSIMA_IIIF_MANIFEST_URL
BIBLISSIMA_PORTAL = settings.BIBLISSIMA_PORTAL_URL
BIBLISSIMA_PORTAL_EN = settings.BIBLISSIMA_PORTAL_EN_URL
BIBLISSIMA_ENTITY_URI_BASE = settings.BIBLISSIMA_ENTITY_URI_BASE
REQUEST_TIMEOUT = settings.BIBLISSIMA_REQUEST_TIMEOUT
IIIF_REQUEST_TIMEOUT = settings.BIBLISSIMA_IIIF_REQUEST_TIMEOUT
IIIF_CONNECT_TIMEOUT = settings.BIBLISSIMA_IIIF_CONNECT_TIMEOUT
PORTAL_REQUEST_TIMEOUT = settings.BIBLISSIMA_PORTAL_REQUEST_TIMEOUT
_BIBLISSIMA_CONCURRENCY_LIMIT = settings.BIBLISSIMA_CONCURRENCY_LIMIT
_BIBLISSIMA_SLOT_TIMEOUT = settings.BIBLISSIMA_SLOT_TIMEOUT
SUGGEST_DEADLINE = settings.BIBLISSIMA_SUGGEST_DEADLINE
VIEW_DEADLINE = settings.BIBLISSIMA_VIEW_DEADLINE
_BIBLISSIMA_CACHE_TTL = settings.BIBLISSIMA_CACHE_TTL
_BIBLISSIMA_RAW_CACHE_TTL = settings.BIBLISSIMA_RAW_CACHE_TTL


def _build_biblissima_session(retry=None):
    """Requests session that retries transient upstream failures.

    The default policy retries a failed connect or read (twice at most) and a
    429, 502, 503 or 504 answer, three retries at most in all, sleeping 0, 3
    then 6 s before them. ``Retry-After`` is not honoured: urllib3 would sleep
    whatever the server asks while the worker and the concurrency slot are
    held.

    ``Accept-Language: fr`` is forced on every outbound request: the portal
    URLs themselves are already locked to ``/fr/`` paths, but this header
    ensures that any content negotiation (on Biblissima side or on an
    intermediate proxy / CDN) still serves us the French page — our
    scrape field map (``"Type :"``, ``"Lieu de fabrication :"``, …) only
    matches French labels. Whatever locale the end-user's browser runs in
    is irrelevant, only what *this server* sends to Biblissima counts.

    *retry* replaces the default policy: ``_NO_RETRY`` for the calls that must
    fail fast (see ``_get_besteffort_session``).
    """
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": get_user_agent(),
            "Accept-Language": "fr-FR,fr;q=0.9",
        }
    )
    if retry is None:
        retry = Retry(
            total=3,
            connect=2,
            read=2,
            status=3,
            backoff_factor=1.5,
            status_forcelist=(429, 502, 503, 504),
            allowed_methods=frozenset(["GET", "HEAD"]),
            respect_retry_after_header=False,
            raise_on_status=False,
        )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


_NO_RETRY = Retry(
    total=0,
    connect=0,
    read=0,
    redirect=0,
    status=0,
    backoff_factor=0,
    raise_on_status=False,
)
"""Retry policy of the calls that must fail fast: one attempt, no sleep."""

# The no-retry session serves the calls that must fail fast: the optional
# best-effort IIIF fetches (canvas dimensions, thumbnail), the typeahead
# suggest path and every call made under a request budget (``_upstream_budget``).
# Paired with the short ``IIIF_CONNECT_TIMEOUT``, an unreachable host errors in
# seconds instead of holding a gunicorn worker and a concurrency slot through
# the retries of the shared session.
_besteffort_session = None
_besteffort_session_lock = threading.Lock()


def _get_besteffort_session():
    """Lazily build and cache the no-retry session (thread-safe). Callers never
    close it."""
    global _besteffort_session
    if _besteffort_session is None:
        with _besteffort_session_lock:
            if _besteffort_session is None:
                _besteffort_session = _build_biblissima_session(retry=_NO_RETRY)
    return _besteffort_session


_biblissima_session = None
_biblissima_session_lock = threading.Lock()


def _get_biblissima_session():
    """Lazily build and cache the process-wide session with the default retry
    policy (thread-safe). Callers never close it."""
    global _biblissima_session
    if _biblissima_session is None:
        with _biblissima_session_lock:
            if _biblissima_session is None:
                _biblissima_session = _build_biblissima_session()
    return _biblissima_session


# ---------------------------------------------------------------------------
# Concurrency control & monitoring for outbound Biblissima calls
# ---------------------------------------------------------------------------

# Bounds concurrent outbound calls to Biblissima per worker process: every
# gunicorn worker holds its own semaphore, so the upstream sees at most
# _BIBLISSIMA_CONCURRENCY_LIMIT × workers calls at once.
_biblissima_semaphore = threading.BoundedSemaphore(_BIBLISSIMA_CONCURRENCY_LIMIT)


class BiblissimaBusy(Exception):
    """No concurrency slot freed up within ``_BIBLISSIMA_SLOT_TIMEOUT``."""


BiblissimaBudgetSpent = BudgetSpent


class BiblissimaHostDown(Exception):
    """An earlier call of the same request found this Biblissima host unreachable."""


_BREAKER_STATUSES = frozenset((403, 429, 503))


_UpstreamBudget = UpstreamBudget
_upstream_budget_var = budget_var


class BiblissimaApiError(ValueError):
    """A Biblissima answer that is not the JSON object asked for.

    ``code`` is the MediaWiki API error code (``no-such-entity``,
    ``ratelimited`` …), ``None`` for a body that is not a JSON object.
    """

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def _record_failure(exc):
    """Record *exc* on the active request budget, if any, without tripping a host."""
    budget = _upstream_budget_var.get()
    if budget is not None:
        budget.record(exc)


def _upstream_budget(seconds):
    """Bound every Biblissima call made in this block, pool threads included.

    Calls never retry, connect within ``IIIF_CONNECT_TIMEOUT``, read within
    their own timeout, and neither waits past the backstop *seconds*. The first
    connection-level failure or 403/429/503 on a Biblissima host trips that host
    for the rest of the block (``BiblissimaHostDown``). The first failure of a
    call to a Biblissima host is kept on the yielded budget's ``error``: a
    connection failure, a status of 400 or more, a MediaWiki API error, or a
    body ``_bib_json`` refuses. A 404 of the portal host and third-party IIIF
    failures are not.
    """
    return upstream_budget(seconds)


def _default_session():
    """Session of a Biblissima call made without one: the no-retry session
    inside a request budget, the shared retrying session otherwise. Callers
    never close it."""
    if _upstream_budget_var.get() is not None:
        return _get_besteffort_session()
    return _get_biblissima_session()


_BIBLISSIMA_HOSTS = frozenset(
    urlsplit(url).hostname
    for url in (
        BIBLISSIMA_WIKIBASE,
        BIBLISSIMA_PORTAL,
        BIBLISSIMA_PORTAL_EN,
        BIBLISSIMA_IIIF_MANIFEST,
    )
)


_PORTAL_HOST = urlsplit(BIBLISSIMA_PORTAL).hostname


def _biblissima_host(url):
    """The host of *url* when it is a settings-pinned Biblissima host, else ``None``."""
    host = urlsplit(url).hostname
    return host if host in _BIBLISSIMA_HOSTS else None


_capped_timeout = capped_timeout


# Lightweight counters for observing upstream health via /api/biblissima/stats.
_biblissima_stats = {
    "requests_total": 0,
    "requests_in_flight": 0,
    "responses_429": 0,
    "responses_5xx": 0,
    "errors_total": 0,
    "slot_timeouts": 0,
    "cache_hits": 0,
    "cache_misses": 0,
}
_biblissima_stats_lock = threading.Lock()


_STAT_METRICS = {
    "slot_timeouts": lambda delta: metrics.BIBLISSIMA_SLOT_TIMEOUTS.inc(delta),
    "requests_in_flight": lambda delta: metrics.BIBLISSIMA_INFLIGHT.inc(delta),
    "cache_hits": lambda delta: metrics.BIBLISSIMA_CACHE.labels(outcome="hit").inc(
        delta
    ),
    "cache_misses": lambda delta: metrics.BIBLISSIMA_CACHE.labels(outcome="miss").inc(
        delta
    ),
}


def _incr_stat(key, delta=1):
    """Count *key* in the per-process stats of /api/biblissima/stats and in its Prometheus metric."""
    with _biblissima_stats_lock:
        _biblissima_stats[key] = _biblissima_stats.get(key, 0) + delta
    mirror = _STAT_METRICS.get(key)
    if mirror is not None:
        mirror(delta)


_ENDPOINT_HOSTS = (
    ("wikibase", urlsplit(BIBLISSIMA_WIKIBASE).hostname),
    ("portal", urlsplit(BIBLISSIMA_PORTAL).hostname),
    ("portal", urlsplit(BIBLISSIMA_PORTAL_EN).hostname),
    ("iiif", urlsplit(BIBLISSIMA_IIIF_MANIFEST).hostname),
)


def _endpoint_family(url):
    """The metric label of *url*'s host: wikibase, portal, iiif, or other (a third party)."""
    host = urlsplit(url).hostname
    for family, known in _ENDPOINT_HOSTS:
        if host == known:
            return family
    return "other"


def _status_outcome(status):
    if status < 400:
        return "ok"
    if status == 404:
        return "not_found"
    if status == 429:
        return "rate_limited"
    if status < 500:
        return "client_error"
    return "server_error"


def _record_upstream(endpoint, started, outcome):
    metrics.BIBLISSIMA_UPSTREAM_REQUESTS.labels(
        endpoint=endpoint, outcome=outcome
    ).inc()
    if outcome not in ("busy", "budget"):
        metrics.BIBLISSIMA_UPSTREAM_LATENCY.labels(endpoint=endpoint).observe(
            time.monotonic() - started
        )


@contextmanager
def _biblissima_slot(timeout=None):
    """Hold one concurrency slot for an outbound Biblissima call.

    Waits at most *timeout* seconds (``_BIBLISSIMA_SLOT_TIMEOUT`` when None),
    then raises ``BiblissimaBusy``. Once acquired, the slot is released on
    every exit.
    """
    wait = _BIBLISSIMA_SLOT_TIMEOUT if timeout is None else timeout
    if not _biblissima_semaphore.acquire(timeout=wait):
        _incr_stat("slot_timeouts", 1)
        raise BiblissimaBusy()
    try:
        _incr_stat("requests_in_flight", 1)
        yield
    finally:
        try:
            _incr_stat("requests_in_flight", -1)
        finally:
            _biblissima_semaphore.release()


def _bib_request(
    session, url, *, guarded=False, slot_timeout=None, deadline=None, **kwargs
):
    """GET *url* on *session* while holding a concurrency slot, and count it.

    Only the final response that reaches the caller is counted: retries are the
    session's policy, run inside its adapter and are invisible here.

    ``guarded=True`` sends the call through ``utils.http.safe_fetch`` instead:
    required whenever the URL is a third party's rather than one of the
    settings-pinned Biblissima hosts, because only that path re-checks the SSRF
    guard on each redirect hop and caps the body it reads. Its per-host
    throttle is off here — a slot of the concurrency semaphore is already held
    for the whole call, and sleeping inside one would serialise the enrichment
    pool behind a single provider.

    ``slot_timeout`` bounds the wait for a concurrency slot
    (``_BIBLISSIMA_SLOT_TIMEOUT`` when None). ``deadline``, a
    ``time.monotonic()`` instant, also caps that wait when no ``slot_timeout``
    is given; once the slot is held it caps the connect and read timeouts of
    the caller's ``timeout`` (``REQUEST_TIMEOUT`` when none is given) by the
    seconds left, and raises ``BiblissimaBudgetSpent`` when none are left. The
    read timeout applies to each read of the body, not to the whole of it.

    Inside a request budget (``_upstream_budget``) the budget's deadline
    applies when no ``deadline`` is given, the connect is also capped by
    ``IIIF_CONNECT_TIMEOUT``, a Biblissima host found down earlier in the
    request raises ``BiblissimaHostDown`` without being called, and failures
    are recorded on the budget.

    Each call is counted with its endpoint family and outcome, and timed when
    it reached the network.
    """
    endpoint, started = _endpoint_family(url), time.monotonic()
    budget = _upstream_budget_var.get()
    host = _biblissima_host(url) if budget is not None else None
    if host is not None and host in budget.down:
        raise BiblissimaHostDown(host)
    if deadline is None and budget is not None:
        deadline = budget.deadline
    if deadline is not None and slot_timeout is None:
        slot_timeout = max(
            0, min(deadline - time.monotonic(), _BIBLISSIMA_SLOT_TIMEOUT)
        )
    try:
        with _biblissima_slot(slot_timeout):
            if deadline is not None:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise BiblissimaBudgetSpent()
                kwargs["timeout"] = _capped_timeout(
                    kwargs.get("timeout", REQUEST_TIMEOUT),
                    left,
                    connect_cap=IIIF_CONNECT_TIMEOUT if budget is not None else None,
                )
            _incr_stat("requests_total", 1)
            try:
                if guarded:
                    resp = safe_fetch(
                        url,
                        session=session,
                        throttle=False,
                        purpose="biblissima",
                        **kwargs,
                    )
                else:
                    resp = session.get(url, **kwargs)
            except Exception:
                _incr_stat("errors_total", 1)
                raise
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
        _record_upstream(endpoint, started, "timeout" if _is_timeout(exc) else "error")
        if host is not None:
            budget.record(exc, host)
        raise
    except Exception as exc:
        _record_upstream(
            endpoint,
            started,
            (
                "busy"
                if isinstance(exc, BiblissimaBusy)
                else "budget" if isinstance(exc, BudgetSpent) else "error"
            ),
        )
        if host is not None:
            budget.record(exc)
        raise
    status = resp.status_code
    _record_upstream(endpoint, started, _status_outcome(status))
    if status == 429:
        _incr_stat("responses_429", 1)
    elif 500 <= status < 600:
        _incr_stat("responses_5xx", 1)
    if host is not None:
        api_error = resp.headers.get("MediaWiki-API-Error")
        if status >= 400 and not (status == 404 and host == _PORTAL_HOST):
            budget.record(
                requests.exceptions.HTTPError(str(status), response=resp),
                host if status in _BREAKER_STATUSES else None,
            )
        elif api_error:
            budget.record(
                BiblissimaApiError(
                    f"Wikibase answered the API error {api_error}", code=api_error
                )
            )
    return resp


def _bib_json(resp):
    """The JSON object of a Biblissima answer read through ``_bib_request``.

    Raises ``BiblissimaApiError`` for a body that is not a JSON object or that
    reports a MediaWiki API error (``MediaWiki-API-Error`` header or ``error``
    key). Inside a request budget the failure is recorded on it without
    tripping the host; one the header names is already recorded by
    ``_bib_request``.
    """
    api_error = resp.headers.get("MediaWiki-API-Error")
    if api_error:
        raise BiblissimaApiError(
            f"Wikibase answered the API error {api_error}", code=api_error
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        error = BiblissimaApiError(
            f"Biblissima answered a body that is not JSON: {exc}"
        )
    else:
        if isinstance(payload, dict) and "error" not in payload:
            return payload
        body_error = payload.get("error") if isinstance(payload, dict) else None
        code = body_error.get("code") if isinstance(body_error, dict) else None
        error = BiblissimaApiError(f"Biblissima answered an error: {code}", code=code)
    _record_failure(error)
    raise error


def _annotation_targets_are_safe(canvas_url, manifest_url):
    """True when both URLs of an annotation may be fetched later.

    The ``canvas`` and ``manifest`` properties of a stored annotation are
    dereferenced by this server (thumbnail fetchers, IIIF annotation views) and
    by every viewer that opens the resource, so a scraped value that names an
    internal address must not be written into a tile in the first place. Same
    guard as the fetch path, applied one step earlier.
    """
    for url in (canvas_url, manifest_url):
        try:
            assert_url_is_safe(url)
        except UnsafeURLError as exc:
            logger.warning("Skipping annotation with unusable target %s: %s", url, exc)
            return False
    return True


def _is_timeout(exc):
    """Whether *exc* is a timeout, a read timeout reported as a connection error included.

    With the project's sessions ``requests`` reports a read timeout as a
    ``ConnectionError``: wrapping urllib3's ``ReadTimeoutError`` during the
    body download, or a ``MaxRetryError`` whose reason it is before the
    headers (the retries of ``_NO_RETRY`` are exhausted at once).
    """
    if isinstance(exc, (requests.exceptions.Timeout, BiblissimaBudgetSpent)):
        return True
    if not isinstance(exc, requests.exceptions.ConnectionError):
        return False
    return any(
        isinstance(arg, ReadTimeoutError)
        or (isinstance(arg, MaxRetryError) and isinstance(arg.reason, ReadTimeoutError))
        for arg in exc.args
    )


def _biblissima_upstream_error(exc, context):
    """Map an outbound-call exception to a JSON error response with a user-facing message."""
    if isinstance(exc, BiblissimaBusy):
        logger.warning("%s: no Biblissima slot free", context)
        response = JsonResponse(
            {
                "error": "busy",
                "message": _(
                    "Too many Biblissima requests are in progress. Please try again in a moment."
                ),
            },
            status=503,
        )
        response["Retry-After"] = str(_BIBLISSIMA_SLOT_TIMEOUT)
        return response
    if _is_timeout(exc):
        logger.warning("%s timed out", context)
        return JsonResponse(
            {
                "error": "timeout",
                "message": _(
                    "The Biblissima portal did not respond in time. Please try again in a moment."
                ),
            },
            status=504,
        )
    if isinstance(exc, (requests.exceptions.ConnectionError, BiblissimaHostDown)):
        logger.warning("%s connection error", context)
        return JsonResponse(
            {
                "error": "connection_error",
                "message": _(
                    "Unable to reach the Biblissima portal. Check your connection and try again."
                ),
            },
            status=502,
        )
    if isinstance(exc, requests.exceptions.HTTPError):
        status = exc.response.status_code if exc.response is not None else 502
        logger.warning("%s HTTP error %s", context, status)
        return JsonResponse(
            {
                "error": "upstream_error",
                "status": status,
                "message": _(
                    "The Biblissima portal returned an error (%(status)s). Please try again in a moment."
                )
                % {"status": status},
            },
            status=502,
        )
    if isinstance(exc, BiblissimaApiError):
        logger.warning("%s answered %s", context, exc)
        return JsonResponse(
            {
                "error": "invalid_response",
                "code": exc.code,
                "message": _("Invalid response from the Biblissima portal."),
            },
            status=502,
        )
    if isinstance(exc, ValueError):
        logger.exception("%s returned invalid JSON", context)
        return JsonResponse(
            {
                "error": "invalid_response",
                "message": _("Invalid response from the Biblissima portal."),
            },
            status=502,
        )
    logger.exception("%s failed", context)
    return JsonResponse(
        {
            "error": "unknown_error",
            "message": _("Unknown error while querying Biblissima."),
        },
        status=502,
    )


def _budgeted_answer(payload, budget):
    """JSON answer of a view run under a request budget.

    ``partial`` says whether a Biblissima call failed while it was built; a
    partial answer is marked private with ``max-age=0``, which ``cache_page``
    never stores, so the next request retries the lookups that failed.
    """
    payload["partial"] = budget.error is not None
    response = JsonResponse(payload)
    if payload["partial"]:
        patch_cache_control(response, private=True, max_age=0)
    return response


def _parse_html_fragment(text):
    """Parse an HTML fragment with lxml, tolerant of mixed text/markup.

    ``fragment_fromstring(create_parent=...)`` accepts text-only input,
    multiple top-level tags, and ill-formed-but-real HTML — all things a
    bare ``fromstring`` rejects. Returns ``None`` if parsing fails.
    """
    try:
        return lxml_html.fragment_fromstring(text, create_parent="div")
    except Exception:
        return None


def _strip_html(text):
    """Remove HTML tags and unescape entities from a (possibly HTML) value.

    Uses lxml on actual fragments so attributes containing ``>`` or other
    HTML-y content don't break the strip. Lists are processed recursively.
    """
    if not text:
        return text
    if isinstance(text, list):
        return [_strip_html(t) for t in text]
    s = str(text)
    if "<" not in s:
        return unescape(s)
    frag = _parse_html_fragment(s)
    if frag is None:
        return unescape(s)
    return " ".join(frag.text_content().split())


def _extract_ark(html_value):
    """Extract ARK identifier from an HTML link."""
    if not html_value:
        return None
    text = html_value if isinstance(html_value, str) else str(html_value)
    match = _ARK_RE.search(text)
    return f"ark:/43093/{match.group(1)}" if match else None


def _extract_href(html_value):
    """Extract the first href URL from an HTML fragment."""
    if not html_value:
        return None
    s = html_value if isinstance(html_value, str) else str(html_value)
    if "href" not in s:
        return None
    frag = _parse_html_fragment(s)
    if frag is None:
        return None
    for a in frag.iter("a"):
        href = a.get("href")
        if href:
            return href
    return None


def _extract_entity_props(qid, raw_entity):
    """Extract relevant properties from a raw Wikibase entity dict."""
    claims = raw_entity.get("claims", {})

    def _get_string(prop):
        claim_list = claims.get(prop, [])
        if claim_list:
            val = claim_list[0].get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(val, str):
                return val
        return None

    def _get_entity_id(prop):
        claim_list = claims.get(prop, [])
        if claim_list:
            val = (
                claim_list[0].get("mainsnak", {}).get("datavalue", {}).get("value", {})
            )
            if isinstance(val, dict):
                return val.get("id")
        return None

    labels = raw_entity.get("labels", {})
    label = labels.get("fr", {}).get("value") or labels.get("en", {}).get("value") or ""
    descriptions = raw_entity.get("descriptions", {})
    description = (
        descriptions.get("fr", {}).get("value")
        or descriptions.get("en", {}).get("value")
        or ""
    )

    return {
        "biblissimaQid": qid,
        "label": label,
        "description": description,
        "portalHash": _get_string(P129),
        "manifestUrl": _get_string(P196),
        "digitizationUrl": _get_string(P197),
        "shelfmark": _get_string(P195),
        "collection": _get_entity_id(P194),
        "author": _get_entity_id(P354),
        "mandragoreId": _get_string(P270),
        "aemId": _get_string(P198),
        # P2 = "nature de l'élément" (manuscrit / imprimé / etc.). The QID is
        # extracted here; the human-readable label is filled in later by
        # _enrich_canvases (batch fetch) or by BiblissimaEntityView (single
        # synchronous fetch). Left as None at this stage so callers know the
        # field needs resolution before being used as a mapping key.
        "documentNatureQid": _get_entity_id(P2),
        "documentNatureLabel": None,
    }


def _get_wikibase_entity(qid, session=None):
    """Fetch a single Wikibase entity and extract relevant properties.

    Cached for ``BIBLISSIMA_CACHE_TTL`` by QID; a miss is fetched by one
    worker while concurrent callers wait for its result. ``None`` when the fetch
    fails or Wikibase answers the entity missing; ``None`` is never cached.
    """
    cache_key = _BIBLISSIMA_ENTITY_CACHE_KEY.format(qid=qid)
    cached = cache.get(cache_key)
    if cached is not None:
        _incr_stat("cache_hits", 1)
        return cached
    _incr_stat("cache_misses", 1)

    def fetch():
        try:
            resp = _bib_request(
                session or _default_session(),
                BIBLISSIMA_WIKIBASE,
                params={
                    "action": "wbgetentities",
                    "ids": qid,
                    "format": "json",
                    "languages": "fr|en",
                },
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            raw = _bib_json(resp).get("entities", {}).get(qid, {})
        except Exception:
            logger.warning("Failed to fetch Wikibase entity %s", qid)
            return None
        if not raw or "missing" in raw:
            return None
        return _extract_entity_props(qid, raw)

    return get_or_build(cache_key, fetch, _BIBLISSIMA_CACHE_TTL, lock_timeout=90)


def _batch_get_wikibase_entities(qids, session=None):
    """Fetch multiple Wikibase entities in a single API call (max 50 per batch).

    Entities already present in the Django cache are returned without hitting
    the network; only uncached QIDs are batched into ``wbgetentities`` calls.
    Freshly fetched entities are written back to the cache for 24h.
    """
    if not qids:
        return {}

    results = {}
    uncached = []
    for qid in qids:
        cached = cache.get(_BIBLISSIMA_ENTITY_CACHE_KEY.format(qid=qid))
        if cached is not None:
            results[qid] = cached
            _incr_stat("cache_hits", 1)
        else:
            uncached.append(qid)
            _incr_stat("cache_misses", 1)

    if not uncached:
        return results

    s = session or _default_session()
    # wbgetentities supports up to 50 IDs per call
    for i in range(0, len(uncached), 50):
        batch = uncached[i : i + 50]
        try:
            resp = _bib_request(
                s,
                BIBLISSIMA_WIKIBASE,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(batch),
                    "format": "json",
                    "languages": "fr|en",
                },
                timeout=REQUEST_TIMEOUT * 2,
            )
            resp.raise_for_status()
            entities = _bib_json(resp).get("entities", {})
            for qid in batch:
                raw = entities.get(qid, {})
                if raw and "missing" not in raw:
                    entity = _extract_entity_props(qid, raw)
                    if entity:
                        results[qid] = entity
                        cache.set(
                            _BIBLISSIMA_ENTITY_CACHE_KEY.format(qid=qid),
                            entity,
                            _BIBLISSIMA_CACHE_TTL,
                        )
        except Exception:
            logger.warning("Batch fetch failed for %s", batch)
    return results


def _fetch_wikibase_claims(qid, session=None):
    """Claims of one Wikibase entity, read through the guarded fetch.

    Returns ``{}`` for an entity Wikibase marks missing or that has no claims.
    Raises ``BiblissimaApiError`` for an answer ``_bib_json`` refuses or that
    carries no ``entities``, ``HTTPError`` for an error status, and what the
    fetch raises (``BiblissimaBusy``, ``UnsafeURLError``, ``requests`` errors).
    """
    query = urlencode(
        {"action": "wbgetentities", "ids": qid, "format": "json", "props": "claims"}
    )
    resp = _bib_request(
        session or _default_session(),
        f"{BIBLISSIMA_WIKIBASE}?{query}",
        guarded=True,
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    payload = _bib_json(resp)
    if not isinstance(payload.get("entities"), dict):
        error = BiblissimaApiError(f"Wikibase answered no entities for {qid}")
        _record_failure(error)
        raise error
    return payload["entities"].get(qid, {}).get("claims", {})


def _place_geo_from_claims(claims):
    """GeoNames id (P123) and coordinates (P276) found in a place's claims.

    Returns ``{"geonamesId", "latitude", "longitude"}``. Deprecated statements
    are skipped. The id is the first P123 value made of ASCII digits; the
    coordinates are the first P276 value on the Earth globe whose latitude and
    longitude are numbers (not booleans) within [-90, 90] and [-180, 180]. A
    value not found is ``None``.
    """
    geonames_id = None
    for claim in claims.get(P123, []):
        if claim.get("rank") == "deprecated":
            continue
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
            geonames_id = value.strip()
            break

    latitude = longitude = None
    for claim in claims.get(P276, []):
        if claim.get("rank") == "deprecated":
            continue
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if not isinstance(value, dict):
            continue
        lat, lon = value.get("latitude"), value.get("longitude")
        if (
            (value.get("globe") or _EARTH_GLOBE) == _EARTH_GLOBE
            and isinstance(lat, (int, float))
            and not isinstance(lat, bool)
            and isinstance(lon, (int, float))
            and not isinstance(lon, bool)
            and -90 <= lat <= 90
            and -180 <= lon <= 180
        ):
            latitude, longitude = float(lat), float(lon)
            break

    return {"geonamesId": geonames_id, "latitude": latitude, "longitude": longitude}


def _get_place_geo(place_qid, session=None):
    """GeoNames id and coordinates of a Wikibase place; see ``_place_geo_from_claims``.

    The result is cached for ``BIBLISSIMA_CACHE_TTL``. Returns ``None`` for a
    malformed QID or when the claims could not be fetched; that is not cached.
    """
    if not _QID_RE.fullmatch(place_qid or ""):
        return None
    cache_key = _BIBLISSIMA_PLACE_GEO_CACHE_KEY.format(qid=place_qid)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    try:
        claims = _fetch_wikibase_claims(place_qid, session=session)
    except Exception as exc:
        logger.warning("Claims of place %s could not be fetched: %s", place_qid, exc)
        return None

    result = _place_geo_from_claims(claims)
    cache.set(cache_key, result, _BIBLISSIMA_CACHE_TTL)
    return result


def _resolve_collection(collection_qid, session=None):
    """Resolve a Biblissima collection entity into owner + location data.

    Follows the chain: collection → P201 (localisation) → place, whose GeoNames
    id comes from ``_get_place_geo``; collection → P169 (partie de) → parent
    institution. Claims are read with ``_fetch_wikibase_claims``.
    Returns dict with ownerLabel, ownerQid, locationLabel, locationQid, geonamesId,
    parentInstitutionLabel, parentInstitutionQid.
    """
    if not collection_qid:
        return {}

    coll = _get_wikibase_entity(collection_qid, session=session)
    if not coll:
        return {}

    result = {
        "ownerLabel": coll.get("label", ""),
        "ownerQid": collection_qid,
    }

    try:
        coll_claims = _fetch_wikibase_claims(collection_qid, session=session)
    except Exception:
        logger.warning("Failed to fetch collection claims for %s", collection_qid)
        return result

    # P201 = localisation (place)
    loc_claims = coll_claims.get(P201, [])
    if loc_claims:
        loc_qid = (
            loc_claims[0]
            .get("mainsnak", {})
            .get("datavalue", {})
            .get("value", {})
            .get("id")
        )
        if loc_qid:
            loc_entity = _get_wikibase_entity(loc_qid, session=session)
            if loc_entity:
                result["locationLabel"] = loc_entity.get("label", "")
                result["locationQid"] = loc_qid
                geo = _get_place_geo(loc_qid, session=session)
                if geo and geo["geonamesId"]:
                    result["geonamesId"] = geo["geonamesId"]

    # P169 = partie de (parent institution) — for the top-level owner
    parent_claims = coll_claims.get(P169, [])
    if parent_claims:
        parent_qid = (
            parent_claims[0]
            .get("mainsnak", {})
            .get("datavalue", {})
            .get("value", {})
            .get("id")
        )
        if parent_qid:
            parent_entity = _get_wikibase_entity(parent_qid, session=session)
            if parent_entity:
                result["parentInstitutionLabel"] = parent_entity.get("label", "")
                result["parentInstitutionQid"] = parent_qid

    return result


def _parse_iiif_canvases(manifest_json):
    """Parse IIIF v2 manifest and extract canvas data."""
    results = []
    sequences = manifest_json.get("sequences", [])
    if not sequences:
        return results

    canvases = sequences[0].get("canvases", [])
    for canvas in canvases:
        metadata = {}
        for m in canvas.get("metadata", []):
            metadata[m.get("label", "")] = m.get("value")

        # Extract image service URL — ``service`` may be a dict or a list
        # of dicts depending on the provider (Gallica returns a dict,
        # e-codices/DigiVatLib/Bodleian sometimes return a list).
        image_url = None
        images = canvas.get("images", [])
        if images:
            resource = images[0].get("resource") or {}
            service = resource.get("service") or {}
            if isinstance(service, list):
                service = service[0] if service else {}
            if isinstance(service, dict):
                image_url = service.get("@id") or ""

        # Extract thumbnail. Fall back to deriving one from the IIIF Image
        # API when the manifest doesn't ship a ``thumbnail`` field — true
        # for several non-Gallica providers.
        thumbnail = None
        thumb_obj = canvas.get("thumbnail")
        if isinstance(thumb_obj, dict):
            thumbnail = thumb_obj.get("@id")
        elif isinstance(thumb_obj, str):
            thumbnail = thumb_obj
        if not thumbnail and image_url:
            thumbnail = _iiif_thumbnail_from_service(image_url)

        # Extract ARK identifiers
        portal_link = metadata.get("Sur le portail Biblissima", "")
        item_ark = _extract_ark(portal_link)
        portal_url = _extract_href(portal_link)

        manuscript_link = metadata.get("Manuscrit", "")
        manuscript_ark = _extract_ark(manuscript_link)
        manuscript_label = _strip_html(manuscript_link)
        if isinstance(manuscript_label, str):
            manuscript_label = manuscript_label.strip()

        # Extract descriptors
        descriptors_raw = metadata.get("Descripteurs", [])
        if isinstance(descriptors_raw, str):
            descriptors_raw = [descriptors_raw]
        descriptors = [_strip_html(d) for d in descriptors_raw]

        # Location
        location_raw = metadata.get("Lieu de fabrication", "")
        if isinstance(location_raw, list):
            location = ", ".join(_strip_html(location_raw))
        else:
            location = _strip_html(location_raw)

        # Resolve Component type from descriptors / canvas label.
        # The first descriptor is usually the iconographic type (e.g.
        # "Miniature", "Lettrine ornée") — fall through to the label if
        # nothing matches, which will default to "Enluminure".
        canvas_label = _strip_html(canvas.get("label", "")) or ""
        first_desc = descriptors[0] if descriptors else ""
        type_concept_id, type_is_fallback = _resolve_biblissima_type(
            descriptor=first_desc, type_field=canvas_label
        )

        results.append(
            {
                "canvasId": canvas.get("@id", ""),
                "arkId": item_ark,
                "label": canvas_label,
                "thumbnail": thumbnail,
                "imageUrl": image_url,
                "manuscript": manuscript_label,
                "manuscriptArk": manuscript_ark,
                "folio": metadata.get("Feuillet / page", ""),
                "legend": _strip_html(metadata.get("Légende", "")),
                "date": metadata.get("Date", ""),
                "location": location,
                "descriptors": descriptors,
                "portalUrl": portal_url,
                "typeConceptId": type_concept_id,
                "typeLabel": _biblissima_type_label(type_concept_id),
                "typeIsFallback": type_is_fallback,
                # Derive ifdataHash from the portal ARK so that step 3
                # enrichment can fetch the individual page and fill in
                # the fields that only the portal scrape surfaces (text,
                # rubric, descriptors, mandragore, canvas dims…).
                "ifdataHash": (
                    re.search(r"(ifdata\w+)", item_ark or "").group(1)
                    if item_ark and "ifdata" in (item_ark or "")
                    else ""
                ),
                # Fields expected by the frontend template (populated during enrichment)
                "shelfmark": "",
                "collectionLabel": "",
                "manifestUrl": "",
                "authorLabel": "",
                "authorQid": "",
                "biblissimaQid": "",
                "mandragoreId": "",
                "digitizationUrl": "",
                "locationLabel": "",
                "locationQid": "",
                "geonamesId": "",
                "parentInstitutionLabel": "",
                "parentInstitutionQid": "",
            }
        )
    return results


def _label_from(lang_map, lang):
    """First non-empty value over the ``lang → en → fr`` fallback chain.

    ``lang_map`` is a wbgetentities ``labels``/``descriptions`` dict:
    ``{"fr": {"language": "fr", "value": "dragon"}, …}``.
    """
    for code in dict.fromkeys((lang, "en", "fr")):
        value = (lang_map or {}).get(code, {}).get("value")
        if value:
            return value
    return ""


# Every Biblissima identifier prefix, plus the iconographic descriptors that
# never appear in a client-supplied identifier.
_ANY_HASH_RE = re.compile(
    "(?:" + "|".join(("desc",) + BIBLISSIMA_HASH_PREFIXES) + r")[0-9a-f]{40}"
)


def _suggest_result(qid, item, entity, lang):
    """Assemble one /api/biblissima/suggest payload entry.

    ``item`` is a wbsearchentities hit (None on the fulltext path);
    ``entity`` the matching wbgetentities entity (None when no batch ran,
    e.g. prefix path without type filter — enriched fields stay null).
    """
    labels = (entity or {}).get("labels", {})
    label = (item or {}).get("label") or _label_from(labels, lang)
    description = (item or {}).get("description") or _label_from(
        (entity or {}).get("descriptions", {}), lang
    )
    portal_url = None
    for claim in (entity or {}).get("claims", {}).get(P129, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        # P129 encodes the persistent portal-ARK hash; the prefix varies by
        # entity kind (desc for iconographic descriptors, mdata for
        # manuscripts, etc.).
        if isinstance(value, str) and _ANY_HASH_RE.fullmatch(value.strip()):
            portal_url = f"{BIBLISSIMA_PORTAL}/{value.strip()}"
            break
    return {
        "id": qid,
        "label": label,
        "description": description,
        "label_en": labels.get("en", {}).get("value") or None,
        "portal_url": portal_url,
        "entity_uri": f"{BIBLISSIMA_ENTITY_URI_BASE}/{qid}",
    }


def _suggest_call(params, deadline):
    """One Wikibase API call of the suggest path, bounded by *deadline*.

    *deadline* is a ``time.monotonic()`` instant. The call goes through the
    guarded fetch on the no-retry session; the slot wait is capped by the
    seconds left, the connect and each read by what is left once the slot is
    held, and no call starts once they are spent (``BiblissimaBudgetSpent``).
    The DNS lookups of the SSRF guard are not covered by the budget. Returns
    the decoded JSON object. Raises ``BiblissimaApiError`` (a ``ValueError``)
    for a body ``_bib_json`` refuses, and what the fetch raises otherwise; a
    read timeout, before or during the body, surfaces as
    ``requests.ConnectionError``.
    """
    left = deadline - time.monotonic()
    if left <= 0:
        raise BiblissimaBudgetSpent()
    resp = _bib_request(
        _get_besteffort_session(),
        f"{BIBLISSIMA_WIKIBASE}?{urlencode(params)}",
        guarded=True,
        slot_timeout=min(left, REQUEST_TIMEOUT),
        deadline=deadline,
    )
    resp.raise_for_status()
    return _bib_json(resp)


SUGGEST_MAX_QUERY = 100
"""Longest ``q`` the suggest endpoint accepts, counted on the raw parameter as
the selects count their input."""

SUGGEST_PARTIAL_TTL = 60
"""Seconds a partial or degraded suggest answer stays memoised."""

SUGGEST_ANSWER_TTL = 30 * 60
"""Lifetime of a complete suggest answer, in the memo and as the browser's ``max-age``."""

_SUGGEST_PREFIX_FETCH = 50
"""Hits fetched per prefix search: the wbsearchentities ceiling for non-bot clients."""

_ENTITY_ID_TOKEN = re.compile(r"[a-z]\d+")

_FOLD_LETTERS = str.maketrans(
    {"œ": "oe", "æ": "ae", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th"}
)


_WIKIBASE_SPACES = str.maketrans(dict.fromkeys("'\u2019\u02bc_-", " "))
"""The characters Wikibase's prefix search reads as a space."""


def _decompose(text):
    """*text* without case or accents (NFKD), its whitespace untouched."""
    decomposed = unicodedata.normalize("NFKD", text.casefold().translate(_FOLD_LETTERS))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _fold(text):
    """*text* without case, accents or extra whitespace.

    Wikibase ignores case and accents (``Jéro`` and ``jero`` return the same
    hits in the same order); runs of whitespace are collapsed by choice (a
    doubled space is a typing slip). The suggest memo is keyed on this form and
    the upstream receives it, so a stored answer is always the upstream's
    answer for its own key.
    """
    return " ".join(_decompose(text).split())


def _loose(text):
    """The folded *text* with every run of punctuation read as one space.

    Punctuation includes ``_`` and U+02BC. A label whose loose form does not
    start with the loose needle is not a Wikibase prefix hit, except through
    the letters Wikibase's ASCII folding maps and ``_fold`` keeps (ı, ħ, ə …)
    and the characters whose decomposition holds punctuation (ŀ → l·,
    ŉ → ʼn): ``_suggest_typed_hits`` reports both as undecidable.
    """
    return " ".join(re.sub(r"[\W_ʼ]+", " ", _fold(text)).split())


def _strict(text):
    """*text* as Wikibase's prefix search compares it.

    Case and accents are ignored and ``'``, U+2019, U+02BC, ``_`` and ``-``
    read as a space; every other punctuation mark and every whitespace run is
    kept as it is. Measured on data.biblissima.fr: ``draguignan (v`` finds
    "Draguignan (Var, France)" and ``draguignan v`` does not; ``,``, ``.``,
    ``:`` and ``/`` behave the same, and a doubled space does not match a
    single one.
    """
    return _decompose(text).translate(_WIKIBASE_SPACES)


def _decomposes_to_punctuation(text):
    """Whether a character of *text* decomposes into a sequence holding
    punctuation, a symbol or U+02BC (ŀ → l·, ŉ → ʼn, ½ → 1⁄2)."""
    for char in text:
        decomposed = unicodedata.normalize(
            "NFKD", char.casefold().translate(_FOLD_LETTERS)
        )
        if decomposed != char and any(
            c == "ʼ" or unicodedata.category(c)[0] in "PS" for c in decomposed
        ):
            return True
    return False


def _suggest_key(folded, type_qid, lang, limit):
    """Memo key of one suggest answer."""
    return stable_cache_key("biblissima:suggest", folded, type_qid, lang, limit)


def _suggest_prefix_key(folded, lang):
    """Key of the prefix entry of *folded* in *lang*; both types share it."""
    return stable_cache_key("biblissima:suggest:prefix", folded, lang)


def _suggest_terms(entity):
    """``(loose, strict, unsure)`` of every label and alias of *entity*, in
    every language; ``unsure`` when ``_decomposes_to_punctuation``."""
    values = [v.get("value", "") for v in (entity.get("labels") or {}).values()]
    for aliases in (entity.get("aliases") or {}).values():
        values.extend(alias.get("value", "") for alias in aliases)
    return {
        (_loose(value), _strict(value), _decomposes_to_punctuation(value))
        for value in values
        if _loose(value)
    }


def _suggest_prefix_entry(folded, lang, deadline):
    """What ``wbsearchentities`` knows of *folded*, as upstream data only.

    Up to 50 hits and, from one batch, their labels and P2/P129 claims.
    ``complete`` is true when Wikibase reports no further page and the batch
    holds every hit: the hits are then every entity one of whose labels or
    aliases starts with *folded*, with their labels and aliases in every
    language. A search that reports a further page gets a batch of the labels
    of the lang → en → fr chain only: its entry answers the current query and
    nothing else. Raises ``ValueError`` for an answer without a ``search`` list
    or a batch without an ``entities`` object.
    """
    search = _suggest_call(
        {
            "action": "wbsearchentities",
            "search": folded,
            "language": lang,
            "format": "json",
            "limit": _SUGGEST_PREFIX_FETCH,
        },
        deadline,
    )
    items = search.get("search")
    if not isinstance(items, list):
        raise ValueError("wbsearchentities answered no search list")
    items = [
        {"id": i["id"], "label": i.get("label"), "description": i.get("description")}
        for i in items
        if isinstance(i, dict) and i.get("id")
    ]
    truncated = "search-continue" in search
    entities = {}
    if items:
        params = {
            "action": "wbgetentities",
            "ids": "|".join(dict.fromkeys(item["id"] for item in items)),
            "format": "json",
        }
        if truncated:
            params.update(languages=_suggest_languages(lang), props="claims|labels")
        else:
            params["props"] = "claims|labels|aliases"
        batch = _suggest_call(params, deadline).get("entities")
        if not isinstance(batch, dict):
            raise ValueError("wbgetentities answered no entities")
        for qid, raw in batch.items():
            claims = raw.get("claims") or {}
            entities[qid] = {
                "labels": raw.get("labels") or {},
                "aliases": raw.get("aliases") or {},
                "claims": {P2: claims.get(P2, []), P129: claims.get(P129, [])},
            }
    return {
        "complete": not truncated and all(item["id"] in entities for item in items),
        "items": items,
        "entities": entities,
    }


def _suggest_cached_entry(folded, lang):
    """The stored prefix entry that answers *folded*, and the needle to narrow it with.

    ``(entry, None)`` for the query's own entry; ``(entry, folded)`` for the
    entry of its longest proper prefix of two characters or more (only complete
    entries are stored); ``(None, None)`` when the upstream has to be asked.
    Never an ancestor's entry for a query holding an entity id (``q884``):
    Wikibase matches ids exactly, not by prefix. One cache round trip, over
    at most ``SUGGEST_MAX_QUERY`` proper prefixes (the longest ones are skipped).
    """
    sizes = range(min(len(folded) - 1, SUGGEST_MAX_QUERY), 1, -1)
    prefixes = [
        prefix
        for prefix in dict.fromkeys(
            [folded, *(folded[:size].rstrip() for size in sizes)]
        )
        if len(prefix) >= 2
    ]
    keys = [_suggest_prefix_key(prefix, lang) for prefix in prefixes]
    found = cache.get_many(keys)
    if keys[0] in found:
        return found[keys[0]], None
    loose = _loose(folded)
    if not loose or any(_ENTITY_ID_TOKEN.fullmatch(t) for t in loose.split()):
        return None, None
    for key in keys[1:]:
        entry = found.get(key)
        if entry is not None and entry["complete"]:
            return entry, folded
    return None, None


def _suggest_typed_hits(entry, type_qid, needle=None):
    """``(item, entity)`` pairs of *entry* whose P2 claims name *type_qid*.

    In entry order; with *needle* (a folded query), only the entities one of
    whose labels or aliases starts with it as Wikibase compares them
    (``_strict``), exact matches first. ``None`` when a typed entity is not
    such a hit and that cannot be decided here:

    - one of its terms starts with the needle once punctuation is read as
      space (``_loose``) but not under ``_strict``: ranking it would change
      what the fulltext search is left room for, so the answer is refetched;
    - one of its terms first differs from the needle on a non-ASCII Latin
      letter, which Wikibase's ASCII folding may map (ı→i, ħ→h, ə→e …) where
      ``_fold`` keeps it;
    - one of its terms holds a character whose decomposition introduces
      punctuation (``_decomposes_to_punctuation``).
    """
    if needle is not None:
        loose_needle, strict_needle = _loose(needle), _strict(needle)
    ranked, seen = [], set()
    for item in entry["items"]:
        entity = entry["entities"].get(item["id"])
        if (
            item["id"] in seen
            or entity is None
            or type_qid not in _entity_types(entity)
        ):
            continue
        seen.add(item["id"])
        if needle is None:
            ranked.append((False, item, entity))
            continue
        terms = _suggest_terms(entity)
        strict = {term for _, term, unsure in terms if not unsure}
        if any(term.startswith(strict_needle) for term in strict):
            ranked.append((strict_needle not in strict, item, entity))
        elif any(
            unsure
            or term.startswith(loose_needle)
            or _differs_on_latin_letter(term, loose_needle)
            for term, _, unsure in terms
        ):
            return None
    ranked.sort(key=lambda row: row[0])
    return [(item, entity) for _, item, entity in ranked]


def _differs_on_latin_letter(term, needle):
    """Whether *term* and *needle* first differ on a non-ASCII Latin letter.

    Compared over the length of *needle*; a term that ends before any
    difference does not differ on one.
    """
    for term_char, needle_char in zip(term, needle):
        if term_char != needle_char:
            return any(
                not c.isascii() and unicodedata.name(c, "").startswith("LATIN")
                for c in (term_char, needle_char)
            )
    return False


def _entity_types(entity):
    """Item ids named by the P2 (type) claims of a wbgetentities entity."""
    types = []
    for claim in (entity.get("claims") or {}).get(P2, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
        if isinstance(value, dict) and value.get("id"):
            types.append(value["id"])
    return types


def _suggest_languages(lang):
    """The ``languages`` parameter of a batch: the chain lang → en → fr."""
    return "|".join(dict.fromkeys((lang, "en", "fr")))


def _suggest_untyped_results(query, lang, limit, deadline):
    """``wbsearchentities`` hits as suggestions, without a claims batch.

    The enriched fields (``label_en``, ``portal_url``) stay null.
    """
    items = _suggest_call(
        {
            "action": "wbsearchentities",
            "search": query,
            "language": lang,
            "format": "json",
            "limit": limit,
        },
        deadline,
    ).get("search", [])
    results, seen = [], set()
    for item in items:
        if item["id"] not in seen:
            seen.add(item["id"])
            results.append(_suggest_result(item["id"], item, None, lang))
    return results


def _suggest_prefix_results(folded, lang, type_qid, limit, deadline):
    """Typed suggestions of ``wbsearchentities``, from a prefix entry.

    A complete ancestor's entry answers only when its narrowed typed hits fit
    in *limit* and every comparison that narrowed them was decidable under
    Wikibase's own comparison (``_suggest_typed_hits``): they are then exactly
    the hits a fresh search would keep, in the ancestor's order, and leave the
    fulltext search the same room. Otherwise a fresh entry is fetched and, when
    it is complete, stored for ``BIBLISSIMA_CACHE_TTL``, or for
    ``SUGGEST_ANSWER_TTL`` when it holds no hit. Kept: up to *limit* hits
    whose P2 claims name *type_qid*.
    """
    entry, needle = _suggest_cached_entry(folded, lang)
    hits = None
    source = "own" if needle is None else "ancestor"
    if entry is not None:
        hits = _suggest_typed_hits(entry, type_qid, needle)
        if needle is not None and hits is not None and len(hits) > limit:
            hits = None
    if hits is None:
        source = "upstream"
        entry = _suggest_prefix_entry(folded, lang, deadline)
        if entry["complete"]:
            ttl = _BIBLISSIMA_CACHE_TTL if entry["items"] else SUGGEST_ANSWER_TTL
            cache.set(_suggest_prefix_key(folded, lang), entry, ttl)
        hits = _suggest_typed_hits(entry, type_qid)
    metrics.BIBLISSIMA_SUGGEST_PREFIX.labels(source=source).inc()
    return [
        _suggest_result(item["id"], item, entity, lang) for item, entity in hits[:limit]
    ]


def _suggest_fulltext_results(query, lang, type_qid, limit, seen_ids, deadline):
    """CirrusSearch hits not already suggested, labelled by one batch.

    Fills the room *limit* leaves after the ``len(seen_ids)`` suggestions
    already made. An entity without a label in the lang → en → fr chain is
    skipped.
    """
    room = limit - len(seen_ids)
    srsearch = f"{query} haswbstatement:P2={type_qid}" if type_qid else query
    hits = (
        _suggest_call(
            {
                "action": "query",
                "list": "search",
                "srsearch": srsearch,
                "srnamespace": 120,
                "format": "json",
                "srlimit": limit,
            },
            deadline,
        )
        .get("query", {})
        .get("search", [])
    )
    qids = dict.fromkeys(hit["title"].replace("Item:", "") for hit in hits)
    qids = [qid for qid in qids if qid not in seen_ids][:room]
    if not qids:
        return []
    entities = _suggest_call(
        {
            "action": "wbgetentities",
            "ids": "|".join(qids),
            "format": "json",
            "languages": _suggest_languages(lang),
            "props": "labels|descriptions|claims",
        },
        deadline,
    ).get("entities", {})
    results = []
    for qid in qids:
        entity = entities.get(qid)
        if not entity:
            continue
        entry = _suggest_result(qid, None, entity, lang)
        if entry["label"]:
            results.append(entry)
    return results


_SUGGEST_UPSTREAM_FAILURES = (
    requests.RequestException,
    BiblissimaBusy,
    BiblissimaBudgetSpent,
    UnsafeURLError,
    ResponseTooLargeError,
    ValueError,
)
"""What a suggest call raises when the upstream fails or the budget runs out."""


def _build_suggestions(folded, lang, type_qid, limit, deadline):
    """The suggest payload of the folded query *folded*, computed before *deadline*.

    The prefix search runs first and the fulltext search fills the room left;
    a branch that fails or finds the budget spent keeps the results already in
    hand. ``degraded``: both branches failed; ``partial``: at least one did.
    An upstream failure (``_SUGGEST_UPSTREAM_FAILURES``) logs a warning; any
    other exception fails its branch the same way and logs its traceback.
    """
    results, prefix_failed, fulltext_failed = [], False, False
    try:
        if type_qid:
            results = _suggest_prefix_results(folded, lang, type_qid, limit, deadline)
        else:
            results = _suggest_untyped_results(folded, lang, limit, deadline)
    except _SUGGEST_UPSTREAM_FAILURES as exc:
        prefix_failed = True
        logger.warning(
            "[biblissima.suggest] prefix search failed for query=%r: %r", folded, exc
        )
    except Exception:
        prefix_failed = True
        logger.exception(
            "[biblissima.suggest] prefix search failed for query=%r", folded
        )
    if len(results) < limit:
        try:
            results += _suggest_fulltext_results(
                folded, lang, type_qid, limit, {r["id"] for r in results}, deadline
            )
        except _SUGGEST_UPSTREAM_FAILURES as exc:
            fulltext_failed = True
            logger.warning(
                "[biblissima.suggest] fulltext search failed for query=%r: %r",
                folded,
                exc,
            )
        except Exception:
            fulltext_failed = True
            logger.exception(
                "[biblissima.suggest] fulltext search failed for query=%r", folded
            )
    return {
        "results": results,
        "degraded": prefix_failed and fulltext_failed,
        "partial": prefix_failed or fulltext_failed,
    }


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaSuggestView(View):
    """Proxy for Biblissima Wikibase entity search (autocomplete).

    Combines prefix match (wbsearchentities) and full-text search
    (CirrusSearch) for flexible matching regardless of word order.

    Answers are memoised under the folded query, type, language and limit,
    after the group check of ``dispatch``: they depend neither on the user nor
    on the active language. The prefix search is stored apart, per folded
    query and language, and answers longer queries when it was complete
    (``_suggest_prefix_results``). A caller whose budget is spent when its
    turn to build comes (a waiter that polled past the deadline) answers
    degraded and stores nothing.
    """

    # Wikibase type QIDs for filtering
    TYPE_FILTERS = {
        "manuscript": "Q32810",
        "descriptor": "Q304387",
    }

    @method_decorator(cache_control(private=True))
    def get(self, request):
        raw = request.GET.get("q", "")
        if len(raw) > SUGGEST_MAX_QUERY:
            return JsonResponse({"error": "query too long"}, status=400)
        folded = _fold(raw)
        if len(folded) < 2:
            return JsonResponse({"results": [], "degraded": False, "partial": False})
        lang = request.GET.get("lang", "fr")
        if lang not in dict(settings.LANGUAGES):
            lang = "fr"
        try:
            limit = int(request.GET.get("limit", 10))
        except (TypeError, ValueError):
            limit = 10
        limit = max(1, min(limit, 15))
        type_qid = self.TYPE_FILTERS.get(request.GET.get("type", ""), "")
        key = _suggest_key(folded, type_qid, lang, limit)
        deadline = time.monotonic() + SUGGEST_DEADLINE

        def build():
            if time.monotonic() >= deadline:
                return None
            return _build_suggestions(folded, lang, type_qid, limit, deadline)

        def shorten_partial(built):
            if built["partial"]:
                cache.set(key, built, SUGGEST_PARTIAL_TTL)

        payload = get_or_build(
            key,
            build,
            SUGGEST_ANSWER_TTL,
            lock_timeout=3 * SUGGEST_DEADLINE,
            # A holder's build typically ends within twice the deadline;
            # redirects, trickled bodies and DNS lookups are not bounded.
            wait=2 * SUGGEST_DEADLINE + 0.5,
            kept=shorten_partial,
        )
        if payload is None:
            payload = {"results": [], "degraded": True, "partial": True}
        response = JsonResponse(payload)
        patch_cache_control(
            response, max_age=0 if payload["partial"] else SUGGEST_ANSWER_TTL
        )
        return response


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaEntityView(View):
    """Proxy for fetching a single Wikibase entity with extracted properties.

    ``get`` is cached by ``cache_page`` on the URL alone, before the session
    and locale middlewares add their ``Vary`` headers: the payload must depend
    neither on the user nor on the active language. A per-user or localised
    field here would be served to every editor.

    Upstream calls run under one request budget. An entity that could not be
    fetched answers the failure; an id Wikibase marks missing or rejects with
    ``no-such-entity`` answers 404; a failed lookup of a linked entity makes
    the answer ``partial``. An id other than ``Q`` followed by a number
    without a leading zero answers 400.
    """

    @method_decorator(cache_control(private=True))
    @method_decorator(cache_page(1800))
    def get(self, request, qid):
        if not _QID_RE.fullmatch(qid):
            return JsonResponse({"error": "invalid qid"}, status=400)

        with _upstream_budget(VIEW_DEADLINE) as budget:
            entity = _get_wikibase_entity(qid)
            if entity is None:
                if (
                    budget.error is not None
                    and getattr(budget.error, "code", None) != "no-such-entity"
                ):
                    return _biblissima_upstream_error(
                        budget.error, f"Biblissima entity ({qid})"
                    )
                return JsonResponse({"error": "Entity not found"}, status=404)

            # Resolve P2 nature label and pre-compute Document Type valueid
            # (helper is idempotent and used by SearchManuscriptsView too).
            _attach_document_type(entity)

            # If author is a QID, resolve its label
            if entity.get("author"):
                author_entity = _get_wikibase_entity(entity["author"])
                if author_entity:
                    entity["authorLabel"] = author_entity["label"]
                    entity["authorQid"] = entity["author"]

            # If collection is a QID, resolve full collection data (owner + location)
            if entity.get("collection"):
                coll_data = _resolve_collection(entity["collection"])
                entity["collectionLabel"] = coll_data.get("ownerLabel", "")
                entity["collectionQid"] = entity["collection"]
                entity["locationLabel"] = coll_data.get("locationLabel", "")
                entity["locationQid"] = coll_data.get("locationQid", "")
                entity["geonamesId"] = coll_data.get("geonamesId", "")
                entity["parentInstitutionLabel"] = coll_data.get(
                    "parentInstitutionLabel", ""
                )
                entity["parentInstitutionQid"] = coll_data.get(
                    "parentInstitutionQid", ""
                )

        return _budgeted_answer(entity, budget)


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaSearchManuscriptsView(View):
    """Search manuscripts on Biblissima with full batch enrichment.

    Replaces the N+1 pattern (suggest + N entity calls) with:
    1. Suggest (2 API calls: prefix + fulltext)
    2. Batch entity fetch (1 call for all QIDs)
    3. Batch author resolution (1 call for unique author QIDs)
    4. Deduplicated collection resolution
    5. Parallel portal date scraping

    ``get`` is cached by ``cache_page`` on the URL alone, before the session
    and locale middlewares add their ``Vary`` headers: the payload must depend
    neither on the user nor on the active language. A per-user or localised
    field here would be served to every editor.

    Upstream calls run under one request budget. A search that found nothing
    while a call failed answers the failure; results assembled while a call
    failed are ``partial``.
    """

    TYPE_FILTERS = BiblissimaSuggestView.TYPE_FILTERS

    @method_decorator(cache_control(private=True))
    @method_decorator(cache_page(1800))
    def get(self, request):
        query = request.GET.get("q", "").strip()
        if len(query) < 3:
            return JsonResponse({"results": [], "partial": False})

        try:
            limit = int(request.GET.get("limit", 50))
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, 50))

        with _upstream_budget(VIEW_DEADLINE) as budget:
            session = _default_session()

            # --- Step 1: Suggest (reuse SuggestView logic inline) ---
            type_qid = self.TYPE_FILTERS.get("manuscript", "")
            seen_ids = set()
            suggest_results = []

            # Prefix search
            try:
                fetch_limit = limit * 3
                resp = _bib_request(
                    session,
                    BIBLISSIMA_WIKIBASE,
                    params={
                        "action": "wbsearchentities",
                        "search": query,
                        "language": "fr",
                        "format": "json",
                        "limit": fetch_limit,
                    },
                    timeout=REQUEST_TIMEOUT,
                )
                resp.raise_for_status()
                prefix_items = _bib_json(resp).get("search", [])

                if prefix_items:
                    batch_ids = [item["id"] for item in prefix_items]
                    type_resp = _bib_request(
                        session,
                        BIBLISSIMA_WIKIBASE,
                        params={
                            "action": "wbgetentities",
                            "ids": "|".join(batch_ids),
                            "format": "json",
                            "props": "claims",
                        },
                        timeout=REQUEST_TIMEOUT,
                    )
                    type_resp.raise_for_status()
                    entities = _bib_json(type_resp).get("entities", {})
                    for item in prefix_items:
                        qid = item["id"]
                        for claim in (
                            entities.get(qid, {}).get("claims", {}).get(P2, [])
                        ):
                            val = (
                                claim.get("mainsnak", {})
                                .get("datavalue", {})
                                .get("value", {})
                            )
                            if isinstance(val, dict) and val.get("id") == type_qid:
                                if qid not in seen_ids:
                                    seen_ids.add(qid)
                                    suggest_results.append(qid)
                                break
                        if len(suggest_results) >= limit:
                            break
            except Exception:
                logger.warning("Manuscript search prefix failed for: %s", query)

            # Fulltext search
            if len(suggest_results) < limit:
                try:
                    srsearch = f"{query} haswbstatement:P2={type_qid}"
                    resp = _bib_request(
                        session,
                        BIBLISSIMA_WIKIBASE,
                        params={
                            "action": "query",
                            "list": "search",
                            "srsearch": srsearch,
                            "srnamespace": 120,
                            "format": "json",
                            "srlimit": limit,
                        },
                        timeout=REQUEST_TIMEOUT,
                    )
                    resp.raise_for_status()
                    for r in _bib_json(resp).get("query", {}).get("search", []):
                        qid = r["title"].replace("Item:", "")
                        if qid not in seen_ids:
                            seen_ids.add(qid)
                            suggest_results.append(qid)
                            if len(suggest_results) >= limit:
                                break
                except Exception:
                    logger.warning("Manuscript search fulltext failed for: %s", query)

            # --- Step 2: Batch entity fetch (1 call instead of N) ---
            entities = _batch_get_wikibase_entities(suggest_results, session=session)

            # --- Step 3: Batch author resolution (1 call for unique authors) ---
            author_qids = list(
                {e["author"] for e in entities.values() if e.get("author")}
            )
            authors = _batch_get_wikibase_entities(author_qids, session=session)

            # --- Step 4: Deduplicated collection resolution ---
            collection_qids = list(
                {e["collection"] for e in entities.values() if e.get("collection")}
            )
            collections = {}
            for coll_qid in collection_qids:
                collections[coll_qid] = _resolve_collection(coll_qid, session=session)

            # --- Assemble results ---
            results = []
            for qid in suggest_results:
                e = entities.get(qid)
                if not e:
                    continue

                # Author
                author_qid = e.get("author")
                if author_qid and author_qid in authors:
                    e["authorLabel"] = authors[author_qid].get("label", "")
                    e["authorQid"] = author_qid

                # Collection
                coll_qid = e.get("collection")
                if coll_qid and coll_qid in collections:
                    coll = collections[coll_qid]
                    e["collectionLabel"] = coll.get("ownerLabel", "")
                    e["locationLabel"] = coll.get("locationLabel", "")
                    e["locationQid"] = coll.get("locationQid", "")
                    e["geonamesId"] = coll.get("geonamesId", "")
                    e["parentInstitutionLabel"] = coll.get("parentInstitutionLabel", "")
                    e["parentInstitutionQid"] = coll.get("parentInstitutionQid", "")

                # Document Type — resolve P2 nature → label → Arches valueid
                # (idempotent; cached lookup on _get_wikibase_entity).
                _attach_document_type(e)

                results.append(e)

        if not results:
            if budget.error is not None:
                return _biblissima_upstream_error(
                    budget.error, "Biblissima manuscript search"
                )
        return _budgeted_answer({"total": len(results), "results": results}, budget)


# Canvas labels from Biblissima IIIF descriptor manifests look like
# "Lettre ornée (Paris, Arsenal, 12 f.3)". The text inside parens carries
# the full manuscript context (institution + shelfmark) — much more
# distinctive than the bare ``manuscript`` field which is often just the
# shelfmark fragment ("12"). Extracting it gives the manuscript-resolution
# query a fighting chance against generic shelfmarks.
_CANVAS_MS_CONTEXT_RE = re.compile(r"\(([^)]+)\)")
_CANVAS_FOLIO_TAIL_RE = re.compile(r"\s+ff?\.\S+\s*$")


def _extract_ms_search_query(canvas):
    """Build a Wikibase-friendly search string for a canvas's parent
    manuscript. Tries the ``( …institution, shelfmark f.X )`` parenthetical
    in the canvas label first (strips the trailing folio), falls back to
    the raw ``manuscript`` field which works for distinctive shelfmarks
    like "Anglais 32" but fails on generic numerics like "12" / "579".
    """
    label = canvas.get("label") or ""
    m = _CANVAS_MS_CONTEXT_RE.search(label)
    if m:
        ctx = _CANVAS_FOLIO_TAIL_RE.sub("", m.group(1).strip())
        if ctx:
            return ctx
    return canvas.get("manuscript", "") or ""


def _enrich_canvases(canvases, session=None):
    """Enrich a list of canvases with Wikibase manuscript data in place.

    Uses the 3-phase batch strategy:
      - Phase 1: deduplicate manuscriptArk across the given canvases
      - Phase 2: cache lookup, parallel wbsearchentities for uncached
                 manuscripts, batch wbgetentities for candidate and author
                 entities. Newly resolved manuscripts are persisted to cache.
      - Phase 3: copy resolved fields onto every canvas in place.

    Only the manuscripts referenced by the given canvases are resolved, which
    makes it cheap to call on a page slice rather than on the whole result set.
    A manuscript record is cached only when its lookup, its candidate entities
    up to the matching one and its author and nature entities all resolved.

    *session* (default: ``_default_session()``) serves the caller-thread batch
    calls and is not closed here; the CirrusSearch pool uses one session per
    thread.
    """
    if not canvases:
        return

    session = session or _default_session()

    # Phase 1: collect unique manuscripts. The "name" we keep here is the
    # query string used to look up the manuscript in Wikibase later — we
    # extract the institution+shelfmark context from the canvas label
    # (e.g. "Paris, Arsenal, 12") rather than the bare ``manuscript``
    # field which is often just the shelfmark fragment.
    unique_manuscripts = {}
    for canvas in canvases:
        ms_ark = canvas.get("manuscriptArk")
        if not ms_ark:
            continue
        ark_hash = ms_ark.replace("ark:/43093/", "")
        if ark_hash and ark_hash not in unique_manuscripts:
            unique_manuscripts[ark_hash] = _extract_ms_search_query(canvas)

    resolved_manuscripts = {}
    to_resolve = {}

    # Phase 2a: Django cache lookup per manuscript
    for ark_hash, ms_name in unique_manuscripts.items():
        cached = cache.get(_BIBLISSIMA_MANUSCRIPT_CACHE_KEY.format(ark_hash=ark_hash))
        if cached is not None:
            resolved_manuscripts[ark_hash] = cached
            _incr_stat("cache_hits", 1)
        else:
            to_resolve[ark_hash] = ms_name
            _incr_stat("cache_misses", 1)

    # Phase 2b: parallel CirrusSearch fulltext lookup for uncached
    # manuscripts. We use ``action=query&list=search`` rather than
    # ``wbsearchentities`` because the latter only matches against
    # labels/aliases as a prefix and silently returns garbage for the
    # bare-shelfmark labels that the IIIF manifest provides ("12",
    # "579"). The richer ``ms_name`` extracted from the canvas label
    # (e.g. "Paris, Arsenal, 12") is distinctive enough that fulltext
    # search returns the correct entity in the top results, and the
    # Phase 2d ``portalHash == ark_hash`` filter rejects any false
    # positive — so reconciliation is done without scraping.

    # requests.Session is not thread-safe: each pool thread gets its own,
    # closed once the pool has finished, without retries under a request
    # budget. Each task runs in its own copy of the request's context, so the
    # budget reaches the pool threads.
    thread_local = threading.local()
    thread_sessions = []
    thread_sessions_lock = threading.Lock()

    def _thread_session():
        thread_session = getattr(thread_local, "session", None)
        if thread_session is None:
            thread_session = thread_local.session = _build_biblissima_session(
                retry=_NO_RETRY if _upstream_budget_var.get() is not None else None
            )
            with thread_sessions_lock:
                thread_sessions.append(thread_session)
        return thread_session

    def _search_candidates(item):
        ark_hash, ms_name = item
        if not ms_name:
            return ark_hash, [], None
        try:
            resp = _bib_request(
                _thread_session(),
                BIBLISSIMA_WIKIBASE,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": ms_name,
                    "srnamespace": 120,
                    "format": "json",
                    "srlimit": 5,
                },
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            hits = _bib_json(resp).get("query", {}).get("search", [])
            qids = []
            for hit in hits:
                title = hit.get("title", "")
                qid = title.split(":")[-1] if ":" in title else title
                if qid:
                    qids.append(qid)
            return ark_hash, qids, None
        except Exception as exc:
            logger.debug(
                "[biblissima.parent-resolver] Wikibase CirrusSearch lookup "
                "failed for manuscript=%r: %s",
                ms_name,
                exc,
                exc_info=True,
            )
            return ark_hash, [], ms_name

    candidates_by_ark_hash = {}
    cirrus_failures = []
    incomplete = set()
    if to_resolve:
        max_workers = min(6, len(to_resolve))
        context = contextvars.copy_context()
        try:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [
                    executor.submit(context.copy().run, _search_candidates, item)
                    for item in to_resolve.items()
                ]
                for future in futures:
                    ark_hash, candidate_qids, failure = future.result()
                    candidates_by_ark_hash[ark_hash] = candidate_qids
                    if failure:
                        cirrus_failures.append(failure)
                        incomplete.add(ark_hash)
        finally:
            for thread_session in thread_sessions:
                thread_session.close()
        if cirrus_failures:
            logger.warning(
                "[biblissima.parent-resolver] Wikibase CirrusSearch failed "
                "for %d/%d manuscripts (graceful fallback applied; "
                "common causes: rate-limit, timeout, 5xx). Sample: %s",
                len(cirrus_failures),
                len(to_resolve),
                cirrus_failures[:3],
            )

    # Phase 2c: batch-fetch all candidate entities in one go
    all_candidate_qids = list(
        {qid for qids in candidates_by_ark_hash.values() for qid in qids}
    )
    entities_by_qid = _batch_get_wikibase_entities(all_candidate_qids, session=session)

    # Phase 2d: match each manuscript to its QID via portalHash, and
    # collect both author and nature (P2) QIDs for the batch fetch.
    # A candidate absent from the batch marks the manuscript incomplete only
    # when it comes before the match or is the match; with no match, every
    # candidate counts.
    author_qids = set()
    nature_qids = set()
    for ark_hash, candidate_qids in candidates_by_ark_hash.items():
        ms_data = {}
        examined_qids = candidate_qids
        for position, qid in enumerate(candidate_qids):
            entity = entities_by_qid.get(qid)
            if entity and entity.get("portalHash") == ark_hash:
                examined_qids = candidate_qids[: position + 1]
                ms_data = dict(entity)
                if ms_data.get("author"):
                    author_qids.add(ms_data["author"])
                if ms_data.get("documentNatureQid"):
                    nature_qids.add(ms_data["documentNatureQid"])
                break
        if any(qid not in entities_by_qid for qid in examined_qids):
            incomplete.add(ark_hash)
        resolved_manuscripts[ark_hash] = ms_data

    # Phase 2e: batch-fetch authors and natures together (single round-trip).
    # Cached natures (which is most of them — Biblissima only uses ~5
    # distinct nature concepts) hit the Django cache and don't go to
    # Biblissima at all.
    secondary_qids = list(author_qids | nature_qids)
    secondaries_by_qid = (
        _batch_get_wikibase_entities(secondary_qids, session=session)
        if secondary_qids
        else {}
    )

    # Phase 2f: attach author and nature labels, pre-resolve the Arches
    # Document-Type valueid once per manuscript, and persist newly-resolved
    # manuscripts to cache so subsequent enrichments are zero-cost. Doing
    # the type resolution here (vs. per-canvas in phase 3) avoids calling
    # the resolver N times for an N-page manuscript with identical nature
    # label across canvases.
    for ark_hash in to_resolve:
        ms_data = resolved_manuscripts.get(ark_hash, {})
        if ms_data:
            author_qid = ms_data.get("author")
            if author_qid and author_qid in secondaries_by_qid:
                author = secondaries_by_qid[author_qid]
                ms_data["authorLabel"] = author.get("label", "")
                ms_data["authorQid"] = author_qid
            elif author_qid:
                incomplete.add(ark_hash)
            nature_qid = ms_data.get("documentNatureQid")
            if nature_qid and nature_qid in secondaries_by_qid:
                nature = secondaries_by_qid[nature_qid]
                ms_data["documentNatureLabel"] = nature.get("label", "") or None
            elif nature_qid:
                incomplete.add(ark_hash)
            type_concept_id, type_is_fallback = _resolve_biblissima_document_type(
                ms_data.get("documentNatureLabel")
            )
            ms_data["documentTypeConceptId"] = type_concept_id
            ms_data["documentTypeIsFallback"] = type_is_fallback
        if ark_hash not in incomplete:
            cache.set(
                _BIBLISSIMA_MANUSCRIPT_CACHE_KEY.format(ark_hash=ark_hash),
                ms_data,
                _BIBLISSIMA_CACHE_TTL,
            )

    # Phase 2g: resolve collection chains (location + parent institution)
    # for each unique collection QID, so downstream consumers get
    # collectionLabel / locationLabel / parentInstitutionLabel.
    collection_data = {}
    collection_qids = {
        ms.get("collection")
        for ms in resolved_manuscripts.values()
        if ms.get("collection")
    }
    for coll_qid in collection_qids:
        try:
            collection_data[coll_qid] = _resolve_collection(coll_qid, session=session)
        except Exception:
            logger.warning("Collection resolution failed for %s", coll_qid)

    # Phase 3: decorate every canvas from the resolved manuscript map.
    # All manuscript-level fields that downstream consumers need (dep
    # resolution for Places/Groups, identifier creation, etc.) must be
    # copied here — _illuminationToResult in the search-step JS reads
    # entityData.* for the manuscript scrape path, but the IIIF
    # descriptor search path gets its data entirely from this enrichment.
    for canvas in canvases:
        ms_ark = canvas.get("manuscriptArk")
        if not ms_ark:
            continue
        ark_hash = ms_ark.replace("ark:/43093/", "")
        ms_data = resolved_manuscripts.get(ark_hash) or {}
        # Prefer the full Wikibase entity label (e.g. "Paris. Bibliothèque
        # de l'Arsenal, 12") over the raw IIIF metadata value, which is
        # often just the shelfmark fragment ("12") for Arsenal/BnF
        # manifests where Biblissima only inlines the shelfmark text in
        # the <a>Manuscrit</a> link.
        if ms_data.get("label"):
            canvas["manuscript"] = ms_data["label"]
        canvas["manifestUrl"] = ms_data.get("manifestUrl")
        canvas["authorLabel"] = ms_data.get("authorLabel")
        canvas["authorQid"] = ms_data.get("authorQid")
        canvas["biblissimaQid"] = ms_data.get("biblissimaQid")
        canvas["shelfmark"] = ms_data.get("shelfmark")
        canvas["mandragoreId"] = ms_data.get("mandragoreId")
        # Institution / location chain from the collection resolution.
        coll_qid = ms_data.get("collection")
        coll = collection_data.get(coll_qid) or {} if coll_qid else {}
        canvas["collectionLabel"] = coll.get("ownerLabel", "")
        canvas["collectionQid"] = coll.get("ownerQid", "")
        canvas["locationLabel"] = coll.get("locationLabel", "")
        canvas["locationQid"] = coll.get("locationQid", "")
        canvas["geonamesId"] = coll.get("geonamesId", "")
        canvas["parentInstitutionLabel"] = coll.get("parentInstitutionLabel", "")
        canvas["parentInstitutionQid"] = coll.get("parentInstitutionQid", "")
        # Document Type — pre-resolved once in phase 2f for fresh manuscripts;
        # for cache-hit manuscripts that pre-date this change we resolve here
        # as a one-time fallback. Falls back to MANUSCRIT with
        # is_fallback=True if the nature label is missing or unknown.
        canvas["documentNatureLabel"] = ms_data.get("documentNatureLabel")
        if "documentTypeConceptId" in ms_data:
            canvas["documentTypeConceptId"] = ms_data["documentTypeConceptId"]
            canvas["documentTypeIsFallback"] = ms_data["documentTypeIsFallback"]
        else:
            type_concept_id, type_is_fallback = _resolve_biblissima_document_type(
                ms_data.get("documentNatureLabel")
            )
            canvas["documentTypeConceptId"] = type_concept_id
            canvas["documentTypeIsFallback"] = type_is_fallback


def _normalize_descriptors(descriptors):
    """Normalize a raw descriptors query string to the canonical desc-prefixed list."""
    hash_list = [h.strip() for h in descriptors.split(",") if h.strip()]
    known_prefixes = BIBLISSIMA_HASH_PREFIXES
    normalized = []
    for h in hash_list:
        if h.startswith("desc"):
            normalized.append(h)
            continue
        base = h
        for prefix in known_prefixes:
            if h.startswith(prefix):
                base = h[len(prefix) :]
                break
        normalized.append(f"desc{base}")
    return normalized


def _fetch_biblissima_canvases(desc_hashes, session):
    """Fetch the IIIF manifest from Biblissima and parse its canvases.

    Goes through ``_bib_request`` so the outbound call honors the concurrency
    semaphore and is counted in the stats counters like every other Biblissima
    call. The session already carries the shared User-Agent header.
    """
    headers = {"Accept": "application/ld+json, application/json"}
    if len(desc_hashes) == 1:
        url = f"{BIBLISSIMA_IIIF_MANIFEST}/ark:/43093/{desc_hashes[0]}"
        resp = _bib_request(session, url, headers=headers, timeout=IIIF_REQUEST_TIMEOUT)
    else:
        # The ?descriptors= query param expects bare hashes (no "desc" prefix),
        # unlike the /ark:/43093/desc... path form. Strip the prefix added by
        # _normalize_descriptors before joining with the AND| operator.
        descriptor_parts = ",".join(
            f"AND|{h[4:] if h.startswith('desc') else h}" for h in desc_hashes
        )
        resp = _bib_request(
            session,
            BIBLISSIMA_IIIF_MANIFEST,
            params={"descriptors": descriptor_parts},
            headers=headers,
            timeout=IIIF_REQUEST_TIMEOUT,
        )
    resp.raise_for_status()
    return _parse_iiif_canvases(_bib_json(resp))


_DEFAULT_SEARCH_PAGE_SIZE = 50
_MAX_SEARCH_PAGE_SIZE = 200
_MAX_SEARCH_DESCRIPTORS = 5
_MAX_CHECK_DUPLICATES_ITEMS = 200

# Items one create-all POST may carry. Each runs under its own write budget
# (``BIBLISSIMA_WRITE_ITEM_DEADLINE``), so this bounds the time one request
# thread is held; the client sends larger batches in chunks of this size.
_MAX_CREATE_ALL_ITEMS = 5


def _count_created_items(resource_type, results, out_of_budget):
    """Count the items of one create-all answer: created, failed, and failed for lack of budget."""
    resource_type = metrics.bounded(resource_type, metrics.RESOURCE_TYPES)
    created = sum(1 for result in results if result.get("status") == "created")
    failed = sum(1 for result in results if result.get("status") == "failed")
    counts = {
        "created": created,
        "failed": failed - out_of_budget,
        "deadline": out_of_budget,
    }
    for outcome, count in counts.items():
        if count:
            metrics.BIBLISSIMA_CREATED_ITEMS.labels(
                resource_type=resource_type, outcome=outcome
            ).inc(count)


class DependencyError(ValueError):
    """A create request links a place, person or group that does not exist
    or is not a resource id. The exception text goes to the logs only: the
    user gets ``_dependency_error_message``."""


class ProjectError(DependencyError):
    """The project of a create request does not exist or is not a resource id."""


def _can_edit(user, resource_id):
    """Whether Arches' per-record edit rule lets *user* edit the record.

    Delegates to ``permission_backend.user_can_edit_resource``, which holds
    the rule (superuser, lifecycle state, explicit grants, then group and
    model rights). An id that names no record, or is not a uuid, answers
    False.
    """
    try:
        row = (
            ResourceInstance.objects.select_related("resource_instance_lifecycle_state")
            .filter(pk=resource_id)
            .first()
        )
    except (ValueError, ValidationError):
        return False
    if row is None:
        return False
    return bool(permission_backend.user_can_edit_resource(user, resource=row))


def _canonical_uuid(value):
    """The canonical string of a uuid given as a JSON string, else ``None``."""
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _can_read(user, resource_id):
    """Whether Arches' per-record read rule lets *user* read the record."""
    return bool(permission_backend.user_can_read_resource(user, resourceid=resource_id))


def _dependency_error_message(exc):
    """The translated message a user gets for a ``DependencyError``."""
    if isinstance(exc, ProjectError):
        return _("The project chosen for this import could not be found.")
    return _("A linked place, person or group could not be found.")


class WriteDeadlineExceeded(Exception):
    """A create ran out of its write budget; the message is shown to the user."""


@contextmanager
def _item_write_budget():
    """Open the write budget of one item; a failure caused by it surfaces as
    ``WriteDeadlineExceeded``, any other exception is left untouched."""
    budget = None
    try:
        with upstream_budget(
            settings.BIBLISSIMA_WRITE_ITEM_DEADLINE, kind="write"
        ) as budget:
            yield budget
    except Exception as exc:
        message = _write_deadline_error(budget, exc)
        if message:
            raise WriteDeadlineExceeded(message) from exc
        raise


def _write_deadline_error(budget, exc):
    """The message of an item that ran out of write budget, else ``None``.

    True when *exc* is ``BudgetSpent``, or a transport timeout or connection
    failure raised once the budget had passed.
    """
    if budget is None:
        return None
    timed_out = isinstance(
        exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)
    )
    if isinstance(exc, BudgetSpent) or (timed_out and budget.spent()):
        return _("Time limit of %(seconds)s s for this item exceeded.") % {
            "seconds": settings.BIBLISSIMA_WRITE_ITEM_DEADLINE
        }
    return None


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaSearchView(View):
    """Search Biblissima via IIIF manifest by iconographic descriptors.

    Paginated to enable progressive loading: the frontend fetches page 1 first
    (incurs the one-time IIIF manifest fetch), then continues with pages 2..N
    in the background while the user is already interacting with page 1.

    Raw parsed canvases are cached server-side for
    ``BIBLISSIMA_RAW_CACHE_TTL`` under the normalized descriptor key, so
    paginated follow-up requests skip the IIIF fetch and only enrich the
    requested slice. One worker fetches a miss while concurrent callers wait
    for its result; the lock outlives the request budget.

    Upstream calls run under one request budget. A failed manifest fetch
    answers the failure; a page whose enrichment met a failed call is
    ``partial``.
    """

    def get(self, request):
        descriptors = request.GET.get("descriptors", "").strip()
        if not descriptors:
            return JsonResponse({"error": "descriptors parameter required"}, status=400)

        try:
            page = max(1, int(request.GET.get("page", 1)))
        except ValueError:
            page = 1
        try:
            page_size = int(request.GET.get("page_size", _DEFAULT_SEARCH_PAGE_SIZE))
        except ValueError:
            page_size = _DEFAULT_SEARCH_PAGE_SIZE
        page_size = max(1, min(page_size, _MAX_SEARCH_PAGE_SIZE))

        desc_hashes = _normalize_descriptors(descriptors)
        if not desc_hashes:
            return JsonResponse({"error": "descriptors parameter required"}, status=400)
        if len(desc_hashes) > _MAX_SEARCH_DESCRIPTORS:
            return JsonResponse(
                {
                    "error": "too many descriptors",
                    "max": _MAX_SEARCH_DESCRIPTORS,
                    "message": _("Select at most %(max)s descriptors.")
                    % {"max": _MAX_SEARCH_DESCRIPTORS},
                },
                status=400,
            )
        if not all(_DESC_HASH_RE.fullmatch(h) for h in desc_hashes):
            return JsonResponse(
                {
                    "error": "invalid descriptors",
                    "message": _("The descriptor list is malformed."),
                },
                status=400,
            )

        raw_cache_key = stable_cache_key(
            "biblissima:search:raw", ",".join(sorted(desc_hashes))
        )

        with _upstream_budget(VIEW_DEADLINE) as budget:
            session = _default_session()
            try:
                all_canvases = get_or_build(
                    raw_cache_key,
                    lambda: _fetch_biblissima_canvases(desc_hashes, session),
                    _BIBLISSIMA_RAW_CACHE_TTL,
                    lock_timeout=240,
                    wait=10.0,
                )
            except Exception as exc:
                return _biblissima_upstream_error(exc, "Biblissima IIIF search")

            total = len(all_canvases)
            total_pages = max(1, (total + page_size - 1) // page_size) if total else 0

            start = (page - 1) * page_size
            end = start + page_size
            page_canvases = all_canvases[start:end]

            # Enrich in place on the slice we're about to return.
            _enrich_canvases(page_canvases, session=session)

        return _budgeted_answer(
            {
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "results": page_canvases,
            },
            budget,
        )


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaCheckDuplicatesView(View):
    """Find potential duplicate resources in Arches using flexible matching.

    For each item, runs multiple search strategies and returns ranked suggestions.
    The user decides whether a match is a true duplicate or not. Only the
    models the import creates (``BiblissimaCreateResourceView.GRAPH_IDS``)
    are searched.
    """

    def post(self, request):
        import json

        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items = body.get("items", [])
        if not isinstance(items, list):
            return JsonResponse({"error": "items must be a list"}, status=400)
        if not all(isinstance(item, dict) for item in items):
            return JsonResponse({"error": "items must be objects"}, status=400)
        if len(items) > _MAX_CHECK_DUPLICATES_ITEMS:
            return JsonResponse(
                {"error": "too many items", "max": _MAX_CHECK_DUPLICATES_ITEMS},
                status=400,
            )
        graph_id = body.get("graphId", DOCUMENT_GRAPH_ID)
        if (
            not isinstance(graph_id, str)
            or graph_id not in BiblissimaCreateResourceView.GRAPH_IDS.values()
        ):
            return JsonResponse({"error": "Unsupported graphId"}, status=400)

        if not items:
            return JsonResponse({"results": []})

        from arches.app.search.search_engine_factory import SearchEngineInstance

        se = SearchEngineInstance

        # ---------------------------------------------------------------------------
        # Strategy 1 — identifier matching through an atom index
        #
        # id_ng / id_node depend only on graph_id, so the whole identifier-tile
        # corpus loads ONCE into a dict mapping each atom of a tile value to the
        # rows carrying it. A per-item match is then a handful of dict lookups
        # keyed by the atoms of its own tokens, with no DB call.
        # ---------------------------------------------------------------------------
        id_ng = (
            DOC_IDENTIFIER_NG if graph_id == DOCUMENT_GRAPH_ID else COMP_IDENTIFIER_NG
        )
        id_node = (
            DOC_IDENTIFIER_VALUE
            if graph_id == DOCUMENT_GRAPH_ID
            else COMP_IDENTIFIER_VALUE
        )
        atom_index: dict = {}  # atom -> list of (tile_value: str, rid: str)
        corpus_pos: dict = {}  # rid -> rank of the resource's first corpus row
        try:
            # Use ``TileModel`` + ``.values_list`` (NOT the arches proxy ``Tile``):
            # the proxy's ``__init__`` unconditionally calls
            # ``load_serialized_graph()``, which fires 4 queries
            # (resource_instance + graph + published_graph) for EVERY tile it
            # instantiates. Iterating the proxy over the whole identifier corpus
            # therefore costs ``4 x len(corpus)`` queries on EVERY check-duplicates
            # call — an N+1 that scales with the corpus size (Silk: 64/66 queries).
            # We only need ``data`` + ``resourceinstance_id``, so ``.values_list``
            # loads the entire corpus in ONE query with no model instantiation.
            for data, rid in TileModel.objects.filter(
                nodegroup_id=id_ng,
                resourceinstance__graph_id=graph_id,
            ).values_list("data", "resourceinstance_id"):
                # Guard PER ROW: one malformed identifier value (e.g. a non-string
                # that blows up ``.strip()`` inside _extract_tile_value) must skip
                # just that row, not abort the whole corpus build -> otherwise
                # strategy-1 dup-detection silently misses every later resource.
                try:
                    tv = self._extract_tile_value((data or {}).get(id_node, ""))
                except Exception:
                    continue
                if tv:
                    rid_s = str(rid)
                    corpus_pos.setdefault(rid_s, len(corpus_pos))
                    for atom in self._identifier_atoms(tv):
                        atom_index.setdefault(atom, []).append((tv, rid_s))
        except Exception:
            logger.warning("Tile identifier corpus load failed for graph %s", graph_id)

        results = []
        # Collect all rids matched by strategy 1 across all items so we can
        # resolve their displaynames in a single batched query after the loop.
        matched_rids: set = set()
        # Per-item list of (rid, tile_value) hits, ordered by the corpus rank
        # of each matched resource's first row.
        per_item_id_hits: list = [[] for _ in items]
        # Parallel state structure: avoids mutating caller-supplied input dicts.
        # Each slot holds (seen_ids, label, shelfmark, ark_id) for item[idx].
        item_state: list = [None] * len(items)

        for idx, item in enumerate(items):
            ark_id = item.get("arkId", "")
            label = item.get("label", "")
            shelfmark = item.get("shelfmark", "")
            qid = item.get("biblissimaQid", "")

            seen_ids: set = set()

            # Strategy 1: probe the atom index with the atoms of each token.
            # Build all possible search tokens from Biblissima data.
            # Client data is unchecked, and only a string has atoms: a token
            # of any other type is dropped rather than compared.
            search_tokens: set = set()
            if isinstance(ark_id, str) and ark_id:
                search_tokens.add(ark_id)
                # Hash without ark: prefix
                ark_hash = ark_id.replace("ark:/43093/", "")
                if ark_hash != ark_id:
                    search_tokens.add(ark_hash)
            if isinstance(qid, str) and qid:
                search_tokens.add(qid)
                # Also match full URL form used in Arches identifiers
                search_tokens.add(f"https://data.biblissima.fr/entity/{qid}")

            portal_hash = item.get("portalHash", "")
            if isinstance(portal_hash, str) and portal_hash:
                search_tokens.add(portal_hash)
                search_tokens.add(f"ark:/43093/{portal_hash}")

            manifest_url = item.get("manifestUrl", "")
            if isinstance(manifest_url, str) and manifest_url:
                search_tokens.add(manifest_url)

            token_atoms: set = set()
            for t in search_tokens:
                token_atoms |= self._identifier_atoms(t)
            for atom in sorted(token_atoms):
                for tile_value, rid in atom_index.get(atom, ()):
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    per_item_id_hits[idx].append((rid, tile_value))
                    matched_rids.add(rid)
            per_item_id_hits[idx].sort(key=lambda hit: corpus_pos[hit[0]])

            # Stash per-item state in parallel structure (not in the input dict).
            item_state[idx] = (seen_ids, label, shelfmark, ark_id)

        # ---------------------------------------------------------------------------
        # Batch-resolve displaynames for all strategy-1 hits in ONE query.
        # ---------------------------------------------------------------------------
        name_by_rid: dict = {}
        if matched_rids:
            for rid, nm in ResourceInstance.objects.filter(
                resourceinstanceid__in=matched_rids
            ).values_list("resourceinstanceid", "name"):
                # Fall back to the resource id when the name is empty, so a
                # duplicate-suggestion row is never blank — the user must be able
                # to tell WHICH existing resource is the potential duplicate
                # (finding #9).
                name_by_rid[str(rid)] = self._displayname_from_i18n(nm) or str(rid)

        # ---------------------------------------------------------------------------
        # Assemble final results per item.
        # ---------------------------------------------------------------------------
        for idx, item in enumerate(items):
            suggestions: list = []
            seen_ids, label, shelfmark, ark_id = item_state[idx]

            # Identifier suggestions (strategy 1) — by corpus rank of the
            # matched resource's first row.
            for rid, tile_value in per_item_id_hits[idx]:
                suggestions.append(
                    {
                        "resourceId": rid,
                        "displayname": name_by_rid.get(rid, ""),
                        "matchType": "identifier",
                        "matchValue": tile_value,
                        "confidence": "high",
                    }
                )

            # Strategies 2 and 3 are skipped only for Components. Components
            # share the parent manuscript's shelfmark, and their displayname
            # embeds that shelfmark too — so an ES match on either field
            # returns sibling-illumination false positives (e.g. "Aggée et
            # Dieu" f.328v matching "Abdias prophétisant" f.323v just because
            # both belong to BnF Latin 40). For Components, only the ARK
            # ifdata identifier (strategy 1) is unique per illumination.
            # Documents AND non-graph dependencies (Place / Person / Group,
            # resolved separately via the dependency-resolution flow) all
            # need label-based ES matching.
            if graph_id != COMPONENT_GRAPH_ID:
                # Strategy 2: ES search by shelfmark (nested strings.string field)
                if shelfmark:
                    self._es_string_search(
                        se, graph_id, shelfmark, "shelfmark", seen_ids, suggestions
                    )

                # Strategy 3: ES search by label/displayname
                if label and len(suggestions) < 3:
                    self._es_string_search(
                        se, graph_id, label, "displayname", seen_ids, suggestions
                    )

            results.append(
                {
                    "index": idx,
                    "key": ark_id or label,
                    "suggestions": suggestions[:5],
                }
            )

        return JsonResponse({"results": results})

    @staticmethod
    def _identifier_atoms(value):
        """The comparable forms of an identifier.

        Two identifiers match when they share an atom: the whole string, the
        hash of an ARK (``ark:/43093/<hash>``, also inside a portal URL), or a
        QID standing alone, or after a slash and before the end, a slash, ``?``
        or ``#``. A QID inside free text is not an atom, and partial strings
        never match: ``Q12`` is not ``Q123``.
        """
        atoms = {value}
        for hash_ in _ARK_RE.findall(value):
            atoms.add(hash_)
        qid = re.search(r"(?:^|/)(Q\d+)(?:[/?#]|$)", value)
        if qid:
            atoms.add(qid.group(1))
        return atoms

    @staticmethod
    def _extract_tile_value(raw_value):
        """Return a plain string from a tile node value.

        If *raw_value* is a dict (Arches i18n format), iterate over languages
        in priority order ``en → fr → de → es → it`` and return the first
        non-empty ``value`` string found (stripped).  For any other truthy
        scalar, return ``str(raw_value).strip()``.  Returns ``""`` for falsy
        inputs or when no language produces a usable value.

        Mirrors the inline i18n block at biblissima_proxy.py ~1551-1559.
        """
        if isinstance(raw_value, dict):
            for lang in ("en", "fr", "de", "es", "it"):
                v = raw_value.get(lang, {})
                if isinstance(v, dict) and v.get("value"):
                    return v["value"].strip()
            return ""
        return str(raw_value).strip() if raw_value else ""

    @staticmethod
    def _displayname_from_i18n(name):
        """Return ``str(name)`` for a truthy I18n field value, else ``""``.

        Accepts any value (dict, str, None) that an Arches I18n name field
        might carry.  Returns ``""`` for falsy inputs.
        """
        return str(name) if name else ""

    @staticmethod
    def _extract_es_displayname(hit):
        """Extract display name from an ES hit."""
        dn = hit.get("_source", {}).get("displayname", [])
        if isinstance(dn, list) and dn:
            return dn[0].get("value", "") if isinstance(dn[0], dict) else str(dn[0])
        if isinstance(dn, str):
            return dn
        return ""

    def _es_string_search(
        self, se, graph_id, search_term, match_type, seen_ids, suggestions
    ):
        """Search ES using nested strings.string field (analyzed text)."""
        try:
            query = {
                "query": {
                    "bool": {
                        "must": [
                            {"term": {"graph_id": graph_id}},
                            {
                                "nested": {
                                    "path": "strings",
                                    "query": {
                                        "bool": {
                                            "should": [
                                                {
                                                    "match_phrase": {
                                                        "strings.string": {
                                                            "query": search_term,
                                                            "boost": 3,
                                                        }
                                                    }
                                                },
                                                {
                                                    "match": {
                                                        "strings.string": {
                                                            "query": search_term,
                                                            "operator": "and",
                                                        }
                                                    }
                                                },
                                            ],
                                            "minimum_should_match": 1,
                                        }
                                    },
                                }
                            },
                        ],
                    }
                },
                "_source": ["displayname"],
                "size": 3,
            }
            es_results = se.search(index="resources", body=query)
            for hit in es_results.get("hits", {}).get("hits", []):
                rid = hit["_id"]
                if rid not in seen_ids:
                    score = hit.get("_score", 0)
                    seen_ids.add(rid)
                    suggestions.append(
                        {
                            "resourceId": rid,
                            "displayname": self._extract_es_displayname(hit),
                            "matchType": match_type,
                            "matchValue": search_term,
                            "confidence": (
                                "high"
                                if score > 8
                                else "medium" if score > 3 else "low"
                            ),
                        }
                    )
        except Exception:
            logger.debug("ES %s search no results for: %s", match_type, search_term)


def _resolve_biblissima_document_type(nature_label):
    """Map Biblissima 'nature de l'élément' label → Arches Document Type valueid.

    Returns (valueid, is_fallback). is_fallback=True signals the UI to flag
    the value as "needs review" (same convention as Component types).
    """
    if nature_label:
        # Exact-match (vs. startswith for Components): nature labels are canonical
        # and have no variant suffixes. Switch to startswith if that ever changes.
        normalized = nature_label.strip().lower()
        if normalized in BIBLISSIMA_DOCUMENT_NATURE_MAP:
            return BIBLISSIMA_DOCUMENT_NATURE_MAP[normalized], False
        logger.warning(
            "Unknown Biblissima document nature: %r — falling back",
            nature_label,
        )
    return DOCUMENT_NATURE_DEFAULT, True


def _attach_document_type(entity, session=None):
    """Resolve P2 nature label and attach Document Type valueid in place.

    Idempotent: safe to call on an entity that already has the fields. Used
    by both BiblissimaEntityView and BiblissimaSearchManuscriptsView so the
    two flows return the same payload shape to the frontend. The label
    lookup is a single cached call (24h TTL on _get_wikibase_entity).
    """
    if entity is None:
        return
    nature_qid = entity.get("documentNatureQid")
    nature_label = entity.get("documentNatureLabel")
    if nature_qid and not nature_label:
        nature_entity = _get_wikibase_entity(nature_qid, session=session)
        if nature_entity:
            nature_label = nature_entity.get("label") or None
            entity["documentNatureLabel"] = nature_label
    type_concept_id, type_is_fallback = _resolve_biblissima_document_type(nature_label)
    entity["documentTypeConceptId"] = type_concept_id
    entity["documentTypeIsFallback"] = type_is_fallback


def _biblissima_type_label(concept_id):
    """Return the display label for a resolved Component type concept."""
    return BIBLISSIMA_TYPE_LABELS.get(concept_id, "")


def _resolve_biblissima_type(typologie="", descriptor="", type_field=""):
    """Resolve a Biblissima illumination to an Arches Type of Component valueid.

    Priority: typologie > descriptor > type_field > default.
    Uses startswith matching for variants (e.g. "initiale ornée (1)").

    Returns ``(valueid, is_fallback)``. ``is_fallback`` is True only when no
    input term matched the mapping at all — distinct from the case where an
    input explicitly says "Enluminure" (which matches the mapping even
    though it happens to share the same valueid as the generic default).
    """
    for term in (typologie, descriptor, type_field):
        if not term:
            continue
        normalized = term.lower().strip()
        # Remove trailing numbering like "(1)", "(2)"
        normalized = re.sub(r"\s*\(\d+\)\s*$", "", normalized)
        # Try exact match first
        if normalized in BIBLISSIMA_TYPE_MAPPING:
            return BIBLISSIMA_TYPE_MAPPING[normalized], False
        # Try startswith match
        for key, valueid in BIBLISSIMA_TYPE_MAPPING.items():
            if normalized.startswith(key):
                return valueid, False
    return BIBLISSIMA_TYPE_DEFAULT, True


def _parse_manuscript_illuminations(html):
    """Parse a Biblissima portal manuscript page and return the illumination list.

    HTML structure (section#illuminations):

        <ul class="list-inline-block-container">
            <li>
                <span class="fa fa-picture-o" ...></span>  <!-- optional icon -->
                <a href=".../ark:/43093/ifdataXXX">Full label with manuscript…</a>
            </li>
            …
        </ul>

    We iterate over every ``<a>`` link pointing at an ``ifdata`` ARK and
    detect the presence of a sibling ``.fa-picture-o`` icon inside the same
    ``<li>`` to flag whether a digitization is available. Dedupes by
    ifdata hash in case the same illumination is rendered twice.
    """
    tree = lxml_html.fromstring(html)
    results = []
    seen_hashes = set()

    for a in tree.xpath('.//a[contains(@href, "/ark:/43093/ifdata")]'):
        href = a.get("href", "")
        m = re.search(r"(ifdata\w+)", href)
        if not m:
            continue
        ifdata_hash = m.group(1)
        if ifdata_hash in seen_hashes:
            continue
        seen_hashes.add(ifdata_hash)

        label = " ".join(a.text_content().split()).strip()

        desc_match = re.match(r"^([^(]+)", label)
        descriptor = desc_match.group(1).strip() if desc_match else label

        folio_match = re.search(r"\bf\.?\s*(\d+\w*)\)?$", label)
        folio = folio_match.group(1) if folio_match else ""

        # "Has image" → look for a `fa-picture-o` icon in the enclosing <li>
        # (or up to 3 ancestors if the portal nests things deeper in future).
        has_image = False
        parent = a.getparent()
        for _ in range(3):
            if parent is None:
                break
            if parent.xpath('.//*[contains(@class, "fa-picture-o")]'):
                has_image = True
                break
            parent = parent.getparent()

        type_concept_id, type_is_fallback = _resolve_biblissima_type(
            descriptor=descriptor
        )

        results.append(
            {
                "ifdataHash": ifdata_hash,
                "arkId": f"ark:/43093/{ifdata_hash}",
                "label": label,
                "descriptor": descriptor,
                "folio": folio,
                "hasImage": has_image,
                "portalUrl": f"{BIBLISSIMA_PORTAL}/{ifdata_hash}",
                "typeConceptId": type_concept_id,
                "typeLabel": _biblissima_type_label(type_concept_id),
                "typeIsFallback": type_is_fallback,
            }
        )
    return results


# Raw parsed illumination lists are cached server-side under this key for
# ``BIBLISSIMA_RAW_CACHE_TTL`` to avoid re-scraping the (slow) portal HTML
# page on every paginated request.
_BIBLISSIMA_RAW_ILLUMINATIONS_CACHE_KEY = "biblissima:illuminations:raw:{portal_hash}"

_DEFAULT_ILLUMINATIONS_PAGE_SIZE = 20
_MAX_ILLUMINATIONS_PAGE_SIZE = 200


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaManuscriptIlluminationsView(View):
    """Scrape Biblissima portal page for a manuscript to list its illuminations.

    Paginated like BiblissimaSearchView so the frontend can render the first
    page quickly and stream the rest in the background with a progress bar.
    Raw parsed illuminations are cached for ``BIBLISSIMA_RAW_CACHE_TTL``
    under the manuscript portal hash so follow-up page requests skip the
    (slow) HTML scrape; one worker scrapes a miss while concurrent callers
    wait for its result, and the lock outlives the request budget under which
    the page is fetched.

    ``get`` is cached by ``cache_page`` on the URL alone, before the session
    and locale middlewares add their ``Vary`` headers: the payload must depend
    neither on the user nor on the active language. A per-user or localised
    field here would be served to every editor.
    """

    @method_decorator(cache_control(private=True))
    @method_decorator(cache_page(3600))
    def get(self, request):
        portal_hash = request.GET.get("portalHash", "").strip()
        if not portal_hash:
            return JsonResponse({"error": "portalHash required"}, status=400)
        if not _PORTAL_HASH_RE.fullmatch(portal_hash):
            return JsonResponse(
                {
                    "error": "invalid portalHash",
                    "message": _("The manuscript identifier is malformed."),
                },
                status=400,
            )

        try:
            page = max(1, int(request.GET.get("page", 1)))
        except ValueError:
            page = 1
        try:
            page_size = int(
                request.GET.get("page_size", _DEFAULT_ILLUMINATIONS_PAGE_SIZE)
            )
        except ValueError:
            page_size = _DEFAULT_ILLUMINATIONS_PAGE_SIZE
        page_size = max(1, min(page_size, _MAX_ILLUMINATIONS_PAGE_SIZE))

        raw_cache_key = _BIBLISSIMA_RAW_ILLUMINATIONS_CACHE_KEY.format(
            portal_hash=portal_hash
        )

        def scrape():
            resp = _bib_request(
                _default_session(),
                f"{BIBLISSIMA_PORTAL}/{portal_hash}",
                timeout=PORTAL_REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            return _parse_manuscript_illuminations(resp.text)

        try:
            with _upstream_budget(VIEW_DEADLINE):
                all_illuminations = get_or_build(
                    raw_cache_key,
                    scrape,
                    _BIBLISSIMA_RAW_CACHE_TTL,
                    lock_timeout=240,
                    wait=10.0,
                )
        except Exception as exc:
            return _biblissima_upstream_error(
                exc, f"Biblissima portal fetch ({portal_hash})"
            )

        total = len(all_illuminations)
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 0

        start = (page - 1) * page_size
        end = start + page_size
        page_illuminations = all_illuminations[start:end]

        return JsonResponse(
            {
                "total": total,
                "page": page,
                "page_size": page_size,
                "total_pages": total_pages,
                "results": page_illuminations,
            }
        )


def _fetch_canvas_dimensions(manifest_url, folio, session=None):
    """Fetch a source IIIF manifest and return the target canvas info.

    Canvas matching is done by **folio** — Biblissima portal pages expose
    the folio label (e.g. ``"323v"``) and IIIF manifests carry it in
    ``canvas.label``, so this join works for any IIIF-conformant provider
    (Gallica, e-codices, DigiVatLib, Bodleian, Morgan, …) without
    per-provider special casing. First canvas is used as a last-resort
    fallback so the Location annotation still lands on *some* page rather
    than failing silently.

    Also extracts the image service URL from
    ``canvas.images[0].resource.service`` and derives a provider-agnostic
    thumbnail URL via the IIIF Image API pattern
    (``/full/200,/0/default.jpg``).

    Cached under ``(manifest_url, folio)``.

    Returns::

        {
            "canvasId": str,
            "canvasWidth": int,
            "canvasHeight": int,
            "thumbnailUrl": str,   # empty if the canvas has no image service
        }

    or ``{}`` on any failure.
    """
    if not manifest_url:
        return {}
    cache_key = stable_cache_key(
        "biblissima:manifest-canvas", manifest_url, folio or ""
    )
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    # Optional data: use the no-retry best-effort session and a SHORT connect
    # timeout so an unreachable IIIF host fails in ~IIIF_CONNECT_TIMEOUT s
    # rather than blocking this request for minutes. The read timeout stays
    # generous for large-but-reachable manifests. A caller may still pass an
    # explicit session (e.g. in tests) to override.
    #
    # The URL is the one Wikibase gives for the manuscript (P196), i.e. a third
    # party's string reaching an outbound GET, so the fetch is guarded: the SSRF
    # check covers the redirect chain, not only the URL we were handed, and the
    # body is read under a cap. A rejection degrades to {} like any other failure.
    try:
        resp = _bib_request(
            session or _get_besteffort_session(),
            manifest_url,
            guarded=True,
            headers={"Accept": "application/ld+json, application/json"},
            timeout=(IIIF_CONNECT_TIMEOUT, IIIF_REQUEST_TIMEOUT),
        )
        resp.raise_for_status()
        manifest = resp.json()
    except UnsafeURLError as exc:
        logger.warning("Refusing Biblissima manifest URL %s: %s", manifest_url, exc)
        return {}
    except Exception as exc:
        logger.warning("Biblissima manifest fetch failed for %s: %s", manifest_url, exc)
        return {}

    folio_norm = (folio or "").strip().lstrip("f.").strip().lower()

    target = None
    for seq in manifest.get("sequences", []):
        for canvas in seq.get("canvases", []) or []:
            if not folio_norm:
                continue
            raw_label = canvas.get("label", "") or ""
            if isinstance(raw_label, list):
                raw_label = " ".join(str(x) for x in raw_label)
            if folio_norm in str(raw_label).lower():
                target = canvas
                break
        if target:
            break

    if target is None:
        seqs = manifest.get("sequences") or []
        if seqs:
            canvases = seqs[0].get("canvases") or []
            if canvases:
                target = canvases[0]
                logger.info(
                    "Biblissima canvas match fallback to first canvas for "
                    "manifest=%s folio=%r",
                    manifest_url,
                    folio,
                )
    if target is None:
        logger.warning("Biblissima manifest has no canvases: %s", manifest_url)
        return {}

    # Derive the image service URL from the first image on this canvas.
    service_id = ""
    for img in target.get("images", []) or []:
        resource = img.get("resource") or {}
        service = resource.get("service") or {}
        if isinstance(service, list):
            service = service[0] if service else {}
        if isinstance(service, dict):
            service_id = service.get("@id") or ""
            if service_id:
                break

    result = {
        "canvasId": target.get("@id", ""),
        "canvasWidth": int(target.get("width") or 0),
        "canvasHeight": int(target.get("height") or 0),
        "thumbnailUrl": _iiif_thumbnail_from_service(service_id),
        # The Image Service URL is what Arches' annotation viewer
        # expects in the `canvas` property of a GeoJSON feature — NOT
        # the Presentation API canvas @id. The viewer uses it to build
        # IIIF Image API tile requests for the Leaflet layer.
        "imageServiceUrl": service_id,
    }
    cache.set(cache_key, result, _BIBLISSIMA_RAW_CACHE_TTL)
    return result


def _iiif_thumbnail_from_service(service_id, width=200):
    """Build a provider-agnostic IIIF Image API thumbnail URL.

    Works against any IIIF Image API 2.x / 3.x compliant service: Gallica,
    e-codices, DigiVatLib, Bodleian, Morgan, … — they all answer to
    ``{service_id}/full/{w},/0/default.jpg``.
    """
    if not service_id:
        return ""
    return f"{service_id.rstrip('/')}/full/{width},/0/default.jpg"


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaIlluminationDetailView(View):
    """Scrape a single illumination page from the Biblissima portal.

    Uses lxml.html + CSS selectors to walk the portal's stable DOM:

        <section id="presentation">
            <h1>Full name with manuscript info</h1>
            <ul class="description">
                <li><strong>Type :</strong><span>enluminure</span></li>
                <li><strong>Feuillet / page :</strong><span>323v</span></li>
                <li><strong>Descripteurs :</strong>
                    <span><a href="…/desc…">prophète</a>, …</span></li>
                <li><strong>Manuscrit :</strong>
                    <span><a href="…/mdata…">Paris. BnF…</a></span></li>
                …
            </ul>
        </section>

    Provider-agnostic by design: the source IIIF manifest URL is read
    from the ``data-manifest`` attribute on the ``.numerisation-iiif``
    link (Biblissima exposes this regardless of the origin provider —
    Gallica, e-codices, DigiVatLib, …), and ``_fetch_canvas_dimensions``
    derives the canvas dimensions + a IIIF-Image-API thumbnail without any
    per-provider special casing.
    """

    # Portal <strong> label → normalized result key. Exact-match only,
    # so there's no more risk of "Type" accidentally swallowing
    # "Typologie". Both French and English labels are listed — the same
    # parser runs against /fr/ and /en/ variants of the portal page.
    _FIELD_MAP = {
        # French labels (from /fr/ ark:/... pages)
        "Type": "type",
        "Feuillet / page": "folio",
        "Typologie": "typologie",
        "Technique": "technique",
        "Date de fabrication": "date",
        "Manuscrit": "manuscript",
        "Texte": "text",
        "Rubrique": "rubric",
        "Lieu de fabrication": "location",
        # English labels (from /en/ ark:/... pages) — same internal keys
        "Folio / page": "folio",
        "Date of Origin": "date",
        "Manuscript": "manuscript",
        "Text": "text",
        "Rubric": "rubric",
        "Place of Origin": "location",
    }

    def _parse_page(self, html):
        """Extract structured fields from a single portal HTML document.

        Returns a plain dict of scraped values. Language-agnostic: runs on
        either the ``/fr/`` or ``/en/`` variant of an illumination page —
        the same DOM structure, only the <strong> field labels differ
        (handled by ``_FIELD_MAP``).
        """
        tree = lxml_html.fromstring(html)
        page = {}

        # h1 inside the presentation section (full name with manuscript
        # + folio tail). Biblissima doesn't translate the title, so the
        # FR and EN versions return the same string here.
        h1 = tree.xpath('.//section[@id="presentation"]//h1')
        if h1:
            title = " ".join(h1[0].text_content().split()).strip()
            if title:
                page["pageTitle"] = title
                page["label"] = title

        # Presentation field list.
        for li in tree.xpath('.//section[@id="presentation"]//li'):
            strong_el = li.xpath(".//strong")
            if not strong_el:
                continue
            strong_text = strong_el[0].text_content()
            label_text = strong_text.replace(":", "").strip()
            key = self._FIELD_MAP.get(label_text)
            if key is None:
                continue
            span = li.xpath(".//span")
            if span:
                value = " ".join(span[0].text_content().split()).strip()
            else:
                full = li.text_content()
                value = full.replace(strong_text, "", 1)
                value = " ".join(value.split()).strip(" :")
            if value:
                page[key] = value

        # Iconographic descriptor links — scoped to the presentation
        # section so we don't pick up stray `desc` ARKs elsewhere.
        descriptor_links = []
        seen_uris = set()
        for a in tree.xpath(
            './/section[@id="presentation"]' '//a[contains(@href, "/ark:/43093/desc")]'
        ):
            # Canonicalize: the portal HTML is not a stable contract —
            # rebuild the ARK from the hash so widget-written and
            # import-written URLs stay byte-identical.
            match = re.search(r"(desc[0-9a-f]{40})", a.get("href") or "")
            if not match:
                continue
            uri = f"{BIBLISSIMA_PORTAL}/{match.group(1)}"
            if uri in seen_uris:
                continue
            seen_uris.add(uri)
            label = " ".join(a.text_content().split()).strip()
            descriptor_links.append({"label": label, "uri": uri})
        if descriptor_links:
            page["descriptorLinks"] = descriptor_links

        # Parent manuscript ARK — first <a> pointing at an mdata ARK.
        for a in tree.xpath('.//a[contains(@href, "/ark:/43093/mdata")]'):
            m = re.search(r"(mdata\w+)", a.get("href", ""))
            if m:
                page["manuscriptHash"] = m.group(1)
                page["manuscriptArk"] = f"ark:/43093/{m.group(1)}"
                break

        # Mandragore cross-reference.
        for a in tree.xpath('.//a[contains(@href, "mandragore.bnf.fr")]'):
            m = re.search(r"mandragore\.bnf\.fr/ark:/12148/(\w+)", a.get("href", ""))
            if m:
                page["mandragoreArk"] = f"ark:/12148/{m.group(1)}"
                break

        # Source IIIF manifest — clean URL via ``data-manifest`` on the
        # IIIF drag-and-drop link, with fallback on the companion
        # ``<input id="iiifUrl">``.
        for a in tree.xpath(
            './/div[contains(@class, "numerisation-iiif")]//a[@data-manifest]'
        ):
            mu = (a.get("data-manifest") or "").strip()
            if mu:
                page["manifestUrl"] = mu
                break
        if "manifestUrl" not in page:
            for inp in tree.xpath('.//input[@id="iiifUrl"]'):
                mu = (inp.get("value") or "").strip()
                if mu:
                    page["manifestUrl"] = mu
                    break

        return page

    @method_decorator(cache_control(private=True))
    @method_decorator(cache_page(3600))
    def get(self, request, ifdata_hash):
        """Fetch the /fr/ and /en/ portal pages in sequence, merge, enrich.

        Biblissima only translates a handful of fields between the two
        locale variants (notably ``Date de fabrication`` → ``Date of
        Origin`` — English dates feed straight into ``edtf`` without
        custom French-idiom handling). Everything else (titles,
        descriptors, place names, etc.) is the same French content on
        both pages, so we prefer the French values for them.

        The /en/ fetch is best-effort: if it fails the French-only
        result is returned and date parsing may degrade for century
        idioms, but the create step still works. Its failure makes the
        answer ``partial``, like a failed manuscript lookup; a failed
        fetch of the third-party IIIF manifest does not.

        Cached by ``cache_page`` on the URL alone, before the session and locale
        middlewares add their ``Vary`` headers: the payload must depend neither
        on the user nor on the active language. A per-user or localised field
        here would be served to every editor.
        """
        if not _IFDATA_HASH_RE.fullmatch(ifdata_hash):
            return JsonResponse({"error": "invalid identifier"}, status=400)

        with _upstream_budget(VIEW_DEADLINE) as budget:
            session = _default_session()
            try:
                fr_resp = _bib_request(
                    session,
                    f"{BIBLISSIMA_PORTAL}/{ifdata_hash}",
                    timeout=PORTAL_REQUEST_TIMEOUT,
                )
                fr_resp.raise_for_status()
            except Exception as exc:
                return _biblissima_upstream_error(
                    exc, f"Biblissima illumination fetch ({ifdata_hash})"
                )

            fr_page = self._parse_page(fr_resp.text)

            # /en/ page — best effort, but loud on failure: when it does
            # fail we lose the date parsing path (edtf doesn't understand
            # French century idioms), so the operator should know.
            en_page = {}
            try:
                en_resp = _bib_request(
                    session,
                    f"{BIBLISSIMA_PORTAL_EN}/{ifdata_hash}",
                    timeout=PORTAL_REQUEST_TIMEOUT,
                )
                if en_resp.ok:
                    en_page = self._parse_page(en_resp.text)
                else:
                    logger.warning(
                        "Biblissima /en/ fetch returned %s for %s — date "
                        "parsing will fall back to French and likely fail",
                        en_resp.status_code,
                        ifdata_hash,
                    )
            except Exception as exc:
                logger.warning(
                    "Biblissima /en/ fetch raised for %s: %s — date "
                    "parsing will fall back to French and likely fail",
                    ifdata_hash,
                    exc,
                )

            # Merge: start from the French scrape, then prefer the English
            # value only for fields Biblissima actually translates. Date is
            # the one that matters — the edtf parser handles English
            # natural language ("13th century") natively.
            result = dict(fr_page)
            result["ifdataHash"] = ifdata_hash
            result["arkId"] = f"ark:/43093/{ifdata_hash}"
            result["portalUrl"] = f"{BIBLISSIMA_PORTAL}/{ifdata_hash}"
            if en_page.get("date"):
                result["date"] = en_page["date"]

            # Resolve the Component type: typologie > descriptor from label
            # > raw Type field > default.
            typologie = result.get("typologie", "")
            descriptor = ""
            if result.get("label"):
                desc_match = re.match(r"^([^(]+)", result["label"])
                if desc_match:
                    descriptor = desc_match.group(1).strip()
            type_field = result.get("type", "")
            type_concept_id, type_is_fallback = _resolve_biblissima_type(
                typologie, descriptor, type_field
            )
            result["typeConceptId"] = type_concept_id
            result["typeLabel"] = _biblissima_type_label(type_concept_id)
            result["typeIsFallback"] = type_is_fallback

            # Parse the date string (English preferred, French fallback)
            # into ISO bounds + century concept list so the create step
            # doesn't have to redo the work. ``centuryConcept`` is a list
            # because cross-century ranges (e.g. ``1290-1310``) cover more
            # than one period concept.
            if result.get("date"):
                start_iso, end_iso, centuries = parse_historical_date(result["date"])
                if start_iso:
                    result["dateStart"] = start_iso
                if end_iso:
                    result["dateEnd"] = end_iso
                if centuries:
                    result["centuryConcept"] = centuries

            # Canvas dimensions + thumbnail via one cached fetch of the
            # third-party manifest, on the no-retry best-effort session.
            if result.get("manifestUrl"):
                canvas_info = _fetch_canvas_dimensions(
                    result["manifestUrl"], result.get("folio", "")
                )
                if canvas_info:
                    result.update(canvas_info)

            # Manuscript-level enrichment (biblissimaQid, shelfmark,
            # collection / location / parent institution chain). Without
            # it, items added via this single-illumination path land in
            # step 3 with no parent QID and the parent-resolver falls
            # back to the orphan bucket. Mirrors the descriptor-search
            # path which calls _enrich_canvases on its page slice.
            if result.get("manuscriptArk"):
                manifest_before = result.get("manifestUrl")
                _enrich_canvases([result], session=session)
                # _enrich_canvases overwrites ``manifestUrl`` with the
                # Wikibase claim, which can be empty when the entity
                # lookup fails. Keep the value scraped from the portal
                # in that case so downstream consumers still resolve.
                if not result.get("manifestUrl") and manifest_before:
                    result["manifestUrl"] = manifest_before

        return _budgeted_answer(result, budget)


_MAX_CANVAS_SIDE = 10**9


def _canvas_side(value, default):
    """A canvas side in pixels: *value* when it is a positive whole number, else *default*."""
    if isinstance(value, bool):
        return default
    try:
        if isinstance(value, float) and not value.is_integer():
            return default
        side = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return side if 0 < side <= _MAX_CANVAS_SIDE else default


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaCreateResourceView(View):
    """Create one Arches resource per POST — the only write-path view.

    Expected body::

        {
            "resourceType": "Document" | "Component" | "Place" | "Group" | "Person",
            "transactionId": <workflow uuid | null>,
            "biblissimaData": { ... ko.toJS(item) ... },
            "dependencies": {
                "parentDocument":   <uuid>,      // Component only, required
                "project":          <uuid>,      // optional
                "productionPlace":  <uuid>,      // Component → Production.Place
                "currentLocation":  <uuid>,      // Document → currentLocation
                "currentOwner":     [<uuid>],    // Document → Owner
                "productionActors": [<uuid>]
            },
            "conceptMappings": { "type": <concept id> }
        }

    Dispatch:

    ``transactionId`` is the workflow id, the transaction id of every edit-log
    row of the request, dependencies included (Arches' convention, so a Quit of
    the workflow reverses what it created). It must be a UUID (400) and not
    another user's (403, ``workflow_transaction``); absent, the request gets a
    fresh one.

    - ``Place | Group | Person`` → ``_create_dependency_resource`` (lightweight
      name + optional ``memberOf`` / ``location``). Called recursively by
      the frontend cascade, so parent deps are always created first.
    - ``Document`` → ``_create_document_tiles``.
    - ``Component`` → ``_create_component_tiles``.

    Validation and ``pre_tile_save`` run before the write transaction opens
    (see ``_stage_tiles``); the writes themselves run in one
    ``transaction.atomic()``. ES indexing is deferred until after the commit
    — a rollback therefore leaves no orphan ES docs.

    The created resource's own tiles are bulk-inserted, not saved through
    ``Tile.save()``: Arches provisional edits do not apply to them, a Resource
    Editor's write is authoritative at once, and their edit log names the
    requesting user. A project named by a create request must be one the
    requesting user may edit (Arches' per-record edit rule); otherwise the
    request fails as if the project did not exist. The project link
    (``_link_to_project``, ``_link_to_project_batch``) and
    ``BiblissimaAddAltNameView`` save through
    ``Tile.save()`` without a user, so provisional edits do not apply there
    either; ``_attribute_tile_save`` then names the requesting user on the
    edit-log rows those saves wrote. The endpoints are restricted to
    the group « Resource Editor ».
    """

    # Graph ID mapping for all supported resource types
    GRAPH_IDS = {
        "Document": DOCUMENT_GRAPH_ID,
        "Component": COMPONENT_GRAPH_ID,
        "Place": PLACE_GRAPH_ID,
        "Group": GROUP_GRAPH_ID,
        "Person": PERSON_GRAPH_ID,
    }

    def post(self, request):
        import json

        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        resource_type = body.get("resourceType", "Document")
        try:
            transaction_id = workflow_transaction(
                body.get("transactionId"), request.user
            )
        except WorkflowTransactionError as exc:
            return JsonResponse({"error": str(exc)}, status=exc.status)
        bbma_data = body.get("biblissimaData", {})
        dependencies = body.get("dependencies", {})
        concept_mappings = body.get("conceptMappings", {})

        graph_id = self.GRAPH_IDS.get(resource_type)
        if not graph_id:
            return JsonResponse(
                {"error": f"Unknown resourceType: {resource_type}"}, status=400
            )

        # Dependency types (Place/Group/Person): lightweight creation with just a name
        if resource_type in ("Place", "Group", "Person"):
            return self._create_dependency_resource(
                graph_id, resource_type, bbma_data, request.user, transaction_id
            )

        try:
            resource_id, created_deps = self._create_resource(
                graph_id=graph_id,
                resource_type=resource_type,
                transaction_id=transaction_id,
                bbma_data=bbma_data,
                dependencies=dependencies,
                concept_mappings=concept_mappings,
                user=request.user,
            )
        except WriteDeadlineExceeded as exc:
            logger.warning("Biblissima create abandoned: %s", exc.__cause__)
            return JsonResponse({"error": str(exc)}, status=504)
        except DependencyError as exc:
            logger.warning("Biblissima create rejected: %s", exc)
            return JsonResponse({"error": _dependency_error_message(exc)}, status=400)
        except ValueError:
            logger.warning("Biblissima create rejected", exc_info=True)
            return JsonResponse({"error": _("Invalid Biblissima data.")}, status=400)
        except Exception:
            logger.exception("Failed to create resource from Biblissima data")
            return JsonResponse({"error": _("Resource creation failed.")}, status=500)

        return JsonResponse(
            {
                "resourceId": str(resource_id),
                "createdDependencies": created_deps,
            }
        )

    def _create_dependency_resource(
        self, graph_id, resource_type, bbma_data, user, transaction_id=None
    ):
        """Create a Place/Group/Person resource with its name and relationships.

        Its edit-log rows carry *transaction_id* (the workflow id), else a fresh one.

        A Place given ``biblissimaQid`` also receives its GeoNames identifier
        and point when Wikibase has them (``_stage_place_geo``, best-effort).
        The edit log attributes the created tiles to *user*.
        """
        from django.db import transaction
        from arches.app.datatypes.datatypes import DataTypeFactory
        from arches.app.models.resource import Resource

        label = (bbma_data.get("label") or "").strip()
        if not label:
            return JsonResponse({"error": "Missing label for dependency"}, status=400)

        name_conf = DEP_NAME_CONFIG[graph_id]
        member_of_id = bbma_data.get("memberOf")
        location_id = bbma_data.get("location")

        try:
            self._tile_buffer = []
            resource_instance = ResourceInstance(graph_id=graph_id)
            resource_id = resource_instance.resourceinstanceid

            # Name tile
            self._create_tile(
                name_conf["ng"],
                resource_id,
                {
                    name_conf["label"]: self._i18n_string(label),
                    name_conf["language"]: self._concept_list([CONCEPT_FRENCH]),
                    name_conf["type"]: self._concept_list([CONCEPT_PREFERRED_TERMS]),
                },
            )

            # Group: Member of (parent group)
            if resource_type == "Group" and member_of_id:
                self._create_tile(
                    GROUP_MEMBER_OF_NG,
                    resource_id,
                    {
                        GROUP_MEMBER_OF_NODE: self._resource_instance_ref(member_of_id),
                    },
                )

            # Group: Location (place)
            if resource_type == "Group" and location_id:
                self._create_tile(
                    GROUP_LOCATION_NG,
                    resource_id,
                    {
                        GROUP_LOCATION_NODE: self._resource_instance_list(location_id),
                    },
                )

            serialized_graph = Resource(graph_id=graph_id).get_serialized_graph() or {}
            nodes_by_id = self._nodes_by_id(serialized_graph)
            factory = DataTypeFactory()
            with upstream_budget(settings.BIBLISSIMA_WRITE_ITEM_DEADLINE, kind="write"):
                self._stage_tiles(self._tile_buffer, nodes_by_id, factory)
                if resource_type == "Place":
                    self._stage_place_geo(
                        resource_id,
                        bbma_data.get("biblissimaQid"),
                        nodes_by_id,
                        factory,
                    )

            with transaction.atomic():
                resource_instance.save()
                resource = Resource.objects.select_related("graph__publication").get(
                    pk=resource_id
                )
                resource.serialized_graph = serialized_graph
                self._flush_tile_buffer(
                    resource, user=user, default_transaction_id=transaction_id
                )

            # Route through the defer seam (post-commit; honors
            # BIBLISSIMA_ASYNC_INDEXING) rather than an inline resource.index().
            self._defer_indexing(resource_ids=[str(resource_id)])
        except Exception:
            logger.exception("Failed to create %s dependency", resource_type)
            return JsonResponse(
                {"error": f"{resource_type} creation failed"}, status=500
            )

        return JsonResponse(
            {
                "resourceId": str(resource_id),
                "displayname": label,
            }
        )

    def _create_resource(
        self,
        graph_id,
        resource_type,
        transaction_id,
        bbma_data,
        dependencies,
        concept_mappings,
        user,
    ):
        """Create a resource with all its tiles from Biblissima data.

        Dependency checks, tile building and staging (validation and
        ``pre_tile_save``, which may fetch a IIIF manifest over HTTP) run
        before any transaction opens. A IIIF manifest imported by
        ``pre_tile_save`` is committed on its own and stays if the create then
        fails. The resource row, its tiles, their edit log and the project
        link are then written in one ``transaction.atomic()``; a failure rolls
        all of them back. Elasticsearch indexing runs after the commit. A
        missing *transaction_id* is replaced by a fresh one shared by every
        edit-log row of the create.

        Tiles are buffered and flushed via two bulk INSERTs (tiles +
        edit_log) plus a single ``save_descriptors`` UPDATE on the
        resource. The standard ``Tile.save()`` path would otherwise
        reload the published graph, run the function-runner, and
        re-save descriptors **per tile** — measured at ~387 SQL queries
        for a single Component create against ~30-50 with this path.
        """
        from django.db import transaction
        from arches.app.datatypes.datatypes import DataTypeFactory
        from arches.app.models.resource import Resource

        transaction_id = transaction_id or uuid.uuid4()
        self._tile_buffer = []

        valid_dep_ids = self._precollect_valid_dep_ids([{"dependencies": dependencies}])
        self._assert_deps_exist(dependencies, valid_dep_ids)
        project_id = dependencies.get("project")
        if project_id:
            if not isinstance(project_id, str):
                raise ProjectError(
                    f"Project {project_id!r} is not a valid resource id; "
                    "cannot link."
                )
            project_id = project_id.strip()
            if project_id and project_id not in valid_dep_ids:
                raise ProjectError(f"Project {project_id} does not exist; cannot link.")
            if project_id and not _can_edit(user, project_id):
                raise ProjectError(
                    f"Project {project_id} is not editable; cannot link."
                )

        created_deps = {"places": {}, "persons": {}, "groups": {}}
        resource_instance = ResourceInstance(graph_id=graph_id)
        resource_id = resource_instance.resourceinstanceid

        serialized_graph = Resource(graph_id=graph_id).get_serialized_graph() or {}
        with _item_write_budget():
            if resource_type == "Document":
                self._create_document_tiles(
                    resource_id,
                    transaction_id,
                    bbma_data,
                    dependencies,
                    concept_mappings,
                    created_deps,
                )
            else:
                self._create_component_tiles(
                    resource_id,
                    transaction_id,
                    bbma_data,
                    dependencies,
                    concept_mappings,
                    created_deps,
                )
            self._stage_tiles(
                self._tile_buffer,
                self._nodes_by_id(serialized_graph),
                DataTypeFactory(),
            )

        with transaction.atomic():
            resource_instance.save()
            resource = Resource.objects.select_related("graph__publication").get(
                pk=resource_id
            )
            resource.serialized_graph = serialized_graph
            self._flush_tile_buffer(resource, user, transaction_id)

            # The project link writes a tile on the project through
            # Tile.save(), after the flush of this resource's own tiles.
            if project_id:
                self._link_to_project(resource_id, project_id, transaction_id, user)

        # The project tile is saved with index=False, so the project is
        # re-indexed here with the new resource.
        index_ids = [str(resource_id)]
        if project_id:
            index_ids.append(str(project_id))
        self._defer_indexing(resource_ids=index_ids)

        return resource_id, created_deps

    def _precollect_valid_dep_ids(self, items):
        """ONE ResourceInstance.objects.filter across the given items: the set
        of dependency resource ids that actually exist. A dependency ref not in
        this set is a dangling relationship; the caller turns it into a clean
        failure instead of a silently committed R2R row with a NULL to_graphid
        (strict=False in _validate_tiles does NOT catch it).

        Shared by the unitary create path (one item) and BiblissimaCreateAllView
        (the whole batch). For the batch, this snapshots existence BEFORE Pass 1,
        so an intra-batch dependency (a resource created earlier in the same
        batch referenced by a later item) is NOT resolvable here and would be
        flagged dangling. This is correct for the current single-graph create-all
        design, where any cross-resource parent target was created by a prior
        already-committed call."""
        candidate = set()
        for item in items:
            deps = item.get("dependencies") or {}
            for v in deps.values():
                for one in v if isinstance(v, list) else [v]:
                    if isinstance(one, str) and one.strip():
                        candidate.add(one.strip())
            # The project id is a dependency too: existence-check it in the same
            # single query so a dangling project becomes a clean failure (its
            # FK-to-nonexistent-project Tile would otherwise raise an
            # IntegrityError at write time).
            proj = deps.get("project")
            if isinstance(proj, str) and proj.strip():
                candidate.add(proj.strip())
        well_formed = set()
        for cid in candidate:
            try:
                uuid.UUID(cid)
                well_formed.add(cid)
            except (ValueError, TypeError):
                pass
        if not well_formed:
            return set()
        return {
            str(v)
            for v in ResourceInstance.objects.filter(
                resourceinstanceid__in=well_formed
            ).values_list("resourceinstanceid", flat=True)
        }

    def _assert_deps_exist(self, deps, valid_dep_ids):
        """Raise ValueError if any dependency ref is not a confirmed-existing
        string uuid.

        A malformed ref (a non-string value such as a number, dict, ...) also
        raises, so it becomes a clean failure instead of a downstream
        DataError/500 when it is coerced with ``str()`` into a resource_x_resource
        row. ``None`` and blank strings mean 'no dependency' and are skipped.

        'project' is excluded here; it is existence-checked explicitly by each
        caller (a Tile FK to a nonexistent project would otherwise raise an
        IntegrityError at write time)."""
        for key, v in (deps or {}).items():
            if key == "project":
                continue
            for one in v if isinstance(v, list) else [v]:
                if one is None:
                    continue
                if isinstance(one, str):
                    if not one.strip():
                        continue
                    if one.strip() not in valid_dep_ids:
                        raise DependencyError(
                            f"Dependency {one} for '{key}' does not exist; "
                            "cannot link a dangling relationship."
                        )
                else:
                    raise DependencyError(
                        f"Dependency {one!r} for '{key}' is not a valid "
                        "resource id; cannot link."
                    )

    def _create_tile(
        self,
        nodegroup_id,
        resource_id,
        data,
        transaction_id=None,
        parenttile=None,
    ):
        """Stage a tile in ``self._tile_buffer`` for bulk insert.

        Returns the in-memory ``TileModel`` so it can be referenced
        as ``parenttile`` of subsequent tiles — the UUID is generated
        eagerly here, before any DB write, so child tiles created
        later in the same flow can point at this one's pk.

        ``TileModel`` (the underlying ORM model) is used instead of
        ``Tile`` (the proxy) because ``Tile.__init__`` calls
        ``load_serialized_graph()``, which lazy-fetches the
        resourceinstance + graph + graphs_x_published_graphs +
        published_graphs (4 SELECTs **per tile instantiation**). With
        ~28 tiles per resource that adds ~112 SQL queries per create
        for no benefit, since bulk_create skips ``Tile.save()`` and
        therefore never needs ``serialized_graph``.

        The buffer is initialized in ``_create_resource`` /
        ``_create_dependency_resource`` and flushed via
        ``_flush_tile_buffer`` before the enclosing transaction
        commits. ``parenttile`` must still be set whenever the
        nodegroup has a ``parentnodegroup`` in the graph — otherwise
        Arches can't reconstruct the tile hierarchy and the card UI
        shows empty sub-cards.

        ``sortorder`` is assigned as an incrementing counter per
        (resource_id, nodegroup_id) pair so that sibling tiles of a
        cardinality-n card have distinct, stable orderings in the card
        UI. ``bulk_create`` bypasses ``TileModel.save()``'s
        ``set_next_sort_order()``, so we must track it here. A single
        tile gets sortorder=0; two siblings get 0 and 1, etc.
        """
        # sortorder = number of prior sibling tiles for this (resource,
        # nodegroup) pair. Tracked with an incremental per-key counter rather
        # than rescanning the whole buffer on every call (which is O(T^2) over a
        # large batch). The counter is reset whenever the buffer is empty — i.e.
        # exactly where each build path resets ``self._tile_buffer = []`` before
        # staging a fresh resource's / batch's tiles.
        if not self._tile_buffer:
            self._sortorder_by_key = {}
        counts = getattr(self, "_sortorder_by_key", None)
        if counts is None:
            counts = self._sortorder_by_key = {}
        sort_key = (str(resource_id), str(nodegroup_id))
        sortorder = counts.get(sort_key, 0)
        counts[sort_key] = sortorder + 1
        tile = TileModel(
            tileid=uuid.uuid4(),
            nodegroup_id=nodegroup_id,
            resourceinstance_id=resource_id,
            data=data,
            sortorder=sortorder,
        )
        if parenttile is not None:
            tile.parenttile = parenttile
        # Plain attribute; bulk_create ignores it. _flush_tile_buffer
        # reads it when building the matching EditLog row so each tile
        # keeps its caller-supplied transactionid.
        tile._mspectrum_transaction_id = transaction_id
        self._tile_buffer.append(tile)
        return tile

    def _validate_tiles(self, tiles, nodes_by_id, factory):
        """Tier-2 validate-net: run ``datatype.validate()`` on every (tile, node).

        There used to be a batched pre-confirmation of concept valueids here,
        short-circuiting the per-value DB lookup arches does. It went away with
        the concept datatype: ``_concept_list`` now resolves every value from a
        list item that has to exist for the resolution to have succeeded at all,
        so there is nothing left to pre-confirm.

        Raises ``TileValidationError`` on any ERROR-level result.
        ``strict=False`` avoids the per-ref existence check on
        resource-instance datatypes.
        """
        from arches.app.models.tile import TileValidationError
        from types import SimpleNamespace

        for tile in tiles:
            for nodeid, value in tile.data.items():
                node = nodes_by_id.get(str(nodeid))
                if node is None:
                    continue
                datatype = factory.get_instance(node["datatype"])
                node_ns = SimpleNamespace(**node)
                errors = datatype.validate(
                    value, node=node_ns, strict=False, request=None
                )
                for err in errors or []:
                    if err.get("type") == "ERROR":
                        raise TileValidationError(err.get("message", ""))

    def _run_hook(self, tiles, nodes_by_id, factory, method_name):
        """Replay a datatype hook the bulk write skips, named by *method_name*.

        ``pre_tile_save`` / ``post_tile_save`` run for every (tile, node), as
        ``Tile.save()`` runs them:

        - ``pre_tile_save``: IIIF manifest import rewrites the URL to
          ``/manifest/{globalid}`` so Mirador can serve external manifests.
        - ``post_tile_save``: R2R relationship creation via the Arches SQL
          function that populates ``resource_x_resource``.

        ``after_update_all`` is called as ``method(tile=tile)``, once per
        datatype of a tile. ``Tile.after_update_all()`` calls it once per
        node of the nodegroup; the hook only receives the tile, so a datatype
        present on several nodes would do the same work several times (the
        geojson datatype refreshes ``geojson_geometries`` for the whole tile).
        """
        for tile in tiles:
            replayed_datatypes = set()
            for nodeid in list(tile.data.keys()):
                node = nodes_by_id.get(str(nodeid))
                if node is None:
                    continue
                if method_name == "after_update_all":
                    if node["datatype"] in replayed_datatypes:
                        continue
                    replayed_datatypes.add(node["datatype"])
                datatype = factory.get_instance(node["datatype"])
                method = getattr(datatype, method_name)
                if method_name == "post_tile_save":
                    method(tile, nodeid, request=None)
                elif method_name == "after_update_all":
                    method(tile=tile)
                else:
                    method(tile, nodeid)

    @staticmethod
    def _nodes_by_id(serialized_graph):
        """Nodes of a serialized graph keyed by their id as a string."""
        return {str(n["nodeid"]): n for n in (serialized_graph or {}).get("nodes", [])}

    def _stage_tiles(self, tiles, nodes_by_id, factory):
        """Validate *tiles* and run their ``pre_tile_save`` hooks.

        Runs before the write transaction opens, never inside it:
        ``pre_tile_save`` on a IIIF manifest node fetches the manifest over
        HTTP (per-host throttled, and without retries under a write budget),
        and a transaction held open meanwhile keeps its connection and row
        locks. Writes nothing to
        the resource tables. Raises what the validators and hooks raise
        (``TileValidationError``, ``requests.HTTPError``, ``UnsafeURLError``…).
        """
        self._validate_tiles(tiles, nodes_by_id, factory)
        self._run_hook(tiles, nodes_by_id, factory, "pre_tile_save")

    def _place_geo_tiles(self, resource_id, geo, parts):
        """Buffer the GeoNames tiles of *geo* on a Place, for the *parts* named.

        ``identifier``: value ``https://www.geonames.org/<id>/``, source
        Geonames, type record identifier. ``location``: a FeatureCollection
        holding one WGS84 Point in "Literal location". A part *geo* has no
        value for is not buffered. Each tile carries its part name as
        ``_mspectrum_place_part``. Returns the names of the parts buffered.
        """
        buffered = []
        if "identifier" in parts and geo.get("geonamesId"):
            tile = self._create_tile(
                PLACE_IDENTIFIER_NG,
                resource_id,
                {
                    PLACE_IDENTIFIER_VALUE: self._i18n_string(
                        f"https://www.geonames.org/{geo['geonamesId']}/"
                    ),
                    PLACE_IDENTIFIER_SOURCE: self._concept_list(
                        [CONCEPT_SOURCE_GEONAMES]
                    ),
                    PLACE_IDENTIFIER_TYPE: self._concept_list([CONCEPT_RECORD_ID]),
                },
            )
            tile._mspectrum_place_part = "identifier"
            buffered.append("identifier")
        if (
            "location" in parts
            and geo.get("latitude") is not None
            and geo.get("longitude") is not None
        ):
            tile = self._create_tile(
                PLACE_LITERAL_LOCATION_NG,
                resource_id,
                {
                    PLACE_LITERAL_LOCATION_NODE: {
                        "type": "FeatureCollection",
                        "features": [
                            {
                                "id": str(uuid.uuid4()),
                                "type": "Feature",
                                "geometry": {
                                    "type": "Point",
                                    "coordinates": [geo["longitude"], geo["latitude"]],
                                },
                                "properties": {"nodeId": PLACE_LITERAL_LOCATION_NODE},
                            }
                        ],
                    }
                },
            )
            tile._mspectrum_place_part = "location"
            buffered.append("location")
        return buffered

    def _stage_place_geo(
        self,
        resource_id,
        place_qid,
        nodes_by_id,
        factory,
        parts=("identifier", "location"),
    ):
        """Append the staged GeoNames tiles of *place_qid* to the tile buffer.

        Best-effort, part by part. Wikibase is read once; when it cannot be
        read, nothing is appended. When a concept cannot be resolved or
        staging refuses a part's tile, that part is removed from the buffer
        and the other parts stay. An empty *place_qid* fetches nothing.
        Returns the names of the parts appended; see ``_place_geo_tiles``.
        """
        if not place_qid:
            return []
        try:
            geo = _get_place_geo(place_qid)
        except Exception:
            logger.warning(
                "GeoNames data of place %s not fetched", place_qid, exc_info=True
            )
            return []
        if not geo:
            return []
        appended = []
        for part in parts:
            start = len(self._tile_buffer)
            try:
                buffered = self._place_geo_tiles(resource_id, geo, (part,))
                self._stage_tiles(self._tile_buffer[start:], nodes_by_id, factory)
            except Exception:
                logger.warning(
                    "GeoNames %s of place %s not staged",
                    part,
                    place_qid,
                    exc_info=True,
                )
                del self._tile_buffer[start:]
                continue
            appended.extend(buffered)
        return appended

    @staticmethod
    def _missing_place_geo_parts(resource_id):
        """The GeoNames parts a Place has no tile for, among ``identifier`` and ``location``.

        ``identifier`` is present when an Identifier tile has the Geonames
        source; ``location`` when a "Literal location" tile exists (its card
        holds a single tile).
        """
        tiles = TileModel.objects.filter(resourceinstance_id=resource_id)
        missing = []
        if not tiles.filter(
            nodegroup_id=PLACE_IDENTIFIER_NG,
            data__contains={
                PLACE_IDENTIFIER_SOURCE: [
                    {"labels": [{"list_item_id": CONCEPT_SOURCE_GEONAMES}]}
                ]
            },
        ).exists():
            missing.append("identifier")
        if not tiles.filter(nodegroup_id=PLACE_LITERAL_LOCATION_NG).exists():
            missing.append("location")
        return missing

    def _enrich_existing_place(self, resource_id, place_qid, user):
        """Add to an existing Place the GeoNames parts of *place_qid* it lacks.

        A *place_qid* that is not a Wikibase item id adds nothing and queries
        nothing. Only the missing parts Wikibase has a value for are staged
        (``identifier``: a GeoNames id; ``location``: a latitude and a
        longitude); when none remains, or Wikibase cannot be read, nothing is
        added and the graph is not loaded.

        The tiles are staged before the transaction. Inside it the resource row
        is locked and the missing parts are read again, so a part added by a
        concurrent enrichment of the same Place is not written twice. Each added
        tile takes as ``sortorder`` the highest one the resource holds in its
        nodegroup plus one, or 0 when it holds none
        (``TileModel.set_next_sort_order``). The edit log names *user*; indexing
        follows the commit. Best-effort: a failure is logged and adds nothing.
        Returns the names of the parts added.
        """
        from django.db import transaction
        from arches.app.datatypes.datatypes import DataTypeFactory
        from arches.app.models.resource import Resource

        if not isinstance(place_qid, str) or not _QID_RE.fullmatch(place_qid):
            return []
        try:
            if not ResourceInstance.objects.filter(
                pk=resource_id, graph_id=PLACE_GRAPH_ID
            ).exists():
                return []
            missing = self._missing_place_geo_parts(resource_id)
            if not missing:
                return []
            geo = _get_place_geo(place_qid)
            if not geo:
                return []
            has_value = {
                "identifier": bool(geo.get("geonamesId")),
                "location": geo.get("latitude") is not None
                and geo.get("longitude") is not None,
            }
            missing = [part for part in missing if has_value[part]]
            if not missing:
                return []
            self._tile_buffer = []
            serialized_graph = (
                Resource(graph_id=PLACE_GRAPH_ID).get_serialized_graph() or {}
            )
            staged = self._stage_place_geo(
                resource_id,
                place_qid,
                self._nodes_by_id(serialized_graph),
                DataTypeFactory(),
                parts=missing,
            )
            if not staged:
                return []
            with transaction.atomic():
                list(
                    ResourceInstance.objects.select_for_update()
                    .filter(pk=resource_id)
                    .values_list("pk", flat=True)
                )
                still_missing = self._missing_place_geo_parts(resource_id)
                self._tile_buffer = [
                    t
                    for t in self._tile_buffer
                    if t._mspectrum_place_part in still_missing
                ]
                added = [t._mspectrum_place_part for t in self._tile_buffer]
                if added:
                    for tile in self._tile_buffer:
                        tile.set_next_sort_order()
                    resource = Resource.objects.select_related(
                        "graph__publication"
                    ).get(pk=resource_id)
                    resource.serialized_graph = serialized_graph
                    self._flush_tile_buffer(resource, user, uuid.uuid4())
            if added:
                self._defer_indexing(resource_ids=[str(resource_id)])
            return added
        except Exception:
            logger.warning(
                "GeoNames data not added to place %s", resource_id, exc_info=True
            )
            self._tile_buffer = []
            return []

    @staticmethod
    def _editlog_user_fields(user):
        """``EditLog`` user columns for *user*: a null id and empty names when
        *user* is ``None``."""
        return {
            "userid": (
                str(user.id) if user is not None and getattr(user, "id", None) else None
            ),
            "user_username": getattr(user, "username", "") or "",
            "user_firstname": getattr(user, "first_name", "") or "",
            "user_lastname": getattr(user, "last_name", "") or "",
            "user_email": getattr(user, "email", "") or "",
        }

    def _attribute_tile_save(self, tileid, transaction_id, user):
        """Name *user* on the edit-log rows a user-less ``Tile.save()`` wrote.

        Biblissima calls ``Tile.save()`` without a user: for a user who is not
        a resource reviewer, Arches would store the write as a provisional
        edit. Arches then records an empty user id; this replaces it on the
        rows of *tileid* under *transaction_id*. Call it inside the
        transaction of the save.
        """
        from arches.app.models.models import EditLog

        EditLog.objects.filter(
            transactionid=transaction_id, tileinstanceid=str(tileid), userid=""
        ).update(**self._editlog_user_fields(user))

    def _write_editlog(self, tiles, resource, user, tx_id):
        """Build one ``EditLog`` row per tile and bulk-insert them.

        ``displayname`` is computed here — after the caller has already called
        ``resource.save_descriptors()`` — so the name reflects the committed
        descriptors. ``EditLog`` is imported locally so the patch target
        stays ``arches.app.models.models.EditLog``.
        """
        from arches.app.models.models import EditLog
        from django.utils import timezone

        displayname = resource.displayname()

        user_fields = self._editlog_user_fields(user)

        now = timezone.now()
        fallback_tx = tx_id or uuid.uuid4()
        edits = [
            EditLog(
                transactionid=getattr(t, "_mspectrum_transaction_id", None)
                or fallback_tx,
                resourcedisplayname=displayname,
                resourceclassid=str(resource.graph_id),
                resourceinstanceid=str(t.resourceinstance_id),
                nodegroupid=str(t.nodegroup_id),
                tileinstanceid=str(t.tileid),
                edittype="tile create",
                newvalue=t.data,
                oldvalue={},
                timestamp=now,
                **user_fields,
                note="resource creation",
            )
            for t in tiles
        ]
        EditLog.objects.bulk_create(edits)

    def _write_creation_edit(self, resource, user, tx_id):
        """Write the ``create`` edit-log row of a resource created by bulk insert.

        Arches' transaction reversal (a workflow's Quit) deletes a resource by
        its ``create`` row; the bulk path writes only ``tile create`` rows, so
        without this one the reversal would leave the emptied resource.
        """
        from arches.app.models.models import EditLog
        from django.utils import timezone

        EditLog.objects.create(
            transactionid=tx_id or uuid.uuid4(),
            resourcedisplayname=resource.displayname(),
            resourceclassid=str(resource.graph_id),
            resourceinstanceid=str(resource.pk),
            edittype="create",
            timestamp=timezone.now(),
            **self._editlog_user_fields(user),
        )

    def _batch_save_descriptors(self, resources):
        """Refresh descriptors for a batch, hoisting the per-graph Node fetch
        (3N->1 per graph) and the FunctionXGraph load (N->1 per graph) while
        delegating ALL value logic to the UNMODIFIED per-resource
        save_descriptors -> MultiDescriptor pipeline (byte-identical output,
        interlink-safe because each resource is persisted before the next).

        PARTITIONS by graph_id: a Biblissima batch is NOT homogeneous, and a
        single flat node list applied across graphs silently yields empty
        descriptors. `resources` MUST already be ordered parents-before-children
        so a child's resource-instance descriptor renders against a persisted
        parent, exactly as the unitary path.
        """
        from arches.app.models import models

        graph_ids = []
        for r in resources:
            gid = str(r.graph_id)
            if gid not in graph_ids:
                graph_ids.append(gid)

        node_cache = {}
        fxg_cache = {}
        for gid in graph_ids:
            node_cache[gid] = list(models.Node.objects.filter(graph_id=gid))
            fxg_cache[gid] = list(
                models.FunctionXGraph.objects.filter(
                    graph_id=gid, function__functiontype="primarydescriptors"
                ).select_related("function")
            )

        for resource in resources:
            gid = str(resource.graph_id)
            resource.descriptor_function = fxg_cache[gid]
            resource.save_descriptors(
                context={"_prefetched_graph_nodes": node_cache[gid]}
            )

    def _flush_tile_buffer(self, resource, user, default_transaction_id):
        """Persist ``self._tile_buffer`` in two bulk INSERTs and refresh
        descriptors once.

        The buffer must already have gone through ``_stage_tiles``, before the
        transaction this method runs in was opened. Steps, in order:

        1. ``TileModel.objects.bulk_create`` — single INSERT for all tiles.
        2. ``_run_hook(…, "post_tile_save")`` — R2R relationship creation.
        3. ``_run_hook(…, "after_update_all")`` — refreshes
           ``geojson_geometries``, the table Arches map layers read.
        4. ``resource.save_descriptors()`` — one UPDATE replacing N updates.
        5. ``_write_editlog`` — one ``EditLog`` bulk_create for all tiles.

        After this method, ``self._tile_buffer`` is reset to an empty
        list — any further ``_create_tile`` call inside the same
        request would silently buffer tiles that never get flushed,
        which is a bug; callers must not invoke ``_create_tile`` after
        the flush.
        """
        from arches.app.datatypes.datatypes import DataTypeFactory

        tiles = self._tile_buffer
        self._tile_buffer = []
        if not tiles:
            return

        default_transaction_id = default_transaction_id or uuid.uuid4()
        factory = DataTypeFactory()
        nodes_by_id = self._nodes_by_id(resource.get_serialized_graph())

        TileModel.objects.bulk_create(tiles)
        self._run_hook(tiles, nodes_by_id, factory, "post_tile_save")
        self._run_hook(tiles, nodes_by_id, factory, "after_update_all")
        # MultiDescriptor reads tiles via TileModel.objects.filter(...) —
        # so it sees the rows just inserted.
        resource.save_descriptors()
        self._write_editlog(tiles, resource, user, default_transaction_id)
        self._write_creation_edit(resource, user, default_transaction_id)

    def _defer_indexing(self, resource_ids=None, tx_id=None):
        """Schedule ES indexing to run after the current DB transaction commits.

        The work is wrapped in ``transaction.on_commit``. Note the current call
        sites all invoke this AFTER their ``atomic()`` block has exited (post-
        commit): with no atomic block in progress, ``on_commit`` fires the
        callback immediately. Rollback protection here is therefore structural —
        a failed create returns before reaching this call, so no indexing job is
        ever scheduled for rolled-back data. (If this were ever called from
        inside an ``atomic()`` block, ``on_commit`` would additionally discard
        the callback on rollback.)

        Two modes (mutually exclusive; ``tx_id`` takes precedence):

        - **tx_id**: index all resources that share that transaction id via
          ``index_resources_by_transaction(tx_id, recalculate_descriptors=True)``.
          Used by ``BiblissimaCreateAllView`` (batch creates).
        - **resource_ids**: index each resource individually via
          ``resource.index()``. Used by the unitary ``_create_resource`` path.

        Async / sync dispatch:
        - ``BIBLISSIMA_ASYNC_INDEXING=True`` → dispatch to Celery via
          ``index_resources_async.delay(...)``; any broker / kombu
          ``OperationalError`` silently falls back to synchronous indexing.
        - ``BIBLISSIMA_ASYNC_INDEXING=False`` (default) → run synchronously
          inline in the on_commit callback (same behaviour as pre-P4).

        The flag is OFF by default, so this method is a behaviour-identical
        drop-in for the previous inline ``resource.index()`` calls until a
        broker is confirmed available and the flag is set in
        ``settings_local.py``.
        """
        from django.db import transaction as db_transaction

        def _do_index():
            async_on = getattr(settings, "BIBLISSIMA_ASYNC_INDEXING", False)
            if async_on:
                try:
                    from manuspectrum.tasks import index_resources_async  # noqa

                    if tx_id is not None:
                        index_resources_async.delay(transaction_id=str(tx_id))
                    else:
                        index_resources_async.delay(
                            resource_ids=[str(r) for r in (resource_ids or [])]
                        )
                    return  # dispatched successfully
                except Exception as exc:
                    # Broker unreachable or task not registered — fall through
                    # to synchronous indexing so data is never left un-indexed.
                    logger.warning(
                        "_defer_indexing: async dispatch failed (%s), "
                        "falling back to sync indexing",
                        exc,
                    )

            # Synchronous fallback (also the default when flag is OFF).
            try:
                if tx_id is not None:
                    from arches.app.utils.index_database import (
                        index_resources_by_transaction,
                    )

                    index_resources_by_transaction(
                        str(tx_id), recalculate_descriptors=True
                    )
                elif resource_ids:
                    from arches.app.models.resource import Resource

                    for rid in resource_ids:
                        try:
                            Resource.objects.get(pk=rid).index()
                        except Exception:
                            logger.exception(
                                "_defer_indexing: failed to index resource %s", rid
                            )
            except Exception:
                logger.exception("_defer_indexing: sync indexing failed")

        db_transaction.on_commit(_do_index)

    @staticmethod
    def _i18n_string(value, lang=None):
        """Format a string as an Arches i18n dict.

        Three calling forms:

        - **plain string, no ``lang``** → mirrored under both ``"fr"`` and
          ``"en"`` keys with the same value. This is the default for
          scraped Biblissima content (which is French) and ensures the
          string displays regardless of which locale the running Arches
          server uses to render the resource — Arches has no
          "any-language" fallback in the i18n datatype, so any tile
          stored under a single key vanishes when the server picks a
          different one.
        - **plain string, explicit ``lang``** → single-language tile.
          Use when you really only want one locale (rare).
        - **dict ``{lang_code: str}``** → multilingual tile with each
          language carried separately. Empty / None values are dropped.
          Used when we genuinely have distinct French and English
          translations (e.g. dates from the ``/en/`` portal scrape).
        """
        if isinstance(value, dict):
            return {
                lang_code: {"value": str(v), "direction": "ltr"}
                for lang_code, v in value.items()
                if v
            }
        if lang is None:
            return {
                "fr": {"value": str(value), "direction": "ltr"},
                "en": {"value": str(value), "direction": "ltr"},
            }
        return {lang: {"value": str(value), "direction": "ltr"}}

    @staticmethod
    def _resolve_concept_reference(concept_id):
        """Return the reference tile value for a concept ID.

        The RDM-to-controlled-lists migration mints each list item with the id of
        the concept it came from, so a concept id addresses its list item
        directly and no mapping table is needed. ``build_tile_value`` is the
        library's own serialiser, which keeps the shape in step with whatever
        ``ReferenceDataType`` expects.

        Raises ``LookupError`` when the concept has no list item — and also when
        the item exists but carries no labels yet, the package/list load window
        finding #14 was written for. ``ReferenceDataType`` rejects such a value
        with "Missing required value(s): 'labels'", so treating it as a
        resolution would poison whatever memoises it.
        """
        try:
            uuid.UUID(str(concept_id))
        except (ValueError, TypeError):
            # A malformed id would otherwise surface as Django's ValidationError
            # from the UUIDField; callers only have to handle one failure type.
            raise LookupError(concept_id)
        item = ListItem.objects.filter(pk=concept_id).with_list_item_labels().first()
        if item is None:
            raise LookupError(concept_id)
        tile_value = item.build_tile_value()
        if not tile_value.get("labels"):
            raise LookupError(concept_id)
        return tile_value

    def _concept_reference(self, concept_id):
        """Get the reference tile value for a concept ID, memoised per request.

        The cache is deliberately scoped to this view instance — one request —
        rather than to the worker. Its whole benefit is intra-batch: the 25th
        resource of a "create all" reuses what the 1st resolved. Keeping it any
        longer only creates staleness, because unlike the valueid this replaced,
        a reference value embeds the label TEXT and the datatype copies that text
        into every tile. A worker-lifetime cache would keep stamping a label
        edited since in the Controlled List Manager, and would do so out of step
        with its sibling workers — one import writing two spellings of the same
        term.

        Propagates ``LookupError`` when the concept cannot be resolved. That is
        deliberate and load-bearing: with the concept datatype, an unresolvable
        id was written through as a bare string and arches' own validate() then
        rejected it, so the import failed loudly and wrote nothing. Reference
        values carry no such backstop — ``ReferenceDataType.validate`` does no
        existence checking, and an empty list validates clean — so swallowing
        the failure here would write a resource silently missing its type,
        language or source. Callers run inside the per-item try/except that
        reports the item failed. A miss is never memoised, so a concept whose
        list finishes loading mid-request resolves on the next attempt.

        Returns a copy: the entry is shared within the request, and a caller
        mutating its tile value must not corrupt what the next resource gets.
        """
        try:
            cache = self._reference_cache
        except AttributeError:
            cache = self._reference_cache = {}
        if concept_id not in cache:
            cache[concept_id] = self._resolve_concept_reference(concept_id)
        return deepcopy(cache[concept_id])

    def _concept_list(self, concept_ids):
        """Convert concept IDs to the list of reference values a tile expects.

        Reference nodes store a list whether or not they are multi-valued, so
        single-valued callers use this too. Every id must resolve — a partially
        resolving list would silently drop values, which on the multi-valued
        period nodes means a manuscript quietly losing centuries.
        """
        if isinstance(concept_ids, str):
            concept_ids = [concept_ids]
        return [self._concept_reference(cid) for cid in concept_ids]

    def _create_document_tiles(
        self, resource_id, transaction_id, bbma_data, deps, concepts, created_deps
    ):
        """Create all tiles for a Document resource."""
        i18n = self._i18n_string
        clist = self._concept_list

        # Name
        label = bbma_data.get("label", "Untitled")
        self._create_tile(
            DOC_NAME_NG,
            resource_id,
            {
                DOC_NAME_LABEL: i18n(label),
                DOC_NAME_LANGUAGE: clist([CONCEPT_FRENCH]),
                DOC_NAME_TYPE: clist([CONCEPT_PREFERRED_TERMS]),
            },
            transaction_id,
        )

        # Second name tile for shelfmark if available
        shelfmark = bbma_data.get("shelfmark")
        if shelfmark:
            self._create_tile(
                DOC_NAME_NG,
                resource_id,
                {
                    DOC_NAME_LABEL: i18n(shelfmark),
                    DOC_NAME_LANGUAGE: clist([CONCEPT_FRENCH]),
                    DOC_NAME_TYPE: clist(["7cca3482-44b5-42ea-a1d7-120cd732b350"]),
                },
                transaction_id,
            )

        # Type (reference node, single-valued but stored as a list)
        doc_type = concepts.get("type")
        if doc_type:
            # doc_type from the frontend is a concept id, which is also the id of
            # its controlled list item — clist turns it into the tile value.
            self._create_tile(
                DOC_TYPE_NG,
                resource_id,
                {DOC_TYPE_NODE: clist([doc_type])},
                transaction_id,
            )

        # Identifiers — canvas-derived payloads already carry ``arkId``;
        # entity-derived payloads only carry ``portalHash``, so derive the
        # ARK from it when needed. (``biblissimaQid`` is now exposed by
        # both shapes via _extract_entity_props.)
        ark_id = bbma_data.get("arkId") or (
            f"ark:/43093/{bbma_data['portalHash']}"
            if bbma_data.get("portalHash")
            else None
        )
        if ark_id:
            self._create_tile(
                DOC_IDENTIFIER_NG,
                resource_id,
                {
                    DOC_IDENTIFIER_VALUE: i18n(ark_id),
                    DOC_IDENTIFIER_TYPE: clist([CONCEPT_PERSISTENT_ID]),
                    DOC_IDENTIFIER_SOURCE: clist([CONCEPT_SOURCE_BIBLISSIMA]),
                },
                transaction_id,
            )

        qid = bbma_data.get("biblissimaQid")
        if qid:
            self._create_tile(
                DOC_IDENTIFIER_NG,
                resource_id,
                {
                    DOC_IDENTIFIER_VALUE: i18n(
                        f"https://data.biblissima.fr/entity/{qid}"
                    ),
                    DOC_IDENTIFIER_TYPE: clist([CONCEPT_RECORD_ID]),
                    DOC_IDENTIFIER_SOURCE: clist([CONCEPT_SOURCE_BIBLISSIMA]),
                },
                transaction_id,
            )

        aem_id = bbma_data.get("aemId")
        if aem_id:
            self._create_tile(
                DOC_IDENTIFIER_NG,
                resource_id,
                {
                    DOC_IDENTIFIER_VALUE: i18n(
                        f"https://archivesetmanuscrits.bnf.fr/ark:/12148/cc{aem_id}"
                    ),
                    DOC_IDENTIFIER_TYPE: clist([CONCEPT_PERSISTENT_ID]),
                    DOC_IDENTIFIER_SOURCE: clist([CONCEPT_SOURCE_BNF]),
                },
                transaction_id,
            )

        mandragore_id = bbma_data.get("mandragoreId")
        if mandragore_id:
            self._create_tile(
                DOC_IDENTIFIER_NG,
                resource_id,
                {
                    DOC_IDENTIFIER_VALUE: i18n(mandragore_id),
                    DOC_IDENTIFIER_TYPE: clist([CONCEPT_RECORD_ID]),
                    DOC_IDENTIFIER_SOURCE: clist([CONCEPT_SOURCE_MANDRAGORE]),
                },
                transaction_id,
            )

        # Statement (description) — only create the tile if Biblissima has
        # an actual description text. The label is the manuscript title and
        # belongs in the Name tile, not as a fallback description.
        # ``legend`` is set by the Component-side enrichment (illumination
        # legend, not relevant for Documents); ``description`` comes from
        # the Wikibase entity's ``descriptions.fr/en.value``.
        description = bbma_data.get("description") or bbma_data.get("legend") or ""
        portal_url = bbma_data.get("portalUrl", "")
        if description:
            self._create_tile(
                DOC_STATEMENT_NG,
                resource_id,
                {
                    DOC_STATEMENT_CONTENT: i18n(description),
                    DOC_STATEMENT_TYPE: clist([CONCEPT_DESCRIPTION]),
                    DOC_STATEMENT_LANGUAGE: clist([CONCEPT_FRENCH]),
                    DOC_STATEMENT_SOURCE: (
                        {"url": portal_url, "url_label": ""} if portal_url else None
                    ),
                },
                transaction_id,
            )

        # Facsimiles (IIIF manifest) - manifest datatype accepts URL string directly
        manifest_url = bbma_data.get("manifestUrl")
        if manifest_url:
            self._create_tile(
                DOC_FACSIMILES_NG,
                resource_id,
                {DOC_FACSIMILES_NODE: manifest_url},
                transaction_id,
            )

        # Period + Production dates. The illumination detail view parses
        # the date at enrichment time and stores ISO bounds + century
        # concept on the item (``dateStart``, ``dateEnd``,
        # ``centuryConcept``). Fallback to in-situ parsing for call sites
        # that haven't enriched the item yet (e.g. IIIF search path).
        century_concepts = bbma_data.get("centuryConcept") or []
        if isinstance(century_concepts, str):
            century_concepts = [century_concepts]
        date_start = bbma_data.get("dateStart")
        date_end = bbma_data.get("dateEnd")
        if not (century_concepts or date_start or date_end):
            raw_date = bbma_data.get("date", "")
            if raw_date:
                date_start, date_end, century_concepts = parse_historical_date(raw_date)

        if century_concepts:
            self._create_tile(
                DOC_PERIOD_NG,
                resource_id,
                {
                    DOC_PERIOD_ABSOLUTE: clist(century_concepts),
                    DOC_PERIOD_PRODUCTION: clist([CONCEPT_MEDIEVAL]),
                },
                transaction_id,
            )

        # Production
        prod_data = {DOC_PROD_TIME_TYPE: False}

        if date_start:
            prod_data[DOC_PROD_DATE_START] = date_start
        if date_end:
            prod_data[DOC_PROD_DATE_END] = date_end

        place_id = deps.get("productionPlace")
        if place_id:
            prod_data[DOC_PROD_PLACE] = self._resource_instance_list(place_id)

        actor_ids = deps.get("productionActors", [])
        if actor_ids:
            prod_data[DOC_PROD_ACTORS] = self._resource_instance_list(actor_ids)

        if len(prod_data) > 1:
            self._create_tile(
                DOC_PRODUCTION_NG,
                resource_id,
                prod_data,
                transaction_id,
            )

        # Current location
        location_id = deps.get("currentLocation")
        if location_id:
            self._create_tile(
                DOC_LOCATION_NG,
                resource_id,
                {
                    DOC_LOCATION_NODE: self._resource_instance_ref(location_id),
                    DOC_LOCATION_LITERAL: None,
                },
                transaction_id,
            )

        # Current owner
        owner_ids = deps.get("currentOwner", [])
        if owner_ids:
            self._create_tile(
                DOC_OWNER_NG,
                resource_id,
                {DOC_OWNER_NODE: self._resource_instance_list(owner_ids)},
                transaction_id,
            )

        # Part of
        parent_doc_id = deps.get("partOf")
        if parent_doc_id:
            self._create_tile(
                DOC_PART_OF_NG,
                resource_id,
                {DOC_PART_OF_NODE: self._resource_instance_list(parent_doc_id)},
                transaction_id,
            )

    def _create_component_tiles(
        self, resource_id, transaction_id, bbma_data, deps, concepts, created_deps
    ):
        """Create all tiles for an illumination (Component) resource.

        Mapping Biblissima → Arches tiles (all cards cardinality=n unless
        noted; values pulled from the ``ko.toJS(item)`` payload enriched at
        step 3):

        ============================ =========================================================================
        Card                         Source
        ============================ =========================================================================
        Name of Component            ``pageTitle`` > ``label`` > ``legend``
        Type of Component            ``concepts["type"]`` (per-item concept id, correctable via inline editor)
        Item Feature                 ``deps["parentDocument"]``
        Identifier                   Biblissima ARK (``arkId``) + Mandragore ARK (``mandragoreArk``) if present
        Statement                    ``text`` → ``identification`` ; ``rubric`` → ``inscriptions``
        Iconographic representation  one tile per ``descriptorLinks[i]``: ``url = desc ARK``, ``url_label = label``
        Period                       ``date`` → century concept + medieval production period
        Production                   ``date``, ``deps["productionPlace"]``, ``deps["productionActors"]``
        Location in Document         whole-page Polygon: the canvas size in stored units
                                     (``canvasWidth/canvasHeight``, fallback 4000×5000);
                                     ``folio`` → Location appellation
        ============================ =========================================================================

        Attention: ``folio`` lives **only** in Location appellation, not
        in Context of Component (which has no Biblissima source).

        The whole-page zone is stamped with its image frame (``Frame.stamp``):
        read from the image service's info.json, else estimated. The read runs
        while the tiles are built, before the write transaction opens, under
        the item's write budget (``BIBLISSIMA_WRITE_ITEM_DEADLINE``); a read
        kept by ``image_info`` serves when it is at most
        ``IIIF_IMAGE_INFO_STAMP_MAX_AGE`` seconds old. A size no ``Frame``
        accepts writes the zone unstamped.
        """
        i18n = self._i18n_string
        clist = self._concept_list

        # Name of Component — prefer the h1 title we pulled from the
        # individual portal page, which is the canonical full-form name
        # with the manuscript tail ("Abdias prophétisant (France, Paris.
        # BnF, …, Latin 40 f.323v)"). Falls back to the cart label /
        # legend for items that weren't enriched yet.
        label = (
            bbma_data.get("pageTitle")
            or bbma_data.get("label")
            or bbma_data.get("legend")
            or "Untitled"
        )
        self._create_tile(
            COMP_NAME_NG,
            resource_id,
            {
                COMP_NAME_LABEL: i18n(label),
                COMP_NAME_LANGUAGE: clist([CONCEPT_FRENCH]),
                COMP_NAME_TYPE: clist([CONCEPT_PREFERRED_TERMS]),
            },
            transaction_id,
        )

        # Type (reference node, expects a list of reference values)
        comp_type = concepts.get("type")
        if comp_type:
            # comp_type from the frontend is a concept id, which is also the id
            # of its controlled list item.
            self._create_tile(
                COMP_TYPE_NG,
                resource_id,
                {COMP_TYPE_NODE: clist([comp_type])},
                transaction_id,
            )

        # Parent Document (required) — this is the Item Feature of
        # Component tile, which is the ROOT parent for the nested
        # Production and Location in Document tiles.
        parent_doc_id = deps.get("parentDocument")
        item_feature_tile = None
        if parent_doc_id:
            item_feature_tile = self._create_tile(
                COMP_PARENT_DOC_NG,
                resource_id,
                {COMP_PARENT_DOC_NODE: self._resource_instance_ref(parent_doc_id)},
                transaction_id,
            )

        # --- Identifiers (Identifier card is cardinality=n) -------------
        # Primary Biblissima ARK
        ark_id = bbma_data.get("arkId")
        if ark_id:
            self._create_tile(
                COMP_IDENTIFIER_NG,
                resource_id,
                {
                    COMP_IDENTIFIER_VALUE: i18n(ark_id),
                    COMP_IDENTIFIER_TYPE: clist([CONCEPT_PERSISTENT_ID]),
                    COMP_IDENTIFIER_SOURCE: clist([CONCEPT_SOURCE_BIBLISSIMA]),
                },
                transaction_id,
            )

        # Mandragore ARK — added only if the individual portal page surfaced
        # a Mandragore cross-reference (BnF manuscript lookups). Note: the
        # `mandragoreId` field that comes from the Wikibase resolution of
        # the parent manuscript is a numeric record identifier ("1449"),
        # NOT an ARK, so we deliberately don't fall back to it here.
        mandragore_ark = bbma_data.get("mandragoreArk")
        if mandragore_ark:
            self._create_tile(
                COMP_IDENTIFIER_NG,
                resource_id,
                {
                    COMP_IDENTIFIER_VALUE: i18n(mandragore_ark),
                    COMP_IDENTIFIER_TYPE: clist([CONCEPT_PERSISTENT_ID]),
                    COMP_IDENTIFIER_SOURCE: clist([CONCEPT_SOURCE_MANDRAGORE]),
                },
                transaction_id,
            )

        # Keep only external *identifiers* of the component itself in the
        # Identifier card (Biblissima ARK + Mandragore ARK above). The
        # iconographic descriptors — what the illumination *depicts* —
        # belong in Iconographic representation below, not here.
        descriptor_links = bbma_data.get("descriptorLinks") or []

        # --- Statements (Statement card is cardinality=n) ---------------
        # The "legend / Description" statement that used to mirror the
        # Name of Component was redundant and noisy — Name of Component now
        # holds the cleaner h1 title. We only emit Statements for Texte
        # (identification of the underlying work) and Rubrique (literal
        # inscription on the folio) below.

        # "Texte" → identifies the work the illumination illustrates
        text_content = bbma_data.get("text", "")
        if text_content:
            self._create_tile(
                COMP_STATEMENT_NG,
                resource_id,
                {
                    COMP_STATEMENT_CONTENT: i18n(text_content),
                    COMP_STATEMENT_TYPE: clist([CONCEPT_IDENTIFICATION]),
                    COMP_STATEMENT_LANGUAGE: clist([CONCEPT_FRENCH]),
                    COMP_STATEMENT_SOURCE: None,
                },
                transaction_id,
            )

        # "Rubrique" → literal rubric text on the folio
        rubric_content = bbma_data.get("rubric", "")
        if rubric_content:
            self._create_tile(
                COMP_STATEMENT_NG,
                resource_id,
                {
                    COMP_STATEMENT_CONTENT: i18n(rubric_content),
                    COMP_STATEMENT_TYPE: clist([CONCEPT_INSCRIPTIONS]),
                    COMP_STATEMENT_LANGUAGE: clist([CONCEPT_FRENCH]),
                    COMP_STATEMENT_SOURCE: None,
                },
                transaction_id,
            )

        # --- Iconographic representation (cardinality=n) ----------------
        # Semantically: "what is iconographically represented in this
        # component". That's the set of iconographic descriptors
        # (prophète, Abdias, ville, Dieu…), each a link to its own
        # Biblissima desc-ARK. One tile per descriptor → the Arches widget
        # renders each as a clickable hyperlink with its label.
        #
        # Digital-facsimile URLs (IIIF thumbnails) do not belong here; they
        # surface in the workflow step-3 UI only (via ``item.thumbnailUrl``
        # derived from ``_iiif_thumbnail_from_service`` on any IIIF
        # provider) for preview.
        for dlink in descriptor_links:
            uri = (dlink.get("uri") or "").strip()
            label = (dlink.get("label") or "").strip()
            if not uri:
                continue
            self._create_tile(
                COMP_ICONOGRAPHIC_NG,
                resource_id,
                {COMP_ICONOGRAPHIC_NODE: {"url": uri, "url_label": label}},
                transaction_id,
            )

        # Folio now lives only inside Location in Document's appellation
        # (built below). We no longer write it into Context of Component.

        # Period + Production dates. Same pre-parsed fields as for
        # Documents — ``dateStart`` / ``dateEnd`` / ``centuryConcept`` are
        # set at enrichment time by ``BiblissimaIlluminationDetailView``.
        # Fallback to in-situ parsing for items that never went through
        # enrichment (unusual but possible via direct-ARK add paths).
        century_concepts = bbma_data.get("centuryConcept") or []
        if isinstance(century_concepts, str):
            century_concepts = [century_concepts]
        date_start = bbma_data.get("dateStart")
        date_end = bbma_data.get("dateEnd")
        if not (century_concepts or date_start or date_end):
            raw_date = bbma_data.get("date", "")
            if raw_date:
                date_start, date_end, century_concepts = parse_historical_date(raw_date)

        # --- Nested tile chain: Item Feature → Production → Production
        # period. Each child tile must reference its parent tile via
        # `parenttile`, otherwise Arches can't reconstruct the hierarchy
        # and the card UI shows empty sub-cards even though the data
        # exists in the DB.
        #
        # IMPORTANT: "Production period" (NG e67686af) and "Absolute
        # period attribution" (node e67686b6) belong to the SAME
        # nodegroup. They must be in a single tile — not split into two.
        # The "Period" NG (e67686b1) is for alternative period identifiers
        # that we don't use from Biblissima, so we don't create a tile
        # for it.

        # Production (parent = Item Feature)
        prod_data = {COMP_PROD_TIME_TYPE: False}

        if date_start:
            prod_data[COMP_PROD_DATE_START] = date_start
        if date_end:
            prod_data[COMP_PROD_DATE_END] = date_end

        place_id = deps.get("productionPlace")
        if place_id:
            prod_data[COMP_PROD_PLACE] = self._resource_instance_list(place_id)

        actor_ids = deps.get("productionActors", [])
        if actor_ids:
            prod_data[COMP_PROD_ACTORS] = self._resource_instance_list(actor_ids)

        production_tile = None
        if len(prod_data) > 1:
            production_tile = self._create_tile(
                COMP_PRODUCTION_NG,
                resource_id,
                prod_data,
                transaction_id,
                parenttile=item_feature_tile,
            )

        # Production period — single tile with both:
        #   - "Production period" concept (e.g. medieval)
        #   - "Absolute period attribution" concept (e.g. 13th century)
        # Both nodes live in NG e67686af. Parent = Production tile.
        if production_tile:
            period_data = {COMP_PERIOD_PRODUCTION: clist([CONCEPT_MEDIEVAL])}
            if century_concepts:
                period_data[COMP_PERIOD_ABSOLUTE] = clist(century_concepts)
            self._create_tile(
                COMP_PERIOD_NG,
                resource_id,
                period_data,
                transaction_id,
                parenttile=production_tile,
            )

        # Location in Document (annotation) — build a "whole page" polygon
        # covering the full canvas when we know its dimensions, so the
        # annotation actually points at something on the IIIF viewer instead
        # of the unusable Point at (0, 0). Fallback to a small rectangle if
        # dimensions are missing.
        folio = bbma_data.get("folio", "")
        # The annotation's `canvas` property must point at the IIIF
        # *Image Service* URL (the base from which Arches' Leaflet viewer
        # constructs tile requests), NOT the Presentation API canvas @id
        # (which is JSON, not an image). `imageServiceUrl` is extracted
        # from `canvas.images[0].resource.service.@id` during enrichment.
        canvas_url = (
            bbma_data.get("imageServiceUrl")
            or bbma_data.get("canvasId")
            or bbma_data.get("imageUrl")
        )
        manifest_url = bbma_data.get("manifestUrl")
        if (
            canvas_url
            and manifest_url
            and _annotation_targets_are_safe(canvas_url, manifest_url)
        ):
            width = _canvas_side(bbma_data.get("canvasWidth"), 4000)
            height = _canvas_side(bbma_data.get("canvasHeight"), 5000)

            # Arches stores annotations in the Leaflet CRS.Simple units of
            # the image layer its viewer draws (y upwards): the zone carries
            # the frame (unit and image size) it is written in.
            service = bbma_data.get("imageServiceUrl")
            info = image_info(service, max_age=stamp_max_age()) if service else REFUSED
            stamp = {}
            try:
                if isinstance(info, ImageInfo):
                    frame = frame_from_info(info)
                else:
                    frame = frame_assumed(service, width, height)
                unit = unit_of_frame(frame, width, height)
                stamp = frame.stamp()
            except ValueError:
                logger.warning(
                    "Whole-page zone on image service %s written without a frame",
                    urlsplit(service or "").netloc or "?",
                )
                if isinstance(info, ImageInfo):
                    unit = unit_of_info(info, width, height)
                else:
                    unit = assumed_unit(width, height, service)
            unit_x, unit_y, read = unit.x, unit.y, unit.read
            if not read:
                logger.warning(
                    "Whole-page zone on image service %s written with an assumed unit",
                    urlsplit(service or "").netloc or "?",
                )
            x_max = leaflet_round(width / unit_x)
            y_max = leaflet_round(-height / unit_y)
            polygon_coords = [[[0, 0], [x_max, 0], [x_max, y_max], [0, y_max], [0, 0]]]
            annotation_data = {
                "type": "FeatureCollection",
                "features": [
                    {
                        "id": str(uuid.uuid4()),
                        "type": "Feature",
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": polygon_coords,
                        },
                        "properties": {
                            "canvas": canvas_url,
                            "manifest": manifest_url,
                            "nodeId": COMP_LOCATION_DOC_NODE,
                            "color": "#3388ff",
                            "radius": 10,
                            "weight": 3,
                            "opacity": 1,
                            "fillColor": "#3388ff",
                            "fillOpacity": 0.2,
                            **stamp,
                        },
                    }
                ],
            }
            appellation_data = i18n(folio or "")
            self._create_tile(
                COMP_LOCATION_DOC_NG,
                resource_id,
                {
                    COMP_LOCATION_DOC_NODE: annotation_data,
                    COMP_LOCATION_APPELLATION: appellation_data,
                },
                transaction_id,
                parenttile=item_feature_tile,
            )

    def _link_to_project(self, resource_id, project_id, transaction_id, user):
        """Add the created resource to the project's Studied Objects.

        Locks the project's ResourceInstance row (``select_for_update``) for the
        whole read-modify-write so two concurrent links into the same project
        cannot lose an update, and cannot both INSERT a first studied-objects
        tile (a lock on the not-yet-existing Tile row would protect nothing).
        MUST run inside a transaction — callers wrap it in
        ``transaction.atomic()``.

        The tile is saved under *transaction_id* (a fresh one when ``None``)
        and the edit is attributed to *user* through ``_attribute_tile_save``.
        """
        # Validate project_id is a proper UUID
        try:
            project_uuid = uuid.UUID(str(project_id))
        except (ValueError, AttributeError):
            logger.warning("Invalid project_id for linking: %r", project_id)
            return

        project_id = str(project_uuid)
        transaction_id = transaction_id or uuid.uuid4()

        # Serialize concurrent linkers on the project row itself. A missing
        # project means the link target is gone — skip rather than raise a
        # dangling-FK IntegrityError when creating the studied-objects tile.
        project_row = (
            ResourceInstance.objects.select_for_update().filter(pk=project_id).first()
        )
        if project_row is None:
            logger.warning("Project %s does not exist; skipping link", project_id)
            return

        # Find existing tile or create new one
        existing = Tile.objects.filter(
            nodegroup_id=PROJECT_STUDIED_OBJECTS_NG,
            resourceinstance_id=project_id,
        ).first()

        new_ref = {
            "resourceId": str(resource_id),
            "relationship": "",
            "inverseRelationship": "",
            "resourceXresourceId": "",
        }

        if existing:
            current_data = existing.data.get(PROJECT_STUDIED_OBJECTS_NODE, []) or []
            target_id = str(resource_id)
            # Idempotence: skip if this resource is already in the project's
            # studied_objects. Prevents duplicate entries when a Document
            # parent that was already linked is re-linked from a new
            # workflow run (cf. Q6 of the design).
            if any(ref.get("resourceId") == target_id for ref in current_data):
                return
            current_data.append(new_ref)
            existing.data[PROJECT_STUDIED_OBJECTS_NODE] = current_data
            # index=False: the project is re-indexed post-commit via the
            # caller's _defer_indexing set (which includes project_id). Indexing
            # inline here (default index=True) runs a synchronous ES write inside
            # _create_resource's atomic() -> a transient ES outage would raise
            # and roll back the freshly-created resource (500 on a good create).
            existing.save(index=False, transaction_id=transaction_id)
            self._attribute_tile_save(existing.tileid, transaction_id, user)
        else:
            # Direct Tile.save() — this writes one tile on the *project*
            # (a different resource than the one being created), and
            # Arches' save() refreshes the project's descriptors.
            # Going through self._create_tile would buffer it against
            # the wrong resource and skip the project-side descriptor
            # refresh.
            tile = Tile(
                tileid=uuid.uuid4(),
                nodegroup_id=PROJECT_STUDIED_OBJECTS_NG,
                resourceinstance_id=project_id,
                data={PROJECT_STUDIED_OBJECTS_NODE: [new_ref]},
                sortorder=0,
            )
            tile.save(index=False, transaction_id=transaction_id)
            self._attribute_tile_save(tile.tileid, transaction_id, user)

    def _bulk_create_resources(self, graph_id, n, user, ids=None):
        """Bulk-create ``n`` ResourceInstance rows for the given graph in one INSERT.

        Returns a list of ``n`` UUID objects (the new resourceinstanceids).

        When ``ids`` is given it is used verbatim as the resourceinstanceids (and
        ``n`` is ignored) — this lets a caller generate the ids BEFORE the DB
        write (e.g. to build tiles referencing them outside the transaction) and
        then insert exactly those rows. Otherwise fresh UUID4s are generated.

        principaluser is left NULL, matching the unitary ``_create_resource``
        path (which builds a bare ``ResourceInstance``), so ownership /
        edit-permission behaviour does not diverge by endpoint.

        Resolves the graph's initial lifecycle state ONCE before constructing
        the instances, saving an N-query overhead vs. resolving per-row.
        ``graph_publication_id`` mirrors ``graph.publication_id`` so Arches
        can correctly gate display / export on the published version without a
        follow-up query.
        """
        from arches.app.models.models import (
            GraphModel,
            ResourceInstanceLifecycleState,
        )

        if ids is not None:
            ids = list(ids)
        else:
            if n <= 0:
                return []
            ids = [uuid.uuid4() for _ in range(n)]
        if not ids:
            return []

        graph = GraphModel.objects.select_related(
            "publication", "resource_instance_lifecycle"
        ).get(pk=graph_id)

        # get_initial_...() uses .get() -> raises DoesNotExist (never None), and
        # graph.resource_instance_lifecycle may itself be None (nullable FK).
        # Translate both into a clear ValueError instead of a downstream
        # IntegrityError / raw DoesNotExist.
        lifecycle = graph.resource_instance_lifecycle
        try:
            initial_state = lifecycle.get_initial_resource_instance_lifecycle_state()
        except (AttributeError, ResourceInstanceLifecycleState.DoesNotExist):
            initial_state = None
        if initial_state is None:
            raise ValueError(
                f"Graph {graph_id} has no initial "
                "resource_instance_lifecycle_state; cannot bulk-create resources."
            )

        instances = [
            ResourceInstance(
                resourceinstanceid=rid,
                graph_id=graph_id,
                graph_publication_id=graph.publication_id,
                resource_instance_lifecycle_state=initial_state,
            )
            for rid in ids
        ]
        ResourceInstance.objects.bulk_create(instances)
        return [inst.resourceinstanceid for inst in instances]

    def _link_to_project_batch(self, created_ids, project_id, tx_id, user):
        """Link a batch of newly-created resources to the project's Studied Objects
        tile in a single locked read-modify-write.

        Uses ``select_for_update()`` so concurrent batch imports cannot race
        against each other and duplicate entries. Idempotent: resource ids that
        are already present in the tile are silently skipped. Saves once with
        ``index=False`` but threads ``transaction_id=tx_id`` into ``Tile.save``
        so the project's EditLog carries the batch transaction id and the
        project is re-indexed by the caller's ``index_resources_by_transaction``
        (``_defer_indexing(tx_id=batch_tx)``) pass. ``Tile.save`` reads the tx
        only from the kwarg (setting ``tile.transaction_id`` as an attribute is
        inert), so the kwarg is load-bearing.

        Direct ``Tile.save()`` path is kept (vs. ``self._create_tile`` +
        buffer) because the project is a different resource needing its own
        descriptor refresh, and ``_flush_tile_buffer`` only handles the
        resource currently being imported.

        The edit is attributed to *user* through ``_attribute_tile_save``.
        """
        # Lock the project ROW first so concurrent batches serialise even when
        # the studied-objects tile does not exist yet: a select_for_update on the
        # absent Tile row locks nothing, so two first-batches would both INSERT a
        # tile (duplicate tiles / IntegrityError). A missing project means the
        # link target is gone — skip rather than write a dangling-FK tile.
        project_row = (
            ResourceInstance.objects.select_for_update()
            .filter(pk=str(project_id))
            .first()
        )
        if project_row is None:
            logger.warning("Project %s does not exist; skipping batch link", project_id)
            return
        tx_id = tx_id or uuid.uuid4()

        existing = (
            Tile.objects.select_for_update()
            .filter(
                nodegroup_id=PROJECT_STUDIED_OBJECTS_NG,
                resourceinstance_id=str(project_id),
            )
            .first()
        )

        new_refs = [
            {
                "resourceId": str(rid),
                "relationship": "",
                "inverseRelationship": "",
                "resourceXresourceId": "",
            }
            for rid in created_ids
        ]

        if existing:
            current_data = existing.data.get(PROJECT_STUDIED_OBJECTS_NODE, []) or []
            present_ids = {ref.get("resourceId") for ref in current_data}
            for ref in new_refs:
                if ref["resourceId"] not in present_ids:
                    current_data.append(ref)
                    present_ids.add(ref["resourceId"])
            existing.data[PROJECT_STUDIED_OBJECTS_NODE] = current_data
            existing.save(index=False, transaction_id=tx_id)
            self._attribute_tile_save(existing.tileid, tx_id, user)
        else:
            tile = Tile(
                tileid=uuid.uuid4(),
                nodegroup_id=PROJECT_STUDIED_OBJECTS_NG,
                resourceinstance_id=str(project_id),
                data={PROJECT_STUDIED_OBJECTS_NODE: new_refs},
                sortorder=0,
            )
            tile.save(index=False, transaction_id=tx_id)
            self._attribute_tile_save(tile.tileid, tx_id, user)

    def _resource_instance_ref(self, resource_id):
        """Build a resource-instance reference for a single resource.

        The id is coerced to ``str`` and ``.strip()``-ed so the persisted
        ``resourceId`` is exactly the canonical form that the create-all
        existence guard verifies (a whitespace-padded UUID must not pass the
        guard and then store a different string)."""
        if isinstance(resource_id, list):
            resource_id = resource_id[0] if resource_id else None
        if not resource_id:
            return None
        resource_id = str(resource_id).strip()
        if not resource_id:
            return None
        return [
            {
                "resourceId": resource_id,
                "relationship": "",
                "inverseRelationship": "",
                "resourceXresourceId": "",
            }
        ]

    def _resource_instance_list(self, resource_ids):
        """Build a resource-instance-list reference.

        Each id is coerced to ``str`` and ``.strip()``-ed (skipping any value
        that is falsy after stripping) so persisted refs match the canonical
        form verified by the create-all existence guard."""
        if isinstance(resource_ids, str):
            resource_ids = [resource_ids]
        return [
            {
                "resourceId": str(rid).strip(),
                "relationship": "",
                "inverseRelationship": "",
                "resourceXresourceId": "",
            }
            for rid in resource_ids
            if rid and str(rid).strip()
        ]


# NOT decorated with group_required: inherits the decorated dispatch from
# BiblissimaCreateResourceView. Re-decorating would run the group check (and
# its user.groups query) twice per request. Locked by
# tests.test_biblissima_auth.BiblissimaAuthPassThroughTests.
class BiblissimaCreateAllView(BiblissimaCreateResourceView):
    """Best-effort bulk create of many resources of ONE type in a single POST.

    Contract::

        POST /api/biblissima/create-all
        {
            "resourceType": "Document" | "Component",
            "transactionId": <workflow uuid | null>,
            "items": [
                {"clientId", "biblissimaData", "dependencies", "conceptMappings"},
                ...
            ]
        }
        -> {"results": [
               {"clientId", "status": "created", "resourceId"},
               {"clientId", "status": "failed",  "error"},
               ...
        ]}

    ``transactionId`` (one per POST; an item's own is ignored) is the id every
    edit-log row of the batch carries: the workflow id. It must be a UUID
    (400) and not another user's (403, ``workflow_transaction``); absent, the
    batch gets a fresh one.

    Integration task (Phase 3.4). Inherits ALL write-path primitives from
    :class:`BiblissimaCreateResourceView`: ``_stage_tiles`` for Pass 1 (it runs
    ``_validate_tiles`` and ``_run_hook``), ``_run_hook``, ``_write_editlog``,
    the tile builders, ``_batch_save_descriptors``, ``_bulk_create_resources``
    and ``_link_to_project_batch``. Nothing is redefined, so a patch on the
    base class is observed here.

    Two passes, best effort
    -----------------------
    * **Pass 1 — per item, no transaction.** Dependency checks
      (``_assert_deps_exist``), project checks (the project must exist and be
      editable by the requesting user, once per distinct project), tile
      building, then ``_stage_tiles``:
      validation and ``pre_tile_save``, which fetches IIIF manifests over
      HTTP. A failing item is reported ``"failed"`` and its staged tiles are
      dropped from the shared buffer (``del self._tile_buffer[start:]``).
      Nothing is written to the resource tables: resource ids are generated
      here and their rows are inserted in Pass 2. A manifest imported by
      ``pre_tile_save`` is committed on its own and stays if its item fails.

    * **Pass 2 — survivors only, one ``transaction.atomic()``.** One
      ``_bulk_create_resources`` with the survivor ids, one
      ``TileModel.bulk_create``, the ``post_tile_save`` replay, one
      ``_batch_save_descriptors``, one ``_write_editlog`` per survivor under a
      single ``batch_tx``, then ``_link_to_project_batch`` per distinct
      project.

    Pass 1 stays outside any transaction: ``pre_tile_save`` can hold a request
    for minutes on a slow IIIF host. ES indexing is scheduled after Pass 2
    commits (``ATOMIC_REQUESTS`` is off), so a rollback leaves no orphan ES
    document.

    Failure contract
    ----------------
    * **Pass 2 is all-or-nothing.** Any Pass-2 exception rolls the whole pass
      back and the view answers HTTP 500 ``{"error": "Batch creation failed"}``
      with no per-survivor attribution. Pass 1 removes the only data-driven
      Pass-2 failure (a dangling relationship), so what remains is an
      infrastructure failure.
    * **Dangling resource-instance deps.** ``_validate_tiles`` runs
      ``strict=False`` and would let a stale dep UUID commit as ``"created"``.
      The batched ``_precollect_valid_dep_ids`` + per-item ``_assert_deps_exist``
      turn a missing dep into a Pass-1 ``"failed"``.

    Single-graph note: create-all handles exactly ONE ``resourceType``/graph per
    call, so ``nodes_by_id`` and the serialized graph are hoisted ONCE, and any
    ``parentDocument`` target was created by a prior (already-committed) unitary
    call — the ``_batch_save_descriptors`` partition is a no-op and the survivor
    order is already parent-first.
    """

    def post(self, request):
        import json

        from django.db import transaction
        from arches.app.datatypes.datatypes import DataTypeFactory
        from arches.app.models.resource import Resource

        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        resource_type = body.get("resourceType")
        items = body.get("items") or []

        if not isinstance(items, list):
            return JsonResponse({"error": "'items' must be a list"}, status=400)

        if resource_type not in ("Document", "Component"):
            return JsonResponse(
                {"error": f"Unsupported resourceType for batch: {resource_type}"},
                status=400,
            )
        graph_id = self.GRAPH_IDS[resource_type]

        if len(items) > _MAX_CREATE_ALL_ITEMS:
            return JsonResponse(
                {"error": "too many items", "max": _MAX_CREATE_ALL_ITEMS}, status=400
            )

        if not items:
            return JsonResponse({"results": []})

        # ---- Setup once (shared by the whole batch) ----------------------
        # Read-only pre-pass. A malformed payload (e.g. a non-dict item) must not
        # surface as a raw 500 with a traceback, so guard it into a clean 400.
        try:
            workflow_tx = workflow_transaction(body.get("transactionId"), request.user)
        except WorkflowTransactionError as exc:
            return JsonResponse({"error": str(exc)}, status=exc.status)
        batch_tx = workflow_tx or uuid.uuid4()
        try:
            valid_dep_ids = self._precollect_valid_dep_ids(items)
            factory = DataTypeFactory()

            # One graph per call: nodes are looked up once for the whole batch.
            nodes_by_id = self._nodes_by_id(
                Resource(graph_id=graph_id).get_serialized_graph()
            )
        except Exception:
            logger.exception("Biblissima batch pre-pass failed")
            return JsonResponse({"error": "Invalid batch payload"}, status=400)

        builder = (
            self._create_document_tiles
            if resource_type == "Document"
            else self._create_component_tiles
        )

        self._tile_buffer = []
        results = []
        out_of_budget = 0
        # survivors: list of (client_id, rid, item_tiles, project_id)
        survivors = []
        project_editable = {}

        # ---- Pass 1 — per item, NO transaction held --------------------------
        # Build + validate + run pre_tile_save (the per-host throttled IIIF manifest
        # fetch, budgeted and not retried) OUTSIDE any DB transaction, so importing many
        # manifests never holds the batch transaction open for minutes — a worker
        # or idle-in-transaction timeout mid-fetch would otherwise roll back and
        # discard every already-succeeded survivor (finding #2). Nothing is
        # written to the resource tables here: rids are generated but the
        # ResourceInstance rows are inserted only for survivors in Pass 2, so a
        # failed item leaves no orphan resource. (An IIIFManifest imported by
        # pre_tile_save commits independently and is benign/dedupable if its item
        # later fails.)
        for item in items:
            client_id = item.get("clientId")
            bbma_data = item.get("biblissimaData", {}) or {}
            deps = item.get("dependencies") or {}
            concept_mappings = item.get("conceptMappings", {}) or {}

            start = len(self._tile_buffer)
            budget = None
            try:
                with upstream_budget(
                    settings.BIBLISSIMA_WRITE_ITEM_DEADLINE, kind="write"
                ) as budget:
                    # BEFORE building anything: dangling dep -> failed.
                    self._assert_deps_exist(deps, valid_dep_ids)
                    # A dangling OR malformed project id would make
                    # _link_to_project_batch build a Tile whose FK points at a
                    # nonexistent project (dangling) or coerce a non-string value
                    # with str() (malformed) -> IntegrityError/DataError in Pass 2 ->
                    # whole-batch 500 losing every survivor. Validate it here
                    # (mirroring _assert_deps_exist) so a bad project is a clean
                    # per-item fail, not a batch detonation.
                    proj = deps.get("project")
                    if proj:
                        if not isinstance(proj, str):
                            raise ProjectError(
                                f"Project {proj!r} is not a valid resource "
                                "id; cannot link."
                            )
                        proj = proj.strip()
                        if proj and proj not in valid_dep_ids:
                            raise ProjectError(
                                f"Project {proj} does not exist; cannot link."
                            )
                        if proj and proj not in project_editable:
                            project_editable[proj] = _can_edit(request.user, proj)
                        if proj and not project_editable[proj]:
                            raise ProjectError(
                                f"Project {proj} is not editable; cannot link."
                            )

                    # Generate the rid up front (no DB write) so tiles can reference
                    # it; the ResourceInstance row is inserted in Pass 2.
                    rid = uuid.uuid4()
                    created_deps = {"places": {}, "persons": {}, "groups": {}}
                    builder(rid, None, bbma_data, deps, concept_mappings, created_deps)
                    item_tiles = self._tile_buffer[start:]

                    self._stage_tiles(item_tiles, nodes_by_id, factory)
            except Exception as exc:
                # Drop this item's staged tiles so no residue reaches Pass 2 and
                # report it failed. No DB rollback needed — nothing was written
                # to the resource tables for this item.
                del self._tile_buffer[start:]
                deadline_error = _write_deadline_error(budget, exc)
                if deadline_error:
                    out_of_budget += 1
                    message = deadline_error
                elif isinstance(exc, DependencyError):
                    logger.warning(
                        "Biblissima batch item %s rejected: %s", client_id, exc
                    )
                    message = _dependency_error_message(exc)
                else:
                    logger.exception(
                        "Biblissima batch create failed for item %s", client_id
                    )
                    message = _("Creation failed for this item.")
                results.append(
                    {"clientId": client_id, "status": "failed", "error": message}
                )
                continue

            survivors.append((client_id, rid, item_tiles, proj or None))
            results.append(
                {"clientId": client_id, "status": "created", "resourceId": str(rid)}
            )

        # ---- Pass 2 — survivors only, ONE short transaction (all-or-nothing) --
        if survivors:
            try:
                with transaction.atomic():
                    survivor_rids = [rid for _cid, rid, _tiles, _proj in survivors]
                    # Insert ResourceInstance rows for survivors ONLY (no
                    # orphans), in ONE bulk INSERT, with the rids already
                    # referenced by the staged tiles.
                    self._bulk_create_resources(
                        graph_id, len(survivor_rids), request.user, ids=survivor_rids
                    )

                    TileModel.objects.bulk_create(self._tile_buffer)
                    self._run_hook(
                        self._tile_buffer, nodes_by_id, factory, "post_tile_save"
                    )

                    # Fetch the survivor Resource objects (their rows now exist)
                    # for the descriptor + editlog writes.
                    resources_by_id = {
                        str(r.pk): r
                        for r in Resource.objects.select_related(
                            "graph__publication"
                        ).filter(pk__in=survivor_rids)
                    }
                    # Single graph per call -> survivor order is already
                    # parent-first (parents come from prior committed calls).
                    ordered_resources = [
                        resources_by_id[str(rid)] for rid in survivor_rids
                    ]
                    self._batch_save_descriptors(ordered_resources)

                    for _cid, rid, item_tiles, _proj in survivors:
                        self._write_editlog(
                            item_tiles,
                            resources_by_id[str(rid)],
                            request.user,
                            batch_tx,
                        )
                        self._write_creation_edit(
                            resources_by_id[str(rid)], request.user, batch_tx
                        )

                    by_project = {}
                    for _cid, rid, _tiles, project_id in survivors:
                        if project_id:
                            by_project.setdefault(str(project_id), []).append(rid)
                    for project_id, ids in by_project.items():
                        self._link_to_project_batch(
                            ids, project_id, batch_tx, request.user
                        )
            except Exception:
                # ANY Pass-2 failure rolls this atomic back -> no survivor
                # committed -> unattributed 500. Manifests imported in
                # Pass 1 remain (benign/dedupable).
                logger.exception("Biblissima batch creation failed")
                _count_created_items(
                    resource_type,
                    [
                        (
                            {**result, "status": "failed"}
                            if result.get("status") == "created"
                            else result
                        )
                        for result in results
                    ],
                    out_of_budget,
                )
                return JsonResponse({"error": "Batch creation failed"}, status=500)

        # Schedule ES indexing for the committed batch via the on_commit seam.
        # With BIBLISSIMA_ASYNC_INDEXING=False (default), this is a
        # behaviour-identical replacement for the previous inline
        # index_resources_by_transaction call, but strictly post-commit.
        if survivors and workflow_tx:
            # A workflow's id spans every chunk: index this chunk's resources
            # and projects, not everything the run wrote so far.
            index_ids = [str(rid) for _cid, rid, _tiles, _proj in survivors]
            index_ids += sorted({str(p) for *_head, p in survivors if p})
            self._defer_indexing(resource_ids=index_ids)
        elif survivors:
            self._defer_indexing(tx_id=batch_tx)

        _count_created_items(resource_type, results, out_of_budget)
        return JsonResponse({"results": results})


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaAddAltNameView(View):
    """Add a Biblissima label as alternative name to an existing resource.

    A Place given ``biblissimaQid`` also receives the GeoNames identifier and
    point it lacks (``_enrich_existing_place``), whether or not the name was
    already present; the answer lists them under ``placeGeo``. The requesting
    user must be allowed to edit that resource (Arches' per-record edit rule),
    else the answer is a 403.
    """

    def post(self, request):
        import json

        from django.db import transaction

        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        resource_id = body.get("resourceId", "")
        graph_id = body.get("graphId", "")
        label = body.get("label", "").strip()

        if (
            not isinstance(resource_id, str)
            or not resource_id
            or not label
            or graph_id not in DEP_NAME_CONFIG
        ):
            return JsonResponse(
                {"error": "Missing resourceId, label, or invalid graphId"}, status=400
            )

        resource_id = _canonical_uuid(resource_id) or resource_id
        if not _can_edit(request.user, resource_id):
            return JsonResponse({"error": "Forbidden"}, status=403)

        name_conf = DEP_NAME_CONFIG[graph_id]
        creator = BiblissimaCreateResourceView()

        already_present = any(
            isinstance(lang_data, dict)
            and lang_data.get("value", "").strip().lower() == label.lower()
            for tile in Tile.objects.filter(
                nodegroup_id=name_conf["ng"],
                resourceinstance_id=resource_id,
            )
            for lang_data in tile.data.get(name_conf["label"], {}).values()
        )

        if not already_present:
            try:
                tile = Tile(
                    tileid=uuid.uuid4(),
                    nodegroup_id=name_conf["ng"],
                    resourceinstance_id=resource_id,
                    data={
                        name_conf["label"]: creator._i18n_string(label),
                        name_conf["language"]: creator._concept_list([CONCEPT_FRENCH]),
                        name_conf["type"]: creator._concept_list(
                            [CONCEPT_ALTERNATE_TITLES]
                        ),
                    },
                    sortorder=0,
                )
                transaction_id = uuid.uuid4()
                with transaction.atomic():
                    tile.save(index=False, transaction_id=transaction_id)
                    creator._attribute_tile_save(
                        tile.tileid, transaction_id, request.user
                    )

                # Route through the defer seam (post-commit; honors
                # BIBLISSIMA_ASYNC_INDEXING) rather than an inline resource.index().
                creator._defer_indexing(resource_ids=[str(resource_id)])
            except Exception:
                logger.exception("Failed to add alt name to resource %s", resource_id)
                return JsonResponse(
                    {"error": "Failed to add alternative name"}, status=500
                )

        place_geo = []
        place_qid = body.get("biblissimaQid")
        if graph_id == PLACE_GRAPH_ID and place_qid:
            place_geo = creator._enrich_existing_place(
                resource_id, place_qid, request.user
            )

        if already_present:
            return JsonResponse(
                {
                    "status": "already_exists",
                    "message": "Name already present",
                    "placeGeo": place_geo,
                }
            )
        return JsonResponse(
            {
                "status": "added",
                "message": "Alternative name added",
                "placeGeo": place_geo,
            }
        )


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaStatsView(View):
    """Debug/admin tool exposing outbound Biblissima traffic counters.

    Restricted to authenticated staff users. Intended for quick sanity checks
    after a deploy or during debugging (e.g. "is Biblissima rate-limiting us?",
    "is the cache filling up?"). Not a replacement for proper observability:

    - Counters live in process memory and reset on every Django restart.
    - Each gunicorn worker keeps its own counters, so values are per-process
      and can be misleading when multiple workers are running.

    For long-term observability, wire django-prometheus or ship 429/5xx
    events to an external collector.
    """

    @method_decorator(never_cache)
    def get(self, request):
        if not request.user.is_authenticated or not request.user.is_staff:
            return JsonResponse({"error": "Forbidden"}, status=403)

        with _biblissima_stats_lock:
            stats = dict(_biblissima_stats)
        stats["semaphore_capacity"] = _BIBLISSIMA_CONCURRENCY_LIMIT
        total_cache_lookups = stats["cache_hits"] + stats["cache_misses"]
        stats["cache_hit_ratio"] = (
            round(stats["cache_hits"] / total_cache_lookups, 3)
            if total_cache_lookups
            else None
        )
        return JsonResponse(stats)


@method_decorator(
    group_required("Resource Editor", raise_exception=True), name="dispatch"
)
class BiblissimaLinkToProjectView(View):
    """Idempotently link an existing resource to a Project's studied objects.

    Used by the step-3 parent-resolver (parentResolver.js) for Documents that
    were matched in Arches or manually picked, where the create-resource path
    is not invoked. Created Documents are linked through their dependencies
    payload directly. The dedup happens inside _link_to_project (cf. Task 1.7).

    ``resourceId`` and ``projectId`` must be uuid strings. The requesting
    user must be allowed to edit the project and to read the resource
    (Arches' per-record rules), else the answer is a 403 and nothing is
    written; a project that does not exist is refused like an uneditable one.
    """

    def post(self, request):
        import json

        from django.db import transaction

        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        resource_id = body.get("resourceId")
        project_id = body.get("projectId")
        if not resource_id or not project_id:
            return JsonResponse(
                {"error": "resourceId and projectId are required"},
                status=400,
            )

        resource_id = _canonical_uuid(resource_id)
        project_id = _canonical_uuid(project_id)
        if resource_id is None or project_id is None:
            return JsonResponse({"error": "Invalid UUID"}, status=400)

        if not _can_edit(request.user, project_id) or not _can_read(
            request.user, resource_id
        ):
            return JsonResponse({"error": "Forbidden"}, status=403)

        # Reuse the helper on BiblissimaCreateResourceView so the dedup logic
        # stays in a single place. An ad-hoc link gets a transaction id of its own.
        # _link_to_project takes a select_for_update row lock, so it MUST run
        # inside a transaction.
        creator = BiblissimaCreateResourceView()
        try:
            with transaction.atomic():
                creator._link_to_project(
                    resource_id,
                    project_id,
                    transaction_id=None,
                    user=request.user,
                )
        except Exception:
            logger.exception(
                "Failed to link resource %s to project %s", resource_id, project_id
            )
            return JsonResponse({"error": "Link failed"}, status=500)

        # The project tile is written with index=False, so its ES doc must be
        # refreshed post-commit — otherwise the newly-linked resource never
        # appears in the project's studied-objects search (finding #6).
        creator._defer_indexing(resource_ids=[str(project_id)])
        return JsonResponse({"ok": True})
