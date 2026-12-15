"""Tests of manuspectrum.settings_docker.

Each test imports the module in a fresh interpreter whose environment is the
test's own, never the one of the test run. settings_local.py is made
unimportable in that interpreter, as it is absent from the image.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parent.parent

BASE_ENV = {
    "MANUSPECTRUM_SECRET_KEY": "test-key-not-a-secret-" + "0123456789" * 4,
    "DOMAIN_NAMES": "manuspectrum.test www.manuspectrum.test",
    "PUBLIC_SERVER_ADDRESS": "https://manuspectrum.test/",
    "PGDBNAME": "manuspectrum",
    "PGUSERNAME": "postgres",
    "PGPASSWORD": "pg-test",
    "PGHOST": "postgres",
    "PGPORT": "5432",
    "ESHOST": "elasticsearch",
    "ESPORT": "9200",
    "ELASTIC_PASSWORD": "es-test",
    "REDIS_BROKER_URL": "redis://redis-broker:6379",
    "REDIS_CACHE_URL": "redis://redis-cache:6379/",
    "CANTALOUPE_HOST": "cantaloupe",
    "CANTALOUPE_PORT": "8182",
    "CONTACT_EMAIL": "contact@manuspectrum.test",
    "DEFAULT_FROM_EMAIL": "noreply@manuspectrum.test",
    "EMAIL_HOST": "smtp.manuspectrum.test",
    "EMAIL_PORT": "25",
}

NAMES = [
    "METRICS_ENABLED",
    "READYZ_ENABLED",
    "READYZ_REDIS_URLS",
    "READYZ_CANTALOUPE",
    "MIDDLEWARE",
    "DEBUG",
    "SECRET_KEY",
    "ENABLE_USER_SIGNUP",
    "ENABLE_TWO_FACTOR_AUTHENTICATION",
    "FORCE_TWO_FACTOR_AUTHENTICATION",
    "RELATED_RESOURCES_EXPORT_LIMIT",
    "EXPLORER_UI_ONLY",
    "EXPLORER_MIRADOR_URL",
    "GOOGLE_SITE_VERIFICATION",
    "SESSION_COOKIE_SECURE",
    "CSRF_COOKIE_SECURE",
    "SESSION_COOKIE_HTTPONLY",
    "SECURE_PROXY_SSL_HEADER",
    "SECURE_SSL_REDIRECT",
    "ALLOWED_HOSTS",
    "CSRF_TRUSTED_ORIGINS",
    "PUBLIC_SERVER_ADDRESS",
    "ARCHES_NAMESPACE_FOR_DATA_EXPORT",
    "MEDIA_ROOT",
    "CANTALOUPE_DIR",
    "STATIC_ROOT",
    "CORS_ALLOW_ALL_ORIGINS",
    "CORS_ALLOWED_ORIGINS",
    "DATABASES",
    "ELASTICSEARCH_HOSTS",
    "ELASTICSEARCH_HTTP_PORT",
    "ELASTICSEARCH_CONNECTION_OPTIONS",
    "ELASTICSEARCH_PREFIX",
    "CELERY_BROKER_URL",
    "CACHES",
    "CACHE_CODE_VERSION",
    "CANTALOUPE_HTTP_ENDPOINT",
    "CANTALOUPE_INTERNAL_ENDPOINT",
    "CONTACT_EMAIL",
    "DEFAULT_FROM_EMAIL",
    "SERVER_EMAIL",
    "MAILERS",
    "INSTALLED_APPS",
    "MIDDLEWARE",
    "LOGGING",
    "BIBLISSIMA_ASYNC_INDEXING",
    "CELERY_WORKER_HIJACK_ROOT_LOGGER",
    "SILENCED_SYSTEM_CHECKS",
    "RATELIMIT_IP_META_KEY",
    "SECURE_HSTS_SECONDS",
    "USE_X_FORWARDED_HOST",
    "X_FRAME_OPTIONS",
    "JWT_KEY",
    "TEMPLATES",
]

PROBE = textwrap.dedent("""
    import json, sys, types
    sys.modules["manuspectrum.settings_local"] = None
    sys.modules["settings_local"] = None
    if {fake_local!r}:
        sys.modules["manuspectrum.settings_local"] = types.ModuleType("manuspectrum.settings_local")
    try:
        import manuspectrum.settings_docker as s
    except Exception as error:
        print(json.dumps({{"error": type(error).__name__, "message": str(error)}}))
    else:
        values = {{name: getattr(s, name, None) for name in {names!r}}}
        values["SITE_URL"] = s.EXTRA_EMAIL_CONTEXT["site_url"]
        print(json.dumps(values, default=str))
    """)


def load(env, fake_local=False):
    """Import settings_docker under `env` alone and return its values or its error."""
    with tempfile.TemporaryDirectory() as home:
        result = subprocess.run(
            [sys.executable, "-c", PROBE.format(fake_local=fake_local, names=NAMES)],
            env={
                "PATH": os.environ["PATH"],
                "HOME": home,
                "PYTHONPATH": str(ROOT),
                "DJANGO_SETTINGS_MODULE": "manuspectrum.settings_docker",
                **env,
            },
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=180,
        )
    if result.returncode != 0:
        raise AssertionError(result.stderr[-3000:])
    return json.loads(result.stdout.strip().splitlines()[-1])


class SettingsDockerTests(SimpleTestCase):
    def assertRefused(self, env, fragment, **options):
        values = load(env, **options)
        self.assertEqual(values.get("error"), "ImproperlyConfigured", values)
        self.assertIn(fragment, values["message"])

    def test_readyz_is_on_and_probes_both_redis_instances(self):
        values = load(BASE_ENV)
        self.assertIs(values["READYZ_ENABLED"], True)
        self.assertIs(values["READYZ_CANTALOUPE"], True)
        self.assertEqual(
            values["READYZ_REDIS_URLS"],
            {
                "redis-broker": "redis://redis-broker:6379/0",
                "redis-cache": "redis://redis-cache:6379/0",
            },
        )
        self.assertIs(
            load(dict(BASE_ENV, READYZ_CANTALOUPE="false"))["READYZ_CANTALOUPE"],
            False,
        )

    def test_self_signup_is_closed(self):
        self.assertIs(load(BASE_ENV)["ENABLE_USER_SIGNUP"], False)

    def test_two_factor_is_enrolled_first_and_enforced_by_the_environment(self):
        values = load(BASE_ENV)
        self.assertIs(values["ENABLE_TWO_FACTOR_AUTHENTICATION"], True)
        self.assertIs(values["FORCE_TWO_FACTOR_AUTHENTICATION"], False)
        forced = load(dict(BASE_ENV, FORCE_TWO_FACTOR_AUTHENTICATION="true"))
        self.assertIs(forced["FORCE_TWO_FACTOR_AUTHENTICATION"], True)

    def test_a_mistyped_two_factor_enforcement_refuses_to_start(self):
        for text in ("ture", "enforce"):
            with self.subTest(value=text):
                values = load(dict(BASE_ENV, FORCE_TWO_FACTOR_AUTHENTICATION=text))
                self.assertEqual(values.get("error"), "ImproperlyConfigured", values)

    def test_the_related_resources_cap_comes_from_the_environment(self):
        self.assertEqual(load(BASE_ENV)["RELATED_RESOURCES_EXPORT_LIMIT"], 500)
        values = load(dict(BASE_ENV, RELATED_RESOURCES_EXPORT_LIMIT="300"))
        self.assertEqual(values["RELATED_RESOURCES_EXPORT_LIMIT"], 300)

    def test_a_cap_that_is_not_a_positive_number_refuses_to_start(self):
        for text in ("0", "-5", "mille", "1e3"):
            with self.subTest(value=text):
                values = load(dict(BASE_ENV, RELATED_RESOURCES_EXPORT_LIMIT=text))
                self.assertEqual(values.get("error"), "ImproperlyConfigured", values)

    def test_the_explorer_api_guard_enforces_by_default(self):
        self.assertEqual(load(BASE_ENV)["EXPLORER_UI_ONLY"], "enforce")
        for text in ("observe", "off", " Enforce "):
            with self.subTest(value=text):
                values = load(dict(BASE_ENV, EXPLORER_UI_ONLY=text))
                self.assertEqual(values["EXPLORER_UI_ONLY"], text.strip().lower())

    def test_an_unknown_explorer_guard_mode_refuses_to_start(self):
        for text in ("on", "true", "enforced"):
            with self.subTest(value=text):
                self.assertRefused(
                    dict(BASE_ENV, EXPLORER_UI_ONLY=text), "EXPLORER_UI_ONLY"
                )

    def test_the_mirador_viewer_is_empty_by_default_and_must_be_an_https_address(self):
        demo = "https://crc-centre-recherche-conservation.github.io/mirador-xyviewer/"
        self.assertEqual(load(BASE_ENV)["EXPLORER_MIRADOR_URL"], "")
        self.assertEqual(
            load(dict(BASE_ENV, EXPLORER_MIRADOR_URL="  "))["EXPLORER_MIRADOR_URL"], ""
        )
        values = load(dict(BASE_ENV, EXPLORER_MIRADOR_URL=f" {demo} "))
        self.assertEqual(values["EXPLORER_MIRADOR_URL"], demo)
        for text in (
            "http://viewer.example/",
            "javascript:alert(1)",
            "viewer.example/mirador",
            "https://",
            "https://user:pw@viewer.example/",
            "https://viewer.example/a b",
        ):
            with self.subTest(value=text):
                self.assertRefused(
                    dict(BASE_ENV, EXPLORER_MIRADOR_URL=text), "EXPLORER_MIRADOR_URL"
                )

    def test_the_search_console_token_is_empty_by_default_and_must_be_a_plain_token(
        self,
    ):
        self.assertEqual(load(BASE_ENV)["GOOGLE_SITE_VERIFICATION"], "")
        values = load(dict(BASE_ENV, GOOGLE_SITE_VERIFICATION=" aB-9_x "))
        self.assertEqual(values["GOOGLE_SITE_VERIFICATION"], "aB-9_x")
        self.assertRefused(
            dict(BASE_ENV, GOOGLE_SITE_VERIFICATION='x"><script>'),
            "GOOGLE_SITE_VERIFICATION",
        )

    def test_metrics_are_on_with_prometheus_middleware_around_the_stack(self):
        values = load(BASE_ENV)
        self.assertIs(values["METRICS_ENABLED"], True)
        middleware = values["MIDDLEWARE"]
        self.assertEqual(
            middleware[0], "django_prometheus.middleware.PrometheusBeforeMiddleware"
        )
        self.assertEqual(
            middleware[1], "manuspectrum.observability.middleware.RequestIdMiddleware"
        )
        self.assertEqual(
            middleware[-1], "django_prometheus.middleware.PrometheusAfterMiddleware"
        )

    def test_client_address_comes_from_nginx_and_edge_owned_checks_are_silenced(self):
        values = load(BASE_ENV)
        self.assertEqual(
            values["RATELIMIT_IP_META_KEY"], "manuspectrum.utils.client_ip.client_ip"
        )
        for check in ("security.W004", "security.W008", "staticfiles.W004"):
            self.assertIn(check, values["SILENCED_SYSTEM_CHECKS"])
        self.assertFalse(values["SECURE_HSTS_SECONDS"] or 0)
        self.assertFalse(values["USE_X_FORWARDED_HOST"])

    def test_missing_required_variable_is_refused(self):
        for name in (
            "MANUSPECTRUM_SECRET_KEY",
            "DOMAIN_NAMES",
            "PUBLIC_SERVER_ADDRESS",
            "PGHOST",
            "REDIS_BROKER_URL",
            "EMAIL_HOST",
        ):
            with self.subTest(name=name):
                env = dict(BASE_ENV)
                del env[name]
                self.assertRefused(env, name)

    def test_development_or_short_secret_key_is_refused(self):
        for key in ("django-insecure-" + "x" * 50, "short-key"):
            with self.subTest(key=key[:20]):
                self.assertRefused(
                    dict(BASE_ENV, MANUSPECTRUM_SECRET_KEY=key),
                    "MANUSPECTRUM_SECRET_KEY",
                )

    def test_development_key_of_settings_py_is_refused(self):
        source = (ROOT / "manuspectrum" / "settings.py").read_text(encoding="utf-8")
        match = re.search(
            r'os\.environ\.get\(\s*"MANUSPECTRUM_SECRET_KEY",\s*"([^"]+)"', source
        )
        self.assertIsNotNone(match, "development key fallback not found")
        values = load(dict(BASE_ENV, MANUSPECTRUM_SECRET_KEY=match.group(1)))
        self.assertEqual(values.get("error"), "ImproperlyConfigured")
        self.assertNotIn(match.group(1), values["message"])

    def test_jwt_key_follows_the_secret_key(self):
        values = load(BASE_ENV)
        self.assertEqual(values["JWT_KEY"], BASE_ENV["MANUSPECTRUM_SECRET_KEY"])

    def test_frame_options_warning_is_silenced_with_sameorigin_kept(self):
        values = load(BASE_ENV)
        self.assertEqual(values["X_FRAME_OPTIONS"], "SAMEORIGIN")
        self.assertIn("security.W019", values["SILENCED_SYSTEM_CHECKS"])

    def test_secret_file_wins_over_the_variable(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write("from-file\n")
        self.addCleanup(os.unlink, handle.name)
        values = load(dict(BASE_ENV, PGPASSWORD_FILE=handle.name))
        self.assertEqual(values["DATABASES"]["default"]["PASSWORD"], "from-file")

    def test_unreadable_secret_file_is_refused(self):
        self.assertRefused(
            dict(BASE_ENV, PGPASSWORD_FILE="/nonexistent/pg_password"),
            "PGPASSWORD_FILE",
        )

    def test_public_host_must_be_the_host_of_the_public_address(self):
        self.assertRefused(
            dict(BASE_ENV, PUBLIC_HOST="www.manuspectrum.test"), "PUBLIC_HOST"
        )
        values = load(dict(BASE_ENV, PUBLIC_HOST="manuspectrum.test"))
        self.assertNotIn("error", values)

    def test_public_address_host_must_be_a_domain_name(self):
        self.assertRefused(
            dict(BASE_ENV, PUBLIC_SERVER_ADDRESS="https://other.test/"),
            "DOMAIN_NAMES",
        )

    def test_plain_http_public_address_is_refused(self):
        self.assertRefused(
            dict(BASE_ENV, PUBLIC_SERVER_ADDRESS="http://manuspectrum.test/"),
            "PUBLIC_SERVER_ADDRESS",
        )

    def test_public_address_without_a_trailing_slash_is_refused(self):
        self.assertRefused(
            dict(BASE_ENV, PUBLIC_SERVER_ADDRESS="https://manuspectrum.test"),
            "end with a slash",
        )

    def test_templates_are_not_in_debug_mode(self):
        values = load(BASE_ENV)
        self.assertIs(values["TEMPLATES"][0]["OPTIONS"]["debug"], False)

    def test_settings_local_is_refused(self):
        self.assertRefused(BASE_ENV, "settings_local", fake_local=True)

    def test_production_values_are_fixed(self):
        values = load(BASE_ENV)
        self.assertIs(values["DEBUG"], False)
        self.assertIs(values["SESSION_COOKIE_SECURE"], True)
        self.assertIs(values["CSRF_COOKIE_SECURE"], True)
        self.assertIs(values["SESSION_COOKIE_HTTPONLY"], True)
        self.assertEqual(
            values["SECURE_PROXY_SSL_HEADER"], ["HTTP_X_FORWARDED_PROTO", "https"]
        )
        self.assertIs(values["SECURE_SSL_REDIRECT"], False)
        self.assertEqual(values["MEDIA_ROOT"], "/srv/media")
        self.assertEqual(values["CANTALOUPE_DIR"], "/srv/media/uploadedfiles")
        self.assertEqual(values["STATIC_ROOT"], "/app/static")
        self.assertIs(values["CORS_ALLOW_ALL_ORIGINS"], False)
        self.assertEqual(values["CORS_ALLOWED_ORIGINS"], [])
        self.assertFalse([app for app in values["INSTALLED_APPS"] if "silk" in app])
        self.assertFalse([m for m in values["MIDDLEWARE"] if "silk" in m])

    def test_missing_node_modules_directory_check_is_silenced(self):
        values = load(BASE_ENV)
        self.assertIn("staticfiles.W004", values["SILENCED_SYSTEM_CHECKS"])

    def test_hosts_origins_and_public_address_come_from_the_environment(self):
        values = load(BASE_ENV)
        self.assertEqual(
            values["ALLOWED_HOSTS"],
            ["manuspectrum.test", "www.manuspectrum.test", "web"],
        )
        self.assertEqual(
            values["CSRF_TRUSTED_ORIGINS"],
            ["https://manuspectrum.test", "https://www.manuspectrum.test"],
        )
        self.assertEqual(values["PUBLIC_SERVER_ADDRESS"], "https://manuspectrum.test/")
        self.assertEqual(
            values["ARCHES_NAMESPACE_FOR_DATA_EXPORT"], "https://manuspectrum.test/"
        )
        self.assertEqual(values["SITE_URL"], "https://manuspectrum.test")

    def test_each_redis_alias_points_at_its_instance(self):
        values = load(BASE_ENV)
        caches = values["CACHES"]
        self.assertEqual(values["CELERY_BROKER_URL"], "redis://redis-broker:6379/0")
        self.assertEqual(caches["iiif_auth"]["LOCATION"], "redis://redis-broker:6379/3")
        self.assertEqual(caches["iiif_auth"]["KEY_PREFIX"], "ms-iiif-auth")
        self.assertEqual(caches["default"]["LOCATION"], "redis://redis-cache:6379/0")
        self.assertEqual(
            caches["default"]["KEY_PREFIX"], f"ms:{values['CACHE_CODE_VERSION']}"
        )
        self.assertEqual(
            caches["user_permission"]["LOCATION"], "redis://redis-cache:6379/1"
        )

    def test_services_come_from_the_environment(self):
        values = load(BASE_ENV)
        database = values["DATABASES"]["default"]
        self.assertEqual(database["ENGINE"], "django.contrib.gis.db.backends.postgis")
        self.assertEqual(database["POSTGIS_TEMPLATE"], "template_postgis")
        self.assertEqual(
            (
                database["NAME"],
                database["USER"],
                database["PASSWORD"],
                database["HOST"],
            ),
            ("manuspectrum", "postgres", "pg-test", "postgres"),
        )
        self.assertIn("cursor_tuple_fraction=1", database["OPTIONS"]["options"])
        self.assertEqual(
            values["ELASTICSEARCH_HOSTS"],
            [{"scheme": "http", "host": "elasticsearch", "port": 9200}],
        )
        self.assertEqual(
            values["ELASTICSEARCH_CONNECTION_OPTIONS"]["basic_auth"],
            ["elastic", "es-test"],
        )
        self.assertEqual(values["ELASTICSEARCH_HTTP_PORT"], "9200")
        self.assertEqual(values["ELASTICSEARCH_PREFIX"], "manuspectrum")
        self.assertEqual(
            values["CANTALOUPE_INTERNAL_ENDPOINT"], "http://cantaloupe:8182/"
        )

    def test_cantaloupe_endpoint_mints_public_canvas_ids(self):
        values = load(BASE_ENV)
        self.assertEqual(
            values["CANTALOUPE_HTTP_ENDPOINT"],
            "https://manuspectrum.test/iiifserver/",
        )

    def test_mail_defaults_suit_a_relay_without_tls_or_authentication(self):
        values = load(BASE_ENV)
        options = values["MAILERS"]["default"]["OPTIONS"]
        self.assertEqual(
            (options["host"], options["port"]), ("smtp.manuspectrum.test", 25)
        )
        self.assertIs(options["use_tls"], False)
        self.assertEqual(options["timeout"], 30)
        self.assertEqual((options["username"], options["password"]), ("", ""))
        self.assertEqual(values["DEFAULT_FROM_EMAIL"], "noreply@manuspectrum.test")
        self.assertEqual(values["SERVER_EMAIL"], "noreply@manuspectrum.test")

    def test_sender_never_falls_back_to_the_contact_address(self):
        for value in (None, "", "   "):
            with self.subTest(value=value):
                env = dict(BASE_ENV)
                if value is None:
                    del env["DEFAULT_FROM_EMAIL"]
                else:
                    env["DEFAULT_FROM_EMAIL"] = value
                self.assertRefused(env, "DEFAULT_FROM_EMAIL")

    def test_booleans_are_parsed_strictly(self):
        self.assertIs(
            load(dict(BASE_ENV, EMAIL_USE_TLS="true"))["MAILERS"]["default"]["OPTIONS"][
                "use_tls"
            ],
            True,
        )
        self.assertRefused(dict(BASE_ENV, EMAIL_USE_TLS="maybe"), "EMAIL_USE_TLS")

    def test_statement_timeout_applies_to_the_connection_options(self):
        default = load(BASE_ENV)["DATABASES"]["default"]["OPTIONS"]["options"]
        self.assertIn("cursor_tuple_fraction=1", default)
        self.assertIn("-c statement_timeout=60000", default)
        custom = load(dict(BASE_ENV, PG_STATEMENT_TIMEOUT_MS="5000"))
        self.assertIn(
            "-c statement_timeout=5000",
            custom["DATABASES"]["default"]["OPTIONS"]["options"],
        )

    def test_statement_timeout_zero_sets_none(self):
        options = load(dict(BASE_ENV, PG_STATEMENT_TIMEOUT_MS="0"))["DATABASES"][
            "default"
        ]["OPTIONS"]["options"]
        self.assertNotIn("statement_timeout", options)
        self.assertIn("cursor_tuple_fraction=1", options)

    def test_idle_in_transaction_timeout_applies_to_the_connection_options(self):
        default = load(BASE_ENV)["DATABASES"]["default"]["OPTIONS"]["options"]
        self.assertIn("-c idle_in_transaction_session_timeout=60000", default)
        custom = load(dict(BASE_ENV, PG_IDLE_IN_TRANSACTION_TIMEOUT_MS="5000"))
        self.assertIn(
            "-c idle_in_transaction_session_timeout=5000",
            custom["DATABASES"]["default"]["OPTIONS"]["options"],
        )

    def test_idle_in_transaction_timeout_zero_sets_none(self):
        options = load(dict(BASE_ENV, PG_IDLE_IN_TRANSACTION_TIMEOUT_MS="0"))[
            "DATABASES"
        ]["default"]["OPTIONS"]["options"]
        self.assertNotIn("idle_in_transaction", options)
        self.assertIn("cursor_tuple_fraction=1", options)

    def test_invalid_idle_in_transaction_timeout_is_refused(self):
        for value in ("soon", "-1"):
            with self.subTest(value=value):
                self.assertRefused(
                    dict(BASE_ENV, PG_IDLE_IN_TRANSACTION_TIMEOUT_MS=value),
                    "PG_IDLE_IN_TRANSACTION_TIMEOUT_MS",
                )

    def test_invalid_statement_timeout_is_refused(self):
        for value in ("soon", "-1"):
            with self.subTest(value=value):
                self.assertRefused(
                    dict(BASE_ENV, PG_STATEMENT_TIMEOUT_MS=value),
                    "PG_STATEMENT_TIMEOUT_MS",
                )

    def test_email_password_comes_from_its_secret_file_and_may_be_empty(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write("relay-secret\n")
        self.addCleanup(os.unlink, handle.name)
        values = load(dict(BASE_ENV, EMAIL_HOST_PASSWORD_FILE=handle.name))
        self.assertEqual(
            values["MAILERS"]["default"]["OPTIONS"]["password"], "relay-secret"
        )
        with tempfile.NamedTemporaryFile("w", delete=False) as empty:
            pass
        self.addCleanup(os.unlink, empty.name)
        values = load(dict(BASE_ENV, EMAIL_HOST_PASSWORD_FILE=empty.name))
        self.assertEqual(values["MAILERS"]["default"]["OPTIONS"]["password"], "")

    def test_logging_writes_json_to_the_console_and_counts_errors(self):
        logging_config = load(BASE_ENV)["LOGGING"]
        self.assertEqual(
            logging_config["formatters"]["main"]["()"],
            "manuspectrum.observability.logging.JsonFormatter",
        )
        classes = {h["class"] for h in logging_config["handlers"].values()}
        self.assertEqual(
            classes,
            {
                "logging.StreamHandler",
                "manuspectrum.observability.logging.LogRecordCounter",
            },
        )
        for handler in logging_config["handlers"].values():
            self.assertNotIn("filename", handler)

    def test_log_format_text_and_unknown_format(self):
        logging_config = load(dict(BASE_ENV, MS_LOG_FORMAT="text"))["LOGGING"]
        self.assertEqual(
            logging_config["formatters"]["main"]["()"],
            "manuspectrum.observability.logging.TextFormatter",
        )
        self.assertRefused(dict(BASE_ENV, MS_LOG_FORMAT="xml"), "MS_LOG_FORMAT")

    def test_celery_keeps_the_django_logging(self):
        self.assertIs(load(BASE_ENV)["CELERY_WORKER_HIJACK_ROOT_LOGGER"], False)


LOGGER_PROBE = textwrap.dedent("""
    import json, logging, sys
    sys.modules["manuspectrum.settings_local"] = None
    sys.modules["settings_local"] = None
    import django
    django.setup()
    names = ["django", "django.request", "django.security", "django.security.DisallowedHost"]
    classes = {}
    for name in names:
        found, logger = [], logging.getLogger(name)
        while logger:
            found += [type(h).__name__ for h in logger.handlers]
            if not logger.propagate:
                break
            logger = logger.parent
        classes[name] = found
    print(json.dumps(classes))
    """)


class LoggingTests(SimpleTestCase):
    def test_no_error_is_mailed_to_the_admins(self):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-c", LOGGER_PROBE],
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": home,
                    "PYTHONPATH": str(ROOT),
                    "DJANGO_SETTINGS_MODULE": "manuspectrum.settings_docker",
                    **BASE_ENV,
                    "ADMINS": "ops@manuspectrum.test",
                },
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=180,
            )
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        classes = json.loads(result.stdout.strip().splitlines()[-1])
        for name, handlers in classes.items():
            with self.subTest(logger=name):
                self.assertTrue(handlers)
                self.assertNotIn("AdminEmailHandler", handlers)


CHECK_PROBE = textwrap.dedent("""
    import sys
    sys.modules["manuspectrum.settings_local"] = None
    sys.modules["settings_local"] = None
    import django
    django.setup()
    from django.conf import settings
    from django.contrib.gis.gdal import GDAL_VERSION
    from django.core.management import call_command
    # gis.W001 follows the host's GDAL: the image ships 3.10, the dev VM and
    # the CI runner an older one.
    if GDAL_VERSION < (3, 9):
        settings.SILENCED_SYSTEM_CHECKS = [*settings.SILENCED_SYSTEM_CHECKS, "gis.W001"]
    call_command("check", "--deploy", "--tag", "security", "--fail-level", "WARNING")
    """)


class DeploymentChecksTests(SimpleTestCase):
    def test_deploy_checks_pass_at_warning_level(self):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-c", CHECK_PROBE],
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": home,
                    "PYTHONPATH": str(ROOT),
                    "DJANGO_SETTINGS_MODULE": "manuspectrum.settings_docker",
                    **BASE_ENV,
                },
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=180,
            )
        raised = sorted(set(re.findall(r"\b[\w.]+\.[WE]\d{3}\b", result.stderr)))
        self.assertEqual(result.returncode, 0, f"checks raised {raised}")


JSON_PROBE = textwrap.dedent("""
    import logging, sys
    sys.modules["manuspectrum.settings_local"] = None
    sys.modules["settings_local"] = None
    import django
    django.setup()
    logging.getLogger("manuspectrum.probe").warning(
        "mail %s with password=%s", "ops@manuspectrum.test", "hunter2")
    """)


class JsonLoggingTests(SimpleTestCase):
    def test_a_record_is_one_redacted_json_line(self):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-c", JSON_PROBE],
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": home,
                    "PYTHONPATH": str(ROOT),
                    "DJANGO_SETTINGS_MODULE": "manuspectrum.settings_docker",
                    **BASE_ENV,
                    "DEPLOY_ENVIRONMENT": "rehearsal",
                    "MS_VERSION": "abc1234",
                },
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=180,
            )
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        lines = [
            line for line in result.stdout.splitlines() if "manuspectrum.probe" in line
        ]
        self.assertEqual(len(lines), 1, result.stdout[-3000:])
        record = json.loads(lines[0])
        self.assertEqual(record["message"], "mail [email] with password=[redacted]")
        self.assertEqual(
            (record["environment"], record["version"]), ("rehearsal", "abc1234")
        )


COMPOSE_DIR = ROOT / "deploy" / "compose"


@skipUnless(shutil.which("docker"), "docker CLI missing")
class ComposeEnvironmentTests(SimpleTestCase):
    def test_env_example_and_compose_start_the_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "compose"
            shutil.copytree(
                COMPOSE_DIR, project, ignore=shutil.ignore_patterns("tests", ".env")
            )
            secrets = Path(tmp) / "secrets"
            secrets.mkdir()
            for name in ("pg_password", "elastic_password", "django_secret_key"):
                (secrets / name).write_text("s" * 64)
            (secrets / "email_password").write_text("")
            (Path(tmp) / "media" / "uploadedfiles").mkdir(parents=True)
            env_text = (COMPOSE_DIR / ".env.example").read_text()
            env_text = re.sub(
                r"(?m)^SECRETS_DIR=.*$", f"SECRETS_DIR={secrets}", env_text
            )
            env_text = re.sub(
                r"(?m)^MEDIA_HOST_DIR=.*$", f"MEDIA_HOST_DIR={tmp}/media", env_text
            )
            (project / ".env").write_text(env_text)
            rendered = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--project-directory",
                    str(project),
                    "--env-file",
                    str(project / ".env"),
                    "-f",
                    str(project / "compose.yaml"),
                    "-f",
                    str(project / "compose.prod.yaml"),
                    "config",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            environment = dict(
                line.split("=", 1)
                for line in env_text.splitlines()
                if line and not line.startswith("#") and "=" in line
            )
            environment.update(
                json.loads(rendered.stdout)["services"]["web"]["environment"]
            )
            environment = {
                key: str(value).replace("/run/secrets", str(secrets))
                for key, value in environment.items()
                if value is not None and key != "PROMETHEUS_MULTIPROC_DIR"
            }
            values = load(environment)
        self.assertNotIn("error", values, values)
        self.assertEqual(values["CELERY_BROKER_URL"], "redis://redis-broker:6379/0")
