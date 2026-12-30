"""Guard: every code the measurement-files server can send has a wording.

The literals are read from the server sources and checked against
``REFUSAL_LABELS``; the codes the page words itself (``CLIENT_CODES``) are read
from ``messages.js``, never from the table at run time.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
import polib

from manuspectrum.constants.measurement_files import REFUSAL_LABELS

APP = Path(settings.APP_ROOT)
MESSAGES = APP / "media" / "js" / "utils" / "measurement-files" / "messages.js"
SERVER = [APP / "views" / "measurement_files.py"] + sorted(
    (APP / "measurement_files").glob("*.py")
)

CODE = r"""["']([a-z][a-z0-9_]*)["']"""
PATTERNS = (
    re.compile(r"""\b_error\(\s*""" + CODE),
    re.compile(r"""\bRejection\([^\n]*,\s*""" + CODE + r"""\s*\)"""),
    re.compile(r"""\bSkip\(\s*""" + CODE),
    re.compile(r"""\bActionError\(\s*""" + CODE),
    re.compile(r"""\bRefused\(\s*""" + CODE),
    re.compile(r"""["']reason["']:\s*""" + CODE),
)
INSERT = re.compile(r"def (?:_insert|_over_cap)\(.*?(?=\ndef )", re.DOTALL)
RETURN = re.compile(r"""\breturn\s+""" + CODE)
ZIP = re.compile(r"""\bZipRefused\(\s*""" + CODE)
WRITE_ERRORS = re.compile(r"""WRITE_ERRORS\s*=\s*\((.*?)\)""", re.DOTALL)
STATES = ("writing", "preparing")  # `_error(locked.state, 409)` in the undo view


def server_codes():
    found = {}
    for path in SERVER:
        text = path.read_text(encoding="utf-8")
        for pattern in PATTERNS:
            for code in pattern.findall(text):
                found.setdefault(code, path.name)
        for insert in INSERT.finditer(text):
            for code in RETURN.findall(insert.group(0)):
                found.setdefault(code, path.name)
        for code in ZIP.findall(text):
            found.setdefault(f"zip_{code}", path.name)
        block = WRITE_ERRORS.search(text)
        if block:
            for code in re.findall(CODE, block.group(1)):
                found.setdefault(code, path.name)
    for code in STATES:
        found.setdefault(code, "views/measurement_files.py")
    return found


def client_codes():
    source = MESSAGES.read_text(encoding="utf-8")
    block = re.search(r"export const CLIENT_CODES = \{\n(.*?)\n\};", source, re.DOTALL)
    return set(re.findall(r"^    ([a-z][a-z0-9_]*): \[", block.group(1), re.MULTILINE))


class ReasonCodeTests(SimpleTestCase):
    def test_every_server_code_has_a_label(self):
        missing = {c: f for c, f in server_codes().items() if c not in REFUSAL_LABELS}
        self.assertEqual(missing, {}, "server codes missing from REFUSAL_LABELS")

    def test_every_label_is_translated_into_french(self):
        catalogue = polib.pofile(
            str(APP / "locale" / "fr" / "LC_MESSAGES" / "django.po")
        )
        entries = {e.msgid: e for e in catalogue}
        bad = [
            code
            for code, msgid in REFUSAL_LABELS.items()
            if msgid not in entries
            or not entries[msgid].msgstr
            or "fuzzy" in entries[msgid].flags
        ]
        self.assertEqual(bad, [])

    def test_the_client_keeps_only_its_own_codes(self):
        self.assertEqual(
            client_codes(),
            {"network", "forbidden", "gone", "bad_response", "step_left"},
        )

    def test_the_extraction_finds_what_it_should(self):
        found = server_codes()
        for code in (
            "items_pending",
            "type_not_allowed",
            "zip_ratio",
            "zip_bad_zip",
            "bytes_missing",
            "not_prepared",
            "unknown_item",
            "encrypted",
            "duplicate",
            "run_full_bytes",
            "run_full_files",
            "writing",
        ):
            self.assertIn(code, found)
        self.assertGreater(len(REFUSAL_LABELS), 50)


PREVIEW_VIEW = APP / "media" / "js" / "utils" / "measurement-files" / "preview-view.js"


def js_map_keys(name):
    source = PREVIEW_VIEW.read_text(encoding="utf-8")
    block = re.search(rf"const {name} = \{{\n(.*?)\n\}};", source, re.DOTALL)
    return set(re.findall(r"^    ([a-z][a-z0-9_]*):", block.group(1), re.MULTILINE))


class WarningWordingTests(SimpleTestCase):
    def test_the_page_words_every_converter_warning(self):
        from manuspectrum.measurement_files.converters.base import WARNINGS

        self.assertEqual(js_map_keys("WARNINGS"), set(WARNINGS))
        self.assertEqual(js_map_keys("WARNING_KEYS"), set(WARNINGS))
