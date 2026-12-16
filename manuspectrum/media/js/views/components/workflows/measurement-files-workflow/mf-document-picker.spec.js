import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: { plugin: (name) => "/en/plugins/" + name },
    },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-document-picker.htm",
    async () => {
        const fs = await import("fs");
        return {
            default: fs
                .readFileSync(
                    "manuspectrum/templates/views/components/workflows/measurement-files-workflow/mf-document-picker.htm",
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
vi.mock("bindings/select2-query", () => ({ default: {} }));
vi.mock("utils/resource", () => ({
    default: { lookupResourceInstanceData: async () => null },
}));
const picked = vi.hoisted(() => ({ graphids: null }));
vi.mock("viewmodels/resource-instance-select", () => ({
    default: function (params) {
        picked.graphids = params.graphids;
        picked.locked = params.form.locked;
        this.value = params.value;
        this.select2Config = {};
    },
}));

import ko from "knockout";
import { createDocumentPicker } from "views/components/workflows/measurement-files-workflow/mf-document-picker";

const settle = async () => {
    for (let i = 0; i < 10; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const build = (options = {}) => {
    const api = {
        fields: vi.fn(async () => ({ project: { graphids: ["pg1"] } })),
        documents: vi.fn(async () => ({ documents: [], more: false })),
        documentStatus: vi.fn(async () => ({})),
    };
    const store = { memo: vi.fn((key, load) => load()) };
    const model = createDocumentPicker({ api, store, ...options });
    return { model, api, store };
};

const mount = async (model) => {
    const el = document.createElement("div");
    el.innerHTML =
        "<!-- ko component: { name: 'mf-document-picker', params: { model: model } } --><!-- /ko -->";
    document.body.appendChild(el);
    ko.applyBindings({ model }, el);
    await settle();
    return el;
};

describe("mf-document-picker mounted alone on a model of the factory", () => {
    beforeEach(() => {
        picked.graphids = null;
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("builds the Project select from the graph ids of fields, enabled", async () => {
        const { model } = build();
        await model.loaded;
        expect(picked.graphids).toEqual(["pg1"]);
        expect(picked.locked()).toBe(false);
    });

    it("disables the Project select, and still renders, when fields has no project", async () => {
        const { model, api } = build();
        api.fields.mockResolvedValue({});
        const other = createDocumentPicker({
            api,
            store: { memo: (k, l) => l() },
        });
        await other.loaded;
        expect(picked.locked()).toBe(true);
        other.ready(true);
        const el = await mount(other);
        expect(el.querySelector(".form-group")).not.toBeNull();
        expect(model).toBeDefined();
    });

    it("disables it too when fields cannot be read", async () => {
        const { api } = build();
        api.fields.mockRejectedValue(new Error("down"));
        const model = createDocumentPicker({
            api,
            store: { memo: (k, l) => l() },
        });
        await model.loaded;
        expect(picked.locked()).toBe(true);
    });

    it("lists with holding=any when built with it, nothing otherwise", async () => {
        const any = build({ holding: "any" });
        any.model.documentConfig.ajax.transport(
            { data: { q: "x" } },
            vi.fn(),
            vi.fn(),
        );
        expect(any.api.documents).toHaveBeenCalledWith({
            project: undefined,
            q: "x",
            holding: "any",
        });
        const plain = build();
        plain.model.documentConfig.ajax.transport(
            { data: { q: "" } },
            vi.fn(),
            vi.fn(),
        );
        expect(plain.api.documents).toHaveBeenCalledWith({
            project: undefined,
            q: "",
        });
    });

    it("locks both selects and shows the note when the host locks the model", async () => {
        const { model } = build();
        await model.loaded;
        model.ready(true);
        const el = await mount(model);
        expect(el.querySelector(".mf-note").classList.contains("hidden")).toBe(
            false,
        );
        model.locked(true);
        expect(picked.locked()).toBe(true);
        expect(model.documentConfig.disabled()).toBe(true);
    });

    it("asks the status of a Document once through the store the host gave", async () => {
        const { model, api, store } = build();
        await model.loaded;
        model.documentId("d1");
        await model.loadStatus();
        expect(store.memo).toHaveBeenCalledOnce();
        expect(api.documentStatus).toHaveBeenCalledWith("d1", {
            project: undefined,
        });
    });

    it("asks no status and shows no card without withStatus", async () => {
        const { model, api } = build({ withStatus: false });
        await model.loaded;
        model.documentId("d1");
        await model.loadStatus();
        expect(api.documentStatus).not.toHaveBeenCalled();
        expect(model.status()).toBeNull();
        expect(model.statusBusy()).toBe(false);
    });

    describe("the way on to the analysis campaign", () => {
        const link = (el) =>
            [...el.querySelectorAll("a")].find((a) =>
                a.textContent.includes("Create them in an analysis campaign"),
            );
        const shown = async (workflows, total) => {
            const { model, api } = build();
            api.fields.mockResolvedValue({
                project: { graphids: ["pg1"] },
                ...(workflows ? { workflows } : {}),
            });
            api.documentStatus.mockResolvedValue({
                document_status: {
                    analyses: total,
                    complete: 0,
                    raw_without_csv: 0,
                    without_file: total,
                    csv_only: 0,
                    by_technique: [],
                },
            });
            await model.loaded;
            model.documentId("d 1");
            await model.loadStatus();
            model.ready(true);
            return mount(model);
        };

        it("is offered under « No analysis is proposed » when the campaign is listed", async () => {
            const el = await shown(["analysis-campaign-workflow"], 0);
            expect(el.textContent).toContain(
                "No analysis is proposed for this document.",
            );
            expect(link(el).classList.contains("btn-link")).toBe(true);
            expect(link(el).getAttribute("href")).toBe(
                "/en/plugins/analysis-campaign-workflow?document=d%201",
            );
        });

        it("is hidden when the campaign is not listed, the list is missing or analyses exist", async () => {
            expect(link(await shown([], 0))).toBeUndefined();
            expect(link(await shown(undefined, 0))).toBeUndefined();
            expect(
                link(await shown(["analysis-campaign-workflow"], 3)),
            ).toBeUndefined();
        });
    });

    it("does not dispose the model it renders", async () => {
        const { model } = build();
        model.dispose = vi.fn();
        await model.loaded;
        model.ready(true);
        const el = await mount(model);
        ko.removeNode(el);
        await settle();
        expect(model.dispose).not.toHaveBeenCalled();
    });
});
