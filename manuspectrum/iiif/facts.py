"""What the IIIF documents of a Document or a Component say, read once and filtered by the reader.

``document_facts`` reads, for one reader, in a fixed number of queries: the
subject (a Document, or a Component and its Document), the source manifest of
the Document (``doc_manifest`` role, through ``sources.manifest_json``), the
analyses observing the subject that ``visible_set(reader).analyses`` keeps
(restrictions and D33 decided there) through a relation nodegroup the reader
may read, and of each analysis the tiles of the nodegroups the reader may
read: its zones (``zones.located_features``), every file of every file-list
tile, its name, technique, dates, operators, instrument, conditions, projects,
dataset and imaging manifests. Nothing here depends on the request language:
names and labels are language maps.

Names of resources come from ``resource_instances.descriptors`` (every
language holding a non-empty name), else from their ``label_of_name`` tile
when the reader may read it. People, instruments, projects and dates carry no
stored language and go under ``none``.

A file is kept only when its ``File`` row hangs from the tile that lists it;
nothing is ever read from a path written in tile data. A zone on a canvas the
source manifest does not list leaves its analysis unlocated. A source
manifest named but unreadable leaves the Document without canvases and marks
the memo build degraded (``memo.mark_degraded``).

``document_facts``, ``subject_of`` and ``annotated_access`` take
*version*, the ``data_version()`` the request read once, and read it
themselves only without one. ``annotated_fact`` and ``annotated_zone``
continue from what ``annotated_access`` read (``Annotated``).

Identified materials (characterizations) are those of
``visible_set(reader).characterizations`` observing the subject (or, for a
Document, one of its visible Components) through a readable link. Each is
located by its own zones, else by the zones of the Components it observes;
its concepts (materials with their certainty, colours, layers, elements with
their level) keep the URI and every label the reference value stores; its
evidence is the visible cited analyses, each with the ids of its zones on the
Document's canvases. An analysis lists, as its materials, the identified
materials visible to the reader that cite it. The metadata values naming a
concept (technique, materials) are links to its URI, unless the controlled-list
manager minted it (``Concept.href``); those naming a shown resource are links
to its report, as Presentation 3 §4.5 allows (``language.linked``).
"""

import html
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from urllib.parse import urlsplit

import nh3

from arches.app.models.models import File, IIIFManifest, ResourceInstance, TileModel
from arches.app.utils.permission_backend import user_can_read_resource

from manuspectrum.iiif.ids import report as report_url
from manuspectrum.iiif import language as lang
from manuspectrum.iiif import memo
from manuspectrum.iiif.data import file_size, media_type, stored_shape
from manuspectrum.iiif.sources import (
    canvas_index,
    canvases_of,
    manifest_id,
    manifest_json,
)
from manuspectrum.iiif.zones import FeatureRows, located_features
from manuspectrum.models import RendererConfig
from manuspectrum.utils.public_visibility import (
    hidden_resource_ids,
    readable_graph_ids,
    readable_nodegroup_ids,
    visible_set,
)
from manuspectrum.utils.role_links import graph_id_of, node_links, role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.views.explorer.values import dataset_of, rewrite_legacy_url
from manuspectrum.views.summary_service import GraphIndex, _date, _resource_id

ANALYSIS_KEYS = (
    "technique",
    "operators",
    "start",
    "end",
    "files",
    "micro",
    "imaging",
    "dataset",
    "statement_type",
    "statement_content",
    "instrument",
    "analysis_by_project",
    "component_observed",
)
FILE_KINDS = (("files", "measurement"), ("micro", "micro-imaging"))
_EMPTY = (None, "", [], {})
_SPACES = re.compile(r"\s+")
BACK_OFFICE_ITEM = "/plugins/controlled-list-manager/item/"


CHARACTERIZATION_KEYS = (
    "material",
    "confidence",
    "colour",
    "layer",
    "elements",
    "element_level",
)


class Refused:
    """The resource exists; the reader may not read it."""


REFUSED = Refused()


@dataclass(frozen=True)
class Zone:
    """One located zone: its feature id, canvas id, 1-based canvas position and pixel shape.

    *found* is the shape, or the function converting it to ``(shape, unit)``
    (``zones.canvas_and_convert``): ``shape`` and ``unit`` then read the
    canvas's unit the first time they are asked, so a zone that is only
    counted or placed costs no request.
    """

    feature: str
    canvas: str
    position: int
    found: object

    @cached_property
    def _converted(self):
        return self.found() if callable(self.found) else (self.found, None)

    @property
    def shape(self):
        return self._converted[0]

    @property
    def unit(self):
        """The ``ZoneUnit`` the shape was converted with; None for a zone given as a shape."""
        return self._converted[1]


@dataclass(frozen=True)
class FileFact:
    """One file of a file-list tile; *kind* is ``measurement`` or ``micro-imaging``.

    ``entry`` keeps the licence and attribution the tile stores for it,
    ``path`` and ``size`` are those of the stored file (``size`` None when it
    cannot be read), ``config`` the renderer configuration it names (``{}``
    without one). ``shape`` is ``(width, drawable)`` of a readable text file
    (``data.stored_shape``), None for any other.
    """

    id: str
    name: str
    extension: str
    media_type: str
    kind: str
    config_id: str | None
    entry: dict = field(default_factory=dict)
    path: str = ""
    size: int | None = None
    config: dict = field(default_factory=dict)
    shape: tuple | None = None


@dataclass(frozen=True)
class AnalysisFact:
    id: str
    name: dict
    zones: tuple
    files: tuple
    imaging: tuple
    technique: dict
    dates: dict
    operators: dict
    instrument: dict
    conditions: dict
    projects: dict
    document: dict
    component: dict
    dataset: dict | None
    draft: bool
    materials: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Concept:
    """One reference value item: its stored URI (None when empty) and its labels per language."""

    uri: str | None
    labels: dict

    @property
    def href(self):
        """The URI as a link for people; None for an item of the controlled-list manager (a back-office page)."""
        try:
            path = urlsplit(self.uri or "").path
        except ValueError:
            return None
        return None if BACK_OFFICE_ITEM in path else self.uri


@dataclass(frozen=True)
class CharacterizationFact:
    """An identified material: its name, zones and concepts, and the analyses it cites.

    ``materials`` and ``elements`` pair a concept with its qualifier (the
    certainty of a material, the level of an element), None when unstated.
    ``evidence`` pairs each visible cited analysis with the feature ids of
    its zones on the Document's canvases (empty when it has none there).
    """

    id: str
    name: dict
    zones: tuple
    materials: tuple
    colours: tuple
    layers: tuple
    elements: tuple
    evidence: tuple


@dataclass(frozen=True)
class DocumentFacts:
    """The subject (Document or Component), its Document's source manifest and its analyses.

    ``manifest_url`` is the id of the source manifest
    (``sources.manifest_id``): a stored one is named at its IIIF route.
    ``canvases`` and ``canvas_labels`` list the canvases of the source manifest
    in order; page *n* is canvas ``n - 1``. ``placed`` maps a kind to
    ``{page number: zone count}`` of the zones placed on the Document by
    every resource of that kind ``document_facts``' *only* keeps, built as
    facts or not; a kind it does not name is counted off the facts.
    ``found`` lists every resource id of that kind *only* keeps, located or
    not; ``source_url`` is the URL the source manifest was read from.
    """

    document_id: str
    name: dict
    manifest_url: str | None
    canvases: tuple
    canvas_labels: tuple
    analyses: tuple
    characterizations: tuple = ()
    names: dict = field(default_factory=dict)
    placed: dict = field(default_factory=dict)
    found: tuple = ()
    source_url: str = ""

    def page_counts(self, kind="analysis"):
        """``{page number: zone count}`` of the zones of *kind* placed on the Document."""
        if kind in self.placed:
            return self.placed[kind]
        built = self.characterizations if kind == "characterization" else self.analyses
        return _counts({fact.id: fact.zones for fact in built})


def _tiles(resource_ids, keys, readable):
    """``{rid: {key: [(tile id, value, tile data)]}}`` of the roles *keys*, readable nodegroups only.

    Tiles come in ``sortorder, tileid`` order; empty values are skipped.
    """
    by_group = defaultdict(list)
    for key in keys:
        node = role_node(*ROLES[key])
        if node is not None and node.nodegroup_id in readable:
            by_group[node.nodegroup_id].append((key, node))
    found = defaultdict(lambda: defaultdict(list))
    if not by_group or not resource_ids:
        return found
    rows = (
        TileModel.objects.filter(
            resourceinstance_id__in=list(resource_ids),
            nodegroup_id__in=list(by_group),
        )
        .order_by("sortorder", "tileid")
        .values_list("tileid", "resourceinstance_id", "nodegroup_id", "data")
    )
    for tile_id, rid, nodegroup_id, data in rows:
        data = data or {}
        for key, node in by_group[str(nodegroup_id)]:
            value = data.get(node.nodeid)
            if value not in _EMPTY:
                found[str(rid)][key].append((str(tile_id), value, data))
    return found


def _refs(value):
    """Resource ids of a resource-instance value (one reference or a list)."""
    items = value if isinstance(value, list) else [value]
    return [r for r in (_resource_id(item) for item in items) if r]


def _referencing(key, targets, readable):
    """``(source id, target id)`` of the tiles whose role *key* names one of *targets*.

    Nothing when the role is unresolved or its nodegroup is not readable.
    """
    node = role_node(*ROLES[key])
    if node is None or node.nodegroup_id not in readable or not targets:
        return []
    return node_links(node, targets)


def shown_ids(resource_ids, reader):
    """The existing resources among *resource_ids* that *reader* may see: not hidden, of a readable model."""
    hidden = hidden_resource_ids(reader)
    graphs = readable_graph_ids(reader)
    return {
        str(rid)
        for rid, graph_id in ResourceInstance.objects.filter(
            pk__in=[str(i) for i in resource_ids if i]
        ).values_list("resourceinstanceid", "graph_id")
        if str(rid) not in hidden and str(graph_id) in graphs
    }


def names_of(resource_ids, readable):
    """``{id: language map}`` of the existing resources among *resource_ids*.

    Descriptor names first; a resource without one gives its ``label_of_name``
    values when that nodegroup is readable; else ``{}``.
    """
    ids = [str(i) for i in resource_ids if i]
    found, missing = {}, defaultdict(list)
    for rid, graph_id, descriptors in ResourceInstance.objects.filter(
        pk__in=ids
    ).values_list("resourceinstanceid", "graph_id", "descriptors"):
        names = lang.descriptor_names(descriptors)
        found[str(rid)] = names
        if not names:
            missing[str(graph_id)].append(str(rid))
    for graph_id, rids in missing.items():
        index = GraphIndex.for_graph(graph_id)
        node = index.nodes.get("label_of_name") if index else None
        if node is None or node.nodegroup_id not in readable:
            continue
        for rid, value in (
            TileModel.objects.filter(
                resourceinstance_id__in=rids, nodegroup_id=node.nodegroup_id
            )
            .order_by("sortorder", "tileid")
            .values_list("resourceinstance_id", f"data__{node.nodeid}")
        ):
            if not found[str(rid)]:
                found[str(rid)] = lang.string_map(value)
    return found


def plain_text(markup):
    """Rich text of the Arches editor as one line of plain text."""
    text = html.unescape(nh3.clean(markup or "", tags=set()))
    return _SPACES.sub(" ", text).strip()


def _slug_of(graph_id):
    for slug in ("document", "component", "analysis", "characterization"):
        if graph_id_of(slug) == str(graph_id):
            return slug
    return None


def _subject(resource_id, reader, visible):
    """``(slug, document id)`` of a Document or Component *reader* may see; None otherwise.

    A Component leads to its first visible Document through a readable link.
    The resource row is read once and handed to ``user_can_read_resource``.
    """
    row = ResourceInstance.objects.filter(pk=resource_id).first()
    slug = _slug_of(row.graph_id) if row else None
    rid = str(resource_id)
    if slug == "document" and rid in visible.documents:
        document = rid
    elif slug == "component" and rid in visible.components:
        tiles = _tiles(
            [rid], ["item_visual_is_part_of_document"], readable_nodegroup_ids(reader)
        )
        parents = [
            d
            for _, value, _ in tiles[rid]["item_visual_is_part_of_document"]
            for d in _refs(value)
            if d in visible.documents
        ]
        if not parents:
            return None
        document = parents[0]
    else:
        return None
    if not user_can_read_resource(reader, resource=row):
        return None
    return slug, document


def _analysis_ids(slug, subject, document, visible, readable):
    """Analyses observing *subject* (and, for a Document, its visible Components), visible to the reader."""
    targets = _observed_targets(slug, subject, document, visible, readable)
    return sorted(
        {
            analysis
            for analysis, _ in _referencing("component_observed", targets, readable)
            if analysis in visible.analyses
        }
    )


def _file_entries(values):
    """``(tile id, kind, entry)`` of every file of every file-list tile read."""
    candidates = []
    for key, kind in FILE_KINDS:
        for tile_id, value, _ in values.get(key, ()):
            for entry in value if isinstance(value, list) else []:
                if isinstance(entry, dict) and entry.get("file_id"):
                    candidates.append((tile_id, kind, entry))
    return candidates


def _one(values):
    """The first text of each language map, one ``none`` string per value."""
    return lang.none(*(lang.first_text(v) for v in values if v))


def _conditions(values, type_node):
    """The measurement conditions, each prefixed by its type read off *type_node* of the same tile."""
    maps = []
    for _, value, data in values.get("statement_content", ()):
        texts = {
            code: plain_text(text[0])
            for code, text in lang.string_map(value).items()
            if plain_text(text[0])
        }
        if not texts:
            continue
        kind = lang.reference_labels(data.get(type_node.nodeid)) if type_node else {}
        if kind:
            texts = {
                code: f"{lang.text_in(kind, code)}: {text}"
                for code, text in texts.items()
            }
        maps.append(lang.from_texts(texts))
    return lang.joined(maps, sep="; ")


def _imaging(values):
    """``(id, label map)`` of each imaging manifest (``sources.manifest_id``); the label is the stored manifest's, when local."""
    urls = []
    for _, value, _ in values.get("imaging", ()):
        for item in value if isinstance(value, list) else [value]:
            url = rewrite_legacy_url(
                item if isinstance(item, str) else (item or {}).get("url", "")
            )
            if url:
                urls.append(url)
    if not urls:
        return ()
    labels = {}
    paths = {u: urlsplit(u).path for u in urls}
    for url, label in IIIFManifest.objects.filter(
        url__in=[*urls, *paths.values()]
    ).values_list("url", "label"):
        labels[url] = label
    return tuple(
        (
            manifest_id(url),
            lang.none(labels.get(url) or labels.get(paths[url]) or ""),
        )
        for url in urls
    )


def _observed_targets(slug, subject, document, visible, readable):
    """*subject* and, for a Document, its visible Components."""
    targets = {subject}
    if slug == "document":
        targets |= {
            component
            for component, _ in _referencing(
                "item_visual_is_part_of_document", {document}, readable
            )
            if component in visible.components
        }
    return targets


def _characterization_ids(slug, subject, document, visible, readable):
    """Identified materials observing *subject* (and, for a Document, its visible Components), visible to the reader."""
    targets = _observed_targets(slug, subject, document, visible, readable)
    return sorted(
        {
            characterization
            for characterization, _ in _referencing(
                "object_observed", targets, readable
            )
            if characterization in visible.characterizations
        }
    )


def document_facts(
    resource_id,
    reader,
    only=None,
    kind="analysis",
    read=None,
    version=None,
    positions=None,
    subject=None,
):
    """``DocumentFacts`` of a Document or Component for *reader*; None when unknown or unreadable.

    *kind* ``analysis`` fills ``analyses``, ``characterization`` fills
    ``characterizations``; *only*, a set of resource ids, keeps those alone;
    *positions*, a set of page numbers, keeps those with a zone on one of
    them (``frozenset()`` builds none). ``placed`` counts the zones of every
    resource *only* keeps, whatever *positions* keeps. *read* reads the
    source manifest by URL (a caller's memoised reader), else
    ``manifest_json``. *subject* is what ``subject_of`` returned for the
    same resource, reader and version, else read here.
    """
    visible = visible_set(reader, version)
    if subject is None:
        subject = _subject(resource_id, reader, visible)
    if subject is None:
        return None
    slug, document = subject
    readable = readable_nodegroup_ids(reader)
    source = _source(document, readable, read)
    if kind == "characterization":
        found = _characterization_ids(
            slug, str(resource_id), document, visible, readable
        )
    else:
        found = _analysis_ids(slug, str(resource_id), document, visible, readable)
    if only is not None:
        found = [r for r in found if r in only]
    if kind == "characterization":
        zones = _characterization_zones(found, visible, readable, source)
    else:
        zones = _located(
            role_node(*ROLES["zone"]), found, source.dims, source.position, readable
        )
    kept = [
        r
        for r in found
        if positions is None or any(z.position in positions for z in zones.get(r, ()))
    ]
    analysis_ids, characterization_ids = (
        ([], kept) if kind == "characterization" else (kept, [])
    )
    return _build(
        str(resource_id),
        document,
        analysis_ids,
        reader,
        visible,
        readable,
        characterization_ids,
        source=source,
        zones={r: zones[r] for r in kept if r in zones},
        placed={kind: _counts(zones)},
        found=tuple(found),
    )


def subject_of(resource_id, reader, version=None):
    """``(slug, document id)`` of a Document or Component *reader* may see; None otherwise."""
    return _subject(resource_id, reader, visible_set(reader, version))


ANNOTATED = {
    "analysis": ("analyses", "component_observed"),
    "characterization": ("characterizations", "object_observed"),
}


def _annotated(resource_id, reader, version=None):
    """``(kind, visible)`` of an analysis or identified material *reader* may read, None or ``REFUSED`` as ``annotated_access``."""
    row = ResourceInstance.objects.filter(pk=resource_id).first()
    kind = _slug_of(row.graph_id) if row is not None else None
    if kind not in ANNOTATED:
        return None
    attribute, _ = ANNOTATED[kind]
    visible = visible_set(reader, version)
    rid = str(resource_id)
    if rid not in getattr(visible, attribute) or not user_can_read_resource(
        reader, resource=row
    ):
        return REFUSED
    return kind, visible


def _observed_subjects(kind, resource_id, reader, visible):
    """``(observed object id, (slug, document id))`` of each observed object leading to a new visible Document, in tile order."""
    _, link = ANNOTATED[kind]
    rid = str(resource_id)
    documents = set()
    for _, value, _ in _tiles([rid], [link], readable_nodegroup_ids(reader))[rid][link]:
        for target in _refs(value):
            subject = _subject(target, reader, visible)
            if subject is not None and subject[1] not in documents:
                documents.add(subject[1])
                yield target, subject


class Annotated:
    """An analysis or identified material *reader* may read, and the observed objects leading it to a visible Document.

    ``subjects()`` yields ``(observed object id, (slug, document id))`` in
    tile order; each is read once, when first reached, whoever iterates.
    """

    def __init__(self, kind, resource_id, reader, visible):
        self.kind = kind
        self.id = str(resource_id)
        self.reader = reader
        self.visible = visible
        self._pending = _observed_subjects(kind, resource_id, reader, visible)
        self._read = []

    def subjects(self):
        yield from self._read
        for subject in self._pending:
            self._read.append(subject)
            yield subject

    def placements(self):
        """``(observed object id, document id, Source, zones)`` of each subject, *zones* the resource's ``[Zone, …]`` on that Document."""
        readable = readable_nodegroup_ids(self.reader)
        for target, (_, document) in self.subjects():
            source = _source(document, readable)
            if self.kind == "analysis":
                zones = _located(
                    role_node(*ROLES["zone"]),
                    [self.id],
                    source.dims,
                    source.position,
                    readable,
                )
            else:
                zones = _characterization_zones(
                    [self.id], self.visible, readable, source
                )
            yield target, document, source, zones.get(self.id, [])


def annotated_access(resource_id, reader, version=None):
    """The ``Annotated`` analysis or identified material *resource_id*, when *reader* may read it.

    Its ``kind`` is ``analysis`` or ``characterization``. None when
    *resource_id* is neither; ``REFUSED`` when the reader may not read it
    (outside its ``visible_set`` set, or refused by
    ``user_can_read_resource``), or when none of its observed objects leads
    the reader to a visible Document.
    """
    found = _annotated(resource_id, reader, version)
    if found is None or found is REFUSED:
        return found
    kind, visible = found
    access = Annotated(kind, resource_id, reader, visible)
    for _ in access.subjects():
        return access
    return REFUSED


def annotated_fact(access, feature_id=None):
    """``(kind, DocumentFacts, fact)`` of the ``Annotated`` *access*.

    The document facts are those of the first observed object leading to a
    visible Document that places a zone of the resource (with *feature_id*,
    that zone), else of the first such Document; None without any.
    """
    readable = readable_nodegroup_ids(access.reader)
    chosen = None
    for placement in access.placements():
        zones = placement[3]
        if any(feature_id is None or z.feature == str(feature_id) for z in zones):
            chosen = placement
            break
        chosen = chosen or placement
    if chosen is None:
        return None
    target, document, source, zones = chosen
    rid = [access.id]
    placed = {access.id: zones} if zones else {}
    if access.kind == "analysis":
        doc = _build(
            target,
            document,
            rid,
            access.reader,
            access.visible,
            readable,
            source=source,
            zones=placed,
        )
        return access.kind, doc, doc.analyses[0]
    doc = _build(
        target,
        document,
        [],
        access.reader,
        access.visible,
        readable,
        rid,
        source=source,
        zones=placed,
    )
    return access.kind, doc, doc.characterizations[0]


def annotated_zone(access, feature_id):
    """The ``Zone`` *feature_id* of the ``Annotated`` *access* on the first Document placing it; None without one."""
    for _, _, _, zones in access.placements():
        for zone in _in_order(access.kind, zones):
            if zone.feature == str(feature_id):
                return zone
    return None


def annotated_zones(access):
    """Every ``Zone`` of the ``Annotated`` *access*, one per feature: the placements in order, the zones of each in the order of its fact, a feature kept at its first occurrence."""
    found = {}
    for _, _, _, zones in access.placements():
        for zone in _in_order(access.kind, zones):
            found.setdefault(zone.feature, zone)
    return list(found.values())


def imaging_manifests(analysis_id, reader, version=None):
    """``(manifest id, label map)`` of each imaging manifest of an analysis *reader* may read; ``()`` otherwise."""
    row = ResourceInstance.objects.filter(pk=analysis_id).first()
    if row is None or _slug_of(row.graph_id) != "analysis":
        return ()
    rid = str(analysis_id)
    if rid not in visible_set(reader, version).analyses or not user_can_read_resource(
        reader, resource=row
    ):
        return ()
    values = _tiles([rid], ["imaging"], readable_nodegroup_ids(reader))
    return _imaging(values[rid])


def analysis_fact(analysis_id, reader):
    """``(DocumentFacts, AnalysisFact)`` of one analysis; None when unknown or not an analysis, ``REFUSED`` when unreadable."""
    access = annotated_access(analysis_id, reader)
    if access is None or access is REFUSED:
        return access
    if access.kind != "analysis":
        return None
    _, doc, fact = annotated_fact(access)
    return doc, fact


def _concepts(value):
    """``Concept`` of each item of a reference value."""
    return tuple(
        Concept(uri=str(item.get("uri") or "").strip() or None, labels=labels)
        for item in lang.reference_items(value)
        if (labels := lang.reference_item_labels(item))
    )


def _qualified(values, key, qualifier_node):
    """``(concept, qualifier or None)`` of every concept of *key*, its qualifier read off *qualifier_node* of the same tile."""
    pairs = []
    for _, value, data in values.get(key, ()):
        qualifier = _concepts(data.get(qualifier_node.nodeid)) if qualifier_node else ()
        for concept in _concepts(value):
            pairs.append((concept, qualifier[0] if qualifier else None))
    return tuple(pairs)


@dataclass(frozen=True)
class Source:
    """The Document's source manifest: its URL (``""`` without one) and listed canvases, by id and position."""

    url: str
    listed: list
    position: dict
    dims: dict


def _source(document, readable, read=None):
    """``Source`` of *document*'s ``doc_manifest``; a named manifest that cannot be read marks the memo build degraded."""
    doc_tiles = _tiles([document], ["doc_manifest"], readable)[document]
    url = next(
        (
            rewrite_legacy_url(v if isinstance(v, str) else (v or {}).get("url", ""))
            for _, v, _ in doc_tiles.get("doc_manifest", ())
        ),
        "",
    )
    manifest = (read or manifest_json)(url) if url else None
    if url and manifest is None:
        memo.mark_degraded()
    return listed_source(url, canvases_of(manifest))


def listed_source(url, listed):
    """``Source`` of the manifest at *url* whose canvases are *listed* (``canvases_of``)."""
    return Source(
        url=url,
        listed=listed,
        position={c["id"]: n for n, c in enumerate(listed, start=1)},
        dims=canvas_index(listed),
    )


def _located(node, resource_ids, dims, position, readable):
    """``{resource id: [Zone, …]}`` of the features of *node* on a canvas listed in *position*."""
    return _on_listed(located_features(node, resource_ids, dims, readable), position)


def _on_listed(features, position):
    """``{resource id: [Zone, …]}`` of the resolved *features* (``FeatureRows.located``) on a canvas listed in *position*."""
    zones = defaultdict(list)
    for rid, feature, canvas, convert in features:
        if canvas in position:
            zones[rid].append(Zone(str(feature), canvas, position[canvas], convert))
    return zones


def _in_order(kind, zones):
    """*zones* of one resource of *kind* in the order its fact lists them: an analysis's by feature, an identified material's by page then feature."""
    if kind == "analysis":
        return tuple(sorted(zones, key=lambda z: z.feature))
    return tuple(sorted(zones, key=lambda z: (z.position, z.feature)))


def _counts(zones):
    """``{page number: zone count}`` of *zones* (``{resource id: [Zone, …]}``)."""
    counts = {}
    for found in zones.values():
        for zone in found:
            counts[zone.position] = counts.get(zone.position, 0) + 1
    return counts


class CharacterizationZones:
    """The zones placing the identified materials *ids*, read once and placed on each Document's canvases.

    Its own zones read, the visible Components each observes through a
    readable link and their zones: three queries, whatever the number of
    Documents ``on`` is then asked for.
    """

    def __init__(self, ids, visible, readable):
        self._own = FeatureRows(role_node(*ROLES["ch_zone"]), ids, readable)
        self._observed = {
            c: sorted(
                {
                    r
                    for _, value, _ in links.get("object_observed", ())
                    for r in _refs(value)
                    if r in visible.components
                }
            )
            for c, links in (
                _tiles(ids, ["object_observed"], readable).items() if ids else ()
            )
        }
        self._components = FeatureRows(
            role_node(*ROLES["comp_zone"]),
            sorted({o for v in self._observed.values() for o in v}),
            readable,
        )

    def on(self, ids, source):
        """``{identified material id: [Zone, …]}`` of *ids* on *source*: its own zones, else those of the Components it observes."""
        return {c: zones for c, (_, zones) in self.sourced(ids, source).items()}

    def sourced(self, ids, source):
        """``{identified material id: (origin, [Zone, …])}`` of ``on``, zones by page then feature (``_in_order``); *origin* is ``"own"`` or ``"component"``."""
        if not ids:
            return {}
        dims, position = source.dims, source.position
        own = _on_listed(self._own.located(ids, dims), position)
        observed = {o for c in ids for o in self._observed.get(c, ())}
        components = _on_listed(self._components.located(observed, dims), position)
        placed = {}
        for c in ids:
            if own.get(c):
                placed[c] = ("own", list(_in_order("characterization", own[c])))
                continue
            zones = [
                zone
                for o in self._observed.get(c, ())
                for zone in components.get(o, ())
            ]
            if zones:
                placed[c] = ("component", list(_in_order("characterization", zones)))
        return placed


def _characterization_zones(ids, visible, readable, source):
    """``{identified material id: [Zone, …]}``: its own zones, else those of the visible Components it observes."""
    if not ids:
        return {}
    return CharacterizationZones(ids, visible, readable).on(ids, source)


def _characterizations(ids, visible, readable, source, placed, name_of):
    """``CharacterizationFact`` of the identified materials *ids*, in id order, located by *placed*."""
    if not ids:
        return ()
    values = _tiles(ids, CHARACTERIZATION_KEYS, readable)
    cited = sorted({a for c in ids for a in visible.evidence.get(c, ())})
    cited_zones = _located(
        role_node(*ROLES["zone"]), cited, source.dims, source.position, readable
    )
    confidence = role_node(*ROLES["confidence"])
    element_level = role_node(*ROLES["element_level"])
    facts = []
    for c in ids:
        v = values[c]
        zones = placed.get(c, ())
        facts.append(
            CharacterizationFact(
                id=c,
                name=name_of.get(c, {}),
                zones=_in_order("characterization", zones),
                materials=_qualified(v, "material", confidence),
                colours=tuple(
                    k for _, x, _ in v.get("colour", ()) for k in _concepts(x)
                ),
                layers=tuple(k for _, x, _ in v.get("layer", ()) for k in _concepts(x)),
                elements=_qualified(v, "elements", element_level),
                evidence=tuple(
                    (a, tuple(sorted(z.feature for z in cited_zones.get(a, ()))))
                    for a in visible.evidence.get(c, ())
                ),
            )
        )
    return tuple(facts)


def _materials(analysis_ids, visible, readable):
    """``{analysis id: language map}``: the materials of the identified materials citing it, ``name (certainty)``, joined."""
    citing = defaultdict(list)
    for c in sorted(visible.characterizations):
        for a in visible.evidence.get(c, ()):
            if a in analysis_ids:
                citing[a].append(c)
    if not citing:
        return {}
    ids = sorted({c for v in citing.values() for c in v})
    values = _tiles(ids, ["material", "confidence"], readable)
    confidence = role_node(*ROLES["confidence"])
    texts = {
        c: [
            lang.qualified(
                concept.labels,
                qualifier.labels if qualifier else None,
                concept.href,
            )
            for concept, qualifier in _qualified(values[c], "material", confidence)
        ]
        for c in ids
    }
    return {
        a: lang.listed([t for c in cs for t in texts[c]]) for a, cs in citing.items()
    }


def _build(
    subject_id,
    document,
    analysis_ids,
    reader,
    visible,
    readable,
    characterization_ids=(),
    *,
    source,
    zones,
    placed=None,
    found=(),
):
    """``DocumentFacts`` of *analysis_ids* and *characterization_ids* on *document*.

    *source* is the Document's ``Source``, *zones* the ``{resource id:
    [Zone, …]}`` of every resource built; *placed* becomes
    ``DocumentFacts.placed``, *found* ``DocumentFacts.found``.
    """
    url, listed = source.url, source.listed
    materials = _materials(set(analysis_ids), visible, readable)

    values = _tiles(analysis_ids, ANALYSIS_KEYS, readable)
    candidates = {
        aid: _file_entries(values[aid]) for aid in analysis_ids if aid in values
    }
    storage = File._meta.get_field("path").storage
    owners, paths = {}, {}
    for file_id, tile_id, name in File.objects.filter(
        fileid__in=[e["file_id"] for c in candidates.values() for _, _, e in c]
    ).values_list("fileid", "tile_id", "path"):
        if tile_id:
            owners[str(file_id)] = str(tile_id)
            paths[str(file_id)] = storage.path(name) if name else ""
    config_ids = {
        str(e.get("rendererConfig"))
        for c in candidates.values()
        for _, _, e in c
        if e.get("rendererConfig")
    }
    configs = {
        str(config_id): config if isinstance(config, dict) else {}
        for config_id, config in RendererConfig.objects.filter(
            configid__in=list(config_ids)
        ).values_list("configid", "config")
    }

    people = set()
    for aid in analysis_ids:
        for key in (
            "operators",
            "instrument",
            "analysis_by_project",
            "component_observed",
        ):
            for _, value, _ in values[aid].get(key, ()):
                people.update(_refs(value))
    shown = shown_ids(people | {subject_id, document}, reader)
    cited = {a for c in characterization_ids for a in visible.evidence.get(c, ())}
    name_of = names_of(
        shown | set(analysis_ids) | set(characterization_ids) | cited, readable
    )

    def report_link(rid):
        return lang.linked(name_of.get(rid, {}), report_url(rid))

    statement_type = role_node(*ROLES["statement_type"])
    analyses = []
    for aid in analysis_ids:
        v = values[aid]
        files = []
        for tile_id, kind, entry in candidates.get(aid, ()):
            file_id = str(entry["file_id"])
            if owners.get(file_id) != tile_id:
                continue
            name = str(entry.get("name") or "")
            config_id = entry.get("rendererConfig") or None
            path = paths.get(file_id, "")
            size = file_size(path) if path else None
            config = configs.get(str(config_id), {}) if config_id else {}
            files.append(
                FileFact(
                    id=file_id,
                    name=name,
                    extension=os.path.splitext(name)[1].lower(),
                    media_type=media_type(name, entry.get("type")),
                    kind=kind,
                    config_id=config_id,
                    entry={
                        k: entry[k] for k in ("license", "attribution") if k in entry
                    },
                    path=path,
                    size=size,
                    config=config,
                    shape=(
                        stored_shape(name, path, config)
                        if kind == "measurement"
                        else None
                    ),
                )
            )

        def refs(key, keep=lambda r: r in shown):
            return [
                r for _, value, _ in v.get(key, ()) for r in _refs(value) if keep(r)
            ]

        observed = refs("component_observed")
        start = next(
            (_date(x) for _, x, _ in v.get("start", ()) if isinstance(x, str)), ""
        )
        end = next((_date(x) for _, x, _ in v.get("end", ()) if isinstance(x, str)), "")
        dataset = next(
            (dataset_of(x) for _, x, _ in v.get("dataset", ()) if dataset_of(x)), None
        )
        analyses.append(
            AnalysisFact(
                id=aid,
                name=name_of.get(aid, {}),
                zones=_in_order("analysis", zones.get(aid, ())),
                files=tuple(files),
                imaging=_imaging(v),
                technique=lang.listed(
                    lang.listed(lang.linked(c.labels, c.href) for c in _concepts(x))
                    for _, x, _ in v.get("technique", ())
                ),
                dates=lang.none(
                    " – ".join(dict.fromkeys(d for d in (start, end) if d))
                ),
                operators=_one([report_link(r) for r in refs("operators")]),
                instrument=_one([report_link(r) for r in refs("instrument")]),
                conditions=_conditions(v, statement_type),
                projects=_one(
                    [
                        report_link(r)
                        for r in refs(
                            "analysis_by_project",
                            lambda r: r in shown and r in visible.projects,
                        )
                    ]
                ),
                document=report_link(document),
                component=lang.listed(
                    report_link(r) for r in observed if r in visible.components
                ),
                dataset=dataset,
                draft=aid in visible.unpublished,
                materials=materials.get(aid, {}),
            )
        )
    return DocumentFacts(
        document_id=subject_id,
        name=name_of.get(subject_id, {}),
        manifest_url=manifest_id(url) if url else None,
        canvases=tuple(c["id"] for c in listed),
        canvas_labels=tuple(c["label"] for c in listed),
        analyses=tuple(analyses),
        characterizations=_characterizations(
            list(characterization_ids), visible, readable, source, zones, name_of
        ),
        names={a: name_of.get(a, {}) for a in cited},
        placed=placed or {},
        found=tuple(found),
        source_url=url,
    )


@dataclass(frozen=True)
class Aggregate:
    """What a set of analyses shares: distinct techniques, visible project ids, date span and imaging manifests.

    ``projects`` are sorted by name, ``dates`` is ``(earliest start, latest
    end)`` in ``_date`` form or None, ``imaging`` the distinct ``_imaging``
    pairs; ``names`` maps each project id to its name (language map).
    """

    techniques: tuple
    projects: tuple
    dates: tuple | None
    imaging: tuple
    names: dict = field(default_factory=dict)


def analysis_aggregate(analysis_ids, reader, version=None):
    """``Aggregate`` of *analysis_ids* for *reader*, from one read of the readable nodegroups.

    Projects are kept when visible to *reader* and not hidden; no file, zone
    or name of an analysis is read.
    """
    readable = readable_nodegroup_ids(reader)
    values = _tiles(
        list(analysis_ids),
        ("technique", "analysis_by_project", "start", "end", "imaging"),
        readable,
    )
    visible = visible_set(reader, version)
    hidden = hidden_resource_ids(reader)
    techniques, projects, starts, ends, imaging = {}, set(), [], [], {}
    for aid in analysis_ids:
        v = values.get(str(aid), {})
        for _, value, _ in v.get("technique", ()):
            for concept in _concepts(value):
                key = concept.uri or tuple(
                    (code, tuple(texts))
                    for code, texts in sorted(concept.labels.items())
                )
                techniques.setdefault(key, concept)
        for _, value, _ in v.get("analysis_by_project", ()):
            projects.update(
                r for r in _refs(value) if r in visible.projects and r not in hidden
            )
        starts += [_date(x) for _, x, _ in v.get("start", ()) if isinstance(x, str)]
        ends += [_date(x) for _, x, _ in v.get("end", ()) if isinstance(x, str)]
        for manifest, label in _imaging(v):
            imaging.setdefault(manifest, label)
    names = names_of(projects, readable)
    dates = [d for d in starts + ends if d]
    first = min(dates, default="")
    last = max(dates, default="")
    return Aggregate(
        techniques=tuple(techniques.values()),
        projects=tuple(
            sorted(projects, key=lambda r: (lang.first_text(names.get(r, {})), r))
        ),
        dates=(first, last) if first else None,
        imaging=tuple(imaging.items()),
        names={r: names.get(r, {}) for r in projects},
    )


def aggregate_metadata(aggregate):
    """Metadata entries (« Techniques », « Projects », « Dates ») of *aggregate*; empty ones are left out."""
    entries = []
    if aggregate.techniques:
        entries.append(
            {
                "label": lang.gettext_map("Techniques"),
                "value": lang.listed(
                    lang.linked(c.labels, c.href) for c in aggregate.techniques
                ),
            }
        )
    if aggregate.projects:
        entries.append(
            {
                "label": lang.gettext_map("Projects"),
                "value": lang.listed(
                    lang.linked(aggregate.names.get(r, {}), report_url(r))
                    for r in aggregate.projects
                ),
            }
        )
    if aggregate.dates:
        span = " – ".join(dict.fromkeys(d for d in aggregate.dates if d))
        if span:
            entries.append(
                {"label": lang.gettext_map("Dates"), "value": lang.none(span)}
            )
    return entries
