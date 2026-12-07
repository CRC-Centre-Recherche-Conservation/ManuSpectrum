import { describe, expect, it } from "vitest";
import { pathOf } from "./paths";

describe("pathOf", () => {
    it("joins the folder and the name, or gives the name alone", () => {
        expect(pathOf({ relative_dir: "f1", name: "a.asd" })).toBe("f1/a.asd");
        expect(pathOf({ relative_dir: "", name: "a.asd" })).toBe("a.asd");
        expect(pathOf({ name: "a.asd" })).toBe("a.asd");
    });
});
