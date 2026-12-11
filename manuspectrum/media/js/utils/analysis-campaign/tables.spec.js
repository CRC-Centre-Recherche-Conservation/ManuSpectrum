import { describe, expect, it } from "vitest";

import { columnBody, columnChoices, headerBody, tableView } from "./tables";

const table = (extra = {}) => ({
    item: "i1",
    name: "t.xlsx",
    header_line: 2,
    line_numbers: [1, 2, 3],
    lines: [
        ["Title of the sheet", "", ""],
        ["Code", "Date", "Spot"],
        ["X01", "02/2026", "p1"],
    ],
    columns: [
        { header: "Code", key: "Code", field: "code", ignored: false },
        { header: "Date", key: "Date", field: "date", ignored: false },
        { header: "Spot", key: "Spot", field: null, ignored: false },
        { header: "Remark", key: "Remark", field: null, ignored: true },
        { header: "L".repeat(80), key: null, field: null, ignored: false },
    ],
    recognised: 2,
    total: 5,
    ...extra,
});

describe("tableView of a table none of whose columns is known", () => {
    it("says what that means instead of 0 columns recognised", () => {
        expect(tableView(table({ recognised: 0, total: 5 })).summary).toBe(
            "No known column: this file is not a table of measurements or the campaign's table to fill in",
        );
        expect(tableView(table({ recognised: 0, total: 0 })).summary).toBe(
            "0 columns recognised out of 0",
        );
    });
});

describe("tableView", () => {
    it("lays the first lines with their sheet numbers and marks the header line", () => {
        const v = tableView(table());
        expect(v.name).toBe("t.xlsx");
        expect(v.lines.map((l) => [l.number, l.header, l.selectable])).toEqual([
            [1, false, true],
            [2, true, true],
            [3, false, true],
        ]);
        expect(v.lines[1].cells).toEqual(["Code", "Date", "Spot"]);
        expect(v.summary).toBe("2 columns recognised out of 5");
        expect(v.error).toBeNull();
    });

    it("only offers the lines a decision may name (1 to 20)", () => {
        const v = tableView(
            table({ line_numbers: [19, 20, 21], header_line: 19 }),
        );
        expect(v.lines.map((l) => l.selectable)).toEqual([true, true, false]);
    });

    it("gives each column its status, its field and whether a decision can name it", () => {
        const v = tableView(table());
        expect(
            v.columns.map((c) => [c.status, c.fieldLabel, c.choosable]),
        ).toEqual([
            ["mapped", "Laboratory code", true],
            ["mapped", "Measurement date", true],
            ["unknown", "", true],
            ["ignored", "", true],
            ["unknown", "", false],
        ]);
        expect(v.columns[2].choice).toBe("");
        expect(v.columns[0].choice).toBe("code");
        expect(v.columns[3].choice).toBe("ignore");
    });

    it("says why a table could not be read, and shows no line for it", () => {
        const v = tableView({
            item: "i2",
            name: "bad.xlsx",
            error: "table_too_long",
            header_line: null,
            line_numbers: [],
            lines: [],
            columns: [],
            recognised: 0,
            total: 0,
        });
        expect(v.error).toBe("table_too_long");
        expect(v.errorText).toBe("This table has too many lines to be read.");
        expect(v.lines).toEqual([]);
        expect(v.summary).toBeNull();
        expect(
            tableView({ ...table(), error: "something_new" }).errorText,
        ).toBe("This table could not be read.");
    });
});

describe("decision bodies", () => {
    it("headerBody names the table by its item and the line as a string", () => {
        expect(headerBody({ item: 41, name: "t.xlsx" }, 3)).toEqual({
            kind: "table_header",
            key: 41,
            action: "set",
            value: "3",
        });
    });

    it("headerBody tells apart two tables of one name", () => {
        const one = headerBody({ item: 41, name: "t.xlsx" }, 2).key;
        const other = headerBody({ item: 42, name: "t.xlsx" }, 2).key;
        expect(one).not.toEqual(other);
    });

    it("columnBody maps through the key, ignores, or sends nothing", () => {
        const [code, , , , long] = tableView(table()).columns;
        expect(columnBody(code, "word")).toEqual({
            kind: "unknown_column",
            key: "Code",
            action: "map",
            value: "word",
        });
        expect(columnBody(code, "ignore")).toEqual({
            kind: "unknown_column",
            key: "Code",
            action: "ignore",
        });
        expect(columnBody(code, "")).toBeNull();
        expect(columnBody(long, "word")).toBeNull();
    });
});

describe("columnChoices", () => {
    it("offers every field a column can be placed on, then leaving it out", () => {
        const choices = columnChoices();
        expect(choices[0]).toEqual({ value: "code", text: "Laboratory code" });
        expect(choices.map((c) => c.value)).not.toContain("position");
        expect(choices[choices.length - 1]).toEqual({
            value: "ignore",
            text: "Ignore this column",
        });
    });
});
