import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));

import {
    byteProgress,
    bytesAnnouncement,
    bytesLine,
    elapsedText,
    percentOf,
    sizeText,
} from "./upload-progress";

const MB = 1024 * 1024;

describe("byteProgress", () => {
    it("counts the packets done and the part of the current one sent", () => {
        expect(byteProgress([100, 200, 300], 1, 0.5)).toEqual({
            sentBytes: 200,
            totalBytes: 600,
        });
    });

    it("never counts a packet whole before its answer", () => {
        expect(byteProgress([100], 0, 1).sentBytes).toBeLessThan(100);
    });

    it("counts everything once every packet is done", () => {
        expect(byteProgress([100, 200], 2, 0)).toEqual({
            sentBytes: 300,
            totalBytes: 300,
        });
    });

    it("ignores a fraction outside 0..1", () => {
        expect(byteProgress([100], 0, -2).sentBytes).toBe(0);
        expect(byteProgress([100, 100], 0, 7).sentBytes).toBeLessThan(100);
    });
});

describe("percentOf", () => {
    it("floors, and shows 100 only when everything is sent", () => {
        expect(percentOf({ sentBytes: 19, totalBytes: 100 })).toBe(19);
        expect(percentOf({ sentBytes: 999, totalBytes: 1000 })).toBe(99);
        expect(percentOf({ sentBytes: 1000, totalBytes: 1000 })).toBe(100);
    });

    it("is 0 without a total or without progress", () => {
        expect(percentOf({ sentBytes: 0, totalBytes: 0 })).toBe(0);
        expect(percentOf(null)).toBe(0);
    });
});

describe("sizeText", () => {
    it("writes KB, MB and GB, one decimal under 10", () => {
        expect(sizeText(512)).toBe("1 KB");
        expect(sizeText(120 * MB)).toBe("120 MB");
        expect(sizeText(2.5 * MB)).toBe("2.5 MB");
        expect(sizeText(640 * MB)).toBe("640 MB");
        expect(sizeText(3 * 1024 * MB)).toBe("3 GB");
        expect(sizeText(0)).toBe("0 KB");
    });
});

describe("elapsedText", () => {
    it("writes m:ss, then h:mm:ss", () => {
        expect(elapsedText(0)).toBe("0:00");
        expect(elapsedText(65900)).toBe("1:05");
        expect(elapsedText(3725000)).toBe("1:02:05");
    });
});

describe("bytesLine", () => {
    it("reads « 120 MB / 640 MB · 19 % · 1:05 »", () => {
        expect(
            bytesLine({ sentBytes: 120 * MB, totalBytes: 640 * MB }, 65000),
        ).toBe("120 MB / 640 MB · 18 % · 1:05");
    });
});

describe("bytesAnnouncement", () => {
    it("speaks at the start, each 25 % and the end", () => {
        const at = (sent) =>
            bytesAnnouncement({ sentBytes: sent, totalBytes: 100 });
        expect(at(0)).toBe("Sending: 0 percent");
        expect(at(24)).toBe("Sending: 0 percent");
        expect(at(74)).toBe("Sending: 50 percent");
        expect(at(100)).toBe("Sending: 100 percent");
        expect(bytesAnnouncement(null)).toBe("");
    });
});
