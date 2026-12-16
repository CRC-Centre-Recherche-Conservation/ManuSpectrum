from pathlib import Path

from django.conf import settings
from django.template import engines
from django.template.backends.django import DjangoTemplates
from django.template.loader_tags import ExtendsNode
from django.template.utils import get_app_template_dirs
from django.test import SimpleTestCase

from arches.settings_utils import build_templates_config

import manuspectrum
from manuspectrum.utils.template_loader import Loader

PROJECT_TEMPLATES = Path(manuspectrum.__file__).parent / "templates"
SUFFIXES = {".htm", ".html", ".txt", ".md", ".xml"}


def template_names(directory):
    return sorted(
        path.relative_to(directory).as_posix()
        for path in Path(directory).rglob("*")
        if path.is_file() and path.suffix in SUFFIXES
    )


def every_template_name():
    directories = [*engines["django"].engine.dirs, *get_app_template_dirs("templates")]
    return sorted({name for d in directories for name in template_names(d)})


def extends_chain(engine, name):
    """Origin paths of *name* and of every template it extends, outermost first."""
    chain, skip, current = [], [], name
    while current:
        template = engine.find_template(current, skip=skip)[0]
        chain.append(str(Path(template.origin.name).resolve()))
        skip.append(template.origin)
        node = next((n for n in template.nodelist if isinstance(n, ExtendsNode)), None)
        parent = node.parent_name.var if node else None
        current = parent if isinstance(parent, str) else None
    return chain


def arches_engine():
    """The engine as Arches configures it: DIRS plus APP_DIRS."""
    config = settings.TEMPLATES[0]
    options = {k: v for k, v in config["OPTIONS"].items() if k != "loaders"}
    return DjangoTemplates(
        {
            "NAME": "arches-reference",
            "DIRS": config["DIRS"],
            "APP_DIRS": True,
            "OPTIONS": options,
        }
    ).engine


class TemplateLoaderTests(SimpleTestCase):
    def test_every_project_template_resolves_to_its_project_file(self):
        engine = engines["django"].engine
        names = template_names(PROJECT_TEMPLATES)
        for name in names:
            with self.subTest(name=name):
                template = engine.find_template(name)[0]
                self.assertEqual(
                    Path(template.origin.name).resolve(),
                    (PROJECT_TEMPLATES / name).resolve(),
                )
        self.assertGreater(len(names), 50)

    def test_every_extends_chain_is_the_arches_one_without_repeats(self):
        ours, reference = engines["django"].engine, arches_engine()
        names = every_template_name()
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(
                    extends_chain(ours, name),
                    list(dict.fromkeys(extends_chain(reference, name))),
                )
        self.assertGreater(len(names), 300)

    def test_a_self_extending_template_is_applied_once(self):
        engine = engines["django"].engine
        for name in (
            "base-root.htm",
            "javascript.htm",
            "views/resource/report.htm",
            "login.htm",
        ):
            with self.subTest(name=name):
                chain = extends_chain(engine, name)
                self.assertEqual(len(chain), len(set(chain)))
                self.assertEqual(chain[0], str((PROJECT_TEMPLATES / name).resolve()))

    def test_template_directories_are_listed_once_project_first(self):
        dirs = Loader(engines["django"].engine).get_dirs()
        self.assertEqual(len(dirs), len(set(dirs)))
        self.assertEqual(Path(dirs[0]).resolve(), PROJECT_TEMPLATES.resolve())

    def test_arches_still_lists_the_app_templates_in_dirs_with_app_dirs(self):
        config = build_templates_config(debug=False, app_root="/srv/app")[0]
        self.assertTrue(
            config["APP_DIRS"] and "/srv/app/templates" in config["DIRS"],
            "Arches changed build_templates_config: re-check "
            "manuspectrum/utils/template_loader.py and the TEMPLATES block of settings.py.",
        )
