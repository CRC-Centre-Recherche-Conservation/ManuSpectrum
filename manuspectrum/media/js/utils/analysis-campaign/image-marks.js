import { stateOf } from "./image-list";
import { boundsOf, latLngOf } from "./place";

const cellOf = (row, field) => (row && row.cells && row.cells[field]) || null;

const labelOf = (row) => {
    const code = cellOf(row, "code");
    return code && typeof code.value === "string" ? code.value : "";
};

/**
 * What to draw on the page *page* (its canvas id) shown in *frame* for *rows*:
 * one mark per row the server lays on that page (`row.page`) whose position is
 * a point or a rectangle, `{id, shape, state, current, label, latlng |
 * bounds}` with the Leaflet geometry of `place.latLngOf` / `boundsOf`. A
 * position is read in the frame it carries (`width`, `height`) and scaled to
 * the served one; a row decided « no position », one without a place and one
 * on another page draw nothing. `current` is the id of the row selected in
 * the list.
 */
export const marksOf = (rows, frame, { current, page } = {}) => {
    if (!frame || !page) return [];
    const marks = [];
    for (const row of rows || []) {
        if (row.page !== page) continue;
        const position = cellOf(row, "position") && row.cells.position.value;
        if (
            !position ||
            (position.shape !== "point" && position.shape !== "rect")
        ) {
            continue;
        }
        const base = {
            id: row.id,
            shape: position.shape,
            state: stateOf(row),
            current: row.id === current,
            label: labelOf(row),
        };
        if (position.shape === "point") {
            const at = latLngOf(position, frame);
            if (at) marks.push({ ...base, latlng: [at.lat, at.lng] });
        } else {
            const bounds = boundsOf(position, frame);
            if (bounds) marks.push({ ...base, bounds });
        }
    }
    return marks;
};

const POINT_RADIUS = 7;

const classOf = (mark) =>
    `ac-mark ac-mark--${mark.state}${mark.current ? " ac-mark--current" : ""}`;

/**
 * Replaces the layers of *group* by the *marks* of `marksOf`, built with the
 * Leaflet *L* given. The layers are not interactive: a click on a mark is a
 * click on the page. Labels go through an element's `textContent`: Leaflet 1.6
 * writes a string as HTML.
 */
export const drawMarks = (L, group, marks) => {
    group.clearLayers();
    for (const mark of marks) {
        const options = { interactive: false, className: classOf(mark) };
        const layer =
            mark.shape === "point"
                ? L.circleMarker(mark.latlng, {
                      ...options,
                      radius: POINT_RADIUS,
                  })
                : L.rectangle(mark.bounds, options);
        if (mark.label) {
            const label = document.createElement("span");
            label.textContent = mark.label;
            layer.bindTooltip(label, { permanent: false, direction: "top" });
        }
        group.addLayer(layer);
    }
};

/**
 * The Component zones of an export to outline on *page* (a `pages` entry): the
 * zones whose `canvas` is the page's, `{label, bounds}` with the Leaflet
 * bounds of `place.boundsOf` in *frame*. A zone without a rectangle, one on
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
            });
        }
    }
    return found;
};

/**
 * Replaces the layers of *group* by outlines of the *zones* of `zonesOf`,
 * dashed while nobody checked them and plain once checked: no fill, not
 * interactive, so a click on one is a click on the page. The label goes
 * through an element's `textContent`.
 */
export const drawZones = (L, group, zones) => {
    group.clearLayers();
    for (const zone of zones) {
        const layer = L.rectangle(zone.bounds, {
            interactive: false,
            className: zone.checked ? "ac-zone ac-zone--checked" : "ac-zone",
        });
        if (zone.label) {
            const label = document.createElement("span");
            label.textContent = zone.label;
            layer.bindTooltip(label, { permanent: false, direction: "top" });
        }
        group.addLayer(layer);
    }
};
