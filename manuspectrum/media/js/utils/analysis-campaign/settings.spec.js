import { beforeEach, describe, expect, it } from "vitest";

import { resetReference, setFields } from "../measurement-files/reference";
import {
    answerRows,
    optionAnswers,
    settingsView,
    techniqueFamilies,
} from "./settings";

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

describe("answerRows (priority)", () => {
    it("says the source chosen, not the whole chain", () => {
        const [row] = answerRows({
            priority: { date: ["existing", "typed", "table", "header"] },
        });
        expect(row.text).toBe("Measurement date → the table");
    });
});

describe("optionAnswers", () => {
    const options = {
        techniques: { fors: "t1" },
        same_name: "join",
        naming_rule_confirmed: true,
        excluded_words: ["Lettrine"],
    };

    it("lists every answer the campaign keeps outside options.answers, each with its removal", () => {
        const rows = optionAnswers(options, { fors: { t1: "Fibre optics" } });
        expect(rows.map((row) => row.body)).toEqual([
            { kind: "technique", key: "fors", forget: true },
            { kind: "same_name", key: "files", forget: true },
            { kind: "naming_rule", key: "files", forget: true },
            { kind: "unknown_word", key: "Lettrine", forget: true },
        ]);
        expect(rows[0].text).toContain("Fibre optics");
        expect(rows[1].text).toContain("Single measurement");
        expect(rows[3].text).toContain("Lettrine");
    });

    it("has nothing for a campaign that answered nothing", () => {
        expect(optionAnswers(undefined)).toEqual([]);
        expect(optionAnswers({ techniques: {}, same_name: null })).toEqual([]);
    });
});

describe("optionAnswers pair lines", () => {
    it("names the measurements of a pair as a person reads them, never by their row keys", () => {
        const lines = optionAnswers({
            pairs: {
                "file:lot10/raman_f10r_01 | file:raman_f10r_01": {
                    action: "separate",
                },
            },
        });
        expect(lines[0].text).toBe(
            "lot10/raman_f10r_01, raman_f10r_01 → Different measurements",
        );
    });
});
