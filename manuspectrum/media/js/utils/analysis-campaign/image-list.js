import { framesOf } from "./place";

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
    if (value && value.shape === "none") return "none";
    if (!framesOf(value).length) return "to_place";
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

/** The canvases of the pages a row sits on: those of its frames (`frame_pages`, the server's `page_of` of each), else the one page the server says (`row.page`). */
export const pagesOfRow = (row) => {
    const own = [
        ...new Set(((row && row.frame_pages) || []).filter((canvas) => canvas)),
    ];
    if (own.length) return own;
    return row && row.page ? [row.page] : [];
};

/** The positions (points or rectangles) of *row* drawn on the page whose canvas is *canvas*: each frame on the page the server lays it on, a frame it lays on none on the row's own page. */
export const framesOnPage = (row, canvas) =>
    positionsOf(row)
        .filter((one) => one.canvas === canvas)
        .map((one) => one.position);

/**
 * The positions of *row*, in the order it holds them: `[{index, position,
 * canvas}]`, `index` 0-based, `canvas` the page the server lays the position
 * on (`frame_pages`, else the row's own page), `null` when it has none.
 */
export const positionsOf = (row) => {
    const held = cellOf(row, "position");
    return framesOf(held && held.value).map((position, index) => ({
        index,
        position,
        canvas: (row.frame_pages && row.frame_pages[index]) || row.page || null,
    }));
};

/** How many positions *row* holds (a stored Analysis's zone is not one). */
export const positionCount = (row) => positionsOf(row).length;

/**
 * The rows laid under the pages of the Document (`GET pages`), as
 * `[{key, page, label, rows, counts}]`: a page that holds a row, in the order
 * of the manifest, then one group (`WITHOUT_FOLIO`) for the rows that sit on
 * no page. A row sits on the page the server says (`row.page`, the canvas:
 * `geometry.page_of`, the one rule of the step, the server's); the front never
 * compares image addresses. A row with frames on several pages (an imaging
 * row) sits in the group of each (`row.frame_pages`). Rows keep their order
 * inside a group.
 */
export const groupsOf = (rows, pages) => {
    const list = Array.isArray(pages) ? pages : [];
    const byCanvas = new Map(list.map((page) => [page.canvas, page]));
    const members = new Map();
    const loose = [];
    for (const row of rows || []) {
        const there = pagesOfRow(row)
            .map((canvas) => byCanvas.get(canvas))
            .filter(Boolean);
        if (!there.length) loose.push(row);
        for (const page of there) {
            if (members.has(page)) {
                members.get(page).push(row);
            } else {
                members.set(page, [row]);
            }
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

/** The ids of the rows in the order of the screen: the keyboard's, a row shown on several pages once, at its first. */
export const rovingOrder = (groups) => [
    ...new Set(
        (groups || []).flatMap((group) => group.rows.map((row) => row.id)),
    ),
];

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
