/**
 * Measurement files workflow: the file-name code dictionary of the Review
 * step. Params: `api`, `store` (the run store: the dictionary is read once
 * and again after a change), `readOnly` (observable), `opener` (the element focus
 * returns to), `onClose`, `onChanged`.
 */
import ko from "knockout";
import { tv } from "utils/i18n";
import { errorText } from "utils/measurement-files/messages";
import { KEYS } from "utils/measurement-files/run-store";
import { codesView } from "utils/measurement-files/review-step";
import "views/components/workflows/measurement-files-workflow/mf-dialog-binding";
import mfDialogTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-codes-dialog.htm";

const viewModel = function (params) {
    const self = this;

    this.view = ko.observable(codesView({}));
    this.loading = ko.observable(true);
    this.busy = ko.observable(false);
    this.error = ko.observable(null);
    this.locked = ko.pureComputed(
        () => self.busy() || Boolean(ko.unwrap(params.readOnly)),
    );
    this.deleteLabel = (row) =>
        tv("mfDeleteCode", "Delete {code}", { code: row.code });

    const load = async () => {
        try {
            self.view(
                codesView(
                    await params.store.memo(KEYS.codes, () =>
                        params.api.codes(),
                    ),
                ),
            );
            self.error(null);
        } catch (error) {
            self.error(errorText(error));
        } finally {
            self.loading(false);
        }
    };

    this.remove = async (row) => {
        if (self.locked()) return;
        self.busy(true);
        self.error(null);
        try {
            await params.api.deleteCode(row.code);
            params.store.drop(KEYS.codes);
            await load();
            if (params.onChanged) params.onChanged();
        } catch (error) {
            if (error && error.reason === "gone") {
                params.store.drop(KEYS.codes);
                await load();
            } else self.error(errorText(error));
        } finally {
            self.busy(false);
        }
    };

    this.close = () => params.onClose();
    this.backdrop = (data, event) => {
        if (event.target === event.currentTarget) params.onClose();
        return true;
    };

    load();

    this.dispose = () => {
        const opener = params.opener;
        if (opener && opener.isConnected) opener.focus();
    };
};

ko.components.register("mf-codes-dialog", {
    viewModel: viewModel,
    template: mfDialogTemplate,
});

export default viewModel;
