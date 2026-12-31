import ko from "knockout";
import arches from "arches";
import Workflow from "viewmodels/workflow";
import AlertViewModel from "viewmodels/alert";
import analysisCampaignWorkflowTemplate from "templates/views/components/plugins/analysis-campaign-workflow.htm";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignRead } from "utils/analysis-campaign/messages";
import { resumeStep } from "utils/analysis-campaign/run";
import { campaignStores } from "utils/analysis-campaign/run-store";
import { createAlertOf, showUndoReport } from "utils/measurement-files/alerts";
import { quitSequence } from "utils/measurement-files/quit-workflow";
import { markNew } from "utils/measurement-files/new-workflows";
import { goToStep, stepNameOf } from "utils/measurement-files/steps";
import { t } from "utils/i18n";
import "viewmodels/workflow-step";
import "views/components/workflows/analysis-campaign-workflow/ac-document-step";
import "views/components/workflows/analysis-campaign-workflow/ac-data-step";
import "views/components/workflows/analysis-campaign-workflow/ac-table-step";
import "views/components/workflows/analysis-campaign-workflow/ac-image-step";
import "views/components/workflows/analysis-campaign-workflow/ac-create-step";
import "views/components/workflows/analysis-campaign-workflow/ac-summary-step";

const PREFIX = "ac";
const DOCUMENT_STEP = `['${stepNameOf("document", PREFIX)}']['document']`;
const STEP_CLASS = "workflow-component-based-step mf-step-wrapper";
const TABLE_CLASS = "workflow-component-based-step mf-review-step-wrapper";

const step = (key, title, required, goToStep, runStore, workflowstepclass) => {
    const name = stepNameOf(key, PREFIX);
    return {
        title,
        name,
        required,
        workflowstepclass,
        layoutSections: [
            {
                componentConfigs: [
                    {
                        componentName: `${name}-step`,
                        uniqueInstanceName: key,
                        tilesManaged: "none",
                        parameters:
                            key === "document"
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
    };
};

const viewModel = function (params) {
    this.componentName = "analysis-campaign-workflow";

    // The step components get no handle on the workflow: `pageVm` is the page's model.
    const goTo = (name) => goToStep(this, name);

    // A function, as `goToStep`: Arches clones step parameters with `ko.toJS`,
    // which keeps functions and would copy a store. One store per run id, for
    // this page only.
    const api = createCampaignApi({
        transactionReverseUrl: arches.urls.transaction_reverse,
    });
    const runStore = campaignStores(api);

    this.stepConfig = [
        step(
            "document",
            t("mfStepDocument", "Document"),
            true,
            goTo,
            runStore,
            STEP_CLASS,
        ),
        step("data", t("acStepData", "Data"), true, goTo, runStore, STEP_CLASS),
        step(
            "table",
            t("acStepTable", "Measurement table"),
            false,
            goTo,
            runStore,
            TABLE_CLASS,
        ),
        step(
            "image",
            t("acStepImage", "Location"),
            false,
            goTo,
            runStore,
            STEP_CLASS,
        ),
        step(
            "create",
            t("acStepCreate", "Review and create"),
            true,
            goTo,
            runStore,
            STEP_CLASS,
        ),
        step(
            "summary",
            t("mfStepSummary", "Summary"),
            false,
            goTo,
            runStore,
            STEP_CLASS,
        ),
    ];

    // Arches opens a workflow without `workflow-step-id` on its first step.
    const hadStepInUrl = new URLSearchParams(window.location.search).has(
        "workflow-step-id",
    );

    const hadWorkflowInUrl = new URLSearchParams(window.location.search).has(
        "workflow-id",
    );

    Workflow.apply(this, [params]);
    if (!hadWorkflowInUrl) markNew(this.id());

    const firstStep = this.activeStep.subscribe((active) => {
        if (!active) return;
        firstStep.dispose();
        if (hadStepInUrl) return;
        const runId = this.getDataFromComponentPath(DOCUMENT_STEP)?.run_id;
        if (!runId) return;
        const opened = active;
        runStore(runId)
            .run()
            .then((run) => {
                // A person who already moved on is not pulled back.
                if (this.activeStep() !== opened) return;
                const key = resumeStep(run);
                if (key) goTo(stepNameOf(key, PREFIX));
            })
            .catch(() => {});
    });

    const alertOf = createAlertOf({
        AlertViewModel,
        show: (alert) => this.alert(alert),
        title: t("acDeleteTitle", "Delete this campaign?"),
    });

    this.quitWorkflow = () =>
        quitSequence({
            api,
            runId: this.id(),
            created: () =>
                Boolean(this.getDataFromComponentPath(DOCUMENT_STEP)?.run_id),
            alertOf,
            loading: (text) => params.loading(text),
            showReport: showUndoReport,
            read: campaignRead,
            leave: () => {
                window.location.href = this.quitUrl;
            },
        });

    // Nothing else may reverse the workflow id: the campaign has its own transaction.
    this.reverseWorkflowTransactions = () => this.quitWorkflow();

    this.quitUrl = arches.urls.plugin("init-workflow");
};

ko.components.register("analysis-campaign-workflow", {
    viewModel: viewModel,
    template: analysisCampaignWorkflowTemplate,
});

export default viewModel;
