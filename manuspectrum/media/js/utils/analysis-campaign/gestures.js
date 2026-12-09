import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";
import { cellText, rowCode, typedOf } from "./cells";
import { stateOf } from "./image-list";
import {
    hitSpot,
    parseCoordinates,
    framesOf,
    imagesOf,
    pixelOf,
    positionOf,
    rectOf,
    withFrame,
} from "./place";

const FIXED_STATES = new Set(["written", "kept", "undone"]);
/** The distance, on screen, within which a click on a placed point is the same place. */
export const SCREEN_TOLERANCE = 10;
/** The gestures the step can take back. */
export const UNDO_LIMIT = 50;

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
        ...(typedFolio && onePage && page && page.folio
            ? { folio: page.folio }
            : {}),
    };
};

const isImaging = (row) => Boolean(row) && row.kind === "imaging";

/**
 * The `position` a rectangle becomes on *row*: an imaging row keeps one
 * rectangle per page (`withFrame` on what it holds), any other row the
 * rectangle alone.
 */
const rectFor = (row, rect) =>
    isImaging(row)
        ? withFrame(cellOf(row, "position") && row.cells.position.value, rect)
        : rect;

const refused = (refusal) => ({ refusal });

/**
 * The refusal common to every gesture on *row* in *frame*, or `null`. A placed
 * row is moved only on the image it sits on; a rectangle (*adds*) of an
 * imaging row is added on any page.
 */
const checked = (row, frame, adds = false) => {
    if (!row) return refused("no_row");
    if (!placeable(row)) return refused("not_placeable");
    if (!frame) return refused("not_ready");
    if (adds && isImaging(row)) return null;
    const held = cellOf(row, "position") && row.cells.position.value;
    if (
        stateOf(row) === "placed" &&
        framesOf(held).length &&
        !framesOf(held).some((one) => one.image === frame.image)
    ) {
        return refused("elsewhere");
    }
    return null;
};

/** The placed points of the other rows, as `hitSpot` reads them. */
const spotsOf = (rows, current) =>
    (rows || [])
        .filter((other) => other.id !== current && stateOf(other) === "placed")
        .flatMap((other) =>
            framesOf(cellOf(other, "position").value).map((position) => ({
                id: other.id,
                position,
            })),
        );

const nameOf = (target) =>
    textOf(cellOf(target, "point") && cellOf(target, "point").value) ||
    textOf(rowCode(target));

const sameSpot = ({ row, target, page }) => {
    const name = nameOf(target);
    if (!name) return refused("no_name");
    const own = textOf(
        cellOf(target, "point") && cellOf(target, "point").value,
    );
    return {
        kind: "same",
        target: target.id,
        name,
        items: [
            item(row, page, {
                position: cellOf(target, "position").value,
                point: name,
            }),
            ...(own ? [] : [{ row: target.id, point: name }]),
        ],
    };
};

/**
 * What a click on the page does for *row*: places a point at the clicked
 * pixel, or, when the click lands within the tolerance of a point another row
 * of the run already holds, declares the same measurement point (both rows get
 * the target's point name, else its code; the row takes its position). The
 * result is `{kind: "point"|"same", items, …}` for `POST placements`, or
 * `{refusal}` (`no_row`, `not_placeable`, `not_ready`, `outside`, `no_name`).
 * `latlng` is the clicked Leaflet position, `zoom` the map's.
 */
export const pointGesture = ({ rows, row, page, frame, latlng, zoom }) => {
    const refusal = checked(row, frame);
    if (refusal) return refusal;
    const pixel = pixelOf(latlng, frame);
    if (!pixel) return refused("outside");
    const where = positionOf(frame, pixel);
    const hit = hitSpot(spotsOf(rows, row.id), where, toleranceOf(frame, zoom));
    if (hit !== null) {
        return sameSpot({
            row,
            target: rows.find((other) => other.id === hit),
            page,
        });
    }
    return { kind: "point", items: [item(row, page, { position: where })] };
};

/**
 * A rectangle dragged between the Leaflet positions *a* and *b*: the zone of
 * *row*, clamped to the image. An imaging row adds it as the frame of the page
 * shown, or replaces the one it has there. `{kind: "zone", items}` or `{refusal}`
 * (`no_area` for a click).
 */
export const zoneGesture = ({ row, page, frame, a, b }) => {
    const refusal = checked(row, frame, true);
    if (refusal) return refusal;
    const position = rectOf(
        frame,
        pixelOf(a, frame, { clamp: true }),
        pixelOf(b, frame, { clamp: true }),
    );
    if (!position) return refused("no_area");
    return {
        kind: "zone",
        items: [item(row, page, { position: rectFor(row, position) })],
    };
};

/** « No position »: decided for *row*, which then needs no zone. */
export const noneGesture = ({ row }) => {
    if (!row) return refused("no_row");
    if (!placeable(row)) return refused("not_placeable");
    return {
        kind: "none",
        items: [{ row: row.id, position: { ...NONE } }],
    };
};

/** « Validate the page »: every row of *rows* whose position is still to check, confirmed in one call. */
export const validateGesture = ({ rows }) => {
    const items = (rows || [])
        .filter((row) => placeable(row) && stateOf(row) === "to_check")
        .map((row) => ({ row: row.id, confirm: true }));
    return items.length
        ? { kind: "validate", items }
        : refused("nothing_to_validate");
};

/**
 * A place typed in pixels of the served image, `x y` (a point) or `x y w h`
 * (a zone), for the keyboard. A place that does not lie within the image is
 * refused, not clamped. `{kind: "point"|"zone", items}` or `{refusal}`
 * (`bad_coordinates`, `outside`).
 */
export const coordinateGesture = ({ row, page, frame, text }) => {
    const refusal = checked(row, frame, true);
    if (refusal) return refusal;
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
    return {
        kind: w === undefined ? "point" : "zone",
        items: [
            item(row, page, {
                position: w === undefined ? position : rectFor(row, position),
            }),
        ],
    };
};

/**
 * The undo entry of a gesture: the items that put *items*' rows back as they
 * were in *rows* (`typedOf`: the typed value, `null` for none, which brings
 * an export position back to be checked), and the ids of those rows. A
 * `confirm` item is undone by taking the typed position away.
 */
export const snapshot = (rows, items, label) => {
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
    return { label, rows: items.map((entry) => entry.row), items: back };
};

/** *stack* with *entry* on top, the oldest entries dropped beyond *limit*. */
export const pushUndo = (stack, entry, limit = UNDO_LIMIT) =>
    [...stack, entry].slice(-limit);

/** The entries of *stack* whose rows are all in *present* (a Set of row ids). */
export const dropGone = (stack, present) =>
    stack.filter((entry) => entry.rows.every((id) => present.has(id)));

const SHORTCUTS = { p: "point", z: "zone", n: "none", v: "validate" };
const TYPING = new Set(["INPUT", "TEXTAREA", "SELECT"]);

/** The gesture a key press names (`P`, `Z`, `N`, `V`), `null` when it is a modified key or typed in a field. */
export const shortcutOf = (event) => {
    if (!event || event.ctrlKey || event.metaKey || event.altKey) return null;
    const target = event.target || {};
    if (TYPING.has(target.tagName) || target.isContentEditable) return null;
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
    not_placeable: [
        "acImageNotPlaceable",
        "This measurement cannot be placed: its zone is already stored or it is written.",
    ],
    elsewhere: [
        "acImageElsewhere",
        "This measurement is already placed on another page: choose it in the list to go back to that page.",
    ],
    no_name: [
        "acImageNoName",
        "The measurement at that place has neither a point name nor a code to share.",
    ],
    nothing_to_validate: [
        "acImageNothingToValidate",
        "No position on this page is waiting to be checked.",
    ],
    bad_coordinates: [
        "acImageBadCoordinates",
        "Type x and y, or x y width height, in pixels of the image.",
    ],
};

/** The sentence for a refusal code of a gesture, `""` for an unknown code. */
export const refusalText = (code) =>
    Object.prototype.hasOwnProperty.call(REFUSALS, code)
        ? t(REFUSALS[code][0], REFUSALS[code][1])
        : "";

/** The line the live region says after a gesture: what was placed where. */
export const liveText = (result, row, page) => {
    const code = (row && rowCode(row)) || "—";
    const where = (page && page.label) || "";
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
    return plural(
        result.items.length,
        "acImageValidated",
        "{n} position validated on {page}.",
        "{n} positions validated on {page}.",
        { page: where },
    );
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
        ]
            .filter(Boolean)
            .join(" · "),
        state,
        stateText: stateText(state),
        placeable: placeable(row),
    };
};

/** The title of a group of the list: its page's label, or « Without a page ». */
export const groupLabel = (group) =>
    group.page && group.label
        ? group.label
        : t("acImageWithoutFolio", "Without a page");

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
