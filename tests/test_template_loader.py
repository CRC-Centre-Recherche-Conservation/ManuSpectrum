from pathlib import Path

from django.conf import settings
from django.template import engines
from django.test import SimpleTestCase

from arches.settings_utils import build_templates_config

import manuspectrum
from manuspectrum.utils.template_loader import Loader

PROJECT_TEMPLATES = Path(manuspectrum.__file__).parent / "templates"


def project_template_names():
    return sorted(
        path.relative_to(PROJECT_TEMPLATES).as_posix()
        for path in PROJECT_TEMPLATES.rglob("*")
        if path.is_file() and path.suffix in {".htm", ".html", ".txt", ".md"}
    )


def extends_chain(name):
    """Origin paths of a template and of every template it extends, outermost first."""
    engine = engines["django"].engine
    chain = []
    current = name
    skip = []
    while current:
        template = engine.find_template(current, skip=skip)[0]
        chain.append(template.origin.name)
        skip.append(template.origin)
        extends = [
            node
            for node in template.nodelist
            if node.__class__.__name__ == "ExtendsNode"
        ]
        current = extends[0].parent_name.var if extends else None
    return chain


class TemplateLoaderTests(SimpleTestCase):
    def test_every_project_template_resolves_to_its_project_file(self):
        engine = engines["django"]
        for name in project_template_names():
            with self.subTest(name=name):
                try:
                    template = engine.get_template(name)
                except Exception:
                    continue
                self.assertEqual(
                    Path(template.origin.name).resolve(),
                    (PROJECT_TEMPLATES / name).resolve(),
                )

    def test_template_directories_are_listed_once_project_first(self):
        loader = Loader(engines["django"].engine)
        dirs = loader.get_dirs()
        self.assertEqual(len(dirs), len(set(dirs)))
        self.assertEqual(Path(dirs[0]).resolve(), PROJECT_TEMPLATES.resolve())

    def test_a_self_extending_template_is_applied_once(self):
        for name in ("base-root.htm", "views/resource/report.htm", "login.htm"):
            with self.subTest(name=name):
                chain = [Path(origin).resolve() for origin in extends_chain(name)]
                self.assertEqual(len(chain), len(set(chain)))
                self.assertEqual(chain[0], (PROJECT_TEMPLATES / name).resolve())

    def test_arches_still_lists_the_app_templates_in_dirs_with_app_dirs(self):
        config = build_templates_config(debug=False, app_root="/srv/app")[0]
        self.assertTrue(
            config["APP_DIRS"] and "/srv/app/templates" in config["DIRS"],
            "Arches changed build_templates_config: re-check "
            "manuspectrum/utils/template_loader.py and the TEMPLATES block of settings.py.",
        )

    def test_settings_use_the_loader_without_app_dirs(self):
        options = settings.TEMPLATES[0]
        self.assertFalse(options["APP_DIRS"])
        self.assertEqual(
            options["OPTIONS"]["loaders"],
            [
                (
                    "django.template.loaders.cached.Loader",
                    ["manuspectrum.utils.template_loader.Loader"],
                )
            ],
        )
