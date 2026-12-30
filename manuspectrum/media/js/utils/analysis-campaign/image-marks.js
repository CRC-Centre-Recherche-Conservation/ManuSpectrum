import { t } from "../i18n";
import { positionsOf, stateOf } from "./image-list";
import { boundsOf, latLngOf } from "./place";

const cellOf = (row, field) => (row && row.cells && row.cells[field]) || null;

const labelOf = (row) => {
    const code = cellOf(row, "code");
    return code && typeof code.value === "string" ? code.value : "";
};

/**
 * What to draw on the page *page* (its canvas id) shown in *frame* for *rows*:
 * one mark per point or rectangle of a row the server lays on that page,
 * `{id, shape, state, current, label, number, selected, moving, latlng |
 * bounds}` with the Leaflet geometry of `place.latLngOf` / `boundsOf`. A
 * position is read in the frame it carries (`width`, `height`) and scaled to
 * the served one; a row decided « no position », one without a place and one
 * on another page draw nothing. `current` is the id of the row selected in
 * the list; its marks carry `number`, the position's place in the row
 * (1-based), `selected` for the position (0-based *selected*) chosen in its
 * panel and `moving` for the one (0-based *moving*) being moved.
 */
export const marksOf = (
    rows,
    frame,
    { current, page, selected = null, moving = null } = {},
) => {
    if (!frame || !page) return [];
    const marks = [];
    for (const row of rows || []) {
        const state = stateOf(row);
        const isCurrent = row.id === current;
        for (const { index, position, canvas } of positionsOf(row)) {
            if (canvas !== page) continue;
            if (position.shape !== "point" && position.shape !== "rect") {
                continue;
            }
            const base = {
                id: row.id,
                shape: position.shape,
                state,
                current: isCurrent,
                label: labelOf(row),
                ...(isCurrent
                    ? {
                          number: index + 1,
                          selected: index === selected,
                          moving: index === moving,
                      }
                    : {}),
            };
            if (position.shape === "point") {
                const at = latLngOf(position, frame);
                if (at) marks.push({ ...base, latlng: [at.lat, at.lng] });
            } else {
                const bounds = boundsOf(position, frame);
                if (bounds) marks.push({ ...base, bounds });
            }
        }
    }
    return marks;
};

const POINT_RADIUS = 7;
const DISC_SIZE = 22;

const classOf = (mark) =>
    [
        "ac-mark",
        `ac-mark--${mark.state}`,
        mark.current ? "ac-mark--current" : "",
        mark.selected ? "ac-mark--selected" : "",
        mark.moving ? "ac-mark--moving" : "",
    ]
        .filter(Boolean)
        .join(" ");

/** The element a numbered point shows: a disc holding the number as text. */
const disc = (mark) => {
    const element = document.createElement("span");
    element.className = `ac-mark-disc ${classOf(mark)}`;
    element.textContent = String(mark.number);
    return element;
};

/**
 * Replaces the layers of *group* by the *marks* of `marksOf`, built with the
 * Leaflet *L* given. The layers are not interactive: a click on a mark is a
 * click on the page. A numbered point is a `divIcon` disc and a numbered zone
 * carries its number in a permanent tag; labels and numbers go through an
 * element's `textContent`: Leaflet 1.6 writes a string as HTML.
 */
export const drawMarks = (L, group, marks) => {
    group.clearLayers();
    for (const mark of marks) {
        const options = { interactive: false, className: classOf(mark) };
        let layer;
        if (mark.shape === "point" && mark.number) {
            layer = L.marker(mark.latlng, {
                interactive: false,
                keyboard: false,
                icon: L.divIcon({
                    className: "ac-mark-icon",
                    html: disc(mark),
                    iconSize: [DISC_SIZE, DISC_SIZE],
                }),
            });
        } else if (mark.shape === "point") {
            layer = L.circleMarker(mark.latlng, {
                ...options,
                radius: POINT_RADIUS,
            });
        } else {
            layer = L.rectangle(mark.bounds, options);
        }
        if (mark.shape === "rect" && mark.number) {
            const tag = document.createElement("span");
            tag.className = "ac-mark-tag";
            tag.textContent = String(mark.number);
            layer.bindTooltip(tag, {
                permanent: true,
                direction: "center",
                className: "ac-mark-tooltip",
            });
        } else if (mark.label) {
            const label = document.createElement("span");
            label.textContent = mark.label;
            layer.bindTooltip(label, { permanent: false, direction: "top" });
        }
        group.addLayer(layer);
    }
};

/**
 * The Component zones of an export to outline on *page* (a `pages` entry): the
 * zones whose `canvas` is the page's, `{label, bounds, checked, foreign}`
 * with the Leaflet bounds of `place.boundsOf` in *frame*; `foreign` is a zone
 * drawn on another image than the page's (`by` not `image`), which is never
 * written. A zone without a rectangle, one on
 * another page and a page shown without a frame draw nothing.
 */
export const zonesOf = (zones, frame, page) => {
    if (!frame || !page) return [];
    const found = [];
    for (const zone of zones || []) {
        if (zone.canvas !== page.canvas) continue;
        const position = zone.position;
        if (!position || position.shape !== "rect") continue;
        const bounds = boundsOf(position, frame);
        if (bounds) {
            found.push({
                label: typeof zone.label === "string" ? zone.label : "",
                bounds,
                checked: Boolean(zone.confirmed),
                foreign: Boolean(zone.by) && zone.by !== "image",
            });
        }
    }
    return found;
};

/**
 * Replaces the layers of *group* by outlines of the *zones* of `zonesOf`,
 * dashed while nobody checked them and plain once checked, dotted and told
 * « on another image: not written » when drawn on another image: no fill, not
 * interactive, so a click on one is a click on the page. The label goes
 * through an element's `textContent`.
 */
export const drawZones = (L, group, zones) => {
    group.clearLayers();
    for (const zone of zones) {
        const classes = ["ac-zone"];
        if (zone.checked) classes.push("ac-zone--checked");
        if (zone.foreign) classes.push("ac-zone--foreign");
        const layer = L.rectangle(zone.bounds, {
            interactive: false,
            className: classes.join(" "),
        });
        const words = [
            zone.label,
            zone.foreign
                ? t("acImageZoneElsewhere", "on another image: not recorded")
                : "",
        ].filter(Boolean);
        if (words.length) {
            const label = document.createElement("span");
            label.textContent = words.join(" · ");
            layer.bindTooltip(label, { permanent: false, direction: "top" });
        }
        group.addLayer(layer);
    }
};
