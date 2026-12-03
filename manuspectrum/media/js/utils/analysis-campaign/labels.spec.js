import { describe, expect, it } from "vitest";

import { columnLabel } from "./cells";
import { booleanLabel, fieldLabel, sourceLabel } from "./labels";
import { differenceRows } from "./plan";
import { formatValue } from "./to-decide";

const FIELDS = [
    "code",
    "technique",
    "folio",
    "date",
    "word",
    "sample",
    "point",
    "note",
    "position",
    "instrument",
    "file",
];
const SOURCES = [
    "existing",
    "typed",
    "table",
    "header",
    "name",
    "annotations",
    "images",
    "campaign",
];

describe("fieldLabel", () => {
    it("gives every field of the server one label of its own", () => {
        const labels = FIELDS.map(fieldLabel);
        expect(labels.every((label) => label && !FIELDS.includes(label))).toBe(
            true,
        );
        expect(new Set(labels).size).toBe(FIELDS.length);
    });

    it("names a field by the column of the table that shows it", () => {
        expect(
            ["code", "technique", "folio", "date", "word", "sample"].map(
                fieldLabel,
            ),
        ).toEqual([
            "Lab code",
            "Technique",
            "Folio or view",
            "Measurement date",
            "Component",
            "Sample taken",
        ]);
        expect(fieldLabel("position")).toBe("Position on the image");
    });

    it("names the fields of an analysis a plan compares", () => {
        expect(["date_end", "operators", "place"].map(fieldLabel)).toEqual([
            "End date",
            "Operators",
            "Place",
        ]);
    });

    it("calls the word the lab's word where the cell itself is edited or explained", () => {
        expect(fieldLabel("word", { cell: true })).toBe("Lab word");
        expect(fieldLabel("word")).toBe("Component");
        expect(fieldLabel("word", { cell: false })).toBe("Component");
        expect(columnLabel("component")).toBe("Component");
        expect(columnLabel("word", { cell: true })).toBe("Lab word");
        for (const field of ["code", "technique", "folio", "date", "sample"]) {
            expect(fieldLabel(field, { cell: true })).toBe(fieldLabel(field));
        }
    });

    it("gives a field it does not know back as written", () => {
        expect(fieldLabel("nope")).toBe("nope");
        expect(fieldLabel("constructor")).toBe("constructor");
    });
});

describe("sourceLabel", () => {
    it("gives the form with its article, as a sentence reads it", () => {
        expect(
            SOURCES.map((source) => sourceLabel(source, { article: true })),
        ).toEqual([
            "the stored analysis",
            "what you typed",
            "the table",
            "the file headers",
            "the file names",
            "the Annotate-On export",
            "the images",
            "the campaign",
        ]);
    });

    it("gives the bare word, none for a typed value", () => {
        expect(SOURCES.map((source) => sourceLabel(source))).toEqual([
            "existing analysis",
            "",
            "table",
            "file header",
            "file name",
            "annotation export",
            "image files",
            "campaign",
        ]);
    });

    it("gives a source it does not know back as written with its article, none bare", () => {
        expect(sourceLabel("nope", { article: true })).toBe("nope");
        expect(sourceLabel("nope")).toBe("");
    });
});

describe("booleanLabel", () => {
    it("says yes or no the way the table's cells do", () => {
        expect(booleanLabel(true)).toBe("yes");
        expect(booleanLabel(false)).toBe("no");
    });
});

describe("one word on every screen", () => {
    it("names a field alike in the table, the plan and the questions", () => {
        expect(columnLabel("date")).toBe(fieldLabel("date"));
        expect(columnLabel("component")).toBe(fieldLabel("word"));
        expect(columnLabel("word")).toBe(fieldLabel("word"));
        const [difference] = differenceRows(
            { rows: [{ row: "a", differences: [{ field: "date" }] }] },
            [],
        );
        expect(difference.label).toBe(fieldLabel("date"));
    });

    it("says a boolean alike in a cell and in a question", () => {
        expect(formatValue(true)).toBe(booleanLabel(true));
        expect(formatValue(false)).toBe(booleanLabel(false));
    });
});
