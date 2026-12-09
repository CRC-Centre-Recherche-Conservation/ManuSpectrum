import { framesOf, imagesOf } from "./place";

const STATES = ["to_place", "placed", "to_check", "none", "stored"];

/** The key of the group of the rows that sit on no page. */
export const WITHOUT_FOLIO = "without-folio";

const cellOf = (row, field) => (row && row.cells && row.cells[field]) || null;
const folioOf = (value) =>
    typeof value === "string" || typeof value === "number"
        ? String(value).trim().toLowerCase()
        : "";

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

const pagesOf = (row, pages, byFolio) => {
    const cell = cellOf(row, "position");
    const there = imagesOf(cell && cell.value)
        .map((image) =>
            pages.find(
                (page) => page.service === image || page.canvas === image,
            ),
        )
        .filter(Boolean);
    if (there.length) return [...new Set(there)];
    const page = byFolio.get(
        folioOf(cellOf(row, "folio") && row.cells.folio.value),
    );
    return page ? [page] : [];
};

/**
 * The rows laid under the pages of the Document (`GET pages`), as
 * `[{key, page, label, rows, counts}]`: a page that holds a row, in the order
 * of the manifest, then one group (`WITHOUT_FOLIO`) for the rows that sit on
 * no page. A row sits where its position is when that position names an image
 * of the list, else on the first page whose `folio` equals its folio cell. A
 * row with frames on several pages (an imaging row) sits in the group of each.
 * Rows keep their order inside a group.
 */
export const groupsOf = (rows, pages) => {
    const list = Array.isArray(pages) ? pages : [];
    const byFolio = new Map();
    for (const page of list) {
        const key = folioOf(page.folio);
        if (key && !byFolio.has(key)) byFolio.set(key, page);
    }
    const members = new Map();
    const loose = [];
    for (const row of rows || []) {
        const there = pagesOf(row, list, byFolio);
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
