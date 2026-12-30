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
const deposit = vi.hoisted(() => ({ options: null }));
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-deposit",
    async (original) => {
        const module = await original();
        return {
            ...module,
            createDeposit: (options) => {
                deposit.options = options;
                return module.createDeposit(options);
            },
        };
    },
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-data-step.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-data-step.htm"),
    }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-deposit.htm",
    async () => ({
        default: await read("measurement-files-workflow/mf-deposit.htm"),
    }),
);
vi.mock("bindings/select2-query", () => ({ default: {} }));
vi.mock("views/components/simple-switch", () => ({ default: {} }));
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-files-panel",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-settings-dialog",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-codes-dialog",
    () => ({ default: {} }),
);

import ko from "knockout";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignStores } from "utils/analysis-campaign/run-store";
import { resetReference } from "utils/measurement-files/reference";
import "./ac-data-step";

const pickerConfigs = [];
ko.bindingHandlers.select2Query = {
    init: (el, valueAccessor) => {
        const config = valueAccessor().select2Config;
        pickerConfigs.push(config);
        for (const { id, text } of config.data) {
            el.appendChild(new Option(text, id));
        }
        el.value = config.value();
        el.addEventListener("change", () => {
            if (config.onSelect) config.onSelect({ id: el.value });
            config.value(el.value);
        });
    },
};

ko.components.register("views/components/simple-switch", {
    viewModel: function (params) {
        this.value = params.value;
    },
    template: '<span class="fake-switch"></span>',
});
ko.components.register("ac-files-panel", {
    viewModel: function (params) {
        this.params = params;
        panelParams = params;
    },
    template: '<span class="fake-panel"></span>',
});

let panelParams = null;
const settle = async () => {
    for (let i = 0; i < 30; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const reply = (status, body) => ({
    ok: status < 400,
    status,
    text: async () => (body === undefined ? "" : JSON.stringify(body)),
});

const LIMITS = {
    request_files: 50,
    request_bytes: 1000000,
    zip_bytes: 1000000,
    file_bytes: 500000,
    run_files: 500,
    image_bytes: 900000,
    table_bytes: 400000,
};
const RUN = { id: "r1", state: "review", document_id: "d1", options: {} };
const ROWS = [
    {
        id: "a",
        kind: "point",
        files: [
            { id: "f1", name: "x1.mca", nature: "measure", outcome: "csv" },
            { id: "f2", name: "x1b.mca", nature: "measure", outcome: "csv" },
        ],
    },
    {
        id: "b",
        kind: "point",
        files: [
            { id: "f3", name: "x2.mca", nature: "measure", outcome: "csv" },
        ],
    },
];
const NOTICES = [
    {
        kind: "naming_rule",
        key: "files",
        rows: [],
        label: "File naming convention",
        detail: {
            examples: [
                {
                    name: "MS59_f1v_X_01.mca",
                    tokens: [{ piece: "MS59", meaning: "shelfmark" }],
                },
            ],
        },
    },
    {
        kind: "unknown_column",
        key: "<b>Couleur</b>",
        rows: [],
        label: "Unrecognised table column",
        detail: { table: "t.xlsx" },
    },
];
const TABLES = [
    {
        item: "i1",
        name: "t.xlsx",
        header_line: 1,
        line_numbers: [1, 2],
        lines: [
            ["Code", "<b>Couleur</b>"],
            ["X1", "rouge"],
        ],
        columns: [
            { header: "Code", key: "Code", field: "code", ignored: false },
            {
                header: "<b>Couleur</b>",
                key: "<b>Couleur</b>",
                field: null,
                ignored: false,
            },
        ],
        recognised: 1,
        total: 2,
    },
];

let calls;
let world;
const respond = (url, init = {}) => {
    const method = init.method || "GET";
    const body = init.body ? JSON.parse(init.body) : undefined;
    calls.push({ url, method, body });
    const path = url
        .replace("/api/analysis-batches/", "")
        .replace(/([?&])lang=en$/, "")
        .replace(/[?&]$/, "");
    if (/^runs\/r1(\?.*)?$/.test(path)) {
        if (world.gone) return reply(404);
        return reply(200, {
            run: world.run,
            counts: world.counts,
            rows: { total: world.rows.length, ready: world.rows.length },
            to_decide: world.items.length,
            ...(world.progress === undefined
                ? {}
                : { progress: world.progress }),
            ...(path.includes("with=limits") ? { limits: LIMITS } : {}),
        });
    }
    if (path === "runs/r1/to-decide") return reply(200, { items: world.items });
    if (path === "runs/r1/pages") {
        return reply(200, {
            export: world.exported || { zones: 0, matched: 0 },
        });
    }
    if (path === "runs/r1/tables") return reply(200, { tables: TABLES });
    if (path === "runs/r1/rows" && method === "GET") {
        return reply(200, { rows: world.rows });
    }
    if (path.startsWith("runs/r1/files?")) {
        return reply(200, { files: [], total: 2, page: 1, pages: 1 });
    }
    if (path === "runs/r1/decisions") {
        world.items = world.items.filter((i) => i.kind !== body.kind);
        return reply(200, { items: world.items });
    }
    if (path === "fields") return reply(200, world.fields || {});
    if (path === "techniques") return reply(200, world.techniques || {});
    if (path === "runs/r1/prepare") {
        world.run = { ...world.run, state: "preparing" };
        world.afterPrepare?.();
        return reply(202, { state: "preparing" });
    }
    if (path === "runs/r1/options") {
        world.run = {
            ...world.run,
            options: { ...world.run.options, ...body },
        };
        return reply(200, { run: world.run });
    }
    if (path === "runs/r1/rows") return reply(201, { row: { id: "z" } });
    return reply(200, {});
};

class FakeAlert {
    constructor(type, title, text) {
        Object.assign(this, { type, title, text });
    }
}

const mount = async (shared = null) => {
    calls = [];
    window.fetch = vi.fn(async (url, init) => respond(url, init));
    const form = {
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(null),
        error: ko.observable(null),
        dirty: ko.observable(false),
        AlertViewModel: FakeAlert,
    };
    const api = createCampaignApi({
        transactionReverseUrl: (id) => "/tx/" + id,
    });
    const runStore = shared || campaignStores(api);
    const goToStep = vi.fn();
    const pageVm = { alert: vi.fn() };
    const el = document.createElement("div");
    el.innerHTML =
        '<ac-data-step params="form: form, pageVm: pageVm, runStore: runStore, goToStep: goToStep"></ac-data-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form, runStore, goToStep, pageVm }, el);
    await settle();
    return { el, form, goToStep, runStore };
};

const requests = () =>
    calls.map(
        (c) =>
            `${c.method} ${c.url
                .replace("/api/analysis-batches/", "")
                .replace(/([?&])lang=en$/, "")
                .replace(/[?&]$/, "")}`,
    );
const press = async (el, text) => {
    const button = [...el.querySelectorAll("button")].find(
        (b) => b.textContent.trim() === text,
    );
    expect(button, text).toBeTruthy();
    button.click();
    await settle();
    return button;
};

describe("the Data step of the analysis campaign", () => {
    beforeEach(() => {
        world = {
            run: RUN,
            counts: {
                measure: 3,
                image: 0,
                table: 1,
                annotations: 0,
                set_aside: 0,
            },
            rows: ROWS,
            items: NOTICES,
        };
    });
    afterEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("enters a read run with six reads, shows what was understood and completes", async () => {
        const { el, form } = await mount();
        expect(requests()).toEqual([
            "GET runs/r1?with=limits",
            "GET runs/r1/to-decide",
            "GET runs/r1/tables",
            "GET runs/r1/rows",
            "GET runs/r1/files?page=1&unplaced=1",
            "GET runs/r1/files?page=1&aside=1",
        ]);
        expect(el.textContent).toContain("4 files read · 2 measurements found");
        expect(el.textContent).toContain("3 readable spectra");
        expect(el.textContent).toContain(
            "2 measurements (1 with several spectra)",
        );
        expect(el.textContent).toContain("2 points to resolve");
        expect(el.textContent).toContain("File naming convention");
        expect(form.complete()).toBe(true);
        expect(form.savedData()).toEqual({ run_id: "r1", files: 4, rows: 2 });
    });

    it("says how many positions an Annotate-On export gave, and reads the pages only then", async () => {
        world.counts = { ...world.counts, annotations: 1 };
        world.exported = { zones: 4, matched: 3 };
        const { el } = await mount();
        expect(requests()).toContain("GET runs/r1/pages");
        expect(el.textContent).toContain(
            "4 positions in the export, 3 on a page of this document",
        );
    });

    it("reads the decisions, the rows and the files again after another step wrote to the run", async () => {
        const first = await mount();
        await first.runStore("r1").api.setCell("r1", "a", "code", "X2");
        ko.removeNode(first.el);
        await mount(first.runStore);
        expect(requests()).toEqual([
            "GET runs/r1",
            "GET runs/r1/to-decide",
            "GET runs/r1/tables",
            "GET runs/r1/rows",
            "GET runs/r1/files?page=1&unplaced=1",
            "GET runs/r1/files?page=1&aside=1",
        ]);
    });

    it("shows text from a table as text, never as markup", async () => {
        const { el } = await mount();
        expect(el.querySelector("b")).toBeNull();
        expect(el.textContent).toContain("<b>Couleur</b>");
    });

    it("sends one decision and re-reads the rows and the counts, not the tables", async () => {
        const { el } = await mount();
        calls.length = 0;
        await press(el, "Confirm");
        expect(requests()).toEqual(
            [
                "POST runs/r1/decisions",
                "GET runs/r1?with=",
                "GET runs/r1/rows",
                "GET runs/r1/files?page=1&unplaced=1",
                "GET runs/r1/files?page=1&aside=1",
            ].map((r) => r.replace("?with=", "")),
        );
        expect(calls[0].body).toEqual({
            kind: "naming_rule",
            key: "files",
            action: "confirm",
        });
        expect(el.textContent).toContain("1 point resolved");
        expect(el.textContent).not.toContain("File naming convention");
    });

    it("lists after a reload every answer the campaign holds and withdraws one", async () => {
        world.items = [];
        world.run = {
            ...RUN,
            options: {
                same_name: "join",
                naming_rule_confirmed: true,
                excluded_words: ["Lettrine"],
            },
        };
        const { el } = await mount();
        expect(el.textContent).toContain("3 points resolved");
        const toggle = [...el.querySelectorAll("button")].find(
            (b) => b.textContent.trim() === "Show resolved points",
        );
        toggle.click();
        await settle();
        expect(el.textContent).toContain("Single measurement");
        expect(el.textContent).toContain("Lettrine");
        calls.length = 0;
        const withdraw = [...el.querySelectorAll("button")].find((b) =>
            b.textContent.includes("Remove this answer"),
        );
        withdraw.click();
        await settle();
        expect(calls[0].body).toEqual({
            kind: "same_name",
            key: "files",
            forget: true,
        });
    });

    it("names the technique of a resolved answer by its label on the first load, with nothing left to decide", async () => {
        resetReference();
        world.items = [];
        world.fields = { families: { xrf: { en: "XRF" } } };
        world.techniques = {
            items: [
                {
                    id: "t-xrf",
                    family: "xrf",
                    labels: { en: "X-ray fluorescence" },
                },
            ],
        };
        world.run = { ...RUN, options: { techniques: { xrf: "t-xrf" } } };
        const { el } = await mount();
        [...el.querySelectorAll("button")]
            .find((b) => b.textContent.trim() === "Show resolved points")
            .click();
        await settle();
        expect(el.textContent).toContain("XRF → X-ray fluorescence");
        expect(el.textContent).not.toContain("t-xrf");
    });

    it("lists the answer given to a same-measurement question and withdraws it", async () => {
        world.items = [];
        world.run = {
            ...RUN,
            options: {
                pairs: { "a.txt | b.txt": { action: "separate", value: null } },
            },
        };
        const { el } = await mount();
        [...el.querySelectorAll("button")]
            .find((b) => b.textContent.trim() === "Show resolved points")
            .click();
        await settle();
        expect(el.textContent).toContain(
            "a.txt, b.txt → Different measurements",
        );
        calls.length = 0;
        [...el.querySelectorAll("button")]
            .find((b) => b.textContent.includes("Remove this answer"))
            .click();
        await settle();
        expect(calls[0].body).toEqual({
            kind: "ambiguous_pair",
            key: "a.txt | b.txt",
            forget: true,
        });
    });

    it("words a technique question with the label of its family", async () => {
        world.fields = { families: { ftir: { en: "FTIR" } } };
        world.items = [
            {
                kind: "technique",
                key: "ftir",
                rows: [],
                label: "Which technique?",
                detail: { candidates: [] },
            },
        ];
        const { el } = await mount();
        expect(el.textContent).toContain("corresponds to « FTIR »");
    });

    it("offers the candidate techniques in a searchable list, in the order sent, answered by the same button", async () => {
        world.fields = { families: { ftir: { en: "FTIR" } } };
        world.items = [
            {
                kind: "technique",
                key: "ftir",
                rows: [],
                label: "Which technique?",
                detail: {
                    candidates: [
                        { id: "t-b", labels: { en: "Beta" } },
                        { id: "t-a", labels: { en: "Alpha" } },
                    ],
                },
            },
        ];
        pickerConfigs.length = 0;
        const { el } = await mount();
        const select = el.querySelector(
            'select[aria-label="Reference technique"]',
        );
        const config = pickerConfigs.find(
            (c) => c.placeholder === "Choose a technique…",
        );
        expect(config.minimumResultsForSearch).toBe(0);
        expect(config.data).toEqual([
            { id: "", text: "" },
            { id: "t-b", text: "Beta" },
            { id: "t-a", text: "Alpha" },
        ]);
        expect(select.closest(".ac-pick")).not.toBeNull();
        select.value = "t-a";
        select.dispatchEvent(new Event("change"));
        await settle();
        calls.length = 0;
        await press(el, "Choose");
        expect(calls.find((c) => c.method === "POST").body).toMatchObject({
            kind: "technique",
            key: "ftir",
            action: "choose",
            value: "t-a",
        });
    });

    it("keeps the searchable list of a decision in place when another decision is answered", async () => {
        world.fields = { families: { ftir: { en: "FTIR" } } };
        world.items = [
            ...NOTICES.slice(0, 1),
            {
                kind: "technique",
                key: "ftir",
                rows: [],
                label: "Which technique?",
                detail: {
                    candidates: [{ id: "t-a", labels: { en: "Alpha" } }],
                },
            },
        ];
        const { el } = await mount();
        const picker = () =>
            el.querySelector('select[aria-label="Reference technique"]');
        const before = picker();
        expect(before).not.toBeNull();
        await press(el, "Confirm");
        expect(el.textContent).not.toContain("File naming convention");
        expect(picker()).toBe(before);
    });

    it("disables the searchable list of a decision while the run is not editable", async () => {
        world.run = { ...RUN, state: "done" };
        world.items = NOTICES;
        const { el } = await mount();
        const select = el.querySelector(
            'select[aria-label="Field of the column"]',
        );
        expect(select === null || select.disabled).toBe(true);
    });

    it("closes the error of a refused decision with its Close button", async () => {
        const { el } = await mount();
        const working = window.fetch;
        window.fetch = vi.fn(async (url, init) =>
            init && init.method === "POST" && /decisions(\?|$)/.test(url)
                ? reply(409, { error: "busy", message: "Busy." })
                : working(url, init),
        );
        await press(el, "Confirm");
        const alert = el.querySelector(".mf-alert");
        expect(alert.textContent).toContain("Busy");
        alert.querySelector(".close").click();
        await settle();
        expect(alert.style.display).toBe("none");
        expect(alert.querySelector(".close")).toBeNull();
    });

    it("maps a column only once a field is chosen, and re-reads the tables", async () => {
        const { el } = await mount();
        const associate = [...el.querySelectorAll("button")].find(
            (b) => b.textContent.trim() === "Associate",
        );
        expect(associate.disabled).toBe(true);
        const select = el.querySelector(
            'select[aria-label="Field of the column"]',
        );
        select.value = "word";
        select.dispatchEvent(new Event("change"));
        await settle();
        expect(associate.disabled).toBe(false);
        calls.length = 0;
        associate.click();
        await settle();
        expect(calls[0].body).toEqual({
            kind: "unknown_column",
            key: "<b>Couleur</b>",
            action: "map",
            value: "word",
        });
        expect(requests()).toContain("GET runs/r1/tables");
    });

    it("reads collected files: prepare, one poll tick, then the results and the saved value", async () => {
        world.run = { ...RUN, state: "collecting" };
        world.rows = [];
        world.items = [];
        world.counts = { ...world.counts, total: undefined, table: 0 };
        world.afterPrepare = () => {
            world.after = true;
        };
        const { el, form } = await mount();
        expect(el.textContent).toContain("3 files received");
        world.rows = ROWS;
        const originalRespond = window.fetch;
        calls.length = 0;
        window.fetch = vi.fn(async (url, init) => {
            if (world.after && /runs\/r1$/.test(url)) {
                world.run = { ...RUN, state: "review" };
            }
            return originalRespond(url, init);
        });
        await press(el, "Read the files");
        const names = requests();
        expect(names[0]).toBe("POST runs/r1/prepare");
        expect(names.filter((n) => n === "GET runs/r1")).toHaveLength(2);
        expect(form.savedData().rows).toBe(2);
        expect(form.complete()).toBe(true);
    });

    describe("the reading bar", () => {
        const bar = (el) => el.querySelector(".mf-reading .progress-bar");

        it("says how far the reading is and fills the bar by it", async () => {
            world.run = { ...RUN, state: "preparing" };
            world.progress = {
                queued: 1,
                claimed: 1,
                prepared: 1,
                written: 0,
                failed: 1,
                total: 4,
            };
            const { el } = await mount();
            expect(el.querySelector(".mf-reading strong").textContent).toBe(
                "Reading: 2 / 4 files",
            );
            expect(bar(el).style.width).toBe("50%");
            expect(bar(el).getAttribute("aria-valuenow")).toBe("50");
            expect(bar(el).classList.contains("ac-bar-full")).toBe(false);
        });

        it("keeps the indeterminate bar and its sentence without progress or with a zero total", async () => {
            world.run = { ...RUN, state: "preparing" };
            for (const progress of [undefined, null, { total: 0 }]) {
                world.progress = progress;
                const { el } = await mount();
                expect(el.querySelector(".mf-reading strong").textContent).toBe(
                    "Reading 4 files on the server…",
                );
                expect(bar(el).classList.contains("ac-bar-full")).toBe(true);
                expect(bar(el).getAttribute("aria-valuenow")).toBe("100");
                [...document.body.childNodes].forEach((node) =>
                    ko.removeNode(node),
                );
            }
        });
    });

    it("shows a run being written read-only, with the way to the creation step", async () => {
        world.run = { ...RUN, state: "writing" };
        const { el, goToStep } = await mount();
        expect(el.textContent).toContain(
            "The campaign is being created: this step can no longer be modified.",
        );
        const buttons = [...el.querySelectorAll("button")].filter((b) =>
            ["Associate", "Ignore", "Confirm"].includes(b.textContent.trim()),
        );
        expect(buttons.length).toBeGreaterThan(0);
        expect(buttons.every((b) => b.disabled)).toBe(true);
        await press(el, "Go to « Review and create »");
        expect(goToStep).toHaveBeenCalledWith("ac-create");
        expect(calls.filter((c) => c.method !== "GET")).toEqual([]);
    });

    it("says a deleted run is gone and sends back to the document", async () => {
        world.gone = true;
        const { el, goToStep, form } = await mount();
        expect(el.textContent).toContain("no longer exists");
        expect(form.complete()).toBe(false);
        await press(el, "Go to « Document »");
        expect(goToStep).toHaveBeenCalledWith("ac-document");
    });

    it("sends only the option that changed when the switch is turned", async () => {
        const { el } = await mount();
        const model = ko.dataFor(el.querySelector("div"));
        calls.length = 0;
        model.includeExisting(true);
        await settle();
        const patch = calls.find((c) => c.method === "PATCH");
        expect(patch.body).toEqual({ include_existing: true });
        expect(requests()).toContain("GET runs/r1/to-decide");
    });

    it("adds a measurement by hand and goes to the table step", async () => {
        const { el, goToStep } = await mount();
        await press(el, "Add a measurement");
        expect(calls.find((c) => c.method === "POST").url).toMatch(
            /rows\?lang=en$/,
        );
        expect(goToStep).toHaveBeenCalledWith("ac-table");
    });

    it("offers the table to fill in as a download of the workbook route, with its help sentence", async () => {
        const { el } = await mount();
        const link = [...el.querySelectorAll("a")].find((a) =>
            a.textContent.includes("Download the data-entry workbook"),
        );
        expect(link).toBeTruthy();
        expect(link.getAttribute("href")).toBe(
            "/api/analysis-batches/runs/r1/workbook",
        );
        expect(link.hasAttribute("download")).toBe(true);
        expect(el.textContent).toContain(
            "Complete it, save it in .xlsx format and upload it here.",
        );
        expect(calls.filter((c) => c.url.includes("workbook"))).toEqual([]);
    });

    it("offers the blank table before any reading, next to the drop zone", async () => {
        world.run = { ...RUN, state: "collecting" };
        world.rows = [];
        world.items = [];
        world.counts = { ...world.counts, table: 0, measure: 0 };
        const { el } = await mount();
        const link = [...el.querySelectorAll("a")].find((a) =>
            a.textContent.includes("Download the data-entry workbook"),
        );
        expect(link).toBeTruthy();
        expect(
            link.closest(".mf-block").querySelector(".mf-dropwrap"),
        ).toBeTruthy();
    });

    it("hides the table to fill in once the run is closed", async () => {
        world.rows = ROWS;
        world.run = { ...RUN, state: "written" };
        const closed = await mount();
        expect(closed.el.textContent).not.toContain(
            "Download the data-entry workbook",
        );
    });

    it("reads by itself when an upload ends and files wait", async () => {
        world.run = { ...RUN, state: "collecting" };
        world.rows = [];
        world.items = [];
        await mount();
        calls.length = 0;
        await deposit.options.onSent();
        await settle();
        expect(requests()).toContain("POST runs/r1/prepare");
    });

    it("does not read when the upload left nothing new to read", async () => {
        await mount();
        calls.length = 0;
        await deposit.options.onSent();
        await settle();
        expect(requests()).not.toContain("POST runs/r1/prepare");
    });

    it("keeps an answer on this campaign unless « Remember » is ticked", async () => {
        const { el } = await mount();
        await press(el, "Confirm");
        expect(calls.find((c) => c.method === "POST").body).not.toHaveProperty(
            "remember",
        );
        world.items = NOTICES;
        const again = await mount();
        const box = [...again.el.querySelectorAll("label")].find((l) =>
            l.textContent.includes("Remember for my next campaigns"),
        );
        box.querySelector("input").click();
        const select = again.el.querySelector(
            'select[aria-label="Field of the column"]',
        );
        select.value = "word";
        select.dispatchEvent(new Event("change"));
        await settle();
        calls.length = 0;
        await press(again.el, "Associate");
        expect(calls.find((c) => c.method === "POST").body.remember).toBe(true);
    });

    it("opens the files panel on the list a line names", async () => {
        world.counts = { ...world.counts, set_aside: 0 };
        const { el } = await mount();
        await press(el, "File list…");
        expect(el.querySelector(".fake-panel")).toBeTruthy();
    });

    it("reads the tables again when the files panel removed or restored one", async () => {
        const { el } = await mount();
        await press(el, "File list…");
        calls.length = 0;
        await panelParams.store.api.decideFiles("r1", "aside", ["t1"]);
        await panelParams.onChanged();
        await settle();
        expect(requests()).toContain("GET runs/r1/tables");
    });
});
