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

REASON_LABELS = {
    "bom": gettext_noop("The CSV starts with a byte order mark."),
    "not_utf8": gettext_noop("The CSV is not encoded in UTF-8."),
    "line_ending": gettext_noop("The CSV uses Windows line endings."),
    "no_header": gettext_noop("The CSV has no header row."),
    "header_invalid": gettext_noop("The header cells are not plain column names."),
    "comment_line": gettext_noop("The CSV holds a comment line."),
    "separator": gettext_noop("The CSV does not separate its columns with commas."),
    "too_few_columns": gettext_noop("The CSV has fewer than two columns."),
    "quoted": gettext_noop("The CSV holds quoted values."),
    "row_length": gettext_noop("The CSV rows do not all have the same length."),
    "not_numeric": gettext_noop("The CSV holds a value that is not a number."),
    "non_finite": gettext_noop("The CSV holds a value that is not finite."),
    "x_not_ascending": gettext_noop("The first column does not strictly increase."),
    "too_few_rows": gettext_noop("The CSV has too few rows."),
    "no_reader": gettext_noop("No reader is available for this file."),
    "no_series": gettext_noop("No series could be read from this file."),
    "kept_raw": gettext_noop("Only the raw file is kept."),
}
"""English wording of an item's ``reason`` beyond the converters' own codes
(``UNREADABLE_LABELS``); msgids, French in the catalogue. ``non_finite`` is
in both tables: ``reason_label`` in the view says which one wins."""

ERROR_LABELS = {
    "analysis_missing": gettext_noop("The analysis no longer exists."),
    "not_editable": gettext_noop("You can no longer edit this analysis."),
    "no_analysis": gettext_noop("No analysis was chosen for this file."),
    "nothing_to_write": gettext_noop("There was nothing to write for this file."),
    "pair_incomplete": gettext_noop("The matching CSV or raw file is missing."),
    "too_large": gettext_noop("The CSV is too large to be stored."),
    "bytes_missing": gettext_noop("The prepared file is no longer available."),
    "type_not_allowed": gettext_noop("This type of file is not allowed."),
    "not_in_document": gettext_noop("The analysis no longer belongs to this document."),
    "write_failed": gettext_noop("The file could not be written."),
    "write_timeout": gettext_noop("Writing this file took too long."),
    "prepare": gettext_noop("The file could not be prepared."),
    "prepare_timeout": gettext_noop("Preparing this file took too long."),
    "missing": gettext_noop("The stored file could not be read."),
    "stored_too_large": gettext_noop("The stored file is too large to be read."),
    "undo_failed": gettext_noop("This file could not be removed."),
}
"""English wording of an item's ``error`` (msgids, French in the catalogue)."""
