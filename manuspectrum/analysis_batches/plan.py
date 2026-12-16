"""What a campaign would write: the operations of each row, before anything is written.

``plan_row`` turns a row into ``Op`` values; the dry run shows them and the
writer executes them, so what is shown is what is written. Nothing here saves
a tile or a resource. The facts a plan needs are read once by ``context``
(nodes by role, list items, the Document's analyses and components, canvases,
the user's permissions, the stored tiles of the recognised analyses): planning
a row reads nothing, and the number of queries of ``plan_run`` does not grow
with the number of rows.

A new row plans the Components, Sample and Analysis it needs (the first row of
a group or spot plans the shared resource, the later rows name its
placeholder ``new:<model>:<key>``). A recognised analysis is completed without
overwriting: a card with no tile gets a ``tile`` op, an empty node of a stored
tile a ``fill``, a filled node never appears in an op and a table that says
otherwise adds a difference. ``Op.values`` are plain values keyed by role
(``utils/roles.py``): texts as ``{"en", "fr"}``, list items as item ids,
resources as ids or placeholders, dates as ISO days, a zone as the feature
``geometry.feature`` returns. Turning them into tile data is the writer's.
"""

import os
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Mapping

from django.conf import settings

from arches.app.models.models import NodeGroup, TileModel
from arches.app.utils.permission_backend import (
    get_createable_resource_models,
    get_nodegroups_by_perm,
)

from manuspectrum.analysis_batches import (
    closeups,
    geometry,
    names,
    placement,
    previews,
    targets,
)
from manuspectrum.constants.analysis_batches import (
    MANIFEST_SUFFIXES,
    IDENTIFIER_INTERNAL_ITEM,
    NAME_TYPE_PREFERRED_ITEM,
    REQUIRED_FIELDS,
    ROW_TYPES,
    UNDO_FAILED,
)
from manuspectrum.iiif import language as lang
from manuspectrum.iiif import units
from manuspectrum.iiif.facts import names_of, refs
from manuspectrum.iiif.frames import frame_of, same_geometry
from manuspectrum.measurement_files import catalogue, prepare
from manuspectrum.measurement_files.decisions import MACRO_MICRO
from manuspectrum.models import AnalysisRow, MeasurementItem
from manuspectrum.permissions.memo import resource_permission_memo
from manuspectrum.utils.public_visibility import readable_nodegroup_ids
from manuspectrum.utils.role_links import graph_id_of, node_links, role_node
from manuspectrum.utils.roles import ROLES
from manuspectrum.utils.values import present

CLOSE_SPOTS = 0.01
MAX_CLOSE_PAIRS = 100
MAX_SHARED_NAMES = 100

BLOCK_CONFLICT = "conflict"
BLOCK_CODE_MISSING = "code_missing"
BLOCK_TECHNIQUE_MISSING = "technique_missing"
BLOCK_TYPE_TECHNIQUE = "type_technique"
BLOCK_DATE_MISSING = "date_missing"
BLOCK_PAIR_UNDECIDED = "pair_undecided"
BLOCK_TECHNIQUE_UNDECIDED = "technique_undecided"
BLOCK_COMPONENT_UNDECIDED = "component_undecided"
BLOCK_NOT_EDITABLE = "not_editable"
BLOCK_NOT_CREATABLE = "not_creatable"
BLOCK_OTHER_PROJECT = "other_project"
BLOCK_SAMPLE_UNKNOWN = "sample_unknown"
BLOCK_POSITION_UNCHECKED = "position_unchecked"
BLOCK_IMAGE_FORMAT = "image_format"
BLOCK_IMAGE_RANGE = "image_range"
BLOCK_VIEW_LIMITS = "view_limits"

WARN_TARGETS_DOCUMENT = "targets_document"
WARN_ZONE_NOT_IN_DOCUMENT = "zone_not_in_document"
WARN_ZONE_WITHOUT_SERVICE = "zone_without_service"
WARN_ZONE_PROPORTIONS = "zone_proportions"
WARN_COMPONENT_ZONE_TO_CHECK = "component_zone_to_check"
WARN_ZONE_IMAGE_UNREADABLE = "zone_image_unreadable"
WARN_ZONE_ESTIMATED = "zone_estimated"
WARN_ZONE_DIFFERS = "zone_differs"
WARN_POINT_IN_OTHER_COMPONENT = "point_in_other_component"
WARN_SPOTS_CLOSE = "spots_close"
WARN_NAMES_SHARED = "names_shared"
WARN_IMAGING_WITHOUT_IMAGES = "imaging_without_images"
WARN_POINT_IMAGES_ONLY = "point_images_only"

WRITTEN_ROLES = (
    "an_name",
    "an_name_type",
    "an_identifier",
    "an_identifier_type",
    "technique",
    "component_observed",
    "zone",
    "start",
    "end",
    "statement_content",
    "operators",
    "analysis_by_project",
    "an_place",
    "instrument",
    "sample_used",
    "sample_name",
    "sample_name_type",
    "sample_from",
    "sample_zone",
    "sample_project",
    "sample_start",
    "comp_name",
    "comp_name_type",
    "comp_type",
    "item_visual_is_part_of_document",
    "comp_colour",
    "imaging",
    "micro",
    "comp_zone",
)
MODELS = ("analysis", "sample", "component")
SETTLED_STATES = ("written", "undone", "kept")
"""Row states the planner leaves alone: the row has been written, or written and then undone or kept."""
JOURNALED_STATES = ("written", "kept")
"""Row states whose journal names resources that still exist."""


def journal_counts(run):
    """What the write of *run* did, counted from the journals of its rows and files: ``{"created", "completed", "files", "failed", "held", "whole_document", "to_translate", "manifests", "images"}``.

    A ``written`` row counts by the ``action`` of its journal (one whose
    images failed to publish counts failed too), a ``written``
    file as one file whatever it stored (the unit of the plan's ``files``), a
    ``failed`` row or file as failed. ``held``
    counts the files left out because the Analysis already holds one: a
    ``prepared`` file of a ``written`` row with the cause ``already_provided``
    that the person neither set aside nor answered « add » (``decision``
    ``ready`` or its id in ``options["added_files"]``). The one rule behind
    the campaign report; the notice sent to its owner names the first four.
    ``whole_document`` counts the created Analyses whose row targeted the
    Document itself (the journal's ``whole_document``; an older journal
    without the key counts 0). ``to_translate`` counts the notes of the written
    rows' journals (``to_translate``), each stored in the run's language
    only. ``manifests`` and ``images`` count the imaging
    manifests a ``written`` row published (journal ``manifest`` with ``done``)
    and the images they hold.
    """
    out = {
        "created": 0,
        "completed": 0,
        "files": 0,
        "failed": 0,
        "held": 0,
        "whole_document": 0,
        "to_translate": 0,
        "manifests": 0,
        "images": 0,
    }
    for state, written, error in run.rows.values_list("state", "written", "error"):
        out["failed"] += state == "failed" or (
            state == "written" and bool(error) and error != UNDO_FAILED
        )
        if state == "written":
            action = (written or {}).get("action")
            out["created"] += action == "create"
            out["whole_document"] += action == "create" and bool(
                (written or {}).get("whole_document")
            )
            out["completed"] += action == "complete"
            out["to_translate"] += (written or {}).get("to_translate", 0)
            manifest = (written or {}).get("manifest") or {}
            if manifest.get("done") and manifest.get("globalid"):
                out["manifests"] += 1
                out["images"] += len(manifest.get("items") or ())
    for state in run.items.values_list("state", flat=True):
        out["failed"] += state == "failed"
        out["files"] += state == "written"
    added = {str(i) for i in run.options.get("added_files") or ()}
    out["held"] = (
        run.items.filter(
            state="prepared",
            cause="already_provided",
            decision="pending",
            row__state="written",
        )
        .exclude(pk__in=added)
        .count()
    )
    return out


def journal_resources(run, user, language=None):
    """The resources the rows of *run* wrote, from their journals: ``[{"model", "id", "name", "row", "action"}]``.

    Rows by position, each row's created resources in the order it wrote
    them, then the Analysis it completed (``action`` ``created`` or
    ``completed``). ``name`` is read through ``names_of``, in *language*
    (the run's by default), for the resources *user* may read; it is ``""`` for the others.
    """
    entries = []
    rows = run.rows.filter(state__in=JOURNALED_STATES).order_by("position", "id")
    for row in rows:
        journal = row.written or {}
        for made in journal.get("resources", ()):
            entries.append((made["model"], made["id"], str(row.pk), "created"))
        if journal.get("action") == "complete" and journal.get("analysis"):
            entries.append(("analysis", journal["analysis"], str(row.pk), "completed"))
    readable = catalogue.readable_rows(user, list({e[1] for e in entries}))
    found = names_of(list(readable), readable_nodegroup_ids(user)) if readable else {}
    return [
        {
            "model": model,
            "id": resource_id,
            "name": lang.text_in(found.get(resource_id), language or run.language),
            "row": row_id,
            "action": action,
        }
        for model, resource_id, row_id, action in entries
    ]


@dataclass(frozen=True)
class Op:
    """One operation: ``resource`` (create a resource of ``model``), ``tile`` (add a tile of the card ``role``) or ``fill`` (set the empty nodes of the stored tile ``tile``).

    ``resource`` is a stored id or a placeholder ``new:<model>:<key>``;
    ``values`` are keyed by role name in plain form. ``group`` names the
    nodegroup of a ``tile`` op that has no values: the blank parent tile
    (role ``parent``) of a nested card the row writes into.
    """

    kind: str
    model: str
    role: str
    resource: str
    tile: str | None = None
    values: dict = field(default_factory=dict)
    group: str | None = None


@dataclass
class RowPlan:
    """The plan of one row: ``action`` is ``create``, ``complete``, ``nothing`` or ``blocked``.

    ``differences`` are ``{"field", "stored", "yours"}``; ``zone_state`` says
    what became of the position (``placed``, ``estimated``, ``unchecked``,
    ``unplaced``, ``to_check`` for an export position nobody confirmed (its
    row is blocked), ``none`` for the decision « no position », or empty when
    the row has none or keeps a stored one).
    """

    row_id: str
    action: str = ""
    blockers: list = field(default_factory=list)
    ops: list = field(default_factory=list)
    differences: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    analysis_id: str | None = None
    zone_state: str = ""
    positions: int = 0
    images: int = 0

    @property
    def public_at_creation(self):
        """Whether writing this row publishes images: they are online (Cantaloupe has no access control) as soon as the manifest is made, embargo or not."""
        return self.images > 0

    def ops_for(self, role):
        """The ops of the card *role*, in order."""
        return [op for op in self.ops if op.role == role]

    @property
    def name(self):
        """The ``{"en", "fr"}`` name of the Analysis a ``create`` row writes; ``None`` for any other action."""
        if self.action != "create":
            return None
        return next(
            (
                op.values["an_name"]
                for op in self.ops_for("name")
                if op.model == "analysis"
            ),
            None,
        )


@dataclass
class RunPlan:
    """The plans of every row, the counts the dry run shows and the run-level warnings.

    ``counts["files"]`` holds the files of the rows a write attempts, those of
    a blocked row left out.
    """

    rows: list
    counts: dict
    warnings: list


def blocked_ids(result):
    """The ids (text) of the rows *result* blocks: the rows a write leaves alone."""
    return {found.row_id for found in result.rows if found.action == "blocked"}


@dataclass
class Context:
    """The facts a plan reads, collected once by ``context``, and what the rows planned so far claim.

    ``planned_*`` are shared by the rows planned in order on one context; a
    placeholder the writer already resolved is in ``resolved``.
    """

    run: object
    user: object
    document_id: str
    project_id: str | None
    options: dict
    rows: list
    nodes: dict
    items: dict
    cards: dict
    components: dict
    taken: list
    manifest_url: str
    canvases: list
    shelfmark: str
    writable: set
    creatable: set
    graphs: dict
    tiles: dict
    frames: dict
    dry: bool
    undecided: set
    parents: dict
    readable: frozenset
    images: dict = field(default_factory=dict)
    limits: object = None
    samples: set = field(default_factory=set)
    component_names: dict = field(default_factory=dict)
    component_zones: dict = field(default_factory=dict)
    planned_components: set = field(default_factory=set)
    macro_micro: frozenset = frozenset()
    with_files: frozenset = frozenset()
    planned_samples: set = field(default_factory=set)
    planned_spots: dict = field(default_factory=dict)
    resolved: dict = field(default_factory=dict)
    write_memo: object = None


def _cell(row, name):
    return (row.cells.get(name) or {}).get("value")


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _both(text):
    return {language: text for language in lang.languages()}


def _span(value):
    """``(start, end or None)`` of a date cell (an ISO day or ``{"start", "end"}``), else ``None``."""
    if isinstance(value, str) and value:
        return value, None
    if isinstance(value, Mapping) and value.get("start"):
        return value["start"], value.get("end") or None
    return None


def _day_of(stored):
    """The ISO day of a stored date value (``"2025-11-03 00:00:00+01:00"``), or ``""``."""
    return stored[:10] if isinstance(stored, str) else ""


def _per_language(language_map):
    """``{"en", "fr"}`` of a language map: the language's text, else the one with no language, else the first."""
    spare = next((texts[0] for texts in language_map.values() if texts), "")
    return {
        language: (
            language_map.get(language) or language_map.get(lang.NONE) or [spare]
        )[0]
        for language in lang.languages()
    }


def _stored(ctx, analysis, role):
    """``[(tile, value)]``: the stored tiles of the nodegroup of *role* with the value of its node (maybe empty)."""
    node = ctx.nodes.get(role)
    if node is None:
        return []
    tiles = ctx.tiles.get(analysis, {}).get(str(node.nodegroup_id), [])
    return [(tile, (tile.data or {}).get(str(node.nodeid))) for tile in tiles]


def _stored_values(ctx, analysis, role):
    return [value for _, value in _stored(ctx, analysis, role) if present(value)]


def zone_positions(options):
    """The positions of the export's component zones held in *options*."""
    return [z.get("position") for z in options.get("component_zones") or ()]


def _frames_known(rows, canvases, extra=()):
    """``{service: Frame | None}`` from the kept image descriptions of the services the rows' positions and *extra* positions name; nothing is requested."""
    found = {}
    for service in geometry.services_of(rows, canvases, extra):
        info = units.known_info(service)
        frame = None
        if info is not None:
            try:
                frame = units.frame_from_info(info)
            except ValueError:
                frame = None
        found[service] = frame
    return found


def _undecided(options):
    pairs = options.get("pairs") or {}
    return {
        key
        for notice in options.get("to_decide", ())
        if notice.get("kind") == "ambiguous_pair" and notice.get("key") not in pairs
        for key in notice.get("rows", ())
    }


def context(run, frames=None):
    """The facts of *run*, read once.

    *frames* (``{service: Frame | None}`` from ``geometry.frames_for``, read by
    the caller outside any transaction) is what the writer gives. Without it
    the context is the dry run's: frames come from the kept image
    descriptions only, and a position whose image has none stays unchecked.
    Raises ``PermissionDenied`` when the Document cannot be read.
    """
    user = run.user
    document = str(run.document_id)
    with resource_permission_memo(user):
        cards = {c.id: c for c in catalogue.document_analyses(document, user)}
    options = targets.validate(run)
    rows = list(AnalysisRow.objects.filter(run=run).order_by("position", "id"))
    nodes = {role: role_node(*ROLES[role]) for role in WRITTEN_ROLES}
    component_ids = catalogue.document_components(document)
    readable = readable_nodegroup_ids(user)
    found = names_of(component_ids, readable) if component_ids else {}
    manifest_url, canvases = geometry.document_canvases(document)
    _, shelfmark = prepare.load_snapshot(run)
    analyses = {str(r.analysis_id) for r in rows if r.analysis_id}
    groups = {str(n.nodegroup_id) for n in nodes.values() if n and n.nodegroup_id}
    parents = _group_parents(groups)
    wanted = groups | {p for p in parents.values() if p}
    tiles = read_tiles(analyses, wanted)
    ctx = Context(
        run=run,
        user=user,
        document_id=document,
        project_id=str(run.project_id) if run.project_id else None,
        options=options,
        rows=rows,
        nodes=nodes,
        items=targets.items_of("technique"),
        macro_micro=frozenset(targets.macro_micro_items()),
        cards=cards,
        components={c: _per_language(found.get(c, {})) for c in component_ids},
        component_names=found,
        taken=[text for card in cards.values() for text in card.identifiers],
        manifest_url=manifest_url,
        canvases=canvases,
        shelfmark=shelfmark,
        writable={
            str(pk) for pk in get_nodegroups_by_perm(user, "models.write_nodegroup")
        },
        creatable={str(g.pk) for g in get_createable_resource_models(user)},
        graphs={slug: graph_id_of(slug) for slug in MODELS},
        tiles=tiles,
        frames=(
            _frames_known(rows, canvases, zone_positions(options))
            if frames is None
            else frames
        ),
        dry=frames is None,
        undecided=_undecided(options),
        parents=parents,
        readable=readable,
        images=_row_images(run),
        with_files=_rows_with_files(run),
        limits=closeups.limits(),
        samples=document_samples(user, document, component_ids, nodes["sample_from"]),
        component_zones=_component_zones(component_ids, nodes["comp_zone"], readable),
    )
    _seed_spots(ctx)
    _seed_written(ctx)
    return ctx


def _component_zones(component_ids, node, readable):
    """``{component id: [zone feature]}``: the zones the Components *component_ids* store in the node *node* of their location card, none when the reader may not read that nodegroup."""
    if not component_ids or node is None or str(node.nodegroup_id) not in readable:
        return {}
    found = defaultdict(list)
    tiles = TileModel.objects.filter(
        resourceinstance_id__in=component_ids, nodegroup_id=node.nodegroup_id
    ).values_list("resourceinstance_id", "data")
    for component, data in tiles:
        value = (data or {}).get(str(node.nodeid))
        if isinstance(value, Mapping):
            found[str(component)].extend(value.get("features") or ())
    return dict(found)


def _row_images(run):
    """``{row id: [image item]}``: the deposited images each row of *run* holds, in name order, one query."""
    found = defaultdict(list)
    for item in MeasurementItem.objects.filter(
        run=run, nature="image", state="prepared", row__isnull=False
    ).order_by("relative_dir", "source_name", "id"):
        found[str(item.row_id)].append(item)
    return found


def _rows_with_files(run):
    """The ids (text) of the rows of *run* that hold a prepared measurement file."""
    return frozenset(
        str(row)
        for row in MeasurementItem.objects.filter(
            run=run, row__isnull=False, state="prepared", nature="measure"
        ).values_list("row_id", flat=True)
    )


def read_tiles(analyses, groups):
    """``{analysis id: {nodegroup id: [tile]}}``: the stored tiles of *analyses* in *groups*, in sort order."""
    tiles = defaultdict(lambda: defaultdict(list))
    if analyses:
        for tile in TileModel.objects.filter(
            resourceinstance_id__in=analyses, nodegroup_id__in=groups
        ).order_by("sortorder", "tileid"):
            tiles[str(tile.resourceinstance_id)][str(tile.nodegroup_id)].append(tile)
    return tiles


def _group_parents(groups):
    """``{nodegroup id: parent nodegroup id or None}`` for *groups* and every ancestor, read from the graph (one query per level)."""
    found, pending = {}, set(groups)
    while pending:
        level = {
            str(pk): (str(parent) if parent else None)
            for pk, parent in NodeGroup.objects.filter(pk__in=pending).values_list(
                "pk", "parentnodegroup_id"
            )
        }
        found.update(level)
        pending = {p for p in level.values() if p and p not in found}
    return found


def op_group(ctx, op):
    """The nodegroup a ``tile`` or ``fill`` op writes: its ``group``, else the one its values share; ``ValueError`` when they span several or a node is unknown."""
    if op.group:
        return op.group
    groups = set()
    for key in op.values:
        node = ctx.nodes.get("component_observed" if key == "target" else key)
        if node is None:
            raise ValueError(f"no node for {key}")
        groups.add(str(node.nodegroup_id))
    if len(groups) != 1:
        raise ValueError("an operation writes more than one nodegroup")
    return groups.pop()


def document_samples(user, document, component_ids, node=None):
    """Ids of the Samples taken from the Document or one of its Components that *user* reads (two queries).

    *node* is the node of the ``sample_from`` role (resolved when omitted).
    """
    node = node or role_node(*ROLES["sample_from"])
    if node is None:
        return set()
    found = {source for source, _ in node_links(node, [document, *component_ids])}
    if not found:
        return set()
    with resource_permission_memo(user):
        return set(catalogue.readable_rows(user, list(found)))


def _seed_spots(ctx):
    """Give each spot the identifier a recognised analysis of it already holds (the first row of the spot wins)."""
    for row in ctx.rows:
        key = spot_key(row)
        if not row.analysis_id or key is None or key in ctx.planned_spots:
            continue
        for value in _stored_values(ctx, str(row.analysis_id), "an_identifier"):
            text = _text(_plain(value))
            if names.is_point_identifier(text):
                ctx.planned_spots[key] = text
                break


def _seed_written(ctx):
    """Name what the rows already written created: their placeholders resolve to the stored ids and their spots keep the identifier written.

    A later chunk, a retry and a dry run after a stop then reuse the
    Components, Samples and spot numbers that exist.
    """
    for row in ctx.rows:
        if row.state not in JOURNALED_STATES:
            continue
        journal = row.written or {}
        for made in journal.get("resources", ()):
            placeholder = f"new:{made['model']}:{made['key']}"
            ctx.resolved[placeholder] = made["id"]
            if made["model"] == "component":
                ctx.planned_components.add(placeholder)
            elif made["model"] == "sample":
                ctx.planned_samples.add(placeholder)
        spot = journal.get("spot")
        if spot:
            ctx.planned_spots[spot["key"]] = spot["identifier"]


class _Draft:
    """The ops, differences and warnings of one row being planned, and the claims it would add to the context."""

    def __init__(self, ctx, row):
        self.ctx = ctx
        self.row = row
        self.plan = RowPlan(
            str(row.id),
            analysis_id=str(row.analysis_id) if row.analysis_id else None,
        )
        self.components = set()
        self.samples = set()
        self.spots = {}
        self.taken = []

    def op(self, kind, model, role, resource, values=None, tile=None):
        """Add an op to the row's plan.

        A row holds at most one ``fill`` per stored tile (its values are the
        tile's empty nodes together): the undo restores one ``old`` against
        one digest per tile.
        """
        if kind == "fill" and any(
            op.kind == "fill" and op.tile == tile for op in self.plan.ops
        ):
            raise ValueError("two fills name the same stored tile")
        self.plan.ops.append(Op(kind, model, role, resource, tile, values or {}))

    def warn(self, code):
        if code not in self.plan.warnings:
            self.plan.warnings.append(code)

    def commit(self):
        ctx = self.ctx
        ctx.planned_components |= self.components
        ctx.planned_samples |= self.samples
        ctx.planned_spots.update(self.spots)
        ctx.taken.extend(self.taken)


def _zone(ctx, draft, position, role):
    """``(feature or None, state)`` of a position on the Document's canvases; the reason it is unplaced becomes a warning."""
    node = ctx.nodes.get(role)
    if node is None:
        return None, "unplaced"
    try:
        canvas = geometry.canvas_for(position, ctx.canvases)
    except geometry.Unplaced as refused:
        draft.warn(_ZONE_WARNINGS[refused.code])
        return None, "unplaced"
    frame = ctx.frames.get(canvas["image"]["service"])
    if frame is None:
        if ctx.dry:
            return None, "unchecked"
        draft.warn(WARN_ZONE_IMAGE_UNREADABLE)
        return None, "unplaced"
    try:
        feature = geometry.feature(
            position, canvas, frame, ctx.manifest_url, str(node.nodeid)
        )
    except geometry.Unplaced as refused:
        draft.warn(_ZONE_WARNINGS[refused.code])
        return None, "unplaced"
    if frame.source == units.ESTIMATED:
        draft.warn(WARN_ZONE_ESTIMATED)
        return feature, "estimated"
    return feature, "placed"


def _outline(feature):
    """``(canvas, [(x, y)])`` of a stamped Point or Polygon feature, its corners in image pixels (``lng * unit``, ``lat * unit``); ``None`` for any other feature or one with no stamp."""
    frame = frame_of(feature)
    shape = (feature or {}).get("geometry") or {}
    if frame is None or shape.get("type") not in ("Point", "Polygon"):
        return None
    try:
        corners = (
            [shape["coordinates"]]
            if shape["type"] == "Point"
            else shape["coordinates"][0]
        )
        points = [(float(c[0]) * frame.unit, float(c[1]) * frame.unit) for c in corners]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    canvas = ((feature or {}).get("properties") or {}).get("canvas")
    return (canvas, points) if points else None


def _inside(point, ring):
    """Whether *point* lies inside the closed polygon *ring* (even-odd rule)."""
    x, y = point
    held = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            held = not held
    return held


def _in_other_component(ctx, feature, target):
    """Whether the centre of *feature* (a zone of the row) lies inside the stored zone of a Component other than *target*, on the same page."""
    mine = _outline(feature) if isinstance(feature, Mapping) else None
    if mine is None:
        return False
    canvas, corners = mine
    point = (
        (min(x for x, _ in corners) + max(x for x, _ in corners)) / 2,
        (min(y for _, y in corners) + max(y for _, y in corners)) / 2,
    )
    for component, zones in ctx.component_zones.items():
        if component == str(target):
            continue
        for zone in zones:
            other = _outline(zone)
            if (
                other is not None
                and other[0] == canvas
                and len(other[1]) > 3
                and _inside(point, other[1])
            ):
                return True
    return False


def _zones(ctx, draft, frames, role):
    """``(zone, state)`` of the *frames* of a row: the feature of one frame, the list of features of several (one per position, each stamped for its canvas; points and polygons mixed), ``None`` unless every frame is placed.

    The state is the worst of the frames: ``unplaced``, else ``unchecked``,
    else ``estimated``, else ``placed``.
    """
    found = [_zone(ctx, draft, frame, role) for frame in frames]
    states = [state for _, state in found]
    for state in ("unplaced", "unchecked"):
        if state in states:
            return None, state
    state = "estimated" if "estimated" in states else "placed"
    features = [feature for feature, _ in found]
    return (features[0] if len(features) == 1 else features), state


_ZONE_WARNINGS = {
    "zone_not_in_document": WARN_ZONE_NOT_IN_DOCUMENT,
    "zone_without_service": WARN_ZONE_WITHOUT_SERVICE,
    "zone_proportions": WARN_ZONE_PROPORTIONS,
}


def _frames(row):
    return placement.frames_of(_cell(row, "position"))


def _folio_text(row):
    """The folio of *row* as it names things; none for a row with frames on several pages."""
    folio = _cell(row, "folio")
    pages = {geometry.service_of(frame.get("image")) for frame in _frames(row)}
    if len(pages) > 1:
        return ""
    return names.folio_text(folio) if _text(folio) else ""


def _has_zone(ctx, analysis):
    """Whether the stored Analysis *analysis* holds a zone feature."""
    return any(
        placement.holds_zone(value) for value in _stored_values(ctx, analysis, "zone")
    )


def _own_photo(ctx, row):
    """Whether *row* is an isolated macro/micro photo taken as an analysis of its own: its image is a view, not a manifest.

    Its technique is the macro/micro family or an item under the anchors of
    the technique list (``ctx.macro_micro``).
    """
    technique = (row.cells.get("technique") or {}).get("value")
    return row.kind == "imaging" and (
        technique == MACRO_MICRO or technique in ctx.macro_micro
    )


def _manifest_items(ctx, row):
    """The deposited images the manifest of *row* would be made of: those of an imaging row (an own photo excepted) whose Analysis holds no manifest yet."""
    if row.kind != "imaging" or _own_photo(ctx, row):
        return []
    if row.analysis_id and any(
        present(value) for value in _stored_values(ctx, str(row.analysis_id), "imaging")
    ):
        return []
    return ctx.images.get(str(row.id), [])


def _view_items(ctx, row):
    """The deposited images that become views of the analysis of *row* (macro/micro): those of a point row or of an own photo."""
    if row.kind == "point" or _own_photo(ctx, row):
        return ctx.images.get(str(row.id), [])
    return []


def _view_op(ctx, draft, resource):
    """The tile that holds the views of the row's images, one entry per image."""
    items = _view_items(ctx, draft.row)
    if items:
        draft.op(
            "tile",
            "analysis",
            "micro",
            resource,
            {"micro": [str(item.id) for item in items]},
        )


def _manifest_op(ctx, draft, resource):
    """The tile that names the manifest the row's images make, written once they are made; ``images`` counts them."""
    items = _manifest_items(ctx, draft.row)
    if items:
        draft.op(
            "tile",
            "analysis",
            "imaging",
            resource,
            {"imaging": f"new:manifest:{draft.row.key}"},
        )
        draft.plan.images = len(items)


MISSING_BLOCKERS = {
    "code": BLOCK_CODE_MISSING,
    "technique": BLOCK_TECHNIQUE_MISSING,
    "date": BLOCK_DATE_MISSING,
}


def missing_fields(row):
    """The ``REQUIRED_FIELDS`` a row to create lacks, in their order; none for a row on a stored Analysis.

    A date counts only when it is a day or a range.
    """
    if row.analysis_id:
        return []
    return [
        f
        for f in REQUIRED_FIELDS
        if not (present(_cell(row, f)) and (f != "date" or _span(_cell(row, "date"))))
    ]


def _type_misfits_technique(row):
    """Whether the analysis type a person typed contradicts the technique of the row.

    A macro/micro type needs a macro/micro technique; a chemical imaging or a
    point type needs one outside that family. A row without a technique
    contradicts nothing.
    """
    typed = _cell(row, "type")
    technique = _cell(row, "technique")
    if typed not in ROW_TYPES or not isinstance(technique, str):
        return False
    macro = targets.technique_family(technique) == MACRO_MICRO
    return macro != (typed == "macro_micro")


def _blockers(ctx, row, existing):
    found = []
    if any((cell or {}).get("conflict") for cell in row.cells.values()):
        found.append(BLOCK_CONFLICT)
    found.extend(MISSING_BLOCKERS[f] for f in missing_fields(row))
    if _type_misfits_technique(row):
        found.append(BLOCK_TYPE_TECHNIQUE)
    if row.key in ctx.undecided:
        found.append(BLOCK_PAIR_UNDECIDED)
    if any(
        os.path.splitext(item.source_name)[1].lower() not in MANIFEST_SUFFIXES
        for item in _manifest_items(ctx, row)
    ):
        found.append(BLOCK_IMAGE_FORMAT)
    if any(item.cause == previews.FLOAT_CAUSE for item in _manifest_items(ctx, row)):
        found.append(BLOCK_IMAGE_RANGE)
    if any(
        closeups.refusal(ctx.limits, item, held)
        for held, item in enumerate(_view_items(ctx, row))
    ):
        found.append(BLOCK_VIEW_LIMITS)
    ask = _cell(row, "sample")
    if isinstance(ask, Mapping) and ask.get("resource") not in ctx.samples:
        found.append(BLOCK_SAMPLE_UNKNOWN)
    zoned = (
        {str(row.analysis_id)}
        if existing and _has_zone(ctx, str(row.analysis_id))
        else ()
    )
    if placement.state_of(row.cells, row.analysis_id, zoned) == "to_check":
        found.append(BLOCK_POSITION_UNCHECKED)
    if existing:
        card = ctx.cards.get(str(row.analysis_id))
        if card is None or not card.editable:
            found.append(BLOCK_NOT_EDITABLE)
        elif card.projects and ctx.project_id not in card.projects:
            found.append(BLOCK_OTHER_PROJECT)
        return found
    family = _cell(row, "technique")
    if family and targets.technique_item(family, ctx.options, ctx.items) is None:
        found.append(BLOCK_TECHNIQUE_UNDECIDED)
    key = targets.component_key(_cell(row, "folio"), _cell(row, "word"))
    if (
        key
        and key not in ctx.options.get("components", {})
        and f"new:component:{key}" not in ctx.resolved
    ):
        found.append(BLOCK_COMPONENT_UNDECIDED)
    return found


def _refused(ctx, ops):
    """The blockers the permissions put on *ops*: a model the user may not create in, a nodegroup they may not write."""
    found = []
    for op in ops:
        if op.kind == "resource":
            if ctx.graphs.get(op.model) not in ctx.creatable:
                found.append(BLOCK_NOT_CREATABLE)
            continue
        for key in op.values:
            node = ctx.nodes.get("component_observed" if key == "target" else key)
            if node is None or str(node.nodegroup_id) not in ctx.writable:
                found.append(BLOCK_NOT_EDITABLE)
        if op.group and op.group not in ctx.writable:
            found.append(BLOCK_NOT_EDITABLE)
    return list(dict.fromkeys(found))


def spot_key(row):
    """``"<folio or ->|<folded point>"``: the spot a row's point names, or ``None`` without a point."""
    point = _text(_cell(row, "point"))
    return targets.folio_text_key(_cell(row, "folio"), point) if point else None


def _spot(ctx, draft, folio_text):
    """``(spot key, identifier)`` of the row's point, or ``(None, None)`` without one.

    Rows sharing folio and point value share one identifier, numbered after
    those of the Document and of the rows planned before.
    """
    key = spot_key(draft.row)
    if key is None:
        return None, None
    identifier = draft.spots.get(key) or ctx.planned_spots.get(key)
    if identifier is None:
        identifier = names.point_identifier(folio_text, [*ctx.taken, *draft.taken])
        draft.spots[key] = identifier
        draft.taken.append(identifier)
    return key, identifier


def _point_op(draft, resource, identifier):
    draft.op(
        "tile",
        "analysis",
        "point",
        resource,
        {
            "an_identifier": _both(identifier),
            "an_identifier_type": IDENTIFIER_INTERNAL_ITEM,
        },
    )


def _date_values(span):
    start, end = span
    return {"start": start, **({"end": end} if end else {})}


def _component(ctx, draft, folio_text):
    """``(target, zone names)`` of a new row, planning the Component the first row of its group creates."""
    row = draft.row
    empty = _both("")
    key = targets.component_key(_cell(row, "folio"), _cell(row, "word"))
    if key is None:
        draft.warn(WARN_TARGETS_DOCUMENT)
        return ctx.document_id, empty
    placeholder = f"new:component:{key}"
    choice = ctx.options.get("components", {}).get(key) or {}
    action = choice.get("action")
    if placeholder in ctx.resolved:
        stored = ctx.resolved[placeholder]
        return stored, _zones_of(ctx, stored, folio_text)
    if action == "document" or not action:
        draft.warn(WARN_TARGETS_DOCUMENT)
        return ctx.document_id, empty
    if action == "existing":
        stored = choice["component"]
        return stored, _zones_of(ctx, stored, folio_text)
    typed = {
        language: choice["name"][language].strip() for language in lang.languages()
    }
    zone = {
        language: names.zone_part(typed[language], folio_text, ctx.shelfmark)
        for language in lang.languages()
    }
    if placeholder not in ctx.planned_components:
        draft.components.add(placeholder)
        draft.op("resource", "component", "", placeholder)
        draft.op(
            "tile",
            "component",
            "name",
            placeholder,
            {
                "comp_name": names.component_name(typed, folio_text, ctx.shelfmark),
                "comp_name_type": NAME_TYPE_PREFERRED_ITEM,
            },
        )
        draft.op(
            "tile", "component", "type", placeholder, {"comp_type": choice["type"]}
        )
        draft.op(
            "tile",
            "component",
            "part_of",
            placeholder,
            {"item_visual_is_part_of_document": ctx.document_id},
        )
        if choice.get("colour"):
            draft.op(
                "tile",
                "component",
                "colour",
                placeholder,
                {"comp_colour": choice["colour"]},
            )
        export_zone = targets.named_zone(
            ctx.options.get("component_zones") or (),
            _cell(row, "folio"),
            _cell(row, "word"),
        )
        if export_zone is not None:
            if not targets.confirmed_position(ctx.options, export_zone):
                draft.warn(WARN_COMPONENT_ZONE_TO_CHECK)
            else:
                feature, _ = _zone(ctx, draft, export_zone["position"], "comp_zone")
                if feature is not None:
                    draft.op(
                        "tile",
                        "component",
                        "location",
                        placeholder,
                        {"comp_zone": feature},
                    )
    return placeholder, zone


def _zones_of(ctx, component, folio_text):
    stored = ctx.components.get(component)
    if stored is None:
        return _both("")
    return {
        language: names.zone_part(stored[language], folio_text, ctx.shelfmark)
        for language in lang.languages()
    }


def _sample(ctx, draft, spot, code, zone, folio_text, target, feature_of, date):
    """The Sample a row asks for: its link and, for the first row of its spot, the Sample itself.

    A row with several positions gives the Sample its first one (*feature_of*
    reads position 1). Returns the id or placeholder to link, or ``None``.
    """
    row = draft.row
    ask = _cell(row, "sample")
    if isinstance(ask, Mapping):
        return ask.get("resource")
    if ask is not True:
        return None
    placeholder = f"new:sample:{spot or row.key}"
    if placeholder in ctx.resolved:
        return ctx.resolved[placeholder]
    if placeholder not in ctx.planned_samples:
        draft.samples.add(placeholder)
        draft.op("resource", "sample", "", placeholder)
        draft.op(
            "tile",
            "sample",
            "name",
            placeholder,
            {
                "sample_name": names.sample_name(code, zone, folio_text, ctx.shelfmark),
                "sample_name_type": NAME_TYPE_PREFERRED_ITEM,
            },
        )
        draft.op(
            "tile",
            "sample",
            "taking",
            placeholder,
            {
                "sample_from": [target],
                "sample_zone": feature_of("sample_zone"),
                "sample_project": ctx.project_id,
            },
        )
        if date:
            draft.op(
                "tile", "sample", "taking_date", placeholder, {"sample_start": date[0]}
            )
    return placeholder


def _no_position(row):
    return placement.is_none(_cell(row, "position"))


def _build_new(ctx, draft):
    row = draft.row
    code = _text(_cell(row, "code"))
    folio_text = _folio_text(row)
    span = _span(_cell(row, "date"))
    item = targets.technique_item(_cell(row, "technique"), ctx.options, ctx.items)
    target, zone = _component(ctx, draft, folio_text)
    spot, identifier = _spot(ctx, draft, folio_text)
    frames = _frames(row)
    feature, state = (None, "")
    if frames:
        feature, state = _zones(ctx, draft, frames, "zone")
    elif _no_position(row):
        state = "none"
    draft.plan.zone_state = state
    draft.plan.positions = len(frames)
    images = ctx.images.get(str(row.id))
    if row.kind == "imaging" and not images:
        draft.warn(WARN_IMAGING_WITHOUT_IMAGES)
    elif row.kind == "point" and images and str(row.id) not in ctx.with_files:
        draft.warn(WARN_POINT_IMAGES_ONLY)
    if target != ctx.document_id and any(
        _in_other_component(ctx, one, target)
        for one in (feature if isinstance(feature, list) else [feature])
    ):
        draft.warn(WARN_POINT_IN_OTHER_COMPONENT)

    def feature_of(role):
        """The feature of the first position: the Sample and the Component zone take position 1."""
        if not frames:
            return None
        return _zone(ctx, _Draft(ctx, row), frames[0], role)[0]

    analysis = f"new:analysis:{row.key}"
    sample = _sample(ctx, draft, spot, code, zone, folio_text, target, feature_of, span)
    draft.op("resource", "analysis", "", analysis)
    draft.op(
        "tile",
        "analysis",
        "name",
        analysis,
        {
            "an_name": names.analysis_name(code, zone, folio_text, ctx.shelfmark),
            "an_name_type": NAME_TYPE_PREFERRED_ITEM,
        },
    )
    draft.op("tile", "analysis", "technique", analysis, {"technique": item})
    draft.op(
        "tile", "analysis", "observed", analysis, {"target": target, "zone": feature}
    )
    draft.op("tile", "analysis", "date", analysis, _date_values(span))
    draft.op(
        "tile",
        "analysis",
        "identifier",
        analysis,
        {
            "an_identifier": _both(code),
            "an_identifier_type": IDENTIFIER_INTERNAL_ITEM,
        },
    )
    if identifier:
        _point_op(draft, analysis, identifier)
    draft.op(
        "tile",
        "analysis",
        "statement",
        analysis,
        {
            "statement_content": names.statement(
                ctx.items[item], code, zone, folio_text, row.kind
            )
        },
    )
    note = _text(_cell(row, "note"))
    if note:
        draft.op(
            "tile",
            "analysis",
            "note",
            analysis,
            {"statement_content": {ctx.run.language: note}},
        )
    _campaign_tiles(ctx, draft, analysis, _cell(row, "technique"), lambda role: True)
    _manifest_op(ctx, draft, analysis)
    _view_op(ctx, draft, analysis)
    if sample:
        draft.op("tile", "analysis", "sample_used", analysis, {"sample_used": sample})
    draft.plan.action = "create"


def _campaign_tiles(ctx, draft, resource, family, missing):
    """The optional tiles the campaign options give: operators, project, place, instrument; those *missing* says the analysis lacks."""
    operators = [str(i) for i in ctx.options.get("operators") or ()]
    if operators and missing("operators"):
        draft.op("tile", "analysis", "operators", resource, {"operators": operators})
    if ctx.project_id and missing("project"):
        draft.op(
            "tile",
            "analysis",
            "project",
            resource,
            {"analysis_by_project": ctx.project_id},
        )
    place = ctx.options.get("place")
    if place and missing("place"):
        draft.op("tile", "analysis", "place", resource, {"an_place": [str(place)]})
    instrument = (ctx.options.get("instruments") or {}).get(
        targets.technique_family(family)
    )
    if instrument and missing("instrument"):
        draft.op(
            "tile", "analysis", "instrument", resource, {"instrument": str(instrument)}
        )


def _build_existing(ctx, draft):
    row = draft.row
    analysis = str(row.analysis_id)
    plan = draft.plan

    def stored(role):
        return _stored_values(ctx, analysis, role)

    folio_text = _folio_text(row)
    code = _text(_cell(row, "code"))
    span = _span(_cell(row, "date"))
    assumed = (row.cells.get("date") or {}).get("degree") == "assumed"

    observed_target = _stored_target(ctx, row, stored("component_observed"))
    known = lang.languages()
    for tile, value in _stored(ctx, analysis, "an_name")[:1]:
        texts = {
            language: found[0]
            for language, found in lang.string_map(value).items()
            if language in known and found
        }
        if code and texts and len(texts) < len(known):
            made = names.analysis_name(
                code,
                _stored_zone_names(ctx, observed_target, folio_text),
                folio_text,
                ctx.shelfmark,
            )
            draft.op(
                "fill",
                "analysis",
                "name",
                analysis,
                {"an_name": {l: made[l] for l in known if l not in texts}},
                tile=str(tile.pk),
            )

    frames = _frames(row)
    observed = _stored(ctx, analysis, "component_observed")
    if _no_position(row):
        plan.zone_state = "none"
    if frames:
        feature, state = _zones(ctx, draft, frames, "zone")
        features = [
            f
            for value in stored("zone")
            if isinstance(value, Mapping)
            for f in value.get("features") or ()
        ]
        if features:
            drawn = feature if isinstance(feature, list) else [feature]
            if any(
                new is not None
                and not any(
                    same_geometry(f.get("geometry"), new["geometry"]) for f in features
                )
                for new in drawn
            ):
                draft.warn(WARN_ZONE_DIFFERS)
        elif observed:
            plan.zone_state = state
            plan.positions = len(frames)
            if feature is not None:
                draft.op(
                    "fill",
                    "analysis",
                    "observed",
                    analysis,
                    {"zone": feature},
                    tile=str(observed[0][0].pk),
                )

    if span and not assumed:
        start, end = span
        dates = _stored(ctx, analysis, "start")
        if not dates:
            draft.op("tile", "analysis", "date", analysis, _date_values(span))
        else:
            tile, value = dates[0]
            empty = {}
            if not present(value):
                empty["start"] = start
            elif _day_of(value) != start:
                plan.differences.append(
                    {"field": "date", "stored": _day_of(value), "yours": start}
                )
            if end and ctx.nodes["end"] is not None:
                held = (tile.data or {}).get(str(ctx.nodes["end"].nodeid))
                if not present(held):
                    empty["end"] = end
                elif _day_of(held) != end:
                    plan.differences.append(
                        {"field": "date_end", "stored": _day_of(held), "yours": end}
                    )
            if empty:
                draft.op("fill", "analysis", "date", analysis, empty, tile=str(tile.pk))

    def missing(role):
        key = {
            "operators": "operators",
            "project": "analysis_by_project",
            "place": "an_place",
            "instrument": "instrument",
        }[role]
        return not stored(key)

    _campaign_tiles(ctx, draft, analysis, _cell(row, "technique"), missing)
    _manifest_op(ctx, draft, analysis)
    _view_op(ctx, draft, analysis)
    _differences(ctx, plan, analysis)
    _target_difference(ctx, plan, row, [r for v in observed for r in refs(v[1])])

    spot, identifier = _spot(ctx, draft, folio_text)
    if identifier and not any(
        names.is_point_identifier(_text(_plain(v))) for v in stored("an_identifier")
    ):
        _point_op(draft, analysis, identifier)

    if not stored("sample_used"):
        target = observed_target
        zone = _stored_zone_names(ctx, target, folio_text)
        sample = _sample(
            ctx,
            draft,
            spot,
            code,
            zone,
            folio_text,
            target,
            lambda role: (
                _zone(ctx, _Draft(ctx, row), frames[0], role)[0] if frames else None
            ),
            span,
        )
        if sample:
            draft.op(
                "tile", "analysis", "sample_used", analysis, {"sample_used": sample}
            )
    plan.action = "complete" if plan.ops else "nothing"


def _plain(value):
    maps = lang.string_map(value)
    return next((texts[0] for texts in maps.values() if texts), "")


def _word_components(ctx, row):
    """The Components the row's word names: ``[]`` for no word or no match, ``None`` when its group is decided otherwise than on an existing Component.

    The Component chosen for the row's group in the options, else the ones
    ``targets.component_proposals`` offers for the word. The one reading of a
    row's word for the target of a stored Analysis and for its ``target``
    difference.
    """
    key = targets.component_key(_cell(row, "folio"), _cell(row, "word"))
    if key is None:
        return []
    choice = ctx.options.get("components", {}).get(key) or {}
    if choice.get("action") == "existing":
        return [choice["component"]]
    if choice.get("action"):
        return None
    return [
        p["component"]
        for p in targets.component_proposals(
            targets.component_parts(ctx.component_names, ctx.run.language),
            _cell(row, "folio"),
            targets.word(_cell(row, "word")),
            ctx.options.get("component_zones") or (),
        )
    ]


def _stored_target(ctx, row, values):
    """The one target of a stored Analysis whose observed *values* may list several, or ``None`` when it observes nothing.

    The Component the row's word names (``_word_components``, or the
    Component the run created for it) when the list holds it, the first one
    listed if several; else the first Component of the run's Document in
    stored order; else the Document when the list holds it; else the first
    reference. Never changes the list.
    """
    found = [r for value in values for r in refs(value)]
    if not found:
        return None
    key = targets.component_key(_cell(row, "folio"), _cell(row, "word"))
    named = _word_components(ctx, row)
    if named is None:
        named = [ctx.resolved.get(f"new:component:{key}")]
    for target in found:
        if target in named and target in ctx.components:
            return target
    for target in found:
        if target in ctx.components:
            return target
    return ctx.document_id if ctx.document_id in found else found[0]


def _stored_zone_names(ctx, target, folio_text):
    if target is None or target not in ctx.components:
        return _both("")
    return _zones_of(ctx, target, folio_text)


def _target_difference(ctx, plan, row, held):
    """Add a ``target`` difference when the row's word names a Component of the Document that the stored Analysis does not observe (*held*: its stored targets).

    The Component is the one chosen for the row's group in the options, else
    the ones ``targets.component_proposals`` offers for the word; a word that matches
    none is carried as typed (``yours`` empty, ``yours_names`` the word). A
    Component already among *held*, or no word, adds nothing. Never an op.
    """
    found = _word_components(ctx, row)
    word = targets.word(_cell(row, "word"))
    if found is None or not word or not held or set(found) & set(held):
        return
    typed = [word] if not found else []
    plan.differences.append(
        {
            "field": "target",
            "stored": list(dict.fromkeys(held)),
            "yours": found,
            **({"yours_names": typed} if typed else {}),
        }
    )


def _differences(ctx, plan, analysis):
    """Where the stored analysis is filled otherwise than the operators and place of the campaign say."""
    for role, option in (("operators", "operators"), ("an_place", "place")):
        wanted = ctx.options.get(option)
        if not wanted:
            continue
        held = [i for value in _stored_values(ctx, analysis, role) for i in refs(value)]
        yours = [str(i) for i in (wanted if isinstance(wanted, list) else [wanted])]
        if held and set(held) != set(yours):
            plan.differences.append(
                {"field": option, "stored": sorted(held), "yours": sorted(yours)}
            )


def _with_parents(ctx, ops):
    """*ops* with a blank parent ``tile`` op before the first child of every nested card whose parent tile the row neither writes nor finds stored.

    A tile of a nodegroup with a parent nodegroup hangs under a tile of that
    parent on the same resource: one the row writes (the writer saves parents
    first), else the stored one, else the blank one this adds (Arches'
    ``Tile.get_blank_tile_from_nodegroup_id`` shape: every node ``None``).
    """

    def group_of(op):
        try:
            return op_group(ctx, op)
        except ValueError:
            return None

    written = {
        (op.resource, group_of(op)) for op in ops if op.kind == "tile" and op.values
    }
    out = []
    for op in ops:
        if op.kind == "tile" and op.values:
            chain, group = [], ctx.parents.get(group_of(op))
            while group:
                chain.append(group)
                group = ctx.parents.get(group)
            for parent in reversed(chain):
                key = (op.resource, parent)
                if key in written or ctx.tiles.get(op.resource, {}).get(parent):
                    continue
                written.add(key)
                out.append(Op("tile", op.model, "parent", op.resource, group=parent))
        out.append(op)
    return out


_DIFFERENCE_ROLES = {
    "date": "start",
    "date_end": "end",
    "operators": "operators",
    "place": "an_place",
    "target": "component_observed",
}


def _readable_differences(ctx, differences):
    """*differences* limited to the fields whose nodegroup the user may read: a difference shows a stored value."""
    return [
        d
        for d in differences
        if str(ctx.nodes[_DIFFERENCE_ROLES[d["field"]]].nodegroup_id) in ctx.readable
    ]


def plan_row(ctx, row):
    """The ``RowPlan`` of *row*; reads nothing.

    Rows are planned in order on one context: the first row of a Component
    group or of a spot plans what the later ones share. A blocked row has no
    ops and leaves the context as it found it. A row already written, undone
    or kept has nothing left to do.
    """
    if row.state in SETTLED_STATES:
        return RowPlan(
            str(row.id),
            "nothing",
            analysis_id=str(row.analysis_id) if row.analysis_id else None,
        )
    existing = bool(row.analysis_id)
    blockers = _blockers(ctx, row, existing)
    draft = _Draft(ctx, row)
    if not blockers:
        (_build_existing if existing else _build_new)(ctx, draft)
        draft.plan.ops = _with_parents(ctx, draft.plan.ops)
        draft.plan.differences = _readable_differences(ctx, draft.plan.differences)
        blockers = _refused(ctx, draft.plan.ops)
    if blockers:
        return RowPlan(
            str(row.id),
            "blocked",
            blockers=list(dict.fromkeys(blockers)),
            analysis_id=draft.plan.analysis_id,
            zone_state="to_check" if BLOCK_POSITION_UNCHECKED in blockers else "",
            positions=(
                len(_frames(row)) if BLOCK_POSITION_UNCHECKED in blockers else 0
            ),
        )
    draft.commit()
    return draft.plan


def _close_spots(ctx):
    """The pairs of rows on one image whose points are closer than ``CLOSE_SPOTS`` of its width and share no spot."""
    cells = defaultdict(list)
    for row in ctx.rows:
        for position in _frames(row):
            try:
                width = float(position["width"])
                x, y = float(position["x"]), float(position["y"])
                if position["shape"] == "rect":
                    x, y = x + float(position["w"]) / 2, y + float(position["h"]) / 2
                image = geometry.service_of(position["image"])
            except (KeyError, TypeError, ValueError):
                continue
            if width <= 0:
                continue
            point = (x / width, y / width)
            spot = spot_key(row)
            cells[
                (image, int(point[0] // CLOSE_SPOTS), int(point[1] // CLOSE_SPOTS))
            ].append((row, point, spot))
    order = {id(row): n for n, row in enumerate(ctx.rows)}
    found = []
    for (image, cx, cy), members in cells.items():
        for row, point, spot in members:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for other, there, other_spot in cells.get(
                        (image, cx + dx, cy + dy), ()
                    ):
                        if order[id(other)] <= order[id(row)]:
                            continue
                        near = (
                            (point[0] - there[0]) ** 2 + (point[1] - there[1]) ** 2
                        ) ** 0.5 < CLOSE_SPOTS
                        if near and not (spot and spot == other_spot):
                            found.append((order[id(row)], order[id(other)], row, other))
    found = sorted({pair[:2]: pair for pair in found}.values(), key=lambda p: p[:2])
    return [
        {"code": WARN_SPOTS_CLOSE, "rows": [str(a.id), str(b.id)]}
        for _, _, a, b in found[:MAX_CLOSE_PAIRS]
    ]


def _shared_names(plans, language):
    """The pairs ``{"code": "names_shared", "name", "rows"}`` for each name that two rows or more creating an Analysis share, compared in *language*."""
    by_name = defaultdict(list)
    for found in plans:
        if found.name is not None:
            text = (
                found.name.get(language) or found.name[settings.LANGUAGE_CODE]
            ).strip()
            by_name[text].append(found.row_id)
    return [
        {"code": WARN_NAMES_SHARED, "name": text, "rows": ids}
        for text, ids in by_name.items()
        if len(ids) > 1
    ][:MAX_SHARED_NAMES]


def plan_run(run, frames=None):
    """The ``RunPlan`` of *run*: every row planned in order, the counts and the run-level warnings."""
    ctx = context(run, frames)
    plans = [plan_row(ctx, row) for row in ctx.rows]
    counts = {"create": 0, "complete": 0, "nothing": 0, "blocked": 0}
    counts.update(
        components=0,
        samples=0,
        zones=0,
        zones_estimated=0,
        zones_unchecked=0,
        zones_to_check=0,
        manifests=0,
        images=0,
        photos=0,
    )
    for found in plans:
        counts[found.action] += 1
        for op in found.ops:
            if op.kind == "resource" and op.model in ("component", "sample"):
                counts[f"{op.model}s"] += 1
        counts["manifests"] += bool(found.images)
        counts["images"] += found.images
        if found.zone_state in ("placed", "estimated", "unchecked"):
            counts["zones"] += found.positions
        if found.zone_state == "estimated":
            counts["zones_estimated"] += found.positions
        if found.zone_state == "unchecked":
            counts["zones_unchecked"] += found.positions
        if found.zone_state == "to_check":
            counts["zones_to_check"] += found.positions
    counts["written"] = sum(1 for row in ctx.rows if row.state == "written")
    result = RunPlan(plans, counts, [])
    attached = MeasurementItem.objects.filter(run=run, row__isnull=False).exclude(
        row_id__in=blocked_ids(result)
    )
    counts["files"] = attached.exclude(nature="image").count()
    counts["photos"] = attached.filter(nature="image", row__kind="point").count()
    result.warnings = _close_spots(ctx) + _shared_names(plans, run.language)
    return result
