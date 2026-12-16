"""The analyses already stored for the document, as partial records."""

from manuspectrum.analysis_batches import names
from manuspectrum.analysis_batches.sources.base import Claim, Partial, folio_key
from manuspectrum.iiif import language as lang
from manuspectrum.measurement_files import catalogue, matching
from manuspectrum.permissions.memo import resource_permission_memo

SOURCE = "existing"


def candidates(run, user):
    """The editable cards of the run's document that the run may reuse.

    A card qualifies when it holds no project or the run's project; a run
    without a project sees only the cards with none. Raises
    ``PermissionDenied`` like the catalogue. Read under the permission memo, so
    the grants of the analyses are read once.
    """
    project = str(run.project_id) if run.project_id else None
    with resource_permission_memo(user):
        cards = catalogue.document_analyses(run.document_id, user)
    return [
        card
        for card in cards
        if card.editable and (not card.projects or project in card.projects)
    ]


def _label(card):
    labels = card.technique_label
    return next(
        (labels[k] for k in (*lang.languages(), "none") if labels.get(k)), None
    ) or next(iter(labels.values()), "")


def partials(cards, shelfmark, codes):
    """One ``Partial`` per card, keyed to its analysis.

    The number is set only when the card's name sources give exactly one. A
    value of the form of a shared spot identifier (``names.is_point_identifier``)
    is no code of the analysis.
    """
    result = []
    for card in cards:
        keys = matching.analysis_keys(card, codes, shelfmark)
        folio = folio_key(keys.folio)
        number = next(iter(keys.numbers)) if len(keys.numbers) == 1 else None
        locator = f"analysis {card.id}"
        claims = [
            Claim("code", text, text, SOURCE, locator)
            for text in (card.name, *card.identifiers)
            if text and not names.is_point_identifier(text)
        ]
        label = _label(card)
        if keys.family or label:
            claims.append(
                Claim("technique", keys.family or label, label, SOURCE, locator)
            )
        if folio:
            claims.append(
                Claim(
                    "folio",
                    folio,
                    card.folio_sources[0] if card.folio_sources else folio,
                    SOURCE,
                    locator,
                )
            )
        result.append(
            Partial(
                code=card.name or None,
                family=keys.family,
                number=number,
                folio=folio,
                claims=tuple(claims),
                analysis_id=card.id,
                anchors=(f"analysis:{card.id}",),
            )
        )
    return result
