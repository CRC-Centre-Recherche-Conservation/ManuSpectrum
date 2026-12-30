import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const read = vi.hoisted(() => async (path) => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            `manuspectrum/templates/views/components/workflows/${path}`,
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
            analysis_runs: "/api/analysis-batches/runs",
            analysis_fields: "/api/analysis-batches/fields",
            analysis_techniques: "/api/analysis-batches/techniques",
            analysis_settings: "/api/analysis-batches/settings",
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
        },
    },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-table-step.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-table-step.htm"),
    }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-component-groups.htm",
    async () => ({
        default: await read(
            "analysis-campaign-workflow/ac-component-groups.htm",
        ),
    }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-cell-editor.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-cell-editor.htm"),
    }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-instruments-dialog.htm",
    async () => ({
        default: await read(
            "analysis-campaign-workflow/ac-instruments-dialog.htm",
        ),
    }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-files-panel.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-files-panel.htm"),
    }),
);
vi.mock("utils/renderer-cache", () => ({
    getRendererConfig: async () => ({ configs: [] }),
    invalidate: () => {},
}));
vi.mock("views/components/plugins/importer-configuration", () => ({
    XY_RENDERER_ID: "xy",
}));
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-display-create",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-display-menu",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-file-preview",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-modal-binding",
    () => ({ default: {} }),
);
const pickerConfigs = vi.hoisted(() => []);
vi.mock("bindings/select2-query", async () => {
    const ko = (await import("knockout")).default;
    ko.bindingHandlers.select2Query = {
        init: (el, valueAccessor) => {
            const config = valueAccessor().select2Config;
            if (!config.data) return;
            pickerConfigs.push(config);
            for (const { id, text } of config.data) {
                el.appendChild(new Option(text, id));
            }
            el.value = config.value();
            el.addEventListener("change", () => config.value(el.value));
        },
    };
    return { default: {} };
});
vi.mock("bindings/datepicker", () => ({ default: {} }));
vi.mock("utils/resource", () => ({
    default: {
        lookupResourceInstanceData: async (id) => ({
            _source: { displayname: `Name of ${id}` },
        }),
    },
}));
const pickers = vi.hoisted(() => []);
const instances = vi.hoisted(() => []);
vi.mock("viewmodels/resource-instance-select", async () => {
    const ko = (await import("knockout")).default;
    return {
        default: function (params) {
            pickers.push(params);
            instances.push(this);
            this.value = params.value;
            this.select2Config = { onSelect: vi.fn() };
            this.graphLookup = {};
            this.newResourceInstance = ko.observable(null);
        },
    };
});

import ko from "knockout";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignStores } from "utils/analysis-campaign/run-store";
import { resetReference } from "utils/measurement-files/reference";
import "./ac-table-step";

let fakeTimers = false;
const settle = async () => {
    for (let i = 0; i < 30; i += 1) {
        if (fakeTimers) await vi.advanceTimersByTimeAsync(0);
        else await new Promise((r) => setTimeout(r, 0));
    }
};

const reply = (status, body) => ({
    ok: status < 400,
    status,
    text: async () => (body === undefined ? "" : JSON.stringify(body)),
});

const cell = (value, degree = "read", source = "name", extra = {}) => ({
    value,
    degree,
    source,
    conflict: false,
    ...extra,
});

const makeRow = (n, extra = {}) => ({
    id: `row-${n}`,
    position: n,
    key: `k${n}`,
    kind: "point",
    origin: "sources",
    state: "ready",
    error: null,
    analysis_id: null,
    group: "12r|red",
    cells: {
        code: cell(`FORS${n}`),
        technique: cell("fors"),
        folio: cell("12r"),
        date: cell("2026-02-03"),
        word: cell(["Red"]),
    },
    files: [{ id: `f${n}`, name: `scan-${n}.csv`, nature: "measure" }],
    ...extra,
});

const NOTICE = {
    kind: "component",
    key: "12r|red",
    rows: ["k1", "k2"],
    detail: {
        folio: "12r",
        word: "Red",
        proposals: [{ component: "c1", reason: "name", name: "Red, 12r" }],
    },
};

const TARGETS = {
    components: [{ id: "c1", name: "Red, 12r" }],
    samples: [{ id: "s1", name: "Sample one" }],
    component_types: [{ id: "t1", labels: { en: "Pigment", fr: "Pigment" } }],
    colours: [],
};

/**
 * A fake server holding one run. `fail` maps `"METHOD /path-suffix"` to a
 * status the next such request answers (once).
 */
const server = ({
    state = "review",
    rows = [
        makeRow(1),
        makeRow(2),
        makeRow(3, { origin: "existing", group: null }),
    ],
    toDecide = [NOTICE],
    decided = [],
    options = {},
} = {}) => {
    const calls = [];
    const fail = new Map();
    const world = { state, rows, toDecide, decided, options };
    const run = () => ({
        id: "r1",
        state: world.state,
        document_id: "d1",
        project_id: null,
        options: world.options,
        rows: {},
    });
    window.fetch = vi.fn(async (url, init = {}) => {
        const method = init.method || "GET";
        const body = init.body ? JSON.parse(init.body) : undefined;
        const path = url.split("?")[0].replace("/api/analysis-batches", "");
        calls.push({ url, method, body, path });
        const key = `${method} ${path}`;
        if (fail.has(key)) {
            const status = fail.get(key);
            fail.delete(key);
            return reply(
                status,
                status === 409
                    ? { error: "busy", message: "Busy." }
                    : undefined,
            );
        }
        if (method === "GET" && path === "/runs/r1") {
            return reply(200, {
                run: run(),
                counts: { measure: 1 },
                rows: {
                    total: world.rows.length,
                    ready: world.rows.filter((r) => r.state === "ready").length,
                },
                to_decide: world.toDecide.length,
            });
        }
        if (method === "GET" && path === "/runs/r1/rows") {
            const only = new URL(url, "http://x").searchParams.get("row");
            if (only) {
                const found = world.rows.find((r) => r.id === only);
                if (!found) return reply(404);
                const cells = Object.fromEntries(
                    Object.entries(found.cells).map(([f, c]) => [
                        f,
                        {
                            ...c,
                            claims: [
                                {
                                    value: c.value,
                                    raw: String(c.value),
                                    source: c.source,
                                    locator: "scan.csv",
                                    rule: "",
                                },
                            ],
                        },
                    ]),
                );
                return reply(200, { rows: [{ ...found, cells }] });
            }
            return reply(200, { rows: world.rows });
        }
        if (method === "GET" && path === "/runs/r1/files") {
            const only = new URL(url, "http://x").searchParams.get("row");
            const found = world.rows.find((r) => r.id === only);
            if (!found) return reply(404);
            const files = found.files.map((file) => ({
                decision: "ready",
                outcome: "unreadable",
                cause: null,
                ...file,
            }));
            return reply(200, {
                files,
                total: files.length,
                page: 1,
                pages: 1,
            });
        }
        if (method === "POST" && path === "/runs/r1/files/decisions") {
            return reply(200, { changed: 1, skipped: [] });
        }
        if (method === "GET" && path === "/runs/r1/to-decide") {
            return reply(200, {
                items: world.toDecide,
                decided: world.decided,
            });
        }
        if (method === "GET" && path === "/runs/r1/targets") {
            return reply(200, TARGETS);
        }
        if (method === "GET" && path === "/fields") {
            return reply(200, {
                component: { graphids: ["gc"] },
                instrument: { graphids: ["gi"] },
                families: {
                    fors: { en: "FORS", fr: "FORS" },
                    xrf: { en: "XRF", fr: "XRF" },
                    raman: { en: "Raman", fr: "Raman" },
                },
                languages: ["en", "fr"],
                ...FIELDS,
            });
        }
        if (method === "GET" && path === "/techniques") {
            return reply(200, { items: TECHNIQUE_ITEMS });
        }
        if (method === "PATCH" && path === "/runs/r1/rows") {
            const changed = world.rows.filter((r) => body.rows.includes(r.id));
            for (const r of changed) {
                r.cells = {
                    ...r.cells,
                    [body.field]: cell(body.value, "typed", "typed"),
                };
            }
            return reply(200, { rows: changed });
        }
        const one = path.match(/^\/runs\/r1\/rows\/(row-\d+)$/);
        if (one && method === "PATCH") {
            const target = world.rows.find((r) => r.id === one[1]);
            if (!target) return reply(404);
            const cells = { ...target.cells };
            if (body.value === null) delete cells[body.field];
            else cells[body.field] = cell(body.value, "typed", "typed");
            Object.assign(target, { cells });
            return reply(200, { row: target });
        }
        if (one && method === "DELETE") {
            world.rows = world.rows.filter((r) => r.id !== one[1]);
            return { ok: true, status: 204, text: async () => "" };
        }
        if (method === "POST" && path === "/runs/r1/rows") {
            const added = makeRow(world.rows.length + 1, {
                origin: "typed",
                state: "draft",
                cells: {},
                files: [],
            });
            world.rows = [...world.rows, added];
            return reply(201, { row: added });
        }
        if (
            method === "POST" &&
            path === "/runs/r1/decisions" &&
            body.kind === "group"
        ) {
            const refusal = fail.get("group");
            if (refusal) {
                fail.delete("group");
                return reply(400, {
                    error: "group_kinds",
                    message: "These measurements are not of the same type.",
                });
            }
            if (body.forget) {
                const back = world.rows.find((r) => r.id === body.value.row);
                Object.assign(back, {
                    grouping: {
                        count: 3,
                        names: ["a", "b", "c"],
                        by: "folder",
                    },
                });
            } else if (body.action === "join") {
                const [head, ...others] = body.value.rows.map((id) =>
                    world.rows.find((r) => r.id === id),
                );
                const names = [head, ...others].flatMap((r) =>
                    r.files.map((f) => f.name),
                );
                world.rows = world.rows.filter((r) => !others.includes(r));
                Object.assign(head, {
                    grouping: {
                        count: names.length,
                        names,
                        by: "hand",
                        ...(world.gathered ? { positions_gathered: true } : {}),
                    },
                });
            } else {
                const head = world.rows.find((r) => r.id === body.value.row);
                Object.assign(head, { grouping: null });
            }
            return reply(200, { rows: world.rows, run: run() });
        }
        if (method === "POST" && path === "/runs/r1/decisions") {
            world.options = {
                ...world.options,
                components: {
                    ...(world.options.components || {}),
                    [body.key]: { action: body.action, component: body.value },
                },
            };
            world.toDecide = world.toDecide.filter((d) => d.key !== body.key);
            world.decided = [
                ...world.decided.filter((d) => d.key !== body.key),
                {
                    key: body.key,
                    rows: ["k1", "k2"],
                    decision: { action: body.action, component: body.value },
                },
            ];
            return reply(200, {
                items: world.toDecide,
                decided: world.decided,
            });
        }
        if (method === "PATCH" && path === "/runs/r1/options") {
            world.options = { ...world.options, ...body };
            return reply(200, { run: run() });
        }
        return reply(200, {});
    });
    return { calls, world, fail };
};

const mount = async ({
    seed = (f) => f,
    goToStep = vi.fn(),
    shared = null,
} = {}) => {
    const form = seed({
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(null),
        error: ko.observable(null),
        dirty: ko.observable(false),
    });
    const api = createCampaignApi({
        transactionReverseUrl: (id) => "/tx/" + id,
    });
    const runStore = shared || campaignStores(api);
    const el = document.createElement("div");
    el.innerHTML =
        '<ac-table-step params="form: form, runStore: runStore, goToStep: goToStep, pageVm: pageVm"></ac-table-step>';
    document.body.appendChild(el);
    const pageVm = { alert: vi.fn() };
    ko.applyBindings({ form, runStore, goToStep, pageVm }, el);
    await settle();
    const model = ko.dataFor(el.querySelector(".mf-review-root"));
    return { el, form, model, goToStep, runStore };
};

const click = async (el) => {
    el.dispatchEvent(
        new MouseEvent("click", { bubbles: true, cancelable: true }),
    );
    await settle();
};
const cellOf = (el, row, column) =>
    el.querySelector(`#campaign-cell-row-${row}-${column}`);
const rowsShown = (el) => el.querySelectorAll("tr.mf-row");
const type = async (select, value) => {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await settle();
};
const submit = async (form) => {
    form.dispatchEvent(
        new Event("submit", { bubbles: true, cancelable: true }),
    );
    await settle();
};
const check = async (box, on = true) => {
    box.checked = on;
    box.dispatchEvent(new Event("change", { bubbles: true }));
    await settle();
};
const writes = (calls) =>
    calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`);

const FIELDS = { bulk_max: 500 };
const TECHNIQUE_ITEMS = [
    { id: "it-fors", labels: { en: "FORS", fr: "FORS" }, family: "fors" },
    { id: "it-xrf", labels: { en: "XRF", fr: "XRF" }, family: "xrf" },
    { id: "it-raman", labels: { en: "Raman", fr: "Raman" }, family: "raman" },
];

describe("the table step of the analysis campaign", () => {
    beforeEach(() => {
        resetReference();
        FIELDS.bulk_max = 500;
        pickers.length = 0;
        instances.length = 0;
        vi.useRealTimers();
        fakeTimers = false;
    });
    afterEach(() => {
        vi.useRealTimers();
        fakeTimers = false;
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    }, 30000);

    it("reads the run, the rows, the decisions and the targets, once each, and says what it holds", async () => {
        const { calls } = server();
        const { el } = await mount();
        expect(calls.map((c) => `${c.method} ${c.path}`).sort()).toEqual([
            "GET /fields",
            "GET /runs/r1",
            "GET /runs/r1/rows",
            "GET /runs/r1/targets",
            "GET /runs/r1/to-decide",
            "GET /techniques",
        ]);
        expect(el.querySelector(".mf-big").textContent).toBe(
            "3 measurements: 2 to create, 1 already recorded",
        );
        expect(el.textContent).toContain("1 component to choose");
        expect(rowsShown(el)).toHaveLength(3);
        expect(cellOf(el, 1, "technique").textContent.trim()).toBe("FORS");
    });

    it(
        "mounts 100 rows of 500 and pages through them",
        { timeout: 20000 },
        async () => {
            server({
                rows: Array.from({ length: 500 }, (_, i) => makeRow(i + 1)),
                toDecide: [],
            });
            const { el } = await mount();
            expect(rowsShown(el)).toHaveLength(100);
            expect(el.textContent).toContain("Page 1 of 5");
            const next = [...el.querySelectorAll("button")].find(
                (b) => b.textContent.trim() === "Next",
            );
            await click(next);
            expect(rowsShown(el)).toHaveLength(100);
            expect(el.textContent).toContain("Page 2 of 5");
            expect(cellOf(el, 101, "code")).not.toBeNull();
            expect(cellOf(el, 1, "code")).toBeNull();
        },
    );

    it("shows a value from a file as text, never as markup", async () => {
        server({
            rows: [
                makeRow(1, {
                    cells: {
                        ...makeRow(1).cells,
                        code: cell("<img src=x onerror=alert(1)>"),
                    },
                }),
            ],
            toDecide: [],
        });
        const { el } = await mount();
        expect(el.querySelector("img")).toBeNull();
        expect(cellOf(el, 1, "code").textContent).toContain(
            "<img src=x onerror=alert(1)>",
        );
    });

    it("types a value into a cell with one request and shows the row the server answers", async () => {
        const { calls } = server();
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        const select = el.querySelector(".ac-editor select");
        expect(select).not.toBeNull();
        await type(select, "it-xrf");
        calls.length = 0;
        await submit(el.querySelector(".ac-editor"));
        expect(writes(calls)).toEqual(["PATCH /runs/r1/rows/row-1"]);
        expect(calls.find((c) => c.method === "PATCH").body).toEqual({
            field: "technique",
            value: "it-xrf",
        });
        expect(el.querySelector(".ac-editor")).toBeNull();
        const shown = cellOf(el, 1, "technique");
        expect(shown.textContent.trim()).toBe("XRF");
        expect(shown.querySelector(".ac-pv-typed")).not.toBeNull();
    });

    it("offers the items of the technique list in the server's order, after the family the cell holds", async () => {
        server();
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        const options = [...el.querySelectorAll(".ac-editor select option")];
        expect(options.map((o) => [o.value, o.textContent])).toEqual([
            ["", ""],
            ["fors", "FORS"],
            ["it-fors", "FORS"],
            ["it-xrf", "XRF"],
            ["it-raman", "Raman"],
        ]);
    });

    it("offers the technique to type as a searchable list holding the server's order", async () => {
        server();
        pickerConfigs.length = 0;
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        const select = el.querySelector(".ac-editor .ac-pick select");
        expect(select).not.toBeNull();
        const config = pickerConfigs.at(-1);
        expect(config.minimumResultsForSearch).toBe(0);
        expect(config.placeholder).toBe("Choose a technique…");
        expect(config.data.map((d) => d.id)).toEqual([
            "",
            "fors",
            "it-fors",
            "it-xrf",
            "it-raman",
        ]);
        select.value = "it-xrf";
        select.dispatchEvent(new Event("change"));
        expect(config.value()).toBe("it-xrf");
    });

    it("refuses a bulk edit above the limit the server states, with that number", async () => {
        FIELDS.bulk_max = 1;
        const { calls } = server();
        const { el } = await mount();
        const boxes = [
            ...el.querySelectorAll(
                "tr.mf-row .ac-sticky-sel input[type=checkbox]",
            ),
        ];
        await check(boxes[0]);
        await check(boxes[1]);
        await click(
            [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                /Enter a value for the selection/.test(b.textContent),
            ),
        );
        const form = el.querySelector(".ac-copy");
        await type(form.querySelector("select:not([aria-label])"), "technique");
        await type(form.querySelector(".ac-field select"), "it-raman");
        calls.length = 0;
        await submit(form);
        expect(writes(calls)).toEqual([]);
        expect(el.textContent).toContain(
            "Select at most 1 measurements at once.",
        );
    });

    describe("the lab's word", () => {
        it("labels the editor and the why line of the word cell « Lab word », and the bulk editor « Component »", async () => {
            server();
            const { el } = await mount();
            expect(el.querySelector("thead").textContent).toContain(
                "Component",
            );
            await click(cellOf(el, 1, "component"));
            expect(
                el.querySelector(".ac-editor input").getAttribute("aria-label"),
            ).toBe("Zone");
            expect(el.querySelector(".ac-why strong").textContent).toBe(
                "Zone of FORS1: read",
            );
            const boxes = [
                ...el.querySelectorAll(
                    "tr.mf-row .ac-sticky-sel input[type=checkbox]",
                ),
            ];
            await check(boxes[0]);
            await click(
                [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                    /Enter a value for the selection/.test(b.textContent),
                ),
            );
            const form = el.querySelector(".ac-copy");
            await type(form.querySelector("select:not([aria-label])"), "word");
            expect(
                form
                    .querySelector(".ac-field input")
                    .getAttribute("aria-label"),
            ).toBe("Component");
        });
    });

    describe("what is left to decide after a typed edit", () => {
        const reads = (calls) =>
            calls
                .filter((c) => c.method === "GET" && /to-decide/.test(c.path))
                .map((c) => c.path);
        const editWord = async (el, text) => {
            await click(cellOf(el, 1, "component"));
            const input = el.querySelector(".ac-editor input");
            input.value = text;
            input.dispatchEvent(new Event("input", { bubbles: true }));
            await submit(el.querySelector(".ac-editor"));
        };

        it("reads the decisions once after a word, and the groups panel and the status line follow", async () => {
            const { calls, world } = server();
            const { el } = await mount();
            expect(el.textContent).toContain("1 component to choose");
            world.toDecide = [];
            calls.length = 0;
            await editWord(el, "Blue");
            expect(writes(calls)).toEqual(["PATCH /runs/r1/rows/row-1"]);
            expect(reads(calls)).toEqual(["/runs/r1/to-decide"]);
            expect(el.textContent).not.toContain("component to choose");
        });

        it("reads them once after a technique too", async () => {
            const { calls } = server();
            const { el } = await mount();
            await click(cellOf(el, 1, "technique"));
            await type(el.querySelector(".ac-editor select"), "it-xrf");
            calls.length = 0;
            await submit(el.querySelector(".ac-editor"));
            expect(reads(calls)).toEqual(["/runs/r1/to-decide"]);
        });

        it("reads none after a field that decides nothing", async () => {
            const { calls } = server();
            const { el } = await mount();
            await click(cellOf(el, 1, "code"));
            const input = el.querySelector(".ac-editor input");
            input.value = "NEW1";
            input.dispatchEvent(new Event("input", { bubbles: true }));
            calls.length = 0;
            await submit(el.querySelector(".ac-editor"));
            expect(writes(calls)).toEqual(["PATCH /runs/r1/rows/row-1"]);
            expect(reads(calls)).toEqual([]);
        });

        it("reads them once after a bulk edit and once after its « Cancel »", async () => {
            const { calls } = server();
            const { el } = await mount();
            const boxes = [
                ...el.querySelectorAll(
                    "tr.mf-row .ac-sticky-sel input[type=checkbox]",
                ),
            ];
            await check(boxes[0]);
            await check(boxes[1]);
            await click(
                [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                    /Enter a value for the selection/.test(b.textContent),
                ),
            );
            const form = el.querySelector(".ac-copy");
            await type(
                form.querySelector("select:not([aria-label])"),
                "technique",
            );
            await type(form.querySelector(".ac-field select"), "it-raman");
            calls.length = 0;
            await submit(form);
            expect(reads(calls)).toEqual(["/runs/r1/to-decide"]);
            calls.length = 0;
            await click(
                [...el.querySelectorAll(".mf-toast button")].find(
                    (b) => b.textContent.trim() === "Undo",
                ),
            );
            expect(writes(calls)).toEqual(["PATCH /runs/r1/rows"]);
            expect(reads(calls)).toEqual(["/runs/r1/to-decide"]);
        });

        it("reads none when the undo restores a field that decides nothing", async () => {
            const { calls } = server();
            const { el } = await mount();
            await click(cellOf(el, 1, "code"));
            const input = el.querySelector(".ac-editor input");
            input.value = "NEW1";
            input.dispatchEvent(new Event("input", { bubbles: true }));
            await submit(el.querySelector(".ac-editor"));
            calls.length = 0;
            await click(
                [...el.querySelectorAll(".mf-toast button")].find(
                    (b) => b.textContent.trim() === "Undo",
                ),
            );
            expect(writes(calls)).toHaveLength(1);
            expect(reads(calls)).toEqual([]);
        });
    });

    it("sends the previous typed value back on « Cancel », null when there was none", async () => {
        const { calls, world } = server();
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        await type(el.querySelector(".ac-editor select"), "it-xrf");
        await submit(el.querySelector(".ac-editor"));
        const toast = el.querySelector(".mf-toast");
        expect(toast.textContent).toContain("Value changed");
        calls.length = 0;
        const cancel = [...toast.querySelectorAll("button")].find(
            (b) => b.textContent.trim() === "Undo",
        );
        await click(cancel);
        expect(
            calls.filter((c) => c.method !== "GET").map((c) => c.body),
        ).toEqual([{ field: "technique", value: null }]);
        expect(world.rows[0].cells.technique).toBeUndefined();
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "Last action undone",
        );
        expect(el.querySelector(".mf-toast button").style.display).toBe("none");
    });

    it("restores a typed value, not null, when the cell already held one", async () => {
        const typedRow = makeRow(1, {
            cells: {
                ...makeRow(1).cells,
                technique: cell("fors", "typed", "typed"),
            },
        });
        const { calls } = server({ rows: [typedRow], toDecide: [] });
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        await type(el.querySelector(".ac-editor select"), "it-xrf");
        await submit(el.querySelector(".ac-editor"));
        calls.length = 0;
        await click(
            [...el.querySelectorAll(".mf-toast button")].find(
                (b) => b.textContent.trim() === "Undo",
            ),
        );
        expect(calls.find((c) => c.method === "PATCH").body).toEqual({
            field: "technique",
            value: "fors",
        });
    });

    it("closes the editor on Escape and sends nothing", async () => {
        const { calls } = server();
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        calls.length = 0;
        const form = el.querySelector(".ac-editor");
        form.dispatchEvent(
            new KeyboardEvent("keydown", {
                key: "Escape",
                bubbles: true,
                cancelable: true,
            }),
        );
        await settle();
        expect(el.querySelector(".ac-editor")).toBeNull();
        expect(writes(calls)).toEqual([]);
        expect(cellOf(el, 1, "technique")).not.toBeNull();
    });

    it("shows where a value comes from, reading the claims once per row", async () => {
        const { calls } = server();
        const { el } = await mount();
        calls.length = 0;
        await click(cellOf(el, 1, "date"));
        const why = el.querySelector(".ac-why");
        expect(why.textContent).toContain("Measurement date of FORS1: read");
        expect(why.textContent).toContain("file name (scan.csv): “2026-02-03”");
        expect(
            calls.filter((c) => /rows\?row=row-1&claims=1/.test(c.url)),
        ).toHaveLength(1);
        await click(cellOf(el, 1, "folio"));
        expect(calls.filter((c) => /claims=1/.test(c.url))).toHaveLength(1);
    });

    it("closes the « Enter a value for the selection » form on Escape and gives the focus back to the button that opened it", async () => {
        const { calls } = server();
        const { el } = await mount();
        const boxes = [
            ...el.querySelectorAll(
                "tr.mf-row .ac-sticky-sel input[type=checkbox]",
            ),
        ];
        await check(boxes[0]);
        const opener = [...el.querySelectorAll(".mf-bulk button")].find((b) =>
            /Enter a value for the selection/.test(b.textContent),
        );
        opener.focus();
        await click(opener);
        await settle();
        const form = el.querySelector(".ac-copy");
        expect(form.contains(document.activeElement)).toBe(true);
        calls.length = 0;
        document.activeElement.dispatchEvent(
            new KeyboardEvent("keydown", {
                key: "Escape",
                bubbles: true,
                cancelable: true,
            }),
        );
        await settle();
        expect(el.querySelector(".ac-copy")).toBeNull();
        expect(document.activeElement).toBe(opener);
        expect(writes(calls)).toEqual([]);
    });

    it("drops the « why » notice of a cell once its value is typed", async () => {
        server();
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        expect(el.querySelector(".ac-why")).not.toBeNull();
        await type(el.querySelector(".ac-editor select"), "it-raman");
        await submit(el.querySelector(".ac-editor"));
        expect(cellOf(el, 1, "technique").textContent.trim()).toContain(
            "Raman",
        );
        expect(el.querySelector(".ac-why")).toBeNull();
    });

    it("types a value into three rows with one request", async () => {
        const { calls, world } = server();
        const { el } = await mount();
        const boxes = [
            ...el.querySelectorAll(
                "tr.mf-row .ac-sticky-sel input[type=checkbox]",
            ),
        ];
        await check(boxes[0]);
        await check(boxes[1]);
        const bar = el.querySelector(".mf-bulk");
        expect(bar.textContent).toContain("2 measurements selected");
        await click(
            [...bar.querySelectorAll("button")].find((b) =>
                /Enter a value for the selection/.test(b.textContent),
            ),
        );
        calls.length = 0;
        const form = el.querySelector(".ac-copy");
        await type(form.querySelector("select:not([aria-label])"), "technique");
        await type(form.querySelector(".ac-field select"), "it-raman");
        await submit(form);
        expect(writes(calls)).toEqual(["PATCH /runs/r1/rows"]);
        expect(calls.find((c) => c.method === "PATCH").body).toEqual({
            rows: ["row-1", "row-2"],
            field: "technique",
            value: "it-raman",
        });
        expect(world.rows[1].cells.technique.value).toBe("it-raman");
        expect(cellOf(el, 2, "technique").textContent.trim()).toBe("Raman");
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "2 measurements updated",
        );
    });

    describe("quick fill", () => {
        const folios = (...values) =>
            values.map((folio, i) => {
                const row = makeRow(i + 1);
                if (folio) row.cells.folio = cell(folio);
                else delete row.cells.folio;
                return row;
            });
        const bar = (el) => el.querySelector(".mf-bulk");
        const button = (el, label) =>
            [...bar(el).querySelectorAll("button")].find(
                (b) =>
                    b.textContent.trim() === label &&
                    b.style.display !== "none",
            );
        const select = async (el, ...numbers) => {
            const boxes = [
                ...el.querySelectorAll(
                    "tr.mf-row .ac-sticky-sel input[type=checkbox]",
                ),
            ];
            for (const n of numbers) await check(boxes[n - 1]);
        };
        const fillFolio = async (el) => {
            await click(button(el, "Copy the first row to the others…"));
            const form = el.querySelector(".ac-copy");
            await type(form.querySelector("select:not([aria-label])"), "folio");
            return form;
        };

        it("fills the selected rows from the first one with one request and shows the value copied", async () => {
            const { calls, world } = server({
                rows: folios("12r", "13v", "14r"),
                toDecide: [],
            });
            const { el } = await mount();
            await select(el, 1, 2, 3);
            const form = await fillFolio(el);
            expect(form.textContent).toContain("12r");
            expect(form.querySelector(".ac-field")).toBeNull();
            calls.length = 0;
            await submit(form);
            expect(writes(calls)).toEqual(["PATCH /runs/r1/rows"]);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                rows: ["row-2", "row-3"],
                field: "folio",
                value: "12r",
            });
            expect(world.rows[2].cells.folio.value).toBe("12r");
            expect(el.querySelector(".mf-toast").textContent).toContain(
                "2 measurements updated",
            );
        });

        it("applies the plan made when the form opened, not the selection as it is by then, and says how many rows change", async () => {
            const { calls } = server({
                rows: folios("12r", "13v", "14r"),
                toDecide: [],
            });
            const { el } = await mount();
            await select(el, 2, 3);
            const form = await fillFolio(el);
            expect(form.textContent).toContain(
                "1 measurement will receive this value",
            );
            await select(el, 1);
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                rows: ["row-3"],
                field: "folio",
                value: "13v",
            });
        });

        it("counts the selected rows a search hides, as « Enter a value for the selection » writes them", async () => {
            const { calls } = server({
                rows: folios("12r", "13v", "14r"),
                toDecide: [],
            });
            const { el, model } = await mount();
            await select(el, 1, 2, 3);
            model.search("fors1");
            await settle();
            const form = await fillFolio(el);
            expect(form.textContent).toContain(
                "2 measurements will receive this value",
            );
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                rows: ["row-2", "row-3"],
                field: "folio",
                value: "12r",
            });
        });

        it("puts the typed values back on « Cancel », as « Enter a value for the selection » does", async () => {
            const { calls } = server({
                rows: folios("12r", "13v", "14r"),
                toDecide: [],
            });
            const { el } = await mount();
            await select(el, 1, 2, 3);
            await submit(await fillFolio(el));
            calls.length = 0;
            await click(
                [...el.querySelectorAll(".mf-toast button")].find(
                    (b) => b.textContent.trim() === "Undo",
                ),
            );
            expect(writes(calls)).toEqual(["PATCH /runs/r1/rows"]);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                rows: ["row-2", "row-3"],
                field: "folio",
                value: null,
            });
        });

        it("offers the copy from two checked rows, never from one, whatever its place", async () => {
            server({ rows: folios("12r", "13v", "14r"), toDecide: [] });
            const { el } = await mount();
            await select(el, 3);
            expect(
                button(el, "Copy the first row to the others…"),
            ).toBeUndefined();
            await select(el, 1);
            expect(
                button(el, "Copy the first row to the others…"),
            ).toBeDefined();
        });

        it("words the form: heading, column, the model with its code, who receives it", async () => {
            server({ rows: folios("12r", "13v", "14r"), toDecide: [] });
            const { el } = await mount();
            await select(el, 1, 2, 3);
            const form = await fillFolio(el);
            expect(form.querySelector(".ac-copy-head").textContent).toBe(
                "Copy the first row to the 2 other checked measurements",
            );
            expect(form.textContent).toContain("Column:");
            expect(form.textContent).toContain("Model (FORS1): 12r");
            expect(form.textContent).toContain(
                "2 measurements will receive this value",
            );
            expect(form.textContent).not.toContain("Value to copy");
            await click(button(el, "Enter a value for the selection…"));
            const typed = el.querySelector(".ac-copy");
            expect(typed.querySelector(".ac-copy-head").textContent).toBe(
                "Enter a value for the 3 checked measurements",
            );
            expect(typed.textContent).toContain("Value:");
        });

        it("takes an already created row as the model without writing into it", async () => {
            const rows = folios("12r", "13v", "14r");
            rows[0].state = "written";
            const { calls } = server({ rows, toDecide: [] });
            const { el } = await mount();
            await select(el, 1, 2, 3);
            const form = await fillFolio(el);
            expect(form.textContent).toContain("Model (FORS1): 12r");
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                rows: ["row-2", "row-3"],
                field: "folio",
                value: "12r",
            });
        });

        it("offers no copy for one checked row, nor on a closed run", async () => {
            server({ rows: folios("12r", "13v"), toDecide: [] });
            const { el } = await mount();
            await select(el, 1);
            expect(
                button(el, "Copy the first row to the others…"),
            ).toBeUndefined();
            ko.removeNode(el);
            server({
                rows: folios("12r", "13v"),
                toDecide: [],
                state: "written",
            });
            const closed = await mount();
            await select(closed.el, 1, 2);
            expect(closed.el.querySelector(".mf-bulk")).not.toBeNull();
            expect(
                button(closed.el, "Copy the first row to the others…"),
            ).toBeUndefined();
        });

        it("never writes into a row already written", async () => {
            const rows = folios("12r", "13v", "14r");
            rows[1].state = "written";
            const { calls } = server({ rows, toDecide: [] });
            const { el } = await mount();
            await select(el, 1, 2, 3);
            calls.length = 0;
            await submit(await fillFolio(el));
            expect(calls.find((c) => c.method === "PATCH").body.rows).toEqual([
                "row-3",
            ]);
        });

        it("offers nothing to apply, and says why, when the row to copy holds no value", async () => {
            const { calls } = server({
                rows: folios(null, "13v"),
                toDecide: [],
            });
            const { el } = await mount();
            await select(el, 1, 2);
            const form = await fillFolio(el);
            expect(form.textContent).not.toContain("Value to copy");
            expect(form.textContent).toContain(
                "The row to copy from has no value in this column.",
            );
            expect(form.querySelector("button[type=submit]").disabled).toBe(
                true,
            );
            calls.length = 0;
            await submit(form);
            expect(writes(calls)).toEqual([]);
        });

        it("counts only the rows that change, and warns about the values read from files it replaces", async () => {
            const { calls } = server({
                rows: folios("12r", "12r", "14r"),
                toDecide: [],
            });
            const { el } = await mount();
            await select(el, 1, 2, 3);
            const form = await fillFolio(el);
            expect(form.textContent).toContain(
                "1 measurement will receive this value",
            );
            expect(form.textContent).toContain(
                "1 value read from files will be replaced",
            );
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body.rows).toEqual([
                "row-3",
            ]);
        });

        it("says nothing changes, and disables Apply, when every row holds the value", async () => {
            server({ rows: folios("12r", "12r"), toDecide: [] });
            const { el } = await mount();
            await select(el, 1, 2);
            const form = await fillFolio(el);
            expect(form.textContent).toContain("Nothing to change");
            expect(form.querySelector("button[type=submit]").disabled).toBe(
                true,
            );
        });

        it("adds a measurement like the selected row, with its values and neither its code nor its files", async () => {
            const { calls, world } = server({ toDecide: [] });
            const { el } = await mount();
            await select(el, 1);
            calls.length = 0;
            await click(button(el, "Add a similar measurement"));
            const sent = calls.filter((c) => c.method !== "GET");
            expect(sent.map((c) => `${c.method} ${c.path}`)).toEqual([
                "POST /runs/r1/rows",
                "PATCH /runs/r1/rows/row-4",
                "PATCH /runs/r1/rows/row-4",
                "PATCH /runs/r1/rows/row-4",
                "PATCH /runs/r1/rows/row-4",
            ]);
            expect(sent[0].body).toEqual({ kind: "point" });
            expect(sent.slice(1).map((c) => c.body)).toEqual([
                { field: "date", value: "2026-02-03" },
                { field: "folio", value: "12r" },
                { field: "word", value: "Red" },
                { field: "technique", value: "fors" },
            ]);
            expect(world.rows[3].cells.code).toBeUndefined();
            expect(world.rows[3].files).toEqual([]);
            expect(rowsShown(el)).toHaveLength(4);
            expect(el.querySelector(".ac-editor input")).not.toBeNull();
        });

        it("offers « like this one » for one selected row only", async () => {
            server({ toDecide: [] });
            const { el } = await mount();
            await select(el, 1, 2);
            expect(button(el, "Add a similar measurement")).toBeUndefined();
        });

        it("keeps the new row and says why when one of its values is refused", async () => {
            const { fail } = server({ toDecide: [] });
            const { el } = await mount();
            await select(el, 1);
            fail.set("PATCH /runs/r1/rows/row-4", 400);
            await click(button(el, "Add a similar measurement"));
            expect(rowsShown(el)).toHaveLength(4);
            expect(el.querySelector("[role=alert]")).not.toBeNull();
        });
    });

    it(
        "reloads the rows and the decisions on a 404, keeps the page, drops the selection of a row that is gone and says so",
        { timeout: 20000 },
        async () => {
            const { calls, world, fail } = server({
                rows: Array.from({ length: 150 }, (_, i) => makeRow(i + 1)),
            });
            const { el } = await mount();
            await click(
                [...el.querySelectorAll("button")].find(
                    (b) => b.textContent.trim() === "Next",
                ),
            );
            const boxes = [
                ...el.querySelectorAll(
                    "tr.mf-row .ac-sticky-sel input[type=checkbox]",
                ),
            ];
            await check(boxes[0]);
            await check(boxes[1]);
            await click(cellOf(el, 102, "technique"));
            await type(el.querySelector(".ac-editor select"), "it-xrf");
            world.rows = world.rows.filter((r) => r.id !== "row-101");
            fail.set("PATCH /runs/r1/rows/row-102", 404);
            calls.length = 0;
            await submit(el.querySelector(".ac-editor"));
            expect(
                calls
                    .map((c) => `${c.method} ${c.path}`)
                    .filter((p) => p !== "GET /runs/r1/targets"),
            ).toEqual([
                "PATCH /runs/r1/rows/row-102",
                "GET /runs/r1",
                "GET /runs/r1/rows",
                "GET /runs/r1/to-decide",
            ]);
            expect(el.textContent).toContain(
                "The table has been recalculated: check this measurement again.",
            );
            expect(el.textContent).toContain("Page 2 of 2");
            expect(rowsShown(el)).toHaveLength(49);
            expect(el.querySelector(".mf-bulk").textContent).toContain(
                "1 measurement selected",
            );
            expect(el.querySelector(".ac-editor")).toBeNull();
        },
    );

    it("reloads and turns read-only on a 409 when the run left review", async () => {
        const { world, fail } = server();
        const { el } = await mount();
        await click(cellOf(el, 1, "technique"));
        await type(el.querySelector(".ac-editor select"), "it-xrf");
        world.state = "writing";
        fail.set("PATCH /runs/r1/rows/row-1", 409);
        await submit(el.querySelector(".ac-editor"));
        expect(el.textContent).toContain("The table has been recalculated");
        expect(el.textContent).toContain(
            "The campaign has been created: the table can no longer be modified.",
        );
        await click(cellOf(el, 1, "technique"));
        expect(el.querySelector(".ac-editor")).toBeNull();
    });

    it.each(["writing", "written"])(
        "is read-only while the run is %s: no editor, no add, no bulk",
        async (state) => {
            const { calls } = server({ state });
            const { el } = await mount();
            expect(rowsShown(el)).toHaveLength(3);
            expect(el.textContent).toContain("can no longer be modified");
            await click(cellOf(el, 1, "technique"));
            expect(el.querySelector(".ac-editor")).toBeNull();
            expect(el.querySelector(".ac-why")).not.toBeNull();
            const add = [...el.querySelectorAll("button")].find(
                (b) => b.textContent.trim() === "Add a measurement",
            );
            expect(add.disabled).toBe(true);
            expect(writes(calls)).toEqual([]);
        },
    );

    it("reads the run once for a written campaign, which nothing polls", async () => {
        const { calls } = server({ state: "written" });
        await mount();
        expect(calls.filter((c) => c.path === "/runs/r1")).toHaveLength(1);
    });

    it.each([
        ["collecting", /not been read yet/, "ac-data"],
        ["preparing", /being read/, "ac-data"],
        ["undoing", /being deleted/, "ac-create"],
        ["undone", /has been deleted/, "ac-document"],
    ])(
        "sends a %s run to its step instead of showing the table",
        async (state, text, step) => {
            const { calls } = server({ state });
            const { el, goToStep } = await mount();
            expect(el.querySelector("table")).toBeNull();
            expect(el.textContent).toMatch(text);
            expect(calls.some((c) => c.path === "/runs/r1/rows")).toBe(false);
            await click(
                [...el.querySelectorAll(".mf-note button")].find(
                    (b) => b.textContent,
                ),
            );
            expect(goToStep).toHaveBeenCalledWith(step);
        },
    );

    it("says the campaign is gone when the server does not know it", async () => {
        window.fetch = vi.fn(async () => reply(404));
        const { el } = await mount();
        expect(el.querySelector("table")).toBeNull();
        expect(el.textContent).toContain(
            "This campaign no longer exists on the server.",
        );
    });

    it("says it is reading the measurements until the rows answer, never « 0 measurements »", async () => {
        server();
        const original = window.fetch;
        let release = null;
        const gate = new Promise((resolve) => {
            release = resolve;
        });
        window.fetch = vi.fn(async (url, init) => {
            if (/\/runs\/r1\/rows$/.test(url.split("?")[0])) await gate;
            return original(url, init);
        });
        const first = await mount();
        expect(first.model.ready()).toBe(false);
        expect(first.el.textContent).toContain("Loading measurements…");
        expect(first.el.textContent).not.toContain("0 measurements");
        expect(first.el.textContent).not.toContain("No measurement yet");
        expect(first.el.querySelector("table")).toBeNull();
        release();
        await settle();
        expect(first.el.textContent).not.toContain("Loading measurements…");
        expect(first.el.querySelector("table")).not.toBeNull();
    });

    it("says there is no measurement when a table with none is shown", async () => {
        server({ rows: [], toDecide: [] });
        // The run still announces a row: the table was emptied since.
        const original = window.fetch;
        window.fetch = vi.fn(async (url, init) => {
            const answer = await original(url, init);
            if (/\/runs\/r1$/.test(url)) {
                const body = JSON.parse(await answer.text());
                return reply(200, { ...body, rows: { total: 1, ready: 1 } });
            }
            return answer;
        });
        const { el } = await mount();
        expect(el.textContent).toContain("No measurement yet");
    });

    it("filters by search and by state", async () => {
        server({
            rows: [
                makeRow(1),
                makeRow(2, { state: "draft" }),
                makeRow(3, {
                    cells: { ...makeRow(3).cells, code: cell("IRTF7") },
                }),
            ],
            toDecide: [],
        });
        const { el, model } = await mount();
        model.search("irtf");
        await settle();
        expect(rowsShown(el)).toHaveLength(1);
        model.search("");
        await settle();
        const chip = [...el.querySelectorAll(".mf-chip")].find((b) =>
            /Incomplete/.test(b.textContent),
        );
        await click(chip);
        expect(rowsShown(el)).toHaveLength(1);
        expect(cellOf(el, 2, "code")).not.toBeNull();
        model.search("nothing at all");
        await settle();
        expect(el.textContent).toContain("No measurement matches.");
    });

    it("decides a component with one request, then reads the run and the rows", async () => {
        const { calls, world } = server();
        const { el } = await mount();
        const select = el.querySelector(".ac-groups select");
        expect([...select.options].map((o) => o.value)).toEqual([
            "",
            "component:c1",
            "create",
            "document",
        ]);
        calls.length = 0;
        await type(select, "component:c1");
        expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
            "POST /runs/r1/decisions",
            "GET /runs/r1",
            "GET /runs/r1/rows",
        ]);
        expect(calls[0].body).toEqual({
            kind: "component",
            key: "12r|red",
            action: "existing",
            value: "c1",
        });
        expect(world.options.components["12r|red"]).toBeDefined();
        expect(el.querySelector(".ac-groups select").value).toBe(
            "component:c1",
        );
        expect(el.textContent).toContain("Every component is chosen");
        expect(cellOf(el, 1, "component").textContent).toContain("Red, 12r");
    });

    const openGroups = async (el) => {
        const fold = el.querySelector(".ac-groups .mf-fold");
        if (fold.getAttribute("aria-expanded") === "false") await click(fold);
    };

    describe("a group that is already decided", () => {
        const DECIDED = {
            key: "12r|red",
            rows: ["k1", "k2"],
            decision: { action: "existing", component: "c1" },
        };
        const decidedWorld = (extra = {}) =>
            server({
                toDecide: [],
                decided: [DECIDED],
                options: {
                    components: { "12r|red": DECIDED.decision },
                },
                ...extra,
            });

        it("shows the select on the current choice and changes it with the request of an undecided group", async () => {
            const { calls, world } = decidedWorld();
            const { el } = await mount();
            await openGroups(el);
            const select = el.querySelector(".ac-groups select");
            expect(select.value).toBe("component:c1");
            expect(el.textContent).toContain("Every component is chosen");
            calls.length = 0;
            await type(select, "document");
            expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
                "POST /runs/r1/decisions",
                "GET /runs/r1",
                "GET /runs/r1/rows",
            ]);
            expect(calls[0].body).toEqual({
                kind: "component",
                key: "12r|red",
                action: "document",
            });
            expect(world.options.components["12r|red"].action).toBe("document");
            expect(el.querySelector(".ac-groups select").value).toBe(
                "document",
            );
        });

        it("puts the select back on the old choice when the change is refused", async () => {
            const { fail } = decidedWorld();
            const { el } = await mount();
            await openGroups(el);
            fail.set("POST /runs/r1/decisions", 409);
            await type(el.querySelector(".ac-groups select"), "document");
            expect(el.querySelector(".ac-groups select").value).toBe(
                "component:c1",
            );
        });

        it("closes the error of a refused decision with its Close button", async () => {
            const { fail } = decidedWorld();
            const { el } = await mount();
            await openGroups(el);
            fail.set("POST /runs/r1/decisions", 500);
            await type(el.querySelector(".ac-groups select"), "document");
            const alert = el.querySelector(".mf-alert");
            expect(alert.textContent.trim()).not.toBe("");
            alert.querySelector(".close").click();
            await settle();
            expect(alert.style.display).toBe("none");
            expect(alert.querySelector(".close")).toBeNull();
        });

        it("keeps a group with a written row read-only: the server does not list it as decided", async () => {
            decidedWorld({ decided: [] });
            const { el } = await mount();
            await openGroups(el);
            expect(el.querySelector(".ac-groups select")).toBeNull();
            expect(el.querySelector(".ac-groups").textContent).toContain(
                "Red, 12r",
            );
        });
    });

    it("creates a component from the form once both names and a type are given", async () => {
        const { calls } = server();
        const { el } = await mount();
        await type(el.querySelector(".ac-groups select"), "create");
        const form = el.querySelector(".ac-draft");
        expect(form.querySelectorAll("input")[0].value).toBe("Red - 12r");
        expect(form.querySelectorAll("input")[1].value).toBe("");
        calls.length = 0;
        await submit(form);
        expect(el.querySelector(".ac-draft").textContent).toContain(
            "Both names are required.",
        );
        expect(calls).toHaveLength(0);
        const inputs = form.querySelectorAll("input");
        inputs[1].value = "Rouge";
        inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
        await submit(form);
        expect(form.textContent).toContain("Choose a type");
        await type(form.querySelectorAll("select")[0], "t1");
        await submit(form);
        expect(calls[0]).toMatchObject({
            path: "/runs/r1/decisions",
            body: {
                kind: "component",
                key: "12r|red",
                action: "create",
                value: {
                    name: { en: "Red - 12r", fr: "Rouge" },
                    type: "t1",
                    colour: null,
                },
            },
        });
    });

    describe("the files of a row", () => {
        const panel = (el) => el.querySelector("dialog");
        const filesCell = (el) => cellOf(el, 1, "files");

        it("opens the files panel on the row of the cell, as one page with no filter", async () => {
            const { calls } = server();
            const { el, model } = await mount();
            calls.length = 0;
            await click(filesCell(el));
            expect(
                calls.map((c) => c.url.replace("/api/analysis-batches", "")),
            ).toEqual(["/runs/r1/files?row=row-1"]);
            expect(model.filesRow().row).toEqual({
                id: "row-1",
                label: "FORS1",
            });
            expect(
                panel(el).querySelector(".modal-title").textContent,
            ).toContain("Files of FORS1");
            expect(panel(el).textContent).toContain("scan-1.csv");
            expect(panel(el).querySelector(".mf-chip")).toBeNull();
        });

        it("empties filesRow on closing and gives the focus back to the cell", async () => {
            server();
            const { el, model } = await mount();
            await click(filesCell(el));
            await click(panel(el).querySelector("button.close"));
            expect(model.filesRow()).toBeNull();
            expect(panel(el)).toBeNull();
            expect(document.activeElement).toBe(filesCell(el));
        });

        it("reads the run, the rows and the decisions again after a decision in the panel", async () => {
            const { calls } = server();
            const { el } = await mount();
            await click(filesCell(el));
            calls.length = 0;
            await click(
                [...panel(el).querySelectorAll("button")].find(
                    (b) => b.textContent.trim() === "Exclude",
                ),
            );
            expect(writes(calls)).toEqual(["POST /runs/r1/files/decisions"]);
            const reads = calls
                .filter((c) => c.method === "GET")
                .map((c) => c.path)
                .sort();
            expect(reads).toEqual([
                "/runs/r1",
                "/runs/r1/files",
                "/runs/r1/rows",
                "/runs/r1/to-decide",
            ]);
        });

        it("recalculates the table and closes the panel when the row is gone", async () => {
            const { world } = server();
            const { el, model } = await mount();
            world.rows = world.rows.filter((r) => r.id !== "row-1");
            await click(filesCell(el));
            expect(model.filesRow()).toBeNull();
            expect(rowsShown(el)).toHaveLength(2);
            expect(model.notice()).toContain("recalculated");
        });

        it("asks the decisions again after another step wrote to the run", async () => {
            const { calls } = server();
            const first = await mount();
            await first.runStore("r1").api.decide("r1", {
                kind: "component",
                key: "12r|red",
                action: "document",
            });
            ko.removeNode(first.el);
            calls.length = 0;
            await mount({ shared: first.runStore });
            const reads = calls
                .filter((c) => c.method === "GET")
                .map((c) => c.path);
            expect(reads).toContain("/runs/r1/to-decide");
            expect(reads).toContain("/runs/r1/rows");
        });
    });

    it("adds a measurement and opens its code for typing", async () => {
        const { calls } = server();
        const { el } = await mount();
        calls.length = 0;
        await click(
            [...el.querySelectorAll("button")].find(
                (b) => b.textContent.trim() === "Add a measurement",
            ),
        );
        expect(writes(calls)).toEqual(["POST /runs/r1/rows"]);
        expect(rowsShown(el)).toHaveLength(4);
        expect(el.querySelector(".ac-editor input")).not.toBeNull();
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "Measurement added",
        );
    });

    it("removes the typed rows of a selection, one request each, and none for the others", async () => {
        const { calls } = server({
            rows: [
                makeRow(1, { origin: "typed", state: "draft" }),
                makeRow(2),
                makeRow(3, { origin: "typed", state: "draft" }),
            ],
            toDecide: [],
        });
        const { el } = await mount();
        for (const box of el.querySelectorAll(
            "tr.mf-row .ac-sticky-sel input[type=checkbox]",
        )) {
            await check(box);
        }
        calls.length = 0;
        await click(
            [...el.querySelectorAll(".mf-bulk button")].find(
                (b) => b.textContent.trim() === "Delete the typed rows",
            ),
        );
        expect(writes(calls)).toEqual([
            "DELETE /runs/r1/rows/row-1",
            "DELETE /runs/r1/rows/row-3",
        ]);
        expect(rowsShown(el)).toHaveLength(1);
    });

    it("is not left busy when the reload after a refused removal fails", async () => {
        const { calls, fail } = server({
            rows: [makeRow(1, { origin: "typed", state: "draft" }), makeRow(2)],
            toDecide: [],
        });
        const real = window.fetch;
        let offline = false;
        window.fetch = vi.fn(async (url, init = {}) => {
            if (
                offline &&
                (init.method || "GET") === "GET" &&
                /\/runs\/r1\/rows$/.test(url.split("?")[0])
            ) {
                throw new TypeError("offline");
            }
            return real(url, init);
        });
        const { el, model } = await mount();
        await check(
            el.querySelector("tr.mf-row .ac-sticky-sel input[type=checkbox]"),
        );
        offline = true;
        fail.set("DELETE /runs/r1/rows/row-1", 409);
        await click(
            [...el.querySelectorAll(".mf-bulk button")].find(
                (b) => b.textContent.trim() === "Delete the typed rows",
            ),
        );
        expect(writes(calls)).toEqual(["DELETE /runs/r1/rows/row-1"]);
        expect(model.busy()).toBe(false);
    });

    it("keeps the newest rows when an older read of them answers last", async () => {
        const { world } = server({ state: "writing", toDecide: [] });
        const held = [];
        const real = window.fetch;
        let gate = false;
        window.fetch = vi.fn(async (url, init = {}) => {
            if (
                gate &&
                (init.method || "GET") === "GET" &&
                /\/runs\/r1\/rows$/.test(url.split("?")[0])
            ) {
                const snapshot = [...world.rows];
                return new Promise((resolve) =>
                    held.push(() => resolve(reply(200, { rows: snapshot }))),
                );
            }
            return real(url, init);
        });
        vi.useFakeTimers();
        fakeTimers = true;
        const { el } = await mount();
        expect(rowsShown(el)).toHaveLength(3);
        gate = true;
        world.state = "written";
        await vi.advanceTimersByTimeAsync(2000);
        await settle();
        expect(held).toHaveLength(1);
        world.rows = world.rows.filter((r) => r.id !== "row-1");
        await click(cellOf(el, 1, "files"));
        expect(held).toHaveLength(2);
        held[1]();
        await settle();
        held[0]();
        await settle();
        expect(rowsShown(el)).toHaveLength(2);
    });

    it("opens the instruments dialog for the families present and saves them with one request", async () => {
        const { calls, world } = server({
            rows: [
                makeRow(1),
                makeRow(2, {
                    cells: { ...makeRow(2).cells, technique: cell("xrf") },
                }),
            ],
            toDecide: [],
            options: { instruments: { xrf: "i9" } },
        });
        window.HTMLDialogElement.prototype.showModal = vi.fn(function () {
            this.open = true;
        });
        window.HTMLDialogElement.prototype.close = vi.fn(function () {
            this.open = false;
        });
        const { el } = await mount();
        calls.length = 0;
        const open = [...el.querySelectorAll("button")].find((b) =>
            /Choose instruments/.test(b.textContent),
        );
        await click(open);
        expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([]);
        const dialog = el.querySelector("dialog");
        expect(dialog.querySelectorAll("select")).toHaveLength(2);
        expect(dialog.textContent).toContain("FORS");
        expect(dialog.textContent).toContain("XRF");
        const instrumentPickers = pickers.filter((p) => p.graphids[0] === "gi");
        expect(instrumentPickers).toHaveLength(2);
        expect(instrumentPickers.map((p) => p.config().placeholder)).toEqual([
            "Choose an instrument",
            "Choose an instrument",
        ]);
        instrumentPickers.find((p) => p.value() === null).value("i1");
        calls.length = 0;
        await click(
            [...dialog.querySelectorAll("button")].find(
                (b) => b.textContent.trim() === "Save",
            ),
        );
        expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
            "PATCH /runs/r1/options",
        ]);
        expect(calls[0].body).toEqual({
            instruments: { fors: "i1", xrf: "i9" },
        });
        expect(world.options.instruments).toEqual({ fors: "i1", xrf: "i9" });
        expect(el.querySelector("dialog")).toBeNull();
    });

    describe("the sample checkbox", () => {
        const boxOf = (el, row) =>
            cellOf(el, row, "sample") && cellOf(el, row, "sample");
        const choiceOf = (el, row) =>
            cellOf(el, row, "sample")
                .closest(".ac-sample")
                .querySelector("select");
        const withSample = (row, value) => {
            row.cells.sample = cell(value);
            return row;
        };

        it("heads the column « Sample » and shows an empty or « no » cell as an unchecked box named after the row", async () => {
            server({
                rows: [makeRow(1), withSample(makeRow(2), false)],
                toDecide: [],
            });
            const { el } = await mount();
            expect(el.querySelector("thead").textContent).toContain("Sample");
            expect(el.querySelector("thead").textContent).not.toContain(
                "Sampling",
            );
            for (const n of [1, 2]) {
                expect(boxOf(el, n).type).toBe("checkbox");
                expect(boxOf(el, n).checked).toBe(false);
                expect(boxOf(el, n).getAttribute("aria-label")).toBe(
                    `Sample taken for FORS${n}`,
                );
            }
        });

        it("writes true for a checked box and false for an unchecked one, with one request each", async () => {
            const { calls, world } = server({ toDecide: [] });
            const { el } = await mount();
            calls.length = 0;
            await check(boxOf(el, 1), true);
            expect(writes(calls)).toEqual(["PATCH /runs/r1/rows/row-1"]);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                field: "sample",
                value: true,
            });
            expect(world.rows[0].cells.sample.value).toBe(true);
            expect(boxOf(el, 1).checked).toBe(true);
            calls.length = 0;
            await check(boxOf(el, 1), false);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                field: "sample",
                value: false,
            });
            expect(boxOf(el, 1).checked).toBe(false);
        });

        it("offers a select of the stored samples, « new sample » first, only when the box is checked and some exist", async () => {
            server({ rows: [withSample(makeRow(1), true), makeRow(2)] });
            const { el } = await mount();
            expect(choiceOf(el, 2)).toBeNull();
            const options = [...choiceOf(el, 1).querySelectorAll("option")];
            expect(options.map((o) => [o.value, o.textContent])).toEqual([
                ["yes", "new sample"],
                ["s1", "Sample one"],
            ]);
            expect(choiceOf(el, 1).value).toBe("yes");
        });

        it("has no select when the document holds no stored sample", async () => {
            const kept = TARGETS.samples;
            TARGETS.samples = [];
            try {
                server({ rows: [withSample(makeRow(1), true)] });
                const { el } = await mount();
                expect(boxOf(el, 1).checked).toBe(true);
                expect(choiceOf(el, 1)).toBeNull();
            } finally {
                TARGETS.samples = kept;
            }
        });

        it("sends the stored sample chosen, shows it checked, and goes back to a new one", async () => {
            const { calls } = server({
                rows: [withSample(makeRow(1), true)],
                toDecide: [],
            });
            const { el } = await mount();
            calls.length = 0;
            await type(choiceOf(el, 1), "s1");
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                field: "sample",
                value: { resource: "s1" },
            });
            expect(boxOf(el, 1).checked).toBe(true);
            expect(choiceOf(el, 1).value).toBe("s1");
            calls.length = 0;
            await type(choiceOf(el, 1), "yes");
            expect(calls.find((c) => c.method === "PATCH").body.value).toBe(
                true,
            );
        });

        it("disables the box of a fixed row and of a closed run, and writes nothing from them", async () => {
            const rows = [makeRow(1), makeRow(2)];
            rows[1].state = "written";
            const { calls } = server({ rows, toDecide: [] });
            const { el } = await mount();
            expect(boxOf(el, 1).disabled).toBe(false);
            expect(boxOf(el, 2).disabled).toBe(true);
            ko.removeNode(el);
            server({ rows: [makeRow(1)], state: "written", toDecide: [] });
            const closed = await mount();
            expect(boxOf(closed.el, 1).disabled).toBe(true);
            expect(writes(calls)).toEqual([]);
        });

        it("puts the box back when the server refuses the value", async () => {
            const { fail } = server({ toDecide: [] });
            const { el } = await mount();
            fail.set("PATCH /runs/r1/rows/row-1", 400);
            await check(boxOf(el, 1), true);
            expect(boxOf(el, 1).checked).toBe(false);
        });

        it("types the same two states for the selection: unchecked sends false, checked true, a stored sample its resource", async () => {
            const { calls } = server({ toDecide: [] });
            const { el } = await mount();
            const pick = async () => {
                const boxes = [
                    ...el.querySelectorAll(
                        "tr.mf-row .ac-sticky-sel input[type=checkbox]",
                    ),
                ];
                await check(boxes[0]);
                await check(boxes[1]);
                await click(
                    [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                        /Enter a value for the selection/.test(b.textContent),
                    ),
                );
                const form = el.querySelector(".ac-copy");
                await type(
                    form.querySelector("select:not([aria-label])"),
                    "sample",
                );
                return form;
            };
            let form = await pick();
            expect(
                form.querySelector(".ac-field input[type=checkbox]"),
            ).not.toBeNull();
            expect(form.querySelectorAll(".ac-field select")).toHaveLength(0);
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                rows: ["row-1", "row-2"],
                field: "sample",
                value: false,
            });
            form = el.querySelector(".ac-copy");
            expect(form).toBeNull();
            await click(
                [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                    /Enter a value for the selection/.test(b.textContent),
                ),
            );
            form = el.querySelector(".ac-copy");
            await type(
                form.querySelector("select:not([aria-label])"),
                "sample",
            );
            await click(form.querySelector(".ac-field input[type=checkbox]"));
            expect(form.querySelectorAll(".ac-field select")).toHaveLength(1);
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body.value).toBe(
                true,
            );
            await click(
                [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                    /Enter a value for the selection/.test(b.textContent),
                ),
            );
            form = el.querySelector(".ac-copy");
            await type(
                form.querySelector("select:not([aria-label])"),
                "sample",
            );
            await click(form.querySelector(".ac-field input[type=checkbox]"));
            await type(form.querySelector(".ac-field select"), "s1");
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body.value).toEqual({
                resource: "s1",
            });
        });
    });

    it("writes the history value from the run when the step is saved", async () => {
        server();
        const { form } = await mount();
        expect(form.complete()).toBe(true);
        await form.save();
        expect(form.value()).toEqual({ run_id: "r1", rows: 3, ready: 3 });
        expect(form.savedData()).toEqual({ run_id: "r1", rows: 3, ready: 3 });
    });

    it(
        "keeps its filter and page on the form across a rebuild of the step",
        { timeout: 20000 },
        async () => {
            server({
                rows: Array.from({ length: 150 }, (_, i) => makeRow(i + 1)),
                toDecide: [],
            });
            const first = await mount();
            first.model.search("fors1");
            await settle();
            const second = await mount({ seed: () => first.form });
            expect(second.model.search()).toBe("fors1");
        },
    );

    describe("the UX wave of the table", () => {
        const folio = (el) => el.querySelector("button.ac-cell");

        it("selects the text of an editor when it opens", async () => {
            server({ toDecide: [] });
            const { el } = await mount();
            await click(cellOf(el, 1, "code"));
            const input = el.querySelector(".ac-editor input");
            input.select = vi.fn();
            input.dispatchEvent(new Event("focus"));
            expect(input.select).toHaveBeenCalled();
        });

        it("edits a date in native date inputs and refuses a half-typed day, with a message and no request", async () => {
            const { calls } = server({ toDecide: [] });
            const { el } = await mount();
            await click(cellOf(el, 1, "date"));
            const inputs = [...el.querySelectorAll(".ac-editor input")];
            expect(inputs.map((i) => i.type)).toEqual(["date", "date"]);
            Object.defineProperty(inputs[0], "validity", {
                value: { badInput: true },
            });
            inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
            calls.length = 0;
            await submit(el.querySelector(".ac-editor"));
            expect(writes(calls)).toEqual([]);
            expect(el.querySelector(".ac-editor").textContent).toContain(
                "YYYY-MM-DD",
            );
        });

        it("offers no full Component form: the groups create a component inline", async () => {
            server();
            const { el } = await mount();
            expect(el.querySelector("#resource-creator-panel")).toBeNull();
            expect(el.querySelector(".ac-groups").textContent).not.toContain(
                "full form",
            );
        });

        it("gives the status badge its full text as a title and a tab stop", async () => {
            server();
            const { el } = await mount();
            const badge = el.querySelector("tr.mf-row .mf-badge");
            expect(badge.getAttribute("title")).toBe(badge.textContent.trim());
            expect(badge.getAttribute("tabindex")).toBe("0");
        });

        it("keeps the status word in the title of a failed row's badge, before its error", async () => {
            server({
                rows: [
                    makeRow(1, {
                        state: "failed",
                        error: { label: "The instrument is unknown." },
                    }),
                ],
            });
            const { el } = await mount();
            const badge = el.querySelector("tr.mf-row .mf-badge");
            const title = badge.getAttribute("title");
            expect(title).toContain(badge.textContent.trim());
            expect(title).toContain("The instrument is unknown.");
        });

        it("gives each value cell and header its full text as a title", async () => {
            server();
            const { el } = await mount();
            const cell = el.querySelector("tr.mf-row button.ac-cell");
            expect(cell.getAttribute("title")).toBe(
                cell.textContent.trim().replace(/^—$/, "—"),
            );
            const sort = el.querySelector("th .ac-sort");
            expect(sort.getAttribute("title")).toBe(
                sort.querySelector("span").textContent,
            );
        });

        it("gives each state chip its full text as a title", async () => {
            server();
            const { el } = await mount();
            const chips = [...el.querySelectorAll(".mf-chip")];
            expect(chips.length).toBeGreaterThan(1);
            for (const chip of chips) {
                expect(chip.getAttribute("title")).toBe(
                    chip.textContent.replace(/\s+/g, " ").trim(),
                );
            }
        });

        it("previews « Enter a value for the selection » over the selected rows as fill-down does", async () => {
            server();
            const { el } = await mount();
            const boxes = [
                ...el.querySelectorAll(
                    "tr.mf-row .ac-sticky-sel input[type=checkbox]",
                ),
            ];
            await check(boxes[0]);
            await check(boxes[1]);
            await click(
                [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                    /Enter a value for the selection/.test(b.textContent),
                ),
            );
            const form = el.querySelector(".ac-copy");
            await type(
                form.querySelector("select:not([aria-label])"),
                "technique",
            );
            await type(form.querySelector(".ac-field select"), "it-raman");
            await settle();
            expect(form.textContent).toMatch(/\d+ measurements? will change/);
        });

        it("gives every column of the grid a width class", async () => {
            const html = await read(
                "analysis-campaign-workflow/ac-table-step.htm",
            );
            const cols = html.match(/<col\b[^>]*>/g);
            expect(cols).toHaveLength(11);
            for (const col of cols) expect(col).toMatch(/class="ac-c-/);
        });

        it("hides no column of the grid and keeps the checkbox and code columns sticky", async () => {
            const html = await read(
                "analysis-campaign-workflow/ac-table-step.htm",
            );
            expect(html).not.toMatch(/<col\b[^>]*ac-hide-/);
            expect(html).toContain("ac-sticky-sel");
            expect(html).toMatch(/\? ' ac-sticky-code'/);
            server();
            const { el } = await mount();
            const heads = [...el.querySelectorAll(".ac-grid thead th")];
            expect(heads[0].classList.contains("ac-sticky-sel")).toBe(true);
            expect(heads[1].classList.contains("ac-sticky-code")).toBe(true);
            const cells = el.querySelectorAll(".ac-grid tbody tr.mf-row");
            expect(cells.length).toBeGreaterThan(0);
            expect(
                cells[0].children[1].classList.contains("ac-sticky-code"),
            ).toBe(true);
        });

        it("folds the component groups, open while a group waits for a choice", async () => {
            server();
            const { el } = await mount();
            const fold = el.querySelector(".ac-groups .mf-fold");
            expect(fold.textContent).toContain("Components to choose (1)");
            expect(fold.getAttribute("aria-expanded")).toBe("true");
            expect(el.querySelector(".ac-groups-table")).not.toBeNull();
            await click(fold);
            expect(fold.getAttribute("aria-expanded")).toBe("false");
            expect(el.querySelector(".ac-groups-table")).toBeNull();
        });

        it("starts the groups folded when none waits", async () => {
            server({
                toDecide: [],
                decided: [
                    {
                        key: "12r|red",
                        rows: ["k1", "k2"],
                        decision: { action: "document" },
                    },
                ],
                options: { components: { "12r|red": { action: "document" } } },
            });
            const { el } = await mount();
            const fold = el.querySelector(".ac-groups .mf-fold");
            expect(fold.getAttribute("aria-expanded")).toBe("false");
            expect(fold.textContent).toContain("all chosen");
        });

        it(
            "offers « Select all N measurements » once the page is selected, and selects them all",
            { timeout: 20000 },
            async () => {
                server({
                    rows: Array.from({ length: 120 }, (_, i) => makeRow(i + 1)),
                    toDecide: [],
                });
                const { el, model } = await mount();
                await check(el.querySelector("thead input[type=checkbox]"));
                const link = [...el.querySelectorAll(".mf-bulk button")].find(
                    (b) =>
                        b.textContent.includes("Select all 120 measurements"),
                );
                expect(link).toBeDefined();
                await click(link);
                expect(model.selected().size).toBe(120);
                expect(el.querySelector(".mf-bulk").textContent).toContain(
                    "120 measurements selected",
                );
            },
        );

        it("keeps the undo toast about fifteen seconds", async () => {
            server({ toDecide: [] });
            vi.useFakeTimers();
            fakeTimers = true;
            const { el } = await mount();
            await click(cellOf(el, 1, "code"));
            const input = el.querySelector(".ac-editor input");
            input.value = "NEW";
            input.dispatchEvent(new Event("input", { bubbles: true }));
            await submit(el.querySelector(".ac-editor"));
            expect(el.querySelector(".mf-toast")).not.toBeNull();
            await vi.advanceTimersByTimeAsync(12000);
            expect(el.querySelector(".mf-toast")).not.toBeNull();
            await vi.advanceTimersByTimeAsync(5000);
            expect(el.querySelector(".mf-toast")).toBeNull();
        });

        it("reads the rows again when the tab becomes visible", async () => {
            const { calls, world } = server({ toDecide: [] });
            const { el } = await mount();
            world.rows = [
                ...world.rows,
                makeRow(9, { origin: "typed", state: "draft", cells: {} }),
            ];
            calls.length = 0;
            Object.defineProperty(document, "visibilityState", {
                configurable: true,
                get: () => "visible",
            });
            document.dispatchEvent(new Event("visibilitychange"));
            await settle();
            expect(calls.some((c) => c.path === "/runs/r1/rows")).toBe(true);
            expect(rowsShown(el)).toHaveLength(4);
        });

        it("does not put an old value back when the rows read on returning to the tab arrive after a save", async () => {
            server({ toDecide: [] });
            const { el } = await mount();
            const original = window.fetch;
            let release;
            const gate = new Promise((resolve) => {
                release = resolve;
            });
            let held = false;
            window.fetch = vi.fn(async (url, init = {}) => {
                const rows =
                    (init.method || "GET") === "GET" &&
                    url.split("?")[0].endsWith("/runs/r1/rows");
                if (rows && !held) {
                    held = true;
                    const answer = await original(url, init);
                    const text = await answer.text();
                    await gate;
                    return { ...answer, text: async () => text };
                }
                return original(url, init);
            });
            Object.defineProperty(document, "visibilityState", {
                configurable: true,
                get: () => "visible",
            });
            document.dispatchEvent(new Event("visibilitychange"));
            await settle();
            await click(cellOf(el, 1, "code"));
            const input = el.querySelector(".ac-editor input");
            input.value = "NEW";
            input.dispatchEvent(new Event("input", { bubbles: true }));
            await submit(el.querySelector(".ac-editor"));
            release();
            await settle();
            expect(cellOf(el, 1, "code").textContent).toContain("NEW");
            window.fetch = original;
        });

        it("says what an incomplete row lacks", async () => {
            server({
                rows: [makeRow(1, { state: "draft", missing: ["date"] })],
                toDecide: [],
            });
            const { el } = await mount();
            expect(el.querySelector("tr.mf-row").textContent).toContain(
                "Incomplete: measurement date",
            );
        });

        it("offers the table to fill in while the run is editable, not once written", async () => {
            server({ toDecide: [] });
            const { el } = await mount();
            const link = el.querySelector("a[download]");
            expect(link.getAttribute("href")).toContain("/runs/r1/workbook");
            ko.removeNode(el);
            server({ toDecide: [], state: "written" });
            const closed = await mount();
            expect(closed.el.querySelector("a[download]")).toBeNull();
            expect(folio).toBeDefined();
        });
    });

    describe("the analysis type and the grouping of rows", () => {
        const boxes = (el) => [
            ...el.querySelectorAll(
                "tr.mf-row .ac-sticky-sel input[type=checkbox]",
            ),
        ];
        const groupButton = (el) =>
            [...el.querySelectorAll(".mf-bulk button")].find(
                (b) => b.textContent.trim() === "Group into one analysis",
            );
        const typed = (n, type, extra = {}) => makeRow(n, { type, ...extra });

        it("shows the type of each row, edits it in a native select and sends the field `type`", async () => {
            const { calls } = server({
                rows: [typed(1, "point"), typed(2, "macro_micro")],
                toDecide: [],
            });
            const { el } = await mount();
            expect(cellOf(el, 1, "kind").textContent).toContain(
                "Point measurement",
            );
            expect(cellOf(el, 2, "kind").textContent).toContain(
                "Macro/micro imaging",
            );
            await click(cellOf(el, 1, "kind"));
            const select = el.querySelector(".ac-editor select");
            expect([...select.options].map((o) => o.value)).toEqual([
                "point",
                "chemical_imaging",
                "macro_micro",
            ]);
            expect(select.value).toBe("point");
            await type(select, "chemical_imaging");
            calls.length = 0;
            await submit(el.querySelector(".ac-editor"));
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                field: "type",
                value: "chemical_imaging",
            });
        });

        it("does not open the type of a written row", async () => {
            server({
                rows: [typed(1, "point", { state: "written" })],
                toDecide: [],
            });
            const { el } = await mount();
            await click(cellOf(el, 1, "kind"));
            expect(el.querySelector(".ac-editor")).toBeNull();
        });

        it("offers the type in the bulk « Enter a value » form", async () => {
            const { calls } = server({
                rows: [typed(1, "point"), typed(2, "point")],
                toDecide: [],
            });
            const { el } = await mount();
            for (const box of boxes(el)) await check(box);
            const open = [...el.querySelectorAll(".mf-bulk button")].find((b) =>
                b.textContent.includes("Enter a value"),
            );
            await click(open);
            const form = el.querySelector(".ac-copy");
            await type(form.querySelector("select:not([aria-label])"), "type");
            await type(form.querySelector(".ac-field select"), "macro_micro");
            calls.length = 0;
            await submit(form);
            expect(calls.find((c) => c.method === "PATCH").body).toEqual({
                rows: ["row-1", "row-2"],
                field: "type",
                value: "macro_micro",
            });
        });

        it("says the positions were gathered and to check them at Location, only then", async () => {
            const { world } = server({
                rows: [typed(1, "point"), typed(2, "point")],
                toDecide: [],
            });
            world.gathered = true;
            const { el } = await mount();
            await check(boxes(el)[1]);
            await check(boxes(el)[0]);
            await click(groupButton(el));
            expect(el.querySelector(".mf-toast").textContent).toContain(
                "2 measurements grouped. Positions gathered: check them at « Location ».",
            );
        });

        it("groups two checked rows of one type, reloads, clears the selection and offers Undo, which separates", async () => {
            const { calls, world } = server({
                rows: [typed(1, "point"), typed(2, "point")],
                toDecide: [],
            });
            const { el } = await mount();
            expect(groupButton(el)).toBeUndefined();
            await check(boxes(el)[1]);
            await check(boxes(el)[0]);
            expect(groupButton(el).disabled).toBe(false);
            expect(groupButton(el).title).toContain("the first keeps its code");
            calls.length = 0;
            await click(groupButton(el));
            const post = calls.find((c) => c.path === "/runs/r1/decisions");
            expect(post.body).toEqual({
                kind: "group",
                action: "join",
                value: { rows: ["row-1", "row-2"] },
            });
            expect(rowsShown(el)).toHaveLength(1);
            expect(el.querySelector(".mf-bulk")).toBeNull();
            const toast = el.querySelector(".mf-toast");
            expect(toast.textContent).toContain("2 measurements grouped");
            calls.length = 0;
            await click(toast.querySelector("button"));
            const undo = calls.find((c) => c.path === "/runs/r1/decisions");
            expect(undo.body).toEqual({
                kind: "group",
                action: "separate",
                value: { row: "row-1" },
            });
            expect(world.rows[0].grouping).toBeNull();
        });

        it("keeps the button visible but disabled, with the reason, for rows of two types, a created row and two stored analyses", async () => {
            server({
                rows: [
                    typed(1, "point"),
                    typed(2, "macro_micro"),
                    typed(3, "point", { state: "written" }),
                    typed(4, "point", {
                        origin: "existing",
                        analysis_id: "a-4",
                    }),
                    typed(5, "point", {
                        origin: "existing",
                        analysis_id: "a-5",
                    }),
                ],
                toDecide: [],
            });
            const { el } = await mount();
            const only = async (...numbers) => {
                for (const box of boxes(el)) await check(box, false);
                for (const n of numbers) await check(boxes(el)[n - 1]);
            };
            await only(1, 2);
            expect(groupButton(el).disabled).toBe(true);
            expect(groupButton(el).title).toBe(
                "The checked measurements are not of the same analysis type.",
            );
            await only(1, 3);
            expect(groupButton(el).disabled).toBe(true);
            expect(groupButton(el).title).toBe(
                "A measurement already created cannot be grouped.",
            );
            await only(4, 5);
            expect(groupButton(el).disabled).toBe(true);
            expect(groupButton(el).title).toBe(
                "Two analyses already recorded cannot be grouped into one.",
            );
            await only(1, 4);
            expect(groupButton(el).disabled).toBe(false);
        });

        it("shows the server's refusal of a grouping", async () => {
            const { fail } = server({
                rows: [typed(1, "point"), typed(2, "point")],
                toDecide: [],
            });
            fail.set("group", true);
            const { el } = await mount();
            for (const box of boxes(el)) await check(box);
            await click(groupButton(el));
            expect(el.querySelector(".alert").textContent).toContain(
                "These measurements are not of the same type.",
            );
        });

        it("badges a grouped row with its file count and names, and separates it", async () => {
            const { calls } = server({
                rows: [
                    typed(1, "chemical_imaging", {
                        grouping: {
                            count: 3,
                            names: ["Fe.png", "Cu.png", "Pb.png"],
                            by: "folder",
                        },
                    }),
                    typed(2, "point"),
                ],
                toDecide: [],
            });
            const { el } = await mount();
            const badge = el.querySelector(".ac-grouped .mf-badge");
            expect(badge.textContent.trim()).toBe("3 files");
            expect(badge.title).toBe(
                "Grouped automatically (folder): Fe.png, Cu.png, Pb.png",
            );
            expect(el.querySelectorAll(".ac-grouped")).toHaveLength(1);
            calls.length = 0;
            await click(el.querySelector(".ac-grouped button"));
            expect(
                calls.find((c) => c.path === "/runs/r1/decisions").body,
            ).toEqual({
                kind: "group",
                action: "separate",
                value: { row: "row-1" },
            });
            expect(el.querySelector(".ac-grouped")).toBeNull();
            expect(el.querySelector(".mf-toast").textContent).toContain(
                "Files separated",
            );
        });

        it("sends the checked rows in the order the table shows and Undo separates the first", async () => {
            const { calls } = server({
                rows: [typed(1, "point"), typed(2, "point")],
                toDecide: [],
            });
            const { el } = await mount();
            const sort = el.querySelector("th .ac-sort");
            await click(sort);
            if (rowsShown(el)[0].textContent.includes("FORS1")) {
                await click(sort);
            }
            expect(rowsShown(el)[0].textContent).toContain("FORS2");
            for (const box of boxes(el)) await check(box);
            calls.length = 0;
            await click(groupButton(el));
            expect(
                calls.find((c) => c.path === "/runs/r1/decisions").body,
            ).toEqual({
                kind: "group",
                action: "join",
                value: { rows: ["row-2", "row-1"] },
            });
            calls.length = 0;
            await click(el.querySelector(".mf-toast button"));
            expect(
                calls.find((c) => c.path === "/runs/r1/decisions").body.value,
            ).toEqual({ row: "row-2" });
        });

        it("says why the button is disabled in small text beside it, and for a row added by hand", async () => {
            server({
                rows: [
                    typed(1, "point"),
                    typed(2, "point", { origin: "typed" }),
                ],
                toDecide: [],
            });
            const { el } = await mount();
            for (const box of boxes(el)) await check(box);
            expect(groupButton(el).disabled).toBe(true);
            const note = el.querySelector(".mf-bulk .text-muted.small");
            expect(note.textContent).toBe(
                "A measurement added by hand cannot be grouped.",
            );
        });

        it("keeps the type of a stored analysis read-only", async () => {
            server({
                rows: [typed(1, "point", { analysis_id: "a-1" })],
                toDecide: [],
            });
            const { el } = await mount();
            await click(cellOf(el, 1, "kind"));
            expect(el.querySelector(".ac-editor")).toBeNull();
        });

        it("shows the badge and Separate for a one-file group, and Undo of a folder separation posts forget", async () => {
            const { calls, world } = server({
                rows: [
                    typed(1, "chemical_imaging", {
                        grouping: { count: 1, names: ["Fe.png"], by: "hand" },
                    }),
                    typed(2, "chemical_imaging", {
                        grouping: {
                            count: 3,
                            names: ["Fe.png", "Cu.png", "Pb.png"],
                            by: "folder",
                        },
                    }),
                ],
                toDecide: [],
            });
            const { el } = await mount();
            expect(el.querySelectorAll(".ac-grouped")).toHaveLength(2);
            expect(el.querySelector(".ac-grouped button").title).toBe(
                "Undoes the grouping: each file becomes its own row again.",
            );
            calls.length = 0;
            await click(el.querySelectorAll(".ac-grouped button")[0]);
            expect(el.querySelector(".mf-toast button").style.display).toBe(
                "none",
            );
            await click(el.querySelector(".ac-grouped button"));
            const toast = el.querySelector(".mf-toast");
            expect(toast.textContent).toContain("Files separated");
            calls.length = 0;
            await click(toast.querySelector("button"));
            expect(
                calls.find((c) => c.path === "/runs/r1/decisions").body,
            ).toEqual({ kind: "group", forget: true, value: { row: "row-2" } });
            expect(world.rows[1].grouping.by).toBe("folder");
        });

        it("offers no Separate on a written row", async () => {
            server({
                rows: [
                    typed(1, "point", {
                        state: "written",
                        grouping: { count: 2, names: ["a", "b"], by: "hand" },
                    }),
                ],
                toDecide: [],
            });
            const { el } = await mount();
            expect(el.querySelector(".ac-grouped .mf-badge")).not.toBeNull();
            expect(el.querySelector(".ac-grouped button")).toBeNull();
        });
    });

    it("unmounts cleanly", async () => {
        server();
        const { el } = await mount();
        expect(() => ko.cleanNode(el)).not.toThrow();
    });
});
