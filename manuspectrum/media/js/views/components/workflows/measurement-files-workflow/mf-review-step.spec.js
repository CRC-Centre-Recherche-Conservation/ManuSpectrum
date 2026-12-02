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
}));
vi.mock("utils/measurement-files/review-table", async (importActual) => {
    const actual = await importActual();
    rowViews.mockImplementation(actual.rowView);
    return { ...actual, rowView: rowViews };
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
    "templates/views/components/workflows/measurement-files-workflow/mf-review-step.htm",
    async () => ({ default: (await tpl())["mf-review-step"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-analysis-picker.htm",
    async () => ({ default: (await tpl())["mf-analysis-picker"] }),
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
    cause_label: "Near name",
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
    row("r3", { cause: "unknown_codes", cause_label: "Unknown codes" }),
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
const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    calls.push(method + " " + url);
    const body = init && init.body ? JSON.parse(init.body) : null;
    if (body) bodies.push(body);
    if (/\/items\/[^/?]+\/preview$/.test(url)) return PREVIEW;
    if (/\/decisions\/undo$/.test(url)) {
        last = {
            id: 1,
            action: "set_aside",
            items: 1,
            codes: 0,
            journal: 0,
            created_at: "",
        };
        last = null;
        return {
            last_action: null,
            ready_to_write: false,
            ...decisionExtras(),
        };
    }
    if (/\/decisions$/.test(url)) {
        journal += 1;
        last = {
            id: 10 + journal,
            action: body.action,
            items: 1,
            codes: 0,
            journal,
            created_at: "",
        };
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
                    label: "Unknown codes",
                    actions: ["validate_codes", "set_aside"],
                    pending: 1,
                    settled: 0,
                },
                {
                    cause: "near_name",
                    label: "Near name",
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
            analyses: [
                {
                    id: "a1",
                    name: "Analysis 1",
                    technique: { preset: "fors", label: "FORS" },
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
    rebuildable = false,
    runStore = null,
    lastAction = null,
    saved = null,
} = {}) => {
    journal = 0;
    calls = [];
    bodies = [];
    hooked.plots.length = 0;
    hooked.invalidated.length = 0;
    hooked.importer = null;
    last = lastAction;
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
            "Saved. 3 files left to decide before the next step.",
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
            "After this batch: 3 of 5 analyses complete (before: 1)",
        );
        expect(text).toContain(
            "3 files left to decide before continuing, of which 1 without an analysis",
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
        expect(st.getAttribute("title")).toBe("Near name");
        expect(st.querySelector(".mf-badge")).not.toBeNull();
        expect(st.querySelector(".sr-only").textContent).toBe("Near name");
        expect(st.querySelector(".mf-why")).toBeNull();
    });

    it("the hideable columns carry their classes on col, th and td", async () => {
        const { el } = await mount();
        for (const [name, head] of [
            ["tech", "Technique"],
            ["how", "Name read as"],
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
                label: "Near name",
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
        expect(done.querySelector(".mf-done-line").style.display).toBe("");
        expect(done.querySelector(".mf-done-line").textContent).toContain(
            "Nothing left to decide.",
        );
        expect(el.querySelectorAll(".mf-dict-link").length).toBe(1);
        const again = [...done.querySelectorAll("button")].find((b) =>
            b.textContent.includes("Look again"),
        );
        again.click();
        await settle();
        expect(el.querySelector(".mf-done-list").textContent).toContain(
            "Near name",
        );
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
        expect(el.querySelector(".mf-done-line").style.display).toBe("none");
        expect(el.querySelector(".mf-rail .sr-only").textContent).toBe("");
    });

    it("the last action is cancelled from the tools line, and the focus stays on the page", async () => {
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
        const cancel = el.querySelector(".mf-done .mf-last-action button");
        cancel.focus();
        causesAnswer = null;
        cancel.click();
        await settle();
        expect(calls.some((c) => c.endsWith("/decisions/undo"))).toBe(true);
        expect(document.activeElement).not.toBe(document.body);
    });

    it("says nothing is left only when no file waits", async () => {
        causesAnswer = [];
        const { el } = await mount();
        expect(el.querySelector(".mf-done-line").style.display).toBe("none");
    });

    it("the causes toggle flips aria-expanded and is-open", async () => {
        const { el } = await mount();
        const causes = el.querySelector(".mf-causes");
        const toggle = causes.querySelector(".mf-causes-toggle");
        expect(causes.classList.contains("is-open")).toBe(false);
        expect(toggle.getAttribute("aria-expanded")).toBe("false");
        expect(toggle.getAttribute("aria-controls")).toBe(
            causes.querySelector(".mf-causes-list").id,
        );
        toggle.click();
        expect(causes.classList.contains("is-open")).toBe(true);
        expect(toggle.getAttribute("aria-expanded")).toBe("true");
        expect(toggle.textContent).toContain("Hide");
        toggle.click();
        expect(toggle.getAttribute("aria-expanded")).toBe("false");
        expect(toggle.textContent).toContain("Show");
    });

    it("decides a cause, shows the toast and the history value", async () => {
        const { el, form } = await mount();
        const btn = [...el.querySelectorAll(".mf-crow-acts button")].find(
            (b) =>
                b.textContent.includes("Do not add them") ||
                b.textContent.includes("Set these files aside"),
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
        expect(el.textContent).toContain("Last action: Set aside · 1 file");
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
        expect(calls.length).toBe(2);
        expect(calls[0]).toMatch(/^POST .*\/decisions$/);
        expect(calls[1]).toMatch(/^GET .*\/items\?/);
        expect(el.textContent).toContain(
            "3 files left to decide before continuing, of which 1 without an analysis",
        );
    });

    it("« Ne pas les ajouter » sends the cause without reading the pending items", async () => {
        const { el } = await mount();
        await closeOpenCauses(el);
        calls.length = 0;
        bodies.length = 0;
        causeButton(el, "Set these files aside").click();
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
            .find((b) => b.textContent.includes("Set everything aside"))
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
        causeButton(el, "Set these files aside").click();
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
        causeButton(el, "Set these files aside").click();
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
        ).toBe("Your dictionary");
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
            "Saved. 3 files left to decide before the next step.",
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
        // footer cancel
        const cancel = [...el.querySelectorAll(".mf-last-action button")][0];
        cancel.click();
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
        expect(heads[0]).toBe("The technique's display");
        expect(heads[1]).toBe("Used in this batch");
        expect(heads[2]).toMatch(/^Same family/);
        expect(heads[3]).toBe("Other displays (1)");
        expect(menu.querySelectorAll(".mf-dm-opt").length).toBe(3);
        const foot = [...menu.querySelectorAll(".mf-dm-foot button")].map((b) =>
            b.textContent.trim(),
        );
        expect(foot).toEqual([
            "Restore the technique's display",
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
        tabs[0].click();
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

    it("entering the step reads the run, the codes, the causes, the analyses, the table and the pending items once each", async () => {
        await mount();
        const base = "/api/measurement-files";
        expect([...calls].sort()).toEqual(
            [
                `GET ${base}/runs/r1`,
                `GET ${base}/codes`,
                `GET ${base}/runs/r1/causes`,
                `GET ${base}/runs/r1/analyses`,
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
            "Reading goes on on the server if you leave the page.",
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

    it("the recognised section opens on a first visit and is folded once a decision exists", async () => {
        const first = await mount();
        expect(toggle(first.el).getAttribute("aria-expanded")).toBe("true");
        expect(
            first.el.querySelector(
                `#${toggle(first.el).getAttribute("aria-controls")}`,
            ),
        ).not.toBeNull();
        expect(
            first.el.querySelectorAll(".mf-recognised .mf-tech-table"),
        ).toHaveLength(1);
        expect(first.el.querySelector(".mf-recognised").textContent).toContain(
            "ASD (FieldSpec)",
        );
        ko.removeNode(first.el);
        const decided = await mount({
            lastAction: {
                id: 3,
                action: "set_aside",
                items: 1,
                codes: 0,
                journal: 1,
                created_at: "",
            },
        });
        expect(toggle(decided.el).getAttribute("aria-expanded")).toBe("false");
        expect(
            decided.el.querySelector(".mf-recognised .mf-tech-table"),
        ).toBeNull();
        expect(itemCalls()).toHaveLength(1);
        toggle(decided.el).click();
        await settle();
        expect(itemCalls()).toHaveLength(1);
        expect(toggle(decided.el).getAttribute("aria-expanded")).toBe("true");
        expect(
            decided.el.querySelector(".mf-recognised .mf-tech-table"),
        ).not.toBeNull();
        ko.removeNode(decided.el);
        const savedOne = await mount({ saved: { run_id: "r1", journal: 0 } });
        expect(toggle(savedOne.el).getAttribute("aria-expanded")).toBe("false");
    });

    it("the recognised section starts folded in the single-scroll layout on a first visit", async () => {
        const size = (width, height) => {
            const frame = (self) => self.classList.contains("mf-review-frame");
            Object.defineProperty(HTMLElement.prototype, "clientWidth", {
                configurable: true,
                get() {
                    return frame(this) ? width : 0;
                },
            });
            Object.defineProperty(HTMLElement.prototype, "clientHeight", {
                configurable: true,
                get() {
                    return frame(this) ? height : 0;
                },
            });
        };
        try {
            size(609, 560);
            const narrow = await mount();
            expect(toggle(narrow.el).getAttribute("aria-expanded")).toBe(
                "false",
            );
            expect(
                narrow.el.querySelector(".mf-recognised .mf-tech-table"),
            ).toBeNull();
            ko.removeNode(narrow.el);
            size(1230, 700);
            const wide = await mount();
            expect(toggle(wide.el).getAttribute("aria-expanded")).toBe("true");
        } finally {
            delete HTMLElement.prototype.clientWidth;
            delete HTMLElement.prototype.clientHeight;
        }
    });

    it("the recognised table is built once per run", async () => {
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const first = await mount({ runStore });
        expect(itemCalls()).toHaveLength(1);
        ko.removeNode(first.el);
        const el = document.createElement("div");
        el.innerHTML =
            '<mf-review-step params="form: form, runStore: runStore"></mf-review-step>';
        document.body.appendChild(el);
        ko.applyBindings({ form: first.form, runStore }, el);
        await settle();
        expect(itemCalls()).toHaveLength(1);
        expect(
            el.querySelector(".mf-recognised .mf-tech-table"),
        ).not.toBeNull();
    });
});
