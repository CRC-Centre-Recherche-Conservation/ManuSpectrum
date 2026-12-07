import {
    afterEach,
    beforeAll,
    beforeEach,
    describe,
    expect,
    it,
    vi,
} from "vitest";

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
import $ from "jquery";
import { createApi } from "utils/measurement-files/api";
import { errorText, unreadableText } from "utils/measurement-files/messages";
import { dropOwnership } from "utils/measurement-files/step-state";
import { runStores } from "utils/measurement-files/run-store";

let Dropzone;
// Dropzone registers its jQuery plugin only when `jQuery` exists as it loads;
// Vitest stubs `bindings/*` imports, so the step gets the real project binding by path.
beforeAll(async () => {
    globalThis.jQuery = $;
    Dropzone = (await import("dropzone")).default;
    await import("../../../../bindings/dropzone.js");
    await import(
        "views/components/workflows/measurement-files-workflow/mf-files-step"
    );
});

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
let posted;
let gate;

const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    calls.push(method + " " + url);
    if (method === "POST" && /\/prepare$/.test(url)) return prepareAnswer();
    if (method === "POST" && /\/remove$/.test(url)) {
        bodies.push(JSON.parse(init.body));
        return { removed: bodies[bodies.length - 1].item_ids.length };
    }
    if (method === "POST" && /\/files/.test(url)) {
        posted.push({
            names: init.body.getAll("files").map((f) => f.name),
            paths: init.body.getAll("paths"),
        });
        return accepted();
    }
    if (/\/files$/.test(url)) return { items: files };
    if (/\/stored$/.test(url)) return stored;
    if (/\/items\?/.test(url)) return { items: [], pages: 1 };
    if (/\/runs\/r1/.test(url)) {
        return { ...run, limits: limitsFail ? undefined : LIMITS };
    }
    throw new Error("unexpected " + url);
};

const settle = async () => {
    for (let i = 0; i < 40; i += 1) await vi.advanceTimersByTimeAsync(1);
};

// Packets travel through XMLHttpRequest; this stand-in hands each request to
// the `window.fetch` fake of the test, whatever it is at send time.
class FetchBackedXhr {
    constructor() {
        this.headers = {};
        this.upload = {};
    }
    open(method, url) {
        Object.assign(this, { method, url });
    }
    setRequestHeader(name, value) {
        this.headers[name] = value;
    }
    send(body) {
        window
            .fetch(this.url, {
                method: this.method,
                headers: this.headers,
                body,
                credentials: "same-origin",
            })
            .then(
                async (response) => {
                    this.status = response.status;
                    this.responseText = await response.text();
                    this.onload();
                },
                () => this.onerror(),
            );
    }
}
const realXhr = window.XMLHttpRequest;

class FakeAlert {
    constructor(type, title, text) {
        Object.assign(this, { type, title, text });
    }
}

const mount = async (runStore = null) => {
    calls = [];
    bodies = [];
    posted = [];
    gate = null;
    window.fetch = vi.fn(async (url, init) => {
        if (
            init &&
            init.method === "POST" &&
            /\/files/.test(url) &&
            init.body.getAll("files").some((f) => f.unreadable)
        ) {
            throw new TypeError("Failed to fetch");
        }
        if (gate && init && init.method === "POST" && /\/files/.test(url)) {
            await gate.promise;
        }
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

const advance = (ms) => vi.advanceTimersByTimeAsync(ms);

const holdSends = () => {
    let release;
    gate = { promise: new Promise((r) => (release = r)), release };
    return gate;
};

// `unreadable`: a File whose bytes the browser refuses, so `fetch` throws when it sends it.
const unreadableFile = (name) => {
    const file = new File(["x"], name);
    file.unreadable = true;
    file.slice = () => ({
        arrayBuffer: async () => {
            throw new DOMException("denied", "NotReadableError");
        },
    });
    return file;
};
const fileEntry = (
    name,
    { size = 3, fail = false, unreadable = false } = {},
) => ({
    isFile: true,
    isDirectory: false,
    name,
    file: (ok, error) =>
        setTimeout(() => {
            if (fail) error(new Error("gone"));
            else
                ok(
                    unreadable
                        ? unreadableFile(name)
                        : new File(["x".repeat(size)], name),
                );
        }, 0),
});
// A batch is a list of entries, `{ after, list }` for one the browser is slow
// to give, `{ never: true }` for one it never gives.
const dirEntry = (name, batches) => ({
    isFile: false,
    isDirectory: true,
    name,
    createReader: () => {
        const queue = [...batches];
        return {
            readEntries: (ok) => {
                const next = queue.shift() || [];
                if (next.never) return;
                const list = Array.isArray(next) ? next : next.list;
                setTimeout(() => ok(list), next.after || 0);
            },
        };
    },
});
const slowFolder = (name, ...names) =>
    dirEntry(name, [
        [fileEntry(names[0])],
        { after: 1000, list: names.slice(1).map((n) => fileEntry(n)) },
    ]);
const pick = (el, list, which = "folder") => {
    const input = el.querySelector(
        which === "zip" ? "input[accept='.zip']" : "input[webkitdirectory]",
    );
    Object.defineProperty(input, "files", { value: list, configurable: true });
    input.dispatchEvent(new Event("change", { bubbles: true }));
};
const asks = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
};

const dropOn = (el, roots, { withItems = true } = {}) => {
    const target = el.querySelector(".mf-dropwrap");
    const event = new Event("drop", { bubbles: true, cancelable: true });
    const files = roots.map((r) =>
        r.isFile || r.isDirectory ? new File([], r.name) : r,
    );
    Object.defineProperty(event, "dataTransfer", {
        value: {
            types: ["Files"],
            files,
            items: withItems
                ? roots.map((r) => ({
                      kind: "file",
                      webkitGetAsEntry: () => r,
                      getAsFile: () => new File(["xxx"], r.name),
                  }))
                : [],
        },
    });
    target.dispatchEvent(event);
    return event;
};
const dragOn = (el, type) => {
    const event = new Event(type, { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", {
        value: { types: ["Files"] },
    });
    el.querySelector(".mf-dropwrap").dispatchEvent(event);
};
const sentPairs = () =>
    posted.flatMap((p) => p.names.map((n, i) => `${p.paths[i]}|${n}`)).sort();

describe("files step", () => {
    let el;
    beforeEach(() => {
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        window.XMLHttpRequest = FetchBackedXhr;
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
        window.XMLHttpRequest = realXhr;
        vi.useRealTimers();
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
        const file = new File(["abc"], "a.asd");
        dropOn(el, [file], { withItems: false });
        await settle();
        expect(sentPairs()).toEqual(["|a.asd"]);
    });

    it("says so when the limits could not be loaded, instead of dropping the files silently", async () => {
        limitsFail = true;
        const mounted = await mount();
        el = mounted.el;
        pick(el, [{ name: "a.asd", size: 3 }]);
        await settle();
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
        pick(
            el,
            ["a", "b"].map((name) => ({ name: `${name}.zip`, size: 3 })),
        );
        mounted.vm.dispose();
        await settle();
        const posts = calls.filter(
            (c) => c.startsWith("POST ") && /\/files/.test(c),
        );
        expect(posts.length).toBeLessThan(2);
        const unsent = mounted.form.msUnsent()[0];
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
        buttons: el.querySelectorAll(".mf-col button:not(.hidden):not(.mf-opt)")
            .length,
        checkboxes: el.querySelectorAll(
            ".mf-col input[type=checkbox]:not([hidden])",
        ).length,
    });

    it("without stored raw files both cards show, the second disabled with its note", async () => {
        ({ el } = await mount());
        const cards = [...el.querySelectorAll(".mf-opt")];
        expect(cards).toHaveLength(2);
        expect(cards.map((c) => c.disabled)).toEqual([false, true]);
        expect(cards.map((c) => c.getAttribute("aria-pressed"))).toEqual([
            "true",
            "false",
        ]);
        expect(cards[1].textContent).toContain(
            "No file to convert on this document",
        );
        expect(cards[1].textContent).not.toContain("raw file without a CSV");
        expect(el.querySelector(".mf-no-stored")).toBeNull();
    });

    it("the first card cannot leave the step with no source, and the second does nothing", async () => {
        const mounted = await mount();
        el = mounted.el;
        const cards = [...el.querySelectorAll(".mf-opt")];
        cards[0].click();
        cards[1].click();
        expect(cards.map((c) => c.getAttribute("aria-pressed"))).toEqual([
            "true",
            "false",
        ]);
        expect(mounted.vm.sources()).toEqual({ a: true, b: false });
    });

    it("shows no card until the stored files are known", async () => {
        const mounted = await mount();
        el = mounted.el;
        mounted.vm.ready(false);
        expect(el.querySelector(".mf-switcher")).toBeNull();
        mounted.vm.ready(true);
        expect(el.querySelector(".mf-switcher")).not.toBeNull();
    });

    it("shows no card on a read-only step", async () => {
        const mounted = await mount();
        el = mounted.el;
        mounted.vm.phase("review");
        expect(el.querySelector(".mf-switcher")).toBeNull();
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
        pick(el, [{ name: "a.asd", size: 3 }]);
        await settle();
        expect(mounted.vm.progress()).toBeNull();
    });

    it("a ZIP shows the extracted count", async () => {
        accepted = () => ({
            accepted: [{ id: "i1" }, { id: "i2" }, { id: "i3" }],
            rejected: [],
        });
        const mounted = await mount();
        el = mounted.el;
        pick(el, [{ name: "lot.zip", size: 3 }]);
        await settle();
        expect(el.querySelector(".mf-zip").textContent).toContain(
            "ZIP · 3 files extracted",
        );
        pick(el, [{ name: "a.asd", size: 3 }]);
        await settle();
        expect(mounted.vm.zipText()).toBe("");
    });

    it("a file the browser refuses as too large is worded, never shown as a code", async () => {
        const mounted = await mount();
        el = mounted.el;
        const file = new File([], "big.asd");
        Object.defineProperty(file, "size", { value: 11000000 });
        dropOn(el, [file], { withItems: false });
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
        pick(el, [{ name: "a.pdf", size: 3 }]);
        await settle();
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
        pick(el, [{ name: "b.xlsx", size: 3 }]);
        await settle();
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

    describe("card B and the template", () => {
        const STORED = {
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

        it("turning card B on shows its rows and how many are selected", async () => {
            stored = STORED;
            const mounted = await mount();
            el = mounted.el;
            mounted.vm.toggle("b");
            await settle();
            expect(el.querySelectorAll(".mf-tech-table tbody tr")).toHaveLength(
                1,
            );
            expect(el.querySelector(".mf-count").textContent).toBe(
                "0 / 1 selected",
            );
        });

        it("renders every state of the template with both cards on, without a binding error", async () => {
            stored = STORED;
            files = [{ id: "i1", name: "a.asd", relative_dir: "lot" }];
            const errors = [];
            const previous = ko.onError;
            ko.onError = (error) => errors.push(error);
            try {
                const mounted = await mount();
                el = mounted.el;
                const vm = mounted.vm;
                vm.sources({ a: true, b: true });
                const states = {
                    received: () => {},
                    empty: () => vm.uploads([]),
                    collecting: () => vm.collecting(true),
                    sending: () => {
                        vm.collecting(false);
                        vm.progress({
                            sentFiles: 1,
                            totalFiles: 2,
                            chunksDone: 0,
                            chunks: 1,
                        });
                        vm.sending(true);
                    },
                    unsent: () => {
                        vm.sending(false);
                        vm.progress(null);
                        vm.unsent([
                            {
                                stopped: true,
                                text: "Stopped.",
                                names: ["a.asd"],
                            },
                        ]);
                    },
                    refused: () =>
                        vm.refusals([
                            { name: "b", reason: "duplicate", label: "Dup." },
                        ]),
                    preparing: () => vm.phase("preparing"),
                    review: () => vm.phase("review"),
                    writing: () => vm.phase("writing"),
                    back: () => vm.phase("collecting"),
                };
                for (const set of Object.values(states)) {
                    set();
                    await settle();
                    expect(el.querySelector(".mf-tech-table")).not.toBeNull();
                }
                expect(errors).toEqual([]);
            } finally {
                ko.onError = previous;
            }
        });
    });

    describe("collecting a drop with Dropzone", () => {
        const mountDrop = async () => {
            const mounted = await mount();
            el = mounted.el;
            accepted = () => {
                const rows = posted[posted.length - 1].names.map((name, i) => ({
                    id: `${name}-${i}`,
                    name,
                }));
                files = [...files, ...rows];
                return { accepted: rows, rejected: [] };
            };
            return mounted;
        };

        it("sends a file dropped at the root with no folder", async () => {
            await mountDrop();
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(sentPairs()).toEqual(["|a.asd"]);
        });

        it("keeps the nested folders of a dropped folder as paths", async () => {
            await mountDrop();
            const tree = dirEntry("lot", [
                [fileEntry("a.asd"), dirEntry("sub", [[fileEntry("b.asd")]])],
            ]);
            dropOn(el, [tree]);
            await settle();
            expect(sentPairs()).toEqual(["lot/sub|b.asd", "lot|a.asd"]);
            expect(posted).toHaveLength(1);
        });

        it("sends a ZIP alone and says how many files it held", async () => {
            const mounted = await mountDrop();
            dropOn(el, [fileEntry("lot.zip")]);
            await settle();
            expect(sentPairs()).toEqual(["|lot.zip"]);
            expect(mounted.vm.zipText()).toContain("ZIP");
        });

        it("sends a directory read in two batches in one request, once the whole folder is read", async () => {
            await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd", "c.asd")]);
            await advance(500);
            expect(posted).toEqual([]);
            await advance(1000);
            await settle();
            expect(posted).toHaveLength(1);
            expect(sentPairs()).toEqual([
                "lot|a.asd",
                "lot|b.asd",
                "lot|c.asd",
            ]);
        });

        it("ignores a hidden file of a dropped folder", async () => {
            await mountDrop();
            dropOn(el, [
                dirEntry("lot", [[fileEntry(".DS_Store"), fileEntry("a.asd")]]),
            ]);
            await settle();
            expect(sentPairs()).toEqual(["lot|a.asd"]);
        });

        it("lists a file or a folder the browser cannot read and sends the others", async () => {
            const mounted = await mountDrop();
            dropOn(el, [
                dirEntry("lot", [
                    [
                        fileEntry("bad.asd", { fail: true }),
                        fileEntry("a.asd"),
                        dirEntry("locked", [{ never: true }]),
                    ],
                ]),
            ]);
            await advance(31000);
            await settle();
            expect(sentPairs()).toEqual(["lot|a.asd"]);
            expect(mounted.vm.unsent()[0].text).toBe(unreadableText());
            expect(mounted.vm.unsent()[0].names.sort()).toEqual([
                "bad.asd",
                "locked",
            ]);
            expect(mounted.vm.collecting()).toBe(false);
        });

        it("holds a read that ends while a save runs and sends it afterwards", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(10);
            mounted.vm.busy(true);
            mounted.vm.error("Boom");
            await advance(1500);
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.vm.collecting()).toBe(true);
            mounted.vm.busy(false);
            await settle();
            expect(sentPairs()).toEqual(["lot|a.asd", "lot|b.asd"]);
            expect(mounted.vm.collecting()).toBe(false);
            expect(mounted.vm.error()).toBe("Boom");
        });

        it("holds a read that ends while a send runs and sends it afterwards", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(10);
            mounted.vm.sending(true);
            await advance(1500);
            await settle();
            expect(posted).toEqual([]);
            mounted.vm.sending(false);
            await settle();
            expect(sentPairs()).toEqual(["lot|a.asd", "lot|b.asd"]);
        });

        it("refuses a drop while sending and says nothing", async () => {
            const mounted = await mountDrop();
            mounted.vm.sending(true);
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            mounted.vm.sending(false);
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.vm.collecting()).toBe(false);
            expect(mounted.vm.unsent()).toBeNull();
        });

        it("refuses a drop on a run that is no longer collecting and says nothing", async () => {
            const mounted = await mountDrop();
            mounted.vm.phase("review");
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.vm.unsent()).toBeNull();
            expect(mounted.vm.collecting()).toBe(false);
        });

        it("refuses from the start a step whose run is not collecting", async () => {
            run = { ...run, state: "review" };
            const mounted = await mount();
            el = mounted.el;
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.vm.unsent()).toBeNull();
        });

        it("accepts drops again once the send ends", async () => {
            const mounted = await mountDrop();
            mounted.vm.sending(true);
            mounted.vm.sending(false);
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(sentPairs()).toEqual(["|a.asd"]);
        });

        it("keeps Save and Continue unready while it collects", async () => {
            files = [{ id: "old", name: "old.asd" }];
            const mounted = await mountDrop();
            expect(mounted.vm.canRead()).toBe(true);
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(50);
            expect(mounted.vm.collecting()).toBe(true);
            expect(mounted.vm.locked()).toBe(true);
            expect(mounted.vm.canRead()).toBe(false);
            expect(mounted.form.dirty()).toBe(false);
            await advance(1500);
            await settle();
            expect(mounted.vm.collecting()).toBe(false);
            expect(mounted.vm.canRead()).toBe(true);
            expect(mounted.form.dirty()).toBe(true);
        });

        it("shows the rail and a reading line while it collects, then the count", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(50);
            const rail = el.querySelector(".mf-intake");
            expect(rail.style.display).not.toBe("none");
            expect(rail.textContent).toContain("Reading the dropped files…");
            expect(rail.querySelector(".sr-only").textContent).toBe(
                "Reading the dropped files…",
            );
            await advance(1500);
            await settle();
            expect(mounted.vm.collecting()).toBe(false);
            expect(rail.textContent).not.toContain("Reading the dropped");
            expect(rail.textContent).toContain("2 files to read");
        });

        it("asks before the page closes while it collects and while it sends", async () => {
            const mounted = await mountDrop();
            const held = holdSends();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(50);
            expect(asks()).toBe(true);
            await advance(1500);
            await settle();
            expect(mounted.vm.sending()).toBe(true);
            expect(asks()).toBe(true);
            held.release();
            await settle();
            expect(mounted.vm.sending()).toBe(false);
            expect(asks()).toBe(false);
        });

        it("clears what was not sent at the first file of a new drop, not at the drop", async () => {
            const mounted = await mountDrop();
            mounted.vm.unsent([
                { stopped: true, text: "Stopped.", names: ["old.asd"] },
            ]);
            dropOn(el, [dirEntry("empty", [])]);
            await settle();
            expect(mounted.vm.unsent()).not.toBeNull();
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(mounted.vm.unsent()).toBeNull();
        });

        it("clears the error at a new drop and keeps it for a held batch", async () => {
            const mounted = await mountDrop();
            mounted.vm.error("Old");
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(mounted.vm.error()).toBeNull();
        });

        it("takes the files of the folder picker into the same queue, behind a running send", async () => {
            const mounted = await mountDrop();
            const held = holdSends();
            pick(el, [new File(["x"], "a.asd")]);
            await settle();
            expect(mounted.vm.sending()).toBe(true);
            pick(el, [new File(["x"], "b.asd")]);
            await settle();
            expect(mounted.vm.collecting()).toBe(true);
            held.release();
            await settle();
            expect(sentPairs()).toEqual(["|a.asd", "|b.asd"]);
            expect(posted).toHaveLength(2);
            expect(mounted.vm.collecting()).toBe(false);
        });

        it("sends a picked file with the files of a drop still being read, as one batch", async () => {
            await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(50);
            pick(el, [new File(["x"], "x.asd")]);
            await advance(10);
            expect(posted).toEqual([]);
            await advance(1500);
            await settle();
            expect(posted).toHaveLength(1);
            expect(sentPairs()).toEqual(["lot|a.asd", "lot|b.asd", "|x.asd"]);
        });

        it("lists what the picker gave on a run that no longer collects", async () => {
            const mounted = await mountDrop();
            mounted.vm.phase("review");
            pick(el, [new File(["x"], "a.asd")]);
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.vm.unsent()[0].names).toEqual(["a.asd"]);
            expect(mounted.vm.unsent()[0].text).toBe(
                errorText("run_not_collecting"),
            );
        });

        it("keeps the names of a send that stopped when a later batch goes through", async () => {
            const mounted = await mountDrop();
            const working = accepted;
            let sends = 0;
            accepted = () => {
                sends += 1;
                if (sends === 1) throw new Error("network down");
                return working();
            };
            const held = holdSends();
            pick(el, [new File(["x"], "a.asd")]);
            await settle();
            pick(el, [new File(["x"], "late.asd")]);
            await settle();
            held.release();
            await settle();
            expect(sends).toBe(2);
            expect(mounted.vm.unsent()[0].names).toEqual(["a.asd"]);
        });

        it("adds the names of a second stopped send to those of the first", async () => {
            const mounted = await mountDrop();
            accepted = () => {
                throw new Error("network down");
            };
            const held = holdSends();
            pick(el, [new File(["x"], "a.asd")]);
            await settle();
            pick(el, [new File(["x"], "late.asd")]);
            await settle();
            held.release();
            await settle();
            expect(mounted.vm.unsent()[0].names).toEqual(["a.asd", "late.asd"]);
        });

        it("shows what was not sent even once the run no longer collects", async () => {
            const mounted = await mountDrop();
            mounted.vm.unsent([
                { stopped: true, text: "Stopped.", names: ["late.asd"] },
            ]);
            mounted.vm.phase("review");
            await settle();
            const note = el.querySelector(".mf-unsent");
            expect(note.textContent).toContain("late.asd");
            expect(note.closest(".mf-files-cols")).toBeNull();
        });

        it("lists the files read after the run stopped collecting as not sent", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "late.asd")]);
            await advance(50);
            mounted.vm.phase("review");
            await advance(1500);
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.vm.unsent()[0].names.sort()).toEqual([
                "a.asd",
                "late.asd",
            ]);
            expect(mounted.vm.unsent()[0].text).toBe(
                errorText("run_not_collecting"),
            );
        });

        it("waits for the limits before it sends a drop made as the step opens", async () => {
            const mounted = await mountDrop();
            mounted.vm.ready(false);
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.vm.collecting()).toBe(true);
            mounted.vm.ready(true);
            await settle();
            expect(sentPairs()).toEqual(["|a.asd"]);
        });

        it("lists a drop whose limits are missing, with the network text, and sends nothing", async () => {
            limitsFail = true;
            const mounted = await mountDrop();
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(posted).toEqual([]);
            expect(el.querySelector(".mf-alert").textContent).toContain(
                "could not be reached",
            );
            expect(mounted.vm.unsent()[0].names).toEqual(["a.asd"]);
            expect(mounted.vm.unsent()[0].text).toBe(errorText("network"));
            expect(mounted.vm.collecting()).toBe(false);
        });

        it("keeps reading, and sends, when card A is switched off and on during a read", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(50);
            mounted.vm.sources({ a: false, b: true });
            await settle();
            expect(el.querySelector(".mf-dropwrap")).toBeNull();
            mounted.vm.sources({ a: true, b: false });
            await advance(1500);
            await settle();
            expect(sentPairs()).toEqual(["lot|a.asd", "lot|b.asd"]);
            dropOn(el, [fileEntry("c.asd")]);
            await settle();
            expect(sentPairs()).toEqual(["lot|a.asd", "lot|b.asd", "|c.asd"]);
        });

        it("lists what it holds when the step is left", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(50);
            mounted.vm.busy(true);
            await advance(1500);
            mounted.vm.dispose();
            await settle();
            expect(posted).toEqual([]);
            expect(mounted.form.msUnsent()[0].names.sort()).toEqual([
                "a.asd",
                "b.asd",
            ]);
            expect(mounted.form.msUnsent()[0].text).toBe(
                errorText("step_left"),
            );
        });

        it("lists, in one update, the files read after the step was left", async () => {
            const mounted = await mountDrop();
            let updates = 0;
            mounted.vm.unsent.subscribe(() => (updates += 1));
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd", "c.asd")]);
            await advance(50);
            mounted.vm.dispose();
            await advance(1500);
            expect(posted).toEqual([]);
            expect(updates).toBe(1);
            expect(mounted.form.msUnsent()[0].names.sort()).toEqual([
                "a.asd",
                "b.asd",
                "c.asd",
            ]);
        });

        it("ignores the files read after the step was left once another step began a drop", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            await advance(50);
            mounted.vm.dispose();
            dropOwnership(mounted.form).owner = {};
            await advance(1500);
            expect(mounted.form.msUnsent()).toBeNull();
        });

        it("lists the files of a drop read after the step was left before its first file", async () => {
            const mounted = await mountDrop();
            dropOn(el, [slowFolder("lot", "a.asd", "b.asd")]);
            mounted.vm.dispose();
            await advance(1500);
            expect(posted).toEqual([]);
            expect(mounted.form.msUnsent()[0].names.sort()).toEqual([
                "a.asd",
                "b.asd",
            ]);
        });

        it("does not stay locked when a picked file waits for the read of an empty folder", async () => {
            const mounted = await mountDrop();
            dropOn(el, [dirEntry("empty", [{ after: 500, list: [] }])]);
            await advance(50);
            pick(el, [new File(["x"], "x.asd")]);
            await advance(1000);
            await settle();
            expect(sentPairs()).toEqual(["|x.asd"]);
            expect(mounted.vm.collecting()).toBe(false);
            expect(mounted.vm.locked()).toBe(false);
        });

        it("does not stay locked when a file held for the limits is followed by an empty folder", async () => {
            const mounted = await mountDrop();
            mounted.vm.ready(false);
            dropOn(el, [fileEntry("a.asd")]);
            dropOn(el, [dirEntry("empty", [])]);
            await settle();
            mounted.vm.ready(true);
            await settle();
            expect(sentPairs()).toEqual(["|a.asd"]);
            expect(mounted.vm.collecting()).toBe(false);
        });

        it("says only that files could not be read when nothing stopped", async () => {
            const mounted = await mountDrop();
            dropOn(el, [
                dirEntry("lot", [
                    [fileEntry("bad.asd", { fail: true }), fileEntry("a.asd")],
                ]),
            ]);
            await settle();
            const note = el.querySelector(".mf-unsent");
            expect(note.textContent).not.toContain("Sending stopped.");
            expect(note.textContent).toContain(unreadableText());
            expect(note.textContent).toContain("bad.asd");
            expect(mounted.vm.unsent()).toHaveLength(1);
        });

        it("gives a stopped send and unreadable files one line each, with their own names", async () => {
            await mountDrop();
            accepted = () => {
                throw new Error("network down");
            };
            dropOn(el, [
                dirEntry("lot", [
                    [fileEntry("bad.asd", { fail: true }), fileEntry("a.asd")],
                ]),
            ]);
            await settle();
            const lines = [
                ...el.querySelectorAll(".mf-unsent .mf-unsent-line"),
            ];
            expect(lines).toHaveLength(2);
            const stopped = lines.filter((l) =>
                l.textContent.includes("Sending stopped."),
            );
            expect(stopped).toHaveLength(1);
            expect(stopped[0].textContent).toContain("a.asd");
            expect(stopped[0].textContent).not.toContain("bad.asd");
            const other = lines.find((l) => l !== stopped[0]);
            expect(other.textContent).toContain("bad.asd");
            expect(other.textContent).not.toContain("a.asd");
        });

        it("caps the names of each line", async () => {
            const mounted = await mountDrop();
            mounted.vm.unsent([
                {
                    stopped: false,
                    text: "Some.",
                    names: ["1", "2", "3", "4", "5", "6", "7"],
                },
            ]);
            await settle();
            const line = el.querySelector(".mf-unsent .mf-unsent-line");
            expect(line.textContent).toContain("1, 2, 3, 4, 5");
            expect(line.textContent).toContain("and 2 more");
            expect(line.textContent).not.toContain("6,");
        });

        it("shows an unreadable folder dropped twice once, and drops the older notice", async () => {
            const mounted = await mountDrop();
            mounted.vm.unsent([
                { stopped: true, text: "Old stop.", names: ["old.asd"] },
            ]);
            dropOn(el, [
                dirEntry("lot", [[fileEntry("bad.asd", { fail: true })]]),
            ]);
            await settle();
            dropOn(el, [
                dirEntry("lot", [[fileEntry("bad.asd", { fail: true })]]),
            ]);
            await settle();
            expect(mounted.vm.unsent()).toHaveLength(1);
            expect(mounted.vm.unsent()[0].names).toEqual(["bad.asd"]);
            expect(mounted.vm.unsent()[0].text).toBe(unreadableText());
        });

        it("sets a file the browser refuses to read apart instead of blaming the server", async () => {
            const mounted = await mountDrop();
            dropOn(el, [
                dirEntry("lot", [
                    [
                        fileEntry("bon.mca"),
                        fileEntry("bad.mca", { unreadable: true }),
                    ],
                ]),
            ]);
            await settle();
            expect(sentPairs()).toEqual(["lot|bon.mca"]);
            expect(mounted.vm.unsent()).toHaveLength(1);
            expect(mounted.vm.unsent()[0]).toMatchObject({
                stopped: false,
                text: unreadableText(),
                names: ["bad.mca"],
            });
            expect(el.querySelector(".mf-unsent").textContent).not.toContain(
                "could not be reached",
            );
        });

        it("never lets Dropzone upload", async () => {
            const sendSpy = vi.spyOn(XMLHttpRequest.prototype, "send");
            const openSpy = vi.spyOn(XMLHttpRequest.prototype, "open");
            try {
                await mountDrop();
                dropOn(el, [fileEntry("a.asd")]);
                await settle();
                expect(sendSpy).toHaveBeenCalledTimes(1);
                expect(openSpy).toHaveBeenCalledTimes(1);
                expect(calls.filter((c) => c.startsWith("POST ")).length).toBe(
                    1,
                );
            } finally {
                sendSpy.mockRestore();
                openSpy.mockRestore();
            }
        });

        it("empties Dropzone's own list after a drop", async () => {
            await mountDrop();
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(el.querySelector(".mf-dropwrap").dropzone.files).toEqual([]);
        });

        it("keeps its instance across the state blocks it wraps", async () => {
            const mounted = await mountDrop();
            const wrap = el.querySelector(".mf-dropwrap");
            const instance = wrap.dropzone;
            expect(instance).toBeTruthy();
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            expect(mounted.vm.state()).toBe("received");
            expect(el.querySelector(".mf-dropwrap")).toBe(wrap);
            expect(wrap.dropzone).toBe(instance);
        });

        it("shows the drop highlight while a file is dragged over", async () => {
            const mounted = await mountDrop();
            dragOn(el, "dragenter");
            expect(mounted.vm.dragging()).toBe(true);
            expect(el.querySelector(".mf-drop-over")).not.toBeNull();
            dragOn(el, "dragleave");
            expect(mounted.vm.dragging()).toBe(false);
            mounted.vm.sending(true);
            dragOn(el, "dragenter");
            expect(mounted.vm.dragging()).toBe(false);
        });

        it("has no Dropzone chrome: no preview, no hidden input, not clickable", async () => {
            await mountDrop();
            dropOn(el, [fileEntry("a.asd")]);
            await settle();
            const wrap = el.querySelector(".mf-dropwrap");
            expect(wrap.classList.contains("dropzone")).toBe(false);
            expect(wrap.querySelector(".dz-preview")).toBeNull();
            expect(document.querySelector(".dz-hidden-input")).toBeNull();
            expect(wrap.classList.contains("dz-clickable")).toBe(false);
        });

        it("destroys its Dropzone when the step goes", async () => {
            await mountDrop();
            const wrap = el.querySelector(".mf-dropwrap");
            const before = Dropzone.instances.length;
            ko.removeNode(el);
            el = null;
            expect(wrap.dropzone).toBeUndefined();
            expect(Dropzone.instances.length).toBe(before - 1);
        });
    });
});
