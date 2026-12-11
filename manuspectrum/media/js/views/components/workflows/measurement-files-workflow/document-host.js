/**
 * What the Document step of the lab workflows has in common: the picker model
 * on the step's instance, the draft value, the save, the lock read from the
 * run, the resumed workflow and the `?document=` prefill. A workflow gives its
 * own save, its lock rule and what to do with the run it reads.
 */
import ko from "knockout";
import {
    documentGoneText,
    draftValue,
    initialSelection,
    lockOf as measurementLockOf,
    saveDocument as measurementSave,
} from "utils/measurement-files/document-step";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import { storeFor } from "utils/measurement-files/run-store";
import { isSaving, whileSaving } from "utils/measurement-files/step-state";
import { createDocumentPicker } from "views/components/workflows/measurement-files-workflow/mf-document-picker";

/**
 * Builds the step on *self* (the component's instance): the members of the
 * picker, `complete` and `runError`, and `dispose`; starts loading.
 *
 * @param {object} self the view model instance
 * @param {object} options
 * @param {object} options.params the step component's params (`form`, `runStore`, `pageVm`)
 * @param {Function} options.makeApi client for a step rendered without the workflow's store
 * @param {object|Function} [options.pickerOptions] options of `createDocumentPicker`, or a function of the run store giving them
 * @param {Function} [options.save] `({api, workflowId, draft, store}) → {value, ...} | {error}`
 * @param {Function} [options.lockOf] `(run | error) → {locked, gone}`
 * @param {Function} [options.onRun] called with every run read for the lock
 * @param {Function} [options.onSaved] called with a successful save's result, before the step's value is written
 * @param {Function} [options.onLoaded] awaited once the step is loaded, before it settles
 * @param {Function} [options.goneText] the sentence for a run that no longer exists (the import's by default)
 * @param {Function} [options.resume] `(store) → saved value | null`, read when Arches handed the step no saved value of a workflow that may already hold a run
 *
 * Returns `{store, api, picker, draft}`.
 */
export const createDocumentHost = (
    self,
    {
        params,
        makeApi,
        pickerOptions = {},
        save = ({ api, workflowId, draft }) =>
            measurementSave({ api, workflowId, draft }),
        lockOf = measurementLockOf,
        onRun = () => {},
        onSaved = () => {},
        onLoaded = () => {},
        goneText = documentGoneText,
        resume = null,
    },
) => {
    const form = params.form;
    const store = storeFor(params, ko.unwrap(form?.workflowId), makeApi);
    const api = store.api;
    const picker = createDocumentPicker({
        api,
        store,
        ...(typeof pickerOptions === "function"
            ? pickerOptions(store)
            : pickerOptions),
    });
    Object.assign(self, picker);

    self.complete = form?.complete || ko.observable(false);
    self.runError = ko.observable(null);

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
    let gone = false;

    const watch = () => {
        picker.watch();
        draft.subscribe((value) => {
            form?.value?.(value);
            holdNextSteps(value);
        });
    };

    /**
     * Arches keeps nothing of a step left without saving: a choice that differs
     * from the saved one closes the next steps until it is saved or undone.
     */
    const holdNextSteps = (value) => {
        const kept = form?.savedData?.();
        if (!kept || gone || picker.restoring()) return;
        const same =
            Boolean(value) &&
            value.document_id === kept.document_id &&
            (value.project_id || null) === (kept.project_id || null);
        form.complete(same);
        if (!same) closeNextTabs();
    };

    // Arches opens the tab after a complete step and never closes it again
    // (`furthestValidStepIndex` of its workflow, 8.2).
    const closeNextTabs = () => {
        const select = document.getElementById(self.documentSelectId);
        const context = select && ko.contextFor(select);
        const workflow =
            context &&
            context.$parents.find(
                (parent) =>
                    parent && ko.isObservable(parent.furthestValidStepIndex),
            );
        if (workflow) workflow.furthestValidStepIndex(0);
    };

    const apply = async (selection, projectName) => {
        self.runError(null);
        await picker.apply(selection, projectName);
    };

    const goneDocument = () => {
        gone = true;
        self.complete(false);
        self.runError(goneText());
    };

    const readLock = async () => {
        try {
            const run = await store.run();
            const state = lockOf(run);
            self.locked(state.locked);
            if (state.gone) goneDocument();
            else onRun(run);
        } catch (error) {
            if (lockOf(error).gone) goneDocument();
        }
    };

    if (form) {
        form.reset = () => {
            const kept = form.savedData?.() || saved;
            const selection = initialSelection(kept, "");
            return apply(selection, saved?.project_name).then(() => {
                form.value(kept);
                holdNextSteps(draft());
            });
        };

        const saveNow = async () => {
            form.complete(false);
            self.runError(null);
            const result = await save({
                api,
                workflowId: form.workflowId,
                draft: draft(),
                store,
            });
            if (result.error) {
                saveFailedAlert(params, result.error);
                form.error(result.error);
                return;
            }
            onSaved(result);
            saved = { ...result.value, project_name: self.projectName() };
            form.savedData(result.value);
            form.value(result.value);
            form.complete(true);
            form.dirty(false);
        };

        form.save = () => whileSaving(form, saveNow);
    }

    /**
     * The run the workflow already holds, when Arches kept no value for the
     * step (a page opened again). A page whose address names no workflow
     * (`workflow-id`) is a new workflow: it holds no run to read.
     */
    const resumed = async () => {
        if (!resume || form?.value?.() || isSaving(form)) return null;
        if (!new URLSearchParams(window.location.search).has("workflow-id")) {
            return null;
        }
        if (initialSelection(null, window.location.search).documentId) {
            return null;
        }
        try {
            return (await resume(store)) || null;
        } catch {
            return null;
        }
    };

    const initialise = async () => {
        await picker.loaded;
        const persisted = form?.savedData?.() || null || (await resumed());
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
        if (!disposed) await onLoaded();
    };

    self.dispose = () => {
        disposed = true;
    };

    initialise();

    return { store, api, picker, draft };
};
