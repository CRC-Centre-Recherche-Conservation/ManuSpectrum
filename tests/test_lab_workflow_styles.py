"""Guard for the style classes of the lab workflows (« Fichiers de mesure », « Campagne d'analyses »).

A class starting with ``mf-``, ``bbma-`` or ``ac-`` that a template of either
workflow puts in a ``class`` attribute or a Knockout binding, or that one of
their scripts names in a string, is defined by a partial of ``ms_components/``;
a string ending in ``-`` stands for the family built from it, and a string
holding a ``/`` is a module path or an address, not a class. An ``ac-`` class a
partial defines is used by the campaign. ``MEASUREMENT_HOOKS`` names what the
measurement workflow uses without a rule of its own (hooks and ids): it may
only shrink.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

APP = Path(settings.APP_ROOT)
JS = APP / "media" / "js"
TEMPLATES = APP / "templates" / "views" / "components"
STYLES = APP / "media" / "css" / "ms_components"

WORKFLOWS = {
    "measurement": {
        "scripts": (
            (JS / "utils" / "measurement-files", "*.js"),
            (JS / "views" / "components" / "plugins", "measurement-files-workflow.js"),
            (
                JS
                / "views"
                / "components"
                / "workflows"
                / "measurement-files-workflow",
                "*.js",
            ),
        ),
        "templates": (
            (TEMPLATES / "workflows", "measurement-files-workflow/*.htm"),
            (TEMPLATES / "plugins", "measurement-files-workflow.htm"),
        ),
    },
    "campaign": {
        "scripts": (
            (JS / "utils" / "analysis-campaign", "*.js"),
            (JS / "views" / "components" / "plugins", "analysis-campaign-workflow.js"),
            (
                JS
                / "views"
                / "components"
                / "workflows"
                / "analysis-campaign-workflow",
                "*.js",
            ),
        ),
        "templates": (
            (TEMPLATES / "workflows", "analysis-campaign-workflow/*.htm"),
            (TEMPLATES / "plugins", "analysis-campaign-workflow.htm"),
        ),
    },
}

MEASUREMENT_HOOKS = frozenset(
    {
        "mf-bar-count",
        "mf-cell-display",
        "mf-review-frame-",
        "mf-refusal-names-",
        "mf-recognised-",
        "mf-cell-eye",
        "mf-clear-selected",
        "mf-closed",
        "mf-create-title-",
        "mf-dict-link",
        "mf-disp-raw",
        "mf-dmenu-list-",
        "mf-dmenu-opt-",
        "mf-document-select-",
        "mf-drop-large",
        "mf-dropwrap",
        "mf-eye",
        "mf-file-row",
        "mf-files",
        "mf-folder-input-",
        "mf-grp-name",
        "mf-intake",
        "mf-last-read",
        "mf-launched",
        "mf-limits",
        "mf-linkbtn",
        "mf-overlays",
        "mf-picker-title-",
        "mf-pk-text",
        "mf-project-select-",
        "mf-pv",
        "mf-pv-fixed",
        "mf-rail",
        "mf-read-help",
        "mf-refusal-head",
        "mf-refusals",
        "mf-refused",
        "mf-remove-selected",
        "mf-run",
        "mf-run-warn",
        "mf-st",
        "mf-step",
        "mf-sum-copy",
        "mf-summary",
        "mf-tech-table",
        "mf-unsent",
        "mf-zip",
        "mf-zip-input-",
        "mf-choice-analysis",
        "mf-panel-decisions-",
        "mf-panel-settle-",
        "mf-panel-stale",
        "mf-pk-create",
        "mf-pk-unlinked",
        "mf-rail-decisions",
        "mf-rail-dict",
        "mf-rail-settle",
        "mf-remove-all",
        "mf-tab-",
        "mf-tab-decisions",
        "mf-tab-decisions-",
        "mf-tab-settle",
        "mf-tab-settle-",
        "mf-technique-title-",
        "mf-tq-label",
    }
)

NAME = re.compile(r"(?<![\w-])(?:mf|bbma|ac)-[a-z0-9]+(?:[-_]{1,2}[a-z0-9]+)*-?")
STRING = re.compile(r"""["'`]([^"'`\n]*)["'`]""")
CLASS_ATTRIBUTE = re.compile(r"""\bclass="([^"]*)\"""")
BINDING = re.compile(r"""data-bind="([^"]*)\"""")
QUOTED = re.compile(r"""'([^']*)'""")
REGISTERED = re.compile(r"""components\.register\(\s*["']([\w-]+)""")


def files(globs):
    return sorted(
        p
        for base, pattern in globs
        for p in base.glob(pattern)
        if p.is_file() and not p.name.endswith(".spec.js")
    )


def names_in(text):
    return set(NAME.findall(text))


def used_in(workflow):
    used = set()
    for path in files(WORKFLOWS[workflow]["scripts"]):
        for literal in STRING.findall(path.read_text(encoding="utf-8")):
            if "/" not in literal:
                used |= names_in(literal)
    for path in files(WORKFLOWS[workflow]["templates"]):
        text = path.read_text(encoding="utf-8")
        for value in CLASS_ATTRIBUTE.findall(text):
            used |= names_in(value)
        for binding in BINDING.findall(text):
            for literal in QUOTED.findall(binding):
                used |= names_in(literal)
    return used - registered_components()


def registered_components():
    return {
        name
        for path in JS.rglob("*.js")
        for name in REGISTERED.findall(path.read_text(encoding="utf-8"))
    }


def defined_classes():
    """The class names the partials define, ``&-x`` and ``&--x`` resolved against their parent."""
    found = set()
    for path in sorted(STYLES.rglob("*.scss")):
        text = path.read_text(encoding="utf-8")
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = re.sub(r"//[^\n]*", "", text)
        text = re.sub(r"#\{[^}]*\}", "", text)
        stack, head = [], ""
        for char in text:
            if char == "{":
                parents = stack[-1] if stack else set()
                here = set()
                for part in head.split(","):
                    here |= set(re.findall(r"\.([A-Za-z_][\w-]*)", part))
                    for suffix in re.findall(r"&(-[\w-]+)", part):
                        here |= {parent + suffix for parent in parents}
                stack.append(here)
                found |= here
                head = ""
            elif char == "}":
                if stack:
                    stack.pop()
                head = ""
            elif char == ";":
                head = ""
            else:
                head += char
    return {name for name in found if NAME.fullmatch(name)}


def undefined(used, defined):
    return {
        name
        for name in used
        if not (
            any(d.startswith(name) for d in defined)
            if name.endswith("-")
            else name in defined
        )
    }


class LabWorkflowStyleTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.defined = defined_classes()

    def test_the_campaign_is_scanned_through_its_six_steps_and_its_plugin(self):
        names = {p.name for p in files(WORKFLOWS["campaign"]["templates"])} | {
            p.name for p in files(WORKFLOWS["campaign"]["scripts"])
        }
        for step in ("document", "data", "table", "image", "create", "summary"):
            self.assertIn(f"ac-{step}-step.htm", names)
            self.assertIn(f"ac-{step}-step.js", names)
        self.assertIn("analysis-campaign-workflow.htm", names)
        self.assertIn("analysis-campaign-workflow.js", names)

    def test_a_class_the_campaign_names_is_defined(self):
        self.assertEqual(sorted(undefined(used_in("campaign"), self.defined)), [])

    def test_a_class_the_measurement_workflow_names_is_defined_or_a_listed_hook(self):
        left = undefined(used_in("measurement"), self.defined) - MEASUREMENT_HOOKS
        self.assertEqual(sorted(left), [])

    def test_a_listed_hook_is_still_used_without_a_rule(self):
        left = undefined(used_in("measurement"), self.defined)
        self.assertEqual(sorted(MEASUREMENT_HOOKS - left), [])

    def test_every_campaign_class_a_partial_defines_is_used(self):
        used = used_in("campaign")
        mine = {name for name in self.defined if name.startswith("ac-")}
        unused = {
            name
            for name in mine
            if name not in used
            and not any(name.startswith(u) for u in used if u.endswith("-"))
        }
        self.assertEqual(sorted(unused), [])

    def test_the_sample_column_holds_a_new_sample_choice_whole(self):
        scss = (STYLES / "plugins" / "_analysis-campaign-workflow.scss").read_text(
            "utf-8"
        )
        width = re.search(r"\.ac-c-sample \{\s*width: (\d+)px", scss)
        self.assertIsNotNone(width)
        self.assertGreaterEqual(int(width.group(1)), 220)

    def test_the_scanner_resolves_a_nested_suffix_and_a_family(self):
        self.assertIn("bbma-summary-metric-value--text", self.defined)
        self.assertEqual(
            undefined({"mf-b-", "mf-nothing-here-", "mf-nothing"}, self.defined),
            {"mf-nothing-here-", "mf-nothing"},
        )
        self.assertEqual(
            names_in("mf-a ac-b-c plain mf-d-"), {"mf-a", "ac-b-c", "mf-d-"}
        )
