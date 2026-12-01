import ko from "knockout";
import arches from "arches";
import Workflow from "viewmodels/workflow";
import AlertViewModel from "viewmodels/alert";
import measurementFilesWorkflowTemplate from "templates/views/components/plugins/measurement-files-workflow.htm";
import { createAlertOf, showReport } from "utils/measurement-files/alerts";
import { createApi } from "utils/measurement-files/api";
import { deleteBatch } from "utils/measurement-files/delete-batch";
import { batchCreated } from "utils/measurement-files/document-step";
import { runStores } from "utils/measurement-files/run-store";
import { goToStep } from "utils/measurement-files/steps";
import { t } from "utils/i18n";
import "viewmodels/workflow-step";
import "views/components/workflows/measurement-files-workflow/mf-document-step";
import "views/components/workflows/measurement-files-workflow/mf-files-step";
import "views/components/workflows/measurement-files-workflow/mf-review-step";
import "views/components/workflows/measurement-files-workflow/mf-run-step";
import "views/components/workflows/measurement-files-workflow/mf-summary-step";

const DOCUMENT_STEP = "['mf-document']['document']";

const step = (
    name,
    instance,
    title,
    component,
    goToStep,
    runStore,
    extra = {},
) => ({
    title,
    name,
    required: name !== "mf-summary",
    ...extra,
    layoutSections: [
        {
            componentConfigs: [
                {
                    componentName: component,
                    uniqueInstanceName: instance,
                    tilesManaged: "none",
                    parameters:
                        name === "mf-document"
                            ? { runStore }
                            : {
                                  documentStep: DOCUMENT_STEP,
                                  goToStep,
                                  runStore,
                              },
                },
            ],
        },
    ],
});

const viewModel = function (params) {
    this.componentName = "measurement-files-workflow";

    // The step components get no handle on the workflow: `pageVm` is the page's model.
    const goTo = (name) => goToStep(this, name);

    // A function, as `goToStep`: Arches clones step parameters with `ko.toJS`,
    // which keeps functions and would copy a store. One store per run id, for
    // this page only.
    const api = createApi({
        transactionReverseUrl: arches.urls.transaction_reverse,
    });
    const runStore = runStores(api);

    this.stepConfig = [
        step(
            "mf-document",
            "document",
            t("mfStepDocument", "Document"),
            "mf-document-step",
            goTo,
            runStore,
            {
                workflowstepclass:
                    "workflow-component-based-step mf-step-wrapper",
            },
        ),
        step(
            "mf-files",
            "files",
            t("mfStepFiles", "Files"),
            "mf-files-step",
            goTo,
            runStore,
            {
                workflowstepclass:
                    "workflow-component-based-step mf-step-wrapper",
                hiddenWorkflowButtons: ["undo"],
            },
        ),
        step(
            "mf-review",
            "review",
            t("mfStepReview", "Review"),
            "mf-review-step",
            goTo,
            runStore,
            {
                workflowstepclass:
                    "workflow-component-based-step mf-review-step-wrapper",
            },
        ),
        step(
            "mf-run",
            "run",
            t("mfStepRun", "Run"),
            "mf-run-step",
            goTo,
            runStore,
            {
                workflowstepclass:
                    "workflow-component-based-step mf-step-wrapper",
            },
        ),
        step(
            "mf-summary",
            "summary",
            t("mfStepSummary", "Summary"),
            "mf-summary-step",
            goTo,
            runStore,
            {
                workflowstepclass:
                    "workflow-component-based-step mf-step-wrapper",
            },
        ),
    ];

    Workflow.apply(this, [params]);

    const alertOf = createAlertOf({
        AlertViewModel,
        show: (alert) => this.alert(alert),
        title: arches.translations.deleteWorkflowTitle,
    });

    this.quitWorkflow = async () => {
        const outcome = await deleteBatch({
            api,
            runId: this.id(),
            created: () => batchCreated(this.steps()),
            confirm: (text) => alertOf("ep-alert-red", text, true),
            onWait: (text) => params.loading(text),
            onReport: (lines) => {
                params.loading(false);
                return showReport({
                    title: arches.translations.deleteWorkflowTitle,
                    lines,
                    closeLabel: t("summaryClose", "Close"),
                });
            },
        });
        if (outcome.leave) {
            window.location.href = this.quitUrl;
            return;
        }
        params.loading(false);
        if (outcome.message)
            await alertOf("ep-alert-red", outcome.message, false);
    };

    // Nothing else may reverse the workflow id: the batch has its own transaction.
    this.reverseWorkflowTransactions = () => this.quitWorkflow();

    this.quitUrl = arches.urls.plugin("init-workflow");
};

ko.components.register("measurement-files-workflow", {
    viewModel: viewModel,
    template: measurementFilesWorkflowTemplate,
});

export default viewModel;
