import {
    afterEach,
    beforeAll,
    beforeEach,
    describe,
    expect,
    it,
    vi,
} from "vitest";

/**
 * Binds the real Review step, picker and dictionary templates (Django tags
 * stripped to their English text) to the real view models over a fake
 * `fetch`: what the step shows and sends, not the pure rules (those have
 * their specs in `utils/measurement-files/`).
 */
// A function, called by the template mocks: an import at hoist time would resolve the setup
// file's queued mocks concurrently with this file's, and setup's `arches` could win.
const tpl = vi.hoisted(() => async () => {
    const fs = await import("fs");
    const read = (name) =>
        fs
            .readFileSync(
                `manuspectrum/templates/views/components/workflows/measurement-files-workflow/${name}.htm`,
                "utf8",
            )
            .replace("{% load i18n %}", "")
            .replace(/\{#.*?#\}/gs, "")
            .replace(
                /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
                (m, a, b) => a || b,
            );
    return {
        "mf-review-step": read("mf-review-step"),
        "mf-analysis-picker": read("mf-analysis-picker"),
        "mf-technique-picker": read("mf-technique-picker"),
        "mf-codes-dialog": read("mf-codes-dialog"),
        "mf-display-menu": read("mf-display-menu"),
        "mf-display-create": read("mf-display-create"),
        "mf-file-preview": read("mf-file-preview"),
    };
});
const rowViews = vi.hoisted(() => vi.fn());
const hooked = vi.hoisted(() => ({
    plots: [],
    invalidated: [],
    importer: null,
    creator: null,
}));
vi.mock("utils/measurement-files/review-table", async (importActual) => {
    const actual = await importActual();
    rowViews.mockImplementation(actual.rowView);
    return { ...actual, rowView: rowViews };
});
vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: { riSelectCreateNew: "Create a new ${graphName}" },
        urls: {
            transaction_reverse: (id) => "/tx/" + id,
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
        },
    },
}));

vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-review-step.htm",
    async () => ({ default: (await tpl())["mf-review-step"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-analysis-picker.htm",
    async () => ({ default: (await tpl())["mf-analysis-picker"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-technique-picker.htm",
    async () => ({ default: (await tpl())["mf-technique-picker"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-codes-dialog.htm",
    async () => ({ default: (await tpl())["mf-codes-dialog"] }),
);

vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-display-menu.htm",
    async () => ({ default: (await tpl())["mf-display-menu"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-display-create.htm",
    async () => ({ default: (await tpl())["mf-display-create"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-file-preview.htm",
    async () => ({ default: (await tpl())["mf-file-preview"] }),
);
vi.mock("utils/renderer-cache", () => ({
    getRendererConfig: async () => ({ configs: CONFIGS }),
    invalidate: (id) => hooked.invalidated.push(id),
}));
vi.mock("views/components/plugins/importer-configuration", () => ({
    XY_RENDERER_ID: "xy-renderer",
}));
vi.mock("views/components/related-instance-creator", async () => {
    const ko = (await import("knockout")).default;
    ko.components.register("related-instance-creator", {
        viewModel: function (params) {
            hooked.creator = params;
        },
        template: '<div class="stub-creator"></div>',
    });
    return { default: {} };
});
vi.mock("bindings/plotly", async () => {
    const ko = (await import("knockout")).default;
    ko.bindingHandlers.plotly = {
        init: (element, accessor) => {
            hooked.plots.push(ko.unwrap(accessor()));
        },
    };
    return { default: {} };
});

import ko from "knockout";
import { createApi } from "utils/measurement-files/api";
import { runStores } from "utils/measurement-files/run-store";
import "views/components/workflows/measurement-files-workflow/mf-review-step";

ko.components.register("importer-configuration", {
    viewModel: function (params) {
        hooked.importer = params;
    },
    template: '<div class="stub-importer"></div>',
});

const CONFIGS = [
    {
        configid: "c-fors",
        name: "FORS reflectance",
        family: "fors",
        config: {
            presetKey: "fors",
            display: {
                xAxisLabel: "Wavelength (nm)",
                yAxisLabel: "Reflectance",
            },
        },
    },
    { configid: "c-fors2", name: "FORS other", family: "fors", config: {} },
    { configid: "c-mine", name: "My lab display", family: null, config: {} },
    { configid: "c-xrf", name: "XRF energy", family: "xrf", config: {} },
];

const row = (id, over = {}) => ({
    id,
    origin: "upload",
    name: id + ".asd",
    relative_dir: "",
    format: "asd",
    outcome: "csv",
    state: "prepared",
    decision: "pending",
    cause: "near_name",
    cause_label: "Similar name",
    reason: "",
    reason_label: "",
    error: "",
    error_label: "",
    content_family: "fors",
    analysis: { id: "a1", label: "Analysis 1" },
    proposed_analysis_id: "a1",
    technique: { preset: "fors", label: "FORS" },
    display: {
        config_id: "c-fors",
        name: "FORS reflectance",
        source: "technique",
        auto: true,
    },
    tokens: [
        { piece: "f1r", meaning: "folio", source: "name" },
        { piece: "Q9", meaning: "unknown_code", source: "name" },
    ],
    paired_item_id: null,
    group_folio: "f1r",
    group: "",
    ...over,
});

const ROWS = [
    row("r1", { decision: "ready", cause: "" }),
    row("r2"),
    row("r3", { cause: "unknown_codes", cause_label: "Unrecognised codes" }),
    row("r4", {
        cause: "no_analysis",
        analysis: null,
        cause_label: "No analysis",
    }),
];

let calls;
let bodies;
let last;
let causesAnswer = null;
let runAnswer = null;
let journal = 0;
let decisionList = [];
let decisionsFail = false;
let droppedAnswer = 0;
let askedAnswer = 0;
let createOffer = null;
let projectScoped = false;
let madeAnalyses = [];
let techniqueRights = new Set();
const TECHNIQUES = [
    { id: "t-fors", label: "FORS", depth: 0 },
    { id: "t-xrf", label: "X-ray fluorescence", depth: 0 },
    { id: "t-raman", label: "Raman spectroscopy", depth: 1 },
];
const PREVIEW = {
    csv: "wavelength (nm),reflectance\n400,0.1\n410,0.2\n420,0.3\n",
    description: { en: "English description", fr: "Description française" },
    display: {
        config_id: "c-fors",
        name: "FORS reflectance",
        config: { presetKey: "fors" },
        source: "technique",
    },
    facts: [{ key: "tube_voltage", value: "40", unit: "kV" }],
    warnings: ["no_calibration"],
};
const decisionExtras = () => {
    const seen = calls.length;
    const extras = {
        review: answer("/runs/r1").summary.review,
        causes: answer("/causes"),
        totals: answer("/analyses").totals,
    };
    calls.length = seen;
    return extras;
};
const newestOf = (list) =>
    list.length
        ? {
              id: list[0].id,
              action: list[0].action,
              items: list[0].items,
              codes: list[0].codes,
              journal: list.length,
              created_at: "",
          }
        : null;
const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    calls.push(method + " " + url);
    const body = init && init.body ? JSON.parse(init.body) : null;
    if (body) bodies.push(body);
    if (/\/items\/[^/?]+\/preview$/.test(url)) return PREVIEW;
    if (method === "GET" && /\/decisions$/.test(url)) {
        if (decisionsFail) throw new Error("decisions down");
        return { decisions: decisionList, total: decisionList.length };
    }
    if (/\/decisions\/undo$/.test(url)) {
        let gone;
        if (body && body.all) gone = decisionList.splice(0);
        else if (body && body.decision)
            gone = decisionList.splice(
                decisionList.findIndex((d) => d.id === body.decision),
                1,
            );
        else gone = decisionList.splice(0, 1);
        last = newestOf(decisionList);
        return {
            last_action: last,
            ready_to_write: false,
            undone: gone.at(-1).action,
            undone_count: gone.length,
            dropped: droppedAnswer,
            asked_again: askedAnswer,
            ...decisionExtras(),
        };
    }
    if (/\/decisions$/.test(url)) {
        journal += 1;
        decisionList.unshift({
            id: 10 + journal,
            action: body.action,
            items: 1,
            codes: 0,
            names: ["r1.asd"],
            analysis: null,
            created_at: "",
        });
        last = newestOf(decisionList);
        return {
            changed: 1,
            skipped: [],
            ready_to_write: false,
            last_action: last,
            ...decisionExtras(),
        };
    }
    if (/\/causes$/.test(url))
        return (
            causesAnswer || [
                {
                    cause: "unknown_codes",
                    label: "Unrecognised codes",
                    actions: ["validate_codes", "set_aside"],
                    pending: 1,
                    settled: 0,
                },
                {
                    cause: "near_name",
                    label: "Similar name",
                    actions: ["validate", "assign"],
                    pending: 1,
                    settled: 1,
                },
                {
                    cause: "no_analysis",
                    label: "No analysis",
                    actions: ["assign", "set_aside"],
                    pending: 1,
                    settled: 0,
                },
            ]
        );
    if (/\/analyses/.test(url))
        return {
            create: createOffer,
            project: projectScoped,
            analyses: [
                ...madeAnalyses,
                {
                    id: "a1",
                    name: "Analysis 1",
                    technique: {
                        preset: "fors",
                        label: "FORS",
                        ids: ["t-fors"],
                    },
                    technique_editable: techniqueRights.has("a1"),
                    folios: ["f1r"],
                    already: 1,
                    receives: 2,
                    proposed: true,
                    same_format: true,
                    editable: true,
                    files: [{ name: "old.asd", raw: true, csv_twin: false }],
                    incoming: [
                        {
                            id: "r2",
                            name: "r2.asd",
                            decision: "ready",
                            origin: "upload",
                        },
                        {
                            id: "r3",
                            name: "r3.asd",
                            decision: "pending",
                            origin: "upload",
                        },
                    ],
                    after: "complete",
                },
                {
                    id: "a2",
                    name: "Analysis 2",
                    technique: { preset: "xrf", label: "XRF" },
                    folios: [],
                    already: 0,
                    receives: 0,
                    proposed: false,
                    same_format: false,
                    editable: false,
                    files: [],
                    incoming: [],
                    after: "without_file",
                },
            ],
            hidden: 2,
            totals: { analyses: 5, complete_before: 1, complete_after: 3 },
            techniques: techniqueRights.size ? TECHNIQUES : [],
        };
    if (/\/items\?/.test(url))
        return {
            items: ROWS.map((r) => ({
                ...r,
                group: /group=folio/.test(url) ? r.group_folio : "",
            })),
            total: 4,
            page: 1,
            pages: 1,
            ready_to_write: false,
            last_action: last,
        };
    if (method === "DELETE" && /\/codes\?/.test(url)) return {};
    if (/\/codes$/.test(url))
        return {
            codes: [
                {
                    code: "F2",
                    family: "fors",
                    created_at: "2026-11-02T00:00:00",
                },
            ],
            families: ["fors", "ignore"],
            common: [{ code: "XRF", family: "xrf" }],
        };
    if (/\/runs\/r1$/.test(url))
        return (
            runAnswer || {
                state: "review",
                counts: { total: 4, prepared: 4 },
                summary: {
                    review: {
                        ready: 1,
                        to_decide: 2,
                        no_analysis: 1,
                        aside: 0,
                    },
                },
                ready_to_write: false,
                recent: [],
            }
        );
    throw new Error("unexpected " + url);
};

// jsdom has the element without `showModal` and `close`.
beforeAll(() => {
    const proto = window.HTMLDialogElement.prototype;
    proto.showModal = vi.fn(function () {
        this.open = true;
    });
    proto.close = vi.fn(function () {
        this.open = false;
    });
});

class FakeAlert {
    constructor(type, title, text, cancel, ok) {
        Object.assign(this, { type, title, text, cancel, ok });
        this.active = true;
        this.close = vi.fn();
    }
}

const tick = () =>
    vi.isFakeTimers()
        ? vi.advanceTimersByTimeAsync(0)
        : new Promise((r) => setTimeout(r, 0));
const settle = async () => {
    for (let i = 0; i < 40; i += 1) await tick();
};

const mount = async ({
    technique = [],
    rebuildable = false,
    runStore = null,
    lastAction = null,
    saved = null,
    decisionsDown = false,
    decisions = null,
} = {}) => {
    journal = 0;
    calls = [];
    bodies = [];
    techniqueRights = new Set(technique);
    hooked.plots.length = 0;
    hooked.invalidated.length = 0;
    hooked.importer = null;
    hooked.creator = null;
    last = lastAction;
    decisionsFail = decisionsDown;
    droppedAnswer = 0;
    askedAnswer = 0;
    decisionList = decisions
        ? [...decisions]
        : lastAction
          ? [
                {
                    id: lastAction.id,
                    action: lastAction.action,
                    items: lastAction.items,
                    codes: lastAction.codes,
                    names: ["r1.asd"],
                    analysis: null,
                    created_at: "",
                },
            ]
          : [];
    window.fetch = vi.fn(async (url, init) => ({
        ok: true,
        status: 200,
        text: async () => JSON.stringify(answer(url, init)),
    }));
    const form = {
        workflowId: "r1",
        complete: ko.observable(true),
        value: ko.observable(null),
        savedData: ko.observable(saved),
        error: ko.observable(null),
        dirty: ko.observable(false),
        setToWorkflowHistory: vi.fn(),
        AlertViewModel: FakeAlert,
    };
    const pageVm = { alert: vi.fn() };
    // The abstract posts the history from this subscription: once per saved value.
    form.savedData.subscribe((value) =>
        form.setToWorkflowHistory("value", value),
    );
    const el = document.createElement("div");
    const show = ko.observable(true);
    // Arches' `workflow-step.htm` removes the component while the step saves.
    el.innerHTML = rebuildable
        ? '<!-- ko if: show --><mf-review-step params="form: form, pageVm: pageVm, runStore: runStore"></mf-review-step><!-- /ko -->'
        : '<mf-review-step params="form: form, pageVm: pageVm, runStore: runStore"></mf-review-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form, show, runStore, pageVm }, el);
    await settle();
    return { el, form, show, pageVm };
};

describe("review step across the rebuild Arches does on save", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    const live = (el) => ko.dataFor(el.querySelector(".mf-review"));
    const saveWithRebuild = async ({ form, show }) => {
        show(false);
        const saving = form.save();
        show(true);
        await saving;
        await settle();
    };

    it("shows the save notice as a blue page alert that outlives the rebuild", async () => {
        const mounted = await mount({ rebuildable: true });
        const first = live(mounted.el);
        await saveWithRebuild(mounted);
        expect(live(mounted.el)).not.toBe(first);
        expect(mounted.pageVm.alert).toHaveBeenCalledOnce();
        const alert = mounted.pageVm.alert.mock.calls[0][0];
        expect(alert.type).toBe("ep-alert-blue");
        expect(alert.title).toBe("Step saved");
        expect(alert.text).toBe(
            "Saved. 3 files still await a decision before the next step.",
        );
        expect(mounted.el.textContent).not.toContain("Saved. 3 files left");
    });

    it("a failed save shows the page alert and sets form.error", async () => {
        const mounted = await mount({ rebuildable: true });
        const working = window.fetch;
        let refused = false;
        window.fetch = vi.fn(async (url, init) => {
            if (!refused && /\/runs\/r1$/.test(url)) {
                refused = true;
                return {
                    ok: false,
                    status: 500,
                    text: async () => JSON.stringify({ error: "boom" }),
                };
            }
            return working(url, init);
        });
        await saveWithRebuild(mounted);
        const alert = mounted.pageVm.alert.mock.calls[0][0];
        expect(alert.type).toBe("ep-alert-red");
        expect(alert.title).toBe("The step was not saved");
        expect(alert.text).not.toBe("");
        expect(mounted.form.error()).toBeTruthy();
        expect(mounted.form.complete()).toBe(false);
        expect(mounted.el.querySelector(".mf-alert").textContent.trim()).toBe(
            "",
        );
    });

    it("does not touch Arches' form object with save flags", async () => {
        const mounted = await mount({ rebuildable: true });
        await saveWithRebuild(mounted);
        expect(
            Object.keys(mounted.form).filter((key) => key.startsWith("ms")),
        ).toEqual([]);
    });

    it("runs a decision asked during « Cancel » after it, never beside it", async () => {
        const mounted = await mount({ rebuildable: true });
        const vm = live(mounted.el);
        await vm.setAsideAll();
        await settle();
        const working = window.fetch;
        let release;
        const gate = new Promise((resolve) => (release = resolve));
        window.fetch = vi.fn(async (url, init) => {
            if (/decisions\/undo$/.test(url)) await gate;
            return working(url, init);
        });
        calls.length = 0;
        const undoing = vm.undoLast();
        const deciding = vm.setAsideAll();
        await settle();
        expect(calls.filter((c) => /\/decisions$/.test(c))).toHaveLength(0);
        release();
        await Promise.all([undoing, deciding]);
        await settle();
        const order = calls.filter((c) => /decisions(\/undo)?$/.test(c));
        expect(order[0]).toMatch(/undo$/);
        expect(order.some((c) => /POST .*\/decisions$/.test(c))).toBe(true);
    });

    it("knows what the save kept, so « Cancel » undoes only what followed it", async () => {
        const mounted = await mount({ rebuildable: true });
        await live(mounted.el).setAsideAll();
        await settle();
        await saveWithRebuild(mounted);
        const rebuilt = live(mounted.el);
        expect(mounted.form.savedData()).toMatchObject({ journal: 1 });
        expect(rebuilt.dirty()).toBe(false);
        await rebuilt.setAsideAll();
        await settle();
        expect(rebuilt.dirty()).toBe(true);
        calls.length = 0;
        await mounted.form.reset();
        await settle();
        expect(calls.filter((c) => /decisions\/undo$/.test(c))).toHaveLength(1);
    });
});

describe("review step: per-row work", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        rowViews.mockClear();
    });

    it("a row's view is computed once per load", async () => {
        const { el } = await mount();
        expect(el.querySelectorAll("tr.mf-row").length).toBe(4);
        expect(rowViews.mock.calls.length).toBe(4);
    });

    it("the search is debounced and cancelled on dispose", async () => {
        const { el } = await mount();
        const wait = (ms) => new Promise((r) => setTimeout(r, ms));
        const search = el.querySelector(".mf-searchbox input");
        const type = (value) => {
            search.value = value;
            search.dispatchEvent(new Event("input", { bubbles: true }));
        };
        const asked = (q) => calls.filter((c) => c.includes(`q=${q}`)).length;
        type("a");
        type("ab");
        await wait(100);
        expect(asked("ab")).toBe(0);
        await wait(300);
        await settle();
        expect(asked("a")).toBe(asked("ab"));
        expect(asked("ab")).toBe(1);
        type("abc");
        ko.cleanNode(el);
        el.remove();
        await wait(400);
        expect(asked("abc")).toBe(0);
    });
});

describe("review step smoke", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });
    afterEach(() => {
        causesAnswer = null;
        runAnswer = null;
    });

    it("renders the status, causes and table", async () => {
        const { el, form } = await mount();
        const text = el.textContent;
        expect(text).toContain("1 / 4 files ready");
        expect(text).toContain(
            "After this import: 3 of 5 analyses complete (before: 1)",
        );
        expect(text).toContain(
            "3 files still await a decision before you can continue, of which 1 without an analysis",
        );
        expect(el.querySelectorAll(".mf-crow").length).toBe(3);
        expect(el.querySelectorAll("tr.mf-row").length).toBe(4);
        expect(el.querySelector(".mf-code-select")).not.toBeNull();
        expect(text).toContain("already .asd");
        expect(form.complete()).toBe(false);
        expect(form.value()).toEqual({
            run_id: "r1",
            journal: 0,
            last_id: null,
        });
    });

    it("the state cell carries its reason as a title and as screen-reader text", async () => {
        const { el } = await mount();
        const st = el.querySelectorAll("tr.mf-row")[1].querySelector(".mf-st");
        expect(st.getAttribute("title")).toBe("Similar name");
        expect(st.querySelector(".mf-badge")).not.toBeNull();
        expect(st.querySelector(".sr-only").textContent).toBe("Similar name");
        expect(st.querySelector(".mf-why")).toBeNull();
    });

    it("the hideable columns carry their classes on col, th and td", async () => {
        const { el } = await mount();
        for (const [name, head] of [
            ["tech", "Technique"],
            ["how", "Filename parsing"],
        ]) {
            const cls = `mf-hide-${name}`;
            expect(cls).not.toContain("col-");
            expect(el.querySelector(`col.c-${name}.${cls}`)).not.toBeNull();
            const th = el.querySelector(`th.${cls}`);
            expect(th.textContent).toBe(head);
            const rows = el.querySelectorAll("tr.mf-row");
            expect(el.querySelectorAll(`tr.mf-row td.${cls}`).length).toBe(
                rows.length,
            );
        }
    });

    it("the technique cell carries its label as a title", async () => {
        const { el } = await mount();
        const cells = [...el.querySelectorAll("tr.mf-row td.mf-hide-tech")];
        expect(cells.length).toBeGreaterThan(0);
        for (const td of cells) {
            expect(td.getAttribute("title")).toBe(td.textContent || null);
        }
        expect(cells.some((td) => td.textContent)).toBe(true);
    });

    it("without a cause left, the block goes and the tools line keeps the dictionary", async () => {
        causesAnswer = [
            {
                cause: "near_name",
                label: "Similar name",
                actions: ["validate"],
                pending: 0,
                settled: 1,
            },
        ];
        runAnswer = {
            state: "review",
            counts: { total: 4, prepared: 4 },
            summary: {
                review: { ready: 4, to_decide: 0, no_analysis: 0, aside: 0 },
            },
            ready_to_write: true,
            recent: [],
        };
        const { el } = await mount();
        expect(el.querySelector(".mf-causes")).toBeNull();
        const done = el.querySelector(".mf-tools .mf-done");
        expect(done.querySelector(".mf-done-line")).toBeNull();
        expect(el.querySelector(".mf-next").textContent).toBe(
            "Review complete",
        );
        expect(el.querySelectorAll(".mf-dict-link").length).toBe(1);
        const reason = [...el.querySelectorAll(".mf-tools label")]
            .find((l) => l.textContent.includes("Reason"))
            .querySelector("select");
        expect([...reason.options].map((o) => o.text)).toEqual([
            "All",
            "Similar name (1)",
        ]);
        calls.length = 0;
        reason.value = "near_name";
        reason.dispatchEvent(new Event("change"));
        await settle();
        expect(calls.some((c) => /\/items\?.*cause=near_name/.test(c))).toBe(
            true,
        );
        el.querySelector(".mf-chip-cause").click();
        await settle();
        expect(reason.value).toBe("");
    });

    it("a reason chosen goes back to « All » with its last file, and shows every state", async () => {
        const { el } = await mount();
        const reason = [...el.querySelectorAll(".mf-tools label")]
            .find((l) => l.textContent.includes("Reason"))
            .querySelector("select");
        el.querySelectorAll(".mf-tools-row2 .mf-chip")[3].click();
        await settle();
        calls.length = 0;
        reason.value = "near_name";
        reason.dispatchEvent(new Event("change"));
        await settle();
        const asked = calls.find((c) => /cause=near_name/.test(c));
        expect(asked).toBeDefined();
        expect(asked).not.toMatch(/decision=/);
        causesAnswer = [];
        calls.length = 0;
        el.querySelector(".mf-causes-foot .mf-linkbtn:nth-child(2)").click();
        await settle();
        expect(reason.value).toBe("");
        expect(el.querySelector(".mf-chip-cause")).toBeNull();
        expect(calls.filter((c) => /cause=near_name/.test(c))).toEqual([]);
    });

    it("shows the short reason under the state of a row that waits", async () => {
        const { el } = await mount();
        const shown = [...el.querySelectorAll(".mf-why")]
            .filter((w) => w.style.display !== "none")
            .map((w) => w.textContent);
        expect(shown).toContain("Similar name");
    });

    it("says nothing is left only once the batch is read", async () => {
        causesAnswer = [];
        runAnswer = {
            state: "review",
            counts: {},
            summary: { review: {} },
            ready_to_write: false,
            recent: [],
        };
        const { el } = await mount();
        expect(el.querySelector(".mf-next").textContent).toBe("");
    });

    it("a decision is removed from the panel, and the focus stays on the page", async () => {
        causesAnswer = [];
        const { el } = await mount({
            lastAction: {
                id: 1,
                action: "validate",
                items: 1,
                codes: 0,
                journal: 1,
                created_at: "",
            },
        });
        el.querySelector(".mf-rail-decisions").click();
        const back = el.querySelector(".mf-panel-decisions .mf-choice button");
        back.focus();
        causesAnswer = null;
        back.click();
        await settle();
        expect(calls.some((c) => c.endsWith("/decisions/undo"))).toBe(true);
        expect(document.activeElement).not.toBe(document.body);
    });

    it("says nothing is left only when no file waits", async () => {
        causesAnswer = [];
        const { el } = await mount();
        expect(el.querySelector(".mf-next").textContent).not.toBe(
            "Review complete",
        );
    });

    it("decides a cause, shows the toast and the history value", async () => {
        const { el, form } = await mount();
        const btn = [...el.querySelectorAll(".mf-crow-acts button")].find(
            (b) =>
                b.textContent.includes("Exclude them") ||
                b.textContent.includes("Exclude these files"),
        );
        expect(btn).toBeTruthy();
        btn.click();
        await settle();
        expect(
            calls.some((c) => c.startsWith("POST") && c.endsWith("/decisions")),
        ).toBe(true);
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "1 file updated",
        );
        expect(form.value().journal).toBe(1);
        el.querySelector(".mf-tab-decisions").click();
        expect(el.querySelector(".mf-panel-decisions").textContent).toContain(
            "Excluded · 1 file",
        );
    });

    const causeButton = (el, label) =>
        [...el.querySelectorAll(".mf-crow-acts button")].find((b) =>
            b.textContent.includes(label),
        );

    const closeOpenCauses = async (el) => {
        for (const toggle of el.querySelectorAll(
            '.mf-crow-toggle[aria-expanded="true"]',
        )) {
            toggle.click();
        }
        await settle();
    };

    it("a decision applies its answer and reloads only the table", async () => {
        const { el } = await mount();
        await closeOpenCauses(el);
        const boxes = el.querySelectorAll("tr.mf-row input[type=checkbox]");
        boxes[1].checked = true;
        boxes[1].dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        calls.length = 0;
        [...el.querySelectorAll(".mf-bulk button")]
            .find((b) => b.textContent.trim() === "Validate")
            .click();
        await settle();
        expect(calls.length).toBe(3);
        expect(calls[0]).toMatch(/^POST .*\/decisions$/);
        expect(calls.filter((c) => /^GET .*\/items\?/.test(c))).toHaveLength(1);
        expect(calls.filter((c) => /^GET .*\/decisions$/.test(c))).toHaveLength(
            1,
        );
        expect(el.textContent).toContain(
            "3 files still await a decision before you can continue, of which 1 without an analysis",
        );
    });

    it("« Ne pas les ajouter » sends the cause without reading the pending items", async () => {
        const { el } = await mount();
        await closeOpenCauses(el);
        calls.length = 0;
        bodies.length = 0;
        causeButton(el, "Exclude these files").click();
        await settle();
        expect(calls.some((c) => /decision=pending/.test(c))).toBe(false);
        expect(bodies).toEqual([
            { action: "set_aside", cause: "unknown_codes", params: {} },
        ]);
    });

    it("« Tout mettre de côté » sends all_pending", async () => {
        const { el } = await mount();
        await closeOpenCauses(el);
        calls.length = 0;
        bodies.length = 0;
        [...el.querySelectorAll(".mf-linkbtn")]
            .find((b) => b.textContent.includes("Exclude all"))
            .click();
        await settle();
        expect(calls.some((c) => /decision=pending/.test(c))).toBe(false);
        expect(bodies).toEqual([{ action: "set_aside", all_pending: true }]);
    });

    it("an empty selection by cause shows the refusal and reloads the table", async () => {
        const { el } = await mount();
        const working = window.fetch;
        window.fetch = vi.fn(async (url, init) => {
            if (init && init.method === "POST" && /\/decisions$/.test(url)) {
                return {
                    ok: false,
                    status: 422,
                    text: async () =>
                        JSON.stringify({
                            error: "nothing_changed",
                            message: "Nothing changed.",
                        }),
                };
            }
            return working(url, init);
        });
        calls.length = 0;
        causeButton(el, "Exclude these files").click();
        await settle();
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "Nothing changed.",
        );
        expect(el.querySelector(".mf-status .alert").style.display).toBe(
            "none",
        );
        expect(calls.some((c) => /\/items\?/.test(c))).toBe(true);
    });

    it("a failed action keeps its error until it is closed", async () => {
        const { el } = await mount();
        const working = window.fetch;
        window.fetch = vi.fn(async (url, init) => {
            if (init && init.method === "POST" && /\/decisions$/.test(url)) {
                return {
                    ok: false,
                    status: 500,
                    text: async () =>
                        JSON.stringify({ error: "boom", message: "It broke." }),
                };
            }
            return working(url, init);
        });
        causeButton(el, "Exclude these files").click();
        await settle();
        const alert = el.querySelector(".mf-status .alert");
        expect(alert.style.display).toBe("");
        expect(alert.textContent).toContain("It broke.");
        alert.querySelector(".close").click();
        expect(alert.style.display).toBe("none");
    });

    it("opens the picker from a row as a modal dialog, closes it on Escape and returns focus", async () => {
        const { el } = await mount();
        const trigger = el.querySelector(".mf-ana-btn");
        trigger.focus();
        trigger.click();
        await settle();
        const dialog = el.querySelector("dialog.mf-modal");
        expect(dialog).not.toBeNull();
        expect(dialog.open).toBe(true);
        expect(dialog.textContent).toContain("proposed");
        expect(dialog.textContent).toContain("2 others outside the filters");
        trigger.blur();
        dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
        await settle();
        expect(el.querySelector(".mf-modal")).toBeNull();
        expect(document.activeElement).toBe(trigger);
    });

    it("the picker of a cause gives the focus back to the button that opened it", async () => {
        const { el } = await mount();
        const button = causeButton(el, "Choose an analysis");
        button.focus();
        const elsewhere = document.createElement("input");
        document.body.appendChild(elsewhere);
        button.click();
        elsewhere.focus();
        await settle();
        const dialog = el.querySelector("dialog.mf-modal");
        expect(dialog).not.toBeNull();
        dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
        await settle();
        expect(document.activeElement).toBe(button);
    });

    it("the picker and the dictionary open as modal dialogs named by their title", async () => {
        const { el } = await mount();
        const showModal = window.HTMLDialogElement.prototype.showModal;
        showModal.mockClear();
        el.querySelector(".mf-ana-btn").click();
        await settle();
        const picker = el.querySelector("dialog.mf-modal");
        expect(showModal).toHaveBeenCalledOnce();
        expect(
            document.getElementById(picker.getAttribute("aria-labelledby"))
                .textContent,
        ).toContain("Choose an analysis");
        expect(picker.querySelector("[autofocus]")).not.toBeNull();
        picker.click();
        await settle();
        expect(el.querySelector(".mf-modal")).toBeNull();

        el.querySelector(".mf-dict-link").click();
        await settle();
        const dictionary = el.querySelector("dialog.mf-modal");
        expect(showModal).toHaveBeenCalledTimes(2);
        expect(dictionary.open).toBe(true);
        expect(
            document.getElementById(dictionary.getAttribute("aria-labelledby"))
                .textContent,
        ).toBe("Code dictionary");
        dictionary.querySelector(".modal-footer button").click();
        await settle();
        expect(el.querySelector(".mf-modal")).toBeNull();
    });

    it("opens the dictionary with the one-letter rule", async () => {
        const { el } = await mount();
        el.querySelector(".mf-dict-link").click();
        await settle();
        const text = el.querySelector(".mf-modal").textContent;
        expect(text).toContain("followed by a number");
        expect(text).toContain("common to all");
        expect(text).toContain("F2");
    });

    it("saves with the notice while files wait, and resets", async () => {
        const { el, form } = await mount();
        const errors = [];
        form.error.subscribe((v) => v && errors.push(v));
        await form.save();
        expect(errors[0]).toBe(
            "Saved. 3 files still await a decision before the next step.",
        );
        expect(form.savedData()).toEqual({
            run_id: "r1",
            journal: 0,
            last_id: null,
        });
        expect(form.complete()).toBe(false);
        await form.reset();
        expect(el.querySelector(".mf-review")).not.toBeNull();
    });

    it("selects rows into the bulk bar, groups, searches, validates codes and undoes", async () => {
        const { el } = await mount();
        const boxes = el.querySelectorAll("tr.mf-row input[type=checkbox]");
        boxes[1].checked = true;
        boxes[1].dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        expect(el.querySelector(".mf-bulk").textContent).toContain(
            "1 file selected",
        );
        const bulkLabels = [...el.querySelectorAll(".mf-bulk button")].map(
            (b) => b.textContent.trim(),
        );
        expect(bulkLabels).toContain("Change the analysis…");
        expect(bulkLabels).toContain("Validate");
        // grouping
        const select = el.querySelector(".mf-ctl-inline select");
        select.value = "folio";
        select.dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        expect(calls.some((c) => c.includes("group=folio"))).toBe(true);
        expect(el.querySelector("tr.mf-grp")).not.toBeNull();
        expect(el.querySelector("tr.mf-grp").textContent).toContain("Folio");
        // search debounce
        const search = el.querySelector(".mf-searchbox input");
        search.value = "abc";
        search.dispatchEvent(new Event("input", { bubbles: true }));
        await new Promise((r) => setTimeout(r, 400));
        await settle();
        expect(calls.some((c) => c.includes("q=abc"))).toBe(true);
        // validate codes: disabled until a family is chosen
        const validate = [...el.querySelectorAll(".mf-crow-acts button")].find(
            (b) => b.textContent.includes("Validate the codes"),
        );
        expect(validate.disabled).toBe(true);
        const sel = el.querySelector(".mf-code-select");
        sel.value = "fors";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        expect(validate.disabled).toBe(false);
        validate.click();
        await settle();
        const post = calls.findIndex(
            (c) => c.startsWith("POST") && c.endsWith("/decisions"),
        );
        expect(post).toBeGreaterThan(-1);
        el.querySelector(".mf-tab-decisions").click();
        el.querySelector(".mf-panel-decisions .mf-choice button").click();
        await settle();
        expect(calls.some((c) => c.endsWith("/decisions/undo"))).toBe(true);
    });
});

describe("review step: displays, preview and the per-analysis view", () => {
    let saved;
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        saved = structuredClone(ROWS);
    });
    afterEach(() => {
        ROWS.splice(0, ROWS.length, ...saved);
    });

    const press = (el, key) =>
        el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    const decisions = () =>
        bodies.filter((b) => Object.prototype.hasOwnProperty.call(b, "action"));
    const openMenu = async (el, index = 0) => {
        const button = el.querySelectorAll("tr.mf-row .mf-disp-btn")[index];
        button.focus();
        button.click();
        await settle();
        return button;
    };

    it("shows the display cell by kind", async () => {
        ROWS[1].display = { config_id: null, name: null, source: "none" };
        ROWS[2].display = {
            config_id: "c-xrf",
            name: "XRF energy",
            source: "converter",
        };
        ROWS[3].outcome = "raw_only";
        const { el } = await mount();
        const cells = [...el.querySelectorAll("tr.mf-row .mf-cell-display")];
        expect(cells[0].textContent).toContain("FORS reflectance");
        expect(cells[0].querySelector(".mf-disp-auto").textContent).toBe(
            "automatic",
        );
        expect(cells[1].querySelector(".mf-disp-none")).not.toBeNull();
        expect(cells[1].textContent).toContain("no display");
        expect(cells[2].querySelector(".mf-disp-why").textContent).toBe(
            "no calibration",
        );
        expect(cells[3].textContent).toContain("raw only");
        expect(cells[3].querySelector("button")).toBeNull();
    });

    it("opens the menu focused on its search, with the four groups and the fixed foot", async () => {
        ROWS[1].display = {
            config_id: "c-mine",
            name: "My lab display",
            source: "chosen",
        };
        const { el } = await mount();
        await openMenu(el, 0);
        const menu = el.querySelector(".mf-dmenu");
        const input = menu.querySelector("input");
        expect(menu.getAttribute("role")).toBe("dialog");
        expect(document.activeElement).toBe(input);
        expect(input.getAttribute("role")).toBe("combobox");
        expect(input.getAttribute("aria-expanded")).toBe("true");
        expect(input.getAttribute("aria-activedescendant")).toMatch(
            /mf-dmenu-opt-/,
        );
        const heads = [...menu.querySelectorAll(".mf-dm-group")].map((g) =>
            g.textContent.trim(),
        );
        expect(heads[0]).toBe("Default display of the technique");
        expect(heads[1]).toBe("Used in this import");
        expect(heads[2]).toMatch(/^Same family/);
        expect(heads[3]).toBe("Other displays (1)");
        expect(menu.querySelectorAll(".mf-dm-opt").length).toBe(3);
        const foot = [...menu.querySelectorAll(".mf-dm-foot button")].map((b) =>
            b.textContent.trim(),
        );
        expect(foot).toEqual([
            "Revert to the technique's default display",
            "Create a display…",
        ]);
    });

    it("applies the chosen display from the keyboard and closes", async () => {
        const { el } = await mount();
        const trigger = await openMenu(el, 1);
        const input = el.querySelector(".mf-dmenu input");
        press(input, "ArrowDown");
        press(input, "Enter");
        await settle();
        expect(decisions().at(-1)).toMatchObject({
            action: "apply_display",
            item_ids: ["r2"],
        });
        expect(decisions().at(-1).params.config_id).toBe("c-fors2");
        expect(el.querySelector(".mf-dmenu")).toBeNull();
        expect(trigger).toBeTruthy();
    });

    it("restores the technique's display from the foot", async () => {
        const { el } = await mount();
        await openMenu(el, 0);
        el.querySelectorAll(".mf-dm-foot button")[0].click();
        await settle();
        expect(decisions().at(-1)).toMatchObject({
            action: "apply_display",
            item_ids: ["r1"],
            params: { technique: true },
        });
    });

    it("closes on Escape and returns focus to the trigger", async () => {
        const { el } = await mount();
        const trigger = await openMenu(el, 0);
        press(el.querySelector(".mf-dmenu input"), "Escape");
        await settle();
        expect(el.querySelector(".mf-dmenu")).toBeNull();
        expect(document.activeElement).toBe(trigger);
    });

    it("offers to create a display from an empty search and applies the saved one", async () => {
        const { el } = await mount();
        await openMenu(el, 1);
        const input = el.querySelector(".mf-dmenu input");
        input.value = "zzz";
        input.dispatchEvent(new Event("input", { bubbles: true }));
        await settle();
        expect(el.querySelector(".mf-dm-empty").textContent).toContain(
            "No display for “zzz”",
        );
        press(input, "Enter");
        await settle();
        expect(el.querySelector(".mf-dmenu")).toBeNull();
        expect(el.querySelector(".mf-modal-side")).not.toBeNull();
        expect(hooked.importer.startNew).toBe(true);
        expect(hooked.importer.initialName).toBe("zzz");
        hooked.importer.showingList(false);
        hooked.importer.onConfigSaved({ configid: "new-1" });
        await settle();
        expect(hooked.invalidated).toEqual(["xy-renderer"]);
        expect(decisions().at(-1)).toMatchObject({
            action: "apply_display",
            item_ids: ["r2"],
            params: { config_id: "new-1" },
        });
        hooked.importer.showingList(true);
        await settle();
        expect(el.querySelector(".mf-modal-side")).toBeNull();
    });

    it("applies nothing when the importer reports a delete, and closes the panel on cancel", async () => {
        const { el } = await mount();
        await openMenu(el, 0);
        el.querySelectorAll(".mf-dm-foot button")[1].click();
        await settle();
        expect(el.querySelector(".mf-modal-side")).not.toBeNull();
        hooked.importer.showingList(false);
        const before = decisions().length;
        hooked.importer.onConfigSaved();
        await settle();
        expect(decisions().length).toBe(before);
        expect(el.querySelector(".mf-modal-side")).not.toBeNull();
        hooked.importer.showingList(true);
        await settle();
        expect(el.querySelector(".mf-modal-side")).toBeNull();
    });

    it("hosts the importer's alerts inside the panel, since a modal makes the page's inert", async () => {
        const { el, pageVm } = await mount();
        await openMenu(el, 0);
        el.querySelectorAll(".mf-dm-foot button")[1].click();
        await settle();
        const dialog = el.querySelector("dialog.mf-modal-side");
        expect(dialog.open).toBe(true);
        expect(dialog.querySelector(".mf-dialog-alert")).toBeNull();
        const confirmed = vi.fn();
        hooked.importer.alert(
            new FakeAlert(
                "ep-alert-red",
                "Delete?",
                "<b>x</b>",
                vi.fn(),
                confirmed,
            ),
        );
        await settle();
        const alert = dialog.querySelector(".mf-dialog-alert");
        expect(alert.className).toContain("ep-alert-red");
        expect(alert.textContent).toContain("Delete?");
        expect(alert.querySelector("b")).not.toBeNull();
        [...alert.querySelectorAll("button")]
            .find((b) => b.textContent.trim() === "Confirm")
            .click();
        expect(confirmed).toHaveBeenCalledOnce();
        expect(pageVm.alert).not.toHaveBeenCalled();
    });

    const boxesOf = (el) => [
        ...el.querySelectorAll("tr.mf-row input[type=checkbox]"),
    ];
    const clickBox = async (el, index, shiftKey = false) => {
        boxesOf(el)[index].dispatchEvent(
            new MouseEvent("click", {
                bubbles: true,
                cancelable: true,
                shiftKey,
            }),
        );
        await settle();
    };
    const ticked = (el) => boxesOf(el).map((box) => box.checked);

    it("Shift and a click tick every row up to the last one clicked", async () => {
        const { el } = await mount();
        await clickBox(el, 0);
        await clickBox(el, 2, true);
        expect(ticked(el).slice(0, 4)).toEqual([true, true, true, false]);
        await clickBox(el, 1, true);
        expect(ticked(el).slice(0, 4)).toEqual([true, false, false, false]);
    });

    it("a click without Shift ticks its row alone and starts a new range", async () => {
        const { el } = await mount();
        await clickBox(el, 0);
        await clickBox(el, 2);
        expect(ticked(el).slice(0, 3)).toEqual([true, false, true]);
        await clickBox(el, 3, true);
        expect(ticked(el)).toEqual([true, false, true, true]);
    });

    it("a change after a Shift click on the keyboard does not keep Shift", async () => {
        const { el } = await mount();
        await clickBox(el, 0);
        await clickBox(el, 1, true);
        const box = boxesOf(el)[3];
        box.checked = true;
        box.dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        expect(ticked(el)).toEqual([true, true, false, true]);
    });

    it("says the shortcut on the box of each row", async () => {
        const { el } = await mount();
        expect(boxesOf(el)[0].title).toContain("Shift + click");
    });

    it("opens the menu from the bulk bar for the selected rows", async () => {
        const { el } = await mount();
        const boxes = el.querySelectorAll("tr.mf-row input[type=checkbox]");
        for (const index of [0, 1]) {
            boxes[index].checked = true;
            boxes[index].dispatchEvent(new Event("change", { bubbles: true }));
        }
        await settle();
        const apply = [...el.querySelectorAll(".mf-bulk button")].find((b) =>
            b.textContent.includes("Apply a display"),
        );
        expect(apply.disabled).toBe(false);
        apply.click();
        await settle();
        expect(el.querySelector(".mf-dmenu-head").textContent).toBe(
            "Display of 2 files",
        );
    });

    it("requests the preview only on click, then draws the curve and the description", async () => {
        const { el } = await mount();
        expect(calls.some((c) => c.includes("/preview"))).toBe(false);
        const answered = window.fetch;
        let release;
        const gate = new Promise((resolve) => {
            release = resolve;
        });
        window.fetch = vi.fn(async (url, init) => {
            if (/\/preview$/.test(url)) await gate;
            return answered(url, init);
        });
        const eye = el.querySelectorAll("tr.mf-row .mf-eye")[0];
        eye.click();
        await tick();
        const loading = el.querySelector(".mf-pv-loading");
        expect(loading.textContent).toContain("Loading the preview…");
        expect(el.querySelector(".mf-pv-grid").style.display).toBe("none");
        release();
        await settle();
        expect(calls.filter((c) => c.includes("/preview")).length).toBe(1);
        expect(eye.getAttribute("aria-expanded")).toBe("true");
        const plot = hooked.plots.at(-1);
        expect(plot.traces()).toHaveLength(1);
        expect(plot.traces()[0].x).toEqual([400, 410, 420]);
        expect(plot.xAxisLabel()).toBe("Wavelength (nm)");
        expect(plot.yAxisLabel()).toBe("Reflectance");
        const detail = el.querySelector("tr.mf-detail");
        expect(detail.querySelector(".mf-pv-csv").textContent).toContain(
            "wavelength (nm),reflectance",
        );
        expect(detail.querySelector(".mf-pv-desc").textContent).toBe(
            "English description",
        );
        const tabs = detail.querySelectorAll(".mf-segctl button");
        expect([...tabs].map((tab) => tab.textContent.trim())).toEqual([
            "English",
            "French",
        ]);
        tabs[1].click();
        await settle();
        expect(detail.querySelector(".mf-pv-desc").textContent).toBe(
            "Description française",
        );
        expect(detail.textContent).toContain("Tube voltage");
        expect(detail.textContent).toContain("energy calibration");
        eye.click();
        await settle();
        expect(el.querySelector("tr.mf-detail")).toBeNull();
    });

    it("closes the preview from its own button and returns to the eye", async () => {
        const { el } = await mount();
        const eye = el.querySelectorAll("tr.mf-row .mf-eye")[0];
        eye.click();
        await settle();
        expect(eye.querySelector("i").className).toContain("fa-eye-slash");
        const head = el.querySelector("tr.mf-detail .mf-pv-head");
        expect(head.querySelector("strong").textContent).toBe(
            el.querySelector("tr.mf-row").textContent.match(/\w+\.\w+/)[0],
        );
        head.querySelector(".mf-pv-close").click();
        await settle();
        expect(el.querySelector("tr.mf-detail")).toBeNull();
        expect(eye.getAttribute("aria-expanded")).toBe("false");
        expect(document.activeElement).toBe(eye);
    });

    it("closes an open preview before the picker of an analysis opens", async () => {
        const { el } = await mount();
        el.querySelectorAll("tr.mf-row .mf-eye")[0].click();
        await settle();
        expect(el.querySelector("tr.mf-detail")).not.toBeNull();
        el.querySelector(".mf-ana-btn").click();
        await settle();
        expect(el.querySelector("dialog.mf-modal")).not.toBeNull();
        expect(el.querySelector("tr.mf-detail")).toBeNull();
    });

    it("changes the display from the preview and reloads it", async () => {
        const { el } = await mount();
        el.querySelectorAll("tr.mf-row .mf-eye")[0].click();
        await settle();
        el.querySelector(".mf-pv-pick").click();
        await settle();
        el.querySelectorAll(".mf-dm-foot button")[0].click();
        await settle();
        expect(decisions().at(-1)).toMatchObject({
            action: "apply_display",
            params: { technique: true },
        });
        expect(calls.filter((c) => c.includes("/preview")).length).toBe(2);
    });

    it("lists the analyses with their files, the chips by decision and the badges", async () => {
        const { el } = await mount();
        [...el.querySelectorAll(".mf-segctl button")]
            .find((b) => b.textContent.includes("By analysis"))
            .click();
        await settle();
        const rows = el.querySelectorAll(".mf-alist tbody tr");
        expect(rows.length).toBe(2);
        expect(rows[0].textContent).toContain("old.asd");
        const chips = rows[0].querySelectorAll("button.mf-fchip");
        expect(chips[0].className).toContain("mf-fchip-ready");
        expect(chips[1].className).toContain("mf-fchip-decide");
        expect(rows[0].querySelector(".mf-after-ok").textContent).toBe(
            "complete",
        );
        expect(rows[1].className).toContain("mf-alist-dim");
        expect(rows[1].textContent).toContain("You cannot edit this analysis.");
        expect(el.querySelector(".mf-alist-count").textContent).toBe(
            "2 of 5 analyses",
        );
    });

    it("filters the analyses and opens the picker from an incoming file", async () => {
        const { el } = await mount();
        [...el.querySelectorAll(".mf-segctl button")]
            .find((b) => b.textContent.includes("By analysis"))
            .click();
        await settle();
        const filters = [...el.querySelectorAll(".mf-by-analysis .mf-chip")];
        expect(
            filters.map((b) => b.textContent.replace(/\s+/g, " ").trim()),
        ).toEqual([
            "All 2",
            "Receive a file 1",
            "Several files 1",
            "Still without a file 1",
        ]);
        filters[3].click();
        await settle();
        const rows = el.querySelectorAll(".mf-alist tbody tr");
        expect(rows.length).toBe(1);
        expect(rows[0].textContent).toContain("Analysis 2");
        filters[0].click();
        await settle();
        el.querySelector("button.mf-fchip").click();
        await settle();
        expect(el.querySelector(".mf-modal")).not.toBeNull();
    });
    it("the picker of an incoming file gives the focus back to the chip that opened it", async () => {
        const { el } = await mount();
        [...el.querySelectorAll(".mf-segctl button")]
            .find((b) => b.textContent.includes("By analysis"))
            .click();
        await settle();
        const chip = el.querySelector("button.mf-fchip");
        chip.focus();
        const elsewhere = document.createElement("input");
        document.body.appendChild(elsewhere);
        chip.click();
        elsewhere.focus();
        await settle();
        const dialog = el.querySelector("dialog.mf-modal");
        expect(dialog).not.toBeNull();
        dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
        await settle();
        expect(document.activeElement).toBe(chip);
    });
});

describe("review step shares the run store", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    const sharedStore = () =>
        runStores(createApi({ transactionReverseUrl: (id) => "/tx/" + id }));

    it("entering the step reads the run, the codes, the causes, the analyses, the decisions, the table and the pending items once each", async () => {
        await mount();
        const base = "/api/measurement-files";
        expect([...calls].sort()).toEqual(
            [
                `GET ${base}/runs/r1`,
                `GET ${base}/codes`,
                `GET ${base}/runs/r1/causes`,
                `GET ${base}/runs/r1/analyses`,
                `GET ${base}/runs/r1/decisions`,
                `GET ${base}/runs/r1/items?page=1`,
                `GET ${base}/runs/r1/items?decision=pending&page=1`,
            ].sort(),
        );
    });

    it("save reads no items page", async () => {
        const { form } = await mount();
        calls.length = 0;
        await form.save();
        expect(calls.filter((c) => /\/items\?/.test(c))).toEqual([]);
        expect(calls).toEqual(["GET /api/measurement-files/runs/r1"]);
        expect(form.savedData()).toMatchObject({ last_id: null });
    });

    it("save after a decision keeps the last action the decision answered", async () => {
        const { el, form } = await mount();
        await ko.dataFor(el.querySelector(".mf-review")).setAsideAll();
        await settle();
        calls.length = 0;
        await form.save();
        expect(calls.filter((c) => /\/items\?/.test(c))).toEqual([]);
        expect(form.savedData()).toMatchObject({ journal: 1 });
    });

    it("a remount after a save asks nothing the store holds", async () => {
        const runStore = sharedStore();
        const mounted = await mount({ rebuildable: true, runStore });
        calls.length = 0;
        mounted.show(false);
        const saving = mounted.form.save();
        mounted.show(true);
        await saving;
        await settle();
        expect(calls).toEqual(["GET /api/measurement-files/runs/r1"]);
    });

    it("a second visit to the step asks nothing the store holds", async () => {
        const runStore = sharedStore();
        const first = await mount({ runStore });
        ko.removeNode(first.el);
        const seen = window.fetch;
        calls.length = 0;
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        const el = document.createElement("div");
        el.innerHTML =
            '<mf-review-step params="form: form, runStore: runStore"></mf-review-step>';
        document.body.appendChild(el);
        ko.applyBindings({ form: first.form, runStore }, el);
        await settle();
        expect(window.fetch).toBe(seen);
        expect(calls).toEqual([]);
    });

    it("codes are asked once per run and again after a dictionary change", async () => {
        const runStore = sharedStore();
        const first = await mount({ runStore });
        const codeCalls = () => calls.filter((c) => /\/codes$/.test(c));
        expect(codeCalls()).toHaveLength(1);
        ko.removeNode(first.el);
        const el = document.createElement("div");
        el.innerHTML =
            '<mf-review-step params="form: form, runStore: runStore"></mf-review-step>';
        document.body.appendChild(el);
        ko.applyBindings({ form: first.form, runStore }, el);
        await settle();
        expect(codeCalls()).toHaveLength(1);
        el.querySelector(".mf-dict-link").click();
        await settle();
        expect(codeCalls()).toHaveLength(1);
        [...el.querySelectorAll(".mf-modal .mf-linkbtn")]
            .find((b) => b.textContent.trim() === "Delete")
            .click();
        await settle();
        expect(calls.some((c) => c.startsWith("DELETE "))).toBe(true);
        expect(codeCalls()).toHaveLength(2);
    });
});

describe("review step shows the read and what was recognised", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        runAnswer = null;
    });
    afterEach(() => {
        runAnswer = null;
    });

    const toggle = (el) => el.querySelector(".mf-recognised .mf-fold");
    const itemCalls = () => calls.filter((c) => /\/items\?page=1$/.test(c));

    it("while the run is read the step shows the progress and the last file read", async () => {
        runAnswer = {
            state: "preparing",
            counts: { total: 10, prepared: 3, failed: 1 },
            recent: [{ name: "x.asd" }],
            summary: {},
            ready_to_write: false,
        };
        const { el } = await mount();
        expect(el.querySelector(".mf-reading strong").textContent).toBe(
            "Reading: 4 / 10 files",
        );
        const bar = el.querySelector('.mf-reading [role="progressbar"]');
        expect(bar.getAttribute("aria-valuenow")).toBe("40");
        expect(bar.style.width).toBe("40%");
        expect(el.querySelector(".mf-last-read").textContent).toBe(
            "Last read: x.asd",
        );
        expect(el.querySelector(".mf-reading").textContent).toContain(
            "Reading continues on the server if you leave the page.",
        );
        expect(el.textContent).not.toContain("is not ready");
        expect(el.querySelector(".mf-recognised")).toBeNull();
    });

    it("a run still collecting right after the footer save is polled until it is read", async () => {
        vi.useFakeTimers();
        try {
            runAnswer = { state: "collecting", counts: {}, summary: {} };
            const { el } = await mount();
            const note = () => el.querySelectorAll(".mf-note")[2];
            expect(note().style.display).not.toBe("none");
            expect(note().textContent.trim()).not.toBe("");
            expect(el.querySelector(".mf-recognised")).toBeNull();
            runAnswer = null;
            await vi.advanceTimersByTimeAsync(2200);
            await settle();
            expect(note().style.display).toBe("none");
            expect(el.querySelector(".mf-recognised")).not.toBeNull();
        } finally {
            vi.useRealTimers();
        }
    });

    it("the recognised section starts folded and opens without a new request", async () => {
        const { el } = await mount();
        expect(toggle(el).getAttribute("aria-expanded")).toBe("false");
        expect(el.querySelector(".mf-recognised .mf-tech-table")).toBeNull();
        expect(itemCalls()).toHaveLength(1);
        toggle(el).click();
        await settle();
        expect(itemCalls()).toHaveLength(1);
        expect(toggle(el).getAttribute("aria-expanded")).toBe("true");
        expect(
            el.querySelector(`#${toggle(el).getAttribute("aria-controls")}`),
        ).not.toBeNull();
        expect(
            el.querySelectorAll(".mf-recognised .mf-tech-table"),
        ).toHaveLength(1);
        expect(el.querySelector(".mf-recognised").textContent).toContain(
            "ASD (FieldSpec)",
        );
    });

    it("the recognised table is built once per run", async () => {
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const first = await mount({ runStore });
        toggle(first.el).click();
        await settle();
        expect(itemCalls()).toHaveLength(1);
        ko.removeNode(first.el);
        const el = document.createElement("div");
        el.innerHTML =
            '<mf-review-step params="form: form, runStore: runStore"></mf-review-step>';
        document.body.appendChild(el);
        ko.applyBindings({ form: first.form, runStore }, el);
        await settle();
        toggle(el).click();
        await settle();
        expect(itemCalls()).toHaveLength(1);
        expect(
            el.querySelector(".mf-recognised .mf-tech-table"),
        ).not.toBeNull();
    });
});

describe("review step creates the missing analysis in Arches' panel", () => {
    const OFFER = { graph_id: "g-analysis", name: "Analysis" };
    const MADE = {
        id: "new1",
        name: "Analysis made here",
        technique: { preset: null, label: "" },
        folios: [],
        already: 0,
        receives: 0,
        proposed: false,
        same_format: false,
        editable: true,
        files: [],
        incoming: [],
        after: "without_file",
    };

    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        createOffer = OFFER;
        projectScoped = false;
        madeAnalyses = [];
        window.HTMLElement.prototype.scrollIntoView = vi.fn();
    });
    afterEach(() => {
        createOffer = null;
        projectScoped = false;
        madeAnalyses = [];
        delete window.HTMLElement.prototype.scrollIntoView;
    });

    const causeButton = (el, label) =>
        [...el.querySelectorAll(".mf-crow-acts button")].find(
            (b) => b.textContent.includes(label) && b.style.display !== "none",
        );
    const items = (el) => [...el.querySelectorAll(".mf-pk-list .mf-pk-item")];
    const panel = (el) =>
        el.querySelector(".create-resource-instance-card-component");
    const openFromRow = async (el) => {
        const trigger = el.querySelector(".mf-ana-btn");
        trigger.focus();
        trigger.click();
        await settle();
        return trigger;
    };
    const finish = async (resourceid) => {
        if (resourceid) hooked.creator.resourceid(resourceid);
        hooked.creator.complete(true);
        await settle();
    };

    it("lists « Create a new analysis… » last in the picker and opens the panel for the model", async () => {
        const { el } = await mount();
        await openFromRow(el);
        const all = items(el);
        const last = all[all.length - 1];
        expect(last.textContent.trim()).toBe("Create a new analysis…");
        last.click();
        await settle();
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
        expect(hooked.creator.graphid).toBe("g-analysis");
        expect(hooked.creator.graphName).toBe("Analysis");
        expect(hooked.creator.resourceid()).toBeUndefined();
        expect(panel(el).style.transform).toBe("translate(0,0)");
        expect(panel(el).querySelector(".stub-creator")).not.toBeNull();
    });

    it("shows no creation entry and no panel content when the server offers none", async () => {
        createOffer = null;
        const { el } = await mount();
        await openFromRow(el);
        expect(
            items(el).some((item) => item.textContent.includes("Create a new")),
        ).toBe(false);
        expect(causeButton(el, "Create an analysis")).toBeUndefined();
        expect(hooked.creator).toBeNull();
    });

    it("offers « Create an analysis… » on the no_analysis cause and opens the panel", async () => {
        const { el } = await mount();
        const button = causeButton(el, "Create an analysis");
        expect(button).toBeDefined();
        expect(causeButton(el, "Choose an analysis")).toBeDefined();
        button.click();
        await settle();
        expect(hooked.creator.graphid).toBe("g-analysis");
        expect(panel(el).style.transform).toBe("translate(0,0)");
    });

    it("closes the panel without a resource, changes nothing and focuses what opened it", async () => {
        const { el } = await mount();
        const trigger = await openFromRow(el);
        items(el).pop().click();
        await settle();
        trigger.blur();
        const before = calls.length;
        await finish(null);
        expect(panel(el).style.transform).toBe("translate(100%,0)");
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
        expect(calls.length).toBe(before);
        expect(document.activeElement).toBe(trigger);
    });

    it("reopens the picker for the same file with the new analysis selected, ready to attach", async () => {
        const { el } = await mount();
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        madeAnalyses = [MADE];
        await finish("new1");
        expect(calls).toContain(
            "GET /api/measurement-files/runs/r1/analyses?refresh=new1",
        );
        const dialog = el.querySelector("dialog.mf-modal");
        expect(dialog).not.toBeNull();
        expect(dialog.textContent).toContain(
            "Choose an analysis for this file",
        );
        expect(dialog.textContent).toContain("r1.asd");
        const chosen = dialog.querySelector(".mf-pk-item.mf-pk-on");
        expect(chosen.textContent).toContain("Analysis made here");
        expect(
            dialog.querySelector(".modal-footer .btn-primary").disabled,
        ).toBe(false);
        expect(window.HTMLElement.prototype.scrollIntoView).toHaveBeenCalled();
        expect(
            [...dialog.querySelectorAll(".mf-chip")].every(
                (chip) => chip.getAttribute("aria-pressed") === "false",
            ),
        ).toBe(true);
        expect(dialog.querySelector(".mf-pk-note").style.display).toBe("none");
        expect(dialog.querySelector(".mf-pk-unlinked").style.display).toBe(
            "none",
        );
    });

    it("is a dialog only while it is open", async () => {
        const { el } = await mount();
        expect(panel(el).getAttribute("role")).toBeNull();
        expect(panel(el).getAttribute("aria-hidden")).toBe("true");
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        expect(panel(el).getAttribute("role")).toBe("dialog");
        expect(panel(el).getAttribute("aria-hidden")).toBeNull();
        await finish();
        expect(panel(el).getAttribute("role")).toBeNull();
    });

    it("shows the picker's error after a failed refresh once, then it goes at the next successful load", async () => {
        const { el } = await mount();
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        const working = window.fetch;
        let failing = true;
        window.fetch = vi.fn(async (url, init) => {
            if (failing && /analyses\?refresh=/.test(url)) {
                failing = false;
                return {
                    ok: false,
                    status: 500,
                    text: async () => JSON.stringify({ error: "boom" }),
                };
            }
            return working(url, init);
        });
        await finish("new1");
        const dialog = el.querySelector("dialog.mf-modal");
        const note = dialog.querySelector(".mf-pk-note");
        expect(note.style.display).not.toBe("none");
        const search = dialog.querySelector(
            "input[type=search], input.form-control",
        );
        search.value = "x";
        search.dispatchEvent(new Event("input", { bubbles: true }));
        await new Promise((r) => setTimeout(r, 400));
        await settle();
        expect(note.style.display).toBe("none");
    });

    it("gives the focus to the panel when it opens", async () => {
        const { el } = await mount();
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        expect(document.activeElement).toBe(panel(el));
    });

    it("closes on Escape as its own close button does, and focuses what opened it", async () => {
        const { el } = await mount();
        const trigger = await openFromRow(el);
        items(el).pop().click();
        await settle();
        panel(el).dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
        );
        await settle();
        expect(panel(el).style.transform).toBe("translate(100%,0)");
        expect(document.activeElement).toBe(trigger);
    });

    it("reopens the picker on the same file with the error when the refresh after creation fails", async () => {
        const { el } = await mount();
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        const working = window.fetch;
        window.fetch = vi.fn(async (url, init) => {
            if (/analyses\?refresh=/.test(url)) {
                return {
                    ok: false,
                    status: 500,
                    text: async () => JSON.stringify({ error: "boom" }),
                };
            }
            return working(url, init);
        });
        await finish("new1");
        const dialog = el.querySelector("dialog.mf-modal");
        expect(dialog).not.toBeNull();
        expect(dialog.textContent).toContain("r1.asd");
        expect(dialog.querySelector(".mf-pk-note").style.display).not.toBe(
            "none",
        );
        expect(dialog.querySelector(".mf-pk-note").textContent).not.toBe("");
    });

    it("attaches the new analysis to the same file", async () => {
        const { el } = await mount();
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        madeAnalyses = [MADE];
        await finish("new1");
        bodies.length = 0;
        el.querySelector("dialog .modal-footer .btn-primary").click();
        await settle();
        expect(bodies[0]).toMatchObject({
            action: "assign",
            item_ids: ["r1"],
            params: { analysis_id: "new1" },
        });
    });

    it("drops the review caches and reads the analyses again", async () => {
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const drop = vi.spyOn(runStore("r1"), "drop");
        const { el } = await mount({ runStore });
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        madeAnalyses = [MADE];
        await finish("new1");
        expect(drop).toHaveBeenCalledWith("review:");
        expect(
            calls.filter((c) => /analyses\?refresh=new1$/.test(c)),
        ).toHaveLength(1);
    });

    it("says the analysis is not linked yet when the list lacks it, and reopens the panel on it", async () => {
        const { el } = await mount();
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        await finish("new1");
        const dialog = el.querySelector("dialog.mf-modal");
        const note = dialog.querySelector(".mf-pk-unlinked");
        expect(note.style.display).not.toBe("none");
        expect(note.textContent).toContain(
            "This analysis is not linked to this document yet. Open it again and fill in what it observes.",
        );
        expect(dialog.querySelector(".mf-pk-on")).toBeNull();
        [...note.querySelectorAll("button")]
            .find((b) => b.textContent.includes("Open it again"))
            .click();
        await settle();
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
        expect(hooked.creator.resourceid()).toBe("new1");
        expect(panel(el).style.transform).toBe("translate(0,0)");
    });

    it("names the project in the note when the batch has one", async () => {
        projectScoped = true;
        const { el } = await mount();
        await openFromRow(el);
        items(el).pop().click();
        await settle();
        await finish("new1");
        expect(
            el.querySelector("dialog .mf-pk-unlinked").textContent,
        ).toContain(
            "This analysis is not linked to this document and project yet. Open it again and fill in what it observes and its project.",
        );
    });

    it("gives the focus back to the opener of the picker when the panel closes", async () => {
        const { el } = await mount();
        const button = causeButton(el, "Create an analysis");
        button.focus();
        button.click();
        await settle();
        button.blur();
        await finish(null);
        expect(document.activeElement).toBe(button);
    });
});

describe("review step: the side panel and the decisions", () => {
    const entry = (id, over = {}) => ({
        id,
        action: "set_aside",
        items: 2,
        codes: 0,
        names: ["a.mca", "b.mca"],
        analysis: null,
        created_at: "",
        ...over,
    });
    const seed = (count, over = {}) => {
        const list = Array.from({ length: count }, (_, i) =>
            entry(count - i, over),
        );
        return {
            id: list[0].id,
            action: "set_aside",
            items: 2,
            codes: 0,
            journal: count,
            created_at: "",
            list,
        };
    };
    const noCauses = () => {
        causesAnswer = [];
        runAnswer = {
            state: "review",
            counts: { total: 4, prepared: 4 },
            summary: {
                review: { ready: 4, to_decide: 0, no_analysis: 0, aside: 0 },
            },
            ready_to_write: true,
            recent: [],
        };
    };
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        causesAnswer = null;
        runAnswer = null;
    });

    const withList = async (count, over) => {
        const seeded = seed(count, over);
        return mount({ lastAction: seeded, decisions: seeded.list });
    };
    const vmOf = (el) => ko.dataFor(el.querySelector(".mf-review"));
    const rail = (el) => el.querySelector(".mf-causes-rail");
    const panel = (el) => el.querySelector(".mf-causes");
    const lines = (el) => [
        ...el.querySelectorAll(".mf-panel-decisions .mf-choice"),
    ];
    const showDecisions = async (el) => {
        if (rail(el)) el.querySelector(".mf-rail-decisions").click();
        else el.querySelector(".mf-tab-decisions").click();
        await settle();
    };
    const key = (target, name) =>
        target.dispatchEvent(
            new KeyboardEvent("keydown", { key: name, bubbles: true }),
        );

    it("opens on « To settle » while causes wait, as two real tabs", async () => {
        const { el } = await withList(2);
        expect(panel(el)).not.toBeNull();
        expect(rail(el)).toBeNull();
        const list = el.querySelector("[role=tablist]");
        const tabs = [...list.querySelectorAll("[role=tab]")];
        expect(tabs.map((t) => t.textContent.trim())).toEqual([
            "To resolve (3)",
            "Decisions (2)",
        ]);
        expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual([
            "true",
            "false",
        ]);
        expect(tabs.map((t) => t.tabIndex)).toEqual([0, -1]);
        for (const tab of tabs) {
            const target = el.querySelector(
                `#${tab.getAttribute("aria-controls")}`,
            );
            expect(target.getAttribute("role")).toBe("tabpanel");
            expect(target.getAttribute("aria-labelledby")).toBe(tab.id);
        }
        expect(el.querySelector(".mf-panel-settle").style.display).not.toBe(
            "none",
        );
        expect(el.querySelector(".mf-panel-decisions").style.display).toBe(
            "none",
        );
    });

    it("moves between the tabs with the arrow keys, Home and End, one tab stop", async () => {
        const { el } = await withList(2);
        const [settle1, decisions] = el.querySelectorAll("[role=tab]");
        key(settle1, "ArrowRight");
        expect(decisions.getAttribute("aria-selected")).toBe("true");
        expect(document.activeElement).toBe(decisions);
        expect([settle1.tabIndex, decisions.tabIndex]).toEqual([-1, 0]);
        expect(el.querySelector(".mf-panel-decisions").style.display).not.toBe(
            "none",
        );
        key(decisions, "ArrowRight");
        expect(settle1.getAttribute("aria-selected")).toBe("true");
        key(settle1, "End");
        expect(decisions.getAttribute("aria-selected")).toBe("true");
        key(decisions, "Home");
        expect(settle1.getAttribute("aria-selected")).toBe("true");
        key(settle1, "ArrowLeft");
        expect(decisions.getAttribute("aria-selected")).toBe("true");
    });

    it("collapses to a rail, focus on the button that replaces it, and reopens on the tab chosen", async () => {
        const { el } = await withList(2);
        const collapse = el.querySelector(".mf-collapse");
        expect(collapse.getAttribute("aria-label")).toBe("Reduce this panel");
        collapse.click();
        await settle();
        expect(panel(el)).toBeNull();
        expect(rail(el)).not.toBeNull();
        expect(
            el.querySelector(".mf-review").classList.contains("is-collapsed"),
        ).toBe(true);
        const buttons = [...rail(el).querySelectorAll("button")];
        expect(buttons.map((b) => b.getAttribute("aria-label"))).toEqual([
            "To resolve: 3",
            "Decisions: 2",
            "Code dictionary (2)",
        ]);
        expect(document.activeElement).toBe(
            el.querySelector(".mf-rail-settle"),
        );
        expect(
            el.querySelector(".mf-rail-settle").classList.contains("is-warn"),
        ).toBe(true);
        el.querySelector(".mf-rail-decisions").click();
        await settle();
        expect(rail(el)).toBeNull();
        const tab = el.querySelector(".mf-tab-decisions");
        expect(tab.getAttribute("aria-selected")).toBe("true");
        expect(document.activeElement).toBe(tab);
    });

    it("keeps the rail neutral when nothing waits, the dictionary one click away", async () => {
        noCauses();
        const { el } = await withList(2);
        expect(rail(el)).not.toBeNull();
        expect(
            el.querySelector(".mf-rail-settle").classList.contains("is-warn"),
        ).toBe(false);
        expect(
            el.querySelector(".mf-rail-settle").getAttribute("aria-label"),
        ).toBe("To resolve: 0");
        el.querySelector(".mf-rail-dict").click();
        await settle();
        expect(vmOf(el).dictionary()).toBe(true);
    });

    it("collapses by itself when the last cause is settled, unless the person chose", async () => {
        const { el } = await withList(1);
        expect(panel(el)).not.toBeNull();
        causesAnswer = [];
        await vmOf(el).setAsideAll();
        await settle();
        expect(rail(el)).not.toBeNull();
        expect(panel(el)).toBeNull();
    });

    it("keeps the person's own choice through the next actions", async () => {
        const { el } = await withList(2);
        el.querySelector(".mf-collapse").click();
        await settle();
        await vmOf(el).setAsideAll();
        await settle();
        expect(rail(el)).not.toBeNull();
        causesAnswer = [];
        el.querySelector(".mf-rail-decisions").click();
        await settle();
        await vmOf(el).undoLast();
        await settle();
        expect(panel(el)).not.toBeNull();
    });

    it("shows neither panel nor rail with nothing to settle and no decision, the dictionary in the tools line", async () => {
        noCauses();
        const { el } = await mount();
        expect(panel(el)).toBeNull();
        expect(rail(el)).toBeNull();
        expect(
            el.querySelector(".mf-tools .mf-done .mf-dict-link"),
        ).not.toBeNull();
    });

    it("keeps the dictionary and « set everything aside » in the foot of the first tab", async () => {
        const { el } = await withList(1);
        const foot = el.querySelector(".mf-panel-settle .mf-causes-foot");
        expect(foot.querySelector(".mf-dict-link")).not.toBeNull();
        expect(foot.querySelectorAll("button").length).toBe(2);
        expect(
            el.querySelector(".mf-panel-decisions .mf-dict-link"),
        ).toBeNull();
    });

    it("words the Remove button after its decision and removes the newest at once", async () => {
        noCauses();
        const { el, pageVm } = await withList(3);
        await showDecisions(el);
        const button = lines(el)[0].querySelector("button");
        expect(button.textContent.trim()).toBe("Remove");
        expect(button.getAttribute("aria-label")).toBe(
            "Remove this decision: Excluded · 2 files",
        );
        expect(el.textContent).not.toContain("Cancel");
        expect(el.textContent).not.toContain("Back to before");
        bodies.length = 0;
        button.click();
        await settle();
        expect(pageVm.alert).not.toHaveBeenCalled();
        expect(bodies.at(-1)).toEqual({ decision: 3, last: 3 });
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "Decision removed: Excluded · 2 files",
        );
    });

    it("says how many later decisions no longer applied", async () => {
        noCauses();
        const { el } = await withList(3);
        await showDecisions(el);
        droppedAnswer = 2;
        lines(el)[2].querySelector("button").click();
        await settle();
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "Decision removed: Excluded · 2 files · 2 later decisions no longer applied and were removed",
        );
    });

    it("removes any decision at once, without asking", async () => {
        noCauses();
        const { el, pageVm } = await withList(3);
        await showDecisions(el);
        bodies.length = 0;
        lines(el)[2].querySelector("button").click();
        await settle();
        expect(pageVm.alert).not.toHaveBeenCalled();
        expect(bodies.at(-1)).toEqual({ decision: 1, last: 3 });
        expect(lines(el)).toHaveLength(2);
    });

    it("sends the toast's Remove as the removal of the decision it describes, never a bodyless undo", async () => {
        const { el } = await mount();
        await vmOf(el).setAsideAll();
        await settle();
        bodies.length = 0;
        await vmOf(el).undoLast();
        await settle();
        expect(bodies.at(-1)).toEqual({ decision: 11, last: 11 });
    });

    it("closes the toast when the journal moved on elsewhere and never touches the other decision", async () => {
        const { el } = await mount();
        const vm = vmOf(el);
        await vm.setAsideAll();
        await settle();
        decisionList.unshift(entry(99));
        const working = window.fetch;
        window.fetch = vi.fn(async (url, init) => {
            if (/decisions\/undo$/.test(url)) {
                bodies.push(JSON.parse(init.body));
                return {
                    ok: false,
                    status: 409,
                    text: async () =>
                        JSON.stringify({
                            error: "journal_changed",
                            message: "These decisions changed elsewhere.",
                        }),
                };
            }
            return working(url, init);
        });
        bodies.length = 0;
        await vm.undoLast();
        await settle();
        expect(bodies).toEqual([{ decision: 11, last: 11 }]);
        expect(el.querySelector(".mf-toast")).toBeNull();
        await vm.undoLast();
        await settle();
        expect(bodies).toHaveLength(1);
    });

    it("says how many files need a new decision", async () => {
        noCauses();
        const { el } = await withList(2);
        await showDecisions(el);
        askedAnswer = 2;
        lines(el)[1].querySelector("button").click();
        await settle();
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "2 files need a new decision",
        );
    });

    it("offers « Remove all the decisions » from two decisions on, always confirmed", async () => {
        noCauses();
        const one = await withList(1);
        await showDecisions(one.el);
        expect(one.el.querySelector(".mf-remove-all")).toBeNull();
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        const { el, pageVm } = await withList(3);
        await showDecisions(el);
        const all = el.querySelector(".mf-panel-decisions .mf-remove-all");
        expect(all.textContent.trim()).toBe("Remove all the decisions");
        bodies.length = 0;
        all.click();
        await settle();
        const alert = pageVm.alert.mock.calls[0][0];
        expect(alert.text).toBe(
            "Remove the 3 decisions? The files go back to what was proposed after reading.",
        );
        alert.cancel();
        await settle();
        expect(bodies).toEqual([]);
        all.click();
        await settle();
        pageVm.alert.mock.calls[1][0].ok();
        await settle();
        expect(bodies.at(-1)).toEqual({ all: true, last: 3 });
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "3 decisions removed",
        );
        expect(panel(el)).toBeNull();
        expect(rail(el)).toBeNull();
    });

    it("shows five lines and the others on request, names ellipsised with a title", async () => {
        noCauses();
        const { el } = await withList(7, {
            items: 5,
            names: ["a-long-name.mca", "b.mca", "c.mca"],
            analysis: "X 7",
            action: "assign",
        });
        await showDecisions(el);
        expect(lines(el)).toHaveLength(5);
        const more = el.querySelector(".mf-choices-more");
        expect(more.textContent).toBe("Show the 2 others");
        expect(lines(el)[0].textContent).toContain("→ analysis X 7");
        expect(lines(el)[0].textContent).toContain("and 2 others");
        expect(
            lines(el)[0]
                .querySelector(".mf-choice-names")
                .getAttribute("title"),
        ).toBe("a-long-name.mca, b.mca, c.mca");
        more.click();
        expect(lines(el)).toHaveLength(7);
        expect(el.querySelector(".mf-choices-more")).toBeNull();
    });

    it("disables the buttons while busy", async () => {
        noCauses();
        const { el } = await withList(2);
        await showDecisions(el);
        vmOf(el).busy(true);
        expect(lines(el)[0].querySelector("button").disabled).toBe(true);
        expect(el.querySelector(".mf-remove-all").disabled).toBe(true);
    });

    it("keeps the previous list and says it could not be refreshed", async () => {
        noCauses();
        const { el } = await withList(3);
        await showDecisions(el);
        decisionsFail = true;
        lines(el)[0].querySelector("button").click();
        await settle();
        expect(lines(el)).toHaveLength(3);
        const note = el.querySelector(".mf-panel-decisions .mf-panel-stale");
        expect(note.style.display).not.toBe("none");
        expect(note.textContent).toBe("The list could not be refreshed.");
        expect(
            el.querySelector(".mf-panel-decisions .mf-panel-empty").style
                .display,
        ).toBe("none");
        expect(el.querySelector(".mf-alert").style.display).toBe("none");
        decisionsFail = false;
        lines(el)[0].querySelector("button").click();
        await settle();
        expect(note.style.display).toBe("none");
        expect(lines(el)).toHaveLength(1);
    });

    it("does not say « No decision yet » when the list was never read", async () => {
        const { el } = await mount({ decisionsDown: true });
        el.querySelector(".mf-tab-decisions").click();
        expect(
            el.querySelector(".mf-panel-decisions .mf-panel-empty").style
                .display,
        ).toBe("none");
        expect(
            el.querySelector(".mf-panel-decisions .mf-panel-stale").style
                .display,
        ).not.toBe("none");
    });

    it("names the tab list and tells the state of the buttons that open and close the panel", async () => {
        const { el } = await withList(2);
        expect(
            el.querySelector("[role=tablist]").getAttribute("aria-label"),
        ).toBe("Points to resolve and decisions");
        const collapse = el.querySelector(".mf-collapse");
        expect(collapse.getAttribute("aria-expanded")).toBe("true");
        collapse.click();
        await settle();
        for (const button of el.querySelectorAll(
            ".mf-rail-settle, .mf-rail-decisions",
        )) {
            expect(button.getAttribute("aria-expanded")).toBe("false");
        }
    });

    it("moves the focus to the rail button of the tab shown when the last cause is settled", async () => {
        const { el } = await withList(1);
        el.querySelector(".mf-crow-acts button").focus();
        causesAnswer = [];
        await vmOf(el).setAsideAll();
        await settle();
        expect(rail(el)).not.toBeNull();
        expect(document.activeElement).toBe(
            el.querySelector(".mf-rail-decisions"),
        );
    });

    it("keeps the focus on the tab shown, not on the decisions, when a removal drops it", async () => {
        const { el } = await withList(1);
        await vmOf(el).setAsideAll();
        await settle();
        document.activeElement.blur();
        await vmOf(el).undoLast();
        await settle();
        expect(document.activeElement).toBe(el.querySelector(".mf-tab-settle"));
    });

    it("refreshes the list, the rows and the causes when the journal changed elsewhere", async () => {
        noCauses();
        const { el } = await withList(3);
        await showDecisions(el);
        const working = window.fetch;
        window.fetch = vi.fn(async (url, init) => {
            if (/decisions\/undo$/.test(url)) {
                decisionList.shift();
                return {
                    ok: false,
                    status: 409,
                    text: async () =>
                        JSON.stringify({
                            error: "journal_changed",
                            message: "These decisions changed elsewhere.",
                        }),
                };
            }
            return working(url, init);
        });
        calls.length = 0;
        lines(el)[0].querySelector("button").click();
        await settle();
        expect(el.textContent).toContain("These decisions changed elsewhere.");
        expect(calls.some((c) => /GET .*\/decisions$/.test(c))).toBe(true);
        expect(calls.some((c) => /\/items\?/.test(c))).toBe(true);
        expect(calls.some((c) => /\/causes$/.test(c))).toBe(true);
        expect(lines(el)).toHaveLength(2);
    });

    it("keeps the panel and the tabs while causes wait even if the decisions cannot be read", async () => {
        const { el } = await mount({ decisionsDown: true });
        expect(panel(el)).not.toBeNull();
        expect(
            [...el.querySelectorAll("[role=tab]")].map((t) =>
                t.textContent.trim(),
            ),
        ).toEqual(["To resolve (3)", "Decisions (0)"]);
        expect(el.querySelector(".mf-alert").style.display).toBe("none");
        expect(el.querySelector(".mf-next").textContent).not.toBe("");
        el.querySelector(".mf-collapse").click();
        await settle();
        expect(rail(el)).not.toBeNull();
        expect(el.querySelector(".mf-rail-decisions")).not.toBeNull();
    });

    it("words the toast button after what it removes", async () => {
        noCauses();
        const { el } = await withList(2);
        await showDecisions(el);
        lines(el)[0].querySelector("button").click();
        await settle();
        const button = el.querySelector(".mf-toast button");
        expect(button.textContent.trim()).toBe("Remove this decision");
    });

    it("has no vertical fold and no folded settled causes any more", async () => {
        const { el } = await withList(1);
        for (const gone of [
            ".mf-choices-toggle",
            ".mf-choices-head-btn",
            ".mf-calm-title",
            ".mf-causes-toggle",
            ".mf-settled",
            ".is-folded",
        ]) {
            expect(el.querySelector(gone)).toBeNull();
        }
        expect(el.textContent).not.toContain("Look again");
    });
});

describe("technique pencil", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    const pencils = (el) => [
        ...el.querySelectorAll(".mf-review-table .mf-tech-pencil"),
    ];
    const open = async (el) => {
        pencils(el)[0].click();
        await settle();
        return el.querySelector("dialog.mf-modal");
    };
    const byLabel = (dialog, text) =>
        [...dialog.querySelectorAll(".mf-pk-item")].find((b) =>
            b.textContent.includes(text),
        );
    const button = (dialog, text) =>
        [...dialog.querySelectorAll(".modal-footer button")].find(
            (b) => b.textContent.trim() === text,
        );

    it("shows no pencil to a person whose change would wait for a reviewer", async () => {
        const { el } = await mount();
        expect(pencils(el)).toHaveLength(0);
        expect(el.querySelector(".mf-alist .mf-tech-pencil")).toBeNull();
    });

    it("shows the pencil on the rows of an analysis the server lets the person change, named after it", async () => {
        const { el } = await mount({ technique: ["a1"] });
        expect(pencils(el)).toHaveLength(3);
        expect(pencils(el)[0].getAttribute("aria-label")).toBe(
            "Change the technique of Analysis 1",
        );
        const cells = [
            ...el.querySelectorAll(".mf-review-table tbody tr.mf-row"),
        ];
        const without = cells.find((tr) => tr.textContent.includes("r4.asd"));
        expect(without.querySelector(".mf-tech-pencil")).toBeNull();
    });

    it("has none on a row that is written", async () => {
        ROWS.push(
            row("r9", { state: "written", decision: "ready", cause: "" }),
        );
        try {
            const { el } = await mount({ technique: ["a1"] });
            const written = [
                ...el.querySelectorAll(".mf-review-table tr.mf-row"),
            ].find((tr) => tr.textContent.includes("r9.asd"));
            expect(written.querySelector(".mf-tech-pencil")).toBeNull();
            expect(pencils(el)).toHaveLength(3);
        } finally {
            ROWS.pop();
        }
    });

    it("puts the pencil next to the technique of the analysis in the per-analysis view, for that analysis only", async () => {
        const { el } = await mount({ technique: ["a1"] });
        [...el.querySelectorAll(".mf-segctl button")]
            .find((b) => b.textContent.includes("By analysis"))
            .click();
        await settle();
        const rows = el.querySelectorAll(".mf-alist tbody tr");
        expect(rows[0].querySelector(".mf-tech-pencil")).not.toBeNull();
        expect(rows[1].querySelector(".mf-tech-pencil")).toBeNull();
        rows[0].querySelector(".mf-tech-pencil").click();
        await settle();
        expect(el.querySelector("dialog.mf-modal").textContent).toContain(
            "Technique of Analysis 1",
        );
    });

    it("opens a modal named after the analysis, with its note, the current technique marked and the focus in the search field", async () => {
        const { el } = await mount({ technique: ["a1"] });
        const trigger = pencils(el)[0];
        const dialog = await open(el);
        expect(dialog.open).toBe(true);
        expect(
            document.getElementById(dialog.getAttribute("aria-labelledby"))
                .textContent,
        ).toBe("Technique of Analysis 1");
        expect(dialog.querySelector("[autofocus]")).not.toBeNull();
        expect(dialog.querySelector(".mf-pk-note").textContent).toBe(
            "The technique changes for the whole analysis, here and everywhere on the site. To go back, choose the previous technique again; the decisions made before this change can no longer be removed.",
        );
        expect(byLabel(dialog, "FORS").disabled).toBe(true);
        expect(byLabel(dialog, "FORS").textContent).toContain("current");
        expect(byLabel(dialog, "Raman").disabled).toBe(false);
        expect(button(dialog, "Change").disabled).toBe(true);
        expect(
            dialog.querySelector(".mf-pk-list").children.length,
        ).toBeGreaterThanOrEqual(3);
        expect(trigger).toBeTruthy();
    });

    it("reads the analyses again when it opens, so the technique and the list are the server's now", async () => {
        const { el } = await mount({ technique: ["a1"] });
        const before = calls.filter((c) => /\/analyses/.test(c)).length;
        await open(el);
        expect(calls.filter((c) => /\/analyses/.test(c)).length).toBe(
            before + 1,
        );
    });

    it("searches the list, accents and case ignored", async () => {
        const { el } = await mount({ technique: ["a1"] });
        const dialog = await open(el);
        const input = dialog.querySelector("input[type=search]");
        input.value = "RAMAN";
        input.dispatchEvent(new Event("input"));
        await settle();
        const shown = [...dialog.querySelectorAll(".mf-pk-item")];
        expect(shown).toHaveLength(1);
        expect(shown[0].textContent).toContain("Raman spectroscopy");
        input.value = "nothing like it";
        input.dispatchEvent(new Event("input"));
        await settle();
        expect(dialog.querySelector(".mf-pk-empty").style.display).not.toBe(
            "none",
        );
    });

    it("sends the technique with no files, shows « Technique changed » and reloads the screens", async () => {
        const { el } = await mount({ technique: ["a1"] });
        const dialog = await open(el);
        byLabel(dialog, "Raman").click();
        await settle();
        expect(button(dialog, "Change").disabled).toBe(false);
        calls.length = 0;
        bodies.length = 0;
        button(dialog, "Change").click();
        await settle();
        expect(bodies[0]).toEqual({
            action: "technique",
            item_ids: [],
            params: { analysis_id: "a1", technique: "t-raman" },
        });
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "Technique changed: Analysis 1 → Raman spectroscopy",
        );
        expect(calls.some((c) => /\/items\?/.test(c))).toBe(true);
        expect(
            calls.some((c) => /\/causes$/.test(c) || /decisions$/.test(c)),
        ).toBe(true);
    });

    it("words the decision in the list and in the history", async () => {
        const { el } = await mount({
            technique: ["a1"],
            decisions: [
                {
                    id: 5,
                    action: "technique",
                    items: 2,
                    codes: 0,
                    names: [],
                    analysis: null,
                    technique: {
                        analysis: "X 7",
                        before: "XRF",
                        after: "FORS",
                    },
                    created_at: "",
                },
            ],
            lastAction: {
                id: 5,
                action: "technique",
                items: 2,
                codes: 0,
                journal: 1,
                created_at: "",
            },
        });
        const tab =
            el.querySelector(".mf-rail-decisions") ||
            el.querySelector(".mf-tab-decisions");
        tab.click();
        await settle();
        expect(
            el.querySelector(".mf-panel-decisions .mf-choice").textContent,
        ).toContain("Technique changed · X 7: XRF → FORS");
    });

    it("closes on Cancel without sending anything and gives the focus back to the pencil", async () => {
        const { el } = await mount({ technique: ["a1"] });
        const trigger = pencils(el)[0];
        trigger.focus();
        const dialog = await open(el);
        bodies.length = 0;
        button(dialog, "Cancel").click();
        await settle();
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
        expect(bodies).toEqual([]);
        expect(document.activeElement).toBe(trigger);
    });

    it("closes on Escape and on the backdrop, focus back to the pencil", async () => {
        const { el } = await mount({ technique: ["a1"] });
        const trigger = pencils(el)[0];
        trigger.focus();
        let dialog = await open(el);
        trigger.blur();
        dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
        await settle();
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
        expect(document.activeElement).toBe(trigger);
        dialog = await open(el);
        dialog.click();
        await settle();
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
    });

    it("shows the server's refusal inside the modal and keeps it open", async () => {
        const { el } = await mount({ technique: ["a1"] });
        const dialog = await open(el);
        byLabel(dialog, "Raman").click();
        await settle();
        const working = window.fetch;
        window.fetch = vi.fn(async (url, init) => {
            if (/\/decisions$/.test(url) && init && init.method === "POST") {
                return {
                    ok: false,
                    status: 403,
                    text: async () =>
                        JSON.stringify({
                            error: "not_editable",
                            message: "You can no longer edit this analysis.",
                        }),
                };
            }
            return working(url, init);
        });
        button(dialog, "Change").click();
        await settle();
        const still = el.querySelector("dialog.mf-modal");
        expect(still).not.toBeNull();
        expect(still.querySelector("[role=alert]").textContent).toContain(
            "edit",
        );
        expect(button(still, "Change").disabled).toBe(false);
        expect(el.querySelector(".mf-toast")).toBeNull();
    });

    it("says the analysis can no longer be modified when the fresh answer withdrew the right", async () => {
        const { el } = await mount({ technique: ["a1"] });
        techniqueRights = new Set();
        pencils(el)[0].click();
        await settle();
        expect(el.querySelector("dialog.mf-modal")).toBeNull();
        expect(el.querySelector(".mf-review").textContent).toContain(
            "You cannot edit this analysis.",
        );
    });
});
