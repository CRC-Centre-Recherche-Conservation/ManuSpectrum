import importlib
import json
from pathlib import Path

from django.apps import apps
from django.db import connection
from django.test import TestCase

from arches.app.models.models import Plugin

migration = importlib.import_module("manuspectrum.migrations.0008_workflow_plugins")

WORKFLOWS = sorted(Path(migration.WORKFLOWS_DIR).glob("*.json"))


def snapshot():
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM plugins ORDER BY pluginid")
        return [tuple(str(v) for v in row) for row in cursor.fetchall()]


def details():
    return [json.loads(p.read_text(encoding="utf-8")) for p in WORKFLOWS]


class WorkflowPluginsTests(TestCase):
    def test_the_migration_depends_on_the_core_migration_adding_the_help_field(self):
        self.assertIn(
            ("models", "9558_add_plugin_help"), migration.Migration.dependencies
        )

    def test_five_workflow_files(self):
        self.assertEqual(len(WORKFLOWS), 5)

    def test_plugins_registered_with_json_ids_slugs_names(self):
        for d in details():
            plugin = Plugin.objects.get(pluginid=d["pluginid"])
            self.assertEqual(plugin.slug, d["slug"])
            self.assertEqual(plugin.componentname, d["componentname"])
            self.assertEqual(plugin.name.serialize(use_raw_i18n_json=True), d["name"])
            self.assertEqual(plugin.component, d["component"])

    def test_forward_on_empty_table_creates_them(self):
        Plugin.objects.filter(pluginid__in=[d["pluginid"] for d in details()]).delete()
        migration.register_plugins(apps, None)
        self.assertEqual(
            Plugin.objects.filter(
                pluginid__in=[d["pluginid"] for d in details()]
            ).count(),
            5,
        )

    def test_running_twice_changes_nothing(self):
        before = snapshot()
        migration.register_plugins(apps, None)
        migration.register_plugins(apps, None)
        self.assertEqual(snapshot(), before)

    def test_existing_row_is_not_modified(self):
        d = details()[0]
        Plugin.objects.filter(pluginid=d["pluginid"]).update(icon="fa fa-custom")
        migration.register_plugins(apps, None)
        self.assertEqual(
            Plugin.objects.get(pluginid=d["pluginid"]).icon, "fa fa-custom"
        )


class MeasurementFilesWorkflowTests(TestCase):
    PLUGIN_ID = "aaf54d75-ec9c-48da-84d8-de3b2d13745a"

    def plugin(self):
        return Plugin.objects.get(pluginid=self.PLUGIN_ID)

    def test_it_is_registered_with_its_fixed_id_slug_and_component(self):
        plugin = self.plugin()
        self.assertEqual(plugin.slug, "measurement-files-workflow")
        self.assertEqual(plugin.componentname, "measurement-files-workflow")
        self.assertEqual(
            plugin.component, "views/components/plugins/measurement-files-workflow"
        )
        self.assertEqual(plugin.icon, "fa fa-flask")
        self.assertEqual(plugin.sortorder, 2)
        self.assertEqual(plugin.helptemplate, "measurement-files-workflow-help")

    def test_it_is_named_in_english_and_french(self):
        self.assertEqual(
            self.plugin().name.serialize(use_raw_i18n_json=True),
            {"en": "Measurement files", "fr": "Fichiers de mesure"},
        )

    def test_it_is_a_workflow_card_that_is_not_a_page_of_its_own(self):
        config = self.plugin().config
        self.assertIs(config["is_workflow"], True)
        self.assertIs(config["show"], False)
        self.assertEqual(config["thumbnailBackgroundColor"], "#4a9d8c")
        self.assertEqual(config["thumbnailCircleColor"], "#7ebdb0")
        self.assertEqual(set(config["description"]), {"en", "fr"})


class AnalysisCampaignWorkflowTests(TestCase):
    PLUGIN_ID = "4063bed5-134e-4bec-89df-b3d65084d42b"

    def plugin(self):
        return Plugin.objects.get(pluginid=self.PLUGIN_ID)

    def test_it_is_registered_with_its_fixed_id_slug_and_component(self):
        plugin = self.plugin()
        self.assertEqual(plugin.slug, "analysis-campaign-workflow")
        self.assertEqual(plugin.componentname, "analysis-campaign-workflow")
        self.assertEqual(
            plugin.component, "views/components/plugins/analysis-campaign-workflow"
        )
        self.assertEqual(plugin.icon, "fa fa-table")
        self.assertEqual(plugin.sortorder, 1)
        self.assertEqual(plugin.helptemplate, "analysis-campaign-workflow-help")

    def test_it_is_named_in_english_and_french(self):
        self.assertEqual(
            self.plugin().name.serialize(use_raw_i18n_json=True),
            {"en": "Analysis campaign", "fr": "Campagne d'analyses"},
        )

    def test_it_is_a_workflow_card_that_is_not_a_page_of_its_own(self):
        config = self.plugin().config
        self.assertIs(config["is_workflow"], True)
        self.assertIs(config["show"], False)
        self.assertEqual(config["thumbnailBackgroundColor"], "#5b7fb5")
        self.assertEqual(config["thumbnailCircleColor"], "#8fa9d1")
        self.assertEqual(
            config["description"],
            {
                "en": "Create the analyses of a measurement campaign on a document from the laboratory's data files and tables",
                "fr": "Créer les analyses d'une campagne de mesures sur un document à partir des fichiers de données et des tableaux du laboratoire",
            },
        )
