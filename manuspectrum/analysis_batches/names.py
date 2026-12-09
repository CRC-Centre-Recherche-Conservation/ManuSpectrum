"""Names, statements and spot identifiers of what a campaign creates.

Pure functions: no database, no model. The English and French wordings are
fixed strings that become part of stored names; they are not translation
catalogue entries. Parts are joined with ``" - "``; an empty part leaves no
separator. Language maps are ``{"en": …, "fr": …}``.
"""

import re

SEPARATOR = " - "
DOCUMENT_PREFIX = "doc"

_PAGE_KEY = re.compile(r"\d+[a-z]*(?:-\d+[a-z]*)?")
_POINT_PREFIX = re.compile(r"f\d+[a-z]*(?:-\d+[a-z]*)?")
_POINT_IDENTIFIER = re.compile(
    rf"(?:{_POINT_PREFIX.pattern}|{DOCUMENT_PREFIX})-P\d{{2,}}"
)
_NUMBER_WIDTH = 2
_LANGUAGES = ("en", "fr")

_SAMPLE_PREFIX = {"en": "Sample", "fr": "Prélèvement"}
_SPOT = {"en": "measurement spot", "fr": "point de mesure"}
_IMAGING = {"en": "imaging", "fr": "imagerie"}
_ON = {"en": "on", "fr": "sur"}
_COLON = {"en": ":", "fr": " :"}


def _clean(value):
    return (value or "").strip()


def _join(*parts):
    return SEPARATOR.join(part for part in (_clean(p) for p in parts) if part)


def _each_language(build):
    return {language: build(language) for language in _LANGUAGES}


def folio_text(key):
    """A page key as the text written in names: ``"12v"`` is ``"f12v"``.

    A key that is not a page key (digits, optional letters, a range of two)
    is returned as written, stripped.
    """
    text = _clean(key)
    if _PAGE_KEY.fullmatch(text):
        return f"f{text}"
    return text


def zone_part(component_name, folio, shelfmark):
    """The zone of a Component name: no trailing folio and shelfmark, first letter lowered.

    The first letter is lowered only when a lower-case letter or a space
    follows it. The Document has no zone: ``""``.
    """
    text = _clean(component_name)
    for suffix in (_join("", folio, shelfmark), _join("", folio)):
        if suffix and text.endswith(SEPARATOR + suffix):
            text = text[: -len(SEPARATOR + suffix)].strip()
            break
    if len(text) > 1 and text[0].isalpha() and (text[1].islower() or text[1] == " "):
        text = text[0].lower() + text[1:]
    return text


def analysis_name(code, zone, folio, shelfmark):
    """``"<code> - <zone> - <folio> - <shelfmark>"`` per language."""
    return _each_language(lambda lang: _join(code, zone.get(lang), folio, shelfmark))


def sample_name(code, zone, folio, shelfmark):
    """``"Sample <code> - <zone> - …"`` / ``"Prélèvement <code> - …"``."""
    return _each_language(
        lambda lang: _join(
            f"{_SAMPLE_PREFIX[lang]} {_clean(code)}", zone.get(lang), folio, shelfmark
        )
    )


def component_name(name, folio, shelfmark):
    """``"<Name> - <folio> - <shelfmark>"`` per language."""
    return _each_language(lambda lang: _join(name.get(lang), folio, shelfmark))


def _folio_in_statement(folio):
    text = _clean(folio)
    if len(text) > 1 and text[0] == "f" and text[1].isdigit():
        return text[1:]
    return text


def statement(technique_label, code, zone, folio, kind):
    """The one-sentence statement of an analysis.

    ``"<Technique>: measurement spot <code> on <zone>, f. <folio>."``, in
    French ``"<Technique> : point de mesure <code> sur <zone>, f. <folio>."``.
    *kind* ``"imaging"`` says imaging in place of the measurement spot. The
    zone and folio clauses are left out when empty; *folio* is written
    without its ``f`` prefix.
    """
    page = _folio_in_statement(folio)

    def build(lang):
        what = _IMAGING[lang] if kind == "imaging" else _SPOT[lang]
        text = (
            f"{_clean(technique_label.get(lang))}{_COLON[lang]} {what} {_clean(code)}"
        )
        where = _clean(zone.get(lang))
        if where:
            text += f" {_ON[lang]} {where}"
        if page:
            text += f", f. {page}"
        return text + "."

    return _each_language(build)


def is_point_identifier(value):
    """True for what :func:`point_identifier` writes (``f31v-P08``, ``doc-P03``), false for a lab code.

    A lab code may hold a hyphen and a ``P`` number (``S1-P03``): only a page
    text or ``doc`` before ``-P`` makes a spot identifier.
    """
    return bool(_POINT_IDENTIFIER.fullmatch(_clean(value)))


def point_identifier(folio, taken):
    """The next ``"<folio>-P<nn>"`` after those of *taken* with the same prefix.

    *folio* is the text written in names (``"f31v"``); without it, or when it
    is not a page text, the prefix is ``"doc"``. Numbers have at least two
    digits; the first is ``P01``.
    """
    prefix = _clean(folio)
    if not _POINT_PREFIX.fullmatch(prefix):
        prefix = DOCUMENT_PREFIX
    pattern = re.compile(re.escape(prefix) + r"-P(\d{2,})")
    highest = 0
    for identifier in taken:
        found = pattern.fullmatch(_clean(identifier))
        if found:
            highest = max(highest, int(found.group(1)))
    return f"{prefix}-P{highest + 1:0{_NUMBER_WIDTH}d}"
