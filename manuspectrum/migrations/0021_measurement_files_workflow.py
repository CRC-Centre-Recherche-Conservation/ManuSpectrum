"""Register the « Fichiers de mesure » workflow and show it to Resource Editor.

`0008_workflow_plugins.register_plugins` reads `workflows/*.json` and skips a
plugin already there, so a database created after this file already holds the
plugin and only the grant runs here; an older one gets the row first. The grant
is written the way `0016_workflow_plugin_access` writes its own, through the
same helpers. A plugin still absent after the registration is an error.
Running this again adds nothing; the reverse does nothing.
"""

from importlib import import_module

from django.db import migrations

access = import_module("manuspectrum.migrations.0016_workflow_plugin_access")
workflow_plugins = import_module("manuspectrum.migrations.0008_workflow_plugins")

MEASUREMENT_FILES_WORKFLOW = (
    "aaf54d75-ec9c-48da-84d8-de3b2d13745a",
    "measurement-files-workflow",
    (access.EDITOR,),
)


def register(apps, schema_editor):
    workflow_plugins.register_plugins(apps, schema_editor)

    Plugin = apps.get_model("models", "Plugin")
    permission = access.object_permission(
        apps, schema_editor.connection.alias, "plugin", "view_plugin"
    )
    pluginid, slug, groups = MEASUREMENT_FILES_WORKFLOW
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
        ("manuspectrum", "0020_measurement_files"),
    ]

    operations = [migrations.RunPython(register, migrations.RunPython.noop)]
