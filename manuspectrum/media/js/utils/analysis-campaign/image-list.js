const STATES = ["to_place", "placed", "to_check", "none", "stored"];

/** The key of the group of the rows that sit on no page. */
export const WITHOUT_FOLIO = "without-folio";

const cellOf = (row, field) => (row && row.cells && row.cells[field]) || null;

/**
 * The placement state of a row: the server's `placement` (`to_place`,
 * `placed`, `to_check`, `none`, `stored`), else read off the `position` cell
 * (empty: to place; `{shape: "none"}`: none; an export value: to check). A
 * state the list does not know is `to_place`.
 */
export const stateOf = (row) => {
    if (row && STATES.includes(row.placement)) return row.placement;
    const cell = cellOf(row, "position");
    const value = cell ? cell.value : null;
    if (!value || typeof value !== "object") return "to_place";
    if (value.shape === "none") return "none";
    return cell.source === "annotations" ? "to_check" : "placed";
};

/** Per-state counts of a group's rows, `total`, and `open` (to place or to check). */
export const counts = (group) => {
    const out = { total: 0, open: 0 };
    for (const state of STATES) out[state] = 0;
    for (const row of (group && group.rows) || []) {
        out.total += 1;
        out[stateOf(row)] += 1;
    }
    out.open = out.to_place + out.to_check;
    return out;
};

/**
 * The rows laid under the pages of the Document (`GET pages`), as
 * `[{key, page, label, rows, counts}]`: a page that holds a row, in the order
 * of the manifest, then one group (`WITHOUT_FOLIO`) for the rows that sit on
 * no page. A row sits on the page the server says (`row.page`, the canvas:
 * `geometry.page_of`, the one rule of the step, the server's); the front never
 * compares image addresses. Rows keep their order inside a group.
 */
export const groupsOf = (rows, pages) => {
    const list = Array.isArray(pages) ? pages : [];
    const byCanvas = new Map(list.map((page) => [page.canvas, page]));
    const members = new Map();
    const loose = [];
    for (const row of rows || []) {
        const page = (row && row.page && byCanvas.get(row.page)) || null;
        if (!page) {
            loose.push(row);
        } else if (members.has(page)) {
            members.get(page).push(row);
        } else {
            members.set(page, [row]);
        }
    }
    const groups = list
        .filter((page) => members.has(page))
        .map((page) => ({
            key: page.canvas,
            page,
            label: page.label,
            rows: members.get(page),
        }));
    if (loose.length) {
        groups.push({
            key: WITHOUT_FOLIO,
            page: null,
            label: "",
            rows: loose,
        });
    }
    return groups.map((group) => ({ ...group, counts: counts(group) }));
};

const bare = (service) =>
    typeof service === "string"
        ? service.replace(/\/info\.json$/, "").replace(/\/+$/, "")
        : null;

/**
 * The canvas object of the viewer (`canvases`, each with the `id` Arches gives
 * it: its image service) that shows *page*, `null` for a page without image
 * service. The service is compared as `bare` addresses; when the viewer's
 * manifest names the services another way than the stored one (a legacy host
 * the server rewrote), the canvas at the page's position is taken when both
 * lists have the same length.
 */
export const canvasOfPage = (pages, canvases, page) => {
    if (!page || !page.placeable || !page.service) return null;
    const list = canvases || [];
    const same = list.find(
        (canvas) => canvas.id && bare(canvas.id) === bare(page.service),
    );
    if (same) return same;
    const at = (pages || []).indexOf(page);
    const ordered = at >= 0 && list.length === pages.length ? list[at] : null;
    return ordered && ordered.id ? ordered : null;
};

/** The page of *pages* the viewer shows when its canvas is *service*: the converse of `canvasOfPage`; `null` for none or a page that cannot be placed on. */
export const pageOfCanvas = (pages, canvases, service) => {
    if (!service) return null;
    const list = pages || [];
    const found = list.find(
        (page) =>
            page.placeable &&
            page.service &&
            bare(page.service) === bare(service),
    );
    if (found) return found;
    const at = (canvases || []).findIndex((canvas) => canvas.id === service);
    const ordered =
        at >= 0 && canvases.length === list.length ? list[at] : null;
    return ordered && ordered.placeable ? ordered : null;
};

/** The ids of the rows in the order of the screen: the keyboard's. */
export const rovingOrder = (groups) =>
    (groups || []).flatMap((group) => group.rows.map((row) => row.id));

/**
 * The id of the next row to place after *current*: on the same page first,
 * then on the following ones, then from the start; `null` when none is left
 * (the current row is never answered). A row to check is not to place.
 */
export const nextToPlace = (groups, current) => {
    const open = (row) => stateOf(row) === "to_place" && row.id !== current;
    const group = (groups || []).find((g) =>
        g.rows.some((row) => row.id === current),
    );
    if (group) {
        const at = group.rows.findIndex((row) => row.id === current);
        const same = group.rows.slice(at + 1).find(open);
        if (same) return same.id;
    }
    const ordered = (groups || []).flatMap((g) => g.rows);
    const at = ordered.findIndex((row) => row.id === current);
    const found =
        ordered.slice(at + 1).find(open) || ordered.slice(0, at + 1).find(open);
    return found ? found.id : null;
};
