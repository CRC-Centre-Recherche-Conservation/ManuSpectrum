/**
 * Measurement files workflow: the analysis picker of the Review step.
 *
 * Params: `api`, `runId`, `targets` (the rows to attach; the chips and the
 * proposal tags need exactly one), `opener` (the element focus returns to),
 * `onPick(analysisId | null)` resolving to `{ok, text}`, `onClose`.
 */
import ko from "knockout";
import { t } from "utils/i18n";
import { createLatest } from "utils/measurement-files/document-step";
import {
    errorText,
    notEditableText,
    plural,
} from "utils/measurement-files/messages";
import {
    analysisTags,
    createDebounce,
    pickerChips,
    pickerParams,
} from "utils/measurement-files/review-step";
import "views/components/workflows/measurement-files-workflow/mf-dialog-binding";
import mfPickerTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-analysis-picker.htm";

const SEARCH_DELAY = 300;

const viewModel = function (params) {
    const self = this;
    const next = createLatest();
    const row = params.targets.length === 1 ? params.targets[0] : null;

    this.titleId = `mf-picker-title-${Math.random().toString(36).slice(2)}`;
    this.fileName = row ? row.name : "";
    this.chipList = pickerChips(row);
    this.chipsOn = ko.observable(
        Object.fromEntries(this.chipList.map((chip) => [chip.key, true])),
    );
    this.q = ko.observable("");
    this.list = ko.observableArray([]);
    this.hidden = ko.observable(0);
    this.loading = ko.observable(true);
    this.saving = ko.observable(false);
    this.error = ko.observable(null);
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
            self.error(null);
        } catch (error) {
            if (mine()) self.error(errorText(error));
        } finally {
            if (mine()) self.loading(false);
        }
    };

    const reload = createDebounce(load, SEARCH_DELAY);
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
    this.backdrop = (data, event) => {
        if (event.target === event.currentTarget) params.onClose();
        return true;
    };

    load();

    this.dispose = () => {
        reload.cancel();
        const opener = params.opener;
        if (opener && opener.isConnected) opener.focus();
    };
};

ko.components.register("mf-analysis-picker", {
    viewModel: viewModel,
    template: mfPickerTemplate,
});

export default viewModel;
