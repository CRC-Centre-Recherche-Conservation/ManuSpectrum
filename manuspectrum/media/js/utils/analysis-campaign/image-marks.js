import { stateOf } from "./image-list";
import { boundsOf, framesOf, latLngOf } from "./place";

const cellOf = (row, field) => (row && row.cells && row.cells[field]) || null;

const labelOf = (row) => {
    const code = cellOf(row, "code");
    return code && typeof code.value === "string" ? code.value : "";
};

/**
 * What to draw on the page of *frame* for *rows*: one mark per point or
 * rectangle (per frame of an imaging row) of a row on that image, `{id, shape, state,
 * current, label, latlng | bounds}` with the Leaflet geometry of
 * `place.latLngOf` / `boundsOf`. A row decided « no position », one without a
 * place and one placed on another image draw nothing, except a position to
 * check (an export's) whose row `onPage` says sits on this page: it names the
 * image the export was drawn on and is scaled to the served frame. `current`
 * is the id of the row selected in the list.
 */
export const marksOf = (rows, frame, { current, onPage } = {}) => {
    if (!frame) return [];
    const marks = [];
    for (const row of rows || []) {
        const state = stateOf(row);
        for (const position of framesOf(
            cellOf(row, "position") && row.cells.position.value,
        )) {
            const here =
                position.image === frame.image ||
                (state === "to_check" &&
                    typeof onPage === "function" &&
                    onPage(row));
            if (!here) continue;
            const base = {
                id: row.id,
                shape: position.shape,
                state,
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
