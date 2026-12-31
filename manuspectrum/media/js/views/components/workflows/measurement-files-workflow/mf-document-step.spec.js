import { beforeEach, describe, expect, it, vi } from "vitest";

// A function, called by the template mocks: an import at hoist time would resolve the setup
// file's queued mocks concurrently with this file's, and setup's `arches` could win.
const tpl = vi.hoisted(() => async () => {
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
        urls: {
            transaction_reverse: (id) => "/tx/" + id,
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
        },
    },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-document-step.htm",
    async () => ({ default: await tpl() }),
);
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
vi.mock("viewmodels/resource-instance-select", () => ({
    default: function (params) {
        this.value = params.value;
        this.select2Config = {};
    },
}));

import ko from "knockout";
import { createApi } from "utils/measurement-files/api";
import { runStores } from "utils/measurement-files/run-store";
import { beginSave } from "utils/measurement-files/step-state";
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

class FakeAlert {
    constructor(type, title, text) {
        Object.assign(this, { type, title, text });
    }
}

const mount = async (seed = (form) => form, runStore = null) => {
    if (!runStore) {
        window.fetch = vi.fn(async () => ({
            ok: true,
            status: 200,
            text: async () => "{}",
        }));
    }
    const form = seed({
        workflowId: "r1",
        complete: ko.observable(false),
        value: ko.observable(null),
        savedData: ko.observable(null),
        error: ko.observable(null),
        dirty: ko.observable(false),
        AlertViewModel: FakeAlert,
    });
    const pageVm = { alert: vi.fn() };
    const show = ko.observable(true);
    const el = document.createElement("div");
    // Arches' `workflow-step.htm` removes the component while the step saves.
    el.innerHTML =
        '<!-- ko if: show --><mf-document-step params="form: form, pageVm: pageVm, runStore: runStore"></mf-document-step><!-- /ko -->';
    document.body.appendChild(el);
    ko.applyBindings({ form, show, runStore, pageVm }, el);
    await settle();
    return { el, form, show, pageVm };
};

describe("document step across the rebuild Arches does on save", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("a failed save shows the page alert, sets form.error and leaves the step incomplete", async () => {
        const { form, show, pageVm } = await mount();
        show(false);
        const saving = form.save();
        show(true);
        await saving;
        await settle();
        expect(pageVm.alert).toHaveBeenCalledOnce();
        const alert = pageVm.alert.mock.calls[0][0];
        expect(alert.type).toBe("ep-alert-red");
        expect(alert.title).toBe("The step was not saved");
        expect(alert.text).toContain("Choose a document.");
        expect(form.error()).toContain("Choose a document.");
        expect(form.complete()).toBe(false);
    });

    it("shows a failed save only in the page alert, not in the step", async () => {
        const { el, form } = await mount();
        await form.save();
        await settle();
        expect(el.querySelector(".mf-alert").textContent.trim()).toBe("");
    });

    it("does not touch Arches' form object with save flags", async () => {
        const { form } = await mount();
        await form.save();
        expect(Object.keys(form).filter((key) => key.startsWith("ms"))).toEqual(
            [],
        );
    });
});

describe("document step reads the run lock only for a saved run", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    const runReads = () =>
        window.fetch.mock.calls.filter(([url]) => /\/runs\/r1/.test(url));

    it("a remount during the save does not read the run", async () => {
        await mount((form) => {
            form.value(DRAFT);
            form.savedData(null);
            beginSave(form);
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
            beginSave(form);
            return form;
        });
        expect(runReads()).toHaveLength(0);
    });
});

describe("document step shares the run store", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("two mounts with the same document ask its status once", async () => {
        window.fetch = vi.fn(async () => ({
            ok: true,
            status: 200,
            text: async () => "{}",
        }));
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const seed = (form) => {
            form.value(DRAFT);
            return form;
        };
        await mount(seed, runStore);
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        await mount(seed, runStore);
        const status = window.fetch.mock.calls.filter(([url]) =>
            /\/documents\/d1\/status/.test(url),
        );
        expect(status).toHaveLength(1);
    });
});

describe("document step on a run gone from the server", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("a run gone on the server says how to erase it", async () => {
        window.fetch = vi.fn(async (url) =>
            /\/runs\/r1/.test(url)
                ? { ok: false, status: 404, text: async () => "{}" }
                : { ok: true, status: 200, text: async () => "{}" },
        );
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const { el } = await mount((form) => {
            form.value(DRAFT);
            form.savedData(DRAFT);
            return form;
        }, runStore);
        expect(el.querySelector(".mf-alert").textContent).toBe(
            "This import no longer exists on the server. Use « Delete » (top right) to close this workflow, then start a new one.",
        );
    });
});

describe("document step draws what the document already holds", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    const card = async (document_status) => {
        window.fetch = vi.fn(async () => ({
            ok: true,
            status: 200,
            text: async () => JSON.stringify({ document_status }),
        }));
        const runStore = runStores(
            createApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const { el } = await mount((form) => {
            form.value(DRAFT);
            return form;
        }, runStore);
        return el.querySelector(".mf-state-card");
    };
    const cells = (row) => [...row.cells].map((c) => c.textContent);
    const hint = (el) => el.querySelector(".help-block");

    it("coloured parts, the bar, one row per technique, and the hint on a missing CSV", async () => {
        const el = await card({
            analyses: 3,
            complete: 0,
            raw_without_csv: 2,
            without_file: 1,
            csv_only: 0,
            by_technique: [
                { label: { en: "XRF" }, analyses: 2, raw_without_csv: 2 },
                { label: { en: "FTIR" }, analyses: 1, without_file: 1 },
            ],
        });
        expect(
            [...el.querySelectorAll(".mf-state-parts > span")].map((part) => [
                part.querySelector(".mf-key").className,
                part.textContent,
            ]),
        ).toEqual([
            ["mf-key mf-key-raw", "2 with raw file but no CSV"],
            ["mf-key mf-key-none", "1 with no file"],
        ]);
        expect(
            [...el.querySelectorAll(".mf-bar > div")].map((bar) =>
                parseFloat(bar.style.width),
            ),
        ).toEqual([0, 66.67, 0]);
        expect([...el.querySelectorAll("tbody tr")].map(cells)).toEqual([
            ["XRF", "2", "raw file but no CSV"],
            ["FTIR", "1", "none attached"],
        ]);
        expect(hint(el).style.display).toBe("");
    });

    it("no table and no hint without an analysis", async () => {
        const el = await card({ analyses: 0, by_technique: [] });
        expect(el.querySelector(".mf-state-summary").textContent).toBe(
            "No analysis is proposed for this document.",
        );
        expect(el.querySelector("table")).toBeNull();
        expect(el.querySelector(".mf-bar")).toBeNull();
        expect(hint(el).style.display).toBe("none");
    });
});

describe("document step with a choice that is not saved", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    const saved = async (seed = {}) => {
        const mounted = await mount((form) => {
            form.value(DRAFT);
            form.savedData(DRAFT);
            form.complete(true);
            return Object.assign(form, seed);
        });
        const vm = ko.dataFor(mounted.el.querySelector(".mf-document"));
        return { ...mounted, vm };
    };

    it("another document, another project or none closes the next steps until it is saved or undone", async () => {
        const { form, vm } = await saved();
        expect(form.complete()).toBe(true);
        vm.documentId("d2");
        expect(form.complete()).toBe(false);
        vm.documentId("d1");
        expect(form.complete()).toBe(true);
        vm.projectId("p1");
        expect(form.complete()).toBe(false);
        vm.projectId(null);
        expect(form.complete()).toBe(true);
        vm.documentId(null);
        expect(form.complete()).toBe(false);
    });

    it("closes the tabs Arches already opened: it never closes one itself", async () => {
        const furthestValidStepIndex = ko.observable(1);
        const form = {
            workflowId: "r1",
            complete: ko.observable(true),
            value: ko.observable(DRAFT),
            savedData: ko.observable(DRAFT),
            error: ko.observable(null),
            dirty: ko.observable(false),
            AlertViewModel: FakeAlert,
        };
        window.fetch = vi.fn(async () => ({
            ok: true,
            status: 200,
            text: async () => "{}",
        }));
        const el = document.createElement("div");
        el.innerHTML =
            '<!-- ko with: { form: form } --><mf-document-step params="form: form, pageVm: {}"></mf-document-step><!-- /ko -->';
        document.body.appendChild(el);
        ko.applyBindings({ form, furthestValidStepIndex }, el);
        await settle();
        const vm = ko.dataFor(el.querySelector(".mf-document"));
        vm.documentId("d2");
        expect(furthestValidStepIndex()).toBe(0);
        furthestValidStepIndex(1);
        vm.documentId("d1");
        expect(furthestValidStepIndex()).toBe(1);
    });

    it("« Undo » puts the saved document back and opens the next steps again", async () => {
        const { form, vm } = await saved();
        vm.documentId("d2");
        await form.reset();
        await settle();
        expect(vm.documentId()).toBe("d1");
        expect(form.complete()).toBe(true);
    });

    it("a first choice does not complete the step before it is saved", async () => {
        const { form, el } = await mount();
        const vm = ko.dataFor(el.querySelector(".mf-document"));
        vm.documentId("d1");
        expect(form.complete()).toBe(false);
    });
});
