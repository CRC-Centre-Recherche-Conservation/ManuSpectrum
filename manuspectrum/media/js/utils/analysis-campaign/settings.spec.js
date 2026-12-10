import { beforeEach, describe, expect, it } from "vitest";

import { resetReference, setFields } from "../measurement-files/reference";
import { answerRows, settingsView, techniqueFamilies } from "./settings";

beforeEach(() => {
    resetReference();
    setFields({ families: { fors: { en: "FORS" }, xrf: { en: "XRF" } } });
});

const answer = {
    column: { "couleur du fond": "word", remarque: "ignore" },
    word: {
        "fors-uv": "fors",
        "genre:ma-xrf": { kind: "imaging", family: "xrf" },
        "genre:spot": { kind: "point", family: null },
    },
    priority: { date: ["existing", "typed", "header", "table"] },
    technique: { fors: "t1", xrf: "t9" },
};

describe("settingsView", () => {
    it("lists what the person taught, one line per remembered choice, by kind", () => {
        const view = settingsView(answer, { fors: { t1: "Fibre FORS" } });
        expect(view.empty).toBe(false);
        expect(view.groups.map((g) => g.kind)).toEqual([
            "column",
            "word",
            "priority",
            "technique",
        ]);
        const lines = Object.fromEntries(
            view.groups.map((g) => [
                g.kind,
                g.rows.map((r) => [r.name, r.value]),
            ]),
        );
        expect(lines.column).toEqual([
            ["couleur du fond", "Component"],
            ["remarque", "excluded"],
        ]);
        expect(lines.word).toEqual([
            ["fors-uv", "FORS"],
            ["Annotate-On genre: « ma-xrf »", "Imaging, XRF"],
            ["Annotate-On genre: « spot »", "Point measurement"],
        ]);
        expect(lines.priority).toEqual([
            [
                "Measurement date",
                "the existing analysis › manual entry › the file headers › the table",
            ],
        ]);
        expect(lines.technique).toEqual([
            ["FORS", "Fibre FORS"],
            ["XRF", "t9"],
        ]);
    });

    it("keeps the kind and the folded key a line forgets by", () => {
        const [column] = settingsView(answer).groups;
        expect(column.rows[0]).toMatchObject({
            kind: "column",
            key: "couleur du fond",
        });
        const word = settingsView(answer).groups[1].rows[1];
        expect(word.key).toBe("genre:ma-xrf");
    });

    it("says nothing is remembered yet, and leaves out a kind with no line", () => {
        const view = settingsView({ column: {}, word: {} });
        expect(view.empty).toBe(true);
        expect(view.groups).toEqual([]);
        expect(settingsView(null).empty).toBe(true);
    });

    it("names the families whose technique choice needs a label", () => {
        expect(techniqueFamilies(answer)).toEqual(["fors", "xrf"]);
        expect(techniqueFamilies({})).toEqual([]);
    });

    it("shows a value it does not know as it was stored, as text", () => {
        const view = settingsView({ column: { x: "<b>y</b>" } });
        expect(view.groups[0].rows[0].value).toBe("<b>y</b>");
    });
});

describe("answerRows", () => {
    it("lists the campaign's answers with the request that removes each", () => {
        const rows = answerRows(
            {
                column: { remarque: "ignore" },
                word: { "fors-uv": "fors" },
                priority: { date: ["existing", "typed", "header", "table"] },
                technique: { fors: "t1" },
            },
            { fors: { t1: "Fibre optics" } },
        );
        expect(rows.map((row) => row.body)).toEqual([
            { kind: "unknown_column", key: "remarque", forget: true },
            { kind: "unknown_word", key: "fors-uv", forget: true },
            { kind: "conflict", key: "date", forget: true },
            { kind: "technique", key: "fors", forget: true },
        ]);
        expect(rows[3].text).toContain("Fibre optics");
        expect(rows[1].text).toContain("FORS");
    });

    it("has nothing for no answer", () => {
        expect(answerRows(undefined)).toEqual([]);
        expect(answerRows({})).toEqual([]);
    });
});
