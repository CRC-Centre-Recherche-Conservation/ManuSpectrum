/**
 * Measurement files workflow: the analysis picker of the Review step.
 *
 * Params: `api`, `runId`, `targets` (the rows to attach; the chips and the
 * proposal tags need exactly one),
 * `onPick(analysisId | null)` resolving to `{ok, text}`, `onClose`, and
 * optionally `opener` (the element to give the focus back to).
 *
 * Creating an Analysis: `create` (`{graph_id, name}` or null: the last item
 * « Create a new analysis… » shows only when set) with `onCreate()`, which the picker
 * calls after closing itself. `focusId` opens the picker on an Analysis just
 * made: the chips are off, it is selected and scrolled into view when listed;
 * when it is not, the picker says it is not linked to the batch's document
 * (and project, `hasProject`) and `onReopen(focusId)` reopens the panel on it.
 */
import ko from "knockout";
import _ from "underscore";
import { t } from "utils/i18n";
import { createLatest } from "utils/measurement-files/document-step";
import {
    errorText,
    notEditableText,
    plural,
} from "utils/measurement-files/messages";
import {
    analysisTags,
    pickerChips,
    pickerParams,
} from "utils/measurement-files/review-step";
import "views/components/workflows/measurement-files-workflow/mf-modal-binding";
import mfPickerTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-analysis-picker.htm";

const SEARCH_DELAY = 300;

const viewModel = function (params) {
    const self = this;
    const next = createLatest();
    const row = params.targets.length === 1 ? params.targets[0] : null;

    this.opener = params.opener || null;
    this.titleId = `mf-picker-title-${Math.random().toString(36).slice(2)}`;
    this.fileName = row ? row.name : "";
    this.chipList = pickerChips(row);
    const focusId = params.focusId || null;
    this.chipsOn = ko.observable(
        Object.fromEntries(this.chipList.map((chip) => [chip.key, !focusId])),
    );
    this.create = params.create || null;
    this.unlinked = ko.observable(false);
    this.createText = t("mfPickerCreate", "Create a new analysis…");
    this.unlinkedText = params.hasProject
        ? t(
              "mfPickerUnlinkedProject",
              "This analysis is not linked to this document and project yet. Open it again and fill in what it observes and its project.",
          )
        : t(
              "mfPickerUnlinked",
              "This analysis is not linked to this document yet. Open it again and fill in what it observes.",
          );
    this.q = ko.observable("");
    this.list = ko.observableArray([]);
    this.hidden = ko.observable(0);
    this.loading = ko.observable(true);
    this.saving = ko.observable(false);
    let openError = params.error || null;
    this.error = ko.observable(openError);
    this.selected = ko.observable(null);

    this.title = ko.pureComputed(() =>
        row
            ? t("mfPickerTitleOne", "Choose an analysis for this file")
            : plural(
                  params.targets.length,
                  "mfPickerTitleMany",
                  "Choose an analysis for {n} file",
                  "Choose an analysis for {n} files",
              ),
    );
    this.hiddenText = ko.pureComputed(() =>
        plural(
            self.hidden(),
            "mfPickerHidden",
            "{n} other outside the filters",
            "{n} others outside the filters",
        ),
    );
    this.tagsOf = (analysis) => analysisTags(analysis, self.fileName);
    this.subline = (analysis) =>
        [
            analysis.technique && analysis.technique.label,
            (analysis.folios || []).join(", "),
        ]
            .filter(Boolean)
            .join(" · ");
    this.refusal = notEditableText();
    this.chipOn = (key) => Boolean(self.chipsOn()[key]);
    this.canAttach = ko.pureComputed(
        () => Boolean(self.selected()) && !self.saving(),
    );

    let focused = false;
    this.itemRendered = (elements, analysis) => {
        if (analysis.id !== focusId) return;
        const node = elements.find((element) => element.nodeType === 1);
        if (node && node.scrollIntoView)
            node.scrollIntoView({ block: "nearest" });
    };

    const load = async () => {
        const mine = next();
        self.loading(true);
        try {
            const answer = await params.api.analyses(
                params.runId,
                pickerParams({ row, chips: self.chipsOn(), q: self.q() }),
            );
            if (!mine()) return;
            self.list(answer.analyses || []);
            self.hidden(answer.hidden || 0);
            self.error(openError);
            openError = null;
            if (focusId && !focused) {
                focused = true;
                const found = self.list().find((a) => a.id === focusId);
                if (found && found.editable) self.selected(focusId);
                self.unlinked(!found);
            }
        } catch (error) {
            if (mine()) self.error(errorText(error));
        } finally {
            if (mine()) self.loading(false);
        }
    };

    const reload = _.debounce(load, SEARCH_DELAY);
    this.q.subscribe(reload);

    this.toggleChip = (chip) => {
        self.chipsOn({
            ...self.chipsOn(),
            [chip.key]: !self.chipsOn()[chip.key],
        });
        load();
    };
    this.showAll = () => {
        self.chipsOn(
            Object.fromEntries(self.chipList.map((chip) => [chip.key, false])),
        );
        load();
    };
    this.choose = (analysis) => {
        if (analysis.editable && !self.saving()) self.selected(analysis.id);
    };

    const send = async (analysisId) => {
        if (self.saving()) return;
        self.saving(true);
        self.error(null);
        try {
            const outcome = await params.onPick(analysisId);
            if (outcome && outcome.ok) params.onClose();
            else if (outcome && outcome.text) self.error(outcome.text);
        } finally {
            self.saving(false);
        }
    };
    this.attach = () => {
        if (self.canAttach()) send(self.selected());
    };
    this.attachNone = () => send(null);
    this.close = () => params.onClose();
    this.createNew = () => {
        params.onClose();
        params.onCreate();
    };
    this.reopen = () => {
        params.onClose();
        params.onReopen(focusId);
    };

    load();

    this.dispose = () => reload.cancel();
};

ko.components.register("mf-analysis-picker", {
    viewModel: viewModel,
    template: mfPickerTemplate,
});

export default viewModel;
