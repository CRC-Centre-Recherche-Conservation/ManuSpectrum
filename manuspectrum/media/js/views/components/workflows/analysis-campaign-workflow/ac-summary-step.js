/**
 * Analysis campaign workflow, step 5 (Summary).
 *
 * What the campaign created, what is left to complete, « Publish » for a
 * reviewer, what « Delete » will do and, once the campaign is undone, what the
 * undo removed and kept. « Delete » itself is the workflow's own button
 * (`quitWorkflow`). The document comes from step 1 (`params.documentStep`).
 * Decisions live in `utils/analysis-campaign/summary.js`.
 */
import ko from "knockout";
import arches from "arches";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { workflowsOf } from "utils/analysis-campaign/passages";
import { campaignStoreFor } from "utils/analysis-campaign/run-store";
import {
    deleteNotes,
    heroOf,
    links,
    metrics,
    phaseNote,
    draftsBreakdown,
    publishView,
    publishedLines,
    remains,
    resourceLinks,
    undoneView,
} from "utils/analysis-campaign/summary";
import { campaignErrorText } from "utils/analysis-campaign/messages";
import { createStepErrors } from "views/components/workflows/measurement-files-workflow/mf-step-errors";
import { phase as phaseOf } from "utils/measurement-files/run-state";
import { stepNameOf } from "utils/measurement-files/steps";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-summary-step.htm";

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const store = campaignStoreFor(params, runId, () =>
        createCampaignApi({
            transactionReverseUrl: arches.urls.transaction_reverse,
        }),
    );
    const api = store.api;
    let disposed = false;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    const errors = createStepErrors();
    this.error = errors.error;
    this.canDismiss = errors.canDismiss;
    this.dismissError = errors.dismiss;
    this.run = ko.observable(null);
    this.failure = ko.observable(null);
    this.report = ko.observable(null);
    this.rows = ko.observableArray([]);
    this.document = ko.observable({ id: null, name: "" });
    this.publishing = ko.observable(false);
    this.refused = ko.observable(false);
    this.published = ko.observableArray([]);
    this.workflows = ko.observableArray([]);

    this.note = ko.pureComputed(() => phaseNote(self.failure() || self.run()));
    this.written = ko.pureComputed(
        () => phaseOf(self.run()) === "written" && Boolean(self.report()),
    );
    this.undone = ko.pureComputed(
        () => phaseOf(self.run()) === "undone" && Boolean(self.report()),
    );
    this.hero = ko.pureComputed(() =>
        heroOf(self.run(), self.report(), self.document().name),
    );
    this.metrics = ko.pureComputed(() => metrics(self.report()));
    this.resources = ko.pureComputed(
        () => (self.report() && self.report().resources) || [],
    );
    this.groups = ko.pureComputed(() =>
        resourceLinks(self.resources(), {
            resourceReport: arches.urls.resource_report,
        }),
    );
    this.remains = ko.pureComputed(() =>
        remains({
            rows: self.rows(),
            resources: self.resources(),
            report: self.report(),
            run: self.run(),
        }),
    );
    this.publish = ko.pureComputed(() =>
        publishView(self.run(), self.refused()),
    );
    this.draftsText = ko.pureComputed(() =>
        self.publish() ? draftsBreakdown(self.resources()) : "",
    );
    this.deleteNotes = ko.pureComputed(() => deleteNotes(self.report()));
    this.links = ko.pureComputed(() =>
        links(self.document().id, {
            resourceReport: arches.urls.resource_report,
            explorer: arches.urls.analysis_explorer,
            plugin: arches.urls.plugin,
            csv: api.reportCsvUrl(runId),
            workflows: self.workflows(),
        }),
    );
    this.undoneView = ko.pureComputed(() => undoneView(self.report()));

    this.goToStep = () => {
        const note = self.note();
        if (params.goToStep && note && note.step) {
            params.goToStep(stepNameOf(note.step, "ac"));
        }
    };

    this.goToRemaining = (line) => {
        if (params.goToStep && line && line.step) {
            params.goToStep(stepNameOf(line.step, "ac"));
        }
    };

    this.sendPublish = async () => {
        if (self.publishing()) return;
        self.publishing(true);
        try {
            self.published(publishedLines(await api.publish(runId)));
            self.run(await store.run({ fresh: true }));
        } catch (error) {
            if (error && error.reason === "not_reviewer") {
                self.refused(true);
            } else {
                errors.action(campaignErrorText(error));
            }
        }
        self.publishing(false);
    };

    const documentOf = () => {
        const value = ko.unwrap(params.documentStep);
        return value && typeof value === "object"
            ? {
                  id: value.document_id || null,
                  name: value.document_name || "",
              }
            : { id: null, name: "" };
    };

    const initialise = async () => {
        self.document(documentOf());
        try {
            const run = await store.run();
            const state = phaseOf(run);
            if (state === "written" || state === "undone") {
                const [answer, rows, fields] = await Promise.all([
                    store.memo(store.keys.report, () => api.report(runId)),
                    state === "written"
                        ? store.memo(store.keys.rows("all"), () =>
                              api.rows(runId),
                          )
                        : { rows: [] },
                    state === "written"
                        ? store
                              .memo(store.keys.fields, () => api.fields())
                              .catch(() => null)
                        : null,
                ]);
                if (disposed) return;
                self.workflows(workflowsOf(fields));
                self.report((answer && answer.report) || null);
                self.rows((rows && rows.rows) || []);
            }
            self.run(run);
            self.complete(state === "written");
        } catch (error) {
            if (phaseOf(error) === "gone") {
                self.failure(error);
            } else {
                errors.poll(campaignErrorText(error));
            }
        }
        self.ready(true);
    };

    this.dispose = () => {
        disposed = true;
    };

    initialise();
};

ko.components.register("ac-summary-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
