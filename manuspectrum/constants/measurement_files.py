"""Closed vocabularies of the measurement-files batch workflow."""

from django.utils.translation import gettext_noop

RUN_STATES = (
    "collecting",
    "preparing",
    "review",
    "writing",
    "written",
    "undoing",
    "undone",
)
ITEM_ORIGINS = ("upload", "stored")
ITEM_OUTCOMES = (
    "pending",
    "csv",
    "raw_only",
    "unreadable",
    "unsupported",
    "not_measure",
)
ITEM_DECISIONS = ("pending", "ready", "aside")
ITEM_DISPLAY_SOURCES = ("technique", "chosen", "converter", "none")
ITEM_STATES = (
    "queued",
    "claimed",
    "prepared",
    "written",
    "failed",
    "removed",
    "kept",
)

# Codes read in a file name, French and English, for the families that have an
# XY preset. A code with a hyphen is read as one token ("FT-IR" is "FTIR").
# "MS" is not here: it is the usual start of a manuscript shelfmark.
COMMON_CODES = {
    "F": "fors",
    "FORS": "fors",
    "IR": "ftir",
    "IRTF": "ftir",
    "FTIR": "ftir",
    "FT-IR": "ftir",
    "ATR": "ftir",
    "X": "xrf",
    "XRF": "xrf",
    "FX": "xrf",
    "EDXRF": "xrf",
    "PXRF": "xrf",
    "R": "raman",
    "RAMAN": "raman",
    "SERS": "raman",
    "DRX": "xrd",
    "XRD": "xrd",
    "UV": "uv_vis",
    "UVVIS": "uv_vis",
    "UV-VIS": "uv_vis",
    "LIBS": "libs",
    "MALDI": "mass_spec",
}

ALERT_WORDS = ("test", "essai", "blanc", "ref", "blank")

CAUSES = {
    "already_provided": gettext_noop("This file is already provided on the analysis."),
    "same_target": gettext_noop("Several files target the same analysis and role."),
    "unknown_codes": gettext_noop("Some codes in the file name are not known."),
    "name_alert": gettext_noop(
        "The file name contains a word that suggests a test or a reference."
    ),
    "near_name": gettext_noop("Several analyses have a similar name."),
    "format_vs_technique": gettext_noop(
        "The file format does not match the technique of the analysis."
    ),
    "no_display": gettext_noop("No display is configured for this file."),
    "content_vs_display": gettext_noop(
        "The content of the file does not match the chosen display."
    ),
    "other_shelfmark": gettext_noop(
        "The file name points to another manuscript than the document."
    ),
    "no_analysis": gettext_noop("No analysis matches this file."),
    "in_database": gettext_noop("This file is already in the database."),
    "not_measure": gettext_noop("This file is not a measurement."),
    "lab_csv_set_aside": gettext_noop(
        "This CSV comes from the laboratory and is set aside."
    ),
    "unreadable_raw": gettext_noop(
        "The file could not be converted: keep the raw file only, or set it aside."
    ),
    "csv_contract": gettext_noop(
        "The CSV does not follow the format the viewer reads."
    ),
    "too_large": gettext_noop("The converted CSV is too large to be stored."),
}
