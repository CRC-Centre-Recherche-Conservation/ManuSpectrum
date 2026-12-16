"""Closed vocabularies of the analysis-campaign batch workflow."""

from django.conf import settings
from django.db.models import Q
from django.utils.translation import gettext_noop, pgettext_lazy

RUN_KIND = "analyses"
NATURES = ("measure", "table", "annotations", "image", "document", "ignored")
ROW_KINDS = ("point", "imaging")
ROW_TYPES = ("point", "chemical_imaging", "macro_micro")
"""What an analysis of the campaign is: a point measurement, a chemical imaging
(an acquisition of maps) or a macro/micro imaging (photographs)."""
TYPED_ONLY_FIELDS = ("type",)
"""Cell fields no source claims: only a person types them."""
ROW_ORIGINS = ("sources", "existing", "typed")
ROW_STATES = ("draft", "ready", "written", "failed", "undone", "kept")
DEGREES = ("typed", "read", "deduced", "assumed")
FIELDS = (
    "code",
    "technique",
    "folio",
    "date",
    "word",
    "sample",
    "point",
    "note",
    "position",
    "instrument",
    "file",
)
REQUIRED_FIELDS = ("code", "technique", "date")
SOURCES = (
    "existing",
    "typed",
    "table",
    "header",
    "name",
    "annotations",
    "images",
    "campaign",
)
DEFAULT_PRIORITY = SOURCES
FIELD_PRIORITY = {
    "date": ("existing", "typed", "header", "table", "name", "campaign"),
}
SETTING_KINDS = ("column", "word", "priority", "technique")
CLAIM_RULES = (
    "family_of_content",
    "day_month_read",
    "day_month_unknown",
    "genre_of_zone",
)
"""The codes a claim's ``rule`` takes when its value was derived, not copied;
the screen words each one."""
MAX_EXCLUDED_WORDS = 500
MAX_PAIRS = 500
MAX_GROUPS = 500
MAX_TYPED_ROWS = 1000
MAX_BULK_ROWS = 500
IDENTIFIER_INTERNAL_ITEM = "55801709-9719-473f-9608-949f08b32eb7"
NAME_TYPE_PREFERRED_ITEM = "5f400d39-3b6b-4b8a-939b-4e49787c7444"
"""List items the writer names by id (``pkg/reference_data/controlled_lists/``):
« Internal Identifier » of the identifier types (the lab code of an analysis and
the spot several analyses share) and « preferred terms » of the generic name types."""
BUILD_FAILURES = ("time_limit", "unexpected")
"""Values of ``options["build_failed"]`` after a failed build (``""`` after a good
one); each has an ``ERROR_LABELS`` entry named ``build_<value>``."""
TO_DECIDE = (
    "naming_rule",
    "unknown_column",
    "unknown_word",
    "conflict",
    "ambiguous_pair",
    "other_object",
    "same_name",
    "table_truncated",
    "table_unplaced",
    "technique",
    "component",
)
UNREADABLE_IMAGE_SUFFIXES = (".psd",)
"""Suffixes of the picture block of ``settings.FILE_TYPES`` that no reader here opens."""


def image_suffixes():
    """The suffixes (with the dot) of the images the campaign takes: the picture block of ``settings.FILE_TYPES`` (``settings.FILE_TYPE_IMAGES``) less ``UNREADABLE_IMAGE_SUFFIXES``."""
    return tuple(
        suffix
        for suffix in (f".{kind.lower()}" for kind in settings.FILE_TYPE_IMAGES)
        if suffix not in UNREADABLE_IMAGE_SUFFIXES
    )


MANIFEST_SUFFIXES = (".jpg", ".jpeg", ".tif", ".tiff", ".png")
"""The images Arches' Image Service Manager turns into a canvas (it skips the others silently): the acquisition images of an imaging row."""
DOCUMENT_SUFFIXES = (".pdf", ".ppt", ".pptx", ".doc", ".docx", ".odt", ".odp")
TABLE_MAX_BYTES = 20 * 1024 * 1024
TABLE_MAX_ROWS = 5000
TABLE_MAX_COLUMNS = 200
TABLE_SCAN_ROWS = 20000
TABLE_HEADER_MAX_LINE = 20
DECISION_KEY_MAX = 200
TABLE_PART_MAX_BYTES = 50 * 1024 * 1024
DELIMITERS = (";", "\t", ",")

TO_DECIDE_LABELS = {
    "naming_rule": gettext_noop("File naming convention"),
    "unknown_column": gettext_noop("Unrecognised table column"),
    "unknown_word": gettext_noop("Term not found in the reference lists"),
    "conflict": gettext_noop("Conflicting values between sources"),
    "ambiguous_pair": gettext_noop("Files that may belong to the same measurement"),
    "other_object": gettext_noop("Files referring to another object"),
    "same_name": gettext_noop("Files with the same name in different folders"),
    "table_truncated": gettext_noop("Table read only in part"),
    "table_unplaced": gettext_noop(
        "Table not linked to any measurement: map its code, file, folio or measurement-spot column"
    ),
    "technique": gettext_noop("Mapping of a technique term to the reference list"),
    "component": gettext_noop("Component corresponding to a zone of the table"),
}
"""English wording of each ``TO_DECIDE`` kind (msgids, French in the catalogue)."""

REFUSAL_LABELS = {
    "document_set_aside": gettext_noop(
        "This document was not read: the campaign reads measurement files, "
        "tables and images, not reports or presentations."
    ),
    "image_too_large": gettext_noop("This image is too large to be deposited."),
    "table_too_large": gettext_noop("This table is too large to be read."),
    "empty": gettext_noop("This file is empty."),
    "not_an_image": gettext_noop("This file is not a readable image."),
}
"""Wording of the refusals the analyses intake adds to the measurement ones."""

ERROR_LABELS = {
    "busy": gettext_noop("The campaign is being processed: try again in a moment."),
    "not_typed": gettext_noop("Only a row you typed can be deleted."),
    "group_kinds": gettext_noop(
        "Only measurements of the same analysis type can be grouped."
    ),
    "group_analyses": gettext_noop(
        "Two analyses already recorded cannot be grouped into one."
    ),
    "group_typed": gettext_noop("A measurement added by hand cannot be grouped."),
    "group_written": gettext_noop(
        "A measurement already written cannot be grouped or separated."
    ),
    "type_stored": gettext_noop(
        "The analysis type of an analysis already recorded cannot be changed."
    ),
    "group_not_separable": gettext_noop(
        "The files of this measurement belong together and cannot be separated."
    ),
    "unknown_field": gettext_noop("This field does not exist."),
    "unknown_kind": gettext_noop("This kind of row does not exist."),
    "wrong_kind": gettext_noop("This workflow is not an analysis campaign."),
    "nothing_to_write": gettext_noop("Nothing to write: no row is ready."),
    "not_reviewer": gettext_noop("Only a reviewer can publish."),
    "unreadable_table": gettext_noop("This table could not be read."),
    "table_too_long": gettext_noop("This table has too many lines to be read."),
    "table_too_wide": gettext_noop("This table has too many columns to be read."),
    "bad_value": gettext_noop("This value does not fit this field."),
    "zone_not_in_document": gettext_noop(
        "The image of this position is not in the manifest of the document."
    ),
    "zone_without_service": gettext_noop(
        "The image of this position has no image service."
    ),
    "too_many": gettext_noop("Too many entries for one campaign."),
    "staged_missing": gettext_noop(
        "This file is no longer available: upload it again."
    ),
    "storage_unavailable": gettext_noop(
        "The deposited files cannot be read now: try again in a moment."
    ),
    "closeup_not_isolated": gettext_noop("This file is not a stand-alone image."),
    "closeup_no_row": gettext_noop(
        "No measurement of this campaign matches the code in this image's file name."
    ),
    "closeup_format": gettext_noop(
        "The macro/micro views of an analysis take %(formats)s images "
        "only, as the analysis card states."
    ),
    "closeup_too_large": gettext_noop(
        "This image is larger than the macro/micro views of an analysis accept."
    ),
    "closeup_too_many": gettext_noop(
        "This analysis already holds as many macro/micro views as it can."
    ),
    "closeup_written": gettext_noop(
        "The analysis is already created: its images can no longer be modified."
    ),
    "build_time_limit": gettext_noop(
        "The table could not be rebuilt in time: remove the largest table or "
        "export, then read the files again."
    ),
    "build_unexpected": gettext_noop(
        "The table could not be rebuilt. What you see is the last table that "
        "was built."
    ),
}
"""Wording of the error reasons the analyses API answers beyond the measurement
tables (``constants.measurement_files``)."""

NATURE_LABELS = {
    "measure": gettext_noop("measurement"),
    "table": gettext_noop("table"),
    "annotations": gettext_noop("Annotate-On export"),
    "image": gettext_noop("image"),
    "document": gettext_noop("document"),
    "ignored": gettext_noop("ignored"),
}
ROW_KIND_LABELS = {
    "point": gettext_noop("point"),
    "imaging": gettext_noop("imaging"),
}
DEGREE_LABELS = {
    "typed": gettext_noop("entered"),
    "read": gettext_noop("read"),
    "deduced": gettext_noop("deduced"),
    "assumed": gettext_noop("assumed"),
}
SOURCE_LABELS = {
    "existing": gettext_noop("existing analysis"),
    "typed": gettext_noop("entered"),
    "table": gettext_noop("table"),
    "header": gettext_noop("file header"),
    "name": gettext_noop("file name"),
    "annotations": gettext_noop("Annotate-On export"),
    "images": gettext_noop("images"),
    "campaign": gettext_noop("campaign"),
}
FIELD_LABELS = {
    "code": gettext_noop("Code"),
    "technique": gettext_noop("Technique"),
    "folio": gettext_noop("Folio"),
    "date": gettext_noop("Date"),
    "word": gettext_noop("Zone"),
    "sample": pgettext_lazy("analysis campaign column", "Sampling"),
    "point": gettext_noop("Measurement spot"),
    "note": gettext_noop("Note"),
    "position": gettext_noop("Position"),
    "instrument": gettext_noop("Instrument"),
    "file": gettext_noop("File"),
}
"""English short nouns for the table's columns and badges (msgids, French in
the catalogue). ``sample`` is the act of sampling, in the context of the
campaign's columns (French « Prélèvement »), not the technique of that name."""

PLAN_BLOCKERS = {
    "conflict": gettext_noop(
        "Conflicting values between sources for a field of this measurement."
    ),
    "code_missing": gettext_noop("The code of this measurement is missing."),
    "technique_missing": gettext_noop("The technique of this measurement is missing."),
    "type_technique": gettext_noop(
        "The analysis type does not match the technique: choose a technique of this type, or change the type."
    ),
    "date_missing": gettext_noop(
        "The date of this measurement is missing: type it in the table, or give "
        "the campaign's dates at the « Document » step."
    ),
    "pair_undecided": gettext_noop(
        "It remains to be decided whether this measurement is the same as another one."
    ),
    "technique_undecided": gettext_noop(
        "The technique of this measurement is not mapped to a term of the reference list."
    ),
    "component_undecided": gettext_noop(
        "The component this measurement observes is not chosen."
    ),
    "not_editable": gettext_noop(
        "You may not edit this analysis, or a field this measurement would write."
    ),
    "not_creatable": gettext_noop("You may not create this kind of record."),
    "other_project": gettext_noop("This analysis belongs to another project."),
    "position_unchecked": gettext_noop(
        "The position of this measurement comes from an Annotate-On export and "
        "has not been verified yet."
    ),
    "sample_unknown": gettext_noop(
        "The sample indicated is not a sample of this document that you can access."
    ),
    "image_format": gettext_noop(
        "An image of this acquisition is in a format the image viewer does not "
        "support: use JPEG, TIFF or PNG."
    ),
    "image_range": gettext_noop(
        "An image of this acquisition stores 32-bit floating-point values "
        "outside 0 to 1, which the image server cannot show: export it as 8 or "
        "16 bits."
    ),
    "view_limits": gettext_noop(
        "An image attached to this measurement does not fit its macro/micro "
        "views: the card takes %(formats)s images up to a size and a "
        "number it states."
    ),
}
PLAN_WARNINGS = {
    "targets_document": gettext_noop(
        "This measurement observes the whole document, not a component."
    ),
    "zone_not_in_document": gettext_noop(
        "The image of this position is not in the manifest of the document: "
        "no position is recorded."
    ),
    "zone_without_service": gettext_noop(
        "The image of this position has no image service: no position is recorded."
    ),
    "zone_proportions": gettext_noop(
        "The annotated image and the one the document serves differ in "
        "proportions: no position is recorded."
    ),
    "component_zone_to_check": gettext_noop(
        "The zone of the component comes from an Annotate-On export and has not "
        "been verified on the image: the component is created without a zone."
    ),
    "zone_image_unreadable": gettext_noop(
        "The image description could not be read: no position is recorded."
    ),
    "zone_estimated": gettext_noop(
        "The position is placed on an estimated image size."
    ),
    "zone_differs": gettext_noop(
        "The analysis already has another position, which is kept."
    ),
    "point_in_other_component": gettext_noop(
        "The point lies inside the zone of another component than the one "
        "chosen for this measurement."
    ),
    "spots_close": gettext_noop(
        "Two measurements on one image are very close but not declared the same spot."
    ),
    "names_shared": gettext_noop("Several analyses will have the same name."),
    "imaging_without_images": gettext_noop(
        "This imaging analysis has no image: nothing will be shown."
    ),
    "point_images_only": gettext_noop(
        "This point measurement holds images only: they become views of the analysis."
    ),
}
"""English wording of the blockers and warnings of the dry run (msgids, French in
the catalogue). A blocked row writes nothing; a warning leaves the row written."""

ROW_ERROR_LABELS = {
    "not_ready": gettext_noop("This measurement is no longer ready to be recorded."),
    "not_editable": gettext_noop("You may not modify this analysis."),
    "not_creatable": gettext_noop("You may not create this kind of record."),
    "analysis_missing": gettext_noop("The analysis no longer exists."),
    "target_missing": gettext_noop(
        "The component, sample or document no longer exists or is no longer accessible."
    ),
    "list_item_missing": gettext_noop("A term of a list no longer exists."),
    "write_failed": gettext_noop("Recording failed; try again."),
    "not_permitted": gettext_noop(
        "You may no longer publish images: the analysis is recorded without them."
    ),
    "image_service": gettext_noop(
        "The images could not be published; the analysis is recorded without "
        "them: try again."
    ),
    "image_format": gettext_noop(
        "An image is in a format the image viewer does not support."
    ),
    "undo_failed": gettext_noop("The removal failed; try again."),
}
"""Sentence of each ``AnalysisRow.error`` code, ``ROW_ERRORS`` of the writer and
``undo_failed`` of the undo (msgids, French in the catalogue)."""

UNDO_REASONS = {
    "kept_published": gettext_noop("Published since: kept."),
    "kept_modified": gettext_noop("Changed since: kept."),
    "kept_linked": gettext_noop("Another record refers to it: kept."),
    "not_editable": gettext_noop("You may no longer remove it."),
    "manifest_annotated": gettext_noop("An annotation uses its image: kept."),
}
"""Why « Remove this batch » kept something, by reason code (msgids, French in the
catalogue)."""

IMAGES_WAITING = Q(state="written", error="", written__manifest__done=False)
"""The rows of an analyses run that are written but whose images are not published yet and have not failed."""

UNDO_FAILED = "undo_failed"
"""``AnalysisRow.error`` of a row whose undo failed."""

UNDO_WAITING = Q(state="written") & ~Q(error=UNDO_FAILED)
"""The written rows an undo still has to take: those whose image phase failed are rows to undo, not undo failures."""
