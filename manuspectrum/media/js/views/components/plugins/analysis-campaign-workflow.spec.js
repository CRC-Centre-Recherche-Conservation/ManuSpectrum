import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const captured = vi.hoisted(() => ({
    options: null,
    outcome: { leave: false },
}));

vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: {
            transaction_reverse: (id) => `/tx/${id}`,
            plugin: (name) => `/plugins/${name}`,
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
            analysis_runs: "/api/analysis-batches/runs",
            analysis_fields: "/api/analysis-batches/fields",
            analysis_techniques: "/api/analysis-batches/techniques",
            analysis_settings: "/api/analysis-batches/settings",
        },
    },
}));
vi.mock("viewmodels/workflow", async () => {
    const { default: ko } = await import("knockout");
    return {
        default: function (params) {
            this.id = () => "wf-1";
            this.alert = () => {};
            this.activeStep = ko.observable();
            this.steps = () =>
                [
                    "ac-document",
                    "ac-data",
                    "ac-table",
                    "ac-image",
                    "ac-create",
                    "ac-summary",
                ].map((name) => ({ name }));
            this.getDataFromComponentPath = params.getDataFromComponentPath;
            this.applied = params;
        },
    };
});
vi.mock("viewmodels/alert", () => ({
    default: function (...args) {
        this.args = args;
    },
}));
vi.mock("viewmodels/workflow-step", () => ({}));
vi.mock(
    "templates/views/components/plugins/analysis-campaign-workflow.htm",
    () => ({
        default: "<div></div>",
    }),
);
vi.mock("utils/measurement-files/delete-batch", () => ({
    deleteBatch: vi.fn(async (options) => {
        captured.options = options;
        return captured.outcome;
    }),
}));
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-document-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-data-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-table-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-image-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-create-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/analysis-campaign-workflow/ac-summary-step",
    () => ({}),
);

import ViewModel from "views/components/plugins/analysis-campaign-workflow";
import { forget, isNew } from "utils/measurement-files/new-workflows";
import { campaignRead } from "utils/analysis-campaign/messages";

const build = (saved) => {
    const params = {
        loading: vi.fn(),
        getDataFromComponentPath: vi.fn(() => saved),
    };
    const vm = new ViewModel(params);
    return { vm, params };
};

const configOf = (step) => step.layoutSections[0].componentConfigs[0];

describe("telling a new campaign from one opened again", () => {
    afterEach(() => {
        forget("wf-1");
        window.history.replaceState(null, "", "/");
    });

    it("records a workflow built from an address that names none", () => {
        window.history.replaceState(null, "", "/");
        build();
        expect(isNew("wf-1")).toBe(true);
    });

    it("records nothing for a page opened again with its workflow id", () => {
        window.history.replaceState(null, "", "/?workflow-id=wf-1");
        build();
        expect(isNew("wf-1")).toBe(false);
    });
});

describe("resuming a campaign", () => {
    const resume = async ({ state, rows = 3, url = "", saved, moveTo }) => {
        window.history.replaceState(null, "", url || "/");
        window.fetch = vi.fn(async () => ({
            ok: true,
            status: 200,
            text: async () =>
                JSON.stringify({
                    run: { id: "r1", state },
                    counts: {},
                    rows: { total: rows, ready: rows },
                }),
        }));
        const { vm } = build(saved === undefined ? { run_id: "r1" } : saved);
        vm.activeStep({ name: "ac-document" });
        if (moveTo) vm.activeStep({ name: moveTo });
        for (let i = 0; i < 10; i += 1) await Promise.resolve();
        return vm.activeStep().name;
    };

    it("opens the step a written campaign had reached", async () => {
        expect(await resume({ state: "writing" })).toBe("ac-create");
        expect(await resume({ state: "written" })).toBe("ac-summary");
        expect(await resume({ state: "review" })).toBe("ac-table");
    });

    it("leaves a person who changed step before the run was read where they went", async () => {
        expect(await resume({ state: "written", moveTo: "ac-data" })).toBe(
            "ac-data",
        );
    });

    it("stays on the first step without a saved run, or when the URL names a step", async () => {
        expect(await resume({ state: "written", saved: {} })).toBe(
            "ac-document",
        );
        expect(
            await resume({
                state: "written",
                url: "/?workflow-step-id=abc",
            }),
        ).toBe("ac-document");
    });
});

describe("analysis-campaign-workflow plugin", () => {
    beforeEach(() => {
        captured.options = null;
        captured.outcome = { leave: false };
    });

    it("registers the six steps in order, each on its component and instance", () => {
        const { vm } = build();
        expect(
            vm.stepConfig.map((step) => [
                step.name,
                configOf(step).uniqueInstanceName,
                configOf(step).componentName,
                step.title,
            ]),
        ).toEqual([
            ["ac-document", "document", "ac-document-step", "Document"],
            ["ac-data", "data", "ac-data-step", "Data"],
            ["ac-table", "table", "ac-table-step", "Measurement table"],
            ["ac-image", "image", "ac-image-step", "Location"],
            ["ac-create", "create", "ac-create-step", "Review and create"],
            ["ac-summary", "summary", "ac-summary-step", "Summary"],
        ]);
    });

    it("requires the document, the data and the creation, and manages no tile", () => {
        const { vm } = build();
        expect(vm.stepConfig.map((step) => step.required)).toEqual([
            true,
            true,
            false,
            false,
            true,
            false,
        ]);
        for (const step of vm.stepConfig) {
            expect(configOf(step).tilesManaged).toBe("none");
        }
    });

    it("wraps the table in the review frame and the others in the step frame", () => {
        const { vm } = build();
        expect(vm.stepConfig.map((step) => step.workflowstepclass)).toEqual([
            "workflow-component-based-step mf-step-wrapper",
            "workflow-component-based-step mf-step-wrapper",
            "workflow-component-based-step mf-review-step-wrapper",
            "workflow-component-based-step mf-step-wrapper",
            "workflow-component-based-step mf-step-wrapper",
            "workflow-component-based-step mf-step-wrapper",
        ]);
    });

    it("gives every step the run store and the later ones the document step and a way to move", () => {
        const { vm } = build();
        const [first, ...others] = vm.stepConfig.map(
            (step) => configOf(step).parameters,
        );
        expect(typeof first.runStore).toBe("function");
        expect(first.documentStep).toBeUndefined();
        for (const parameters of others) {
            expect(parameters.documentStep).toBe("['ac-document']['document']");
            expect(typeof parameters.goToStep).toBe("function");
            expect(parameters.runStore).toBe(first.runStore);
        }
        expect(first.runStore("r1").keys.plan).toBe("create:plan");
        expect(first.runStore("r1")).toBe(first.runStore("r1"));
    });

    it("applies the Arches workflow with its params", () => {
        const { vm, params } = build();
        expect(vm.applied).toBe(params);
        expect(vm.componentName).toBe("analysis-campaign-workflow");
        expect(vm.quitUrl).toBe("/plugins/init-workflow");
    });

    it("quits through the shared sequence, reading the campaign and asking with its warning", async () => {
        const { vm } = build({ run_id: "r1" });
        await vm.quitWorkflow();
        expect(captured.options.runId).toBe("wf-1");
        expect(captured.options.read).toBe(campaignRead);
        expect(
            captured.options.read.warning({ state: "collecting" }),
        ).toContain("Nothing has been recorded yet");
        expect(captured.options.created()).toBe(true);
    });

    it("titles its confirmation with its own question, not Arches' workflow one", async () => {
        const { vm } = build({ run_id: "r1" });
        const shown = [];
        vm.alert = (alert) => shown.push(alert);
        await vm.quitWorkflow();
        captured.options.confirm("Delete?");
        expect(shown[0].args[1]).toBe("Delete this campaign?");
    });

    it("says no campaign exists before the first step was saved", async () => {
        for (const saved of [undefined, null, {}]) {
            const { vm } = build(saved);
            await vm.quitWorkflow();
            expect(captured.options.created()).toBe(false);
        }
    });

    it("reads the first step's saved run id through Arches", async () => {
        const { vm, params } = build({ run_id: "r1" });
        await vm.quitWorkflow();
        captured.options.created();
        expect(params.getDataFromComponentPath).toHaveBeenCalledWith(
            "['ac-document']['document']",
        );
    });

    it("lets nothing else reverse the workflow", async () => {
        const { vm } = build({ run_id: "r1" });
        await vm.reverseWorkflowTransactions();
        expect(captured.options.read).toBe(campaignRead);
    });
});
