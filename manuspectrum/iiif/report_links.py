"""The IIIF Presentation links of one record, as the resource report offers them.

Only what the IIIF routes answer to the reader is listed, decided by the same
``iiif.facts`` functions the routes use. A Document or a Component lists its
manifest and its two annotation collections; an analysis or an identified
material lists one link per located zone, an analysis also its stored imaging
manifests. Every other model, an unknown or malformed id and a record the
reader may not read list nothing. Every URL is minted by ``iiif.ids``.
"""

import uuid
from dataclasses import dataclass, field

from manuspectrum.iiif import facts, ids


@dataclass(frozen=True)
class Link:
    """One IIIF link.

    *kind* is ``manifest``, ``analyses``, ``materials``, ``zone`` or
    ``imaging``. ``v3`` and ``v2`` are the Presentation 3 and 2.1 URLs; an
    imaging link has neither and carries the stored manifest id in ``url`` and
    its label map in ``label``. A zone link carries its 1-based rank in the
    list (``number``) and its canvas position (``position``).
    """

    kind: str
    v3: str = ""
    v2: str = ""
    url: str = ""
    number: int = 0
    position: int = 0
    label: dict = field(default_factory=dict)


def links(resource_id, reader):
    """The ``Link`` list of *resource_id* for *reader* (a ``User``); ``[]`` when there is none."""
    try:
        rid = uuid.UUID(str(resource_id))
    except ValueError:
        return []
    if facts.subject_of(rid, reader) is not None:
        return [
            Link("manifest", ids.manifest(rid, 3), ids.manifest(rid, 2)),
            Link(
                "analyses",
                ids.collection(rid, "analysis", 3),
                ids.collection(rid, "analysis", 2),
            ),
            Link(
                "materials",
                ids.collection(rid, "characterization", 3),
                ids.collection(rid, "characterization", 2),
            ),
        ]
    access = facts.annotated_access(rid, reader)
    if access is None or access is facts.REFUSED:
        return []
    found = [
        Link(
            "zone",
            ids.annotation(rid, zone.feature, 3),
            ids.annotation(rid, zone.feature, 2),
            number=number,
            position=zone.position,
        )
        for number, zone in enumerate(facts.annotated_zones(access), start=1)
    ]
    if access.kind == "analysis":
        found.extend(
            Link("imaging", url=manifest, label=label)
            for manifest, label in facts.imaging_manifests(rid, reader)
        )
    return found
