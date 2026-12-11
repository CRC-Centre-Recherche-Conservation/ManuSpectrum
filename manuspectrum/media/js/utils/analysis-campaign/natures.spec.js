import { describe, expect, it } from "vitest";

import { natureLines, statusLine } from "./natures";

const file = (id, nature, outcome) => ({ id, name: id, nature, outcome });
const row = (id, kind, files) => ({ id, kind, files });
const run = (counts = {}) => ({
    state: "review",
    counts: {
        measure: 0,
        image: 0,
        table: 0,
        annotations: 0,
        set_aside: 0,
        total: 0,
        ...counts,
    },
    rowTotals: { total: 0, ready: 0 },
});
const byKey = (lines) => Object.fromEntries(lines.map((l) => [l.key, l]));

describe("natureLines", () => {
    it("sorts a mixed deposit into one line per nature, with what became of it", () => {
        const rows = [
            row("r1", "point", [
                file("a", "measure", "csv"),
                file("b", "measure", "csv"),
                file("c", "measure", "raw_only"),
            ]),
            row("r2", "point", [file("d", "measure", "csv")]),
            row("r3", "imaging", [file("e", "image", "not_measure")]),
            row("r4", "imaging", []),
            row("r5", "point", []),
        ];
        const lines = natureLines(
            run({
                measure: 4,
                image: 28,
                table: 1,
                annotations: 1,
                set_aside: 3,
            }),
            rows,
            {
                unplaced: 21,
                aside: 15,
                tables: [{ recognised: 9, total: 12 }],
            },
        );
        expect(lines.map((l) => l.key)).toEqual([
            "measure",
            "image",
            "raw",
            "table",
            "annotations",
            "document",
            "aside",
            "unplaced",
        ]);
        const by = byKey(lines);
        expect(by.measure.count).toBe(3);
        expect(by.measure.label).toBe("3 readable spectra");
        expect(by.measure.result).toBe(
            "2 measurements (1 with several spectra)",
        );
        expect(by.image.label).toBe("28 images");
        expect(by.image.result).toBe("2 imaging acquisitions");
        expect(by.raw.label).toBe("1 raw file");
        expect(by.raw.result).toBe(
            "attached to their measurement without being read",
        );
        expect(by.table.label).toBe("1 table");
        expect(by.table.result).toBe("9 columns recognised out of 12");
        expect(by.annotations.label).toBe("1 Annotate-On export");
        expect(by.annotations.result).toBe("");
        expect(by.document.label).toBe("3 documents (not read)");
        expect(by.document.result).toBe("not read and not kept");
        // The documents set aside are in the aside list the server counts.
        expect(by.aside.count).toBe(12);
        expect(by.aside.label).toBe("12 files excluded");
        expect(by.aside.action).toBe("aside");
        expect(by.unplaced.label).toBe("21 files not linked to a measurement");
        expect(by.unplaced.action).toBe("unplaced");
    });

    it("says a table with no known column is not a table of measurements", () => {
        const lines = natureLines(run({ table: 1 }), [], {
            tables: [{ recognised: 0, total: 4 }],
        });
        expect(lines[0].result).toBe(
            "No known column: this file is not a table of measurements or the campaign's table to fill in",
        );
    });

    it("counts the tables the tables route lists, so a removed table leaves the line", () => {
        const kept = natureLines(run({ table: 2 }), [], {
            tables: [{ recognised: 3, total: 4 }],
        });
        expect(kept[0].label).toBe("1 table");
        expect(kept[0].result).toBe("3 columns recognised out of 4");
        const none = natureLines(run({ table: 1 }), [], { tables: [] });
        expect(none.map((l) => l.key)).toEqual([]);
    });

    it("leaves a nature out when none arrived and names no result it cannot count", () => {
        const lines = natureLines(run({ image: 2 }), [], {
            unplaced: 0,
            aside: 0,
            tables: [],
        });
        expect(lines.map((l) => l.key)).toEqual(["image"]);
        expect(lines[0].result).toBe("");
    });

    it("counts a repeat only for readable files of one row, never a raw file", () => {
        const rows = [
            row("r1", "point", [
                file("a", "measure", "csv"),
                file("b", "measure", "raw_only"),
            ]),
        ];
        const [line] = natureLines(run({ measure: 2 }), rows, {
            unplaced: 0,
            aside: 0,
            tables: [],
        });
        expect(line.result).toBe("1 measurement");
    });

    it("reads singular forms and does not break without tables, rows or files", () => {
        const lines = natureLines(run({ table: 1 }), null, {});
        expect(lines.map((l) => l.key)).toEqual(["table"]);
        expect(lines[0].result).toBe("");
    });
});

describe("statusLine", () => {
    it("says the files read and the measurements found", () => {
        expect(statusLine(run({ measure: 1, image: 1, total: 38 }), 12)).toBe(
            "38 files read · 12 measurements found",
        );
        expect(statusLine(run({ total: 1 }), 1)).toBe(
            "1 file read · 1 measurement found",
        );
    });

    it("counts the files of the last reading only while new files wait", () => {
        const waiting = { ...run({ total: 12 }), state: "review" };
        expect(statusLine(waiting, 11, 11)).toBe(
            "11 files read · 11 measurements found",
        );
        expect(statusLine(waiting, 11, null)).toBe(
            "12 files read · 11 measurements found",
        );
    });
});
