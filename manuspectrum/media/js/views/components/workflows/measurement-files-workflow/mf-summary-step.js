/**
 * Measurement files workflow, step 5 (Summary).
 *
 * What the batch wrote, what it kept aside, the document's analyses after the
 * write and the links on. Read-only: « Delete » is the workflow's own button
 * (`quitWorkflow`). The document comes from step 1 (`params.documentStep`).
 * Decisions live in `utils/measurement-files/`.
 */
import ko from "knockout";
import "bindings/clipboard";
import arches from "arches";
import { t } from "utils/i18n";
import { workflowsOf } from "utils/analysis-campaign/passages";
import { afterLine } from "utils/measurement-files/analyses-view";
import { createApi } from "utils/measurement-files/api";
import {
    errorText,
    notWrittenGroups,
    stayText,
} from "utils/measurement-files/messages";
import { loadReference } from "utils/measurement-files/reference";
import { pathOf } from "utils/measurement-files/paths";
import { phase as phaseOf } from "utils/measurement-files/run-state";
import { KEYS, storeFor } from "utils/measurement-files/run-store";
import { stepNameOf } from "utils/measurement-files/steps";
import {
    afterSentence,
    ctaLinks,
    deleteNotice,
    heroTitle,
    listText,
    namesLine,
    noAnalysisRows,
    notWrittenRows,
    phaseNote,
    pillOf,
    summaryMetrics,
} from "utils/measurement-files/summary-step";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-summary-step.htm";

const READ_PHASES = ["written"];

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const store = storeFor(params, runId, () =>
        createApi({ transactionReverseUrl: arches.urls.transaction_reverse }),
    );
    const api = store.api;
    let disposed = false;

    this.complete = form?.complete || ko.observable(true);
    this.complete(true);
    this.ready = ko.observable(false);
    this.error = ko.observable(null);
    this.phase = ko.observable("written");
    this.summary = ko.observable({});
    this.counts = ko.observable({});
    this.rows = ko.observableArray([]);
    this.totals = ko.observable(null);
    this.document = ko.observable({ id: null, name: "" });
    this.copyMessage = ko.observable("");
    this.workflows = ko.observableArray([]);
    this.stayText = ko.observable(stayText());

    this.note = ko.pureComputed(() => phaseNote(self.phase()));
    this.final = ko.pureComputed(() => READ_PHASES.includes(self.phase()));
    this.title = ko.pureComputed(() => heroTitle(self.document().name));
    this.pill = ko.pureComputed(() => pillOf(self.summary(), self.counts()));
    this.metrics = ko.pureComputed(() =>
        summaryMetrics(self.summary(), self.counts()),
    );
    this.deleteNote = ko.pureComputed(() =>
        deleteNotice((self.summary().written || {}).tiles || 0),
    );
    this.after = ko.pureComputed(() => {
        const totals = self.totals();
        return totals && totals.analyses !== undefined
            ? afterSentence(afterLine(totals))
            : "";
    });
    this.noAnalysis = ko.pureComputed(() => noAnalysisRows(self.rows()));
    this.noAnalysisNames = ko.pureComputed(() => self.noAnalysis().map(pathOf));
    this.notWritten = ko.pureComputed(() =>
        notWrittenGroups(notWrittenRows(self.rows())).map((group) => ({
            label: group.label,
            count: group.names.length,
            names: namesLine(group.names),
        })),
    );
    this.notWrittenCount = ko.pureComputed(
        () => notWrittenRows(self.rows()).length,
    );
    this.links = ko.pureComputed(() =>
        ctaLinks(self.document().id, {
            resourceReport: arches.urls.resource_report,
            explorer: arches.urls.analysis_explorer,
            plugin: arches.urls.plugin,
            workflows: self.workflows(),
        }),
    );
    this.noAnalysisHint = t(
        "mfSumNoAnalysisHint",
        "No matching analysis on this document: create it first, then start this workflow again.",
    );

    this.goToRun = () => {
        if (params.goToStep) params.goToStep(stepNameOf("run"));
    };

    this.listText = ko.pureComputed(() => listText(self.noAnalysis()));
    this.copyLabel = t("mfSumCopy", "Copy the list");
    this.copiedLabel = t("mfSumCopied", "List copied.");
    // The Arches `clipboard` binding writes the text and swaps the tooltip; it
    // announces nothing.
    this.announceCopied = () => self.copyMessage(self.copiedLabel);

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
        if (!runId) {
            self.error(errorText("gone"));
            self.ready(true);
            return;
        }
        try {
            const run = await store.run();
            self.phase(phaseOf(run) || "written");
            self.summary(run.summary || {});
            self.counts(run.counts || {});
            if (self.final()) {
                const [rows, analyses, fields] = await Promise.all([
                    store.memo(KEYS.allItems, () => api.allItems(runId)),
                    store
                        .memo(KEYS.analyses, () => api.analyses(runId))
                        .catch(() => null),
                    store.memo("fields", () => api.fields()).catch(() => null),
                    loadReference(store, api),
                ]);
                if (disposed) return;
                self.stayText(stayText());
                self.workflows(workflowsOf(fields));
                self.rows(rows);
                self.totals(analyses && analyses.totals);
            }
        } catch (error) {
            self.error(errorText(error));
        }
        self.ready(true);
    };

    this.dispose = () => {
        disposed = true;
    };

    initialise();
};

ko.components.register("mf-summary-step", {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
