import { describe, expect, it } from "vitest";
import { forget, isNew, markNew } from "utils/measurement-files/new-workflows";

describe("the workflows this page opened new", () => {
    it("remembers a marked id and forgets it", () => {
        markNew("w1");
        expect(isNew("w1")).toBe(true);
        forget("w1");
        expect(isNew("w1")).toBe(false);
    });

    it("knows no empty id", () => {
        markNew(undefined);
        expect(isNew(undefined)).toBe(false);
    });
});
