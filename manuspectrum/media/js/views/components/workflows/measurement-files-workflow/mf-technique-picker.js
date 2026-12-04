/**
 * Measurement files workflow: the technique picker of the Review step.
 *
 * Params: `analysis` (`{id, name, current}`, `current` the list item ids the
 * analysis holds), `techniques` (`[{id, label, depth}]`), `onPick(id, label)`
 * resolving to `{ok, text}`, `onClose`, and optionally `opener` (the element
 * to give the focus back to). The technique held now is listed and marked but
 * cannot be chosen again.
 */
import ko from "knockout";
import { t } from "utils/i18n";
import {
    techniqueNote,
    techniqueOptions,
    techniqueTitle,
} from "utils/measurement-files/technique";
import "views/components/workflows/measurement-files-workflow/mf-modal-binding";
import mfTechniqueTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-technique-picker.htm";

const viewModel = function (params) {
    const self = this;
    const current = params.analysis.current || [];

    this.opener = params.opener || null;
    this.titleId = `mf-technique-title-${Math.random().toString(36).slice(2)}`;
    this.title = techniqueTitle(params.analysis.name);
    this.note = techniqueNote();
    this.currentText = t("mfTechniqueCurrent", "current");
    this.q = ko.observable("");
    this.options = ko.pureComputed(() =>
        techniqueOptions(params.techniques, self.q(), current),
    );
    this.selected = ko.observable(null);
    this.saving = ko.observable(false);
    this.error = ko.observable(null);
    this.canChange = ko.pureComputed(
        () => Boolean(self.selected()) && !self.saving(),
    );

    this.choose = (item) => {
        if (!item.current && !self.saving()) self.selected(item.id);
    };
    this.indent = (item) => `${item.depth * 14}px`;

    this.change = async () => {
        if (!self.canChange()) return;
        const item = params.techniques.find(
            (one) => one.id === self.selected(),
        );
        self.saving(true);
        self.error(null);
        try {
            const outcome = await params.onPick(item.id, item.label);
            if (outcome && outcome.ok) params.onClose();
            else if (outcome && outcome.text) self.error(outcome.text);
        } finally {
            self.saving(false);
        }
    };
    this.close = () => params.onClose();
};

ko.components.register("mf-technique-picker", {
    viewModel: viewModel,
    template: mfTechniqueTemplate,
});

export default viewModel;
