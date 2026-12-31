import { describe, expect, it } from "vitest";

import { ApiError } from "../measurement-files/api";
import {
    editable,
    lockOf,
    resumeStep,
    stepComplete,
    whereTo,
    writeProgress,
} from "./run";

const STATES = [
    "collecting",
    "preparing",
    "review",
    "writing",
    "written",
    "undoing",
    "undone",
];
const STEPS = ["document", "data", "table", "image", "create", "summary"];

const run = (state, extra = {}) => ({
    id: "r1",
    state,
    rows: {},
    phase: null,
    counts: { total: 0 },
    rowTotals: { total: 0, ready: 0 },
    ...extra,
});
const withRows = (state, total = 3) =>
    run(state, { counts: { total: 2 }, rowTotals: { total, ready: total } });
const GONE = new ApiError(404, "gone");

describe("stepComplete", () => {
    it.each([
        [
            "collecting",
            {
                document: true,
                data: false,
                table: false,
                image: false,
                create: false,
            },
        ],
        [
            "preparing",
            {
                document: true,
                data: false,
                table: false,
                image: false,
                create: false,
            },
        ],
        [
            "review",
            {
                document: true,
                data: true,
                table: true,
                image: true,
                create: false,
            },
        ],
        [
            "writing",
            {
                document: true,
                data: true,
                table: true,
                image: true,
                create: false,
            },
        ],
        [
            "written",
            {
                document: true,
                data: true,
                table: true,
                image: true,
                create: true,
            },
        ],
        [
            "undoing",
            {
                document: true,
                data: false,
                table: false,
                image: false,
                create: false,
            },
        ],
        [
            "undone",
            {
                document: false,
                data: false,
                table: false,
                image: false,
                create: false,
            },
        ],
    ])("%s", (state, expected) => {
        for (const step of Object.keys(expected)) {
            expect([step, stepComplete(step, withRows(state))]).toEqual([
                step,
                expected[step],
            ]);
        }
    });

    it("data needs a row from review on", () => {
        expect(stepComplete("data", withRows("review", 0))).toBe(false);
        expect(stepComplete("data", withRows("written", 0))).toBe(false);
        expect(stepComplete("data", withRows("review", 1))).toBe(true);
    });

    it("table follows the same rule as data: it is shown only once rows exist", () => {
        expect(stepComplete("table", withRows("review", 0))).toBe(false);
    });

    it("a missing run completes nothing", () => {
        for (const step of STEPS) {
            expect(stepComplete(step, GONE)).toBe(false);
            expect(stepComplete(step, null)).toBe(false);
        }
    });

    it("an unknown step and the summary are never complete by themselves", () => {
        expect(stepComplete("nope", withRows("written"))).toBe(false);
        expect(stepComplete("summary", withRows("written"))).toBe(false);
    });

    it("reads a run without totals as empty", () => {
        expect(stepComplete("data", { state: "review" })).toBe(false);
    });
});

describe("editable", () => {
    it.each([
        ["collecting", true],
        ["preparing", false],
        ["review", true],
        ["writing", false],
        ["written", false],
        ["undoing", false],
        ["undone", false],
    ])("%s", (state, expected) => {
        expect(editable(run(state))).toBe(expected);
    });

    it("a missing run is not editable", () => {
        expect(editable(GONE)).toBe(false);
        expect(editable(null)).toBe(false);
    });
});

describe("lockOf", () => {
    it("is open while collecting with nothing deposited", () => {
        expect(lockOf(run("collecting"))).toEqual({
            document: false,
            project: false,
        });
    });

    it("locks once something is deposited", () => {
        expect(
            lockOf(run("collecting", { counts: { measure: 1, total: 1 } })),
        ).toEqual({ document: true, project: true });
    });

    it.each(STATES.filter((s) => s !== "collecting"))(
        "locks in %s even without a count",
        (state) => {
            expect(lockOf(run(state))).toEqual({
                document: true,
                project: true,
            });
        },
    );

    it("a run answered without counts locks by its state alone", () => {
        expect(lockOf({ state: "collecting" })).toEqual({
            document: false,
            project: false,
        });
    });

    it("no run, nothing locked", () => {
        expect(lockOf(null)).toEqual({ document: false, project: false });
        expect(lockOf(GONE)).toEqual({ document: false, project: false });
    });
});

describe("whereTo", () => {
    const at = (state, step, extra) => whereTo(withRows(state, 3), step, extra);

    it("collecting sends the table and the creation to the data step", () => {
        expect(at("collecting", "document")).toBeNull();
        expect(at("collecting", "data")).toBeNull();
        expect(at("collecting", "table")).toEqual({
            step: "data",
            key: "collecting",
        });
        expect(at("collecting", "image")).toEqual({
            step: "data",
            key: "collecting",
        });
        expect(at("collecting", "create")).toEqual({
            step: "data",
            key: "collecting",
        });
        expect(at("collecting", "summary")).toEqual({
            step: "data",
            key: "collecting",
        });
    });

    it("preparing shows the data step's progress and sends the others there", () => {
        expect(at("preparing", "data")).toBeNull();
        expect(at("preparing", "document")).toBeNull();
        expect(at("preparing", "table")).toEqual({
            step: "data",
            key: "preparing",
        });
        expect(at("preparing", "image")).toEqual({
            step: "data",
            key: "preparing",
        });
        expect(at("preparing", "create")).toEqual({
            step: "data",
            key: "preparing",
        });
    });

    it("review opens every step but the summary", () => {
        for (const step of ["document", "data", "table", "image", "create"]) {
            expect(at("review", step)).toBeNull();
        }
        expect(at("review", "summary")).toEqual({
            step: "create",
            key: "review",
        });
    });

    it("review without a row sends the table and the creation back to the data", () => {
        const empty = withRows("review", 0);
        expect(whereTo(empty, "table")).toEqual({
            step: "data",
            key: "no_rows",
        });
        expect(whereTo(empty, "image")).toEqual({
            step: "data",
            key: "no_rows",
        });
        expect(whereTo(empty, "create")).toEqual({
            step: "data",
            key: "no_rows",
        });
        expect(whereTo(empty, "data")).toBeNull();
    });

    it("writing keeps every step readable and sends the summary to the creation", () => {
        for (const step of ["document", "data", "table", "image", "create"]) {
            expect(at("writing", step)).toBeNull();
        }
        expect(at("writing", "summary")).toEqual({
            step: "create",
            key: "writing",
        });
    });

    it("written opens all, summary included", () => {
        for (const step of STEPS) expect(at("written", step)).toBeNull();
    });

    it("undoing sends every step but the creation to the creation", () => {
        expect(at("undoing", "create")).toBeNull();
        for (const step of ["document", "data", "table", "image", "summary"]) {
            expect(at("undoing", step)).toEqual({
                step: "create",
                key: "undoing",
            });
        }
    });

    it("undone sends every step to the document", () => {
        for (const step of STEPS) {
            expect(at("undone", step)).toEqual({
                step: "document",
                key: "undone",
            });
        }
    });

    it("a missing run (404) sends every step to the document", () => {
        for (const step of STEPS) {
            expect(whereTo(GONE, step)).toEqual({
                step: "document",
                key: "gone",
            });
        }
    });

    it("a run not read yet, or a failure that is not a 404, sends nowhere", () => {
        expect(whereTo(null, "table")).toBeNull();
        expect(whereTo(new ApiError(0, "network"), "table")).toBeNull();
    });
});

describe("writeProgress", () => {
    it("counts written against ready, written and failed", () => {
        expect(
            writeProgress(
                run("writing", {
                    rows: { ready: 6, written: 3, failed: 1, draft: 4 },
                    phase: "rows",
                }),
            ),
        ).toEqual({
            done: 3,
            total: 10,
            failed: 1,
            phase: "rows",
            percent: 30,
        });
    });

    it("is whole at the files stage", () => {
        expect(
            writeProgress(
                run("writing", { rows: { written: 5 }, phase: "files" }),
            ),
        ).toEqual({
            done: 5,
            total: 5,
            failed: 0,
            phase: "files",
            percent: 100,
        });
    });

    it("rounds down and never passes 100", () => {
        expect(
            writeProgress(run("writing", { rows: { ready: 2, written: 1 } }))
                .percent,
        ).toBe(33);
    });

    it("a run with nothing to write is at 0", () => {
        expect(writeProgress(run("writing"))).toEqual({
            done: 0,
            total: 0,
            failed: 0,
            phase: null,
            percent: 0,
        });
    });

    it("a written run is whole", () => {
        expect(
            writeProgress(run("written", { rows: { written: 4, failed: 1 } })),
        ).toEqual({ done: 4, total: 5, failed: 1, phase: null, percent: 80 });
    });

    it("a missing run or one without rows reads as empty", () => {
        expect(writeProgress(null).total).toBe(0);
        expect(writeProgress({ state: "writing" }).percent).toBe(0);
    });
});

describe("resumeStep", () => {
    it("opens the step a run had reached", () => {
        expect(resumeStep(run("writing"))).toBe("create");
        expect(resumeStep(run("undoing"))).toBe("create");
        expect(resumeStep(run("written"))).toBe("summary");
        expect(resumeStep({ ...run("review"), rowTotals: { total: 3 } })).toBe(
            "table",
        );
    });

    it("stays on the first step for a run that has nothing further to show", () => {
        expect(resumeStep(run("collecting"))).toBeNull();
        expect(resumeStep(run("preparing"))).toBeNull();
        expect(resumeStep(run("review"))).toBeNull();
        expect(resumeStep(run("undone"))).toBeNull();
        expect(resumeStep(null)).toBeNull();
    });
});
