import { describe, expect, it } from "vitest";

import {
    cycleRole,
    miniPath,
    rangeBars,
    rolesOf,
    splitPlaceholders,
    tableRows,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/panel-model.ts";

import type { Reading } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";

const reading: Reading = {
    separator: ",",
    decimalComma: false,
    skipLines: 0,
    xColumn: 0,
    yColumns: [1],
    percent: false,
};

describe("roles", () => {
    it("cycles off → Y → X and keeps one X", () => {
        const y = cycleRole(reading, 2);
        expect(rolesOf(y, 3)).toEqual(["x", "y", "y"]);
        const x = cycleRole(y, 2);
        expect(rolesOf(x, 3)).toEqual(["off", "y", "x"]);
        expect(cycleRole(x, 2)).toBe(x);
    });
});

describe("tableRows", () => {
    it("places X and each other column, empty where missing", () => {
        const rows = tableRows(
            [
                { name: "a", column: 1, x: [1, 2], y: [10, 20] },
                { name: "b", column: 2, x: [2], y: [5] },
            ],
            reading,
            3,
        );
        expect(rows).toEqual([
            ["1", "10", "5"],
            ["2", "20", ""],
        ]);
        expect(tableRows([], reading, 3)).toEqual([]);
    });
});

describe("miniPath and rangeBars", () => {
    it("samples at most 200 points", () => {
        const x = Array.from({ length: 1000 }, (_, i) => i);
        const path = miniPath(
            { name: "s", column: 1, x, y: x },
            { min: 0, max: 999, count: 1000 },
            { min: 0, max: 999, count: 1000 },
        );
        expect(path.startsWith("M6.0,68.0")).toBe(true);
        expect(path.split("L").length).toBeLessThanOrEqual(200);
        expect(miniPath(null, null, null)).toBe("");
    });

    it("puts both ranges on one scale", () => {
        const bars = rangeBars(
            { min: 0, max: 50, count: 2 },
            { min: 0, max: 100, count: 2 },
        );
        expect(bars?.file.width).toBeCloseTo(125);
        expect(bars?.window?.width).toBeCloseTo(250);
        expect(rangeBars(null, null)).toBeNull();
    });
});

describe("splitPlaceholders", () => {
    it("cuts a sentence at its placeholders", () => {
        expect(splitPlaceholders("Plots %{y} against %{x}.")).toEqual([
            { text: "Plots " },
            { name: "y" },
            { text: " against " },
            { name: "x" },
            { text: "." },
        ]);
    });
});
