import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// A function, called by the template mocks: an import at hoist time would resolve the setup
// file's queued mocks concurrently with this file's, and setup's `arches` could win.
const tpl = vi.hoisted(() => async () => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            "manuspectrum/templates/views/components/workflows/measurement-files-workflow/mf-run-step.htm",
            "utf8",
        )
        .replace("{% load i18n %}", "")
        .replace(
            /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
            (m, a, b) => a || b,
        );
});
vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: {
            transaction_reverse: (id) => "/tx/" + id,
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
        },
    },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-run-step.htm",
    async () => ({ default: await tpl() }),
);

import ko from "knockout";
import { createApi } from "utils/measurement-files/api";
import { runStores } from "utils/measurement-files/run-store";
import "views/components/workflows/measurement-files-workflow/mf-run-step";

const PLANNED = {
    raw_files: 2,
    csv_files: 3,
    tiles: 5,
    analyses: 2,
    same_format: 1,
    displays: { auto: 2, chosen: 1, none: 0 },
};
let run;
let calls;
let refusal;

const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    calls.push(method + " " + url);
    if (refusal && method === "POST") throw refusal;
    if (/\/write$/.test(url)) {
        run = { ...run, state: "writing" };
        return { state: "writing" };
    }
    if (/\/retry$/.test(url)) {
        run = { ...run, state: "writing" };
        return { state: "writing", retried: 1 };
    }
    if (/\/items\?/.test(url)) {
        return {
            items: [
                { id: "a", format: "asd" },
                { id: "b", format: "asd" },
                { id: "c", format: "csv" },
            ],
            pages: 1,
        };
    }
    if (/\/runs\/r1$/.test(url)) return run;
    throw new Error("unexpected " + url);
};

const REVIEW = {
    state: "review",
    stop_requested: false,
    counts: { total: 5, prepared: 5, failed: 0 },
    summary: {
        planned: PLANNED,
        written: { tiles: 0 },
        review: { ready: 4, to_decide: 0, no_analysis: 1, aside: 0 },
    },
    ready_to_write: true,
    recent: [],
};

let fakeTimers = false;
const settle = async () => {
    for (let i = 0; i < 30; i += 1) {
        if (fakeTimers) await vi.advanceTimersByTimeAsync(0);
        else await new Promise((r) => setTimeout(r, 0));
    }
};

const mount = async (savedData = null, runStore = null) => {
    window.fetch = vi.fn(async (url, init) => {
        try {
            const body = JSON.stringify(answer(url, init));
            return { ok: true, status: 200, text: async () => body };
        } catch (error) {
            const body = JSON.stringify({ error: error.reason });
            return { ok: false, status: 409, text: async () => body };
        }
    });
    const form = {
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(savedData),
        dirty: ko.observable(false),
        setToWorkflowHistory: vi.fn(),
    };
    // The abstract posts the history from this subscription: once per saved value.
    form.savedData.subscribe((value) =>
        form.setToWorkflowHistory("value", value),
    );
    const goToStep = vi.fn();
    const el = document.createElement("div");
    el.innerHTML =
        '<mf-run-step params="form: form, goToStep: goToStep, runStore: runStore"></mf-run-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form, goToStep, runStore }, el);
    await settle();
    return { el, form, goToStep };
};

describe("run step", () => {
    let el;
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        calls = [];
        refusal = null;
        run = JSON.parse(JSON.stringify(REVIEW));
    });
    afterEach(() => {
        if (el) ko.removeNode(el);
    });

    it("shows the recap and starts the batch, saving the start time", async () => {
        const mounted = await mount();
        el = mounted.el;
        const text = el.textContent;
        expect(text).toContain("analyses updated");
        expect(text).toContain("No other data is modified");
        expect(text).toContain("1 with a display you chose");
        expect(text).toContain("ASD (FieldSpec)");
        expect(el.querySelectorAll(".bbma-summary-metric").length).toBe(5);
        expect(
            el.querySelectorAll(".bbma-summary-metric--primary").length,
        ).toBe(2);
        expect(el.querySelector(".mf-metric--warn")).toBeNull();
        const button = el.querySelector(".mf-rail .btn-primary");
        expect(button.disabled).toBe(false);
        button.click();
        await settle();
        expect(calls).toContain("POST /api/measurement-files/runs/r1/write");
        const saved = mounted.form.value();
        expect(saved.run_id).toBe("r1");
        expect(Number.isNaN(Date.parse(saved.started_at))).toBe(false);
        expect(mounted.form.setToWorkflowHistory).toHaveBeenCalledTimes(1);
        expect(mounted.form.setToWorkflowHistory).toHaveBeenCalledWith(
            "value",
            saved,
        );
        expect(el.textContent).toContain("Attaching the files…");
    });

    it("the execute button sits in the rail", async () => {
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".mf-rail .btn-primary")).not.toBeNull();
        expect(el.querySelector(".mf-rail").textContent).toContain(
            "5 file entries to attach on 2 analyses",
        );
        expect(el.querySelector(".mf-head-title")).toBeNull();
    });

    it("shows a failed poll until the next one succeeds", async () => {
        fakeTimers = true;
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        try {
            run = { ...run, state: "writing" };
            const mounted = await mount();
            el = mounted.el;
            const working = window.fetch;
            let down = true;
            window.fetch = vi.fn(async (url, init) => {
                if (down) throw new TypeError("offline");
                return working(url, init);
            });
            await vi.advanceTimersByTimeAsync(2500);
            await settle();
            expect(el.querySelector(".mf-alert").textContent).toContain(
                "could not be reached",
            );
            down = false;
            await vi.advanceTimersByTimeAsync(9000);
            await settle();
            expect(el.querySelector(".mf-alert").textContent.trim()).toBe("");
        } finally {
            vi.useRealTimers();
            fakeTimers = false;
        }
    });

    it("keeps the button off while files are still to decide and offers the way back", async () => {
        run.ready_to_write = false;
        run.summary.review = {
            ready: 1,
            to_decide: 2,
            no_analysis: 0,
            aside: 0,
        };
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".mf-rail .btn-primary").disabled).toBe(true);
        expect(el.textContent).toContain("2 files still await a decision");
        [...el.querySelectorAll(".mf-note button")]
            .find((b) => b.textContent.includes("Back to « Review »"))
            .click();
        expect(mounted.goToStep).toHaveBeenCalledWith("mf-review");
    });

    it("shows the server's reason with the step to go back to on a 409", async () => {
        refusal = { reason: "items_pending" };
        const mounted = await mount();
        el = mounted.el;
        el.querySelector(".mf-rail .btn-primary").click();
        await settle();
        expect(el.querySelector(".mf-alert").textContent).toContain(
            "Go back to the « Review » step.",
        );
        expect(el.querySelector(".mf-alert button").textContent).toContain(
            "Back to « Review »",
        );
        expect(mounted.form.value()).toBeNull();
    });

    it("offers a retry for failures once written and completes the step", async () => {
        run.state = "written";
        run.counts = { total: 5, failed: 1, written: 4 };
        run.summary.written = { tiles: 4, raw_files: 2, csv_files: 2 };
        run.recent = [
            {
                id: "x",
                name: "x.asd",
                state: "failed",
                error_label: "Unreadable",
            },
        ];
        const mounted = await mount({
            run_id: "r1",
            started_at: "2026-11-29T10:00:00.000Z",
        });
        el = mounted.el;
        expect(mounted.form.complete()).toBe(true);
        expect(el.textContent).toContain("4 attached · 1 failed");
        expect(el.textContent).toContain("Unreadable");
        expect(el.textContent).toContain("4 / 5 file entries");
        el.querySelector(".mf-run-warn button").click();
        await settle();
        expect(calls).toContain("POST /api/measurement-files/runs/r1/retry");
        expect(mounted.form.value().started_at).not.toBe(
            "2026-11-29T10:00:00.000Z",
        );
    });

    it("offers to write the rest of a stopped run", async () => {
        run.summary.written = { tiles: 2, raw_files: 1, csv_files: 1 };
        run.counts = { total: 5, failed: 0, written: 2 };
        const mounted = await mount();
        el = mounted.el;
        expect(el.textContent).toContain(
            "The import was stopped: 2 of 5 file entries attached.",
        );
        const button = el.querySelector(".mf-rail .btn-primary");
        expect(button.textContent).toContain("Import the remaining files");
        expect(button.disabled).toBe(false);
        button.click();
        await settle();
        expect(calls).toContain("POST /api/measurement-files/runs/r1/write");
    });

    it("keeps the rest blocked while files are pending", async () => {
        run.summary.written = { tiles: 2 };
        run.ready_to_write = false;
        run.summary.review = {
            ready: 1,
            to_decide: 2,
            no_analysis: 0,
            aside: 0,
        };
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".mf-rail .btn-primary").disabled).toBe(true);
        expect(el.textContent).toContain("2 files still await a decision");
        expect(el.textContent).toContain("Back to « Review »");
    });

    it("hides the clock when the start time is unknown", async () => {
        run.state = "written";
        run.summary.written = { tiles: 5 };
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".mf-timer")).toBeNull();
        expect(el.textContent).toContain(
            "All file entries have been attached.",
        );
    });
});

describe("run step shares the run store", () => {
    it("a second visit asks nothing the store holds", async () => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        calls = [];
        refusal = null;
        run = JSON.parse(JSON.stringify(REVIEW));
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const first = await mount(null, runStore);
        const runReads = () =>
            window.fetch.mock.calls.filter(([url]) => /\/runs\/r1$/.test(url));
        expect(runReads()).toHaveLength(1);
        document.body.removeChild(first.el);
        await mount(null, runStore);
        expect(runReads()).toHaveLength(0);
    });
});
