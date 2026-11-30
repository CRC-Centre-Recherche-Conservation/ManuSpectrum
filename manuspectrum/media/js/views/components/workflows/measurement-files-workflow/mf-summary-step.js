/**
 * Measurement files workflow, step 5 (Summary).
 *
 * What the batch wrote, what it kept aside, the document's analyses after the
 * write and the links on. Read-only: « Delete » is the workflow's own button
 * (`quitWorkflow`). The document comes from step 1 (`params.documentStep`).
 * Decisions live in `utils/measurement-files/`.
 */
import ko from "knockout";
import arches from "arches";
import { t } from "utils/i18n";
import { afterLine } from "utils/measurement-files/analyses-view";
import { createApi } from "utils/measurement-files/api";
import { errorText, notWrittenGroups } from "utils/measurement-files/messages";
import { phase as phaseOf } from "utils/measurement-files/run-state";
import {
    afterSentence,
    copyList,
    ctaLinks,
    deleteNotice,
    heroTitle,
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
    const api = createApi({
        transactionReverseUrl: arches.urls.transaction_reverse,
    });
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
    this.noAnalysisNames = ko.pureComputed(() =>
        self
            .noAnalysis()
            .map((row) =>
                row.relative_dir ? `${row.relative_dir}/${row.name}` : row.name,
            ),
    );
    this.notWritten = ko.pureComputed(() =>
        notWrittenGroups(notWrittenRows(self.rows())).map((group) => ({
            label: group.label,
            count: group.names.length,
            names:
                group.names.slice(0, 4).join(", ") +
                (group.names.length > 4 ? "…" : ""),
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
        }),
    );
    this.noAnalysisHint = t(
        "mfSumNoAnalysisHint",
        "No matching analysis in this document: create it first, then run this workflow again.",
    );

    this.goToRun = () => {
        const workflow = params.pageVm;
        if (!workflow || !workflow.steps) return;
        const target = workflow
            .steps()
            .find((s) => ko.unwrap(s.name) === "mf-run");
        if (target) workflow.activeStep(target);
    };

    this.copy = async (data, event) => {
        const section = event.currentTarget.closest(".mf-sum-section");
        const list = section && section.querySelector("[data-mf-copy]");
        const clipboard = window.navigator && window.navigator.clipboard;
        const result = await copyList(self.noAnalysis(), clipboard);
        if (disposed) return;
        if (result === "copied") {
            self.copyMessage(t("mfSumCopied", "List copied."));
            return;
        }
        if (list && window.getSelection) {
            const range = document.createRange();
            range.selectNodeContents(list);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
        }
        self.copyMessage(
            t(
                "mfSumCopyFallback",
                "The list is selected: copy it with Ctrl+C.",
            ),
        );
    };

    const documentOf = () => {
        const path = ko.unwrap(params.documentStep);
        let value = path;
        if (typeof path === "string") {
            const reader =
                (form && form.getDataFromComponentPath) ||
                (params.pageVm && params.pageVm.getDataFromComponentPath);
            try {
                value = reader ? reader(path) : null;
            } catch {
                value = null;
            }
        }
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
            const run = await api.run(runId);
            self.phase(phaseOf(run) || "written");
            self.summary(run.summary || {});
            self.counts(run.counts || {});
            if (self.final()) {
                const [rows, analyses] = await Promise.all([
                    api.allItems(runId),
                    api.analyses(runId).catch(() => null),
                ]);
                if (disposed) return;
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
