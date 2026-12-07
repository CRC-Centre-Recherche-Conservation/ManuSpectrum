import { beforeEach, describe, expect, it, vi } from "vitest";

const captured = vi.hoisted(() => ({ options: null }));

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
        },
    },
}));
vi.mock("viewmodels/workflow", () => ({
    default: function (params) {
        this.id = () => "wf-1";
        this.alert = () => {};
        this.steps = () => [];
        this.getDataFromComponentPath = params.getDataFromComponentPath;
    },
}));
vi.mock("viewmodels/alert", () => ({ default: function () {} }));
vi.mock("viewmodels/workflow-step", () => ({}));
vi.mock(
    "templates/views/components/plugins/measurement-files-workflow.htm",
    () => ({ default: "<div></div>" }),
);
vi.mock("utils/measurement-files/delete-batch", () => ({
    deleteBatch: vi.fn(async (options) => {
        captured.options = options;
        return { leave: false };
    }),
}));
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-document-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-files-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-review-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-run-step",
    () => ({}),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-summary-step",
    () => ({}),
);

import ViewModel from "views/components/plugins/measurement-files-workflow";

const build = (saved) => {
    const params = {
        loading: vi.fn(),
        getDataFromComponentPath: vi.fn(() => saved),
    };
    const vm = new ViewModel(params);
    return { vm, params };
};

describe("measurement-files-workflow plugin", () => {
    beforeEach(() => {
        captured.options = null;
    });

    it("created reads the first step's saved run id through Arches", async () => {
        const { vm, params } = build({ run_id: "r1" });
        await vm.quitWorkflow();
        expect(captured.options.created()).toBe(true);
        expect(params.getDataFromComponentPath).toHaveBeenCalledWith(
            "['mf-document']['document']",
        );
    });

    it("created is false before the first save or without a run", async () => {
        for (const saved of [undefined, null, {}]) {
            const { vm } = build(saved);
            await vm.quitWorkflow();
            expect(captured.options.created()).toBe(false);
        }
    });
});
