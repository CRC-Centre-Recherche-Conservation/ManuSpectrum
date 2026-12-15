import { describe, expect, it } from "vitest";

import { clipToExtent } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/useWorkshopReferences.ts";

const span = { min: 1, max: 3, count: 3 };

describe("clipToExtent", () => {
    it("keeps a reference inside the extent as it is", () => {
        expect(clipToExtent([1, 2, 3], [5, 6, 7], span)).toEqual({
            x: [1, 2, 3],
            y: [5, 6, 7],
        });
    });

    it("cuts at both edges with interpolated end points", () => {
        expect(clipToExtent([0, 2, 4], [0, 2, 4], span)).toEqual({
            x: [1, 2, 3],
            y: [1, 2, 3],
        });
    });

    it("draws a segment that crosses the whole extent between two outside points", () => {
        expect(clipToExtent([0, 4], [0, 8], span)).toEqual({
            x: [1, 3],
            y: [2, 6],
        });
    });

    it("draws nothing for a reference wholly outside", () => {
        expect(clipToExtent([5, 6], [1, 2], span)).toEqual({ x: [], y: [] });
    });

    it("keeps everything without an extent", () => {
        expect(clipToExtent([0, 9], [1, 2], null)).toEqual({
            x: [0, 9],
            y: [1, 2],
        });
    });
});
