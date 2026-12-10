import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {} },
}));

import {
    FIELD_CHOICES,
    genreChoices,
    answeredOf,
    mergeSettled,
    noticeView,
    noticesOf,
    pendingCount,
    requestText,
    settledAfter,
} from "./to-decide";
import {
    decisionKeyMax,
    resetReference,
    setFields,
} from "../measurement-files/reference";

beforeEach(() => {
    resetReference();
});

const families = [
    { value: "fors", label: "FORS" },
    { value: "xrf", label: "XRF" },
];
const context = { families, language: "en" };
const item = (kind, key, detail = {}, rows = [], label = `L ${kind}`) => ({
    kind,
    key,
    rows,
    detail,
    label,
});
const view = (it, ctx = context) => noticeView(it, ctx);
const buttonOf = (v, id) => v.buttons.find((b) => b.id === id);

describe("noticeView", () => {
    it("naming_rule: shows each example cut into pieces; « Confirm » confirms, « Correct » opens the dictionary", () => {
        const v = view(
            item("naming_rule", "files", {
                examples: [
                    {
                        name: "MS59_f1v_X_01b.mca",
                        tokens: [
                            { piece: "MS59", meaning: "shelfmark" },
                            { piece: "f1v", meaning: "folio" },
                        ],
                    },
                ],
            }),
        );
        expect(v.title).toBe("L naming_rule");
        expect(v.examples).toEqual([
            {
                name: "MS59_f1v_X_01b.mca",
                tokens: [
                    { piece: "MS59", meaning: "shelfmark" },
                    { piece: "f1v", meaning: "folio" },
                ],
            },
        ]);
        expect(v.buttons.map((b) => [b.id, b.label, b.kind])).toEqual([
            ["confirm", "Confirm", "decide"],
            ["correct", "Correct the rule", "dictionary"],
        ]);
        expect(buttonOf(v, "confirm").primary).toBe(true);
        expect(buttonOf(v, "confirm").body()).toEqual({
            kind: "naming_rule",
            key: "files",
            action: "confirm",
        });
        expect(buttonOf(v, "correct").body).toBeUndefined();
    });

    it("other_object: keep or set aside, naming a few files", () => {
        const v = view(
            item("other_object", "files", {
                count: 7,
                examples: [
                    "a.mca",
                    "b.mca",
                    "c.mca",
                    "d.mca",
                    "e.mca",
                    "f.mca",
                ],
                items: ["i1"],
            }),
        );
        expect(v.lines[0]).toBe(
            "7 files appear to concern another object: a.mca, b.mca, c.mca, d.mca, e.mca and 2 more",
        );
        expect(buttonOf(v, "keep").body()).toEqual({
            kind: "other_object",
            key: "files",
            action: "keep",
        });
        expect(buttonOf(v, "set_aside").body()).toEqual({
            kind: "other_object",
            key: "files",
            action: "set_aside",
        });
    });

    it("same_name: join or separate, listing the folders' names", () => {
        const v = view(
            item("same_name", "files", {
                count: 2,
                examples: [
                    ["x/a.mca", "y/a.mca"],
                    ["x/b.mca", "z/b.mca"],
                ],
            }),
        );
        expect(v.lines).toEqual([
            "2 names appear in several folders",
            "x/a.mca, y/a.mca",
            "x/b.mca, z/b.mca",
        ]);
        expect(buttonOf(v, "join").body().action).toBe("join");
        expect(buttonOf(v, "separate").body().action).toBe("separate");
    });

    it("unknown_column: a field select, « Associate » needs it, « Ignore » does not", () => {
        const v = view(
            item("unknown_column", "Couleur du fond", { table: "t.xlsx" }),
        );
        expect(v.lines).toEqual(["Column « Couleur du fond » of table t.xlsx"]);
        expect(v.control.options.map((o) => o.value)).toEqual(FIELD_CHOICES);
        expect(v.control.options.map((o) => o.value)).not.toContain("position");
        expect(buttonOf(v, "map").body("")).toBeNull();
        expect(buttonOf(v, "map").body("word")).toEqual({
            kind: "unknown_column",
            key: "Couleur du fond",
            action: "map",
            value: "word",
        });
        expect(buttonOf(v, "ignore").body()).toEqual({
            kind: "unknown_column",
            key: "Couleur du fond",
            action: "ignore",
        });
    });

    it("unknown_column: a header too long for a decision shows without action", () => {
        const v = view(
            item("unknown_column", "x".repeat(decisionKeyMax() + 1), {
                table: "t.xlsx",
            }),
        );
        expect(v.buttons).toEqual([]);
        expect(v.control).toBeNull();
    });

    it("a key longer than the server's limit shows without action, a shorter one keeps its buttons", () => {
        setFields({ decision_key_max: 20 });
        const long = view(
            item("unknown_column", "x".repeat(21), { table: "t.xlsx" }),
        );
        expect(long.buttons).toEqual([]);
        const short = view(
            item("unknown_column", "x".repeat(20), { table: "t.xlsx" }),
        );
        expect(short.buttons.length).toBeGreaterThan(0);
    });

    it("unknown_word (technique): family select, associate, set the rows aside, ask for its addition", () => {
        const v = view(
            item("unknown_word", "FORS-UV", { field: "technique" }, [
                "r1",
                "r2",
                "r3",
                "r4",
            ]),
        );
        expect(v.lines).toEqual(["« FORS-UV » · 4 measurements"]);
        expect(v.control.options).toEqual([
            { value: "fors", text: "FORS" },
            { value: "xrf", text: "XRF" },
        ]);
        expect(buttonOf(v, "map").body("")).toBeNull();
        expect(buttonOf(v, "map").body("xrf")).toEqual({
            kind: "unknown_word",
            key: "FORS-UV",
            action: "map",
            value: "xrf",
        });
        expect(buttonOf(v, "exclude").body()).toEqual({
            kind: "unknown_word",
            key: "FORS-UV",
            action: "exclude",
        });
        expect(buttonOf(v, "request").kind).toBe("request");
        expect(buttonOf(v, "request").body).toBeUndefined();
        expect(v.request).toBe(
            "Request to add a term: « FORS-UV » appears in our campaign data as an analytical technique and matches no term of the site's reference lists. Could it be added?",
        );
    });

    it("unknown_word (genre): the choice is a kind of measurement, sent as {kind, family}", () => {
        const v = view(item("unknown_word", "MA-XRF", { field: "genre" }));
        expect(v.control.options[0]).toEqual({
            value: "point:",
            text: "Point measurement",
        });
        expect(v.control.options[1]).toEqual({
            value: "imaging:",
            text: "Imaging",
        });
        expect(buttonOf(v, "map").body("imaging:xrf")).toEqual({
            kind: "unknown_word",
            key: "MA-XRF",
            action: "map",
            value: { kind: "imaging", family: "xrf" },
        });
        expect(buttonOf(v, "map").body("point:")).toEqual({
            kind: "unknown_word",
            key: "MA-XRF",
            action: "map",
            value: { kind: "point", family: null },
        });
        expect(v.request).toContain("Annotate-On genre");
    });

    it("conflict: one button per source, « Use <source> (<value>) »", () => {
        const v = view(
            item(
                "conflict",
                "date",
                {
                    values: [["2026-02-12", "2026-02"]],
                    choices: [
                        { source: "header", value: "2026-02-12", rows: 10 },
                        {
                            source: "table",
                            value: { start: "2026-02-01", end: "2026-02-28" },
                            rows: 10,
                        },
                    ],
                },
                ["a", "b", "c"],
            ),
        );
        expect(v.lines).toEqual([
            "3 measurements disagree on Measurement date",
        ]);
        expect(v.buttons.map((b) => b.label)).toEqual([
            "Use the file headers (2026-02-12)",
            "Use the table (2026-02-01 → 2026-02-28)",
        ]);
        expect(v.buttons[0].body()).toEqual({
            kind: "conflict",
            key: "date",
            action: "keep",
            value: "header",
        });
        expect(v.buttons[0].primary).toBe(true);
    });

    it("conflict: a boolean and a list read as words, a missing choices list gives no button", () => {
        const v = view(
            item("conflict", "sample", {
                choices: [{ source: "table", value: true, rows: 1 }],
            }),
        );
        expect(v.buttons[0].label).toBe("Use the table (yes)");
        expect(view(item("conflict", "sample", {})).buttons).toEqual([]);
    });

    it("ambiguous_pair: join or separate, for names or for stored analyses", () => {
        const names = view(
            item("ambiguous_pair", "a | b", { names: ["a", "b"] }),
        );
        expect(names.lines).toEqual([
            "May belong to the same measurement: a, b",
        ]);
        expect(buttonOf(names, "join").body()).toEqual({
            kind: "ambiguous_pair",
            key: "a | b",
            action: "join",
        });
        expect(buttonOf(names, "separate").body().action).toBe("separate");
        const stored = view(
            item("ambiguous_pair", "g", { analyses: ["x", "y"] }),
        );
        expect(stored.lines).toEqual(["2 existing analyses have this name"]);
    });

    it("technique: the candidates in the page language, the remembered one chosen", () => {
        const v = view(
            item("technique", "fors", {
                candidates: [
                    {
                        id: "t1",
                        labels: { en: "Fibre FORS", fr: "FORS fibre" },
                    },
                    { id: "t2", labels: { en: "Other" } },
                ],
                remembered: "t2",
            }),
            { families, language: "fr" },
        );
        expect(v.control.options).toEqual([
            { value: "t1", text: "FORS fibre" },
            { value: "t2", text: "Other" },
        ]);
        expect(v.control.initial).toBe("t2");
        expect(buttonOf(v, "choose").body("")).toBeNull();
        expect(buttonOf(v, "choose").body("t1")).toEqual({
            kind: "technique",
            key: "fors",
            action: "choose",
            value: "t1",
        });
    });

    it("table_unplaced and table_truncated are informational", () => {
        const unplaced = view(
            item("table_unplaced", "t.xlsx", {
                table: "t.xlsx",
                needs: ["code", "file", "folio", "point"],
            }),
        );
        expect(unplaced.buttons).toEqual([]);
        expect(unplaced.lines).toEqual([
            "« t.xlsx » has no column that names a measurement: expected one of Laboratory code, File, Folio or view, Measurement spot",
        ]);
        const cut = view(
            item("table_truncated", "t.xlsx", {
                table: "t.xlsx",
                lines: 20000,
            }),
        );
        expect(cut.buttons).toEqual([]);
        expect(cut.lines).toEqual([
            "« t.xlsx » was read only up to line 20000",
        ]);
    });

    it("an unknown kind shows its sentence and no button, and does not throw", () => {
        const v = view({ kind: "brand_new", key: "k", label: "Something new" });
        expect(v.title).toBe("Something new");
        expect(v.lines).toEqual([]);
        expect(v.buttons).toEqual([]);
        expect(v.control).toBeNull();
    });

    it("takes a notice without a detail or a label as it comes", () => {
        const v = view({ kind: "other_object", key: "files" });
        expect(v.title).toBe("other_object");
        expect(v.buttons.map((b) => b.id)).toEqual(["keep", "set_aside"]);
    });
});

describe("the list of notices", () => {
    const list = [
        item("naming_rule", "files"),
        item("component", "f1|rouge"),
        item("conflict", "date", { choices: [] }),
        item("unknown_word", "w", { field: "technique" }),
    ];

    it("leaves the component notices to the table step", () => {
        expect(noticesOf(list).map((n) => n.kind)).toEqual([
            "naming_rule",
            "conflict",
            "unknown_word",
        ]);
        expect(pendingCount(list)).toBe(3);
    });

    it("tells what a decision settled: the notices of the first list the second no longer holds", () => {
        const before = noticesOf(list);
        const after = noticesOf(list.slice(2));
        expect(settledAfter(before, after).map((n) => n.kind)).toEqual([
            "naming_rule",
        ]);
        expect(settledAfter(before, before)).toEqual([]);
        expect(settledAfter([], after)).toEqual([]);
    });
});

describe("an answered notice", () => {
    const answered = {
        ...item("conflict", "date", { choices: [] }),
        answered: { value: ["existing", "typed", "table"], from: "campaign" },
    };

    it("waits for nothing, and is listed with its answer", () => {
        const list = [
            item("unknown_word", "w", { field: "technique" }),
            answered,
        ];
        expect(noticesOf(list).map((n) => n.kind)).toEqual(["unknown_word"]);
        expect(pendingCount(list)).toBe(1);
        const [view] = answeredOf(list);
        expect(view.kind).toBe("conflict");
        expect(view.key).toBe("date");
        expect(view.from).toBe("campaign");
        expect(view.value).toBe("existing, typed, table");
    });
});

describe("mergeSettled", () => {
    const a = item("conflict", "date");
    const b = item("unknown_word", "w", { field: "technique" });
    const c = item("naming_rule", "files");

    it("adds what the last decision settled and keeps what was settled before", () => {
        const first = mergeSettled([], [a, b], [b]);
        expect(first.map((n) => n.kind)).toEqual(["conflict"]);
        const second = mergeSettled(first, [b], []);
        expect(second.map((n) => n.kind)).toEqual(["conflict", "unknown_word"]);
    });

    it("drops a notice that is pending again and never lists one twice", () => {
        const back = mergeSettled([a, c], [b], [a, b]);
        expect(back.map((n) => n.kind)).toEqual(["naming_rule"]);
        const twice = mergeSettled([a], [a, b], [b]);
        expect(twice.map((n) => n.kind)).toEqual(["conflict"]);
    });
});

describe("requestText and genreChoices", () => {
    it("builds the text to copy for a word, nothing for another kind", () => {
        expect(
            requestText(item("unknown_word", "X", { field: "technique" })),
        ).toContain("« X »");
        expect(requestText(item("conflict", "date"))).toBe("");
    });

    it("offers point and imaging, then each family under both", () => {
        const choices = genreChoices(families);
        expect(choices.map((c) => c.value)).toEqual([
            "point:",
            "imaging:",
            "point:fors",
            "point:xrf",
            "imaging:fors",
            "imaging:xrf",
        ]);
        expect(choices[2].text).toBe("Point measurement, FORS");
    });
});
