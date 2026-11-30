"""Guard: every code the measurement-files server can send has a client text.

The literals are read from the server sources; the keys of the JS table
``REASON_CODES`` are read from ``messages.js`` itself, never from the table
at run time, so a code added on one side only fails here.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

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
    re.compile(r"""\b_Refused\(\s*""" + CODE),
    re.compile(r"""["']reason["']:\s*""" + CODE),
)
INSERT = re.compile(r"def _insert\(.*?(?=\ndef )", re.DOTALL)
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
        insert = INSERT.search(text)
        if insert:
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


def js_keys():
    source = MESSAGES.read_text(encoding="utf-8")
    block = re.search(r"export const REASON_CODES = \{\n(.*?)\n\};", source, re.DOTALL)
    return set(re.findall(r"^    ([a-z][a-z0-9_]*): \[", block.group(1), re.MULTILINE))


class ReasonCodeTests(SimpleTestCase):
    def test_every_server_code_has_a_text_in_the_client(self):
        keys = js_keys()
        missing = {c: f for c, f in server_codes().items() if c not in keys}
        self.assertEqual(missing, {}, "server codes missing from REASON_CODES")

    def test_the_client_table_has_the_client_own_reasons(self):
        self.assertLessEqual(
            {"network", "forbidden", "gone", "bad_response"}, js_keys()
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
            "writing",
        ):
            self.assertIn(code, found)
        self.assertGreater(len(js_keys()), 50)
