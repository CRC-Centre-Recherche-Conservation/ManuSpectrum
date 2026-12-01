"""Closed vocabularies of the analysis-campaign batch workflow."""

RUN_KIND = "analyses"
NATURES = ("measure", "table", "annotations", "image", "document", "ignored")
ROW_KINDS = ("point", "imaging")
ROW_ORIGINS = ("sources", "existing", "typed")
ROW_STATES = ("draft", "ready", "written", "failed", "undone")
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
SETTING_KINDS = ("column", "word", "priority")
TO_DECIDE = (
    "naming_rule",
    "unknown_column",
    "unknown_word",
    "conflict",
    "ambiguous_pair",
)
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
DOCUMENT_SUFFIXES = (".pdf", ".ppt", ".pptx", ".doc", ".docx", ".odt", ".odp")
TABLE_MAX_BYTES = 20 * 1024 * 1024
TABLE_MAX_ROWS = 5000
