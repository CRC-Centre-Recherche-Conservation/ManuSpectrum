"""Register the « Campagne d'analyses » workflow and show it to Resource Editor.

Written the way `0021_measurement_files_workflow` is, through the same helpers:
`0008_workflow_plugins.register_plugins` adds the plugin of the JSON file when
the database lacks it, then the grant goes through
`0016_workflow_plugin_access`. A plugin still absent after the registration is
an error. Running this again adds nothing; the reverse does nothing.
"""

from importlib import import_module

from django.db import migrations

access = import_module("manuspectrum.migrations.0016_workflow_plugin_access")
workflow_plugins = import_module("manuspectrum.migrations.0008_workflow_plugins")

ANALYSIS_CAMPAIGN_WORKFLOW = (
    "4063bed5-134e-4bec-89df-b3d65084d42b",
    "analysis-campaign-workflow",
    (access.EDITOR,),
)


def register(apps, schema_editor):
    workflow_plugins.register_plugins(apps, schema_editor)

    Plugin = apps.get_model("models", "Plugin")
    permission = access.object_permission(
        apps, schema_editor.connection.alias, "plugin", "view_plugin"
    )
    pluginid, slug, groups = ANALYSIS_CAMPAIGN_WORKFLOW
    plugin = Plugin.objects.filter(pluginid=pluginid).first()
    if plugin is None:
        plugin = Plugin.objects.filter(slug=slug).first()
    if plugin is None:
        raise RuntimeError(f"Plugin {slug} ({pluginid}) is not registered.")
    access.grant_rows(
        apps,
        permission,
        access.get_content_type(Plugin).pk,
        [(plugin, groups)],
    )


class Migration(migrations.Migration):

    dependencies = [
        ("manuspectrum", "0024_analysis_batch_choices"),
    ]

    operations = [migrations.RunPython(register, migrations.RunPython.noop)]
