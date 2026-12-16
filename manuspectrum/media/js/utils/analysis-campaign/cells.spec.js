import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    ANALYSIS_TYPES,
    cellOf,
    cellText,
    columnLabel,
    dateProblem,
    degreeOf,
    editorOf,
    inputOf,
    rowCode,
    sampleChoice,
    sampleInput,
    sampleInputOf,
    sampleOn,
    sampleOptions,
    techniqueChoices,
    typeChoices,
    typeOf,
    typeText,
    typedOf,
    undoGroups,
    valueToSend,
    whyHead,
    whyLines,
} from "./cells";
import {
    resetReference,
    setFields,
    setTechniques,
} from "../measurement-files/reference";

const FAMILIES = {
    fors: { en: "FORS", fr: "FORS" },
    xrf: { en: "XRF", fr: "XRF" },
    mass_spec: { en: "Mass spectrometry", fr: "Spectrométrie de masse" },
};
const ITEMS = [
    {
        id: "item-xrf",
        labels: { en: "X-ray fluorescence", fr: "Fluorescence X" },
        family: "xrf",
    },
    {
        id: "item-fors",
        labels: { en: "Fibre optics reflectance", fr: "Réflectance" },
        family: "fors",
    },
];

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
    resetReference();
    setFields({ families: FAMILIES });
});

const cell = (value, degree = "read", extra = {}) => ({
    value,
    degree,
    source: "name",
    conflict: false,
    ...extra,
});

describe("editorOf", () => {
    it.each([
        ["code", "text"],
        ["word", "text"],
        ["point", "text"],
        ["note", "text"],
        ["technique", "technique"],
        ["folio", "folio"],
        ["date", "date"],
        ["sample", "sample"],
        ["type", "type"],
        ["position", "none"],
        ["instrument", "none"],
        ["file", "none"],
        ["unknown", "none"],
    ])("%s is edited as %s", (field, editor) => {
        expect(editorOf(field)).toBe(editor);
    });
});

describe("the analysis type", () => {
    it("lists the three types with their words", () => {
        expect(ANALYSIS_TYPES).toEqual([
            "point",
            "chemical_imaging",
            "macro_micro",
        ]);
        expect(typeChoices().map((choice) => choice.label)).toEqual([
            "Point measurement",
            "Chemical imaging",
            "Macro/micro imaging",
        ]);
        expect(typeText("other")).toBe("other");
    });

    it("reads the row's type, else its kind", () => {
        expect(typeOf({ type: "macro_micro", kind: "imaging" })).toBe(
            "macro_micro",
        );
        expect(typeOf({ kind: "imaging" })).toBe("chemical_imaging");
        expect(typeOf({ kind: "point" })).toBe("point");
    });

    it("carries the row's type in the cell of the field `type`, keeping the typed degree", () => {
        const row = {
            type: "macro_micro",
            cells: { type: { value: "point", degree: "typed" } },
        };
        expect(cellOf(row, "type")).toEqual({
            value: "macro_micro",
            degree: "typed",
        });
        expect(cellOf({ kind: "point", cells: {} }, "type").value).toBe(
            "point",
        );
        expect(cellText("type", { value: "chemical_imaging" })).toBe(
            "Chemical imaging",
        );
        expect(columnLabel("kind")).toBe("Analysis type");
        expect(columnLabel("type")).toBe("Analysis type");
    });
});

describe("degreeOf", () => {
    it("names the four degrees and an empty cell", () => {
        expect(degreeOf(cell("a", "read"))).toBe("read");
        expect(degreeOf(cell("a", "deduced"))).toBe("deduced");
        expect(degreeOf(cell("a", "assumed"))).toBe("assumed");
        expect(degreeOf(cell("a", "typed"))).toBe("typed");
        expect(degreeOf(cell(null, null))).toBe("empty");
        expect(degreeOf(undefined)).toBe("empty");
        expect(degreeOf(cell("a", "surprise"))).toBe("empty");
    });
});

describe("cellText", () => {
    it("shows a family by its label and a folio as stored", () => {
        expect(cellText("technique", cell("fors"))).toBe("FORS");
        expect(cellText("technique", cell("mass_spec"))).toBe(
            "Mass spectrometry",
        );
        expect(cellText("folio", cell("12r"))).toBe("12r");
    });

    it("shows a day, a span, and a span of one day as a day", () => {
        expect(cellText("date", cell("2026-02-03"))).toBe("2026-02-03");
        expect(
            cellText("date", cell({ start: "2026-02-03", end: "2026-02-05" })),
        ).toBe("2026-02-03 – 2026-02-05");
        expect(
            cellText("date", cell({ start: "2026-02-03", end: "2026-02-03" })),
        ).toBe("2026-02-03");
    });

    it("shows the sample as yes, no or the name of an existing one", () => {
        expect(cellText("sample", cell(true))).toBe("yes");
        expect(cellText("sample", cell(false))).toBe("no");
        expect(
            cellText("sample", cell({ resource: "s1" }), {
                samples: { s1: "Sample 1" },
            }),
        ).toBe("Sample 1");
        expect(cellText("sample", cell({ resource: "s2" }), {})).toBe(
            "an existing sample",
        );
        expect(cellText("sample", undefined)).toBe("");
    });

    it("says how many positions a placed cell holds from two, from the row's count or the cell", () => {
        const pt = {
            image: "i",
            width: 1,
            height: 1,
            x: 0,
            y: 0,
            shape: "point",
        };
        const many = cell({ frames: [pt, { ...pt, x: 1 }] }, "typed");
        expect(cellText("position", many)).toBe("2 positions");
        expect(cellText("position", cell(pt, "typed"), { positions: 3 })).toBe(
            "3 positions",
        );
        expect(cellText("position", cell(pt, "typed"), { positions: 1 })).toBe(
            "placed",
        );
        expect(cellText("position", cell(pt, "typed"))).toBe("placed");
    });

    it("says the positions were gathered by a join and to check them at Location, whatever the placement state, in one sentence", () => {
        const pt = {
            image: "i",
            width: 1,
            height: 1,
            x: 0,
            y: 0,
            shape: "point",
        };
        const many = cell({ frames: [pt, { ...pt, x: 1 }, { ...pt, x: 2 }] });
        expect(
            cellText("position", many, {
                gathered: true,
                placement: "to_check",
            }),
        ).toBe("3 positions gathered: check them at « Location »");
        expect(
            cellText("position", many, {
                gathered: true,
                placement: "placed",
            }),
        ).toBe("3 positions gathered: check them at « Location »");
        expect(cellText("position", many, { gathered: false })).toBe(
            "3 positions",
        );
        expect(cellText("position", cell(pt), { gathered: true })).toBe(
            "placed",
        );
    });

    it("says the placement state of the position cell", () => {
        const placed = {
            image: "i",
            width: 1,
            height: 1,
            x: 0,
            y: 0,
            shape: "point",
        };
        expect(cellText("position", cell(placed, "typed"))).toBe("placed");
        expect(
            cellText(
                "position",
                cell(placed, "read", { source: "annotations" }),
            ),
        ).toBe("to check");
        expect(cellText("position", cell({ shape: "none" }, "typed"))).toBe(
            "no position",
        );
        expect(cellText("position", undefined)).toBe("to place");
        expect(cellText("position", cell(null, null))).toBe("to place");
    });

    it("follows the placement the server gave the row", () => {
        const none = cell(null, null);
        for (const [placement, text] of [
            ["to_place", "to place"],
            ["placed", "placed"],
            ["to_check", "to check"],
            ["none", "no position"],
            ["stored", "recorded"],
        ]) {
            expect(cellText("position", none, { placement })).toBe(text);
        }
    });

    it("joins the words and keeps a text as it is, markup included", () => {
        expect(cellText("word", cell(["red", "blue"]))).toBe("red, blue");
        expect(cellText("code", cell("<b>=1+1</b>"))).toBe("<b>=1+1</b>");
        expect(cellText("code", undefined)).toBe("");
    });
});

describe("valueToSend", () => {
    it("trims a text and sends null for nothing", () => {
        expect(valueToSend("code", "  FORS40 ")).toBe("FORS40");
        expect(valueToSend("code", "   ")).toBeNull();
        expect(valueToSend("folio", " 12r ")).toBe("12r");
        expect(valueToSend("technique", "")).toBeNull();
        expect(valueToSend("technique", "xrf")).toBe("xrf");
    });

    it("sends a day, or a span only when the end differs", () => {
        expect(valueToSend("date", { start: "2026-02-03", end: "" })).toBe(
            "2026-02-03",
        );
        expect(
            valueToSend("date", { start: "2026-02-03", end: "2026-02-03" }),
        ).toBe("2026-02-03");
        expect(
            valueToSend("date", { start: "2026-02-03", end: "2026-02-05" }),
        ).toEqual({ start: "2026-02-03", end: "2026-02-05" });
        expect(valueToSend("date", { start: "", end: "2026-02-05" })).toBe(
            "2026-02-05",
        );
        expect(valueToSend("date", { start: "", end: "" })).toBeNull();
    });

    it("sends the sample as a boolean or the id of a stored one", () => {
        expect(valueToSend("sample", "yes")).toBe(true);
        expect(valueToSend("sample", "no")).toBe(false);
        expect(valueToSend("sample", "")).toBeNull();
        expect(valueToSend("sample", "s1")).toEqual({ resource: "s1" });
    });

    it("sends words as one text or a list", () => {
        expect(valueToSend("word", "red")).toBe("red");
        expect(valueToSend("word", "red; blue ;;")).toEqual(["red", "blue"]);
        expect(valueToSend("word", " ; ")).toBeNull();
    });
});

describe("inputOf", () => {
    it("gives the editor what the cell shows", () => {
        expect(inputOf("code", cell("A1"))).toBe("A1");
        expect(inputOf("code", undefined)).toBe("");
        expect(inputOf("word", cell(["red", "blue"]))).toBe("red; blue");
        expect(inputOf("technique", cell("fors"))).toBe("fors");
        expect(inputOf("date", cell("2026-02-03"))).toEqual({
            start: "2026-02-03",
            end: "",
        });
        expect(
            inputOf("date", cell({ start: "2026-02-03", end: "2026-02-05" })),
        ).toEqual({ start: "2026-02-03", end: "2026-02-05" });
        expect(inputOf("sample", cell(true))).toBe("yes");
        expect(inputOf("sample", cell(false))).toBe("no");
        expect(inputOf("sample", cell({ resource: "s1" }))).toBe("s1");
        expect(inputOf("sample", undefined)).toBe("");
    });
});

describe("typedOf", () => {
    it("knows an empty cell and a typed winner", () => {
        expect(typedOf(undefined)).toEqual({ known: true, value: null });
        expect(typedOf(cell(null, null))).toEqual({ known: true, value: null });
        expect(typedOf(cell("A1", "typed", { source: "typed" }))).toEqual({
            known: true,
            value: "A1",
        });
    });

    it("reads the typed claim when the claims are there", () => {
        const claims = [
            { value: "x", raw: "x", source: "existing", locator: "", rule: "" },
            { value: "y", raw: "y", source: "typed", locator: "", rule: "" },
        ];
        expect(
            typedOf(cell("x", "read", { source: "existing", claims })),
        ).toEqual({ known: true, value: "y" });
        expect(
            typedOf(
                cell("x", "read", { source: "existing", claims: [claims[0]] }),
            ),
        ).toEqual({ known: true, value: null });
    });

    it("does not know when an existing value may hide a typed one, or for words", () => {
        expect(typedOf(cell("x", "read", { source: "existing" }))).toEqual({
            known: false,
        });
        expect(
            typedOf(cell(["a", "b"], "typed", { source: "typed" }), "word"),
        ).toEqual({ known: false });
    });

    it("knows a value another source states cannot hide a typed one", () => {
        expect(typedOf(cell("x", "read", { source: "table" }))).toEqual({
            known: true,
            value: null,
        });
    });
});

describe("whyLines and whyHead", () => {
    const claims = [
        {
            value: "2026-02-03",
            raw: "03/02/2026",
            source: "header",
            locator: "scan.csv",
            rule: "day and month order read from the values",
        },
        {
            value: "2026-02",
            raw: "02/2026",
            source: "table",
            locator: "sheet 1, row 4",
            rule: "",
        },
    ];
    const row = {
        cells: {
            code: cell("FORS40"),
            date: cell("2026-02-03", "deduced", { source: "header", claims }),
        },
    };

    it("heads the lines with the field, the code and the degree", () => {
        expect(whyHead(row, "date")).toBe(
            "Measurement date of FORS40: deduced",
        );
        expect(whyHead({ cells: { code: cell("FORS40") } }, "word")).toBe(
            "Zone of FORS40: empty",
        );
        expect(whyHead({ cells: {} }, "technique")).toBe(
            "Technique of —: empty",
        );
    });

    it("gives one line per claim, the winner first, with source, place, raw and rule", () => {
        const lines = whyLines(row, "date");
        expect(lines).toHaveLength(2);
        expect(lines[0]).toMatchObject({ winner: true });
        expect(lines[0].text).toBe(
            "deduced · file header (scan.csv): “03/02/2026” — day and month order read from the values",
        );
        expect(lines[1]).toMatchObject({ winner: false });
        expect(lines[1].text).toBe("read · table (sheet 1, row 4): “02/2026”");
    });

    it("leaves out the source of a typed value and the place of a campaign one", () => {
        const typed = {
            cells: {
                code: cell("A"),
                code2: undefined,
                technique: cell("fors", "typed", {
                    source: "typed",
                    claims: [
                        {
                            value: "fors",
                            raw: "fors",
                            source: "typed",
                            locator: "typed",
                            rule: "",
                        },
                    ],
                }),
            },
        };
        expect(whyLines(typed, "technique")[0].text).toBe("entered: “fors”");
        const assumed = {
            cells: {
                date: cell("2026-02-03", "assumed", {
                    source: "campaign",
                    claims: [
                        {
                            value: "2026-02-03",
                            raw: "2026-02-03",
                            source: "campaign",
                            locator: "campaign",
                            rule: "",
                        },
                    ],
                }),
            },
        };
        expect(whyLines(assumed, "date")[0].text).toBe(
            "assumed · campaign: “2026-02-03”",
        );
    });

    it("adds a line when the sources disagree, and says an empty cell is empty", () => {
        const conflicted = {
            cells: {
                folio: cell("12r", "read", {
                    conflict: true,
                    claims: [
                        {
                            value: "12r",
                            raw: "12r",
                            source: "name",
                            locator: "a.csv",
                            rule: "",
                        },
                    ],
                }),
            },
        };
        const lines = whyLines(conflicted, "folio");
        expect(lines).toHaveLength(2);
        expect(lines[1]).toMatchObject({ conflict: true, winner: false });
        expect(whyLines({ cells: {} }, "folio")).toEqual([
            {
                text: "Nothing is known for this field yet.",
                winner: false,
                conflict: false,
            },
        ]);
    });

    it("returns no line while the claims are not loaded", () => {
        const bare = { cells: { folio: cell("12r") } };
        expect(whyLines(bare, "folio")).toBeNull();
    });
});

describe("columnLabel", () => {
    it("labels every column", () => {
        expect(columnLabel("component")).toBe("Component");
        expect(columnLabel("state")).toBe("Status");
        expect(columnLabel("nope")).toBe("nope");
    });
});

describe("the sample checkbox", () => {
    it("reads a cell as the input of the checkbox: an empty or « no » cell is unchecked", () => {
        expect(sampleInputOf(undefined)).toBe("no");
        expect(sampleInputOf(cell(null))).toBe("no");
        expect(sampleInputOf(cell(false))).toBe("no");
        expect(sampleInputOf(cell(true))).toBe("yes");
        expect(sampleInputOf(cell({ resource: "s1" }))).toBe("s1");
    });

    it("is checked for a new sample or a stored one, unchecked otherwise", () => {
        expect(["no", "", "yes", "s1"].map(sampleOn)).toEqual([
            false,
            false,
            true,
            true,
        ]);
    });

    it("sends false when unchecked, true for a new sample, the resource for a stored one", () => {
        const sent = (on, choice) =>
            valueToSend("sample", sampleInput(on, choice));
        expect(sent(false, "s1")).toBe(false);
        expect(sent(true, "")).toBe(true);
        expect(sent(true, "yes")).toBe(true);
        expect(sent(true, "s1")).toEqual({ resource: "s1" });
    });

    it("shows a new sample in the select unless a stored one is held", () => {
        expect(sampleChoice("yes")).toBe("yes");
        expect(sampleChoice("no")).toBe("yes");
        expect(sampleChoice("s1")).toBe("s1");
    });

    it("offers no choice without a stored sample, else a new one first and each stored one", () => {
        expect(sampleOptions()).toEqual([]);
        expect(sampleOptions([])).toEqual([]);
        expect(
            sampleOptions([{ id: "s1", name: "Sample one" }]).map((c) => [
                c.value,
                c.label,
            ]),
        ).toEqual([
            ["yes", "new sample"],
            ["s1", "Sample one"],
        ]);
    });
});

describe("techniqueChoices", () => {
    it("offers the technique list items in the server's order after an empty choice", () => {
        setTechniques({ items: ITEMS });
        expect(techniqueChoices()).toEqual([
            { value: "", label: "" },
            { value: "item-xrf", label: "X-ray fluorescence" },
            { value: "item-fors", label: "Fibre optics reflectance" },
        ]);
    });

    it("labels the items in the page language", () => {
        mocked.default.activeLanguage = "fr";
        setTechniques({ items: ITEMS });
        expect(techniqueChoices().map((c) => c.label)).toEqual([
            "",
            "Fluorescence X",
            "Réflectance",
        ]);
    });

    it("keeps a family the cell holds offered under its own word", () => {
        setTechniques({ items: ITEMS });
        expect(techniqueChoices("fors")[1]).toEqual({
            value: "fors",
            label: "FORS",
        });
        expect(techniqueChoices("item-xrf")).toHaveLength(3);
    });

    it("offers the families when the list could not be read", () => {
        expect(techniqueChoices().map((c) => c.value)).toEqual([
            "",
            "fors",
            "xrf",
            "mass_spec",
        ]);
    });
});

describe("a technique cell holding a list item", () => {
    it("shows the item's label, in the page language", () => {
        setTechniques({ items: ITEMS });
        expect(cellText("technique", cell("item-xrf"))).toBe(
            "X-ray fluorescence",
        );
        mocked.default.activeLanguage = "fr";
        expect(cellText("technique", cell("item-xrf"))).toBe("Fluorescence X");
        expect(valueToSend("technique", "item-xrf")).toBe("item-xrf");
    });
});

describe("undoGroups", () => {
    const view = (id, value, degree = "typed") => ({
        id,
        row: { cells: { folio: cell(value, degree, { source: "typed" }) } },
    });

    it("groups the rows by the typed value they held", () => {
        const found = undoGroups(
            [view("a", "12r"), view("b", "12v"), view("c", "12r")],
            "folio",
        );
        expect(found.undoable).toBe(true);
        expect(found.groups).toEqual([
            { ids: ["a", "c"], value: "12r" },
            { ids: ["b"], value: "12v" },
        ]);
    });

    it("is not undoable once a row's typed value cannot be told, and leaves that row out", () => {
        const stored = {
            id: "z",
            row: {
                cells: {
                    folio: cell("9v", "read", { source: "existing" }),
                },
            },
        };
        const found = undoGroups([view("a", "12r"), stored], "folio");
        expect(found.undoable).toBe(false);
        expect(found.groups).toEqual([{ ids: ["a"], value: "12r" }]);
    });
});

describe("rowCode", () => {
    it("reads the lab code of a row, empty when it has none", () => {
        expect(rowCode({ cells: { code: cell("FORS1") } })).toBe("FORS1");
        expect(rowCode({ cells: {} })).toBe("");
        expect(rowCode(null)).toBe("");
    });
});

describe("dateProblem", () => {
    it("accepts a day typed as YYYY-MM-DD, a span of two, and nothing", () => {
        expect(dateProblem({ start: "2026-05-01", end: "" })).toBeNull();
        expect(
            dateProblem({ start: "2026-05-01", end: "2026-05-03" }),
        ).toBeNull();
        expect(dateProblem({ start: "", end: "" })).toBeNull();
    });

    it("refuses what the editor produced from a date typed over the old one", () => {
        expect(dateProblem({ start: "2026-02-212026-05-01", end: "" })).toBe(
            "Type the date as YYYY-MM-DD, for example 2026-05-01.",
        );
        expect(dateProblem({ start: "", end: "05/01/2026" })).toContain(
            "YYYY-MM-DD",
        );
    });

    it("refuses a day the calendar does not have and an end before the start", () => {
        expect(dateProblem({ start: "2026-02-30", end: "" })).toContain(
            "YYYY-MM-DD",
        );
        expect(dateProblem({ start: "2026-05-03", end: "2026-05-01" })).toBe(
            "The end date is before the start date.",
        );
    });
});

describe("the rule of a claim in the « why » line", () => {
    const withRule = (rule) => ({
        ...cell("2026-02-03"),
        claims: [
            { value: "2026-02-03", raw: "03/02/2026", source: "name", rule },
        ],
    });
    const line = (rule) =>
        whyLines({ cells: { date: withRule(rule) } }, "date")[0].text;

    it("words a rule code, never printing the code", () => {
        expect(line("day_month_read")).toContain(
            "day and month order read from the values",
        );
        expect(line("day_month_unknown")).toContain(
            "day and month order unknown",
        );
        expect(line("day_month_read")).not.toContain("day_month_read");
    });

    it("words a rule code in the page's language", () => {
        mocked.default.translations = { acRuleDayMonthRead: "ordre lu" };
        expect(line("day_month_read")).toContain("ordre lu");
    });

    it("keeps a sentence an older server stored, and hides a code it does not know", () => {
        expect(line("day and month order unknown")).toContain(
            "day and month order unknown",
        );
        expect(line("some_new_code")).not.toContain("some_new_code");
    });
});
