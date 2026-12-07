import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({ default: { translations: {} } }));

import {
    ANALYSIS_FILTERS,
    afterBadge,
    afterLine,
    analysisRowView,
    filterAnalyses,
    filterCounts,
    filterLabel,
    searchAnalyses,
} from "./analyses-view";

const analyses = [
    { id: "a", incoming: [], after: "complete" },
    { id: "b", incoming: [1], after: "complete" },
    { id: "c", incoming: [1, 2], after: "raw_without_csv" },
    { id: "d", incoming: [], after: "without_file" },
];
const ids = (list) => list.map((a) => a.id);

describe("filterAnalyses", () => {
    it("lists four filters", () => {
        expect(ANALYSIS_FILTERS).toEqual([
            "all",
            "receives",
            "several",
            "still_empty",
        ]);
    });

    it("keeps what each filter says", () => {
        expect(ids(filterAnalyses(analyses, "all"))).toEqual([
            "a",
            "b",
            "c",
            "d",
        ]);
        expect(ids(filterAnalyses(analyses, "receives"))).toEqual(["b", "c"]);
        expect(ids(filterAnalyses(analyses, "several"))).toEqual(["c"]);
        expect(ids(filterAnalyses(analyses, "still_empty"))).toEqual(["d"]);
    });
});

describe("afterLine", () => {
    it("renames the totals", () => {
        expect(
            afterLine({ analyses: 12, complete_before: 4, complete_after: 9 }),
        ).toEqual({ after: 9, total: 12, before: 4 });
    });
});

describe("filterLabel and filterCounts", () => {
    it("words the four filters", () => {
        expect(ANALYSIS_FILTERS.map(filterLabel)).toEqual([
            "All",
            "Receive a file",
            "Several files",
            "Still without a file",
        ]);
        expect(filterLabel("odd")).toBe("odd");
    });

    it("counts what each filter keeps", () => {
        expect(filterCounts(analyses)).toEqual({
            all: 4,
            receives: 2,
            several: 1,
            still_empty: 1,
        });
    });
});

describe("afterBadge", () => {
    it("maps the state after the batch to a badge", () => {
        expect(afterBadge("complete")).toEqual({
            kind: "ok",
            text: "complete",
        });
        expect(afterBadge("raw_without_csv").kind).toBe("raw");
        expect(afterBadge("csv_only").kind).toBe("csv");
        expect(afterBadge("without_file").kind).toBe("none");
        expect(afterBadge("unknown").kind).toBe("none");
    });
});

describe("analysisRowView", () => {
    const full = {
        id: "a1",
        name: "Blue pigment",
        technique: { label: "FORS" },
        folios: ["1r", "2v"],
        files: [{ name: "old.asd" }],
        incoming: [
            { id: "i1", name: "new.asd", decision: "ready" },
            { id: "i2", name: "other.asd", decision: "pending" },
        ],
        after: "complete",
        editable: true,
    };

    it("lays out the stored files, the incoming ones styled by decision and the badge", () => {
        expect(analysisRowView(full)).toEqual({
            id: "a1",
            name: "Blue pigment",
            sub: "FORS · 1r, 2v",
            base: ["old.asd"],
            incoming: [
                { id: "i1", name: "new.asd", kind: "ready" },
                { id: "i2", name: "other.asd", kind: "decide" },
            ],
            after: { kind: "ok", text: "complete" },
            dimmed: false,
            techniqueEditable: false,
            note: "",
        });
    });

    it("says whether the technique pencil is offered", () => {
        expect(
            analysisRowView({ ...full, technique_editable: true })
                .techniqueEditable,
        ).toBe(true);
        expect(
            analysisRowView({ ...full, technique_editable: "yes" })
                .techniqueEditable,
        ).toBe(false);
    });

    it("dims an analysis the editor cannot edit and says so", () => {
        const view = analysisRowView({
            ...full,
            editable: false,
            technique: null,
            folios: [],
        });
        expect(view.dimmed).toBe(true);
        expect(view.note).toBe("You cannot edit this analysis.");
        expect(view.sub).toBe("");
    });
});

describe("searchAnalyses", () => {
    const list = [
        {
            id: "a",
            name: "Bleu outremer",
            technique: { label: "FORS" },
            folios: ["1r"],
            files: [],
            incoming: [],
        },
        {
            id: "b",
            name: "Rouge",
            technique: { label: "XRF" },
            folios: [],
            files: [{ name: "x.csv" }],
            incoming: [{ name: "Spectre_ÉTÉ.asd" }],
        },
    ];

    it("matches every word over name, technique, folios and files, ignoring accents", () => {
        expect(searchAnalyses(list, "").length).toBe(2);
        expect(searchAnalyses(list, "bleu fors").map((a) => a.id)).toEqual([
            "a",
        ]);
        expect(searchAnalyses(list, "ete").map((a) => a.id)).toEqual(["b"]);
        expect(searchAnalyses(list, "x.csv").map((a) => a.id)).toEqual(["b"]);
        expect(searchAnalyses(list, "zzz")).toEqual([]);
    });
});
