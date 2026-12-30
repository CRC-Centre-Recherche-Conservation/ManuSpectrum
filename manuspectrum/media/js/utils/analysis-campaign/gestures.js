import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";
import { cellText, rowCode, typedOf } from "./cells";
import { pagesOfRow, positionCount, positionsOf, stateOf } from "./image-list";
import {
    hitSpot,
    parseCoordinates,
    imagesOf,
    movedFrame,
    onlyFrame,
    pixelOf,
    positionOf,
    rectOf,
    withFrame,
    withoutFrame,
} from "./place";

const FIXED_STATES = new Set(["written", "kept", "undone"]);
/** The distance, on screen, within which a click on a placed point is the same place. */
export const SCREEN_TOLERANCE = 10;
/** The gestures the step can take back. */
export const UNDO_LIMIT = 50;

/** The two placement modes of the step: one position per measurement, or every gesture adds one. */
export const SINGLE = "single";
export const MULTIPLE = "multiple";

const NONE = { shape: "none" };
const FIELDS = ["position", "point", "folio"];

const cellOf = (row, field) => (row && row.cells && row.cells[field]) || null;
const textOf = (value) => (typeof value === "string" ? value.trim() : "");

/** Whether a row can take a position: not stored with a zone, not written. */
export const placeable = (row) =>
    Boolean(row) && stateOf(row) !== "stored" && !FIXED_STATES.has(row.state);

/**
 * The distance of *screen* pixels at map zoom *mapZoom*, in pixels of the
 * served image (leaflet-iiif lays one image pixel per `2^(zoom - mapZoom)`
 * screen pixels).
 */
export const toleranceOf = (frame, mapZoom, screen = SCREEN_TOLERANCE) =>
    screen * 2 ** (frame.zoom - mapZoom);

/** The tile layer of the canvas whose image service is *canvas*, `null` when the map holds none. */
export const findLayer = (map, canvas) => {
    if (!map || typeof map.eachLayer !== "function" || !canvas) return null;
    const url = `${canvas}/info.json`;
    let found = null;
    map.eachLayer((layer) => {
        if (layer && layer._infoUrl === url) found = layer;
    });
    return found;
};

/** `onEachFeature` of the viewer's read-only zones: they let the click through to the map. */
export const readOnlyZone = (feature, layer) => {
    if (layer && layer.options) layer.options.interactive = false;
};

const item = (row, page, fields) => {
    const folio = cellOf(row, "folio");
    const typedFolio = !folio || folio.value === null || folio.value === "";
    const onePage = imagesOf(fields.position).length < 2;
    return {
        row: row.id,
        ...fields,
        ...(typedFolio && onePage && page && page.folio && !("folio" in fields)
            ? { folio: page.folio }
            : {}),
    };
};

const refused = (refusal) => ({ refusal });

/** The pages of *pages* a row sits on (`pagesOfRow`), in the order of the row's own frames. */
const homesOf = (row, pages) =>
    pagesOfRow(row)
        .map((canvas) => (pages || []).find((page) => page.canvas === canvas))
        .filter(Boolean);

/**
 * The refusal common to every gesture on *row* in *frame* with *page* shown,
 * or `null`. A row whose page has no image service is never placed; a row
 * that sits on a page is placed or moved only on that page, unless the gesture
 * *adds* a position or moves one of several (mode « multiple »), which is
 * made on any page.
 */
const checked = (row, frame, page, pages, adds = false) => {
    if (!row) return refused("no_row");
    if (!placeable(row)) return refused("not_placeable");
    if (!frame) return refused("not_ready");
    if (adds) return null;
    const homes = homesOf(row, pages);
    const here = homes.find((home) => page && home.canvas === page.canvas);
    const home = here || homes[0];
    if (home && !home.placeable) {
        return { refusal: "no_image", reason: home.reason || null };
    }
    if (home && page && !here) {
        return refused(stateOf(row) === "placed" ? "elsewhere" : "other_page");
    }
    return null;
};

/**
 * The points of the other rows of *page*, as `hitSpot` reads them, each named
 * `{row, index}` (the row and the 0-based place of the position in it): the placed
 * rows' positions and the zone centre of a stored Analysis of the run
 * (`stored_position`, a target only when its zone is drawn on that page's own
 * image), each on the image the page shows.
 */
const spotsOf = (rows, current, page, frame) =>
    (rows || [])
        .filter(
            (other) =>
                other.id !== current &&
                page &&
                pagesOfRow(other).includes(page.canvas) &&
                (stateOf(other) === "placed" ||
                    (stateOf(other) === "stored" && other.page_by === "image")),
        )
        .flatMap((other) =>
            stateOf(other) === "stored"
                ? [{ row: other.id, index: 0, position: other.stored_position }]
                : positionsOf(other)
                      .filter((one) => one.canvas === page.canvas)
                      .map((one) => ({
                          row: other.id,
                          index: one.index,
                          position: one.position,
                      })),
        )
        .filter(({ position }) => position && typeof position === "object")
        .map(({ row, index, position }) => ({
            id: { row, index },
            position: { ...position, image: frame.image },
        }));

const nameOf = (target) =>
    textOf(cellOf(target, "point") && cellOf(target, "point").value) ||
    textOf(rowCode(target));

const sameSpot = ({ row, target, index, page }) => {
    const name = nameOf(target);
    if (!name) return refused("no_name");
    const own = textOf(
        cellOf(target, "point") && cellOf(target, "point").value,
    );
    const stored = stateOf(target) === "stored";
    const folio = cellOf(target, "folio") && cellOf(target, "folio").value;
    return {
        kind: "same",
        target: target.id,
        name,
        items: [
            item(row, page, {
                position: stored
                    ? target.stored_position
                    : positionsOf(target)[index].position,
                point: name,
                ...(typeof folio === "string" && folio ? { folio } : {}),
            }),
            ...(own || stored ? [] : [{ row: target.id, point: name }]),
        ],
    };
};

/**
 * Whether a point drawn on the page, `{resourceId, nodeId, latlng}`, is the
 * zone of an Analysis (*zoneNode*, the node `GET pages` names) that is not an
 * Analysis of the run (*rows*' `analysis_id`) and lies within *tolerance*
 * pixels of *latlng*. A point of another node (a Sample, a Component, an
 * Interpretation) is not one; without *zoneNode* nothing can be told.
 */
export const foreignPoint = ({
    features,
    rows,
    latlng,
    frame,
    tolerance,
    zoneNode,
}) => {
    if (!zoneNode || !Array.isArray(features) || !features.length || !latlng) {
        return false;
    }
    const own = new Set(
        (rows || []).map((other) => other.analysis_id).filter(Boolean),
    );
    const unit = 2 ** frame.zoom;
    return features.some(
        (feature) =>
            feature.nodeId === zoneNode &&
            feature.resourceId &&
            !own.has(feature.resourceId) &&
            feature.latlng &&
            Math.hypot(
                feature.latlng.lat - latlng.lat,
                feature.latlng.lng - latlng.lng,
            ) *
                unit <=
                tolerance,
    );
};

const positionValue = (row) => cellOf(row, "position")?.value;

/** *mode*, raised to « multiple » for a row that already holds two or more positions: a single click never replaces them. */
export const modeOf = (row, mode) =>
    positionCount(row) >= 2 ? MULTIPLE : mode;

/**
 * The result of a position made on *row* by a gesture. In mode « single » the
 * position replaces the row's; in mode « multiple » it is added last, or, when
 * *moving* names one of the row's positions (0-based), takes its place.
 * `{kind, items, action: "set"|"add"|"move", index, count}`: `index` is the
 * position concerned (0-based), `count` how many the row holds afterwards.
 */
const placed = ({ kind, row, page, position, mode, moving }) => {
    const held = positionCount(row);
    if (mode !== MULTIPLE) {
        return {
            kind,
            action: "set",
            index: 0,
            count: 1,
            items: [item(row, page, { position })],
        };
    }
    const moves = Number.isInteger(moving) && moving >= 0 && moving < held;
    return {
        kind,
        action: moves ? "move" : "add",
        index: moves ? moving : held,
        count: moves ? held : held + 1,
        items: [
            item(row, page, {
                position: moves
                    ? movedFrame(positionValue(row), moving, position)
                    : withFrame(positionValue(row), position),
            }),
        ],
    };
};

/** « check_first »: a position from an export still to check is validated or moved before another is added. */
const unchecked = (row, mode, moving) =>
    mode === MULTIPLE && moving === null && stateOf(row) === "to_check";

/** The index of the row's own point within *tolerance* of *where* on *page*, `null` when none. */
const ownHit = (row, page, frame, where, tolerance) => {
    const spots = positionsOf(row)
        .filter((one) => page && one.canvas === page.canvas)
        .map((one) => ({
            id: one.index,
            position: { ...one.position, image: frame.image },
        }));
    return hitSpot(spots, where, tolerance);
};

/**
 * What a click on the page does for *row*: places a point at the clicked
 * pixel, or, when the click lands within the tolerance of a point another row
 * of the run already holds, declares the same measurement point (both rows get
 * the target's point name, else its code; the row takes its position and its
 * folio; a stored Analysis of the run is a target too, and is left as it is).
 * A click within the tolerance of the zone point of an Analysis that is not a
 * row of the run is refused (`other_analysis`). The result is `{kind:
 * "point"|"same", items, …}` for `POST placements`, or `{refusal}` (`no_row`,
 * `not_placeable`, `already_none`, `not_ready`, `no_image`, `elsewhere`, `other_page`,
 * `outside`, `no_name`, `other_analysis`, `check_first`). In mode
 * « multiple » (*mode*) the click ADDS a position to *row* on any page, or, with
 * *moving* (0-based) set, replaces that one; a click within the tolerance of the
 * row's own point on the page selects it (`{kind: "select", index}`), and
 * another row's point is no « same measurement point ». `latlng` is the clicked
 * Leaflet position, `zoom` the map's, `pages` the Document's pages, `features`
 * the points the viewer draws and `zoneNode` the node of an Analysis's zone.
 */
export const pointGesture = ({
    rows,
    row,
    page,
    pages,
    frame,
    latlng,
    zoom,
    features,
    zoneNode,
    mode: asked = SINGLE,
    moving = null,
}) => {
    const mode = modeOf(row, asked);
    const multiple = mode === MULTIPLE;
    const refusal = checked(row, frame, page, pages, multiple);
    if (refusal) return refusal;
    const pixel = pixelOf(latlng, frame);
    if (!pixel) return refused("outside");
    const where = positionOf(frame, pixel);
    const tolerance = toleranceOf(frame, zoom);
    if (multiple && moving === null) {
        const own = ownHit(row, page, frame, where, tolerance);
        if (own !== null) {
            return { kind: "select", index: own, items: [] };
        }
    }
    if (unchecked(row, mode, moving)) return refused("check_first");
    const hit = multiple
        ? null
        : hitSpot(spotsOf(rows, row.id, page, frame), where, tolerance);
    if (hit !== null) {
        return sameSpot({
            row,
            target: rows.find((other) => other.id === hit.row),
            index: hit.index,
            page,
        });
    }
    if (foreignPoint({ features, rows, latlng, frame, tolerance, zoneNode })) {
        return refused("other_analysis");
    }
    return placed({ kind: "point", row, page, position: where, mode, moving });
};

/**
 * A rectangle dragged between the Leaflet positions *a* and *b*: the zone of
 * *row*, clamped to the image: its position in mode « single », an added (or,
 * with *moving*, replacing) position in mode « multiple ». `{kind: "zone",
 * items, …}` or `{refusal}` (`no_area` for a click, `check_first`).
 */
export const zoneGesture = ({
    row,
    page,
    pages,
    frame,
    a,
    b,
    mode: asked = SINGLE,
    moving = null,
}) => {
    const mode = modeOf(row, asked);
    const refusal = checked(row, frame, page, pages, mode === MULTIPLE);
    if (refusal) return refusal;
    if (unchecked(row, mode, moving)) return refused("check_first");
    const position = rectOf(
        frame,
        pixelOf(a, frame, { clamp: true }),
        pixelOf(b, frame, { clamp: true }),
    );
    if (!position) return refused("no_area");
    return placed({ kind: "zone", row, page, position, mode, moving });
};

/** Position *index* (0-based) of *row* removed: `{kind: "remove", items, index, count}` or `{refusal}`. */
export const removeGesture = ({ row, index }) => {
    if (!row) return refused("no_row");
    if (!placeable(row)) return refused("not_placeable");
    const held = positionCount(row);
    if (!(index >= 0 && index < held)) return refused("no_row");
    const cell = cellOf(row, "position");
    return {
        kind: "remove",
        index,
        count: held - 1,
        ...(held === 1 && cell && cell.source === "annotations"
            ? { exportBack: true }
            : {}),
        items: [
            { row: row.id, position: withoutFrame(positionValue(row), index) },
        ],
    };
};

/** Every position of *row* taken away (`null`: an export position comes back to check, else the row is to place): `{kind: "clear", items, count: 0, removed}` or `{refusal}`. */
export const clearGesture = ({ row }) => {
    if (!row) return refused("no_row");
    if (!placeable(row)) return refused("not_placeable");
    const held = positionCount(row);
    if (!held) return refused("no_row");
    return {
        kind: "clear",
        index: 0,
        count: 0,
        removed: held,
        items: [{ row: row.id, position: null }],
    };
};

/** The row kept to position *index* (0-based) only: `{kind: "keep", items, index, count: 1}` or `{refusal}`. */
export const keepGesture = ({ row, index }) => {
    if (!row) return refused("no_row");
    if (!placeable(row)) return refused("not_placeable");
    const kept = onlyFrame(positionValue(row), index);
    if (!kept) return refused("no_row");
    return {
        kind: "keep",
        index,
        count: 1,
        items: [{ row: row.id, position: kept }],
    };
};

/** « No position »: decided for *row*, which then needs no zone. */
export const noneGesture = ({ row }) => {
    if (!row) return refused("no_row");
    if (!placeable(row)) return refused("not_placeable");
    if (stateOf(row) === "none") return refused("already_none");
    return {
        kind: "none",
        items: [{ row: row.id, position: { ...NONE } }],
    };
};

/** Whether a row waits for its page to be validated. */
const toCheck = (row) => placeable(row) && stateOf(row) === "to_check";

/** The rows of *rows* waiting to be checked whose position is not drawn on their page's own image (`page_by` is not `image`). */
export const foreignRows = (rows) =>
    (rows || []).filter((row) => toCheck(row) && row.page_by !== "image");

/** « No position for the N rows drawn on another image »: *n* is the count of `foreignRows`. */
export const foreignText = (n) =>
    plural(
        n,
        "acImageNoneForeign",
        "No position for the {n} measurement drawn on another image",
        "No position for the {n} measurements drawn on another image",
    );

/** « No position » for every row of *rows* drawn on another image, in one call: `{kind: "none_many", items}` or `{refusal: "nothing_foreign"}`. */
export const noneForeignGesture = ({ rows }) => {
    const found = foreignRows(rows);
    if (!found.length) return refused("nothing_foreign");
    return {
        kind: "none_many",
        items: found.map((row) => ({ row: row.id, position: { ...NONE } })),
    };
};

/** The component zones of *page* nobody checked yet, drawn on the page's own image: a zone of another image is never written, so it is never to check. */
export const zonesToCheck = (zones, page) =>
    page
        ? (zones || []).filter(
              (zone) =>
                  zone.canvas === page.canvas &&
                  zone.by === "image" &&
                  !zone.confirmed,
          )
        : [];

/**
 * « Validate the page »: every row of *rows* whose position is still to check
 * and every component zone of *zones* on *page* not checked yet, confirmed in
 * one call. A position of the export whose image is not the page's own (the
 * server says so: `page_by` is not `image`) is refused, nothing is moved: it
 * has to be placed again on this page (`foreign_image`, naming the rows in
 * `names`). A zone on another image is left out.
 */
export const validateGesture = ({ rows, zones, page }) => {
    const waiting = (rows || []).filter(toCheck);
    const marked = zonesToCheck(zones, page);
    const foreign = foreignRows(waiting);
    if (foreign.length) {
        return {
            refusal: "foreign_image",
            names: foreign.map((row) => rowCode(row) || "—").join(", "),
        };
    }
    const items = waiting.map((row) => ({ row: row.id, confirm: true }));
    if (!items.length && !marked.length) return refused("nothing_to_validate");
    return {
        kind: "validate",
        items,
        ...(marked.length
            ? {
                  zones: Object.fromEntries(
                      marked.map((zone) => [zone.key, true]),
                  ),
              }
            : {}),
    };
};

/**
 * A place typed in pixels of the served image, `x y` (a point) or `x y w h`
 * (a zone), for the keyboard. A place that does not lie within the image is
 * refused, not clamped. `{kind: "point"|"zone", items}` or `{refusal}`
 * (`bad_coordinates`, `outside`).
 */
export const coordinateGesture = ({
    row,
    page,
    pages,
    frame,
    text,
    mode: asked = SINGLE,
    moving = null,
}) => {
    const mode = modeOf(row, asked);
    const refusal = checked(row, frame, page, pages, mode === MULTIPLE);
    if (refusal) return refusal;
    if (unchecked(row, mode, moving)) return refused("check_first");
    const parsed = parseCoordinates(text);
    if (!parsed) return refused("bad_coordinates");
    const { x, y, w, h } = parsed;
    const right = w === undefined ? x : x + w;
    const bottom = h === undefined ? y : y + h;
    if (right > frame.width || bottom > frame.height) {
        return refused("outside");
    }
    const position =
        w === undefined
            ? positionOf(frame, { x, y })
            : rectOf(frame, { x, y }, { x: right, y: bottom });
    return placed({
        kind: w === undefined ? "point" : "zone",
        row,
        page,
        position,
        mode,
        moving,
    });
};

/**
 * The undo entry of a gesture: the items that put *items*' rows back as they
 * were in *rows* (`typedOf`: the typed value, `null` for none, which brings
 * an export position back to be checked), and the ids of those rows. A
 * `confirm` item is undone by taking the typed position away, a checked
 * component zone (*zones*) by unchecking it.
 */
export const snapshot = (rows, items, label, zones) => {
    const byId = new Map((rows || []).map((row) => [row.id, row]));
    const back = items.map((entry) => {
        const row = byId.get(entry.row);
        const out = { row: entry.row };
        const fields = entry.confirm
            ? ["position"]
            : FIELDS.filter((field) => field in entry);
        for (const field of fields) {
            const typed = typedOf(cellOf(row, field), field);
            out[field] = typed.known ? typed.value : null;
        }
        return out;
    });
    return {
        label,
        rows: items.map((entry) => entry.row),
        items: back,
        ...(zones && Object.keys(zones).length
            ? {
                  zones: Object.fromEntries(
                      Object.keys(zones).map((key) => [key, !zones[key]]),
                  ),
              }
            : {}),
    };
};

/** *stack* with *entry* on top, the oldest entries dropped beyond *limit*. */
export const pushUndo = (stack, entry, limit = UNDO_LIMIT) =>
    [...stack, entry].slice(-limit);

/** The entries of *stack* whose rows are all in *present* (a Set of row ids). */
export const dropGone = (stack, present) =>
    stack.filter((entry) => entry.rows.every((id) => present.has(id)));

const SHORTCUTS = {
    p: "point",
    z: "zone",
    n: "none",
    v: "validate",
    m: "mode",
};
const TYPING = new Set(["INPUT", "TEXTAREA", "SELECT"]);
const NOT_TYPED = new Set(["radio", "checkbox"]);

const typing = (target) =>
    (TYPING.has(target.tagName) &&
        !(target.tagName === "INPUT" && NOT_TYPED.has(target.type))) ||
    Boolean(target.isContentEditable);

/** The gesture a key press names (`P`, `Z`, `N`, `V`, `M`), `null` when it is a modified key or typed in a field (a radio or a checkbox is not one). */
export const shortcutOf = (event) => {
    if (!event || event.ctrlKey || event.metaKey || event.altKey) return null;
    const target = event.target || {};
    if (typing(target)) return null;
    return typeof event.key === "string"
        ? SHORTCUTS[event.key.toLowerCase()] || null
        : null;
};

/** The row an arrow, `Home` or `End` key moves to in the list *order*, `null` for another key. */
export const arrowTarget = (order, current, key) => {
    if (!order.length) return null;
    const at = order.indexOf(current);
    if (key === "Home") return order[0];
    if (key === "End") return order[order.length - 1];
    if (key === "ArrowDown")
        return order[at < 0 ? 0 : Math.min(at + 1, order.length - 1)];
    if (key === "ArrowUp") return order[at < 0 ? 0 : Math.max(at - 1, 0)];
    return null;
};

const REFUSALS = {
    no_row: ["acImageNoRow", "Choose a measurement in the list first."],
    not_ready: [
        "acImageNotReady",
        "The image is still loading: try again in a moment.",
    ],
    outside: ["acImageOutside", "That place is outside the image."],
    no_area: ["acImageNoArea", "Drag a rectangle that has an area."],
    already_none: [
        "acImageAlreadyNone",
        "This measurement already has no position.",
    ],
    not_placeable: [
        "acImageNotPlaceable",
        "This measurement cannot be placed: its zone is already recorded or the measurement has been recorded.",
    ],
    elsewhere: [
        "acImageElsewhere",
        "This measurement is already placed on another page: choose it in the list to go back to that page, or turn on « Multiple positions » (M) to add one here.",
    ],
    no_name: [
        "acImageNoName",
        "The measurement at this location has neither a measurement-spot name nor a code that can be shared.",
    ],
    nothing_to_validate: [
        "acImageNothingToValidate",
        "No position on this page is waiting to be checked.",
    ],
    no_image: [
        "acImageNoImage",
        "This page has no image to place the measurement on.",
    ],
    nothing_foreign: [
        "acImageNothingForeign",
        "No position on this page is drawn on another image.",
    ],
    foreign_image: [
        "acImageForeignImage",
        "{names}: drawn on another image than this page's. Place again on this page, then validate.",
    ],
    other_page: [
        "acImageOtherPage",
        "This measurement belongs to another page than the one shown: choose it in the list to go to its page.",
    ],
    other_analysis: [
        "acImageOtherAnalysis",
        "This point belongs to an analysis outside this campaign. To place it again, include the document's existing analyses at the « Data » step.",
    ],
    busy: [
        "acImageBusy",
        "The previous change is still being saved: try again in a moment.",
    ],
    check_first: [
        "acImageCheckFirst",
        "The position from the export is still to check: validate the page (V) or move it before adding another.",
    ],
    bad_coordinates: [
        "acImageBadCoordinates",
        "Type x and y, or x y width height, in pixels of the image.",
    ],
};

const REASONS = {
    no_service: [
        "acImageNoService",
        "This page has no image service: nothing can be placed on it.",
    ],
};

/** The sentence for a refusal code of a gesture (*reason*: the `pages[].reason` of a page; *names*: the rows a `foreign_image` refusal names), `""` for an unknown code. */
export const refusalText = (code, reason, names) => {
    if (
        code === "no_image" &&
        Object.prototype.hasOwnProperty.call(REASONS, reason)
    ) {
        return t(REASONS[reason][0], REASONS[reason][1]);
    }
    if (!Object.prototype.hasOwnProperty.call(REFUSALS, code)) return "";
    return tv(REFUSALS[code][0], REFUSALS[code][1], { names: names || "" });
};

/** The line the live region says after a gesture: what was placed where. */
export const liveText = (result, row, page) => {
    const code = (row && rowCode(row)) || "—";
    const where = (page && page.label) || "";
    if (result.kind === "select") {
        return tv(
            "acImagePositionSelected",
            "Position {k} of {code} selected.",
            { k: result.index + 1, code },
        );
    }
    if (result.kind === "clear") {
        return plural(
            result.removed,
            "acImagePositionsCleared",
            "{code}: {n} position removed.",
            "{code}: {n} positions removed.",
            { code },
        );
    }
    if (result.kind === "remove" && result.exportBack) {
        return tv(
            "acImagePositionRemovedExport",
            "{code}: position {k} removed; the positions of the export come back to check.",
            { code, k: result.index + 1 },
        );
    }
    if (result.kind === "remove") {
        return tv(
            "acImagePositionRemoved",
            "{code}: position {k} removed, {n} left; the next ones are renumbered.",
            { code, k: result.index + 1, n: result.count },
        );
    }
    if (result.kind === "keep") {
        return tv(
            "acImagePositionKept",
            "{code}: position {k} kept, the others removed.",
            { code, k: result.index + 1 },
        );
    }
    if (result.action === "add") {
        return plural(
            result.count,
            "acImagePositionAdded",
            "{code}: position {k} added on {page} ({n} position).",
            "{code}: position {k} added on {page} ({n} positions).",
            { code, k: result.index + 1, page: where },
        );
    }
    if (result.action === "move") {
        return tv(
            "acImagePositionMoved",
            "{code}: position {k} moved to {page}.",
            { code, k: result.index + 1, page: where },
        );
    }
    if (result.kind === "point") {
        return tv("acImagePlacedPoint", "{code} placed on {page}.", {
            code,
            page: where,
        });
    }
    if (result.kind === "zone") {
        return tv("acImagePlacedZone", "{code}: zone placed on {page}.", {
            code,
            page: where,
        });
    }
    if (result.kind === "same") {
        return tv(
            "acImagePlacedSame",
            "{code} placed on the same point as {name}.",
            { code, name: result.name },
        );
    }
    if (result.kind === "none") {
        return tv("acImageNoPosition", "{code}: no position.", { code });
    }
    if (result.kind === "none_many") {
        return plural(
            result.items.length,
            "acImageNoPositionMany",
            "{n} measurement set to no position.",
            "{n} measurements set to no position.",
        );
    }
    const zones = Object.keys(result.zones || {}).length;
    const positions = plural(
        result.items.length,
        "acImageValidated",
        "{n} position validated on {page}.",
        "{n} positions validated on {page}.",
        { page: where },
    );
    return zones
        ? `${positions} ${plural(
              zones,
              "acImageZonesValidated",
              "{n} zone checked.",
              "{n} zones checked.",
          )}`
        : positions;
};

const STATES = {
    to_place: ["acImageStateToPlace", "To place"],
    placed: ["acImageStatePlaced", "Placed"],
    to_check: ["acImageStateToCheck", "To check"],
    none: ["acImageStateNone", "No position"],
    stored: ["acImageStateStored", "Zone stored"],
};

/** The word for a placement state of the list. */
export const stateText = (state) => {
    const entry = Object.prototype.hasOwnProperty.call(STATES, state)
        ? STATES[state]
        : STATES.to_place;
    return t(entry[0], entry[1]);
};

/**
 * The edit and delete buttons beside a row of the list: `{tools, editLabel,
 * deleteLabel}`, `tools` only for a row that holds a position and can be
 * placed (never a written or stored one); the labels name the row's code and
 * say « positions » from two.
 */
const rowTools = (row) => {
    const held = positionCount(row);
    const code = rowCode(row) || "—";
    const many = held >= 2;
    return {
        tools: placeable(row) && held > 0,
        canDelete: cellOf(row, "position")?.source !== "annotations",
        editLabel: many
            ? tv("acImageEditRowMany", "Edit the positions of {code}", { code })
            : tv("acImageEditRow", "Edit the position of {code}", { code }),
        deleteLabel: many
            ? tv("acImageDeleteRowMany", "Delete the positions of {code}", {
                  code,
              })
            : tv("acImageDeleteRow", "Delete the position of {code}", {
                  code,
              }),
    };
};

/**
 * What the list shows of a row: its lab code (« — » without one), the lab
 * hint under it (the component word and the note, as text), its placement
 * state and whether it can be placed.
 */
export const rowLine = (row) => {
    const state = stateOf(row);
    return {
        id: row.id,
        code: rowCode(row) || "—",
        hint: [
            cellText("word", cellOf(row, "word")),
            cellText("note", cellOf(row, "note")),
            state === "to_check" && row.page_by === "folio"
                ? t("acImageDrawnElsewhere", "drawn on another image")
                : "",
        ]
            .filter(Boolean)
            .join(" · "),
        state,
        stateText: stateText(state),
        placeable: placeable(row),
        many: manyText(row),
        ...rowTools(row),
    };
};

/** The title of a group of the list: its page's label, or « Without a page ». */
export const groupLabel = (group) =>
    group.page && group.label
        ? group.label
        : t("acImageWithoutFolio", "No folio");

/** « 3 to place · 1 to check » from the counts of a group, a part left out at zero. */
export const countsText = (counts) =>
    [
        counts.to_place
            ? tv("acImageToPlace", "{n} to place", { n: counts.to_place })
            : "",
        counts.to_check
            ? tv("acImageToCheck", "{n} to check", { n: counts.to_check })
            : "",
    ]
        .filter(Boolean)
        .join(" · ");

/** The sentence beside the mode choice: what the next gesture does. *moving* is the 0-based position being moved, `null` otherwise; *count* the positions the selected row holds. */
export const modeText = (mode, { count = 0, moving = null } = {}) => {
    if (moving !== null && moving !== undefined) {
        return tv(
            "acImageModeMoving",
            "Moving position {k}: click the new place (Esc to cancel).",
            { k: moving + 1 },
        );
    }
    if (mode === MULTIPLE) {
        return tv(
            "acImageModeMultiple",
            "Multiple positions: a click adds position {n}.",
            { n: count + 1 },
        );
    }
    return t("acImageModeSingle", "A click places or moves the position.");
};

const SHAPES = {
    point: ["acImageShapePoint", "point"],
    rect: ["acImageShapeZone", "zone"],
};

/**
 * The lines of the positions panel of *row*: `[{index, number, shape, shapeText,
 * page, text, moveLabel, removeLabel}]`, `number` is `index + 1`, `page` the
 * label of the page the position sits on (from *pages*, `""` when unknown).
 */
export const positionLines = (row, pages) =>
    positionsOf(row).map(({ index, position, canvas }) => {
        const entry = Object.prototype.hasOwnProperty.call(
            SHAPES,
            position.shape,
        )
            ? SHAPES[position.shape]
            : SHAPES.point;
        const shapeText = t(entry[0], entry[1]);
        const found = (pages || []).find((page) => page.canvas === canvas);
        const page = (found && found.label) || "";
        const vars = { k: index + 1, shape: shapeText, page };
        return {
            index,
            number: index + 1,
            shape: position.shape,
            shapeText,
            page,
            text: tv("acImagePositionLine", "{k} · {shape} · {page}", vars),
            moveLabel: tv(
                "acImageMovePosition",
                "Move position {k} ({shape}, {page})",
                vars,
            ),
            removeLabel: tv(
                "acImageRemovePosition",
                "Remove position {k} ({shape}, {page})",
                vars,
            ),
        };
    });

/** « Placed · {n} positions » for a row of the list holding two or more, `""` otherwise. */
export const manyText = (row) => {
    const n = positionCount(row);
    return n >= 2
        ? plural(
              n,
              "acImagePlacedMany",
              "Placed · {n} position",
              "Placed · {n} positions",
          )
        : "";
};
