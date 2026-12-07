import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({ default: { translations: {} } }));

import {
    editableIds,
    pencilLabel,
    showsPencil,
    techniqueNote,
    techniqueOptions,
    techniqueTarget,
    techniqueTitle,
    techniqueToast,
} from "./technique";

const LIST = [
    { id: "t1", label: "X-ray fluorescence", depth: 0 },
    { id: "t2", label: "Fluorescence X portable", depth: 1 },
    { id: "t3", label: "Spectroscopie Raman", depth: 0 },
];

describe("editableIds", () => {
    it("keeps the analyses the server marks, and only those", () => {
        const answer = {
            analyses: [
                { id: "a", technique_editable: true },
                { id: "b", technique_editable: false },
                { id: "c" },
                { id: "d", technique_editable: "true" },
            ],
        };
        expect([...editableIds(answer)]).toEqual(["a"]);
    });

    it("is empty without an answer", () => {
        expect(editableIds(null).size).toBe(0);
        expect(editableIds({}).size).toBe(0);
    });
});

describe("showsPencil", () => {
    const ids = new Set(["a"]);

    it("shows it for the analysis of an unlocked row that the server named", () => {
        expect(showsPencil({ analysis: { id: "a" } }, ids, false)).toBe(true);
    });

    it("hides it for a locked row, a row with no analysis and another analysis", () => {
        expect(showsPencil({ analysis: { id: "a" } }, ids, true)).toBe(false);
        expect(showsPencil({ analysis: null }, ids, false)).toBe(false);
        expect(showsPencil({ analysis: { id: "b" } }, ids, false)).toBe(false);
    });
});

describe("techniqueOptions", () => {
    it("lists everything without a query, the held technique marked", () => {
        const options = techniqueOptions(LIST, "", ["t3"]);
        expect(options.map((o) => [o.id, o.current])).toEqual([
            ["t1", false],
            ["t2", false],
            ["t3", true],
        ]);
        expect(options[1].depth).toBe(1);
    });

    it("keeps the items holding every word, accents and case ignored", () => {
        expect(
            techniqueOptions(LIST, "FLUORESCENCE Portable", []).map(
                (o) => o.id,
            ),
        ).toEqual(["t2"]);
        expect(
            techniqueOptions(LIST, "Spéctroscopie", []).map((o) => o.id),
        ).toEqual(["t3"]);
        expect(techniqueOptions(LIST, "fluorescence", [])).toHaveLength(2);
        expect(techniqueOptions(LIST, "zzz", [])).toEqual([]);
    });

    it("survives a missing list", () => {
        expect(techniqueOptions(undefined, "", [])).toEqual([]);
    });
});

describe("techniqueTarget", () => {
    it("takes the analysis and the technique ids it holds", () => {
        expect(
            techniqueTarget({
                id: "a",
                name: "X 7",
                technique: { ids: ["t1"], label: "XRF" },
            }),
        ).toEqual({ id: "a", name: "X 7", current: ["t1"] });
        expect(
            techniqueTarget({ id: "a", name: "X 7", technique: null }),
        ).toEqual({
            id: "a",
            name: "X 7",
            current: [],
        });
    });
});

describe("words", () => {
    it("names the pencil, the modal, the note and the toast", () => {
        expect(pencilLabel("X 7")).toBe("Change the technique of X 7");
        expect(techniqueTitle("X 7")).toBe("Technique of X 7");
        expect(techniqueNote()).toContain("for the whole analysis");
        expect(techniqueToast("X 7", "FORS")).toBe(
            "Technique changed: X 7 → FORS",
        );
    });
});
