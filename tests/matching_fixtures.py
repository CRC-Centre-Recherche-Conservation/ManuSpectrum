"""The controlled-list reads of the file-name matcher, fixed, for tests that run without a database."""

from unittest import mock

from manuspectrum.measurement_files import matching

LIST_CODES = {
    "fors": "fors",
    "ftir": "ftir",
    "ft-ir": "ftir",
    "xrf": "xrf",
    "ed-xrf": "xrf",
    "pxrf": "xrf",
    "drx": "xrd",
    "xrd": "xrd",
    "uv-vis": "uv_vis",
    "libs": "libs",
    "ms": "mass_spec",
}
"""What the technique list's labels give (``matching._list_codes``)."""


def patches():
    """The started patches that stand for the technique and colour lists; stop each with ``stop()``."""
    found = [
        mock.patch.object(matching, "_list_codes", return_value=LIST_CODES),
        mock.patch.object(matching, "_list_colours", return_value=frozenset()),
        mock.patch.object(matching, "data_version", return_value="0.0"),
    ]
    for patch in found:
        patch.start()
    return found


def stop(found):
    for patch in found:
        patch.stop()
