import { describe, expect, it, vi } from "vitest";

import XyParser from "../xy-parser";

import { csvExcerpt, previewSeries } from "./preview.js";

const XRF = {
    presetKey: "xrf",
    display: {
        xAxisLabel: "Energy (keV)",
        yAxisLabel: "Counts",
        xReversed: false,
    },
    multiYHandling: "separate",
};

describe("csvExcerpt", () => {
    it("keeps the first 12 lines", () => {
        const csv = Array.from({ length: 30 }, (_, i) => `l${i}`).join("\n");
        expect(csvExcerpt(csv).split("\n")).toHaveLength(12);
        expect(csvExcerpt(csv, 3)).toBe("l0\nl1\nl2");
    });
    it("is empty without a CSV", () => {
        expect(csvExcerpt(null)).toBe("");
    });
});

describe("previewSeries", () => {
    it("draws a CSV with the stored display", () => {
        const out = previewSeries("energy_keV,counts\n1,10\n2,20\n", XRF);
        expect(out.ok).toBe(true);
        expect(out.x).toEqual([1, 2]);
        expect(out.ys).toEqual([[10, 20]]);
        expect(out.xLabel).toBe("Energy (keV)");
        expect(out.yLabel).toBe("Counts");
        expect(out.xReversed).toBe(false);
        expect(out.names).toHaveLength(1);
    });

    it("keeps several Y columns, with their names", () => {
        const out = previewSeries("x,a,b\n1,1,2\n2,3,4\n", XRF);
        expect(out.ys).toEqual([
            [1, 3],
            [2, 4],
        ]);
        expect(out.names).toEqual(["a", "b"]);
    });

    it("drops ignored columns", () => {
        const config = {
            ...XRF,
            display: {
                ...XRF.display,
                columnAssignments: [
                    { columnIndex: 0, role: "x" },
                    { columnIndex: 1, role: "yLeft" },
                    { columnIndex: 2, role: "ignore" },
                ],
            },
        };
        expect(previewSeries("x,a,b\n1,1,2\n2,3,4\n", config).ys).toEqual([
            [1, 3],
        ]);
    });

    it("says why it cannot draw", () => {
        expect(previewSeries("a,b\n1,2\n", null)).toEqual({
            ok: false,
            reason: "no_display",
        });
        expect(previewSeries(null, XRF)).toEqual({
            ok: false,
            reason: "no_csv",
        });
        expect(previewSeries("", XRF)).toEqual({ ok: false, reason: "no_csv" });
        expect(previewSeries("x,y\n=1+1,2\n=1+2,3\n", XRF)).toEqual({
            ok: false,
            reason: "invalid",
        });
        expect(previewSeries("x,y\n1,2\n=CMD(1),3\n", XRF).reason).toBe(
            "invalid",
        );
        expect(previewSeries("onlyone\n1\n2\n", XRF).reason).toBe("invalid");
    });

    it("generates the x label when the file holds intensities only", () => {
        const config = { ...XRF, xColumnMode: "generate" };
        const out = previewSeries("counts\n1\n2\n", config, {
            generatedLabel: "Point",
        });
        expect(out.xLabel).toBe("Point");
    });

    it("treats a reader failure as invalid", () => {
        const spy = vi.spyOn(XyParser, "parse").mockImplementation(() => {
            throw new Error("boom");
        });
        expect(previewSeries("x,y\n1,2\n", XRF).reason).toBe("invalid");
        spy.mockRestore();
    });
});
