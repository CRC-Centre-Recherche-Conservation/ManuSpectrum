import { describe, expect, it } from "vitest";
import { frameIsSingleScroll, isSingleScroll } from "./review-layout";

describe("isSingleScroll", () => {
    it("is true under 760 px of width", () => {
        expect(isSingleScroll(759, 800)).toBe(true);
        expect(isSingleScroll(760, 800)).toBe(false);
    });

    it("is true under 1024 px of width when the height is under 460 px", () => {
        expect(isSingleScroll(1023, 459)).toBe(true);
        expect(isSingleScroll(1023, 460)).toBe(false);
        expect(isSingleScroll(1024, 459)).toBe(false);
    });

    it("is true under 320 px of height whatever the width", () => {
        expect(isSingleScroll(1800, 319)).toBe(true);
        expect(isSingleScroll(1800, 320)).toBe(false);
    });

    it("is false for a frame not laid out", () => {
        expect(isSingleScroll(0, 0)).toBe(false);
    });

    it("is false for the sizes of the wide modes", () => {
        expect(isSingleScroll(1230, 760)).toBe(false);
        expect(isSingleScroll(900, 640)).toBe(false);
    });
});

describe("frameIsSingleScroll", () => {
    const frame = (width, height) => ({
        getElementById: () => ({ clientWidth: width, clientHeight: height }),
    });

    it("reads the size of the frame", () => {
        expect(frameIsSingleScroll("f", frame(609, 560))).toBe(true);
        expect(frameIsSingleScroll("f", frame(1230, 700))).toBe(false);
    });

    it("is false when the frame is absent", () => {
        expect(frameIsSingleScroll("f", { getElementById: () => null })).toBe(
            false,
        );
    });
});
