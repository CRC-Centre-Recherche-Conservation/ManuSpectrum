"""The IIIF Presentation links of one record, as the resource report offers them.

Only what the IIIF routes answer to the reader is listed, decided by the same
``iiif.facts`` functions the routes use. A Document or a Component lists its
two annotation collections, and its manifest when it has a kept page and is
not over ``EXPLORER_MANIFEST_MAX_CANVASES`` pages; an
analysis or an identified material lists one link per located zone, an
analysis also its stored imaging manifests. Every other model, an unknown or malformed id and a record the
reader may not read list nothing. Every URL is minted by ``iiif.ids``.
"""

import uuid
from dataclasses import dataclass, field

from django.conf import settings

from manuspectrum.iiif import document_manifest, facts, ids, language, sources
from manuspectrum.permissions.memo import resource_permission_memo
from manuspectrum.utils.budget import upstream_budget
from manuspectrum.utils.data_version import data_version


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


def _zone_links(rid, access):
    """One ``zone`` ``Link`` per located zone of *access* that has a feature id."""
    found = []
    for zone in facts.annotated_zones(access):
        if not zone.feature or str(zone.feature) == "None":
            continue
        found.append(
            Link(
                "zone",
                ids.annotation(rid, zone.feature, 3),
                ids.annotation(rid, zone.feature, 2),
                number=len(found) + 1,
                position=zone.position,
            )
        )
    return found


def _imaging_links(access):
    found = []
    for manifest, label in facts.imaging_manifests(access):
        href = language.safe_href(manifest)
        if href:
            found.append(Link("imaging", url=href, label=label))
    return found


def _document_links(rid, reader, version, subject):
    found = []
    _, _, kept = document_manifest.kept_pages(
        rid, reader, version=version, subject=subject, read=sources.ManifestReader()
    )
    if kept and len(kept) <= settings.EXPLORER_MANIFEST_MAX_CANVASES:
        found.append(Link("manifest", ids.manifest(rid, 3), ids.manifest(rid, 2)))
    found += [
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
    return found


def links(resource_id, reader):
    """The ``Link`` list of *resource_id* for *reader* (a ``User``); ``[]`` when there is none.

    Every outbound read runs under one budget of ``IIIF_REPORT_LINKS_DEADLINE``
    seconds: when it is spent, the zones of an unread source and the manifest
    entry are left out, never an error.
    """
    try:
        rid = uuid.UUID(str(resource_id))
    except ValueError:
        return []
    with (
        resource_permission_memo(reader),
        upstream_budget(settings.IIIF_REPORT_LINKS_DEADLINE, kind="read"),
    ):
        version = data_version()
        subject = facts.subject_of(rid, reader, version)
        if subject is not None:
            return _document_links(rid, reader, version, subject)
        access = facts.annotated_access(rid, reader, version)
        if access is None or access is facts.REFUSED:
            return []
        found = _zone_links(rid, access)
        if access.kind == "analysis":
            found.extend(_imaging_links(access))
        return found
