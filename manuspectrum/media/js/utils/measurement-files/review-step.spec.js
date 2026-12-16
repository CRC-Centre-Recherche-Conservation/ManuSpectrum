import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import { ApiError } from "./api";
import {
    afterText,
    analysisTags,
    causeRowView,
    chipLabel,
    codeChoices,
    codesView,
    conflictHint,
    extOf,
    foldAll,
    groupCounts,
    groupSelection,
    groupTitle,
    hintText,
    itemsQuery,
    decisionRowView,
    decisionLines,
    removeAllAsk,
    removedToast,
    tabLabel,
    railLabel,
    phaseNote,
    pickerChips,
    pickerParams,
    pruneSelection,
    readyText,
    reviewValue,
    runReset,
    saveOutcome,
    savedMark,
    sameFormatText,
    statusLabel,
    toggleFold,
    rangeIds,
    toggleSelection,
    tabTarget,
    causeOptions,
    rowReason,
    tokenTitle,
    visibleGroups,
    analysisLabel,
    analysisTitle,
    setAsideAllLabel,
    unlockedRows,
} from "./review-step";
import { resetReference, setFields } from "./reference";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
    resetReference();
    setFields({
        families: {
            fors: { en: "FORS", fr: "FORS" },
            xrf: { en: "XRF", fr: "XRF" },
        },
    });
});

describe("reviewValue and savedMark", () => {
    it("keeps the run, the journal length and the newest id", () => {
        expect(reviewValue("r1", { id: 9, journal: 4 })).toEqual({
            run_id: "r1",
            journal: 4,
            last_id: 9,
        });
        expect(reviewValue("r1", null)).toEqual({
            run_id: "r1",
            journal: 0,
            last_id: null,
        });
    });

    it("reads the mark back from a history value, empty when there is none", () => {
        expect(savedMark({ run_id: "r", journal: 2, last_id: 7 })).toEqual({
            journal: 2,
            last_id: 7,
        });
        expect(savedMark(null)).toEqual({ journal: 0, last_id: null });
        expect(savedMark({ run_id: "r", files: 5 })).toEqual({
            journal: 0,
            last_id: null,
        });
    });
});

describe("itemsQuery", () => {
    it("joins the chip, the cause, the search and the grouping", () => {
        expect(
            itemsQuery({
                chip: "ready",
                cause: "near_name",
                q: "f1r",
                group: "folio",
            }),
        ).toEqual({
            decision: "ready",
            cause: "near_name",
            q: "f1r",
            group: "folio",
        });
        expect(itemsQuery({})).toEqual({ cause: "", q: "", group: "" });
    });
});

describe("status line texts", () => {
    it("says N / M files ready, agreeing with the total", () => {
        expect(readyText({ ready: 1, total: 5 })).toBe("1 / 5 files ready");
        expect(readyText({ ready: 0, total: 1 })).toBe("0 / 1 file ready");
        mocked.default.activeLanguage = "fr";
        mocked.default.translations = {
            mfReadyCountOne: "{done} / {n} fichier prêt",
        };
        expect(readyText({ ready: 0, total: 1 })).toBe("0 / 1 fichier prêt");
    });

    it("words the analyses line", () => {
        expect(afterText({ after: 3, total: 10, before: 1 })).toBe(
            "After this import: 3 of 10 analyses complete (before: 1)",
        );
    });

    it("words the next hint", () => {
        expect(hintText({ kind: "decide", n: 4, noAnalysis: 0 })).toBe(
            "4 files still await a decision before you can continue",
        );
        expect(hintText({ kind: "decide", n: 1, noAnalysis: 0 })).toBe(
            "1 file still awaits a decision before you can continue",
        );
        expect(hintText({ kind: "decide", n: 4, noAnalysis: 2 })).toBe(
            "4 files still await a decision before you can continue, of which 2 without an analysis",
        );
        expect(hintText({ kind: "done" })).toBe("Review complete");
        expect(hintText(null)).toBe("");
    });

    it("words a decision with its count, its names and its analysis", () => {
        expect(
            decisionRowView({
                id: 7,
                action: "assign",
                items: 5,
                codes: 0,
                names: ["a.mca", "b.mca", "c.mca"],
                analysis: "X 7",
            }),
        ).toEqual({
            id: 7,
            text: "Analysis chosen · 5 files",
            names: "a.mca, b.mca, c.mca and 2 others",
            title: "a.mca, b.mca, c.mca",
            analysis: "→ analysis X 7",
            remove: "Remove this decision: Analysis chosen · 5 files",
            removable: true,
        });
        expect(
            decisionRowView({
                id: 8,
                action: "validate_codes",
                items: 0,
                codes: 2,
                names: [],
                analysis: null,
            }),
        ).toMatchObject({
            text: "Codes validated · 2 codes saved",
            names: "",
            analysis: "",
        });
        expect(
            decisionRowView({
                id: 9,
                action: "other",
                items: 1,
                codes: 0,
                names: ["a.mca"],
                analysis: null,
            }),
        ).toMatchObject({ text: "other · 1 file", names: "a.mca" });
    });

    it("words a technique decision after the analysis and the two techniques", () => {
        expect(
            decisionRowView({
                id: 3,
                action: "technique",
                items: 2,
                codes: 0,
                names: ["a.mca"],
                analysis: null,
                technique: { analysis: "X 7", before: "XRF", after: "FORS" },
            }),
        ).toMatchObject({
            text: "Technique changed · X 7: XRF → FORS",
            remove: "Remove this decision: Technique changed · X 7: XRF → FORS",
        });
        expect(
            decisionRowView({
                id: 4,
                action: "technique",
                items: 0,
                codes: 0,
                names: [],
                analysis: null,
                technique: { analysis: "X 7", before: "", after: "FORS" },
            }).text,
        ).toBe("Technique changed · X 7: — → FORS");
        expect(
            decisionRowView({
                id: 5,
                action: "technique",
                items: 1,
                codes: 0,
                names: [],
                analysis: null,
            }).text,
        ).toBe("Technique changed");
    });

    it("says « and 1 other » in the singular", () => {
        expect(
            decisionRowView({
                id: 1,
                action: "set_aside",
                items: 4,
                codes: 0,
                names: ["a.mca", "b.mca", "c.mca"],
                analysis: null,
            }).names,
        ).toBe("a.mca, b.mca, c.mca and 1 other");
    });

    it("lists five decisions and counts the others", () => {
        const rows = Array.from({ length: 7 }, (_, id) => ({ id }));
        expect(decisionLines(rows, false).shown).toHaveLength(5);
        expect(decisionLines(rows, false).hiddenCount).toBe(2);
        expect(decisionLines(rows, true).hiddenCount).toBe(0);
        expect(decisionLines(rows.slice(0, 5), false).hiddenCount).toBe(0);
    });

    it("always asks before removing every decision", () => {
        expect(removeAllAsk(3)).toBe(
            "Remove the 3 decisions? The files go back to what was proposed after reading.",
        );
    });

    it("says what was removed, and how many later decisions no longer applied", () => {
        const view = { text: "Excluded · 2 files" };
        expect(removedToast({ view, count: 1, dropped: 0 })).toBe(
            "Decision removed: Excluded · 2 files",
        );
        expect(removedToast({ view, count: 2, dropped: 1 })).toBe(
            "Decision removed: Excluded · 2 files · 1 later decision no longer applied and was removed",
        );
        expect(removedToast({ view, count: 3, dropped: 2 })).toContain(
            "2 later decisions no longer applied and were removed",
        );
        expect(removedToast({ all: true, count: 3, dropped: 0 })).toBe(
            "3 decisions removed",
        );
        expect(removedToast({ view, count: 1, dropped: 0, asked: 1 })).toBe(
            "Decision removed: Excluded · 2 files · 1 file needs a new decision",
        );
        expect(
            removedToast({ view, count: 1, dropped: 0, asked: 3 }),
        ).toContain("3 files need a new decision");
    });

    it("labels the tabs and the rail buttons with their counts", () => {
        expect(tabLabel("settle", 4)).toBe("To resolve (4)");
        expect(tabLabel("decisions", 3)).toBe("Decisions (3)");
        expect(railLabel("settle", 4)).toBe("To resolve: 4");
        expect(railLabel("decisions", 3)).toBe("Decisions: 3");
    });
});

describe("saveOutcome", () => {
    const review = { to_decide: 2, no_analysis: 1 };

    it("completes the step when nothing is pending", () => {
        expect(
            saveOutcome({ phase: "review", readyToWrite: true, review }),
        ).toEqual({
            complete: true,
        });
    });

    it("keeps the step open with the in-step notice while files wait", () => {
        const out = saveOutcome({
            phase: "review",
            readyToWrite: false,
            review,
        });
        expect(out.complete).toBe(false);
        expect(out.notice).toBe(
            "Saved. 3 files still await a decision before the next step.",
        );
    });

    it("refuses a phase that is not the review's", () => {
        const out = saveOutcome({
            phase: "preparing",
            readyToWrite: true,
            review,
        });
        expect(out.complete).toBe(false);
        expect(out.notice).toBeUndefined();
        expect(out.error).toBe("The import is not at the « Review » step.");
    });

    it("stays complete once the batch is written", () => {
        expect(
            saveOutcome({ phase: "written", readyToWrite: false, review }),
        ).toEqual({
            complete: true,
        });
    });
});

describe("runReset", () => {
    const saved = { journal: 2, last_id: 5 };
    const fake = (answers) => {
        const calls = [];
        const queue = [...answers];
        return {
            calls,
            api: {
                undoDecision: async () => {
                    calls.push("undo");
                    const next = queue.shift();
                    if (next instanceof Error) throw next;
                    return { last_action: next };
                },
            },
        };
    };

    it("undoes one after the other down to the saved journal", async () => {
        const { api, calls } = fake([
            { id: 7, journal: 3 },
            { id: 5, journal: 2 },
        ]);
        const out = await runReset({
            api,
            runId: "r",
            saved,
            last: { id: 8, journal: 4 },
        });
        expect(calls).toHaveLength(2);
        expect(out).toEqual({
            last: { id: 5, journal: 2 },
            leaves: false,
            undone: 2,
        });
    });

    it("reads the log again and says when the saved state cannot come back", async () => {
        const { api } = fake([{ id: 6, journal: 2 }]);
        const out = await runReset({
            api,
            runId: "r",
            saved,
            last: { id: 6, journal: 3 },
        });
        expect(out.leaves).toBe(true);
        expect(out.last).toEqual({ id: 6, journal: 2 });
    });

    it("does nothing when the log is as saved, and flags a shorter log", async () => {
        const { api, calls } = fake([]);
        const same = await runReset({
            api,
            runId: "r",
            saved,
            last: { id: 5, journal: 2 },
        });
        expect(calls).toHaveLength(0);
        expect(same.leaves).toBe(false);
        const shorter = await runReset({
            api,
            runId: "r",
            saved,
            last: { id: 4, journal: 1 },
        });
        expect(shorter.leaves).toBe(true);
    });

    it("stops at nothing_to_undo and lets any other failure through", async () => {
        const stop = fake([new ApiError(409, "nothing_to_undo")]);
        const out = await runReset({
            api: stop.api,
            runId: "r",
            saved,
            last: { id: 8, journal: 4 },
        });
        expect(out.undone).toBe(0);
        const hard = fake([new ApiError(409, "run_not_in_review")]);
        await expect(
            runReset({
                api: hard.api,
                runId: "r",
                saved,
                last: { id: 8, journal: 4 },
            }),
        ).rejects.toMatchObject({ reason: "run_not_in_review" });
    });
});

describe("conflictHint", () => {
    it("adds the step to go back to for the batch-state refusals", () => {
        const refused = (reason, message = "Refused.") =>
            new ApiError(409, reason, message);
        expect(
            conflictHint(
                refused("items_pending", "Some files are still to decide"),
                "review",
            ),
        ).toEqual({
            text: "Some files are still to decide. Go back to the « Review » step.",
            step: "review",
        });
        expect(
            conflictHint(refused("run_not_in_review"), "preparing").step,
        ).toBe("files");
        expect(conflictHint(refused("run_not_in_review"), "writing").step).toBe(
            "run",
        );
        expect(conflictHint(refused("written"), "written").step).toBe("run");
    });

    it("leaves any other reason alone", () => {
        const error = new ApiError(
            422,
            "unknown_analysis",
            "Unknown analysis.",
        );
        expect(conflictHint(error, "review")).toEqual({
            text: "Unknown analysis.",
            step: null,
        });
    });
});

describe("phaseNote", () => {
    it("says nothing while the review is open, and why it is closed", () => {
        expect(phaseNote("review")).toBe("");
        expect(phaseNote("written")).toBe(
            "The files have been imported: these decisions can no longer be modified.",
        );
        expect(phaseNote("writing")).toBe(
            "The files have been imported: these decisions can no longer be modified.",
        );
        expect(phaseNote("preparing")).toBe("");
    });
});

describe("rangeIds", () => {
    const rows = ["a", "b", "c", "d"].map((id) => ({ id }));

    it("takes the rows between the two, both included, either way", () => {
        expect(rangeIds(rows, "b", "d")).toEqual(["b", "c", "d"]);
        expect(rangeIds(rows, "d", "b")).toEqual(["b", "c", "d"]);
        expect(rangeIds(rows, "c", "c")).toEqual(["c"]);
    });

    it("takes the row alone when the first one is not shown", () => {
        expect(rangeIds(rows, null, "c")).toEqual(["c"]);
        expect(rangeIds(rows, "gone", "c")).toEqual(["c"]);
    });
});

describe("groups, folding and selection", () => {
    const group = (key, ready, pending, aside, single = false) => ({
        key,
        single,
        counts: { ready, pending, aside },
        rows: [],
        allReady: !pending && !aside,
    });

    it("titles a group by its mode", () => {
        expect(groupTitle("1r", "folio")).toBe("Folio 1r");
        expect(groupTitle("f1r", "folio")).toBe("Folio 1r");
        expect(groupTitle("", "folio")).toBe("No folio");
        expect(groupTitle("XRF", "technique")).toBe("XRF");
        expect(groupTitle("", "technique")).toBe("No technique");
        expect(groupTitle("pending", "state")).toBe("Pending decision");
        expect(groupTitle("", "")).toBe("");
    });

    it("counts a group with the non-zero parts only", () => {
        expect(groupCounts(group("a", 3, 2, 0)).text).toBe(
            "3 ready · 2 pending",
        );
        expect(groupCounts(group("a", 0, 0, 1)).text).toBe("1 file excluded");
    });

    it("folds one group, and all of them or none", () => {
        const groups = [
            group("a", 1, 0, 0),
            group("b", 0, 1, 0),
            group("", 1, 0, 0, true),
        ];
        expect([...toggleFold(new Set(["a"]), "a")]).toEqual([]);
        expect([...toggleFold(new Set(), "b")]).toEqual(["b"]);
        expect([...foldAll(groups, new Set())].sort()).toEqual(["a", "b"]);
        expect([...foldAll(groups, new Set(["a", "b"]))]).toEqual([]);
        expect([...foldAll([groups[2]], new Set())]).toEqual([]);
    });

    it("hides the rows of folded groups", () => {
        const groups = [
            { key: "a", single: false, rows: [{ id: 1 }, { id: 2 }] },
            { key: "b", single: false, rows: [{ id: 3 }] },
        ];
        const shown = visibleGroups(groups, new Set(["a"]));
        expect(shown.map((g) => [g.key, g.folded, g.visible.length])).toEqual([
            ["a", true, 0],
            ["b", false, 1],
        ]);
    });

    it("toggles a selection without touching the old one", () => {
        const before = new Set(["a"]);
        const added = toggleSelection(before, ["b", "c"], true);
        expect([...added].sort()).toEqual(["a", "b", "c"]);
        expect([...before]).toEqual(["a"]);
        expect([...toggleSelection(added, ["a", "b"], false)]).toEqual(["c"]);
    });

    it("tells whether a group is all, partly or not selected", () => {
        const g = { rows: [{ id: "a" }, { id: "b" }] };
        expect(groupSelection(g, new Set())).toBe("none");
        expect(groupSelection(g, new Set(["a"]))).toBe("some");
        expect(groupSelection(g, new Set(["a", "b"]))).toBe("all");
    });

    it("drops the selected ids a refresh no longer shows", () => {
        expect([...pruneSelection(new Set(["a", "z"]), [{ id: "a" }])]).toEqual(
            ["a"],
        );
    });
});

describe("row texts", () => {
    it("labels each status", () => {
        expect(statusLabel("ready")).toBe("Ready");
        expect(statusLabel("none")).toBe("No analysis");
        expect(statusLabel("decide")).toBe("Pending decision");
        expect(statusLabel("written")).toBe("Attached");
    });

    it("warns about the format the Analysis already holds", () => {
        expect(extOf("Bruker/f1r.0")).toBe(".0");
        expect(extOf("scan.OPUS")).toBe(".opus");
        expect(extOf("noext")).toBe("");
        expect(sameFormatText("a.asd")).toBe("already .asd");
        expect(sameFormatText("noext")).toBe("already one of this format");
    });

    it("explains a token by its meaning and its source", () => {
        expect(
            tokenTitle({ piece: "F2", meaning: "code", source: "dictionary" }),
        ).toBe("Technique code · code dictionary");
        expect(tokenTitle({ piece: "x", meaning: "odd", source: "" })).toBe(
            "odd · ",
        );
    });
});

describe("causeRowView", () => {
    it("gives the type, the count and the buttons of a cause", () => {
        const view = causeRowView({
            cause: "near_name",
            label: "Similar name",
            pending: 3,
            settled: 0,
            actions: ["validate", "assign"],
        });
        expect(view.type).toBe("Similar name");
        expect(view.count).toBe("3 files pending decision");
        expect(view.see).toBe("See the 3");
        expect(view.buttons.map((b) => b.action)).toEqual(["validate"]);
    });

    it("keeps one pending file's assign button and a singular count", () => {
        const view = causeRowView({
            cause: "near_name",
            label: "Similar name",
            pending: 1,
            settled: 2,
            actions: ["validate", "assign"],
        });
        expect(view.count).toBe("1 file pending decision");
        expect(view.see).toBe("See the file");
        expect(view.buttons.map((b) => b.action)).toEqual([
            "validate",
            "assign",
        ]);
    });
});

describe("picker", () => {
    const row = {
        id: "i1",
        name: "f1r.asd",
        group_folio: "1r",
        technique: { preset: "fors", label: "FORS" },
    };

    it("offers the chips of the row's technique and folio", () => {
        expect(pickerChips(row)).toEqual([
            { key: "technique", value: "fors", text: "Same technique · FORS" },
            { key: "folio", value: "1r", text: "Same folio · f. 1r" },
        ]);
        expect(
            pickerChips({ name: "x", technique: null, group_folio: "" }),
        ).toEqual([]);
        expect(pickerChips(null)).toEqual([]);
    });

    it("builds the request from the chips on, the search and the item", () => {
        const on = { technique: true, folio: true };
        expect(pickerParams({ row, chips: on, q: "ab" })).toEqual({
            q: "ab",
            technique: "fors",
            folio: "1r",
            item: "i1",
        });
        expect(
            pickerParams({
                row,
                chips: { technique: true, folio: false },
                q: "",
            }),
        ).toEqual({
            q: "",
            technique: "fors",
            folio: "",
            item: "i1",
        });
        expect(pickerParams({ row: null, chips: on, q: "" })).toEqual({
            q: "",
            technique: "",
            folio: "",
            item: "",
        });
    });

    it("tags an analysis", () => {
        const tags = analysisTags(
            { proposed: true, already: 2, receives: 3, same_format: true },
            "a.asd",
        );
        expect(tags).toEqual([
            { kind: "prop", text: "proposed" },
            { kind: "plain", text: "already: 2 files" },
            {
                kind: "incoming",
                text: "already receives 3 files of this import",
            },
            { kind: "warn", text: "already .asd" },
        ]);
        expect(analysisTags({ already: 0, receives: 0 }, "x")).toEqual([]);
        expect(
            analysisTags({ already: 1, receives: 1 }, "x").map((t) => t.text),
        ).toEqual([
            "already: 1 file",
            "already receives 1 file of this import",
        ]);
    });
});

describe("dictionary", () => {
    it("lists the user's rows with a date and the common ones", () => {
        const view = codesView({
            codes: [
                {
                    code: "F2",
                    family: "fors",
                    created_at: "2026-11-02T09:00:00+01:00",
                },
                { code: "zz", family: "ignore", created_at: "" },
            ],
            common: [{ code: "XRF", family: "xrf" }],
            families: ["fors", "ignore", "xrf"],
        });
        expect(view.user).toEqual([
            {
                code: "F2",
                family: "fors",
                familyLabel: "FORS",
                added: "2026-11-02",
            },
            {
                code: "zz",
                family: "ignore",
                familyLabel: "Ignore this code",
                added: "",
            },
        ]);
        expect(view.common).toEqual([{ code: "XRF", familyLabel: "XRF" }]);
        expect(view.count).toBe(3);
        expect(view.families.map((f) => f.value)).toEqual([
            "fors",
            "ignore",
            "xrf",
        ]);
    });

    it("keeps an unknown family as the server wrote it", () => {
        const view = codesView({
            codes: [],
            common: [{ code: "Q", family: "odd" }],
            families: [],
        });
        expect(view.common[0].familyLabel).toBe("odd");
    });

    it("sends only the codes a family was chosen for", () => {
        expect(codeChoices({ F2: "fors", X: "" })).toEqual({ F2: "fors" });
        expect(codeChoices({})).toEqual({});
    });
});

describe("chipLabel", () => {
    it("names each chip of the table", () => {
        expect(
            ["all", "decide", "none", "ready", "aside"].map(chipLabel),
        ).toEqual([
            "All",
            "Pending decision",
            "No analysis",
            "Ready",
            "Excluded",
        ]);
    });
});

describe("tabTarget", () => {
    it("wraps the focus inside a dialog", () => {
        expect(tabTarget(3, 2, false)).toBe(0);
        expect(tabTarget(3, 0, true)).toBe(2);
        expect(tabTarget(3, 1, false)).toBeNull();
        expect(tabTarget(3, -1, false)).toBe(0);
        expect(tabTarget(3, -1, true)).toBe(2);
        expect(tabTarget(0, -1, false)).toBeNull();
    });
});

describe("runReset with a fresh read", () => {
    it("judges the saved state on what the log says after the undos", async () => {
        const api = {
            undoDecision: async () => ({ last_action: { id: 5, journal: 2 } }),
        };
        const out = await runReset({
            api,
            runId: "r",
            saved: { journal: 2, last_id: 5 },
            last: { id: 6, journal: 3 },
            reread: async () => ({ id: 9, journal: 2 }),
        });
        expect(out.last).toEqual({ id: 9, journal: 2 });
        expect(out.leaves).toBe(true);
    });
});

describe("setAsideAllLabel", () => {
    it("counts every file still to decide", () => {
        expect(setAsideAllLabel({ to_decide: 2, no_analysis: 1 })).toBe(
            "Exclude all (3)",
        );
    });
});

describe("unlockedRows", () => {
    it("keeps the rows whose view is not locked", () => {
        const rows = [{ id: 1 }, { id: 2 }, { id: 3 }];
        const view = (row) => ({ locked: row.id === 2 });
        expect(unlockedRows(rows, view)).toEqual([{ id: 1 }, { id: 3 }]);
    });
});

describe("analysisLabel", () => {
    it("is the label, the id without one, empty without an analysis", () => {
        expect(analysisLabel({ analysis: { id: "a", label: "X 7" } })).toBe(
            "X 7",
        );
        expect(analysisLabel({ analysis: { id: "a" } })).toBe("a");
        expect(analysisLabel({ analysis: null })).toBe("");
    });
});

describe("analysisTitle", () => {
    it("is the label, the id without one, « No analysis » without an analysis", () => {
        expect(analysisTitle({ id: "a", label: "X 7" })).toBe("X 7");
        expect(analysisTitle({ id: "a" })).toBe("a");
        expect(analysisTitle(null)).toBe("No analysis");
    });
});

describe("the « Reason » menu and the reason of a row", () => {
    it("lists every cause with its files, after « All »", () => {
        expect(
            causeOptions([
                { cause: "not_measure", pending: 0, settled: 2 },
                { cause: "near_name", pending: 1, settled: 1 },
            ]),
        ).toEqual([
            { cause: "", text: "All" },
            { cause: "not_measure", text: "Not a measurement (2)" },
            { cause: "near_name", text: "Similar name (2)" },
        ]);
    });

    it("says why a file is set aside or waits, not what its state says already", () => {
        const row = (cause) => ({ cause });
        expect(rowReason(row("not_measure"), "aside")).toBe(
            "Not a measurement",
        );
        expect(rowReason(row("near_name"), "decide")).toBe("Similar name");
        expect(rowReason(row("to_confirm"), "decide")).toBe("To confirm");
        expect(rowReason(row("no_analysis"), "none")).toBe("");
        expect(rowReason(row("same_target"), "ready")).toBe("");
        expect(rowReason(row(""), "aside")).toBe("");
    });
});
