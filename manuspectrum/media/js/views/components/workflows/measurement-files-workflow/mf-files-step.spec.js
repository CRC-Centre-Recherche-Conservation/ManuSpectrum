import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// A function, called by the template mocks: an import at hoist time would resolve the setup
// file's queued mocks concurrently with this file's, and setup's `arches` could win.
const tpl = vi.hoisted(() => async () => {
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
        urls: {
            transaction_reverse: (id) => "/tx/" + id,
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
        },
    },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-files-step.htm",
    async () => ({ default: await tpl() }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-deposit.htm",
    async () => {
        const fs = await import("fs");
        return {
            default: fs
                .readFileSync(
                    "manuspectrum/templates/views/components/workflows/measurement-files-workflow/mf-deposit.htm",
                    "utf8",
                )
                .replace("{% load i18n %}", "")
                .replace(
                    /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
                    (m, a, b) => a || b,
                ),
        };
    },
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
let files;
let prepareAnswer;
let stored;
let accepted;
let bodies;

const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    calls.push(method + " " + url);
    if (method === "POST" && /\/prepare$/.test(url)) return prepareAnswer();
    if (method === "POST" && /\/remove$/.test(url)) {
        bodies.push(JSON.parse(init.body));
        return { removed: bodies[bodies.length - 1].item_ids.length };
    }
    if (method === "POST" && /\/files/.test(url)) return accepted();
    if (/\/files$/.test(url)) return { items: files };
    if (/\/stored$/.test(url)) return stored;
    if (/\/items\?/.test(url)) return { items: [], pages: 1 };
    if (/\/runs\/r1/.test(url)) {
        return { ...run, limits: limitsFail ? undefined : LIMITS };
    }
    throw new Error("unexpected " + url);
};

const settle = async () => {
    for (let i = 0; i < 30; i += 1) await new Promise((r) => setTimeout(r, 0));
};

class FakeAlert {
    constructor(type, title, text) {
        Object.assign(this, { type, title, text });
    }
}

const mount = async (runStore = null) => {
    calls = [];
    bodies = [];
    window.fetch = vi.fn(async (url, init) => {
        const body = answer(url, init);
        const status = (body && body.__status) || 200;
        return {
            ok: status < 400,
            status,
            text: async () => JSON.stringify(body),
        };
    });
    const form = {
        workflowId: "r1",
        error: ko.observable(null),
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(null),
        dirty: ko.observable(false),
        setToWorkflowHistory: vi.fn(),
        AlertViewModel: FakeAlert,
    };
    const pageVm = { alert: vi.fn() };
    form.savedData.subscribe((value) =>
        form.setToWorkflowHistory("value", value),
    );
    const el = document.createElement("div");
    el.innerHTML =
        '<mf-files-step params="form: form, pageVm: pageVm, runStore: runStore"></mf-files-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form, runStore, pageVm }, el);
    await settle();
    return {
        el,
        form,
        pageVm,
        vm: ko.dataFor(el.querySelector(".mf-step")),
    };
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
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        run = { state: "collecting", counts: { total: 0 }, recent: [] };
        limitsFail = false;
        files = [];
        stored = { formats: [] };
        accepted = () => ({
            accepted: [{ id: "i1", name: "a.asd" }],
            rejected: [],
        });
        prepareAnswer = () => {
            run = { ...run, state: "preparing" };
            return { state: "preparing" };
        };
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

    it("entering a step whose run is in review reads the run, the files and the stored files once each", async () => {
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

    it("marks itself complete, without saving, for a run read elsewhere", async () => {
        run = {
            state: "review",
            counts: { total: 2, prepared: 2 },
            recent: [],
        };
        const mounted = await mount();
        el = mounted.el;
        expect(mounted.form.complete()).toBe(true);
        expect(mounted.form.dirty()).toBe(false);
        expect(mounted.form.setToWorkflowHistory).not.toHaveBeenCalled();
    });

    it("received files make the step dirty and a send makes it clean", async () => {
        files = [
            { id: "i1", name: "a.asd" },
            { id: "i2", name: "b.asd" },
        ];
        const mounted = await mount();
        el = mounted.el;
        expect(mounted.form.dirty()).toBe(true);
        mounted.vm.sending(true);
        expect(mounted.form.dirty()).toBe(false);
        mounted.vm.sending(false);
        expect(mounted.form.dirty()).toBe(true);
    });

    it("an empty run is not dirty", async () => {
        const mounted = await mount();
        el = mounted.el;
        expect(mounted.form.dirty()).toBe(false);
    });

    it("save starts the read and completes the step", async () => {
        files = [
            { id: "i1", name: "a.asd" },
            { id: "i2", name: "b.asd" },
        ];
        const mounted = await mount();
        el = mounted.el;
        await mounted.form.save();
        expect(
            calls.filter(
                (c) => c === "POST /api/measurement-files/runs/r1/prepare",
            ),
        ).toHaveLength(1);
        expect(mounted.form.complete()).toBe(true);
        expect(mounted.form.savedData()).toEqual({ run_id: "r1", files: 2 });
        expect(mounted.form.dirty()).toBe(false);
        expect(mounted.form.error()).toBeNull();
    });

    it("save on a run already reading completes without an error", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const mounted = await mount();
        el = mounted.el;
        prepareAnswer = () => {
            run = { ...run, state: "review" };
            return { __status: 409, error: "run_not_collecting" };
        };
        await mounted.form.save();
        expect(mounted.form.complete()).toBe(true);
        expect(mounted.form.error()).toBeNull();
        expect(mounted.vm.error()).toBeNull();
    });

    it("a second save on a run that answers already completes too", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const mounted = await mount();
        el = mounted.el;
        await mounted.form.save();
        mounted.form.complete(false);
        prepareAnswer = () => ({ state: "preparing" });
        await mounted.form.save();
        expect(mounted.form.complete()).toBe(true);
    });

    it("a refused save leaves the step incomplete with its reason", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const mounted = await mount();
        el = mounted.el;
        prepareAnswer = () => ({
            __status: 409,
            error: "no_files",
            message: "Nothing to read.",
        });
        await mounted.form.save();
        expect(mounted.form.complete()).toBe(false);
        expect(mounted.form.savedData()).toBeNull();
        expect(mounted.form.error()).toContain("Nothing to read.");
        const alert = mounted.pageVm.alert.mock.calls[0][0];
        expect(alert.type).toBe("ep-alert-red");
        expect(alert.title).toBe("The step was not saved");
        expect(alert.text).toContain("Nothing to read.");
        expect(mounted.vm.error()).toBeNull();
    });

    it("keeps no save flag on Arches' form object", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const mounted = await mount();
        el = mounted.el;
        await mounted.form.save();
        expect(
            Object.keys(mounted.form).filter((key) => key.startsWith("ms")),
        ).toEqual(["msUnsent"]);
    });

    it("a refusal on a run that is not reading is not taken for a start", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const mounted = await mount();
        el = mounted.el;
        prepareAnswer = () => ({ __status: 409, error: "run_not_collecting" });
        await mounted.form.save();
        expect(mounted.form.complete()).toBe(false);
        expect(mounted.form.error()).toBeTruthy();
    });

    it("a run already reading shows the launched line and no drop zone", async () => {
        run = { state: "preparing", counts: { total: 2 }, recent: [] };
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".mf-launched").textContent).toContain(
            "Reading started",
        );
        expect(
            el.querySelector(".mf-launched").classList.contains("hidden"),
        ).toBe(false);
        expect(el.querySelector(".mf-drop")).toBeNull();
        expect(mounted.form.dirty()).toBe(false);
    });

    it("a run past the review shows the closed note instead", async () => {
        run = { state: "written", counts: { total: 2 }, recent: [] };
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".mf-closed").textContent).toContain(
            "can no longer be changed",
        );
    });

    it("shows the help line while files wait, and only then", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const mounted = await mount();
        el = mounted.el;
        const help = el.querySelector(".mf-read-help");
        expect(help.style.display).not.toBe("none");
        expect(help.textContent).toContain(
            "Saving this step, at the bottom of the page",
        );
        mounted.vm.sending(true);
        expect(help.style.display).toBe("none");
    });

    it("has no read button and no recognised table", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".mf-read-bar")).toBeNull();
        expect(el.querySelector(".mf-tech-table")).toBeNull();
    });

    it("after save the store holds the reading run", async () => {
        files = [{ id: "i1", name: "a.asd" }];
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const mounted = await mount(runStore);
        el = mounted.el;
        await mounted.form.save();
        calls = [];
        const held = await runStore("r1").run();
        expect(held.state).toBe("preparing");
        expect(calls).toEqual([]);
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

    const batch = (perFolder, folders) =>
        folders.flatMap((dir, d) =>
            Array.from({ length: perFolder }, (_, i) => ({
                id: `f${d}-${i}`,
                name: `m${i}.spx`,
                relative_dir: dir,
            })),
        );
    const FIVE = ["lot/XRF", "lot/FORS", "lot/Raman", "lot/FTIR", "lot/other"];
    const bodyControls = (el) => ({
        buttons: el.querySelectorAll(".mf-col button:not(.hidden)").length,
        checkboxes: el.querySelectorAll(
            ".mf-col input[type=checkbox]:not([hidden])",
        ).length,
    });

    it("without stored raw files no source card shows and the grey line does", async () => {
        ({ el } = await mount());
        expect(el.querySelector(".mf-opt")).toBeNull();
        const line = el.querySelector(".mf-no-stored");
        expect(line.textContent).toContain(
            "No raw file without a CSV on this document",
        );
        expect(line.classList.contains("help-block")).toBe(true);
    });

    it("with stored raw files card A is on and B off", async () => {
        stored = {
            formats: [
                {
                    format: "asd",
                    label: "ASD",
                    files: [
                        {
                            editable: true,
                            selected: false,
                            analysis_id: "a1",
                            name: "x.asd",
                            file_id: "d1",
                        },
                    ],
                },
            ],
        };
        const mounted = await mount();
        el = mounted.el;
        const cards = [...el.querySelectorAll(".mf-opt")];
        expect(cards).toHaveLength(2);
        expect(cards.map((c) => c.getAttribute("aria-pressed"))).toEqual([
            "true",
            "false",
        ]);
        expect(el.querySelector(".mf-no-stored")).toBeNull();
        expect(el.querySelector(".mf-tech-table")).toBeNull();
        expect(el.querySelector(".mf-drop")).not.toBeNull();
    });

    it("an empty step shows two body buttons and no checkbox", async () => {
        ({ el } = await mount());
        expect(el.querySelector(".mf-drop-large")).not.toBeNull();
        expect(el.querySelector(".mf-limits").textContent).toBe("");
        expect(bodyControls(el)).toEqual({ buttons: 2, checkboxes: 0 });
        expect(el.querySelector(".btn-primary").textContent.trim()).toContain(
            "Choose a folder",
        );
    });

    it("150 received files in 5 folders render one row per folder until one opens", async () => {
        files = batch(30, FIVE);
        const mounted = await mount();
        el = mounted.el;
        mounted.vm.refusals([
            { name: "a.pdf", reason: "type_not_allowed", label: "Type." },
        ]);
        expect(el.querySelectorAll(".mf-grp")).toHaveLength(5);
        expect(el.querySelectorAll(".mf-file-row")).toHaveLength(0);
        expect(bodyControls(el)).toEqual({
            buttons: 2 + 1 + 5,
            checkboxes: 5,
        });
        const rail = el.querySelector(".mf-intake");
        expect(rail.getAttribute("role")).toBe("status");
        expect(rail.textContent).toContain("150 files to read");
        expect(rail.textContent).toContain("5 folders");
        expect(rail.textContent).toContain("1 not taken");
        expect(el.querySelector(".mf-read-help").textContent).toContain(
            "Saving this step, at the bottom of the page",
        );
        const toggle = el.querySelector(".mf-grp-toggle");
        expect(toggle.getAttribute("aria-expanded")).toBe("false");
        toggle.click();
        expect(toggle.getAttribute("aria-expanded")).toBe("true");
        expect(el.querySelectorAll(".mf-file-row")).toHaveLength(30);
        expect(
            document.getElementById(toggle.getAttribute("aria-controls")),
        ).not.toBeNull();
    });

    it("sending shows the progress line, no body button and no file list", async () => {
        files = batch(2, FIVE);
        const mounted = await mount();
        el = mounted.el;
        mounted.vm.progress({
            sentFiles: 64,
            totalFiles: 150,
            chunksDone: 1,
            chunks: 3,
        });
        mounted.vm.sending(true);
        const rail = el.querySelector(".mf-intake");
        expect(rail.textContent).toContain(
            "Sending: 64 / 150 files · package 2 / 3",
        );
        expect(rail.textContent).toContain("Stay on this step");
        expect(
            el.querySelector(".progress-bar").getAttribute("aria-valuenow"),
        ).toBe("42");
        expect(bodyControls(el)).toEqual({ buttons: 0, checkboxes: 0 });
        expect(el.querySelector(".mf-grp")).toBeNull();
    });

    it("ticking a folder then « Remove from the batch » removes its items in one request", async () => {
        files = batch(3, ["lot/XRF", "lot/FORS"]);
        const mounted = await mount();
        el = mounted.el;
        const box = el.querySelector(".mf-grp input[type=checkbox]");
        box.checked = true;
        box.dispatchEvent(new Event("change"));
        expect(el.querySelector(".mf-selection-bar").textContent).toContain(
            "3 files checked",
        );
        expect(bodyControls(el).buttons).toBe(2 + 2 + 2);
        el.querySelector(".mf-remove-selected").click();
        await settle();
        const removals = calls.filter(
            (c) => c === "POST /api/measurement-files/runs/r1/remove",
        );
        expect(removals).toHaveLength(1);
        expect(bodies).toHaveLength(1);
        expect(bodies[0].item_ids).toHaveLength(3);
        expect(bodies[0].item_ids.every((id) => id.startsWith("f1-"))).toBe(
            true,
        );
        expect(mounted.vm.uploads()).toHaveLength(3);
        expect(mounted.vm.selected().size).toBe(0);
        expect(el.querySelectorAll(".mf-grp")).toHaveLength(1);
    });

    it("« Untick all » clears the selection without a request", async () => {
        files = batch(2, ["lot/XRF"]);
        const mounted = await mount();
        el = mounted.el;
        mounted.vm.toggleFolder(mounted.vm.folders()[0]);
        expect(mounted.vm.selected().size).toBe(2);
        el.querySelector(".mf-clear-selected").click();
        expect(mounted.vm.selected().size).toBe(0);
        expect(bodies).toEqual([]);
    });

    it("a finished send clears the progress", async () => {
        const mounted = await mount();
        el = mounted.el;
        await mounted.vm.send([
            { file: { name: "a.asd", size: 3 }, relativeDir: "" },
        ]);
        expect(mounted.vm.progress()).toBeNull();
    });

    it("a ZIP shows the extracted count", async () => {
        accepted = () => ({
            accepted: [{ id: "i1" }, { id: "i2" }, { id: "i3" }],
            rejected: [],
        });
        const mounted = await mount();
        el = mounted.el;
        await mounted.vm.send([
            { file: { name: "lot.zip", size: 3 }, relativeDir: "" },
        ]);
        expect(el.querySelector(".mf-zip").textContent).toContain(
            "ZIP · 3 files extracted",
        );
        await mounted.vm.send([
            { file: { name: "a.asd", size: 3 }, relativeDir: "" },
        ]);
        expect(mounted.vm.zipText()).toBe("");
    });

    it("a file the browser refuses as too large is worded, never shown as a code", async () => {
        const mounted = await mount();
        el = mounted.el;
        const file = {
            name: "big.asd",
            size: 11000000,
            webkitRelativePath: "",
        };
        await mounted.vm.onDrop(null, dropEvent([file]));
        await settle();
        const well = el.querySelector(".mf-refusals");
        expect(well.textContent).toContain("The file is too large. (1)");
        expect(well.textContent).not.toContain("too_large");
    });

    it("refusals add up over the sends and are summarised by reason", async () => {
        const mounted = await mount();
        el = mounted.el;
        const rejects = (rows) => () => ({ accepted: [], rejected: rows });
        accepted = rejects([
            {
                name: "a.pdf",
                reason: "type_not_allowed",
                label: "Type refused.",
            },
        ]);
        await mounted.vm.send([
            { file: { name: "a.pdf", size: 3 }, relativeDir: "" },
        ]);
        accepted = rejects([
            {
                name: "a.pdf",
                reason: "type_not_allowed",
                label: "Type refused.",
            },
            {
                name: "b.xlsx",
                reason: "type_not_allowed",
                label: "Type refused.",
            },
            { name: "c.asd", reason: "duplicate", label: "Already here." },
        ]);
        await mounted.vm.send([
            { file: { name: "b.xlsx", size: 3 }, relativeDir: "" },
        ]);
        const well = el.querySelector(".mf-refusals");
        expect(well.classList.contains("well")).toBe(true);
        expect(well.textContent).toContain("3 files not taken:");
        expect(well.textContent).toContain("Type refused. (2)");
        expect(well.textContent).toContain("Already here. (1)");
        const names = el.querySelector(".mf-refusal-names");
        expect(names.classList.contains("hidden")).toBe(true);
        const more = el.querySelector(".mf-refusals button");
        more.click();
        expect(more.getAttribute("aria-expanded")).toBe("true");
        expect(names.classList.contains("hidden")).toBe(false);
        expect(names.textContent).toContain("b.xlsx");
    });
});
