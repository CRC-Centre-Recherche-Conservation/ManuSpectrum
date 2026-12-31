import { describe, expect, it } from "vitest";
import { pathOf } from "./paths";

describe("pathOf", () => {
    it("joins the folder and the name, or gives the name alone", () => {
        expect(pathOf({ relative_dir: "f1", name: "a.asd" })).toBe("f1/a.asd");
        expect(pathOf({ relative_dir: "", name: "a.asd" })).toBe("a.asd");
        expect(pathOf({ name: "a.asd" })).toBe("a.asd");
    });
});

describe("pathOf field", () => {
    it("reads another folder property, and keeps the default under Array.map", () => {
        expect(pathOf({ folder: "f1", name: "a.png" }, "folder")).toBe(
            "f1/a.png",
        );
        expect(pathOf({ relative_dir: "f1", name: "a.png" }, "folder")).toBe(
            "a.png",
        );
        expect([{ relative_dir: "f1", name: "a.asd" }].map(pathOf)).toEqual([
            "f1/a.asd",
        ]);
    });
});
