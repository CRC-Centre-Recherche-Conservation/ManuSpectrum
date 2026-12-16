"""What a campaign writes into, and the choices that name it.

A technique word of the table stands for one item of the technique list, a lab
word for one Component of the Document: neither is guessed. ``to_decide`` asks
for each choice the options do not answer yet; ``validate`` drops every option
that names something the person may not use. The lists are found through the
reference nodes of the roles (``utils/roles.py``): no list id is written here.
"""

import re
from collections import defaultdict

from django.conf import settings
from django.db.models import Q

from arches.extensions.controlled_lists.models import ListItem, ListItemValue

from manuspectrum.analysis_batches import geometry, placement, settings_store
from manuspectrum.analysis_batches.merge import ToDecide
from manuspectrum.constants.analysis_batches import (
    FIELDS,
    MAX_BULK_ROWS,
    MAX_GROUPS,
    ROW_TYPES,
    TYPED_ONLY_FIELDS,
)
from manuspectrum.constants.xy_presets import (
    MACRO_MICRO_ANCHORS,
    TECHNIQUE_PRESETS,
    XY_PRESETS,
)
from manuspectrum.iiif import language as lang
from manuspectrum.iiif.facts import names_of
from manuspectrum.measurement_files import catalogue, matching
from manuspectrum.measurement_files.catalogue import fold
from manuspectrum.measurement_files.decisions import FAMILIES, MACRO_MICRO
from manuspectrum.utils.public_visibility import readable_nodegroup_ids
from manuspectrum.utils.role_links import graph_id_of
from manuspectrum.utils.roles import ROLES
from manuspectrum.utils.uuids import as_uuid
from manuspectrum.views.summary_service import GraphIndex

CANDIDATES_SHOWN = 20
FIELD_ROLES = {
    "project": "analysis_by_project",
    "operators": "operators",
    "place": "an_place",
    "instrument": "instrument",
    "sample": "sample_used",
}
VALIDATED = (
    "operators",
    "place",
    "instruments",
    "techniques",
    "components",
    "pairs",
    "groups",
    "splits",
)
ANCHOR_MAX = 200
"""The longest anchor a grouping or a separation may name."""
MAX_PART_CLAIMS = 60


def _anchor_list(value):
    """The distinct anchor texts (``ANCHOR_MAX`` characters at most) of *value*, in order; empty when it is no list."""
    if not isinstance(value, list):
        return []
    return list(
        dict.fromkeys(
            a for a in value if isinstance(a, str) and 0 < len(a) <= ANCHOR_MAX
        )
    )


def _part(entry):
    """*entry* as a part of a hand group, ``{"row", "anchors", "claims"}``, or ``None`` when it is malformed.

    A claim is ``{"field", "value", "raw"}`` (and ``"rule"`` for a position
    still to check) of a field of ``FIELDS`` or ``TYPED_ONLY_FIELDS``; its
    value comes from a validated cell.
    """
    if not (isinstance(entry, dict) and isinstance(entry.get("row"), str)):
        return None
    anchors = _anchor_list(entry.get("anchors"))
    claims = []
    for claim in entry.get("claims") if isinstance(entry.get("claims"), list) else ():
        if isinstance(claim, dict) and claim.get("field") in (
            *FIELDS,
            *TYPED_ONLY_FIELDS,
        ):
            raw = claim.get("raw")
            held = {
                "field": claim["field"],
                "value": claim.get("value"),
                "raw": raw if isinstance(raw, str) else "",
            }
            if claim.get("rule") == placement.CHECK_RULE:
                held["rule"] = placement.CHECK_RULE
            claims.append(held)
    if not anchors or len(entry["row"]) > ANCHOR_MAX:
        return None
    return {"row": entry["row"], "anchors": anchors, "claims": claims[:MAX_PART_CLAIMS]}


def anchor_sets(value, least, nested=True):
    """*value* as a list of ``{"anchors": [...]}`` of the well-formed entries, at most ``MAX_GROUPS``, each with at least *least* distinct anchor texts (``ANCHOR_MAX`` characters at most).

    An entry may also hold ``head`` (the anchors of the row that heads a hand
    group, among its anchors), ``parts`` (what the other rows held, see
    ``rows.hand_part``) and ``positions_gathered`` (the join brought positions
    from the other rows); each is kept only when well-formed. A hand group
    also holds the entries it replaced (``replaced``, one level: *nested*
    false reads none).
    """
    found = []
    for entry in value if isinstance(value, (list, tuple)) else ():
        anchors = _anchor_list(entry.get("anchors")) if isinstance(entry, dict) else []
        if len(anchors) < least:
            continue
        kept = {"anchors": anchors}
        head = [a for a in _anchor_list(entry.get("head")) if a in anchors]
        if head:
            kept["head"] = head
        parts = [
            p
            for p in (
                _part(x)
                for x in (
                    entry.get("parts") if isinstance(entry.get("parts"), list) else ()
                )[:MAX_BULK_ROWS]
            )
            if p
        ]
        if parts:
            kept["parts"] = parts
        if entry.get("positions_gathered") is True:
            kept["positions_gathered"] = True
        replaced = anchor_sets(entry.get("replaced"), least, False) if nested else []
        if replaced:
            kept["replaced"] = replaced
        found.append(kept)
    return found[:MAX_GROUPS]


def held_anchor_sets(value, least, held):
    """``anchor_sets(value, least)`` with the anchors outside *held* dropped, and the entries left under *least* anchors dropped."""
    found = []
    for entry in anchor_sets(value, least):
        anchors = [a for a in entry["anchors"] if a in held]
        if len(anchors) < least:
            continue
        kept = {**entry, "anchors": anchors}
        if head := [a for a in entry.get("head", ()) if a in anchors]:
            kept["head"] = head
        else:
            kept.pop("head", None)
        found.append(kept)
    return found


def row_type(kind, cells):
    """The analysis type of a row of *kind* with *cells*: the one a person typed, else what the reading gives.

    ``point`` for a point row, ``macro_micro`` for an imaging row whose
    technique is of the macro/micro family, else ``chemical_imaging``.
    """
    typed = (cells.get("type") or {}).get("value")
    if typed in ROW_TYPES:
        return typed
    if kind != "imaging":
        return "point"
    technique = (cells.get("technique") or {}).get("value")
    return (
        "macro_micro"
        if isinstance(technique, str) and technique_family(technique) == MACRO_MICRO
        else "chemical_imaging"
    )


def word(value):
    """The first word of a ``word`` cell value (a text or a list of texts), stripped; ``""`` when none."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return value.strip() if isinstance(value, str) else ""


def _value(cells, field):
    return (cells.get(field) or {}).get("value")


def folio_text_key(folio, text):
    """``"<folio or ->|<folded text>"``: the key of a Component group or of a spot."""
    return f"{folio or '-'}|{fold(text)}"


def component_key(folio, cell):
    """``"<folio or ->|<folded word>"``: the group of rows that target one Component.

    ``None`` without a word (the row then targets the Document). A list of
    words uses the first.
    """
    text = word(cell)
    return folio_text_key(folio, text) if text else None


def group_of(cells, analysis_id=None):
    """The Component group key of a row to create from its *cells*; ``None`` for a row on a stored Analysis or without a word.

    The one rule behind the ``component`` notice, the decision and the row.
    """
    if analysis_id:
        return None
    return component_key(_value(cells, "folio"), _value(cells, "word"))


def _reached(role):
    """The graph ids the reference node of *role* may point at, in configuration order."""
    slug, alias = ROLES[role]
    index = GraphIndex.for_slug(slug)
    return list(index.targets.get(alias, ())) if index else []


def field_graphs():
    """``{field: {"graphids": [uuid]}}``: the models each picker of the campaign may offer.

    Read off the configuration of the nodes the writer fills (``GraphIndex``).
    ``component`` is the models of the Analysis's observed-target node other
    than the Document's own.
    """
    found = {field: {"graphids": _reached(role)} for field, role in FIELD_ROLES.items()}
    document = graph_id_of("document")
    found["component"] = {
        "graphids": [g for g in _reached("component_observed") if g != document]
    }
    return found


def _offered(field):
    """The graph ids the picker of *field* offers: the models its node allows."""
    return {str(g) for g in _reached(FIELD_ROLES[field])}


def _list_id(role):
    """The controlled list the reference node of *role* points to, or ``None``."""
    slug, alias = ROLES[role]
    index = GraphIndex.for_slug(slug)
    return index.lists.get(alias) if index else None


def items_of(role):
    """``{item id: {language: label}}`` of the list of *role*, one label per language of ``settings.LANGUAGES``, in label order.

    A language without a preferred label takes another one's.
    """
    list_id = _list_id(role)
    if list_id is None:
        return {}
    labels = defaultdict(dict)
    for item, language, value in ListItem.objects.filter(
        Q(list_item_values__valuetype_id="prefLabel")
        | Q(list_item_values__isnull=True),
        list_id=list_id,
    ).values_list("id", "list_item_values__language_id", "list_item_values__value"):
        texts = labels[str(item)]
        if language:
            texts.setdefault(language, value)
    found = {}
    for item, texts in labels.items():
        spare = next(iter(texts.values()), "")
        found[item] = {code: texts.get(code, spare) for code in lang.languages()}
    return dict(
        sorted(
            found.items(),
            key=lambda pair: (
                (pair[1].get(settings.LANGUAGE_CODE) or "").casefold(),
                pair[0],
            ),
        )
    )


def labelled(items):
    """``[{"id", "labels": {language: label}}]`` of an ``items_of`` mapping, in its order."""
    return [{"id": item, "labels": labels} for item, labels in items.items()]


def macro_micro_items():
    """The ids of the technique items a macro/micro row may stand for: the items of ``MACRO_MICRO_ANCHORS`` and their descendants in the technique list, less the items that have an XY preset."""
    return matching.memoised("macro_micro", _macro_micro_items)


def _macro_micro_items():
    list_id = _list_id("technique")
    if list_id is None:
        return set()
    children, held = defaultdict(list), set()
    for item, parent in ListItem.objects.filter(list_id=list_id).values_list(
        "id", "parent_id"
    ):
        held.add(str(item))
        children[str(parent) if parent else None].append(str(item))
    found, queue = set(), [i for i in MACRO_MICRO_ANCHORS if i in held]
    while queue:
        item = queue.pop()
        if item not in found:
            found.add(item)
            queue.extend(children[item])
    return {i for i in found if i not in TECHNIQUE_PRESETS}


def technique_item(value, options, items):
    """The technique item a technique cell *value* stands for, else ``None``.

    The value is an item of the technique list (*items*, ``items_of``), or a
    family whose item the person chose (``options["techniques"]``).
    """
    if value in items:
        return value
    chosen = (options.get("techniques") or {}).get(value)
    return chosen if chosen in items else None


def technique_family(value):
    """The family a technique cell *value* stands for: itself when it is one, else the family of the item's XY preset, ``MACRO_MICRO`` for an item under the macro and micro anchors, ``None`` without one."""
    if value in FAMILIES:
        return value
    preset = TECHNIQUE_PRESETS.get(value)
    if preset:
        return matching.family_of(preset)
    return MACRO_MICRO if value in macro_micro_items() else None


def _candidates(items, family):
    """The items of *items* whose preset is *family*'s; every item when none is.

    The family ``MACRO_MICRO`` has no preset: its items are those under the
    macro and micro anchors of the technique list (``macro_micro_items``).
    """
    if family == MACRO_MICRO:
        wanted = macro_micro_items()
        return labelled(
            {item: labels for item, labels in items.items() if item in wanted}
        ) or labelled(items)
    wanted = matching.family_of(family)
    chosen = labelled(
        {
            item: labels
            for item, labels in items.items()
            if TECHNIQUE_PRESETS.get(item)
            and matching.family_of(TECHNIQUE_PRESETS[item]) == wanted
        }
    )
    return chosen or labelled(items)


def ordered_techniques(items, language=None):
    """*items* (``{item id: {language: label}}``) with the main techniques first.

    The items whose ``TECHNIQUE_PRESETS`` family has an XY configuration come
    first, grouped by family in the order the families appear in
    ``XY_PRESETS``, each group by label in *language* (default
    ``settings.LANGUAGE_CODE``), compared without case or accents; every
    other item follows, by label. A language
    without labels sorts on the default language.
    """
    language = language or settings.LANGUAGE_CODE
    families = {}
    for preset in XY_PRESETS:
        families.setdefault(matching.family_of(preset), len(families))

    def label(pair):
        texts = pair[1]
        return (
            fold(texts.get(language) or texts.get(settings.LANGUAGE_CODE) or ""),
            pair[0],
        )

    def rank(pair):
        preset = TECHNIQUE_PRESETS.get(pair[0])
        return (
            families.get(matching.family_of(preset), len(families))
            if preset
            else len(families)
        )

    return dict(sorted(items.items(), key=lambda pair: (rank(pair), *label(pair))))


def label_key(text):
    """*text* as technique labels are compared: folded, whitespace collapsed."""
    return " ".join(fold(str(text)).split())


def technique_labels():
    """``{label_key: item id}``: the labels, in either language, of the items of the technique list.

    A label two items share names none.
    """
    found, shared = {}, set()
    for item, labels in items_of("technique").items():
        for key in {label_key(text) for text in labels.values() if text}:
            if key in found and found[key] != item:
                shared.add(key)
            found[key] = item
    return {key: item for key, item in found.items() if key not in shared}


def imaging_techniques():
    """``{letters and digits of a label, folded: item id}``: the techniques of the list that stand for an imaging acquisition.

    An item is imaging when it has no XY configuration (a point technique has
    one): its family is ``None`` or ``MACRO_MICRO``. Its labels are its
    preferred and alternate labels in every language (``MA-XRF``, ``MSI``). A
    label two items share names none.
    """
    imaging = {
        item
        for item in items_of("technique")
        if technique_family(item) in (None, MACRO_MICRO)
    }
    labels = defaultdict(set)
    for item, text in ListItemValue.objects.filter(
        list_item_id__in=imaging, valuetype_id__in=("prefLabel", "altLabel")
    ).values_list("list_item_id", "value"):
        labels[str(item)].add(text)
    found, shared = {}, set()
    for item, texts in labels.items():
        for key in {re.sub(r"\W+", "", fold(text)) for text in texts if text}:
            if not key:
                continue
            if key in found and found[key] != item:
                shared.add(key)
            found[key] = item
    return {key: item for key, item in found.items() if key not in shared}


def technique_items(language=None):
    """``[{"id", "labels", "family"}]``: every item of the technique list in ``ordered_techniques`` order; ``family`` is the family of its XY preset, ``None`` without one."""
    return [
        {**entry, "family": technique_family(entry["id"])}
        for entry in labelled(ordered_techniques(items_of("technique"), language))
    ]


def technique_candidates(family, language=None):
    """``[{"id", "labels": {language: label}}]``: the technique items a family may stand for, in ``ordered_techniques`` order.

    The items of the technique list whose ``TECHNIQUE_PRESETS`` family is the
    family; every item of the list when none is.
    """
    return _candidates(ordered_techniques(items_of("technique"), language), family)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _component_choice(entry, types):
    """Whether *entry* is a component choice of a usable shape."""
    if not isinstance(entry, dict):
        return False
    action = entry.get("action")
    if action == "document":
        return True
    if action == "existing":
        return _text(entry.get("component"))
    if action == "create":
        name = entry.get("name")
        return (
            isinstance(name, dict)
            and all(_text(name.get(code)) for code in lang.languages())
            and entry.get("type") in types
        )
    return False


def component_parts(names, language):
    """``[(component id, {folded first part of each of its names}, name in *language*)]`` of *names* (``{id: language map}``)."""
    return [
        (
            component,
            {
                fold(text.split(" - ")[0])
                for texts in found.values()
                for text in texts
                if text
            },
            lang.text_in(found, language),
        )
        for component, found in names.items()
    ]


def _component_parts(document_id, user, language):
    """``component_parts`` of the Document's Components."""
    ids = catalogue.document_components(document_id)
    if not ids:
        return []
    return component_parts(names_of(ids, readable_nodegroup_ids(user)), language)


def component_proposals(parts, folio, word, zones):
    """The Components among *parts* that may be the one *word* names.

    A name matches when it holds the word or the word holds its first part. The
    reason is ``zone`` when an annotation export also holds a zone of that word
    on that page, else ``name``.
    """
    wanted = fold(word)
    confirmed = any(
        fold(z.get("label") or "") == wanted and (z.get("folio") or None) == folio
        for z in zones
    )
    found = [
        {
            "component": component,
            "reason": "zone" if confirmed else "name",
            "name": name,
        }
        for component, names, name in parts
        if any(p and (wanted in p or p in wanted) for p in names)
    ]
    return sorted(found, key=lambda p: p["component"])


def named_zone(zones, folio, cell):
    """The first export zone of *zones* with a position that names the word of *cell* on the page *folio*, else ``None``."""
    wanted = fold(word(cell))
    return next(
        (
            z
            for z in zones
            if wanted
            and z.get("position")
            and fold(z.get("label") or "") == wanted
            and (z.get("folio") or None) == folio
        ),
        None,
    )


def zone_key(zone):
    """The key of an export's component zone: the group key of the rows it names (``component_key``), so a zone and its rows share one key."""
    return folio_text_key(zone.get("folio") or None, word(zone.get("label")))


def confirmed_position(options, zone):
    """Whether the person checked *zone* on the image: ``options["confirmed_zones"]`` (``{key: position}``) holds its key with the position it has now."""
    held = (options.get("confirmed_zones") or {}).get(zone_key(zone))
    return held is not None and held == zone.get("position")


def _inside_zone(positions, zones):
    """The smallest component zone of *zones* that holds one of *positions*, else ``None``."""
    held = [z for p in positions if (z := geometry.containing_zone(p, zones))]
    return min(held, key=geometry.zone_area, default=None)


def _inside_proposals(parts, positions, zones):
    """The Components that the zone holding one of *positions* names, as ``component_proposals`` lists them."""
    zone = _inside_zone(positions, zones)
    if zone is None or not zone.get("label"):
        return []
    return component_proposals(parts, zone.get("folio"), zone["label"], [zone])


def to_decide(cells_of_rows, options, user, keys=None, document_id=None, language="en"):
    """The ``technique`` and ``component`` notices the rows still need.

    *cells_of_rows* are the cells of the rows to create (``{field: cell}``),
    *keys* their row keys in the same order. One ``technique`` per family used
    with no usable choice in ``options["techniques"]``; one ``component`` per
    group key (``component_key``) with no usable choice in
    ``options["components"]``. A remembered technique is proposed in the
    notice, never applied. With *document_id*, the Components of the Document
    whose name fits the word are proposed, each with its name in *language*.
    """
    chosen = options.get("techniques") or {}
    components = options.get("components") or {}
    zones = options.get("component_zones") or ()
    families, groups = {}, {}
    for position, cells in enumerate(cells_of_rows):
        family = _value(cells, "technique")
        if isinstance(family, str) and family in FAMILIES:
            families.setdefault(family, position)
        folio = _value(cells, "folio")
        key = group_of(cells)
        if key is not None:
            group = groups.setdefault(
                key,
                {
                    "folio": folio,
                    "word": word(_value(cells, "word")),
                    "rows": [],
                    "positions": [],
                },
            )
            where = _value(cells, "position")
            group["positions"].extend(placement.frames_of(where))
            if keys is not None:
                group["rows"].append(keys[position])
    decide = []
    items = ordered_techniques(items_of("technique"), language) if families else {}
    remembered = settings_store.load(user, "technique") if families else {}
    types = items_of("comp_type") if groups else {}
    parts = (
        _component_parts(document_id, user, language) if document_id and groups else []
    )
    for family in families:
        if chosen.get(family) in items:
            continue
        previous = remembered.get(family)
        decide.append(
            ToDecide(
                "technique",
                family,
                (),
                {
                    "candidates": _candidates(items, family)[:CANDIDATES_SHOWN],
                    "remembered": previous if previous in items else None,
                },
            )
        )
    for key, group in groups.items():
        if _component_choice(components.get(key), types):
            continue
        proposals = component_proposals(parts, group["folio"], group["word"], zones)
        inside = _inside_proposals(parts, group["positions"], zones)
        named = {p["component"] for p in inside}
        proposals = inside + [p for p in proposals if p["component"] not in named]
        decide.append(
            ToDecide(
                "component",
                key,
                tuple(group["rows"]),
                {
                    "folio": group["folio"],
                    "word": group["word"],
                    "proposals": proposals,
                },
            )
        )
    return decide


def _canonical(value):
    """The canonical text of the UUID *value* names, else ``None``."""
    found = as_uuid(value)
    return None if found is None else str(found)


def _readable(user, ids, graph_ids):
    """The ids among *ids* of a resource of one of the models *graph_ids* (as ``field_graphs`` lists them) that *user* reads."""
    wanted = [i for i in dict.fromkeys(_canonical(i) for i in ids) if i]
    if not wanted:
        return set()
    return {
        pk
        for pk, row in catalogue.readable_rows(user, wanted).items()
        if str(row.graph_id) in graph_ids
    }


def usable_instruments(user, instruments):
    """*instruments* (``{family: id}``) without the entries that are no readable Instrument."""
    if not isinstance(instruments, dict):
        return {}
    usable = _readable(user, instruments.values(), _offered("instrument"))
    return {
        family: _canonical(found)
        for family, found in instruments.items()
        if family in FAMILIES and _canonical(found) in usable
    }


def validate(run, pending_pairs=()):
    """The options of *run* with every unusable value dropped.

    Dropped: an operator that is not a Person or a Group the user reads, a place
    that is not a readable Place (``None``), an instrument that is not a
    readable Instrument, a component choice naming a Component of another
    Document, a technique that is not an item of the technique list, a pair
    naming no pending pair (*pending_pairs* and the pairs the last build
    listed). Keys the options lack stay absent.
    """
    options = dict(run.options)
    user = run.user
    if "operators" in options:
        usable = _readable(user, options["operators"] or (), _offered("operators"))
        options["operators"] = [
            i for i in options["operators"] if _canonical(i) in usable
        ]
    if options.get("place"):
        place = _canonical(options["place"])
        if place not in _readable(user, [place], _offered("place")):
            options["place"] = None
    if "instruments" in options:
        options["instruments"] = usable_instruments(user, options["instruments"])
    if "techniques" in options:
        items = items_of("technique")
        options["techniques"] = {
            family: item
            for family, item in (options["techniques"] or {}).items()
            if item in items
        }
    if "components" in options:
        stored = {str(i) for i in catalogue.document_components(run.document_id)}
        types = items_of("comp_type")
        options["components"] = {
            key: entry
            for key, entry in (options["components"] or {}).items()
            if _component_choice(entry, types)
            and (entry["action"] != "existing" or entry["component"] in stored)
        }
    for field, least in (("groups", 2), ("splits", 1)):
        if field in options:
            options[field] = anchor_sets(options[field], least)
    if "pairs" in options:
        known = set(pending_pairs) | {
            d["key"]
            for d in options.get("to_decide", ())
            if d.get("kind") == "ambiguous_pair"
        }
        options["pairs"] = {
            key: entry
            for key, entry in (options["pairs"] or {}).items()
            if key in known
        }
    return options
