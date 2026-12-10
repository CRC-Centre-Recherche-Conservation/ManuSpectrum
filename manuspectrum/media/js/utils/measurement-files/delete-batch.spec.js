import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import { ApiError } from "./api";
import { createAlertOf, showUndoReport } from "./alerts";
import { defaultRead, deleteBatch } from "./delete-batch";
import { undoProgress } from "./run-state";
import {
    busyText,
    deleteWarning,
    errorText,
    goneText,
    noBatchText,
    undoFailedText,
    undoingText,
    undoingProgressText,
    undoSlowText,
} from "./messages";

const RUN = (state, extra = {}) => ({
    state,
    summary: { written: { raw_files: 2, csv_files: 2 } },
    ...extra,
});
const REPORT = (extra = {}) => ({
    removed: 4,
    already_gone: 0,
    kept_modified: [],
    not_editable: [],
    failed: 0,
    ...extra,
});

const setup = ({
    runs = [RUN("written")],
    undo,
    forget,
    confirmed = true,
} = {}) => {
    const calls = [];
    const queue = [...runs];
    const api = {
        run: vi.fn(async () => {
            calls.push("run");
            const next = queue.length > 1 ? queue.shift() : queue[0];
            if (next instanceof Error) throw next;
            return next;
        }),
        undo: vi.fn(async () => {
            calls.push("undo");
            if (undo instanceof Error) throw undo;
            return undo;
        }),
        forgetWorkflow: vi.fn(async () => {
            calls.push("forget");
            if (forget) throw forget;
            return {};
        }),
    };
    const confirm = vi.fn(async () => {
        calls.push("confirm");
        return confirmed;
    });
    const onWait = vi.fn();
    const onReport = vi.fn(async () => {
        calls.push("report");
    });
    const sleep = vi.fn(async () => {});
    const start = (extra = {}) =>
        deleteBatch({
            api,
            runId: "r1",
            confirm,
            onWait,
            onReport,
            sleep,
            ...extra,
        });
    return { api, calls, confirm, onWait, onReport, sleep, start };
};

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

describe("deleteBatch", () => {
    it("asks, forgets the workflow and skips the undo when the run is gone", async () => {
        const t = setup({ runs: [new ApiError(404, "gone")] });
        const out = await t.start();
        expect(out).toEqual({ leave: true });
        expect(t.confirm).toHaveBeenCalledWith(goneText());
        expect(t.calls).toEqual(["run", "confirm", "forget"]);
    });

    it("says no batch was ever started when the first step was never saved", async () => {
        const t = setup({ runs: [new ApiError(404, "gone")] });
        expect(await t.start({ created: () => false })).toEqual({
            leave: true,
        });
        expect(t.confirm).toHaveBeenCalledWith(noBatchText());
        expect(noBatchText()).not.toContain("30 days");
    });

    it("stops waiting for an undo that never ends and keeps the history", async () => {
        const t = setup({
            runs: [RUN("written"), RUN("undoing")],
            undo: { state: "undoing" },
        });
        const out = await t.start({ maxWaitMs: 6000 });
        expect(out).toEqual({ leave: false, message: undoSlowText() });
        expect(t.sleep).toHaveBeenCalledTimes(3);
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("settles at once, with nothing pending, when the alert is closed with its ×", async () => {
        // Arches' `viewmodels/alert`: `close` alone, as the × binds it.
        class Alert {
            constructor(type, title, text, cancel, ok) {
                this.close = () => {};
                this.cancel = () => {
                    this.close();
                    cancel();
                };
                this.ok = () => {
                    this.close();
                    ok();
                };
            }
        }
        const shown = [];
        const alertOf = createAlertOf({
            AlertViewModel: Alert,
            show: (alert) => shown.push(alert),
            title: "Delete",
        });
        const t = setup();
        const confirm = (text) => alertOf("ep-alert-red", text, true);
        const first = t.start({ confirm });
        await vi.waitFor(() => expect(shown).toHaveLength(1));
        shown[0].close();
        expect(await first).toEqual({ leave: false });
        const second = t.start({ confirm });
        await vi.waitFor(() => expect(shown).toHaveLength(2));
        shown[1].close();
        expect(await second).toEqual({ leave: false });
        expect(t.api.undo).not.toHaveBeenCalled();
    });

    it("keeps everything when the gone confirmation is refused", async () => {
        const t = setup({
            runs: [new ApiError(404, "gone")],
            confirmed: false,
        });
        expect(await t.start()).toEqual({ leave: false });
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("stops without deleting anything when the session has expired", async () => {
        const t = setup({ runs: [new ApiError(403, "forbidden")] });
        const out = await t.start();
        expect(out).toEqual({ leave: false, message: errorText("forbidden") });
        expect(t.confirm).not.toHaveBeenCalled();
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("stops on a network failure reading the run", async () => {
        const t = setup({ runs: [new ApiError(0, "network")] });
        expect((await t.start()).message).toBe(errorText("network"));
        expect(t.api.undo).not.toHaveBeenCalled();
    });

    it.each(["writing", "preparing"])(
        "refuses without asking while %s",
        async (state) => {
            const t = setup({ runs: [RUN(state)] });
            const out = await t.start();
            expect(out).toEqual({ leave: false, message: busyText(state) });
            expect(t.confirm).not.toHaveBeenCalled();
            expect(t.api.undo).not.toHaveBeenCalled();
        },
    );

    it("shows the server's 409 when the run turns writing after the read", async () => {
        const t = setup({
            undo: new ApiError(409, "writing", "Busy writing."),
        });
        const out = await t.start();
        expect(out).toEqual({ leave: false, message: "Busy writing." });
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("does not undo when the confirmation is refused", async () => {
        const t = setup({ confirmed: false });
        expect(await t.start()).toEqual({ leave: false });
        expect(t.confirm).toHaveBeenCalledWith(deleteWarning(RUN("written")));
        expect(t.api.undo).not.toHaveBeenCalled();
    });

    it("reports the kept additions, then forgets the workflow", async () => {
        const report = REPORT({
            kept_modified: [{ name: "a.0", label: "IR09" }],
        });
        const t = setup({ undo: { state: "undone", report } });
        expect(await t.start()).toEqual({ leave: true });
        expect(t.calls).toEqual(["run", "confirm", "undo", "report", "forget"]);
        expect(t.onReport.mock.calls[0][0].join(" ")).toContain("IR09");
    });

    it("waits for the report alert to be closed before forgetting the workflow", async () => {
        const shown = [];
        const alertOf = createAlertOf({
            AlertViewModel: class {
                constructor(type, title, text, cancel, ok) {
                    Object.assign(this, { type, title, text });
                    this.close = () => {};
                    this.ok = () => {
                        this.close();
                        ok();
                    };
                }
            },
            show: (alert) => shown.push(alert),
            title: "Delete",
        });
        const t = setup({
            undo: {
                state: "undone",
                report: REPORT({
                    kept_modified: [{ name: "<b>a.0</b>", label: "IR09" }],
                }),
            },
        });
        const done = t.start({
            onReport: (lines) => showUndoReport(alertOf, lines),
        });
        await vi.waitFor(() => expect(shown).toHaveLength(1));
        expect(shown[0].type).toBe("ep-alert-blue mf-alert-report");
        expect(shown[0].text).toContain("IR09");
        expect(shown[0].text).not.toContain("<b>");
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
        shown[0].ok();
        expect(await done).toEqual({ leave: true });
        expect(t.api.forgetWorkflow).toHaveBeenCalledTimes(1);
    });

    it("does not report when nothing was kept", async () => {
        const t = setup({ undo: { state: "undone", report: REPORT() } });
        await t.start();
        expect(t.onReport).not.toHaveBeenCalled();
        expect(t.api.forgetWorkflow).toHaveBeenCalledTimes(1);
    });

    it("polls an undo in progress until undone", async () => {
        const kept = REPORT({ kept_modified: [{ name: "a.0", label: "X" }] });
        const t = setup({
            runs: [
                RUN("written"),
                RUN("undoing"),
                RUN("undone", { report: kept }),
            ],
            undo: { state: "undoing" },
        });
        expect(await t.start()).toEqual({ leave: true });
        expect(t.sleep.mock.calls).toEqual([[2000], [2000]]);
        expect(t.onWait).toHaveBeenCalledWith(undoingText());
        expect(t.onReport).toHaveBeenCalledTimes(1);
        expect(t.calls.at(-1)).toBe("forget");
    });

    it("shows the progress at each poll when the run carries counts", async () => {
        const t = setup({
            runs: [
                RUN("written"),
                RUN("undoing", { counts: { written: 3, removed: 1 } }),
                RUN("undoing", { counts: { written: 1, removed: 3 } }),
                RUN("undone", { counts: { removed: 4 } }),
            ],
            undo: { state: "undoing" },
        });
        expect(await t.start()).toEqual({ leave: true });
        expect(t.onWait.mock.calls).toEqual([
            [undoingText()],
            [undoingProgressText({ done: 1, total: 4, percent: 25 })],
            [undoingProgressText({ done: 3, total: 4, percent: 75 })],
        ]);
    });

    it("reads the counts through the adapter's own rule", async () => {
        const t = setup({
            runs: [
                RUN("written"),
                RUN("undoing", { rows: { written: 1, undone: 1 } }),
                RUN("undone"),
            ],
            undo: { state: "undoing" },
        });
        const read = {
            ...defaultRead,
            progress: (run) => undoProgress(run.rows, ["undone", "kept"]),
        };
        await t.start({ read });
        expect(t.onWait).toHaveBeenCalledWith(
            undoingProgressText({ done: 1, total: 2, percent: 50 }),
        );
    });

    it("keeps the fixed text when the answer carries no count", async () => {
        const t = setup({
            runs: [RUN("written"), RUN("undoing"), RUN("undone")],
            undo: { state: "undoing" },
        });
        await t.start();
        expect(t.onWait.mock.calls).toEqual([[undoingText()]]);
    });

    it("keeps the history when the undo ends with failed items", async () => {
        const t = setup({
            runs: [
                RUN("written"),
                RUN("undoing", { report: REPORT({ failed: 1 }) }),
            ],
            undo: { state: "undoing" },
        });
        const out = await t.start();
        expect(out).toEqual({ leave: false, message: undoFailedText() });
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("asks again and undoes again after a failed undo", async () => {
        const t = setup({
            runs: [
                RUN("undoing", { report: REPORT({ failed: 1 }) }),
                RUN("undone", { report: REPORT() }),
            ],
            undo: { state: "undoing" },
        });
        expect(await t.start()).toEqual({ leave: true });
        expect(t.calls.slice(0, 3)).toEqual(["run", "confirm", "undo"]);
        expect(t.api.forgetWorkflow).toHaveBeenCalledTimes(1);
    });

    it("answers a second call with the running promise", async () => {
        const t = setup({ undo: { state: "undone", report: REPORT() } });
        const first = t.start();
        const second = t.start();
        expect(second).toBe(first);
        await first;
        expect(t.api.undo).toHaveBeenCalledTimes(1);
        await t.start();
        expect(t.api.undo).toHaveBeenCalledTimes(2);
    });

    it("counts a run that vanishes during the undo as undone", async () => {
        const t = setup({
            runs: [RUN("written"), new ApiError(404, "gone")],
            undo: { state: "undoing" },
        });
        expect(await t.start()).toEqual({ leave: true });
    });

    it("stops with the session text when it expires while polling", async () => {
        const t = setup({
            runs: [RUN("written"), new ApiError(403, "forbidden")],
            undo: { state: "undoing" },
        });
        const out = await t.start();
        expect(out).toEqual({ leave: false, message: errorText("forbidden") });
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("rides out a short network failure while polling, then gives up", async () => {
        const net = new ApiError(0, "network");
        const ok = setup({
            runs: [RUN("written"), net, RUN("undone", { report: REPORT() })],
            undo: { state: "undoing" },
        });
        expect(await ok.start()).toEqual({ leave: true });

        const down = setup({
            runs: [RUN("written"), net],
            undo: { state: "undoing" },
        });
        expect((await down.start()).message).toBe(errorText("network"));
        expect(down.sleep).toHaveBeenCalledTimes(3);
        expect(down.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("says why the page stays when the history cannot be deleted", async () => {
        const t = setup({
            undo: { state: "undone", report: REPORT() },
            forget: new ApiError(403, "forbidden"),
        });
        expect(await t.start()).toEqual({
            leave: false,
            message: errorText("forbidden"),
        });
    });
});

describe("deleteBatch with another workflow's read", () => {
    const read = (reports, extra = {}) => ({
        run: vi.fn(async (api, runId) => ({
            state: (await api.run(runId)).state,
        })),
        report: vi.fn(async () => reports.shift() ?? null),
        warning: vi.fn(() => "Delete this campaign?"),
        lines: vi.fn((report) =>
            report && report.kept.length ? ["kept"] : [],
        ),
        failed: vi.fn((report) => Boolean(report && report.failed)),
        ...extra,
    });

    it("confirms with read.warning, fetches the report through read.report and shows read.lines", async () => {
        const t = setup({
            runs: [RUN("written")],
            undo: { state: "undone" },
        });
        const custom = read([{ kept: ["a"], failed: 0 }]);
        const out = await t.start({ read: custom });
        expect(out).toEqual({ leave: true });
        expect(t.confirm).toHaveBeenCalledWith("Delete this campaign?");
        expect(custom.report).toHaveBeenCalledWith(
            t.api,
            "r1",
            expect.objectContaining({ state: "undone" }),
        );
        expect(t.onReport).toHaveBeenCalledWith(["kept"]);
        expect(t.api.forgetWorkflow).toHaveBeenCalledWith("r1");
    });

    it("keeps the history when read.failed says the undo left failures", async () => {
        const t = setup({
            runs: [RUN("written"), RUN("undoing")],
            undo: { state: "undoing" },
        });
        const custom = read([null, { kept: [], failed: 2 }]);
        const out = await t.start({ read: custom });
        expect(out).toEqual({ leave: false, message: undoFailedText() });
        expect(t.api.forgetWorkflow).not.toHaveBeenCalled();
    });

    it("words the sequence through read.texts, each missing sentence falling back to the default", async () => {
        const texts = {
            gone: vi.fn(() => "no such campaign"),
            noBatch: vi.fn(() => "no campaign started"),
            undoing: vi.fn(() => "removing"),
            undoFailed: vi.fn(() => "campaign kept"),
        };
        const gone = setup({ runs: [new ApiError(404, "gone")] });
        await gone.start({ read: read([], { texts }) });
        expect(gone.confirm).toHaveBeenCalledWith("no such campaign");

        const never = setup({ runs: [new ApiError(404, "gone")] });
        await never.start({ created: () => false, read: read([], { texts }) });
        expect(never.confirm).toHaveBeenCalledWith("no campaign started");

        const failing = setup({
            runs: [RUN("written"), RUN("undoing")],
            undo: { state: "undoing" },
        });
        const out = await failing.start({
            read: read([null, { kept: [], failed: 2 }], { texts }),
        });
        expect(failing.onWait).toHaveBeenCalledWith("removing");
        expect(out).toEqual({ leave: false, message: "campaign kept" });

        const busy = setup({ runs: [RUN("writing")] });
        expect(await busy.start({ read: read([], { texts }) })).toEqual({
            leave: false,
            message: busyText("writing"),
        });
    });

    it("shows nothing when read.lines is empty", async () => {
        const t = setup({ undo: { state: "undone" } });
        await t.start({ read: read([{ kept: [], failed: 0 }]) });
        expect(t.onReport).not.toHaveBeenCalled();
    });
});
