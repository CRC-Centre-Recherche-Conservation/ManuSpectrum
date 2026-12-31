import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// A function, called by the template mocks: an import at hoist time would resolve the setup
// file's queued mocks concurrently with this file's, and setup's `arches` could win.
const tpl = vi.hoisted(() => async () => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            "manuspectrum/templates/views/components/workflows/measurement-files-workflow/mf-summary-step.htm",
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
            analysis_fields: "/api/analysis-batches/fields",
            resource_report: "/en/report/",
            analysis_explorer: "/en/discover",
            plugin: (name) => "/en/plugins/" + name,
        },
    },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-summary-step.htm",
    async () => ({ default: await tpl() }),
);

// Stand-in for Arches' `bindings/clipboard` (8.2.0a27, same contract): the
// webpack alias is stubbed empty under Vitest.
vi.mock("bindings/clipboard", async () => {
    const ko = (await import("knockout")).default;
    ko.bindingHandlers.clipboard = {
        init: (element, accessor) => {
            const data = accessor();
            if (data.tooltip)
                element.setAttribute("data-tooltip", data.beforeCopiedText);
            element.addEventListener("click", () => {
                if (data.tooltip)
                    element.setAttribute("data-tooltip", data.afterCopiedText);
                navigator.clipboard.writeText(ko.unwrap(data.value));
            });
        },
    };
    return { default: ko.bindingHandlers.clipboard };
});

import ko from "knockout";
import { createApi } from "utils/measurement-files/api";
import { runStores } from "utils/measurement-files/run-store";
import "views/components/workflows/measurement-files-workflow/mf-summary-step";

const RUN = {
    state: "written",
    counts: { total: 4, failed: 1, kept: 0 },
    summary: {
        written: { raw_files: 2, csv_files: 3, tiles: 5, analyses: 2 },
        review: { ready: 3, to_decide: 0, no_analysis: 1, aside: 1 },
    },
};
const ROWS = [
    { id: "1", name: "w.asd", cause: "", decision: "ready", state: "written" },
    {
        id: "2",
        name: "lost.asd",
        relative_dir: "f1",
        cause: "no_analysis",
        decision: "pending",
        state: "prepared",
    },
    {
        id: "3",
        name: "side.asd",
        cause: "near_name",
        cause_label: "Similar name",
        decision: "aside",
        state: "prepared",
    },
    {
        id: "4",
        name: "bad.asd",
        cause: "",
        decision: "ready",
        state: "failed",
        error_label: "Unreadable",
    },
];
let run;
let fieldsAnswer;

const answer = (url) => {
    if (/\/items\?/.test(url)) return { items: ROWS, pages: 1 };
    if (/\/analyses/.test(url))
        return {
            analyses: [],
            hidden: 0,
            totals: { analyses: 9, complete_before: 2, complete_after: 5 },
        };
    if (/\/fields$/.test(url)) return fieldsAnswer;
    if (/\/runs\/r1$/.test(url)) return run;
    throw new Error("unexpected " + url);
};
const settle = async () => {
    for (let i = 0; i < 30; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const mount = async (runStore = null) => {
    window.fetch = vi.fn(async (url) => ({
        ok: true,
        status: 200,
        text: async () => JSON.stringify(answer(url)),
    }));
    const form = { workflowId: "r1", complete: ko.observable(false) };
    const goToStep = vi.fn();
    const el = document.createElement("div");
    el.innerHTML =
        '<mf-summary-step params="form: form, goToStep: goToStep, documentStep: documentStep, runStore: runStore"></mf-summary-step>';
    document.body.appendChild(el);
    ko.applyBindings(
        {
            form,
            goToStep,
            runStore,
            documentStep: { document_id: "d1", document_name: "Codex 1" },
        },
        el,
    );
    await settle();
    return { el, form, goToStep };
};

describe("summary step", () => {
    let el;
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        run = JSON.parse(JSON.stringify(RUN));
        fieldsAnswer = {};
    });
    afterEach(() => {
        if (el) ko.removeNode(el);
    });

    it("shows the hero, the numbers, the lists and the links", async () => {
        const mounted = await mount();
        el = mounted.el;
        const text = el.textContent;
        expect(mounted.form.complete()).toBe(true);
        expect(text).toContain("Import completed: Codex 1");
        expect(text).toContain("With warnings");
        expect(
            el.querySelectorAll(".bbma-summary-metric--primary").length,
        ).toBe(2);
        expect(el.querySelectorAll(".mf-metric--warn").length).toBe(1);
        expect(el.querySelectorAll(".bbma-summary-metric--alert").length).toBe(
            1,
        );
        expect(text).toContain("removes only the 5 file entries");
        expect(text).toContain(
            "The document now has 5 complete analyses out of 9 (instead of 2).",
        );
        expect(text).toContain("f1/lost.asd");
        expect(text).toContain("Similar name");
        expect(text).toContain("Unreadable");
        const hrefs = [...el.querySelectorAll(".bbma-summary-cta")].map((a) =>
            a.getAttribute("href"),
        );
        expect(hrefs).toEqual([
            "/en/report/d1",
            "/en/discover?doc=d1",
            "/en/plugins/measurement-files-workflow",
        ]);
    });

    it("offers the campaign of the document only when the server lists its workflow", async () => {
        const hrefs = (mounted) =>
            [...mounted.el.querySelectorAll(".bbma-summary-cta")].map((a) =>
                a.getAttribute("href"),
            );
        const without = await mount();
        el = without.el;
        expect(hrefs(without).join()).not.toContain("analysis-campaign");
        ko.removeNode(el);
        fieldsAnswer = { workflows: ["analysis-campaign-workflow"] };
        const mounted = await mount();
        el = mounted.el;
        expect(hrefs(mounted)).toEqual([
            "/en/report/d1",
            "/en/discover?doc=d1",
            "/en/plugins/analysis-campaign-workflow?document=d1",
            "/en/plugins/measurement-files-workflow",
        ]);
        expect(el.textContent).toContain("Create them in an analysis campaign");
    });

    it("says it is done when nothing was left out", async () => {
        run.counts = { total: 1, failed: 0, kept: 0 };
        run.summary.review = {
            ready: 1,
            to_decide: 0,
            no_analysis: 0,
            aside: 0,
        };
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".bbma-summary-pill").textContent).toContain(
            "Done",
        );
    });

    it("shows a neutral pill, not a warning, and the count once, when files were only set aside", async () => {
        run.counts = { total: 3, failed: 0, kept: 0 };
        const mounted = await mount();
        el = mounted.el;
        const pill = el.querySelector(".bbma-summary-pill");
        expect(pill.textContent).not.toContain("not attached");
        expect(pill.classList.contains("mf-pill-neutral")).toBe(true);
        expect(pill.classList.contains("mf-pill-warn")).toBe(false);
        expect(el.querySelector(".mf-metric--warn")).toBeNull();
    });

    it("copy writes the list and announces it", async () => {
        const writeText = vi.fn().mockResolvedValue();
        Object.defineProperty(window.navigator, "clipboard", {
            value: { writeText },
            configurable: true,
        });
        const mounted = await mount();
        el = mounted.el;
        const button = [...el.querySelectorAll(".mf-sum-copy button")][0];
        expect(button.getAttribute("data-tooltip")).toBe("Copy the list");
        button.click();
        await settle();
        expect(writeText).toHaveBeenCalledWith("f1/lost.asd");
        expect(button.getAttribute("data-tooltip")).toBe("List copied.");
        const status = el.querySelector(".mf-sum-copy [role=status]");
        expect(status.textContent).toBe("List copied.");
        expect(el.querySelector("[data-mf-copy]")).toBeNull();
    });

    it("points back to the run while it is still writing, and shows a deleted batch", async () => {
        run.state = "writing";
        const mounted = await mount();
        el = mounted.el;
        expect(el.textContent).toContain("still in progress");
        expect(el.querySelector(".bbma-summary-footer")).toBeNull();
        [...el.querySelectorAll(".mf-note button")][0].click();
        expect(mounted.goToStep).toHaveBeenCalledWith("mf-run");
        ko.removeNode(el);
        run.state = "undone";
        const again = await mount();
        el = again.el;
        expect(el.textContent).toContain("This import has been deleted.");
    });
});

describe("summary step shares the run store", () => {
    it("a second visit asks nothing the store holds", async () => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        run = RUN;
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const first = await mount(runStore);
        const count = window.fetch.mock.calls.length;
        expect(count).toBeGreaterThan(0);
        document.body.removeChild(first.el);
        await mount(runStore);
        expect(window.fetch.mock.calls).toHaveLength(0);
    });
});
