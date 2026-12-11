/**
 * Analysis campaign workflow: « Your settings », the choices a person taught
 * the campaign (column meanings, words of the lab, the order of the sources,
 * techniques chosen), one line each, each one forgettable.
 *
 * Params: `store` (the run store: its `api` gives `settings`, `forgetSetting`
 * and `techniques`; the settings are read once and again after a change),
 * `readOnly` (observable, true while the run cannot change), `onClose`.
 */
import ko from "knockout";
import { tv } from "utils/i18n";
import { campaignErrorText } from "utils/analysis-campaign/messages";
import {
    loadReference,
    techniqueItems,
    textIn,
} from "utils/measurement-files/reference";
import {
    settingsView,
    techniqueFamilies,
} from "utils/analysis-campaign/settings";
import "views/components/workflows/measurement-files-workflow/mf-modal-binding";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-settings-dialog.htm";

const viewModel = function (params) {
    const self = this;
    const { store } = params;
    const api = store.api;
    let disposed = false;

    self.view = ko.observable(settingsView(null));
    self.loading = ko.observable(true);
    self.busy = ko.observable(false);
    self.error = ko.observable(null);
    self.opener = params.opener;
    self.locked = ko.pureComputed(() => self.busy());
    self.forgetLabel = (row) =>
        tv("acForget", "Remove {name}", { name: row.name });

    const labelsOf = async (answer) => {
        await loadReference(store, api);
        const listed = techniqueItems();
        const labels = {};
        await Promise.all(
            techniqueFamilies(answer).map(async (family) => {
                labels[family] = Object.fromEntries(
                    listed.length
                        ? listed
                              .filter((item) => item.family === family)
                              .map((item) => [item.id, item.label])
                        : ((await api.techniques(family)).items || []).map(
                              (item) => [
                                  item.id,
                                  textIn(item.labels) || item.id,
                              ],
                          ),
                );
            }),
        );
        return labels;
    };

    const load = async () => {
        try {
            const answer = await store.memo(store.keys.settings, () =>
                api.settings(),
            );
            let labels = {};
            try {
                labels = await labelsOf(answer);
            } catch {
                labels = {};
            }
            if (!disposed) {
                self.view(settingsView(answer, labels));
                self.error(null);
            }
        } catch (error) {
            if (!disposed) self.error(campaignErrorText(error));
        } finally {
            if (!disposed) self.loading(false);
        }
    };

    self.forget = async (row) => {
        if (self.locked()) return;
        self.busy(true);
        self.error(null);
        try {
            await api.forgetSetting(row.kind, row.key);
        } catch (error) {
            self.error(campaignErrorText(error));
        }
        await load();
        self.busy(false);
    };

    self.close = () => params.onClose();
    self.dispose = () => {
        disposed = true;
    };

    load();
};

ko.components.register("ac-settings-dialog", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
