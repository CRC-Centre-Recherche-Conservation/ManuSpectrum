import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    FORMAT_INFO,
    formatLabel,
    countByFormat,
    labRows,
    labView,
    recognisedRows,
    recognisedTable,
} from "./recognised";
import { resetReference, setFields } from "./reference";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
    resetReference();
    setFields({
        families: {
            fors: { en: "FORS", fr: "FORS (fr)" },
            raman: { en: "Raman", fr: "Raman" },
        },
    });
});

let seq = 0;
const row = (extra) => ({
    id: `i${(seq += 1)}`,
    name: `f${seq}`,
    origin: "upload",
    format: null,
    outcome: "csv",
    cause: null,
    decision: "pending",
    paired_item_id: null,
    ...extra,
});

describe("formatLabel", () => {
    it("names a known format by its product and keeps an unknown one", () => {
        expect(formatLabel("elio_mca")).toBe("MCA (Elio)");
        expect(formatLabel("future_format")).toBe("future_format");
    });
});

describe("FORMAT_INFO", () => {
    it("names the ten formats, one without a reader", () => {
        expect(Object.keys(FORMAT_INFO).sort()).toEqual(
            [
                "opus",
                "asd",
                "galactic_spc",
                "bruker_spx",
                "mzxml",
                "elio_mca",
                "delimited",
                "amptek_mca",
                "renishaw_wdf",
                "csv",
            ].sort(),
        );
        const without = Object.entries(FORMAT_INFO)
            .filter(([, v]) => !v.reader)
            .map(([k]) => k);
        expect(without.sort()).toEqual(["renishaw_wdf"]);
        for (const { label, clue } of Object.values(FORMAT_INFO)) {
            expect(label).toHaveLength(2);
            expect(clue).toHaveLength(2);
        }
    });
});

describe("recognisedRows", () => {
    it("counts by format, sorted, and sets not-measure files aside", () => {
        const rows = [
            ...[1, 2, 3].map(() =>
                row({ format: "opus", content_family: "ftir" }),
            ),
            ...[1, 2].map(() => row({ format: "asd", content_family: "fors" })),
            row({ outcome: "not_measure" }),
        ];
        expect(recognisedRows(rows)).toEqual({
            formats: [
                { format: "opus", family: "ftir", count: 3 },
                { format: "asd", family: "fors", count: 2 },
            ],
            notMeasure: 1,
        });
    });

    it("breaks a tie by format and takes the most frequent family", () => {
        const rows = [
            row({ format: "mzxml", content_family: "xrf" }),
            row({ format: "asd", content_family: "fors" }),
            row({ format: "asd", content_family: "ftir" }),
            row({ format: "asd", content_family: "ftir" }),
            row({ format: "csv" }),
            row({ format: "csv" }),
            row({ format: "csv" }),
        ];
        const { formats } = recognisedRows(rows);
        expect(formats.map((f) => f.format)).toEqual(["asd", "csv", "mzxml"]);
        expect(formats[0].family).toBe("ftir");
        expect(formats[1].family).toBeNull();
    });
});

describe("labRows", () => {
    it("gives the four kinds", () => {
        const raw = row({ id: "raw", name: "x.wdf", format: "renishaw_wdf" });
        const csv = row({
            id: "csv",
            name: "x.csv",
            format: "csv",
            paired_item_id: "raw",
        });
        raw.paired_item_id = "csv";
        const rows = [
            row({
                name: "aside.csv",
                format: "csv",
                cause: "lab_csv_set_aside",
            }),
            row({
                name: "bad.csv",
                format: "csv",
                cause: "csv_contract",
                reason_label: "x is not ascending",
            }),
            row({
                name: "own.csv",
                format: "csv",
                decision: "ready",
            }),
            raw,
            csv,
        ];
        expect(labRows(rows)).toEqual([
            { names: ["aside.csv"], kind: "aside", reason: "" },
            {
                names: ["bad.csv"],
                kind: "refused",
                reason: "x is not ascending",
            },
            { names: ["own.csv"], kind: "ok", reason: "" },
            { names: ["x.wdf", "x.csv"], kind: "pair", reason: "" },
        ]);
    });

    it("names the raw file first when the CSV comes first", () => {
        const csv = row({
            id: "c",
            name: "x.csv",
            format: "csv",
            paired_item_id: "r",
        });
        const raw = row({
            id: "r",
            name: "x.wdf",
            format: "renishaw_wdf",
            paired_item_id: "c",
        });
        const out = labRows([csv, raw]);
        expect(out).toHaveLength(1);
        expect(out[0].names).toEqual(["x.wdf", "x.csv"]);
    });

    it("ignores a stored file and an undecided CSV", () => {
        const rows = [
            row({ origin: "stored", format: "csv", decision: "ready" }),
            row({ format: "csv", decision: "pending" }),
        ];
        expect(labRows(rows)).toEqual([]);
    });
});

describe("countByFormat", () => {
    it("lists formats by count then name, skipping rows without one", () => {
        const rows = [
            row({ format: "asd" }),
            row({ format: "opus" }),
            row({ format: "opus" }),
            row({ format: null }),
        ];
        expect(countByFormat(rows)).toEqual([
            ["opus", 2],
            ["asd", 1],
        ]);
    });
});

describe("recognisedTable", () => {
    const row = (extra) => ({
        id: "x",
        name: "n",
        format: null,
        content_family: null,
        outcome: "csv",
        ...extra,
    });

    it("names each format, its clue, its technique and its count", () => {
        const table = recognisedTable([
            row({ format: "asd", content_family: "fors" }),
            row({ format: "asd", content_family: "fors" }),
            row({ format: "csv" }),
            row({ format: "renishaw_wdf", content_family: "raman" }),
            row({ outcome: "not_measure" }),
        ]);
        expect(table.notMeasure).toBe(1);
        expect(table.rows[0]).toEqual({
            format: "asd",
            label: "ASD (FieldSpec)",
            clue: "Binary signature",
            reader: true,
            technique: "FORS",
            count: 2,
        });
        const csv = table.rows.find((r) => r.format === "csv");
        expect(csv.technique).toBeNull();
        const wdf = table.rows.find((r) => r.format === "renishaw_wdf");
        expect(wdf.reader).toBe(false);
        expect(wdf.technique).toBe("Raman");
    });

    it("leaves the technique empty for a family the server did not name", () => {
        const [asd] = recognisedTable([
            row({ format: "asd", content_family: "uv_vis" }),
        ]).rows;
        expect(asd.technique).toBeNull();
    });

    it("keeps an unknown format as the server wrote it", () => {
        const [unknown] = recognisedTable([row({ format: "zzz" })]).rows;
        expect(unknown).toMatchObject({ label: "zzz", clue: "", reader: true });
    });

    it("reads the catalogue for the clue and the technique", () => {
        mocked.default.activeLanguage = "fr";
        mocked.default.translations = { mfClueBinary: "Signature binaire" };
        const [asd] = recognisedTable([
            row({ format: "asd", content_family: "fors" }),
        ]).rows;
        expect(asd.clue).toBe("Signature binaire");
        expect(asd.technique).toBe("FORS (fr)");
    });
});

describe("labView", () => {
    it("words each kind of row", () => {
        const view = labView([
            { names: ["a.csv"], kind: "aside", reason: "" },
            { names: ["b.csv"], kind: "ok", reason: "" },
            { names: ["c.csv"], kind: "refused", reason: "Rows differ." },
            { names: ["d.wdf", "d.csv"], kind: "pair", reason: "" },
        ]);
        expect(view.map((r) => r.kind)).toEqual([
            "aside",
            "ok",
            "refused",
            "pair",
        ]);
        expect(view[0].text).toBe(
            "Excluded: each raw file has a single CSV, the converted one.",
        );
        expect(view[1].text).toBe("CSV validated, attached unchanged.");
        expect(view[2].text).toBe("Refused: Rows differ.");
        expect(view[3].text).toBe(
            "Attached together without conversion (no converter for this format).",
        );
        expect(view[3].names).toEqual(["d.wdf", "d.csv"]);
    });
});
