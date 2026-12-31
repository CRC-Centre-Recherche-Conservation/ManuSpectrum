import { forget, markNew } from "utils/measurement-files/new-workflows";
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
            iiif_manifest_v3: (id) => `/iiif/v3/manifest/${id}`,
            analysis_document_image: (id) =>
                `/api/analysis-batches/documents/${id}/image`,
        },
    },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-document-step.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-document-step.htm"),
    }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-document-image.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-document-image.htm"),
    }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-document-picker.htm",
    async () => ({
        default: await read(
            "measurement-files-workflow/mf-document-picker.htm",
        ),
    }),
);
vi.mock("bindings/select2-query", () => ({ default: {} }));
vi.mock("views/components/simple-switch", () => ({ default: {} }));
vi.mock("utils/resource", () => ({
    default: {
        lookupResourceInstanceData: async (id) => ({
            _source: { displayname: `Name of ${id}` },
        }),
    },
}));
const pickers = vi.hoisted(() => []);
vi.mock("viewmodels/resource-instance-select", async () => {
    const ko = (await import("knockout")).default;
    return {
        default: function (params) {
            pickers.push(params);
            this.value = params.value;
            this.select2Config = {};
            this.graphLookup = {};
            this.newResourceInstance = ko.observable(null);
        },
    };
});

import ko from "knockout";
import { campaignStores } from "utils/analysis-campaign/run-store";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { resetReference } from "utils/measurement-files/reference";
import "./ac-document-step";

const fieldsExtra = {};
const UUID = "0a1b2c3d-0000-4000-8000-000000000001";

ko.components.register("views/components/simple-switch", {
    viewModel: function (params) {
        this.value = params.value;
        this.label = params.config.label;
        this.subtitle = params.config.subtitle;
    },
    template:
        '<span class="fake-switch"><b data-bind="text: label"></b><i data-bind="text: subtitle"></i></span>',
});

const settle = async () => {
    for (let i = 0; i < 25; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const reply = (status, body) => ({
    ok: status < 400,
    status,
    text: async () => (body === undefined ? "" : JSON.stringify(body)),
});

const RUN = {
    id: "r1",
    state: "collecting",
    document_id: "d1",
    project_id: null,
    options: {},
};

const onceSaved = (el) =>
    [...el.querySelectorAll("p.help-block")].find((p) =>
        p.textContent.includes("once this step is saved"),
    );

/** A fake server: `run` is what GET/POST/PATCH of the run answer. */
const server = ({
    run = RUN,
    counts = { total: 0 },
    image = { state: "none", views: null },
    manifest = 404,
    existing = false,
    documentManifest = null,
} = {}) => {
    const calls = [];
    let attached = false;
    window.fetch = vi.fn(async (url, init = {}) => {
        const method = init.method || "GET";
        const body = init.body ? JSON.parse(init.body) : undefined;
        calls.push({ url, method, body });
        if (/analysis-batches\/fields/.test(url)) {
            return reply(200, {
                project: { graphids: ["pg"] },
                operators: { graphids: ["og"] },
                place: { graphids: ["plg"] },
                ...fieldsExtra,
            });
        }
        if (/documents\/[^/]+\/image$/.test(url)) {
            return typeof image === "number" ? reply(image) : reply(200, image);
        }
        if (/runs\/r1\/document-manifest$/.test(url) && documentManifest) {
            if (method === "POST") {
                attached = true;
                return reply(200, {
                    state: "attached",
                    manifest: "/manifest/m",
                    views: 1,
                    placeable: 1,
                });
            }
            return reply(
                200,
                attached
                    ? { state: "attached", views: 1, manifest: "/manifest/m" }
                    : documentManifest,
            );
        }
        if (/\/iiif\/v3\/manifest\//.test(url)) {
            return manifest === 200 || attached
                ? reply(200, {
                      items: [{ type: "Canvas", id: "c1", label: {} }],
                  })
                : reply(manifest);
        }
        if (/runs\/r1\/options$/.test(url)) {
            return reply(200, {
                run: { ...run, options: { ...run.options, ...body } },
            });
        }
        if (/runs\/r1$/.test(url))
            return reply(200, { run, counts, rows: { total: 0, ready: 0 } });
        if (/analysis-batches\/runs$/.test(url)) {
            const options = existing
                ? run.options
                : { ...run.options, ...(body?.options || {}) };
            return reply(200, { run: { ...run, options } });
        }
        return reply(200, {});
    });
    return calls;
};

class FakeAlert {
    constructor(type, title, text) {
        Object.assign(this, { type, title, text });
    }
}

const mount = async ({ seed = (f) => f, search = "" } = {}) => {
    window.history.replaceState(null, "", `/${search}`);
    const form = seed({
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(null),
        error: ko.observable(null),
        dirty: ko.observable(false),
        AlertViewModel: FakeAlert,
    });
    const api = createCampaignApi({
        transactionReverseUrl: (id) => "/tx/" + id,
    });
    const runStore = campaignStores(api);
    const pageVm = { alert: vi.fn() };
    const el = document.createElement("div");
    el.innerHTML =
        '<ac-document-step params="form: form, pageVm: pageVm, runStore: runStore"></ac-document-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form, runStore, pageVm }, el);
    await settle();
    return { el, form, pageVm, runStore };
};

const SAVED = {
    run_id: "r1",
    document_id: "d1",
    document_name: "Doc",
    project_id: null,
};

describe("the Document step of the analysis campaign", () => {
    beforeEach(() => {
        pickers.length = 0;
    });
    afterEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("tells the photo panel the image limit the server states", async () => {
        resetReference();
        fieldsExtra.image_max_bytes = 40 * 1024 * 1024;
        try {
            server({
                documentManifest: { state: "none", transaction_id: "tx" },
            });
            const { el } = await mount({
                seed: (f) => (f.value(SAVED), f.savedData(SAVED), f),
            });
            expect(el.textContent).toContain(
                "JPEG, PNG or TIFF, 40 MB at most each.",
            );
        } finally {
            delete fieldsExtra.image_max_bytes;
            resetReference();
        }
    });

    it("mounts the shared picker with no status card and no status request", async () => {
        const calls = server();
        const { el } = await mount({
            seed: (f) => {
                f.value(SAVED);
                return f;
            },
            search: "",
        });
        expect(el.querySelectorAll(".form-group").length).toBeGreaterThan(2);
        expect(el.querySelector(".mf-state-card")).toBeNull();
        expect(calls.filter((c) => /\/status/.test(c.url))).toHaveLength(0);
    });

    it("mounts Arches' resource-instance-select for operators (multiple) and place with the graph ids of fields", async () => {
        server();
        await mount();
        const byGraph = Object.fromEntries(
            pickers.map((p) => [p.graphids[0], p]),
        );
        expect(byGraph.pg.multiple).toBe(false);
        expect(byGraph.og.multiple).toBe(true);
        expect(byGraph.og.allowInstanceCreation).toBe(true);
        expect(byGraph.og.onlyManageResourceIds).toBe(true);
        expect(byGraph.plg.multiple).toBe(false);
        expect(byGraph.plg.allowInstanceCreation).toBe(true);
    });

    it("gives the place and operators pickers a placeholder that names what to pick", async () => {
        server();
        await mount();
        const byGraph = Object.fromEntries(
            pickers.map((p) => [p.graphids[0], p]),
        );
        expect(byGraph.plg.config().placeholder).toBe("Choose the place");
        expect(byGraph.og.config().placeholder).toBe("Choose the operators");
    });

    it("saves a new run with the options and writes exactly the measurement history value", async () => {
        const calls = server();
        const { form, el } = await mount();
        const model = ko.dataFor(el.querySelector(".mf-col"));
        model.documentId("d1");
        model.documentName("Doc");
        model.dateStart("2026-02-11");
        model.dateEnd("2026-02-12");
        model.operators(["op1", "op2"]);
        model.place("pl1");
        model.embargo(true);
        await form.save();
        const create = calls.filter(
            (c) => c.method === "POST" && /runs$/.test(c.url),
        );
        expect(create).toHaveLength(1);
        expect(create[0].body).toEqual({
            workflow_id: "r1",
            document_id: "d1",
            project_id: null,
            language: "en",
            options: {
                date_start: "2026-02-11",
                date_end: "2026-02-12",
                operators: ["op1", "op2"],
                place: "pl1",
                embargo: true,
            },
        });
        expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(0);
        expect(form.savedData()).toEqual(SAVED);
        expect(form.value()).toEqual(SAVED);
        expect(form.complete()).toBe(true);
    });

    it("moves the existing run and patches only the options that differ", async () => {
        const calls = server({
            run: { ...RUN, options: { place: "pl0", embargo: false } },
            existing: true,
        });
        const { form, el } = await mount({
            seed: (f) => {
                f.value(SAVED);
                f.savedData(SAVED);
                return f;
            },
        });
        const model = ko.dataFor(el.querySelector(".mf-col"));
        expect(model.place()).toBe("pl0");
        model.place("pl1");
        await form.save();
        const posts = calls.filter((c) => c.method === "POST");
        expect(posts).toHaveLength(1);
        const patch = calls.filter((c) => c.method === "PATCH");
        expect(patch).toHaveLength(1);
        expect(patch[0].body).toEqual({ place: "pl1" });
    });

    it("marks the step dirty when an option changes after loading, not when the run fills them", async () => {
        server({ run: { ...RUN, options: { embargo: true } } });
        const { form, el } = await mount({
            seed: (f) => {
                f.value(SAVED);
                f.savedData(SAVED);
                return f;
            },
        });
        expect(form.dirty()).toBe(false);
        ko.dataFor(el.querySelector(".mf-col")).dateStart("2026-02-11");
        expect(form.dirty()).toBe(true);
    });

    it("refuses a span that ends before it starts and says so", async () => {
        const calls = server();
        const { form, el, pageVm } = await mount();
        const model = ko.dataFor(el.querySelector(".mf-col"));
        model.documentId("d1");
        model.dateStart("2026-02-12");
        model.dateEnd("2026-02-11");
        await settle();
        expect(el.textContent).toContain(
            "The end date is before the start date.",
        );
        await form.save();
        expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
        expect(pageVm.alert).toHaveBeenCalledOnce();
        expect(form.complete()).toBe(false);
    });

    it("uses native date inputs, and refuses a day the browser could not read", async () => {
        const calls = server();
        const { form, el, pageVm } = await mount();
        const model = ko.dataFor(el.querySelector(".mf-col"));
        model.documentId("d1");
        const [from] = el.querySelectorAll("input[type=date]");
        expect(from).toBeTruthy();
        Object.defineProperty(from, "validity", {
            value: { badInput: true },
        });
        from.dispatchEvent(new Event("input", { bubbles: true }));
        await settle();
        expect(el.textContent).toContain(
            "Type the date as YYYY-MM-DD, for example 2026-05-01.",
        );
        await form.save();
        expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
        expect(pageVm.alert).toHaveBeenCalledOnce();
    });

    it("refuses a day that is not a real one", async () => {
        const calls = server();
        const { form, el } = await mount();
        const model = ko.dataFor(el.querySelector(".mf-col"));
        model.documentId("d1");
        model.dateStart("2026-02-30");
        await settle();
        expect(el.textContent).toContain("Type the date as YYYY-MM-DD");
        await form.save();
        expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
    });

    it("shows the lock after a deposit: Document and Project locked, options still open", async () => {
        server({
            run: { ...RUN, options: { place: "pl0" } },
            counts: { total: 3 },
        });
        const { el } = await mount({
            seed: (f) => {
                f.value(SAVED);
                f.savedData(SAVED);
                return f;
            },
        });
        const model = ko.dataFor(el.querySelector(".mf-col"));
        expect(model.locked()).toBe(true);
        expect(model.optionsLocked()).toBe(false);
        expect(
            [...el.querySelectorAll(".mf-note")].find((n) =>
                n.textContent.includes("« Delete » deletes this campaign."),
            ).style.display,
        ).not.toBe("none");
        expect(
            [...el.querySelectorAll(".mf-note")].find((n) =>
                n.textContent.includes("deletes this import"),
            ).style.display,
        ).toBe("none");
    });

    it("locks the options too once the run is written", async () => {
        server({ run: { ...RUN, state: "written" }, counts: { total: 3 } });
        const { el } = await mount({
            seed: (f) => {
                f.value(SAVED);
                f.savedData(SAVED);
                return f;
            },
        });
        const model = ko.dataFor(el.querySelector(".mf-col"));
        expect(model.optionsLocked()).toBe(true);
        expect(el.textContent).toContain(
            "The campaign information can no longer be modified at this stage.",
        );
        expect(el.querySelector("input[type=date]").disabled).toBe(true);
    });

    it("says there is no image when the state is none, the number of views or that it holds one when attached, nothing on a failure; never reads the public manifest", async () => {
        server({ image: { state: "none", views: null } });
        let { el } = await mount({ seed: (f) => (f.value(SAVED), f) });
        expect(el.textContent).toContain(
            "This document has no image: the measurements will be created without a position.",
        );
        expect(onceSaved(el).style.display).not.toBe("none");
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        server({ image: { state: "attached", views: null } });
        ({ el } = await mount({ seed: (f) => (f.value(SAVED), f) }));
        expect(el.textContent).toContain("This document has an image.");
        expect(onceSaved(el).style.display).toBe("none");
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        server({ image: { state: "attached", views: 4 } });
        ({ el } = await mount({ seed: (f) => (f.value(SAVED), f) }));
        expect(el.textContent).toContain("Document image: 4 views");
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        const calls = server({ image: 500 });
        ({ el } = await mount({ seed: (f) => (f.value(SAVED), f) }));
        expect(el.textContent).not.toContain("Document image");
        expect(el.textContent).not.toContain("has no image");
        expect(ko.dataFor(el.querySelector(".mf-col")).imageText()).toBeNull();
        expect(calls.some((c) => /\/iiif\/v3\/manifest\//.test(c.url))).toBe(
            false,
        );
    });

    it("offers the image panel once the run exists for the picked Document, and refreshes the image line after an address is attached", async () => {
        const calls = server({
            documentManifest: { state: "none", transaction_id: "tx" },
        });
        const { el } = await mount({
            seed: (f) => (f.value(SAVED), f.savedData(SAVED), f),
        });
        expect(el.querySelector(".ac-doc-image")).not.toBeNull();
        expect(el.textContent).toContain("This document has no image");
        [...el.querySelectorAll("button")]
            .find((b) => b.textContent.includes("Use a IIIF manifest URL"))
            .click();
        await settle();
        const input = el.querySelector('input[type="url"]');
        input.value = "https://example.test/m.json";
        input.dispatchEvent(new Event("input", { bubbles: true }));
        [...el.querySelectorAll("button")]
            .find((b) => b.textContent.includes("Validate and use"))
            .click();
        await settle();
        expect(
            calls.some(
                (c) => c.method === "POST" && /document-manifest$/.test(c.url),
            ),
        ).toBe(true);
        expect(el.textContent).toContain("Document image: 1 view");
        expect(el.textContent).toContain("The document now holds a manifest");
    });

    it("reads the canvases of the run's document-manifest answer, and never the public manifest, once the run exists", async () => {
        const calls = server({
            documentManifest: {
                state: "attached",
                views: 527,
                manifest: "/manifest/m",
            },
        });
        const { el } = await mount({
            seed: (f) => (f.value(SAVED), f.savedData(SAVED), f),
        });
        expect(el.textContent).toContain("Document image: 527 views");
        expect(calls.some((c) => /\/iiif\/v3\/manifest\//.test(c.url))).toBe(
            false,
        );
    });

    it("offers no image panel before the run exists", async () => {
        server({ documentManifest: { state: "none" } });
        const { el } = await mount({ seed: (f) => (f.value(SAVED), f) });
        expect(el.querySelector(".ac-doc-image")).toBeNull();
        expect(el.textContent).toContain("once this step is saved");
    });

    it("prefills the Document from ?document= and names it from its search entry", async () => {
        const calls = server();
        const { el } = await mount({ search: `?document=${UUID}` });
        const model = ko.dataFor(el.querySelector(".mf-col"));
        expect(model.documentId()).toBe(UUID);
        expect(model.documentName()).toBe(`Name of ${UUID}`);
        expect(calls.filter((c) => /\/status/.test(c.url))).toHaveLength(0);
    });

    it("fills the Document and the options from the run when Arches kept no saved value for the step", async () => {
        server({
            run: {
                ...RUN,
                options: { date_start: "2026-02-13", date_end: "2026-02-27" },
            },
        });
        const { el, form } = await mount({ search: "?workflow-id=r1" });
        const model = ko.dataFor(el.querySelector(".mf-col"));
        expect(model.documentId()).toBe("d1");
        expect(model.dateStart()).toBe("2026-02-13");
        expect(model.dateEnd()).toBe("2026-02-27");
        expect(form.error()).toBeNull();
    });

    it("asks the server for no run for a workflow this page opened new, though Arches has written its id into the address", async () => {
        const calls = server();
        markNew("r1");
        try {
            await mount({ search: "?workflow-id=r1" });
        } finally {
            forget("r1");
        }
        expect(calls.filter((c) => /runs\/r1$/.test(c.url))).toHaveLength(0);
    });

    it("stays empty, with no error, for a workflow that has no run yet", async () => {
        window.fetch = vi.fn(async (url) =>
            /runs\/r1$/.test(url) ? reply(404) : reply(200, {}),
        );
        const { el, form } = await mount({ search: "?workflow-id=r1" });
        const model = ko.dataFor(el.querySelector(".mf-col"));
        expect(model.documentId()).toBeFalsy();
        expect(form.error()).toBeNull();
        expect(model.runError()).toBeNull();
    });

    it("says the batch is gone when the saved run is a 404", async () => {
        window.fetch = vi.fn(async (url) =>
            /runs\/r1$/.test(url) ? reply(404) : reply(200, {}),
        );
        const { el, form } = await mount({
            seed: (f) => {
                f.value(SAVED);
                f.savedData(SAVED);
                return f;
            },
        });
        expect(el.querySelector(".mf-alert").textContent).toContain(
            "This campaign no longer exists on the server.",
        );
        expect(form.complete()).toBe(false);
    });

    it("says the batch is gone, and completes nothing, when the saved run was deleted (undone)", async () => {
        server({ run: { ...RUN, state: "undone" } });
        const { el, form } = await mount({
            seed: (f) => {
                f.value(SAVED);
                f.savedData(SAVED);
                return f;
            },
        });
        expect(el.querySelector(".mf-alert").textContent).toContain(
            "Use « Delete » (top right) to close this workflow",
        );
        expect(form.complete()).toBe(false);
    });

    it("keeps the typed options across the rebuild Arches does around a save", async () => {
        server();
        const { form, el, runStore } = await mount();
        const model = ko.dataFor(el.querySelector(".mf-col"));
        model.dateStart("2026-02-11");
        ko.removeNode(el);
        const again = document.createElement("div");
        again.innerHTML =
            '<ac-document-step params="form: form, runStore: runStore"></ac-document-step>';
        document.body.appendChild(again);
        ko.applyBindings({ form, runStore }, again);
        await settle();
        expect(ko.dataFor(again.querySelector(".mf-col")).dateStart()).toBe(
            "2026-02-11",
        );
    });

    it("unmounts cleanly", async () => {
        server();
        const { el } = await mount();
        expect(() => ko.cleanNode(el)).not.toThrow();
    });
});
