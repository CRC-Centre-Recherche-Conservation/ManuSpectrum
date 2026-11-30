/**
 * Measurement files workflow: the « Create a display » side panel.
 *
 * Hosts `importer-configuration` in its « new configuration » form. Params:
 * `alert` (the page's alert host), `initialName`, `count` (the files the new
 * display will be applied to), `opener` (focus returns to it), `onSaved(saved)`
 * with the row the server answered, `onClose`. The panel closes once the form
 * is left (saved, cancelled, deleted).
 */
import ko from "knockout";
import { tv } from "utils/i18n";
import { createListWatch } from "utils/measurement-files/display-step";
import "views/components/plugins/importer-configuration";
import "views/components/workflows/measurement-files-workflow/mf-dialog-binding";
import mfCreateTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-display-create.htm";

const viewModel = function (params) {
    const watch = createListWatch();
    const showingList = ko.observable(true);

    this.titleId = `mf-create-title-${Math.random().toString(36).slice(2)}`;
    this.subtitle = ko.pureComputed(() =>
        tv("mfCreateFor", "The new display is applied to {n} file(s)", {
            n: params.count,
        }),
    );
    this.importerParams = {
        alert: params.alert,
        startNew: true,
        initialName: params.initialName,
        showingList,
        onConfigSaved: (saved) => {
            if (saved) params.onSaved(saved);
        },
    };
    const subscription = showingList.subscribe((value) => {
        if (watch(value)) params.onClose();
    });

    this.close = () => params.onClose();
    this.backdrop = (data, event) => {
        if (event.target === event.currentTarget) params.onClose();
        return true;
    };

    this.dispose = () => {
        subscription.dispose();
        const opener = params.opener;
        if (opener && opener.isConnected) opener.focus();
    };
};

ko.components.register("mf-display-create", {
    viewModel: viewModel,
    template: mfCreateTemplate,
});

export default viewModel;
