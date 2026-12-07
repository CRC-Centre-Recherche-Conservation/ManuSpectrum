import { describe, expect, it } from "vitest";
import { alertHtml } from "./alert-text";

describe("alertHtml", () => {
    it("escapes markup and turns line breaks into <br>", () => {
        const out = alertHtml('a & <img src=x onerror="alert(1)">\nb');
        expect(out).not.toContain("<img");
        expect(out).toContain("&lt;img");
        expect(out).toContain("&amp;");
        expect(out).toContain("<br>b");
    });
    it("reads nothing as an empty text", () => {
        expect(alertHtml(null)).toBe("");
        expect(alertHtml(undefined)).toBe("");
    });
});
