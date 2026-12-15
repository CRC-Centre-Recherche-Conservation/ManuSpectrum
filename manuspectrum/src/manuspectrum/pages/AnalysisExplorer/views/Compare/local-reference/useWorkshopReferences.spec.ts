import { describe, expect, it } from "vitest";

import {
    mountedWindows,
    offeredFiles,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/references.ts";
import {
    clipToExtent,
    offerFiles,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/useWorkshopReferences.ts";

const span = { min: 1, max: 3, count: 3 };

describe("clipToExtent", () => {
    it("adds no edge point where a point already sits on the edge", () => {
        expect(
            clipToExtent([0, 1, 2, 3, 4], [0, 10, 20, 30, 40], {
                min: 1,
                max: 3,
                count: 5,
            }),
        ).toEqual({ x: [1, 2, 3], y: [10, 20, 30] });
    });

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

    it("leaves a gap where a line leaves and comes back on the same edge", () => {
        const out = clipToExtent([2, 4, 5, 4, 2], [0, 10, 20, 30, 40], span);
        expect(out.x).toEqual([2, 3, Number.NaN, 3, 2]);
        expect(out.y).toEqual([0, 5, Number.NaN, 35, 40]);
    });
});

describe("offerFiles", () => {
    it("discards files offered to a window that is not mounted", () => {
        mountedWindows.clear();
        offerFiles("auto:xy:gone", [new File(["x"], "a.csv")]);
        expect(offeredFiles.size).toBe(0);
    });
});
