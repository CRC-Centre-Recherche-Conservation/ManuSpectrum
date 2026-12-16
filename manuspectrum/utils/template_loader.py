"""Template loader that reads every template directory once.

The rule: the directories searched are TEMPLATES `DIRS` first, then each
installed app's `templates/` directory in `INSTALLED_APPS` order, a directory
listed twice counting once.

Arches 8.2.0a27 `settings_utils.build_templates_config` lists the project's
`templates/` in `DIRS` while keeping `APP_DIRS` on, and the project is an
installed app. Django tells a template's origin apart by (name, loader), so a
project template that extends the name it carries (`{% extends
"views/resource/report.htm" %}`) would find itself again through the app
directories loader and be applied twice before the Arches template.

Remove this loader, and the `TEMPLATES` block of `settings.py` that selects
it, when Arches stops listing the application root in `DIRS`
(`tests/test_template_loader.py` pins that behaviour).
"""

from django.template.loaders.filesystem import Loader as FilesystemLoader
from django.template.utils import get_app_template_dirs


class Loader(FilesystemLoader):
    def get_dirs(self):
        directories = [*self.engine.dirs, *get_app_template_dirs("templates")]
        return list(dict.fromkeys(str(directory) for directory in directories))
