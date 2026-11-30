/**
 * Measurement files workflow, step 1 (Document).
 *
 * Project and Document pickers, the status card of the chosen Document and the
 * creation of the batch's run. Output: the history value
 * `{run_id, document_id, document_name, project_id}`, read by the next steps
 * as `params.documentStep`. Decisions live in `utils/measurement-files/`.
 */
import ko from "knockout";
import $ from "jquery";
import arches from "arches";
import "bindings/select2-query";
import ResourceInstanceSelectViewModel from "viewmodels/resource-instance-select";
import resourceUtils from "utils/resource";
import { t } from "utils/i18n";
import { createApi } from "utils/measurement-files/api";
import {
    createLatest,
    documentsAjax,
    documentGoneText,
    documentsMoreHint,
    draftValue,
    initialSelection,
    lockOf,
    saveDocument,
    statusCard,
} from "utils/measurement-files/document-step";
import { errorText } from "utils/measurement-files/messages";
import { KEYS, storeFor } from "utils/measurement-files/run-store";
import { heldOn } from "utils/measurement-files/step-state";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-document-step.htm";

const PROJECT_GRAPH_ID = "87a4319d-3ca5-43f6-88cc-a7379fba67f6";

let instances = 0;

const ensureOption = (selectId, id, text) => {
    const select = document.getElementById(selectId);
    if (!select || !id) return;
    if (
        !$(select)
            .find("option")
            .toArray()
            .some((o) => o.value === id)
    ) {
        $(select).append(new Option(text || id, id, false, false));
    }
};

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const store = storeFor(params, ko.unwrap(form?.workflowId), () =>
        createApi({ transactionReverseUrl: arches.urls.transaction_reverse }),
    );
    const api = store.api;
    const next = createLatest();
    instances += 1;

    this.complete = form?.complete || ko.observable(false);
    this.projectSelectId = `mf-project-select-${instances}`;
    this.documentSelectId = `mf-document-select-${instances}`;

    this.ready = ko.observable(false);
    this.locked = ko.observable(false);
    this.documentId = ko.observable(null);
    this.documentName = ko.observable("");
    this.projectId = ko.observable(null);
    this.projectName = ko.observable("");
    this.moreHint = ko.observable(null);
    this.status = ko.observable(null);
    this.statusBusy = ko.observable(false);
    this.statusError = ko.observable(null);
    // Kept on the form: Arches rebuilds this component while `form.save` runs.
    this.saveError = heldOn(form, "msSaveError", () => ko.observable(null));
    // What a save left is shown by the instance live when it ends; a later visit starts clean.
    if (form && !form.msSaving) this.saveError(null);
    this.initial = {
        documentId: null,
        documentName: "",
        projectId: null,
        projectName: "",
    };

    this.projectPicker = {};
    ResourceInstanceSelectViewModel.apply(this.projectPicker, [
        {
            graphids: [PROJECT_GRAPH_ID],
            value: ko.observable(null),
            config: ko.observable({
                placeholder: t("mfProjectAll", "All projects"),
            }),
            allowInstanceCreation: false,
            displayOntologyTable: false,
            renderContext: "workflow",
            multiple: false,
            onlyManageResourceIds: true,
            form: { locked: this.locked },
        },
    ]);

    this.documentConfig = {
        value: this.documentId,
        clickBubble: true,
        multiple: false,
        allowClear: true,
        closeOnSelect: true,
        minimumResultsForSearch: 0,
        placeholder: t("mfDocumentPlaceholder", "Choose a document"),
        disabled: this.locked,
        onSelect: (item) => self.documentName(item.text || ""),
        ajax: documentsAjax({
            api,
            getProject: () => self.projectId(),
            onAnswer: (answer) => self.moreHint(documentsMoreHint(answer)),
        }),
    };

    const draft = ko.pureComputed(() =>
        draftValue({
            workflowId: form?.workflowId,
            documentId: self.documentId(),
            documentName: self.documentName(),
            projectId: self.projectId(),
        }),
    );

    let saved = null;
    let restoring = false;
    let disposed = false;

    const loadStatus = async () => {
        const isLatest = next();
        const documentId = self.documentId();
        const projectId = self.projectId();
        self.statusError(null);
        if (!documentId) {
            self.status(null);
            self.statusBusy(false);
            return;
        }
        self.statusBusy(true);
        try {
            const answer = await store.memo(
                KEYS.status(documentId, projectId),
                () =>
                    api.documentStatus(documentId, {
                        project: projectId || undefined,
                    }),
            );
            if (!isLatest()) return;
            self.status(
                statusCard(answer, {
                    language: arches.activeLanguage,
                    hasProject: !!projectId,
                }),
            );
            if (answer.document && answer.document.name)
                self.documentName(answer.document.name);
        } catch (error) {
            if (!isLatest()) return;
            self.status(null);
            self.statusError(errorText(error));
        } finally {
            if (isLatest()) self.statusBusy(false);
        }
    };

    const projectNameOf = async (id) => {
        try {
            const hit = await resourceUtils.lookupResourceInstanceData(id, {});
            return hit?._source?.displayname || id;
        } catch {
            return id;
        }
    };

    this.projectPicker.value.subscribe((value) => {
        const id = typeof value === "string" && value ? value : null;
        self.projectId(id);
        const item = self.projectPicker.selectedItem?.();
        if (!id) self.projectName("");
        else if (item && item._id === id)
            self.projectName(item._source?.displayname || id);
        if (!restoring) self.moreHint(null);
    });

    const watch = () => {
        self.documentId.subscribe((id) => {
            if (!id) self.documentName("");
            if (!restoring) loadStatus();
        });
        self.projectId.subscribe(() => {
            if (!restoring) loadStatus();
        });
        draft.subscribe((value) => form?.value?.(value));
    };

    const apply = async (selection, projectName) => {
        restoring = true;
        self.saveError(null);
        const name = selection.projectId
            ? projectName || (await projectNameOf(selection.projectId))
            : "";
        ensureOption(self.projectSelectId, selection.projectId, name);
        ensureOption(
            self.documentSelectId,
            selection.documentId,
            selection.documentName,
        );
        self.projectName(name);
        self.projectPicker.value(selection.projectId);
        self.documentName(selection.documentName);
        self.documentId(selection.documentId);
        restoring = false;
        await loadStatus();
    };

    const readLock = async () => {
        try {
            const state = lockOf(await store.run());
            self.locked(state.locked);
            if (state.gone) {
                self.complete(false);
                self.saveError(documentGoneText());
            }
        } catch (error) {
            const state = lockOf(error);
            if (state.gone) {
                self.complete(false);
                self.saveError(documentGoneText());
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
            self.saveError(null);
            const result = await saveDocument({
                api,
                workflowId: form.workflowId,
                draft: draft(),
            });
            if (result.error) {
                self.saveError(result.error);
                form.error(result.error);
                return;
            }
            saved = { ...result.value, project_name: self.projectName() };
            form.savedData(result.value);
            form.value(result.value);
            form.complete(true);
            form.dirty(false);
        };

        form.save = async () => {
            form.msSaving = true;
            try {
                await saveNow();
            } finally {
                form.msSaving = false;
            }
        };
    }

    const initialise = async () => {
        const persisted = form?.savedData?.() || null;
        saved = persisted || form?.value?.() || null;
        const selection = initialSelection(saved, window.location.search);
        const projectName = selection.projectId
            ? await projectNameOf(selection.projectId)
            : "";
        if (saved) saved = { ...saved, project_name: projectName };
        Object.assign(self.initial, selection, { projectName });
        restoring = true;
        self.projectName(projectName);
        self.projectPicker.value(selection.projectId);
        self.documentName(selection.documentName);
        self.documentId(selection.documentId);
        restoring = false;
        const read =
            persisted && selection.fromSaved && !form?.msSaving
                ? readLock()
                : Promise.resolve();
        await loadStatus();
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
