"""Which workflow plugins a user is offered."""

from arches.app.models.models import Plugin


def viewable_workflow_slugs(user):
    """The slugs of the registered workflow plugins (``config["is_workflow"]``) *user* may view, sorted.

    The permission is Arches' ``view_plugin`` on each plugin, the check the
    workflows page and the plugin page make.
    """
    return sorted(
        plugin.slug
        for plugin in Plugin.objects.exclude(slug__isnull=True)
        if (plugin.config or {}).get("is_workflow")
        and user.has_perm("view_plugin", plugin)
    )
