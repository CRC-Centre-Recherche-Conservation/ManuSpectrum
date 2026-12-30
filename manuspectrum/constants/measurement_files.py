"""Closed vocabularies of the measurement-files batch workflow."""

from django.conf import settings
from django.utils.translation import gettext_noop

RUN_KINDS = ("files", "analyses")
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


def _dotted(types):
    return frozenset(f".{kind.lower()}" for kind in types)


def document_extensions():
    """The suffixes (with the dot) of the picture and report blocks of ``settings.FILE_TYPES``: a batch never puts one among the measurement files of an Analysis."""
    return _dotted([*settings.FILE_TYPE_IMAGES, *settings.FILE_TYPE_DOCUMENTS])


LAB_SHORT_FORMS = {
    "F": "fors",
    "IR": "ftir",
    "IRTF": "ftir",
    "ATR": "ftir",
    "X": "xrf",
    "FX": "xrf",
    "R": "raman",
    "RAMAN": "raman",
    "SERS": "raman",
    "UV": "uv_vis",
    "MALDI": "mass_spec",
    "MASSSPEC": "mass_spec",
}
"""Short forms of the laboratory's file names that no item of the technique list
carries, code to XY family. The other codes read in a name are the labels and
alternative labels of the technique items that have an XY configuration
(``matching.common_codes``)."""

CODE_EXCLUSIONS = frozenset({"MS", "SM"})
"""Codes the technique list holds that a file name never means as a technique:
« MS » starts a manuscript shelfmark."""

CAUSES = {
    "already_provided": gettext_noop("This file is already attached to the analysis."),
    "same_target": gettext_noop(
        "Several files are assigned to the same analysis and role."
    ),
    "unknown_codes": gettext_noop("The file name contains unrecognised codes."),
    "name_alert": gettext_noop(
        "The file name contains a keyword indicating a test, blank or reference measurement."
    ),
    "near_name": gettext_noop("Several analyses have a similar name."),
    "to_confirm": gettext_noop(
        "The file name closely matches one analysis: confirmation required."
    ),
    "format_vs_technique": gettext_noop(
        "The file format does not match the technique of the analysis."
    ),
    "no_display": gettext_noop("No display is configured for this file."),
    "content_vs_display": gettext_noop(
        "The content of the file does not match the chosen display."
    ),
    "other_shelfmark": gettext_noop(
        "The file name refers to a shelfmark other than the document's."
    ),
    "no_analysis": gettext_noop("No analysis matches this file."),
    "in_database": gettext_noop("This file is already recorded."),
    "not_measure": gettext_noop("This file is not a measurement."),
    "lab_csv_set_aside": gettext_noop(
        "This laboratory CSV is excluded: the CSV converted from the raw file is used."
    ),
    "unreadable_raw": gettext_noop(
        "The file could not be converted: attach the raw file only, or exclude it."
    ),
    "csv_contract": gettext_noop(
        "The CSV does not follow the format read by the XY viewer."
    ),
    "too_large": gettext_noop("The converted CSV is too large to be stored."),
    "image_unreadable": gettext_noop("This image cannot be read or is too large."),
    "image_float_range": gettext_noop(
        "This image stores 32-bit floating-point values outside 0 to 1, which "
        "the image server cannot show: export it as 8 or 16 bits."
    ),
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
    "empty": gettext_noop("This file is empty."),
    "document_content": gettext_noop("This file holds an image or a document."),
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
    "nothing_to_write": gettext_noop("There was nothing to attach for this file."),
    "pair_incomplete": gettext_noop("The matching CSV or raw file is missing."),
    "too_large": gettext_noop("The CSV is too large to be stored."),
    "bytes_missing": gettext_noop("The prepared file is no longer available."),
    "type_not_allowed": gettext_noop("This type of file is not allowed."),
    "not_in_document": gettext_noop("The analysis no longer belongs to this document."),
    "write_failed": gettext_noop("The file could not be attached."),
    "write_timeout": gettext_noop("Attaching this file took too long."),
    "prepare": gettext_noop("The file could not be prepared."),
    "prepare_timeout": gettext_noop("Preparing this file took too long."),
    "missing": gettext_noop("The stored file could not be read."),
    "stored_too_large": gettext_noop("The stored file is too large to be read."),
    "undo_failed": gettext_noop("This file could not be removed."),
}
"""English wording of an item's ``error`` (msgids, French in the catalogue)."""

REFUSAL_LABELS = {
    "not_measure": gettext_noop("Not a measurement file."),
    "too_large": gettext_noop("The file is too large."),
    "run_full_bytes": gettext_noop("This import has reached its size limit."),
    "run_full_files": gettext_noop("This import has reached its file limit."),
    "duplicate": gettext_noop("Already in this import."),
    "zip_alone": gettext_noop("A ZIP archive must be sent on its own."),
    "not_in_document": gettext_noop("Not attached to this document."),
    "not_editable": gettext_noop("You cannot edit this analysis."),
    "missing": gettext_noop("The file is missing on the server."),
    "type_not_allowed": gettext_noop("This file type is not accepted."),
    "content_not_allowed": gettext_noop(
        "The content of this file is of a type that is not accepted."
    ),
    "encrypted": gettext_noop("The archive entry is encrypted."),
    "unreadable": gettext_noop("The file cannot be read."),
    "not_prepared": gettext_noop("Not prepared yet."),
    "settled": gettext_noop("No decision pending for this file."),
    "unchanged": gettext_noop("Already in the requested state."),
    "paired": gettext_noop("Follows its paired file."),
    "no_csv": gettext_noop("No CSV to attach."),
    "raw_only_kept": gettext_noop("Already kept as a raw file only."),
    "fixed_analysis": gettext_noop("Its analysis cannot be changed."),
    "no_analysis": gettext_noop("No analysis chosen."),
    "bad_request": gettext_noop("The request is not valid."),
    "bad_action": gettext_noop("Unknown action."),
    "unknown_item": gettext_noop("Unknown file."),
    "not_validatable": gettext_noop("Nothing to validate."),
    "not_already_provided": gettext_noop("Not an already provided file."),
    "not_replicas": gettext_noop("Not a set of replicates."),
    "run_document_mismatch": gettext_noop("This import belongs to another document."),
    "no_editable_analysis": gettext_noop("No analysis of this document can be edited."),
    "document_unavailable": gettext_noop("The document is unavailable."),
    "run_not_collecting": gettext_noop("Files can no longer be added to this import."),
    "no_files": gettext_noop("No file was sent."),
    "items_pending": gettext_noop(
        "Some files still await a decision at the « Review » step."
    ),
    "nothing_to_write": gettext_noop("Nothing to attach."),
    "run_not_in_review": gettext_noop("The import is not at the « Review » step."),
    "run_not_retryable": gettext_noop("This import cannot be retried."),
    "nothing_to_retry": gettext_noop("Nothing to retry."),
    "run_not_writing": gettext_noop("The import is not in progress."),
    "writing": gettext_noop(
        "The import is in progress: wait for the end or stop it first."
    ),
    "preparing": gettext_noop(
        "The import is being prepared: wait for the end or stop it first."
    ),
    "nothing_to_undo": gettext_noop("Nothing to undo."),
    "written": gettext_noop(
        "The files have already been imported: decisions can no longer be modified."
    ),
    "journal_changed": gettext_noop(
        "These decisions changed elsewhere. The list has been refreshed."
    ),
    "unknown_decision": gettext_noop("Unknown decision."),
    "asked_again": gettext_noop(
        "The file is not in the state this answer was given for."
    ),
    "cannot_replay": gettext_noop(
        "A later decision can no longer be done again. You can remove all the decisions."
    ),
    "technique_kept": gettext_noop(
        "A technique was changed after this decision: the decisions up to that change stay."
    ),
    "old_decision": gettext_noop(
        "This decision is too old to be removed alone. You can remove all the decisions."
    ),
    "nothing_changed": gettext_noop("Nothing changed."),
    "bad_code": gettext_noop("This code is not valid."),
    "bad_family": gettext_noop("This family is not valid."),
    "unknown_display": gettext_noop("Unknown display."),
    "unknown_analysis": gettext_noop("Unknown analysis."),
    "bad_technique": gettext_noop("Unknown technique."),
    "too_many_codes": gettext_noop("Too many codes at once."),
    "request_too_large": gettext_noop("The request is too large."),
    "too_many_files": gettext_noop("Too many files in one request."),
    "paths_mismatch": gettext_noop("The file paths do not match the files."),
    "zip_size_mismatch": gettext_noop(
        "The ZIP archive does not match its declared size."
    ),
    "zip_too_many_entries": gettext_noop("The ZIP archive holds too many files."),
    "zip_too_large_uncompressed": gettext_noop(
        "The ZIP archive is too large once unpacked."
    ),
    "zip_ratio": gettext_noop("The ZIP archive expands too much."),
    "zip_bad_zip": gettext_noop("The ZIP archive cannot be read."),
    "bytes_missing": gettext_noop("The staged file is missing on the server."),
    "analysis_missing": gettext_noop("The analysis no longer exists."),
    "pair_incomplete": gettext_noop("The raw file and its CSV are not both ready."),
    "write_failed": gettext_noop("The attachment failed."),
    "write_timeout": gettext_noop("The attachment took too long."),
}
"""English wording of every code the API sends in ``error``, ``rejected[].reason``
or ``skipped[].reason`` (msgids, French in the catalogue). ``tests/test_measurement_reason_codes.py``
checks that each literal the server sends is here."""
