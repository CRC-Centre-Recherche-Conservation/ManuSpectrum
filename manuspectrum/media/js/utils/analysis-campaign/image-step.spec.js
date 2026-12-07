import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));

import { imageNote, imageValue } from "./image-step";

describe("imageNote", () => {
    it("is null when the step can be shown", () => {
        expect(imageNote(null)).toBeNull();
    });

    it("says the step opens once the files are read, and names the step to go to", () => {
        for (const key of ["collecting", "preparing"]) {
            const note = imageNote({ step: "data", key });
            expect(note.step).toBe("data");
            expect(note.text).toBe(
                "Your files have not been read yet: this step opens when they are.",
            );
            expect(note.go).toContain("Your data");
        }
    });

    it("keeps the table's sentences for the states they fit", () => {
        expect(imageNote({ step: "data", key: "no_rows" }).text).toContain(
            "no measurement yet",
        );
        expect(imageNote({ step: "document", key: "gone" }).text).toContain(
            "no longer exists",
        );
    });
});

describe("imageValue", () => {
    it("is the run and what the rows hold, for the workflow history", () => {
        const rows = [
            { id: "a", placement: "placed" },
            { id: "b", placement: "to_place" },
            { id: "c", placement: "to_check" },
            { id: "d", placement: "none" },
        ];
        expect(imageValue("r1", rows)).toEqual({
            run_id: "r1",
            rows: 4,
            to_place: 1,
            to_check: 1,
        });
        expect(imageValue("r1", [])).toEqual({
            run_id: "r1",
            rows: 0,
            to_place: 0,
            to_check: 0,
        });
    });
});
