import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";
import {
    cellOf,
    cellText,
    degreeOf,
    editorOf,
    sampleInputOf,
    typeOf,
    typeText,
} from "./cells";
import { fieldLabel, has } from "./labels";
import { foldText } from "../measurement-files/displays";
import { choiceLabel } from "./components";
import { rowFilesText } from "./images";

export const PAGE_SIZE = 100;
/** The fields the bulk bar copies to every selected row, and the editor of each. */
export const BULK_FIELDS = [
    "technique",
    "folio",
    "date",
    "word",
    "sample",
    "type",
];
export const BULK_EDITORS = {
    technique: "technique",
    folio: "folio",
    date: "date",
    word: "text",
    sample: "sample",
    type: "type",
};

/**
 * The columns, in order. `cell` columns show the cell of `field`; `row`
 * columns a fact of the row; `derived` ones what the grid computes (the
 * component decision of the row's group, whose cell is the lab word; the state
 * badge).
 */
export const COLUMNS = [
    { key: "code", kind: "cell", field: "code" },
    { key: "kind", kind: "cell", field: "type" },
    { key: "technique", kind: "cell", field: "technique" },
    { key: "folio", kind: "cell", field: "folio" },
    { key: "date", kind: "cell", field: "date" },
    { key: "files", kind: "row", field: null },
    { key: "component", kind: "derived", field: "word" },
    { key: "sample", kind: "cell", field: "sample" },
    { key: "position", kind: "cell", field: "position" },
    { key: "state", kind: "derived", field: null },
];

export const STATE_FILTERS = [
    "all",
    "create",
    "existing",
    "incomplete",
    "conflict",
    "written",
    "failed",
];

const FIXED_STATES = new Set(["written", "kept", "undone"]);

const BADGES = {
    create: ["acStateCreate", "To create"],
    existing: ["acStateExisting", "Existing, to be completed"],
    incomplete: ["acStateIncomplete", "Incomplete"],
    conflict: ["acStateConflict", "In conflict"],
    written: ["acStateWritten", "Recorded"],
    failed: ["acStateFailed", "Recording failed"],
    kept: ["acRowStateKept", "Kept"],
    undone: ["acRowStateUndone", "Removed"],
};

const BADGE_CLASSES = {
    create: "mf-badge mf-b-ready",
    existing: "mf-badge",
    incomplete: "mf-badge mf-b-decide",
    conflict: "mf-badge mf-b-failed",
    written: "mf-badge mf-b-written",
    failed: "mf-badge mf-b-failed",
    kept: "mf-badge",
    undone: "mf-badge",
};

/** The label of a state filter or badge (`all` says « All »). */
export const stateLabel = (key) =>
    key === "all"
        ? t("acStateAll", "All")
        : has(BADGES, key)
          ? t(BADGES[key][0], BADGES[key][1])
          : key;

/**
 * The state of a row: `{key, label, error}`. `error` is the server's sentence
 * for a failed row, `""` otherwise. A written, kept or removed row is final; a
 * failed one carries its error; a draft is in conflict when a cell is, else
 * incomplete; a ready row is to create, or already in the database.
 */
export const stateBadge = (row) => {
    const make = (key, error = "") => ({
        key,
        label: stateLabel(key),
        error,
        css: BADGE_CLASSES[key],
    });
    if (row.state === "written") return make("written");
    if (row.state === "failed") {
        return make("failed", (row.error && row.error.label) || "");
    }
    if (row.state === "kept") return make("kept");
    if (row.state === "undone") return make("undone");
    const conflict = Object.values(row.cells || {}).some(
        (cell) => cell && cell.conflict,
    );
    if (conflict) return make("conflict");
    if (row.state === "draft") {
        const missing = Array.isArray(row.missing) ? row.missing : [];
        const badge = make("incomplete");
        if (missing.length) {
            badge.label = tv(
                "acStateIncompleteMissing",
                "Incomplete: {fields}",
                {
                    fields: missing
                        .map((field) => fieldLabel(field).toLowerCase())
                        .join(", "),
                },
            );
        }
        return badge;
    }
    return make(row.origin === "existing" ? "existing" : "create");
};

/**
 * The decision of the group of a row, `{kind, key, label}`: `existing` (the
 * Component's name), `create` (« to create: <name> »), `document` (a decision,
 * or a row with no word), `unchanged` (a row of an existing analysis) or
 * `pending` (« to choose »). The group is the row's `group`, the key the
 * server computed. `options` is the run's, `targets` the answer of
 * `GET targets`.
 */
export const componentOf = (row, options, targets) => {
    if (row.origin === "existing") {
        return {
            kind: "unchanged",
            key: null,
            label: t("acComponentUnchanged", "unchanged (already recorded)"),
        };
    }
    const key = row.group || null;
    const document = {
        kind: "document",
        key,
        label: t("acComponentDocument", "Whole document"),
    };
    if (key === null) return document;
    const entry = ((options && options.components) || {})[key];
    if (!entry) {
        return {
            kind: "pending",
            key,
            label: t("acComponentPending", "to choose"),
        };
    }
    if (entry.action === "document") return document;
    return {
        kind: entry.action === "existing" ? "existing" : "create",
        key,
        label: choiceLabel(entry, targets),
    };
};

const groupedOf = (row) => row.grouping || null;

/**
 * What the grid shows of a row: `{id, row, fixed, badge, component, cells,
 * files, search, sort}`. `cells` has one entry per column, `{column, field,
 * text, degree, conflict, editor}` (`field` and `editor` say whether the cell
 * is typed into: `null` and `none` when it is not); `grouped` is the row's
 * `grouping` (`{count, names, by}`, `count` the files) when files were grouped into it, else `null`;
 * `search` is the folded text
 * the search box looks in, `sort` the key of each column. `context` is
 * `{options, targets, samples}`.
 */
export const rowView = (row, context) => {
    const cells = row.cells || {};
    const component = componentOf(row, context.options, context.targets);
    const badge = stateBadge(row);
    const files = row.files || [];
    const textContext = {
        ...context,
        placement: row.placement,
        positions: row.positions,
        gathered: Boolean(row.grouping && row.grouping.positions_gathered),
    };
    const entries = COLUMNS.map((column) => {
        const cell = column.field ? cellOf(row, column.field) : undefined;
        let text;
        if (column.key === "kind") text = typeText(typeOf(row));
        else if (column.key === "files") text = rowFilesText(row);
        else if (column.key === "component") text = component.label;
        else if (column.key === "state") text = badge.label;
        else text = cellText(column.field, cell, textContext);
        let editor = column.field ? editorOf(column.field) : "none";
        if (column.field === "type" && row.analysis_id) editor = "none";
        return {
            column: column.key,
            field: column.field,
            text,
            degree:
                column.kind === "cell" || column.key === "component"
                    ? degreeOf(cell)
                    : "empty",
            conflict: Boolean(cell && cell.conflict),
            editor,
            sample: column.field === "sample" ? sampleInputOf(cell) : null,
        };
    });
    const textOf = Object.fromEntries(entries.map((e) => [e.column, e.text]));
    const sort = Object.fromEntries(
        entries.map((e) => [
            e.column,
            e.column === "files" ? files.length : foldText(e.text),
        ]),
    );
    return {
        id: row.id,
        row,
        fixed: FIXED_STATES.has(row.state),
        badge,
        component,
        cells: entries,
        files: files.length,
        grouped: groupedOf(row),
        search: foldText(
            [
                ...Object.values(textOf),
                ...files.map((file) => file.name),
                ...(Array.isArray(cells.word && cells.word.value)
                    ? cells.word.value
                    : []),
            ].join(" "),
        ),
        sort,
    };
};

const compare = (a, b) =>
    typeof a === "number" && typeof b === "number"
        ? a - b
        : String(a).localeCompare(String(b), undefined, { numeric: true });

const emptySort = (value) =>
    value === "" || value === null || value === undefined;

/** The views sorted by a column (`{column, direction}`), the empty ones last; the server's order without one. A new array. */
export const sortRows = (views, sort) => {
    if (!sort || !sort.column) return [...views];
    const sign = sort.direction === "desc" ? -1 : 1;
    return [...views].sort((a, b) => {
        const left = a.sort[sort.column];
        const right = b.sort[sort.column];
        if (emptySort(left) || emptySort(right)) {
            return emptySort(left) === emptySort(right)
                ? 0
                : emptySort(left)
                  ? 1
                  : -1;
        }
        return sign * compare(left, right);
    });
};

/** The views in a state (`all` keeps every one) whose text holds every word of the search. */
export const filterRows = (views, { state = "all", text = "" } = {}) => {
    const words = foldText(text).split(/\s+/).filter(Boolean);
    return views.filter(
        (view) =>
            (state === "all" || view.badge.key === state) &&
            words.every((word) => view.search.includes(word)),
    );
};

/** The number of views behind each state filter. */
export const filterCounts = (views) => {
    const counts = Object.fromEntries(STATE_FILTERS.map((key) => [key, 0]));
    for (const view of views) {
        counts.all += 1;
        if (has(counts, view.badge.key)) counts[view.badge.key] += 1;
    }
    return counts;
};

/** One page of a list: `{rows, page, pages, total, from, to}`, the page clamped, `from`/`to` 1-based (0 for nothing). */
export const pageOf = (list, page, size = PAGE_SIZE) => {
    const total = list.length;
    const pages = Math.max(1, Math.ceil(total / size));
    const current = Math.min(Math.max(1, Number(page) || 1), pages);
    const start = (current - 1) * size;
    const rows = list.slice(start, start + size);
    return {
        rows,
        page: current,
        pages,
        total,
        from: rows.length ? start + 1 : 0,
        to: start + rows.length,
    };
};

/**
 * How many measurements « Select all » can offer once the whole page shown is
 * selected: the rows of the filter (*filtered*) when they outnumber the page
 * (*page*) and are not all selected already; 0 otherwise.
 */
export const selectAllCount = (selected, filtered, page) => {
    if (!page.length || filtered.length <= page.length) return 0;
    if (!page.every((view) => selected.has(view.id))) return 0;
    return filtered.every((view) => selected.has(view.id))
        ? 0
        : filtered.length;
};

/**
 * What the bulk bar may do to the selected views: `copy` (a value typed into
 * the rows, when the run is editable and one row is not final) and `removable`
 * (typed rows not yet written, to delete).
 */
export const bulkState = (selected, editable) => {
    const open = editable ? selected.filter((view) => !view.fixed) : [];
    return {
        count: selected.length,
        copy: open.length > 0,
        removable: open.filter((view) => view.row.origin === "typed").length,
    };
};

const GROUP_HINT = [
    "acGroupHint",
    "Joins the checked measurements into one analysis: the first keeps its code and receives the others' files.",
];

const GROUP_REASONS = {
    types: [
        "acGroupWhyTypes",
        "The checked measurements are not of the same analysis type.",
    ],
    created: [
        "acGroupWhyCreated",
        "A measurement already created cannot be grouped.",
    ],
    typed: [
        "acGroupWhyTyped",
        "A measurement added by hand cannot be grouped.",
    ],
    stored: [
        "acGroupWhyStored",
        "Two analyses already recorded cannot be grouped into one.",
    ],
};

/**
 * Whether the bulk bar offers « Group into one analysis » for the selected
 * views: `{visible, enabled, reason, title}`. Hidden below two checked rows or when
 * the run is closed; enabled when the rows are of one analysis type, none is
 * created, kept or removed, and they hold at most one distinct analysis already recorded;
 * otherwise visible and disabled, `reason` the sentence that says why. `title`
 * is what the button's tooltip says: the reason, or what the action does.
 */
export const groupState = (selected, editable) => {
    if (!editable || selected.length < 2) {
        return { visible: false, enabled: false, reason: "", title: "" };
    }
    let why = null;
    if (selected.some((view) => view.fixed)) why = "created";
    else if (selected.some((view) => view.row.origin === "typed")) {
        why = "typed";
    } else if (new Set(selected.map((view) => typeOf(view.row))).size > 1) {
        why = "types";
    } else if (
        new Set(selected.map((view) => view.row.analysis_id).filter(Boolean))
            .size > 1
    ) {
        why = "stored";
    }
    const reason = why ? t(GROUP_REASONS[why][0], GROUP_REASONS[why][1]) : "";
    return {
        visible: true,
        enabled: why === null,
        reason,
        title: reason || t(GROUP_HINT[0], GROUP_HINT[1]),
    };
};

/** The `title` of the badge of a grouped row: where the grouping comes from, then the file names. */
export const groupTitle = (group) =>
    tv(
        group.by === "folder" ? "acGroupTitleFolder" : "acGroupTitleHand",
        group.by === "folder"
            ? "Grouped automatically (folder): {names}"
            : "Grouped by hand: {names}",
        { names: (group.names || []).join(", ") },
    );

/** « {n} files », the text of the badge of a grouped row. */
export const groupBadgeText = (group) =>
    plural(group.count, "mfFileCount", "{n} file", "{n} files");

/**
 * « N measurements: X to create, Y already in the database » (the origin of
 * each row), then « written: W » once rows are written. X counts the ready
 * rows only, as the state chip does: drafts, conflicts and written rows are
 * not rows to create.
 */
export const statusText = (views) => {
    const written = views.filter((view) => view.row.state === "written").length;
    const existing = views.filter(
        (view) =>
            view.row.origin === "existing" && view.row.state !== "written",
    ).length;
    const status = plural(
        views.length,
        "acTableStatus",
        "{n} measurement: {create} to create, {existing} already recorded",
        "{n} measurements: {create} to create, {existing} already recorded",
        {
            create: views.filter((view) => view.badge.key === "create").length,
            existing,
        },
    );
    return written
        ? tv("acTableStatusWritten", "{status} · recorded: {n}", {
              status,
              n: written,
          })
        : status;
};

/** How many groups still wait for a component, as a sentence. */
export const chooseText = (n) =>
    n > 0
        ? plural(
              n,
              "acTableChoose",
              "{n} component to choose",
              "{n} components to choose",
          )
        : t("acTableChosen", "Every component is chosen");

const NOTES = {
    collecting: [
        "acNoteCollecting",
        "The files have not been read yet: the table opens once they are.",
    ],
    preparing: [
        "acNotePreparing",
        "The files are being read: the table opens once they are.",
    ],
    no_rows: [
        "acNoteNoRows",
        "The campaign has no measurement yet: add files or a table at the « Data » step.",
    ],
    undoing: ["acNoteUndoing", "The campaign is being deleted."],
    undone: [
        "acNoteUndone",
        "This campaign has been deleted: start a new one.",
    ],
    gone: ["acNoteGone", "This campaign no longer exists on the server."],
};

const STEPS = {
    document: ["mfStepDocument", "Document"],
    data: ["acStepData", "Data"],
    image: ["acStepImage", "Location"],
    create: ["acStepCreate", "Review and create"],
};

/**
 * What to tell a reader who cannot see the table (`whereTo` of `run.js`):
 * `{step, key, text, go}`, `go` the sentence that names the step to go to;
 * `null` when the table is shown.
 */
export const stepNote = (where) => {
    if (!where) return null;
    const entry = has(NOTES, where.key) ? NOTES[where.key] : null;
    const label = has(STEPS, where.step) ? STEPS[where.step] : null;
    return {
        step: where.step,
        key: where.key,
        text: entry ? t(entry[0], entry[1]) : "",
        go: label
            ? tv("mfGoBackTo", "Go back to the « {step} » step.", {
                  step: t(label[0], label[1]),
              })
            : "",
    };
};

/** The value of the step in the workflow's history: the run, its rows and the ones ready. */
export const tableValue = (runId, run) => ({
    run_id: runId,
    rows: (run && run.rowTotals && run.rowTotals.total) || 0,
    ready: (run && run.rowTotals && run.rowTotals.ready) || 0,
});
