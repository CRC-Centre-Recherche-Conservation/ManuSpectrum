import { describe, expect, it } from "vitest";

import {
    CHIPS,
    bulkState,
    chipCounts,
    chipKeep,
    chipQuery,
    groupRows,
    initialCollapsed,
    rowView,
    tableTokens,
    tokenView,
    tokensTitle,
} from "./review-table";

const row = (extra) => ({
    state: "prepared",
    decision: "pending",
    cause: "",
    origin: "upload",
    outcome: "csv",
    analysis: { id: "a" },
    proposed_analysis_id: "a",
    ...extra,
});

describe("chips", () => {
    it("lists five", () => {
        expect(CHIPS).toEqual(["all", "decide", "none", "ready", "aside"]);
    });

    it("query and keep follow the server's split", () => {
        expect(chipQuery("all")).toEqual({});
        expect(chipQuery("decide")).toEqual({ decision: "pending" });
        expect(chipQuery("none")).toEqual({ decision: "pending" });
        expect(chipQuery("ready")).toEqual({ decision: "ready" });
        expect(chipQuery("aside")).toEqual({ decision: "aside" });
        expect(chipKeep("decide")({ cause: "no_analysis" })).toBe(false);
        expect(chipKeep("decide")({ cause: "near_name" })).toBe(true);
        expect(chipKeep("none")({ cause: "no_analysis" })).toBe(true);
        expect(chipKeep("none")({ cause: "near_name" })).toBe(false);
        expect(chipKeep("ready")({ cause: "x" })).toBe(true);
    });

    it("counts", () => {
        expect(
            chipCounts({ ready: 5, to_decide: 2, no_analysis: 1, aside: 3 }),
        ).toEqual({ all: 11, decide: 2, none: 1, ready: 5, aside: 3 });
    });
});

describe("groups", () => {
    const rows = [
        row({ group: "f1r", decision: "ready" }),
        row({ group: "f1r", decision: "ready" }),
        row({ group: "f2v", decision: "pending" }),
        row({ group: "f2v", decision: "aside" }),
    ];

    it("groups consecutive rows with counts", () => {
        const groups = groupRows(rows, "folio");
        expect(groups.map((g) => g.key)).toEqual(["f1r", "f2v"]);
        expect(groups[0].counts).toEqual({ ready: 2, pending: 0, aside: 0 });
        expect(groups[1].counts).toEqual({ ready: 0, pending: 1, aside: 1 });
        expect(groups.map((g) => g.allReady)).toEqual([true, false]);
    });

    it("folds only the groups where every row is ready", () => {
        expect([...initialCollapsed(groupRows(rows, "folio"))]).toEqual([
            "f1r",
        ]);
    });

    it("splits a repeated key that is not consecutive", () => {
        const split = groupRows(
            [row({ group: "a" }), row({ group: "b" }), row({ group: "a" })],
            "folio",
        );
        expect(split).toHaveLength(3);
    });

    it("no grouping gives one group that is never folded", () => {
        const all = groupRows(
            [row({ decision: "ready" }), row({ decision: "ready" })],
            "",
        );
        expect(all).toHaveLength(1);
        expect(all[0].allReady).toBe(true);
        expect(initialCollapsed(all).size).toBe(0);
        expect(groupRows([], "folio")).toEqual([]);
    });
});

describe("rowView", () => {
    it("status for each case", () => {
        const status = (extra) => rowView(row(extra), "review").status;
        expect(status({ state: "written", decision: "ready" })).toBe("written");
        expect(status({ state: "failed", decision: "ready" })).toBe("failed");
        expect(status({ decision: "ready" })).toBe("ready");
        expect(status({ decision: "aside", cause: "no_analysis" })).toBe(
            "aside",
        );
        expect(status({ cause: "no_analysis" })).toBe("none");
        expect(status({ cause: "near_name" })).toBe("decide");
        expect(status({ cause: "to_confirm", analysis: { id: "a1" } })).toBe(
            "decide",
        );
        expect(chipKeep("decide")({ cause: "to_confirm" })).toBe(true);
        expect(chipKeep("none")({ cause: "to_confirm" })).toBe(false);
    });

    it("why prefers the error, then the cause, then the reason", () => {
        const why = (extra) => rowView(row(extra), "review").why;
        expect(
            why({ error_label: "E", cause_label: "C", reason_label: "R" }),
        ).toBe("E");
        expect(why({ cause_label: "C", reason_label: "R" })).toBe("C");
        expect(
            why({ error_label: "", cause_label: "", reason_label: "R" }),
        ).toBe("R");
        expect(why({})).toBe("");
    });

    it("locked outside review or once written", () => {
        expect(rowView(row({ state: "written" }), "review").locked).toBe(true);
        expect(rowView(row(), "writing").locked).toBe(true);
        expect(rowView(row(), "review").locked).toBe(false);
    });

    it("fixedCell when the analysis of the row cannot be chosen", () => {
        expect(rowView(row({ assignable: false }), "review").fixedCell).toBe(
            true,
        );
        expect(rowView(row({ assignable: true }), "review").fixedCell).toBe(
            false,
        );
        expect(rowView(row(), "review").fixedCell).toBe(false);
        expect(rowView(row(), "writing").fixedCell).toBe(true);
    });

    it("fixedAnalysis for a stored file, sameFormat for already_provided", () => {
        expect(rowView(row({ origin: "stored" }), "review").fixedAnalysis).toBe(
            true,
        );
        expect(rowView(row(), "review").fixedAnalysis).toBe(false);
        expect(
            rowView(row({ cause: "already_provided" }), "review").sameFormat,
        ).toBe(true);
    });
});

describe("bulkState", () => {
    it("assign skips stored files", () => {
        const rows = [row({ origin: "stored" }), row({ origin: "stored" })];
        expect(bulkState(rows).assign).toBe(false);
        expect(bulkState([...rows, row()]).assign).toBe(true);
        expect(bulkState(rows).count).toBe(2);
    });

    it("setAside is false when every row is aside; restore is true", () => {
        const rows = [row({ decision: "aside" }), row({ decision: "aside" })];
        const state = bulkState(rows);
        expect(state.setAside).toBe(false);
        expect(state.restore).toBe(true);
        expect(state.validate).toBe(false);
    });

    it("display needs a csv, validate a pending row", () => {
        expect(bulkState([row({ outcome: "raw_only" })]).display).toBe(false);
        expect(bulkState([row()]).display).toBe(true);
        expect(bulkState([row({ decision: "ready" })]).validate).toBe(false);
        expect(bulkState([row()]).validate).toBe(true);
        expect(bulkState([row({ analysis: null })]).validate).toBe(false);
    });

    it("restore when the analysis differs from the proposal", () => {
        expect(bulkState([row()]).restore).toBe(false);
        expect(bulkState([row({ analysis: { id: "b" } })]).restore).toBe(true);
        expect(
            bulkState([row({ analysis: null, proposed_analysis_id: null })])
                .restore,
        ).toBe(false);
    });

    it("locked rows change nothing", () => {
        const state = bulkState([row({ state: "written" })]);
        expect(state).toMatchObject({
            count: 1,
            assign: false,
            display: false,
            validate: false,
            setAside: false,
            restore: false,
        });
        expect(bulkState([row()], "writing").assign).toBe(false);
    });
});

describe("tableTokens", () => {
    const token = (piece, meaning, source) => ({ piece, meaning, source });
    const tokens = [
        token("1", "number", "folder"),
        token("tout", "word", "folder"),
        token("FORS", "code", "folder"),
        token("labo", "word", "dictionary"),
        token("essai", "word", "name"),
        token("f2r", "folio", "name"),
    ];

    it("leaves out the words of the folders and those the dictionary ignores", () => {
        expect(tableTokens(tokens).map((t) => t.piece)).toEqual([
            "1",
            "FORS",
            "essai",
            "f2r",
        ]);
        expect(tableTokens(undefined)).toEqual([]);
    });

    it("the tooltip keeps every piece", () => {
        expect(tokensTitle(tokens)).toBe("1 tout FORS labo essai f2r");
        expect(tokensTitle([])).toBeNull();
    });

    it("every meaning the server gives has its wording", () => {
        for (const meaning of [
            "shelfmark",
            "folio",
            "scans",
            "number",
            "colour",
            "alert",
            "word",
            "code",
            "unknown_code",
            "sequence",
        ]) {
            expect(
                tokenView(token("3", meaning, "name")).meaning[0],
            ).not.toBeNull();
        }
    });
});

describe("tokenView", () => {
    it("ignores a sequence number", () => {
        const view = tokenView({
            piece: "2020-0381",
            meaning: "sequence",
            source: "name",
        });
        expect(view.ignored).toBe(true);
        expect(view.meaning[1]).toBe("Sequence number");
    });

    it("names meaning and source", () => {
        const view = tokenView({
            piece: "f1r",
            meaning: "folio",
            source: "folder",
        });
        expect(view).toMatchObject({
            piece: "f1r",
            ignored: false,
            source: ["mfSourceFolder", "folder"],
        });
        expect(view.meaning[0]).toBe("mfMeaningFolio");
    });

    it("falls back on the raw value for an unknown meaning or source", () => {
        const view = tokenView({
            piece: "x",
            meaning: "new",
            source: "elsewhere",
        });
        expect(view.meaning).toEqual([null, "new"]);
        expect(view.source).toEqual([null, "elsewhere"]);
    });
});
