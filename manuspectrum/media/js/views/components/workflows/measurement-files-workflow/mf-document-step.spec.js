import { beforeEach, describe, expect, it, vi } from "vitest";

const tpl = vi.hoisted(async () => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            "manuspectrum/templates/views/components/workflows/measurement-files-workflow/mf-document-step.htm",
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
        urls: { transaction_reverse: (id) => "/tx/" + id },
    },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-document-step.htm",
    async () => ({ default: await tpl }),
);
vi.mock("bindings/select2-query", () => ({ default: {} }));
vi.mock("utils/resource", () => ({
    default: { lookupResourceInstanceData: async () => null },
}));
vi.mock("viewmodels/resource-instance-select", () => ({
    default: function (params) {
        this.value = params.value;
        this.select2Config = {};
    },
}));

import ko from "knockout";
import "views/components/workflows/measurement-files-workflow/mf-document-step";

const settle = async () => {
    for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const DRAFT = {
    run_id: "r1",
    document_id: "d1",
    document_name: "Doc",
    project_id: null,
};

const mount = async (seed = (form) => form) => {
    window.fetch = vi.fn(async () => ({
        ok: true,
        status: 200,
        text: async () => "{}",
    }));
    const form = seed({
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(null),
        error: ko.observable(null),
        dirty: ko.observable(false),
    });
    const show = ko.observable(true);
    const el = document.createElement("div");
    // Arches' `workflow-step.htm` removes the component while the step saves.
    el.innerHTML =
        '<!-- ko if: show --><mf-document-step params="form: form"></mf-document-step><!-- /ko -->';
    document.body.appendChild(el);
    ko.applyBindings({ form, show }, el);
    await settle();
    return { el, form, show };
};

describe("document step across the rebuild Arches does on save", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("shows the refusal of a save in the instance that is live when it ends", async () => {
        const { el, form, show } = await mount();
        const first = ko.dataFor(el.querySelector(".mf-document"));
        show(false);
        const saving = form.save();
        show(true);
        await saving;
        await settle();
        expect(ko.dataFor(el.querySelector(".mf-document"))).not.toBe(first);
        expect(el.querySelector(".mf-alert").textContent).toContain(
            "Choose a document.",
        );
        expect(form.complete()).toBe(false);
    });

    it("starts a later visit clean", async () => {
        const { el, form, show } = await mount();
        show(false);
        const saving = form.save();
        show(true);
        await saving;
        await settle();
        expect(el.querySelector(".mf-alert").textContent).toContain(
            "Choose a document.",
        );
        show(false);
        await settle();
        show(true);
        await settle();
        expect(el.querySelector(".mf-alert").textContent.trim()).toBe("");
    });
});

describe("document step reads the run lock only for a saved run", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    const runReads = () =>
        window.fetch.mock.calls.filter(([url]) => /\/runs\/r1/.test(url));

    it("a remount during the save does not read the run", async () => {
        await mount((form) => {
            form.value(DRAFT);
            form.savedData(null);
            form.msSaving = true;
            return form;
        });
        expect(runReads()).toHaveLength(0);
    });

    it("a draft that was never saved does not read the run", async () => {
        await mount((form) => {
            form.value(DRAFT);
            return form;
        });
        expect(runReads()).toHaveLength(0);
    });

    it("a saved value still reads the lock", async () => {
        await mount((form) => {
            form.value(DRAFT);
            form.savedData(DRAFT);
            return form;
        });
        expect(runReads().length).toBeGreaterThan(0);
    });

    it("a save in progress over an older saved value does not read the run", async () => {
        await mount((form) => {
            form.value(DRAFT);
            form.savedData(DRAFT);
            form.msSaving = true;
            return form;
        });
        expect(runReads()).toHaveLength(0);
    });
});
