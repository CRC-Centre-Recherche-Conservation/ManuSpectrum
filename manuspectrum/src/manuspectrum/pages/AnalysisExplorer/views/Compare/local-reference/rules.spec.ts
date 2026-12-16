import { describe, expect, it } from "vitest";

import { DASHES } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";
import {
    REFERENCE_DASHES,
    rangeFit,
    referenceDash,
    suggestPercent,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/rules.ts";

const span = (min: number, max: number) => ({ min, max, count: 2 });

describe("rangeFit", () => {
    it("covers when the file spans the window", () => {
        expect(rangeFit(span(350, 2500), span(400, 2400))).toBe("covers");
    });
    it("is partial when the file overlaps only part", () => {
        expect(rangeFit(span(400, 1000), span(350, 2500))).toBe("partial");
    });
    it("is none without overlap", () => {
        expect(rangeFit(span(2.5, 25), span(400, 4000))).toBe("none");
    });
    it("covers when the window has no range", () => {
        expect(rangeFit(span(2.5, 25), null)).toBe("covers");
    });
});

describe("suggestPercent", () => {
    it.each([
        [72, 0.7, true],
        [0.72, 0.7, false],
        [72, 800, false],
        [150, 0.7, false],
        [72, null, false],
        [null, 0.7, false],
    ])("(%s, %s) is %s", (file, window, expected) => {
        expect(suggestPercent(file, window)).toBe(expected);
    });
});

describe("reference dashes", () => {
    it("REFERENCE_DASHES are distinct and none is a Selection dash", () => {
        expect(REFERENCE_DASHES).toHaveLength(5);
        expect(new Set(REFERENCE_DASHES).size).toBe(5);
        for (const dash of REFERENCE_DASHES) {
            expect(DASHES as readonly string[]).not.toContain(dash);
        }
        expect(referenceDash(1)).toBe(REFERENCE_DASHES[0]);
        expect(referenceDash(5)).toBe(REFERENCE_DASHES[4]);
    });
});
