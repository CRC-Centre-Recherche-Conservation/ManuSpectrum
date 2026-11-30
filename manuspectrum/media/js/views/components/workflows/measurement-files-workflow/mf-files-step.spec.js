import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const tpl = vi.hoisted(async () => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            "manuspectrum/templates/views/components/workflows/measurement-files-workflow/mf-files-step.htm",
            "utf8",
        )
        .replace("{% load i18n %}", "")
        .replace(/\{#.*?#\}/gs, "")
        .replace(
            /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
            (m, a, b) => a || b,
        );
});
vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: { transaction_reverse: (id) => "/tx/" + id },
    },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-files-step.htm",
    async () => ({ default: await tpl }),
);

import ko from "knockout";
import { createApi } from "utils/measurement-files/api";
import { runStores } from "utils/measurement-files/run-store";
import "views/components/workflows/measurement-files-workflow/mf-files-step";

const LIMITS = {
    request_files: 50,
    request_bytes: 26214400,
    zip_bytes: 104857600,
    file_bytes: 10485760,
};
let run;
let calls;
let limitsFail;

const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    calls.push(method + " " + url);
    if (method === "POST" && /\/files/.test(url)) {
        return { accepted: [{ id: "i1", name: "a.asd" }], rejected: [] };
    }
    if (/\/files$/.test(url)) return { items: [] };
    if (/\/stored$/.test(url)) return { formats: [] };
    if (/\/items\?/.test(url)) return { items: [], pages: 1 };
    if (/\/runs\/r1/.test(url)) {
        return { ...run, limits: limitsFail ? undefined : LIMITS };
    }
    throw new Error("unexpected " + url);
};

const settle = async () => {
    for (let i = 0; i < 30; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const mount = async (runStore = null) => {
    calls = [];
    window.fetch = vi.fn(async (url, init) => ({
        ok: true,
        status: 200,
        text: async () => JSON.stringify(answer(url, init)),
    }));
    const form = {
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(null),
        dirty: ko.observable(false),
        setToWorkflowHistory: vi.fn(),
    };
    form.savedData.subscribe((value) =>
        form.setToWorkflowHistory("value", value),
    );
    const el = document.createElement("div");
    el.innerHTML =
        '<mf-files-step params="form: form, runStore: runStore"></mf-files-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form, runStore }, el);
    await settle();
    return { el, form, vm: ko.dataFor(el.querySelector(".mf-step")) };
};

const dropEvent = (files) => {
    let yielded = false;
    queueMicrotask(() => {
        yielded = true;
    });
    return {
        preventDefault: vi.fn(),
        dataTransfer: {
            items: [],
            // Once the handler has yielded, the browser empties the DataTransfer.
            get files() {
                return yielded ? [] : files;
            },
        },
    };
};

describe("files step", () => {
    let el;
    beforeEach(() => {
        document.body.innerHTML = "";
        run = { state: "collecting", counts: { total: 0 }, recent: [] };
        limitsFail = false;
    });
    afterEach(() => {
        if (el) ko.removeNode(el);
    });

    it("a remount asks nothing the store holds", async () => {
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const first = await mount(runStore);
        expect(calls.length).toBeGreaterThan(0);
        ko.removeNode(first.el);
        ({ el } = await mount(runStore));
        expect(calls).toEqual([]);
    });

    it("entering a step whose run is in review reads the run, the files, the stored files and the items once each", async () => {
        run = {
            state: "review",
            counts: { total: 2, prepared: 2 },
            recent: [],
        };
        ({ el } = await mount());
        const base = "/api/measurement-files/runs/r1";
        expect([...calls].sort()).toEqual(
            [
                `GET ${base}?with=limits`,
                `GET ${base}/files`,
                `GET ${base}/stored`,
                `GET ${base}/items?page=1`,
            ].sort(),
        );
    });

    it("the native file inputs are hidden by class", async () => {
        ({ el } = await mount());
        const inputs = [...el.querySelectorAll("input[type=file]")];
        expect(inputs).toHaveLength(2);
        for (const input of inputs) {
            expect(input.classList.contains("hidden")).toBe(true);
            expect(input.hasAttribute("hidden")).toBe(false);
        }
    });

    it("sends the files of a drop whose items hold no entry, reading them before it waits", async () => {
        const mounted = await mount();
        el = mounted.el;
        const file = { name: "a.asd", size: 3, webkitRelativePath: "" };
        await mounted.vm.onDrop(null, dropEvent([file]));
        await settle();
        expect(
            calls.some((c) => c.startsWith("POST ") && /\/files/.test(c)),
        ).toBe(true);
    });

    it("says so when the limits could not be loaded, instead of dropping the files silently", async () => {
        limitsFail = true;
        const mounted = await mount();
        el = mounted.el;
        await mounted.vm.send([
            { file: { name: "a.asd", size: 3 }, relativeDir: "" },
        ]);
        expect(el.querySelector(".mf-alert").textContent).toContain(
            "could not be reached",
        );
        expect(calls.some((c) => c.startsWith("POST "))).toBe(false);
    });

    it("does not mark itself complete for a run that is being undone", async () => {
        run = {
            state: "undoing",
            counts: { total: 2, prepared: 2 },
            recent: [],
        };
        const mounted = await mount();
        el = mounted.el;
        expect(mounted.form.complete()).toBe(false);
        expect(mounted.form.savedData()).toBeNull();
    });

    it("marks itself complete and saves once for a run in review", async () => {
        run = {
            state: "review",
            counts: { total: 2, prepared: 2 },
            recent: [],
        };
        const mounted = await mount();
        el = mounted.el;
        expect(mounted.form.complete()).toBe(true);
        expect(mounted.form.setToWorkflowHistory).toHaveBeenCalledTimes(1);
    });

    it("stops sending when its step is left", async () => {
        const mounted = await mount();
        el = mounted.el;
        const entries = ["a", "b"].map((name) => ({
            file: { name: `${name}.zip`, size: 3 },
            relativeDir: "",
        }));
        const sending = mounted.vm.send(entries);
        mounted.vm.dispose();
        await sending;
        const posts = calls.filter(
            (c) => c.startsWith("POST ") && /\/files/.test(c),
        );
        expect(posts.length).toBeLessThan(2);
        const unsent = mounted.form.msUnsent();
        expect(unsent.text).toContain("Leaving this step stopped the upload");
        expect(unsent.names).toEqual(["b.zip"]);
    });
});
