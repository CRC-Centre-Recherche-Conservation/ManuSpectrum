import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {} },
}));

import {
    LIKE_FIELDS,
    fillChanges,
    valueChanges,
    fillPlan,
    fillValue,
    likeValues,
} from "./fill";

const view = (id, cells = {}, extra = {}) => ({
    id,
    fixed: false,
    row: { id, kind: "point", cells, ...extra },
});
const cell = (value) => ({ value, degree: "read", source: "name" });

const A = view("a", { folio: cell("12r") });
const B = view("b", { folio: cell("13v") });
const C = view("c", { folio: cell("14r") });
const D = view("d", { folio: cell("15v") }, {});
const ordered = [A, B, C, D];

describe("fillPlan", () => {
    it("copies the first selected row to the others when several are selected", () => {
        const plan = fillPlan(
            [B, A, C].sort((x, y) => x.id.localeCompare(y.id)),
            ordered,
        );
        expect(plan.source).toBe(A);
        expect(plan.targets).toEqual([B, C]);
    });

    it("takes the first checked row in table order as the model, whatever order the selection comes in", () => {
        const plan = fillPlan([C, A, B], ordered);
        expect(plan.source).toBe(A);
        expect(plan.targets).toEqual([B, C]);
    });

    it("offers nothing with one checked row, the row above is not a model", () => {
        expect(fillPlan([C], ordered)).toBeNull();
        expect(fillPlan([A], ordered)).toBeNull();
        expect(fillPlan([], ordered)).toBeNull();
        expect(fillPlan(null, ordered)).toBeNull();
    });

    it("reads an already created row as the model without ever writing into it", () => {
        const created = { ...A, fixed: true };
        const plan = fillPlan([created, B, C], [created, B, C, D]);
        expect(plan.source).toBe(created);
        expect(plan.targets).toEqual([B, C]);
    });

    it("has no plan when every other checked row is fixed", () => {
        const written = { ...B, fixed: true };
        expect(fillPlan([A, written], ordered)).toBeNull();
    });

    it("leaves a written target out and still fills the others", () => {
        const written = { ...B, fixed: true };
        const plan = fillPlan([A, written, C], ordered);
        expect(plan.targets).toEqual([C]);
    });
});

describe("fillValue", () => {
    it("reads the value the source shows, as the table sends it", () => {
        expect(fillValue("folio", A)).toBe("12r");
        expect(
            fillValue("word", view("w", { word: cell(["Red", "Blue"]) })),
        ).toEqual(["Red", "Blue"]);
        expect(
            fillValue(
                "sample",
                view("s", { sample: cell({ resource: "s1" }) }),
            ),
        ).toEqual({ resource: "s1" });
    });

    it("is null when the source holds nothing to copy, never a value that would clear the target", () => {
        expect(fillValue("folio", view("e", {}))).toBeNull();
        expect(
            fillValue(
                "date",
                view("c", { date: cell({ candidates: ["2026-01-01"] }) }),
            ),
        ).toBeNull();
    });
});

describe("likeValues", () => {
    it("lists the fields of a row to carry over, never its code nor its files", () => {
        expect(LIKE_FIELDS).toEqual([
            "date",
            "folio",
            "point",
            "word",
            "technique",
            "note",
        ]);
        const source = view("s", {
            code: cell("FORS1"),
            date: cell("2026-02-03"),
            folio: cell("12r"),
            point: cell("P3"),
            word: cell(["Red"]),
            technique: cell("fors"),
            note: cell("a note"),
            file: cell("x.csv"),
        });
        expect(likeValues(source)).toEqual([
            { field: "date", value: "2026-02-03" },
            { field: "folio", value: "12r" },
            { field: "point", value: "P3" },
            { field: "word", value: "Red" },
            { field: "technique", value: "fors" },
            { field: "note", value: "a note" },
        ]);
    });

    it("skips what the row holds no value for", () => {
        expect(likeValues(view("s", { folio: cell("12r") }))).toEqual([
            { field: "folio", value: "12r" },
        ]);
        expect(likeValues(view("s", {}))).toEqual([]);
    });
});

describe("fillChanges", () => {
    const typed = (value) => ({ value, degree: "typed", source: "typed" });
    const E = view("e", { folio: cell("12r") });
    const F = view("f", { folio: typed("20v") });
    const G = view("g", {});

    it("lists only the rows whose value would change, with the value to write", () => {
        const found = fillChanges("folio", A, [E, B, F, G]);
        expect(found.value).toBe("12r");
        expect(found.changing.map((v) => v.id)).toEqual(["b", "f", "g"]);
        expect(found.same).toBe(1);
    });

    it("counts the values read from files that would be replaced, not typed ones nor empty cells", () => {
        const found = fillChanges("folio", A, [E, B, F, G]);
        expect(found.replaced).toBe(1);
    });

    it("has nothing to write when the source holds no value", () => {
        const found = fillChanges("folio", G, [A, B]);
        expect(found.value).toBeNull();
        expect(found.changing).toEqual([]);
    });
});

describe("valueChanges", () => {
    const typed = (value) => ({ value, degree: "typed", source: "typed" });

    it("previews a value typed over rows, as fill-down does for a source", () => {
        const rows = [
            view("e", { folio: cell("12r") }),
            view("f", { folio: typed("20v") }),
            view("g", {}),
        ];
        const found = valueChanges("folio", "12r", rows);
        expect(found.changing.map((v) => v.id)).toEqual(["f", "g"]);
        expect(found.same).toBe(1);
        expect(valueChanges("folio", null, rows).changing).toEqual([]);
    });
});
