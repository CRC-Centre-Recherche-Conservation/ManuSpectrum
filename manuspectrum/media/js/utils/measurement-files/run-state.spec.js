import { describe, expect, it } from "vitest";

import { ApiError } from "./api";
import {
    canExecute,
    elapsed,
    nextHint,
    pct,
    phase,
    prepareProgress,
    resetLeavesChanges,
    resetPlan,
    reviewBar,
    reviewDirty,
    stepComplete,
    writeProgress,
    toDecideCount,
    undoProgress,
} from "./run-state";

const STEPS = ["document", "files", "review", "run"];
const PHASES = [
    "collecting",
    "preparing",
    "review",
    "writing",
    "written",
    "undoing",
];

describe("phase", () => {
    it("reads the run state and the gone errors", () => {
        expect(phase(new ApiError(404, "gone"))).toBe("gone");
        expect(phase(new ApiError(403, "forbidden"))).toBe("gone");
        expect(phase(new ApiError(0, "network"))).toBeNull();
        for (const state of [...PHASES, "undone"]) {
            expect(phase({ state })).toBe(state);
        }
        expect(phase({ state: "other" })).toBeNull();
        expect(phase(null)).toBeNull();
    });
});

describe("stepComplete", () => {
    const at = (step, p, extra = {}) =>
        stepComplete(step, { phase: p, ...extra });

    it("review: ready and clean in review, or past it", () => {
        expect(at("review", "review", { readyToWrite: true })).toBe(true);
        expect(
            at("review", "review", { readyToWrite: true, dirty: true }),
        ).toBe(false);
        expect(at("review", "review", { readyToWrite: false })).toBe(false);
        expect(at("review", "review")).toBe(false);
        expect(at("review", "writing")).toBe(true);
        expect(at("review", "written")).toBe(true);
        expect(at("review", "preparing", { readyToWrite: true })).toBe(false);
    });

    it("run: only once written", () => {
        expect(at("run", "written")).toBe(true);
        expect(at("run", "writing")).toBe(false);
        expect(at("run", "review", { readyToWrite: true })).toBe(false);
    });

    it("files is complete once the read started", () => {
        expect(at("files", "collecting")).toBe(false);
        expect(at("files", "undoing")).toBe(false);
        for (const p of ["preparing", "review", "writing", "written"]) {
            expect(at("files", p)).toBe(true);
        }
        expect(at("document", "collecting")).toBe(true);
    });

    it("is false for every step once gone or undone", () => {
        for (const p of ["gone", "undone"]) {
            for (const step of STEPS) {
                expect(at(step, p, { readyToWrite: true, dirty: false })).toBe(
                    false,
                );
            }
        }
        expect(at("nothing", "review")).toBe(false);
    });
});

describe("reviewBar", () => {
    it("totals and shares with two decimals", () => {
        const bar = reviewBar({
            ready: 2,
            to_decide: 1,
            no_analysis: 1,
            aside: 0,
        });
        expect(bar.total).toBe(4);
        expect(bar.widths).toEqual({
            ready: "50.00%",
            toDecide: "25.00%",
            noAnalysis: "25.00%",
            aside: "0.00%",
        });
    });

    it("an empty review has no width", () => {
        const bar = reviewBar({});
        expect(bar.total).toBe(0);
        expect(bar.widths.ready).toBe("0.00%");
    });
});

describe("nextHint", () => {
    it("asks to decide, counting files without an analysis", () => {
        expect(nextHint({ to_decide: 2, no_analysis: 1 }, false)).toEqual({
            kind: "decide",
            n: 3,
            noAnalysis: 1,
        });
    });

    it("says the review is complete, or nothing before a file is read", () => {
        const done = { ready: 1, to_decide: 0, no_analysis: 0, aside: 2 };
        expect(nextHint(done, false)).toEqual({ kind: "done" });
        expect(nextHint({ ...done, ready: 0 }, false)).toEqual({
            kind: "done",
        });
        expect(nextHint({}, false)).toBeNull();
    });

    it("says nothing in a read-only review", () => {
        expect(nextHint({ to_decide: 2, no_analysis: 1 }, true)).toBeNull();
    });
});

describe("writeProgress", () => {
    it("counts tiles and failures", () => {
        expect(
            writeProgress(
                { planned: { tiles: 10 }, written: { tiles: 4 } },
                { failed: 1 },
            ),
        ).toEqual({ done: 4, total: 10, percent: 40, failed: 1 });
    });

    it("rounds down and has no percent without a plan", () => {
        expect(
            writeProgress({ planned: { tiles: 3 }, written: { tiles: 2 } }, {})
                .percent,
        ).toBe(66);
        expect(
            writeProgress({ planned: { tiles: 0 }, written: { tiles: 0 } }, {})
                .percent,
        ).toBe(0);
    });
});

describe("canExecute", () => {
    const summary = (tiles, pending = {}) => ({
        planned: { tiles },
        review: { to_decide: 0, no_analysis: 0, ...pending },
    });

    it("refuses while files wait for a decision, naming how many", () => {
        expect(
            canExecute({
                phase: "review",
                readyToWrite: false,
                summary: summary(4, { to_decide: 1, no_analysis: 1 }),
            }),
        ).toEqual({ ok: false, reason: "pending", n: 2 });
    });

    it("trusts the server flag, not the counts", () => {
        expect(
            canExecute({
                phase: "review",
                readyToWrite: true,
                summary: summary(4, { to_decide: 2 }),
            }),
        ).toEqual({ ok: true });
    });

    it("refuses an empty plan and a wrong phase", () => {
        expect(
            canExecute({
                phase: "review",
                readyToWrite: true,
                summary: summary(0),
            }),
        ).toEqual({ ok: false, reason: "nothing" });
        expect(
            canExecute({
                phase: "writing",
                readyToWrite: true,
                summary: summary(4),
            }),
        ).toEqual({ ok: false, reason: "phase" });
    });
});

describe("saving and resetting", () => {
    const saved = { journal: 3, last_id: 30 };

    it("reviewDirty compares the length and the newest id", () => {
        expect(reviewDirty(saved, { journal: 3, id: 30 })).toBe(false);
        expect(reviewDirty(saved, { journal: 4, id: 41 })).toBe(true);
        expect(reviewDirty(saved, { journal: 3, id: 31 })).toBe(true);
        expect(reviewDirty(saved, { journal: 2, id: 20 })).toBe(true);
        expect(reviewDirty(saved, null)).toBe(true);
        expect(reviewDirty({ journal: 0, last_id: null }, null)).toBe(false);
    });

    it("resetPlan counts the entries added since the save", () => {
        expect(resetPlan(saved, { journal: 5, id: 50 })).toBe(2);
        expect(resetPlan(saved, { journal: 2, id: 20 })).toBe(0);
        expect(resetPlan(saved, { journal: 3, id: 31 })).toBe(0);
        expect(resetPlan({ journal: 0, last_id: null }, null)).toBe(0);
    });

    it("resetLeavesChanges: undo then decide again cannot be reset", () => {
        expect(resetLeavesChanges(saved, { journal: 3, id: 31 })).toBe(true);
        expect(resetLeavesChanges(saved, { journal: 3, id: 30 })).toBe(false);
    });

    it("resetLeavesChanges: entries below the save cannot be restored", () => {
        expect(resetLeavesChanges(saved, { journal: 2, id: 20 })).toBe(true);
        expect(resetLeavesChanges(saved, null)).toBe(true);
        expect(resetLeavesChanges({ journal: 0, last_id: null }, null)).toBe(
            false,
        );
    });

    it("resetLeavesChanges: a longer log is reset by undoing, unless its newest entry is older", () => {
        expect(resetLeavesChanges(saved, { journal: 5, id: 50 })).toBe(false);
        expect(resetLeavesChanges(saved, { journal: 5, id: 25 })).toBe(true);
        expect(
            resetLeavesChanges(
                { journal: 0, last_id: null },
                { journal: 2, id: 9 },
            ),
        ).toBe(false);
    });
});

describe("elapsed", () => {
    const start = "2026-11-29T10:00:00Z";

    it("is mm:ss, then h:mm:ss from one hour", () => {
        expect(elapsed(start, Date.parse("2026-11-29T10:01:05Z"))).toBe(
            "01:05",
        );
        expect(elapsed(start, Date.parse("2026-11-29T11:01:05Z"))).toBe(
            "1:01:05",
        );
        expect(elapsed(start, Date.parse("2026-11-29T10:00:00Z"))).toBe(
            "00:00",
        );
    });

    it("never goes negative", () => {
        expect(elapsed(start, Date.parse("2026-11-29T09:59:00Z"))).toBe(
            "00:00",
        );
    });
});

describe("toDecideCount", () => {
    it("adds the files pending decision and those without an analysis", () => {
        expect(toDecideCount({ to_decide: 2, no_analysis: 3, ready: 9 })).toBe(
            5,
        );
    });
    it("reads a missing count as zero", () => {
        expect(toDecideCount({})).toBe(0);
        expect(toDecideCount(undefined)).toBe(0);
    });
});

describe("prepareProgress", () => {
    it("counts prepared and failed against the total, with the last file read", () => {
        expect(
            prepareProgress(
                { total: 10, prepared: 3, failed: 1, queued: 5, claimed: 1 },
                [{ name: "a" }, { name: "b" }],
            ),
        ).toEqual({ done: 4, total: 10, percent: 40, lastRead: "a" });
    });

    it("is zero without a count and has no last file without a recent row", () => {
        expect(prepareProgress({}, undefined)).toEqual({
            done: 0,
            total: 0,
            percent: 0,
            lastRead: "",
        });
    });
});

describe("pct", () => {
    it("is a two-decimal percentage, 0% for an empty total", () => {
        expect(pct(1, 3)).toBe("33.33%");
        expect(pct(5, 5)).toBe("100.00%");
        expect(pct(0, 0)).toBe("0.00%");
    });
});

describe("undoProgress", () => {
    it("counts what the undo has dealt with against what it started with", () => {
        expect(
            undoProgress({ written: 6, removed: 3, kept: 1, failed: 2 }),
        ).toEqual({ done: 4, total: 10, percent: 40 });
    });

    it("takes the states to read as arguments", () => {
        expect(
            undoProgress({ written: 1, undone: 1, kept: 2 }, [
                "undone",
                "kept",
            ]),
        ).toEqual({ done: 3, total: 4, percent: 75 });
    });

    it("rounds the percentage down and never passes 100", () => {
        expect(undoProgress({ written: 2, removed: 1 }).percent).toBe(33);
    });

    it("is null without a count or with nothing to undo", () => {
        expect(undoProgress(undefined)).toBeNull();
        expect(undoProgress({})).toBeNull();
        expect(undoProgress({ failed: 3 })).toBeNull();
    });
});
