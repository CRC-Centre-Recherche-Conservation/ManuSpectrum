/**
 * Measurement files workflow, step 1 (Document).
 *
 * Project and Document pickers, the status card of the chosen Document and the
 * creation of the batch's run. Output: the history value
 * `{run_id, document_id, document_name, project_id}`, read by the next steps
 * as `params.documentStep`. Decisions live in `utils/measurement-files/`.
 */
import ko from "knockout";
import arches from "arches";
import { createApi } from "utils/measurement-files/api";
import {
    documentGoneText,
    draftValue,
    initialSelection,
    lockOf,
    saveDocument,
} from "utils/measurement-files/document-step";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import { storeFor } from "utils/measurement-files/run-store";
import { isSaving, whileSaving } from "utils/measurement-files/step-state";
import { createDocumentPicker } from "views/components/workflows/measurement-files-workflow/mf-document-picker";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-document-step.htm";

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const store = storeFor(params, ko.unwrap(form?.workflowId), () =>
        createApi({ transactionReverseUrl: arches.urls.transaction_reverse }),
    );
    const api = store.api;
    const picker = createDocumentPicker({ api, store });
    Object.assign(this, picker);

    this.complete = form?.complete || ko.observable(false);
    this.runError = ko.observable(null);

    const draft = ko.pureComputed(() =>
        draftValue({
            workflowId: form?.workflowId,
            documentId: self.documentId(),
            documentName: self.documentName(),
            projectId: self.projectId(),
        }),
    );

    let saved = null;
    let disposed = false;

    const watch = () => {
        picker.watch();
        draft.subscribe((value) => form?.value?.(value));
    };

    const apply = async (selection, projectName) => {
        self.runError(null);
        await picker.apply(selection, projectName);
    };

    const readLock = async () => {
        try {
            const state = lockOf(await store.run());
            self.locked(state.locked);
            if (state.gone) {
                self.complete(false);
                self.runError(documentGoneText());
            }
        } catch (error) {
            const state = lockOf(error);
            if (state.gone) {
                self.complete(false);
                self.runError(documentGoneText());
            }
        }
    };

    if (form) {
        form.reset = () => {
            const kept = form.savedData?.() || saved;
            const selection = initialSelection(kept, "");
            return apply(selection, saved?.project_name).then(() =>
                form.value(kept),
            );
        };

        const saveNow = async () => {
            form.complete(false);
            self.runError(null);
            const result = await saveDocument({
                api,
                workflowId: form.workflowId,
                draft: draft(),
            });
            if (result.error) {
                saveFailedAlert(params, result.error);
                form.error(result.error);
                return;
            }
            saved = { ...result.value, project_name: self.projectName() };
            form.savedData(result.value);
            form.value(result.value);
            form.complete(true);
            form.dirty(false);
        };

        form.save = () => whileSaving(form, saveNow);
    }

    const initialise = async () => {
        await picker.loaded;
        const persisted = form?.savedData?.() || null;
        saved = persisted || form?.value?.() || null;
        const selection = initialSelection(saved, window.location.search);
        const projectName = selection.projectId
            ? await picker.projectNameOf(selection.projectId)
            : "";
        if (saved) saved = { ...saved, project_name: projectName };
        Object.assign(self.initial, selection, { projectName });
        picker.set(selection, projectName);
        const read =
            persisted && selection.fromSaved && !isSaving(form)
                ? readLock()
                : Promise.resolve();
        await picker.loadStatus();
        if (disposed) return;
        self.initial.documentName = self.documentName();
        watch();
        self.ready(true);
        form?.value?.(draft());
        await read;
    };

    this.dispose = () => {
        disposed = true;
    };

    initialise();
};

ko.components.register("mf-document-step", {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
