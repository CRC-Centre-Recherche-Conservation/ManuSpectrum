"""Guard for the strings of the lab workflows (« Fichiers de mesure », « Campagne d'analyses »).

``WORKFLOWS`` lists each workflow by its key prefix (``mf``, ``ac``) with the
scripts and templates it owns. Every key of any prefix that a script of the
table names has an attribute in ``javascript.htm`` (a script of one workflow
may read the keys of the other); every plural key has its ``-one`` twin; every
message of every workflow has a French translation of its own. A smoke check:
a French string that differs from its msgid by one character passes.
"""

import re
from pathlib import Path

import polib
from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

APP = Path(settings.APP_ROOT)
JS = APP / "media" / "js"
WORKFLOWS = {
    "mf": {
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
            (
                APP / "templates" / "views" / "components" / "workflows",
                "measurement-files-workflow/*.htm",
            ),
            (
                APP / "templates" / "views" / "components" / "plugins",
                "measurement-files-workflow.htm",
            ),
        ),
    },
    "ac": {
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
            (
                APP / "templates" / "views" / "components" / "workflows",
                "analysis-campaign-workflow/*.htm",
            ),
            (
                APP / "templates" / "views" / "components" / "plugins",
                "analysis-campaign-workflow.htm",
            ),
        ),
    },
}
SCRIPT_GLOBS = tuple(g for w in WORKFLOWS.values() for g in w["scripts"])
TEMPLATE_GLOBS = tuple(g for w in WORKFLOWS.values() for g in w["templates"])
PREFIXES = "|".join(WORKFLOWS)
SAME_IN_FRENCH = {
    "CSV",
    "Analyses",
    "Document",
    "{n} analyses",
    "Format",
    "Technique",
    "XRF",
    "FTIR",
    "FORS",
    "Raman",
}

KEY = re.compile(rf"""["']((?:{PREFIXES})[A-Z][A-Za-z0-9]*)["']""")
PLURAL_KEY = re.compile(
    rf"""\bplural\(\s*[^,()]+,\s*["']((?:{PREFIXES})[A-Z][A-Za-z0-9]*)["']"""
)
ATTRIBUTE = re.compile(
    rf"""\b((?:{PREFIXES})(?:-[a-z0-9]+)+)\s*=\s*'\{{%\s*trans\s+"((?:[^"\\]|\\.)*)"\s+as\b"""
)
TRANS = re.compile(r"""\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')""")


def kebab(key):
    return re.sub(r"(?<=[a-z0-9])([A-Z])", lambda m: "-" + m.group(1).lower(), key)


def files(globs):
    found = []
    for base, pattern in globs:
        found.extend(
            p
            for p in base.glob(pattern)
            if p.is_file() and not p.name.endswith(".spec.js")
        )
    return sorted(found)


class MeasurementWorkflowStringsTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.attributes = {}
        text = (APP / "templates" / "javascript.htm").read_text(encoding="utf-8")
        for name, msgid in ATTRIBUTE.findall(text):
            cls.attributes[name] = msgid
        cls.french = {
            entry.msgid: entry.msgstr
            for entry in polib.pofile(
                str(APP / "locale" / "fr" / "LC_MESSAGES" / "django.po")
            )
            if not entry.obsolete
        }

    def keys(self):
        used, plural = set(), set()
        for path in files(SCRIPT_GLOBS):
            source = path.read_text(encoding="utf-8")
            used.update(KEY.findall(source))
            plural.update(PLURAL_KEY.findall(source))
        return used, plural

    def test_every_key_has_an_attribute_in_javascript_htm(self):
        used, _ = self.keys()
        missing = sorted(k for k in used if kebab(k) not in self.attributes)
        self.assertEqual(missing, [], "keys without an attribute in javascript.htm")

    def test_every_plural_key_has_its_one_twin(self):
        _, plural = self.keys()
        missing = sorted(k for k in plural if kebab(k + "One") not in self.attributes)
        self.assertEqual(missing, [], "plural keys without a -one attribute")

    def test_every_message_of_the_workflow_is_translated_into_french(self):
        msgids = {
            msgid
            for name, msgid in self.attributes.items()
            if name.split("-")[0] in WORKFLOWS
        }
        for path in files(TEMPLATE_GLOBS):
            for double, single in TRANS.findall(path.read_text(encoding="utf-8")):
                msgids.add(double or single)
        untranslated = sorted(
            m
            for m in msgids
            if m not in SAME_IN_FRENCH
            and self.french.get(m.replace('\\"', '"'), "") in ("", m)
        )
        self.assertEqual(untranslated, [], "messages without a French translation")

    def test_the_helpers_read_what_they_should(self):
        self.assertEqual(kebab("mfFilesOne"), "mf-files-one")
        self.assertEqual(kebab("mfCsv2Xy"), "mf-csv2-xy")
        match = ATTRIBUTE.search(
            """mf-add-files='{% trans "Add files" as mfAddFiles %} "x"'"""
        )
        self.assertEqual(match.groups(), ("mf-add-files", "Add files"))
        self.assertEqual(PLURAL_KEY.findall("plural(n, 'mfFiles', {n})"), ["mfFiles"])

    def test_the_table_covers_both_workflows(self):
        self.assertEqual(sorted(WORKFLOWS), ["ac", "mf"])
        self.assertEqual(
            KEY.findall("t('acNotice', 'x') t('mfFiles', 'y') t('other', 'z')"),
            ["acNotice", "mfFiles"],
        )
        self.assertEqual(
            PLURAL_KEY.findall("plural(n, 'acRows', 'a', 'b')"), ["acRows"]
        )
        match = ATTRIBUTE.search(
            """ac-add-row='{% trans "Add a row" as acAddRow %} "x"'"""
        )
        self.assertEqual(match.groups(), ("ac-add-row", "Add a row"))


class MeasurementWorkflowHelpTests(SimpleTestCase):
    def render(self, language):
        with translation.override(language):
            return " ".join(
                render_to_string("help/measurement-files-workflow-help.htm").split()
            )

    def test_the_french_help_states_the_contract_the_rule_and_the_non_affiliation(self):
        text = self.render("fr")
        self.assertIn("UTF-8 sans BOM", text)
        self.assertIn(
            "ManuSpectrum n'est affilié à aucun fabricant ; les noms de produits "
            "désignent des formats de fichiers.",
            text,
        )
        self.assertIn(
            "Un code d'une seule lettre (F, X, R) ne compte que s'il est suivi d'un nombre",
            text,
        )
        self.assertIn("recalculé", text)

    def test_the_english_help_states_the_contract_and_the_rule(self):
        text = self.render("en")
        self.assertIn("UTF-8 without BOM", text)
        self.assertIn("A code of one letter (F, X, R) counts only when", text)
        self.assertIn("is not affiliated with any manufacturer", text)

    def test_every_paragraph_of_the_help_is_translated(self):
        source = APP / "templates" / "help" / "measurement-files-workflow-help.htm"
        french = {
            entry.msgid: entry.msgstr
            for entry in polib.pofile(
                str(APP / "locale" / "fr" / "LC_MESSAGES" / "django.po")
            )
            if not entry.obsolete and "fuzzy" not in entry.flags
        }
        blocks = re.findall(
            r"\{% blocktrans trimmed %\}(.*?)\{% endblocktrans %\}",
            source.read_text(encoding="utf-8"),
            re.S,
        )
        self.assertGreaterEqual(len(blocks), 8)
        for block in blocks:
            msgid = " ".join(block.split())
            with self.subTest(msgid=msgid[:40]):
                self.assertNotIn(french.get(msgid, ""), ("", msgid))
