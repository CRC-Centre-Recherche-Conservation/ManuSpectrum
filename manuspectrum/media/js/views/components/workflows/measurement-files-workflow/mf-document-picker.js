/**
 * Project and Document pickers with the status card of the chosen Document,
 * shared by the lab workflows. `createDocumentPicker` builds the state and the
 * handlers; the registered component `mf-document-picker` only renders the
 * markup on a model its host passes in (`params.model`), and never disposes
 * it: the host owns the model.
 */
import ko from "knockout";
import $ from "jquery";
import arches from "arches";
import "bindings/select2-query";
import ResourceInstanceSelectViewModel from "viewmodels/resource-instance-select";
import resourceUtils from "utils/resource";
import { t } from "utils/i18n";
import { campaignLink, workflowsOf } from "utils/analysis-campaign/passages";
import {
    createLatest,
    documentsAjax,
    documentsMoreHint,
    statusCard,
} from "utils/measurement-files/document-step";
import { errorText } from "utils/measurement-files/messages";
import { KEYS } from "utils/measurement-files/run-store";
import { hostedModel } from "utils/measurement-files/step-state";
import pickerTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-document-picker.htm";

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

const lookupName = async (id) => {
    try {
        const hit = await resourceUtils.lookupResourceInstanceData(id, {});
        return hit?._source?.displayname || null;
    } catch {
        return null;
    }
};

/**
 * @param {object} options
 * @param {object} options.api client with `fields`, `documents`, `documentStatus`
 * @param {object} options.store run store (`memo`): the status is asked once per Document
 * @param {string} [options.holding] `documents` filter; nothing sent when absent
 * @param {Function} [options.fields] resolves to the `fields` answer (default `api.fields()`)
 * @param {boolean} [options.withStatus=true] `false` asks no status and shows no card; the name of a
 *   Document chosen without one (`?document=`) is then read from its search entry
 *
 * Returns the members the markup binds: `ready`, `locked`, `documentId`,
 * `documentName`, `projectId`, `projectName`, `moreHint`, `status`,
 * `statusBusy`, `statusError`, `initial`, `projectSelectId`,
 * `documentSelectId`, `projectPicker`, `documentConfig`, `campaignLink` (the
 * way on to the analysis campaign of the Document, or null: it needs the
 * plugin in the `workflows` of `fields`); and for the host:
 * `loaded` (promise, settled once the Project graph is known), `loadStatus`,
 * `projectNameOf`, `set(selection, projectName)` (state change that loads
 * nothing), `apply(selection, projectName)` (same, then loads the status),
 * `watch()` (loads the status on every later change).
 * Until `fields.project` is known the Project select is disabled.
 */
export const createDocumentPicker = ({
    api,
    store,
    holding,
    fields = () => api.fields(),
    withStatus = true,
}) => {
    const self = {};
    const next = createLatest();
    instances += 1;

    self.projectSelectId = `mf-project-select-${instances}`;
    self.documentSelectId = `mf-document-select-${instances}`;
    self.ready = ko.observable(false);
    self.locked = ko.observable(false);
    self.documentId = ko.observable(null);
    self.documentName = ko.observable("");
    self.projectId = ko.observable(null);
    self.projectName = ko.observable("");
    self.moreHint = ko.observable(null);
    self.status = ko.observable(null);
    self.workflows = ko.observableArray([]);
    self.campaignLink = ko.pureComputed(() =>
        campaignLink(self.documentId(), {
            plugin: arches.urls.plugin,
            workflows: self.workflows(),
        }),
    );
    self.statusBusy = ko.observable(false);
    self.statusError = ko.observable(null);
    self.initial = {
        documentId: null,
        documentName: "",
        projectId: null,
        projectName: "",
    };

    let restoring = false;
    const graphIds = ko.observable(null);
    const projectLocked = ko.pureComputed(
        () => self.locked() || !graphIds() || !graphIds().length,
    );

    self.projectPicker = {};
    self.loaded = Promise.resolve()
        .then(fields)
        .then(
            (answer) => {
                self.workflows(workflowsOf(answer));
                return answer?.project?.graphids || [];
            },
            () => [],
        )
        .then((ids) => {
            graphIds(ids);
            ResourceInstanceSelectViewModel.apply(self.projectPicker, [
                {
                    graphids: ids,
                    value: ko.observable(null),
                    config: ko.observable({
                        placeholder: t("mfProjectAll", "All projects"),
                    }),
                    allowInstanceCreation: false,
                    displayOntologyTable: false,
                    renderContext: "workflow",
                    multiple: false,
                    onlyManageResourceIds: true,
                    form: { locked: projectLocked },
                },
            ]);
            self.projectPicker.value.subscribe((value) => {
                const id = typeof value === "string" && value ? value : null;
                self.projectId(id);
                const item = self.projectPicker.selectedItem?.();
                if (!id) self.projectName("");
                else if (item && item._id === id)
                    self.projectName(item._source?.displayname || id);
                if (!restoring) self.moreHint(null);
            });
        });

    self.documentConfig = {
        value: self.documentId,
        clickBubble: true,
        multiple: false,
        allowClear: true,
        closeOnSelect: true,
        minimumResultsForSearch: 0,
        placeholder: t("mfDocumentPlaceholder", "Choose a document"),
        disabled: self.locked,
        onSelect: (item) => self.documentName(item.text || ""),
        ajax: documentsAjax({
            api,
            holding,
            getProject: () => self.projectId(),
            onAnswer: (answer) => self.moreHint(documentsMoreHint(answer)),
        }),
    };

    self.loadStatus = async () => {
        const isLatest = next();
        const documentId = self.documentId();
        const projectId = self.projectId();
        self.statusError(null);
        if (!documentId) {
            self.status(null);
            self.statusBusy(false);
            return;
        }
        if (!withStatus) {
            self.status(null);
            self.statusBusy(false);
            if (!self.documentName()) {
                const name = await lookupName(documentId);
                if (name && isLatest() && !self.documentName())
                    self.documentName(name);
            }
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

    self.projectNameOf = async (id) => (await lookupName(id)) || id;

    self.watch = () => {
        self.documentId.subscribe((id) => {
            if (!id) self.documentName("");
            if (!restoring) self.loadStatus();
        });
        self.projectId.subscribe(() => {
            if (!restoring) self.loadStatus();
        });
    };

    self.restoring = () => restoring;

    self.set = (selection, projectName) => {
        restoring = true;
        self.projectName(projectName);
        self.projectPicker.value(selection.projectId);
        self.documentName(selection.documentName);
        self.documentId(selection.documentId);
        restoring = false;
    };

    self.apply = async (selection, projectName) => {
        await self.loaded;
        const name = selection.projectId
            ? projectName || (await self.projectNameOf(selection.projectId))
            : "";
        ensureOption(self.projectSelectId, selection.projectId, name);
        ensureOption(
            self.documentSelectId,
            selection.documentId,
            selection.documentName,
        );
        self.set(selection, name);
        await self.loadStatus();
    };

    return self;
};

ko.components.register("mf-document-picker", {
    viewModel: { createViewModel: hostedModel },
    template: pickerTemplate,
    synchronous: true,
});
