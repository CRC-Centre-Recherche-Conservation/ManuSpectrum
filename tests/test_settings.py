"""
ARCHES - a program developed to inventory and manage immovable cultural heritage.
Copyright (C) 2013 J. Paul Getty Trust and World Monuments Fund

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as
published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License
along with this program. If not, see <http://www.gnu.org/licenses/>.
"""

import os

from manuspectrum.settings import *

PACKAGE_NAME = "manuspectrum"

# Existing suites restrict Documents and Components on purpose to exercise the
# code that hides them; grants that predate the guard still hide a record.
SHARED_RECORD_GRAPH_SLUGS = ()

PROJECT_TEST_ROOT = os.path.dirname(__file__)
MEDIA_ROOT = os.path.join(PROJECT_TEST_ROOT, "fixtures", "data")

BUSINESS_DATA_FILES = (
    # Put strings here, like "/home/html/django_templates" or "C:/www/django/templates".
    # Always use forward slashes, even on Windows.
    # Don't forget to use absolute paths, not relative paths.
)

DATABASES = {
    "default": {
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "CONN_MAX_AGE": 0,
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "HOST": "localhost",
        "NAME": "manuspectrum",
        "OPTIONS": {},
        "PASSWORD": "postgis",
        "PORT": "5432",
        "POSTGIS_TEMPLATE": "template_postgis",
        "TEST": {"CHARSET": None, "COLLATION": None, "MIRROR": None, "NAME": None},
        "TIME_ZONE": None,
        "USER": "postgres",
    }
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "test-cache",
        "KEY_PREFIX": f"ms:{CACHE_CODE_VERSION}",
    },
    "user_permission": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "user_permission_cache",
    },
    "iiif_auth": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "iiif-auth-cache",
        "KEY_PREFIX": "ms-iiif-auth",
    },
    "querysets_concepts": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "querysets-concepts-cache",
    },
    "querysets_resource_instances": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "querysets-resource-instances-cache",
    },
}

LOGGING["loggers"]["arches"]["level"] = "ERROR"
LOGGING["loggers"]["manuspectrum.explorer"]["level"] = "WARNING"

# A test runs in one transaction another thread's connection cannot see.
EXPLORER_BACKGROUND_REBUILD = False
EXPLORER_REBUILD_MIN_INTERVAL = 0

ELASTICSEARCH_PREFIX = "test"

ELASTICSEARCH_HOSTS = [
    {
        "scheme": os.environ.get("ES_SCHEME", "https"),
        "host": "localhost",
        "port": 9200,
    }
]

TEST_RUNNER = "arches.test.runner.ArchesTestRunner"
SILENCED_SYSTEM_CHECKS.append(
    "arches.W001",  # Cache backend does not support rate-limiting
)

# Disable manifest fetch rate-limiting in tests (no real time.sleep).
MANIFEST_FETCH_RATE_LIMITS = {}

# No info.json is requested for the canvases of the fixtures; the tests of the
# zone unit switch the read on over a patched fetch.
IIIF_IMAGE_INFO_READ = False

# The suite asserts on the synchronous indexing path and must not depend on the
# developer's settings_local.py, nor enqueue real messages on the broker. Tests
# covering the async path turn it on with override_settings.
BIBLISSIMA_ASYNC_INDEXING = False

# The Explorer API guard is exercised by tests/test_explorer_ui_only.py, which
# switches it on with override_settings.
EXPLORER_UI_ONLY = "off"
