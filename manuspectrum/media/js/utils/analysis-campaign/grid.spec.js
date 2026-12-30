import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    BULK_EDITORS,
    BULK_FIELDS,
    COLUMNS,
    PAGE_SIZE,
    STATE_FILTERS,
    bulkState,
    chooseText,
    componentOf,
    filterCounts,
    filterRows,
    groupBadgeText,
    groupState,
    groupTitle,
    pageOf,
    rowView,
    sortRows,
    stateBadge,
    stateLabel as stateLabelOf,
    selectAllCount,
    statusText,
    stepNote,
    tableValue,
} from "./grid";
import {
    bulkMax,
    resetReference,
    setFields,
} from "../measurement-files/reference";

beforeEach(() => {
    resetReference();
    setFields({
        families: {
            fors: { en: "FORS" },
            xrf: { en: "XRF" },
            mass_spec: { en: "Mass spectrometry" },
        },
    });
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

const c = (value, degree = "read", extra = {}) => ({
    value,
    degree,
    source: "name",
    conflict: false,
    ...extra,
});

const row = (n, extra = {}) => ({
    id: `r${n}`,
    position: n,
    key: `k${n}`,
    kind: "point",
    origin: "sources",
    state: "ready",
    error: null,
    analysis_id: null,
    group: "12r|red",
    cells: {
        code: c(`FORS${n}`),
        technique: c("fors"),
        folio: c("12r"),
        date: c("2026-02-03"),
        word: c(["Red"]),
    },
    files: [{ id: `f${n}`, name: `scan-${n}.csv`, nature: "measure" }],
    ...extra,
});

const targets = {
    components: [{ id: "c1", name: "Red, folio 12r" }],
    samples: [{ id: "s1", name: "Sample one" }],
    component_types: [],
    colours: [],
};
const context = (options = {}) => ({
    options,
    targets,
    samples: { s1: "Sample one" },
});

describe("COLUMNS", () => {
    it("lists the ten columns of the table in order", () => {
        expect(COLUMNS.map((column) => column.key)).toEqual([
            "code",
            "kind",
            "technique",
            "folio",
            "date",
            "files",
            "component",
            "sample",
            "position",
            "state",
        ]);
        expect(PAGE_SIZE).toBe(100);
        expect(bulkMax()).toBe(500);
    });

    it("takes the bulk limit from the server when it states one", () => {
        setFields({ bulk_max: 200 });
        expect(bulkMax()).toBe(200);
    });

    it("gives every field of the bulk bar an editor", () => {
        expect(BULK_FIELDS.every((field) => BULK_EDITORS[field])).toBe(true);
    });
});

describe("componentOf", () => {
    const options = {
        components: {
            "12r|red": { action: "existing", component: "c1" },
            "12r|blue": {
                action: "create",
                name: { en: "Blue", fr: "Bleu" },
                type: "t",
                colour: null,
            },
            "12r|gold": { action: "document" },
        },
    };

    it("names an existing component", () => {
        expect(componentOf(row(1), options, targets)).toEqual({
            kind: "existing",
            key: "12r|red",
            label: "Red, folio 12r",
        });
    });

    it("says a component is to be created, in the page language", () => {
        const blue = row(2, {
            group: "12r|blue",
            cells: { ...row(2).cells, word: c("Blue") },
        });
        expect(componentOf(blue, options, targets)).toMatchObject({
            kind: "create",
            label: "to create: Blue",
        });
        mocked.default.activeLanguage = "fr";
        expect(componentOf(blue, options, targets).label).toBe(
            "to create: Bleu",
        );
    });

    it("says whole document for a decision and for a row with no word", () => {
        const gold = row(3, {
            group: "12r|gold",
            cells: { ...row(3).cells, word: c("gold") },
        });
        expect(componentOf(gold, options, targets)).toMatchObject({
            kind: "document",
            label: "Whole document",
        });
        const none = row(4, { group: null, cells: { code: c("A") } });
        expect(componentOf(none, options, targets)).toMatchObject({
            kind: "document",
            key: null,
        });
    });

    it("says to choose when the group has no decision, under the key the server gave", () => {
        const green = row(5, {
            group: "-|vert",
            cells: { ...row(5).cells, word: c("  VÉRT "), folio: undefined },
        });
        expect(componentOf(green, options, targets)).toEqual({
            kind: "pending",
            key: "-|vert",
            label: "to choose",
        });
    });

    it("reads the group off the row, never off its cells", () => {
        const moved = row(7, { group: "40v|gold" });
        expect(componentOf(moved, options, targets)).toEqual({
            kind: "pending",
            key: "40v|gold",
            label: "to choose",
        });
    });

    it("leaves an existing analysis's component unchanged", () => {
        const existing = row(6, { origin: "existing", group: null });
        expect(componentOf(existing, options, targets)).toMatchObject({
            kind: "unchanged",
        });
    });

    it("falls back when the chosen component is not in the list", () => {
        const stale = {
            components: {
                "12r|red": { action: "existing", component: "gone" },
            },
        };
        expect(componentOf(row(1), stale, targets).label).toBe(
            "a component of the document",
        );
    });
});

describe("stateBadge", () => {
    it("tells a row to create from one already in the database", () => {
        expect(stateBadge(row(1)).key).toBe("create");
        expect(stateBadge(row(1)).label).toBe("To create");
        expect(stateBadge(row(1, { origin: "existing" })).key).toBe("existing");
    });

    it("tells incomplete from in conflict", () => {
        expect(stateBadge(row(1, { state: "draft" })).key).toBe("incomplete");
        const conflicted = row(1, {
            state: "draft",
            cells: {
                ...row(1).cells,
                folio: c("12r", "read", { conflict: true }),
            },
        });
        expect(stateBadge(conflicted).key).toBe("conflict");
        expect(
            stateBadge({ ...conflicted, origin: "existing", state: "draft" })
                .key,
        ).toBe("conflict");
    });

    it("carries the server's label of a failure", () => {
        const failed = row(1, {
            state: "failed",
            error: { code: "write_failed", label: "The write failed." },
        });
        expect(stateBadge(failed)).toEqual({
            key: "failed",
            label: "Recording failed",
            error: "The write failed.",
            css: "mf-badge mf-b-failed",
        });
        expect(stateBadge(row(1, { state: "written" })).key).toBe("written");
        expect(stateBadge(row(1, { state: "kept" })).key).toBe("kept");
        expect(stateBadge(row(1, { state: "undone" })).key).toBe("undone");
    });
});

describe("rowView positions", () => {
    it("shows « n positions » in the position cell when the row holds two or more", () => {
        const view = rowView(
            row(1, { placement: "placed", positions: 2 }),
            context(),
        );
        expect(view.cells.find((cell) => cell.column === "position").text).toBe(
            "2 positions",
        );
    });
});

describe("rowView gathered positions", () => {
    const text = (extra) =>
        rowView(
            row(1, { placement: "placed", positions: 3, ...extra }),
            context(),
        ).cells.find((cell) => cell.column === "position").text;

    it("adds the check at Location to the position cell of a joined row that gathered positions", () => {
        expect(
            text({
                placement: "to_check",
                grouping: { count: 2, by: "hand", positions_gathered: true },
            }),
        ).toBe("3 positions gathered: check them at « Location »");
        expect(
            text({
                grouping: { count: 2, by: "hand", positions_gathered: true },
            }),
        ).toBe("3 positions gathered: check them at « Location »");
        expect(
            text({
                grouping: { count: 2, by: "hand", positions_gathered: false },
            }),
        ).toBe("3 positions");
        expect(text({})).toBe("3 positions");
    });
});

describe("rowView", () => {
    it("builds one cell per column, with text, degree and editability", () => {
        const view = rowView(row(1), context());
        expect(view.id).toBe("r1");
        expect(view.cells.map((cell) => cell.column)).toEqual(
            COLUMNS.map((column) => column.key),
        );
        const technique = view.cells.find(
            (cell) => cell.column === "technique",
        );
        expect(technique).toMatchObject({
            field: "technique",
            text: "FORS",
            degree: "read",
            editor: "technique",
            conflict: false,
        });
        const kind = view.cells.find((cell) => cell.column === "kind");
        expect(kind).toMatchObject({
            text: "Point measurement",
            field: "type",
            editor: "type",
        });
        const files = view.cells.find((cell) => cell.column === "files");
        expect(files.text).toBe("1");
        const component = view.cells.find(
            (cell) => cell.column === "component",
        );
        expect(component).toMatchObject({ field: "word", editor: "text" });
        const position = view.cells.find((cell) => cell.column === "position");
        expect(position).toMatchObject({ text: "to place", editor: "none" });
        const stored = rowView(row(1, { placement: "stored" }), context());
        expect(
            stored.cells.find((cell) => cell.column === "position").text,
        ).toBe("recorded");
    });

    it("gives the sample cell the input of its checkbox, unchecked when nothing is stated", () => {
        const sample = (cells) =>
            rowView(
                row(1, { cells: { ...row(1).cells, ...cells } }),
                context(),
            ).cells.find((cell) => cell.column === "sample");
        expect(sample({}).sample).toBe("no");
        expect(sample({ sample: c(false) }).sample).toBe("no");
        expect(sample({ sample: c(true) }).sample).toBe("yes");
        expect(sample({ sample: c({ resource: "s1" }) }).sample).toBe("s1");
        expect(
            rowView(row(1), context()).cells.find((x) => x.column === "code")
                .sample,
        ).toBeNull();
    });

    it("keeps a value from a file as text and marks a written row fixed", () => {
        const hostile = row(1, {
            state: "written",
            cells: { ...row(1).cells, code: c("<img src=x onerror=1>") },
        });
        const view = rowView(hostile, context());
        expect(view.cells[0].text).toBe("<img src=x onerror=1>");
        expect(view.fixed).toBe(true);
        expect(rowView(row(2), context()).fixed).toBe(false);
        expect(rowView(row(2, { state: "failed" }), context()).fixed).toBe(
            false,
        );
    });
});

describe("sortRows", () => {
    const views = [
        rowView(
            row(2, { cells: { ...row(2).cells, code: c("FORS10") } }),
            context(),
        ),
        rowView(
            row(1, { cells: { ...row(1).cells, code: c("FORS9") } }),
            context(),
        ),
        rowView(
            row(3, { cells: { ...row(3).cells, code: undefined } }),
            context(),
        ),
    ];

    it("keeps the server's order without a column", () => {
        expect(sortRows(views, null).map((v) => v.id)).toEqual([
            "r2",
            "r1",
            "r3",
        ]);
    });

    it("sorts text by natural order, empty values last in both directions", () => {
        expect(
            sortRows(views, { column: "code", direction: "asc" }).map(
                (v) => v.id,
            ),
        ).toEqual(["r1", "r2", "r3"]);
        expect(
            sortRows(views, { column: "code", direction: "desc" }).map(
                (v) => v.id,
            ),
        ).toEqual(["r2", "r1", "r3"]);
    });

    it("sorts the files by number and does not touch its input", () => {
        const many = [
            rowView(row(1, { files: [] }), context()),
            rowView(row(2), context()),
            rowView(
                row(3, {
                    files: [
                        { id: "a", name: "a" },
                        { id: "b", name: "b" },
                    ],
                }),
                context(),
            ),
        ];
        expect(
            sortRows(many, { column: "files", direction: "desc" }).map(
                (v) => v.id,
            ),
        ).toEqual(["r3", "r2", "r1"]);
        expect(many.map((v) => v.id)).toEqual(["r1", "r2", "r3"]);
    });
});

describe("filterRows", () => {
    const views = [
        rowView(row(1), context()),
        rowView(row(2, { state: "draft" }), context()),
        rowView(
            row(3, {
                cells: { ...row(3).cells, code: c("IRTF7"), folio: c("40v") },
            }),
            context(),
        ),
    ];

    it("keeps every row for all and for an empty search", () => {
        expect(filterRows(views, { state: "all", text: "" })).toHaveLength(3);
        expect(filterRows(views, {})).toHaveLength(3);
    });

    it("filters by state badge", () => {
        expect(
            filterRows(views, { state: "incomplete", text: "" }).map(
                (v) => v.id,
            ),
        ).toEqual(["r2"]);
        expect(
            filterRows(views, { state: "create", text: "" }).map((v) => v.id),
        ).toEqual(["r1", "r3"]);
    });

    it("searches code, folio, file names and words, ignoring case and accents", () => {
        expect(filterRows(views, { text: "irtf" }).map((v) => v.id)).toEqual([
            "r3",
        ]);
        expect(filterRows(views, { text: "40V" }).map((v) => v.id)).toEqual([
            "r3",
        ]);
        expect(filterRows(views, { text: "SCAN-2" }).map((v) => v.id)).toEqual([
            "r2",
        ]);
        expect(filterRows(views, { text: "red 12r" })).toHaveLength(2);
        expect(filterRows(views, { text: "nothing" })).toHaveLength(0);
    });

    it("counts every filter", () => {
        expect(filterCounts(views)).toEqual({
            all: 3,
            create: 2,
            existing: 0,
            incomplete: 1,
            conflict: 0,
            written: 0,
            failed: 0,
        });
        expect(STATE_FILTERS).toEqual(Object.keys(filterCounts([])));
    });
});

describe("pageOf", () => {
    const list = Array.from({ length: 250 }, (_, i) => ({ id: i }));

    it("cuts pages of 100", () => {
        const first = pageOf(list, 1);
        expect(first.rows).toHaveLength(100);
        expect(first).toMatchObject({
            page: 1,
            pages: 3,
            total: 250,
            from: 1,
            to: 100,
        });
        const last = pageOf(list, 3);
        expect(last.rows).toHaveLength(50);
        expect(last).toMatchObject({ from: 201, to: 250 });
    });

    it("clamps the page and handles an empty list", () => {
        expect(pageOf(list, 9).page).toBe(3);
        expect(pageOf(list, 0).page).toBe(1);
        expect(pageOf([], 1)).toMatchObject({
            rows: [],
            page: 1,
            pages: 1,
            total: 0,
            from: 0,
            to: 0,
        });
        expect(pageOf(list, 2, 10).rows[0].id).toBe(10);
    });
});

describe("bulkState", () => {
    it("counts what the bar may do to the selection", () => {
        const views = [
            rowView(row(1, { origin: "typed" }), context()),
            rowView(row(2), context()),
            rowView(row(3, { origin: "typed", state: "written" }), context()),
        ];
        expect(bulkState(views, true)).toEqual({
            count: 3,
            copy: true,
            removable: 1,
        });
        expect(bulkState(views, false)).toEqual({
            count: 3,
            copy: false,
            removable: 0,
        });
        expect(
            bulkState([rowView(row(3, { state: "written" }), context())], true),
        ).toEqual({ count: 1, copy: false, removable: 0 });
    });
});

describe("the analysis type column", () => {
    const kindOf = (data) =>
        rowView(row(1, data), context()).cells.find(
            (cell) => cell.column === "kind",
        );

    it("names the three types and reads an older answer's kind", () => {
        expect(kindOf({ type: "chemical_imaging" }).text).toBe(
            "Chemical imaging",
        );
        expect(kindOf({ type: "macro_micro" }).text).toBe(
            "Macro/micro imaging",
        );
        expect(kindOf({ kind: "imaging" }).text).toBe("Chemical imaging");
    });

    it("shows the provenance of the typed value when the row carries it", () => {
        expect(
            kindOf({ type: "point", cells: { type: c("point", "typed") } })
                .degree,
        ).toBe("typed");
    });

    it("is offered by the bulk bar", () => {
        expect(BULK_FIELDS).toContain("type");
        expect(BULK_EDITORS.type).toBe("type");
    });
});

describe("groupState", () => {
    const views = (...rows) => rows.map((r) => rowView(r, context()));

    it("is hidden below two checked rows and in a closed run", () => {
        expect(groupState(views(row(1)), true).visible).toBe(false);
        expect(groupState(views(row(1), row(2)), false).visible).toBe(false);
    });

    it("is enabled for rows of one type with at most one stored analysis", () => {
        const state = groupState(views(row(1), row(2)), true);
        expect(state).toMatchObject({
            visible: true,
            enabled: true,
            reason: "",
        });
        expect(state.title).toContain("the first keeps its code");
        expect(
            groupState(views(row(1), row(2, { origin: "existing" })), true)
                .enabled,
        ).toBe(true);
    });

    it("stays visible and disabled with the reason for two types, a created row, two stored analyses", () => {
        const types = groupState(
            views(row(1), row(2, { type: "macro_micro" })),
            true,
        );
        expect(types).toMatchObject({ visible: true, enabled: false });
        expect(types.reason).toBe(
            "The checked measurements are not of the same analysis type.",
        );
        expect(
            groupState(views(row(1), row(2, { state: "written" })), true)
                .reason,
        ).toBe("A measurement already created cannot be grouped.");
        expect(
            groupState(
                views(
                    row(1, { origin: "existing", analysis_id: "a1" }),
                    row(2, { origin: "existing", analysis_id: "a2" }),
                ),
                true,
            ).reason,
        ).toBe("Two analyses already recorded cannot be grouped into one.");
    });

    it("counts distinct stored analyses, not rows that came from one", () => {
        const one = (n) => row(n, { origin: "existing", analysis_id: "a1" });
        expect(groupState(views(one(1), one(2)), true).enabled).toBe(true);
    });
});

describe("groupState for a row added by hand", () => {
    it("is disabled with its reason", () => {
        const views = [row(1), row(2, { origin: "typed" })].map((r) =>
            rowView(r, context()),
        );
        expect(groupState(views, true)).toMatchObject({
            enabled: false,
            reason: "A measurement added by hand cannot be grouped.",
        });
    });
});

describe("the badge of a grouped row", () => {
    const group = { count: 3, names: ["Fe.png", "Cu.png"], by: "hand" };

    it("carries the grouping of the row, none for a plain row", () => {
        expect(rowView(row(1, { grouping: group }), context()).grouped).toEqual(
            group,
        );
        expect(rowView(row(1), context()).grouped).toBeNull();
        expect(
            rowView(row(1, { grouping: null }), context()).grouped,
        ).toBeNull();
    });

    it("carries a group of one file, a hand group included", () => {
        const one = { count: 1, names: ["Fe.png"], by: "hand" };
        expect(rowView(row(1, { grouping: one }), context()).grouped).toEqual(
            one,
        );
        expect(groupBadgeText(one)).toBe("1 file");
    });

    it("reads the type cell of a stored analysis as not editable", () => {
        const editor = (r) =>
            rowView(r, context()).cells.find((c) => c.field === "type").editor;
        expect(editor(row(1))).not.toBe("none");
        expect(editor(row(1, { analysis_id: "a-1" }))).toBe("none");
    });

    it("words the count and the title by origin", () => {
        expect(groupBadgeText(group)).toBe("3 files");
        expect(groupTitle(group)).toBe("Grouped by hand: Fe.png, Cu.png");
        expect(groupTitle({ ...group, by: "folder" })).toBe(
            "Grouped automatically (folder): Fe.png, Cu.png",
        );
    });

    it("keeps the component key in `group`, apart from the grouping", () => {
        expect(componentOf(row(1, { grouping: group }), {}, targets).key).toBe(
            "12r|red",
        );
    });
});

describe("texts", () => {
    it("counts the measurements of the status line", () => {
        const views = [
            rowView(row(1), context()),
            rowView(row(2, { origin: "existing" }), context()),
            rowView(row(3), context()),
        ];
        expect(statusText(views)).toBe(
            "3 measurements: 2 to create, 1 already recorded",
        );
        expect(statusText(views.slice(0, 1))).toBe(
            "1 measurement: 1 to create, 0 already recorded",
        );
    });

    it("counts as to create only the ready rows, not drafts or conflicts", () => {
        const views = [
            rowView(row(1), context()),
            rowView(row(2, { state: "draft", missing: ["code"] }), context()),
            rowView(
                row(3, { state: "draft", cells: { code: { conflict: true } } }),
                context(),
            ),
            rowView(row(4, { origin: "existing" }), context()),
        ];
        expect(statusText(views)).toBe(
            "4 measurements: 1 to create, 1 already recorded",
        );
    });

    it("counts the written rows apart from those still to create", () => {
        const views = [
            rowView(row(1, { state: "written" }), context()),
            rowView(row(2, { state: "written" }), context()),
            rowView(row(3), context()),
        ];
        expect(statusText(views)).toBe(
            "3 measurements: 1 to create, 0 already recorded · recorded: 2",
        );
    });

    it("says how many components are left to choose", () => {
        expect(chooseText(0)).toBe("Every component is chosen");
        expect(chooseText(1)).toBe("1 component to choose");
        expect(chooseText(4)).toBe("4 components to choose");
    });

    it("says why the table is not shown and where to go", () => {
        expect(stepNote({ step: "data", key: "collecting" })).toMatchObject({
            step: "data",
        });
        expect(stepNote({ step: "data", key: "collecting" }).text).toMatch(
            /not been read/,
        );
        expect(stepNote({ step: "data", key: "preparing" }).text).toMatch(
            /being read/,
        );
        expect(stepNote({ step: "data", key: "no_rows" }).text).toMatch(
            /no measurement/,
        );
        expect(stepNote({ step: "create", key: "undoing" }).text).toMatch(
            /being deleted/,
        );
        expect(stepNote({ step: "document", key: "undone" }).text).toMatch(
            /deleted/,
        );
        expect(stepNote({ step: "document", key: "gone" }).text).toMatch(
            /no longer exists/,
        );
        expect(stepNote(null)).toBeNull();
        expect(stepNote({ step: "data", key: "surprise" }).text).toBe("");
    });
});

describe("tableValue", () => {
    it("keeps the run, its rows and the ones ready", () => {
        expect(
            tableValue("r1", { rowTotals: { total: 12, ready: 9 } }),
        ).toEqual({ run_id: "r1", rows: 12, ready: 9 });
        expect(tableValue("r1", null)).toEqual({
            run_id: "r1",
            rows: 0,
            ready: 0,
        });
    });
});

describe("the files cell of an imaging row", () => {
    it("counts its images and frames, and keeps the plain count of a point", () => {
        const imaging = rowView(
            row(2, {
                kind: "imaging",
                files: [{ id: "a", name: "a.tif", nature: "image" }],
                cells: { position: { value: { frames: [{}, {}] } } },
            }),
            context(),
        );
        expect(imaging.cells.find((cell) => cell.column === "files").text).toBe(
            "1 image, 2 frames",
        );
        expect(imaging.files).toBe(1);
        const point = rowView(row(1), context());
        expect(point.cells.find((cell) => cell.column === "files").text).toBe(
            "1",
        );
    });
});

describe("the incomplete badge says what is missing", () => {
    const draft = (missing) => row(1, { state: "draft", missing });

    it("names the fields the server says are missing", () => {
        expect(stateBadge(draft(["date"])).label).toBe(
            "Incomplete: measurement date",
        );
        expect(stateBadge(draft(["code", "technique"])).label).toBe(
            "Incomplete: laboratory code, technique",
        );
        expect(stateBadge(draft(["date"])).key).toBe("incomplete");
    });

    it("says only « Incomplete » when the row carries no list", () => {
        expect(stateBadge(draft(undefined)).label).toBe("Incomplete");
        expect(stateBadge(draft([])).label).toBe("Incomplete");
    });

    it("leaves the filter chip's label alone", () => {
        expect(stateLabelOf("incomplete")).toBe("Incomplete");
    });
});

describe("selectAllCount", () => {
    const views = (n) => Array.from({ length: n }, (_, i) => ({ id: `r${i}` }));
    const all = views(146);
    const page = all.slice(0, 100);

    it("offers every row of the filter once the whole page is selected", () => {
        expect(selectAllCount(new Set(page.map((v) => v.id)), all, page)).toBe(
            146,
        );
    });

    it("offers nothing for a partial page, a single page or a selection of every row", () => {
        expect(selectAllCount(new Set(["r0"]), all, page)).toBe(0);
        expect(selectAllCount(new Set(all.map((v) => v.id)), all, page)).toBe(
            0,
        );
        expect(selectAllCount(new Set(page.map((v) => v.id)), page, page)).toBe(
            0,
        );
        expect(selectAllCount(new Set(), [], [])).toBe(0);
    });
});
